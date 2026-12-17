"""Serveis de Digitalització OCR 'Zero Data Entry' connectats a IA Local i PyMuPDF.

Suporta processament multimodal mitjançant el node d'IA local (LM Studio Qwen2.5-VL)
i extracció documental amb PyMuPDF. Compliment estricte de la Constitució §2.II i Zero Mock Data.
"""

import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.network_utils import extract_wss_tunnel_target
from app.services.llm_utils import (
    apply_qwen3_no_think_payload,
    extract_choice_content_and_meta,
    strip_think,
)
from app.services.vault_tunnel import (
    VaultTunnelError,
    VaultTunnelRemoteError,
    empresa_target_key,
    vault_tunnel_broker,
)

logger = logging.getLogger("ocr_service")

ESTAT_REVISIO_MANUAL = "PENDENT_REVISIO_MANUAL"
ESTAT_EXTRET_AUTOMATIC = "EXTRET_AUTOMATIC"


def _normalitzar_data_iso_general(data_str: Optional[str]) -> Optional[str]:
    """Normalitza qualsevol data DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY o YYYY-MM-DD a ISO YYYY-MM-DD."""
    if not data_str:
        return None
    s = data_str.strip().replace(".", "/").replace("-", "/")
    m1 = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m1:
        d, m, y = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
        if 1 <= m <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{m:02d}-{d:02d}"
    m2 = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", s)
    if m2:
        y, m, d = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if 1 <= m <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{m:02d}-{d:02d}"
    return None


def _extreure_text_de_fitxer(file_bytes: bytes, filename: Optional[str] = None) -> str:
    """Extreu el text contingut de PDF (.pdf), Word (.docx, .doc), Markdown (.md), Text (.txt) o metadates d'imatge (.jpg, .png)."""
    if not file_bytes:
        return ""

    fname_lower = (filename or "").lower()

    # 1. Document PDF (%PDF)
    if file_bytes.startswith(b"%PDF") or fname_lower.endswith(".pdf"):
        if file_bytes.startswith(b"%PDF"):
            try:
                import pymupdf

                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                text = "\n".join(doc[i].get_text() for i in range(len(doc)))
                if text.strip():
                    return text.strip()
            except Exception as e:
                logger.warning(f"Error extraient text de PDF amb PyMuPDF: {e}")

    # 2. Document Word modern .docx (ZIP amb word/document.xml)
    if file_bytes.startswith(b"PK\x03\x04") or fname_lower.endswith(".docx"):
        if file_bytes.startswith(b"PK\x03\x04"):
            try:
                with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                    if "word/document.xml" in zf.namelist():
                        xml_bytes = zf.read("word/document.xml")
                        root = ET.fromstring(xml_bytes)
                        paragraphs: List[str] = []
                        for elem in root.iter():
                            tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
                            if tag == "p":
                                texts = [
                                    t.text
                                    for t in elem.iter()
                                    if (t.tag.split("}")[-1] if "}" in t.tag else t.tag) == "t" and t.text
                                ]
                                if texts:
                                    paragraphs.append("".join(texts).strip())
                        if paragraphs:
                            return "\n".join(paragraphs).strip()
            except Exception as e:
                logger.warning(f"Error extraient text de DOCX: {e}")

    # 3. Document Word clàssic .doc (OLE2 binari o RTF)
    if file_bytes.startswith(b"\xd0\xcf\x11\xe0"):
        try:
            # Extracció de cadenes UTF-16LE i ASCII llegibles dins contenidor OLE2 .doc
            utf16_matches = re.findall(rb"(?:[\x20-\x7e\xc0-\xff]\x00){4,}", file_bytes)
            chunks = [m.decode("utf-16le", errors="ignore").strip() for m in utf16_matches]
            ascii_matches = re.findall(rb"[\x20-\x7e\n\r\t]{6,}", file_bytes)
            chunks.extend(m.decode("latin-1", errors="ignore").strip() for m in ascii_matches)
            joined = "\n".join(c for c in chunks if c)
            if joined.strip():
                return joined.strip()
        except Exception:
            pass

    # 4. Fitxers de text pla, Markdown (.md, .txt, .doc textual) o UTF-8 directe
    try:
        decoded = file_bytes.decode("utf-8")
        keywords = (
            "total", "nif", "cif", "dni", "nie", "albarà", "albara", "data", "litres", "eur", "factura",
            "matricula", "matrícula", "bastidor", "vin", "vehicle", "vehiculo", "marca", "model", "modelo", "itv", "permis", "permiso", "dgt",
            "assegurança", "asseguranca", "polissa", "pòlissa", "seguro", "póliza", "poliza", "cobertura", "asseguradora", "aseguradora", "companyia",
            "reparacio", "reparació", "manteniment", "oli", "taller",
            "nom", "nombre", "cognoms", "apellidos", "operari", "treballador", "carnet", "prl", "cap",
            "naixement", "nacimiento", "caducitat", "caducidad", "validesa", "vigencia", "vigència",
            "telefon", "telèfon", "email", "correu", "especialitat", "contracte", "seguretat social", "tgss"
        )
        if (
            fname_lower.endswith((".md", ".txt", ".markdown", ".csv", ".doc", ".docx"))
            or any(w in decoded.lower() for w in keywords)
            or ("\n" in decoded and "\x00" not in decoded)
            or ("\x00" not in decoded and len(decoded.strip()) >= 4)
        ):
            return decoded.strip()
    except Exception:
        pass

    # 5. Si és una imatge (.jpg, .png, .webp) amb comentaris/tEXt/EXIF/XMP incrustats
    is_webp = file_bytes.startswith(b"RIFF") and file_bytes[8:12] == b"WEBP"
    if file_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG")) or is_webp:
        try:
            latin_text = file_bytes.decode("latin-1", errors="ignore")
            m_txt = re.findall(r"[A-Za-zÀ-ÿ0-9_:\-\./\s,@\+€%]{10,}", latin_text)
            receipt_keywords = (
                "nif", "cif", "dni", "nom", "cognoms", "carnet", "prl", "caducitat",
                "permis", "permiso", "titular", "total", "import", "importe", "base",
                "iva", "eur", "proveidor", "vendor", "repsol", "cepsa", "galp",
                "ferreteria", "adblue", "diesel", "dièsel", "gasoil", "gasoleo",
                "comprador", "client", "confidence", "data", "fecha",
            )
            filtered = [
                seg.strip()
                for seg in m_txt
                if any(k in seg.lower() for k in receipt_keywords)
            ]
            if filtered:
                return "\n".join(filtered)
        except Exception:
            pass

    return ""


_OCR_MAX_TEXT_CHARS = 12000
_VISION_MODEL_HINTS = (
    "-vl-",
    "vl-",
    "-vl",
    "vision",
    "llava",
    "pixtral",
    "minicpm",
    "internvl",
    "gemma-3",
)


def _es_model_visio(model_id: str) -> bool:
    low = (model_id or "").lower()
    return any(h in low for h in _VISION_MODEL_HINTS)


_EINA_REF_PREFIXES = (
    "EIN-",
    "EINA-",
    "HER-",
    "HERR-",
    "TOOL-",
    "TLL-",
)

_EINA_KEYWORDS = (
    "eina",
    "eines",
    "herramienta",
    "pinça",
    "pinca",
    "clau",
    "llave",
    "tornavís",
    "tornavis",
    "destornill",
    "atornill",
    "càmera",
    "camera",
    "mesurador",
    "pelacables",
    "arnès",
    "arnes",
    "trepant",
    "radial",
    "bomba",
    "manòmet",
    "manomet",
    "manoreductor",
    "detector",
    "bàscula",
    "bascula",
    "tallatub",
    "doblegadora",
    "aveixocad",
    "abocardad",
    "avellanad",
    "crimpador",
    "premsatub",
    "soldadura",
    "oxigas",
    "amperimètric",
    "amperimetric",
    "termogràfic",
    "termografic",
    "multímetre",
    "multimetre",
    "vacuòmet",
    "vacuomet",
    "termòmet",
    "termomet",
    "anemòm",
    "anemom",
    "nivell",
    "serra",
    "premsa",
    "alicate",
    "martell",
    "xerrac",
    "llima",
    "calibre",
    "calibrador",
    "flexòmetre",
    "esmeriladora",
    "pistola",
    "bufador",
    "recuperador",
    "analitzador",
    "comprovador",
    "extractor",
    "sonda",
    "escàner",
    "làser",
    "laser",
)

_MATERIAL_CONSUMIBLE_KEYWORDS = (
    "aïllament",
    "aillament",
    "aislamiento",
    "filtre",
    "filtro",
    "gas ",
    "refrigerant",
    "tub de ",
    "tubo de ",
    "cable",
    "cinta ",
    "cargol",
    "tornillo",
    "racor",
    "colze",
    "codo ",
    "manguit",
    "vàlvula",
    "valvula",
    "junta ",
    "silicona",
    "cola ",
    "ampolla",
    "botella",
    "rotlle",
    "rollo",
    "barra ",
    "bobina",
)


def _classificar_tipus_article(
    nom: str,
    ref: str = "",
    raw_tipus: Optional[str] = None,
) -> str:
    """Classifica deterministament si una línia d'albarà és `EINA` o `MATERIAL`."""
    ref_up = str(ref or "").strip().upper()
    if any(ref_up.startswith(pref) for pref in _EINA_REF_PREFIXES):
        return "EINA"
    haystack = f"{nom} {ref}".lower()
    if any(k in haystack for k in _EINA_KEYWORDS):
        return "EINA"
    # Evitar que una classificació errònia de l'LLM ("E") marqui consumibles evidents com a EINA
    if any(k in haystack for k in _MATERIAL_CONSUMIBLE_KEYWORDS):
        return "MATERIAL"
    t_up = str(raw_tipus or "").strip().upper()
    if t_up in ("E", "EINA", "EINES", "TOOL", "HERRAMIENTA"):
        return "EINA"
    return "MATERIAL"


def _parse_float_segur(val: Any, default: float = 0.0) -> float:
    """Converteix nombres amb coma o punt europeu ('1.410,50 €', '5%') a float segur."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or s.lower() in ("null", "none", "n/a", "-"):
        return default
    s = re.sub(r"[^\d,.\-]", "", s)
    if not s:
        return default
    if "," in s and "." in s:
        # Format europeu 1.410,50 -> 1410.50
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return default


def _netejar_valor_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("null", "none", "n/a", "nil"):
        return None
    return s


def _reparar_json_truncat(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parseja un JSON d'OCR i, si ha quedat truncat al final d'un array, rescata les línies completes."""
    start = raw_text.find("{")
    if start < 0:
        return None
    candidate = raw_text[start:].strip()
    # 1. Intent directe sobre el bloc balancejat {...}
    end = candidate.rfind("}")
    if end > 0:
        try:
            parsed = json.loads(candidate[: end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 2. Rescat estricte si la resposta s'ha truncat dins `"linies":[...`
    linies_pos = candidate.find('"linies"')
    if linies_pos > 0:
        arr_start = candidate.find("[", linies_pos)
        if arr_start > 0:
            # Cercar l'últim element complet dins `"linies"` (tancat per `]` o `}`)
            in_str = False
            esc = False
            depth = 0
            last_item_end = -1
            for idx in range(arr_start + 1, len(candidate)):
                ch = candidate[idx]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch in ("[", "{"):
                    depth += 1
                elif ch in ("]", "}"):
                    if depth == 1:
                        last_item_end = idx
                        depth = 0
                    elif depth > 1:
                        depth -= 1
                    else:
                        break
            if last_item_end > arr_start:
                repaired = candidate[: last_item_end + 1] + "]}"
                try:
                    parsed = json.loads(repaired)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    pass
    return None


def _detectar_clip_contingut_pagina(page: Any) -> Optional[Any]:
    """Detecta la caixa útil amb tinta d'una pàgina escanejada per retallar marges blancs sobrants."""
    try:
        import pymupdf

        rect = page.rect
        if rect.width <= 0 or rect.height <= 0:
            return None
        probe_scale = min(1.0, 240.0 / max(float(rect.width), float(rect.height), 1.0))
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(probe_scale, probe_scale),
            colorspace=pymupdf.csGRAY,
            alpha=False,
        )
        w, h = pix.width, pix.height
        if w < 20 or h < 20:
            return None
        samples = pix.samples
        # Un píxel amb luminància < 230 indica tinta/contingut (no paper blanc ni ombra suau)
        min_x, min_y = w, h
        max_x, max_y = -1, -1
        for y in range(h):
            row_start = y * w
            row = samples[row_start : row_start + w]
            # Saltar files completament blanques ràpidament
            if min(row) >= 230:
                continue
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
            for x, px in enumerate(row):
                if px < 230:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
        if max_x <= min_x or max_y <= min_y:
            return None
        pad_x = max(4, int(w * 0.03))
        pad_y = max(4, int(h * 0.03))
        x0 = max(0, min_x - pad_x)
        y0 = max(0, min_y - pad_y)
        x1 = min(w, max_x + pad_x)
        y1 = min(h, max_y + pad_y)
        area_ratio = ((x1 - x0) * (y1 - y0)) / float(w * h)
        # Només retallar si realment eliminem >= 12% de marge blanc
        if area_ratio >= 0.88:
            return None
        inv = 1.0 / probe_scale
        return pymupdf.Rect(
            rect.x0 + x0 * inv,
            rect.y0 + y0 * inv,
            rect.x0 + x1 * inv,
            rect.y0 + y1 * inv,
        ) & rect
    except Exception:
        return None


def _preparar_imatge_ocr_b64(
    file_bytes: bytes,
    *,
    max_side: int = 1008,
    jpg_quality: int = 76,
) -> Optional[str]:
    """Converteix una pàgina PDF o foto (JPEG/PNG/WEBP) a JPEG compacte <= max_side px en base64.

    Retalla marges blancs sobrants i ajusta la mida a múltiples òptims de 28 px (1008 px per defecte)
    per minimitzar tokens de visió a Qwen2.5-VL sense perdre llegibilitat de xifres ni referències.
    """
    if not file_bytes:
        return None

    filetype: Optional[str] = None
    if file_bytes.startswith(b"%PDF"):
        filetype = "pdf"
    elif file_bytes.startswith(b"\xff\xd8\xff"):
        filetype = "jpeg"
    elif file_bytes.startswith(b"\x89PNG"):
        filetype = "png"
    elif file_bytes.startswith(b"RIFF") and file_bytes[8:12] == b"WEBP":
        filetype = "webp"
    elif file_bytes.startswith((b"BM", b"II*\x00", b"MM\x00*")):
        filetype = "bmp" if file_bytes.startswith(b"BM") else "tiff"

    if filetype:
        try:
            import pymupdf

            doc = pymupdf.open(stream=file_bytes, filetype=filetype)
            try:
                if len(doc) > 0:
                    page = doc[0]
                    clip = _detectar_clip_contingut_pagina(page)
                    target_rect = clip if clip is not None and not clip.is_empty else page.rect
                    longest = max(float(target_rect.width), float(target_rect.height), 1.0)
                    if filetype == "pdf":
                        scale = min(1.5, max_side / longest)
                    else:
                        scale = min(1.0, max_side / longest)
                    mat = pymupdf.Matrix(scale, scale)
                    pix = page.get_pixmap(matrix=mat, clip=target_rect, alpha=False)
                    jpg_bytes = pix.tobytes("jpeg", jpg_quality=jpg_quality)
                    return base64.b64encode(jpg_bytes).decode("utf-8")
            finally:
                doc.close()
        except Exception as exc:
            logger.debug("No s'ha pogut redimensionar imatge OCR amb PyMuPDF (%s): %s", filetype, exc)

    if len(file_bytes) <= 2 * 1024 * 1024:
        return base64.b64encode(file_bytes).decode("utf-8")
    return None


def _detectar_filetype_pymupdf(file_bytes: bytes) -> Optional[str]:
    if not file_bytes:
        return None
    if file_bytes.startswith(b"%PDF"):
        return "pdf"
    if file_bytes.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if file_bytes.startswith(b"\x89PNG"):
        return "png"
    if file_bytes.startswith(b"RIFF") and file_bytes[8:12] == b"WEBP":
        return "webp"
    if file_bytes.startswith((b"BM", b"II*\x00", b"MM\x00*")):
        return "bmp" if file_bytes.startswith(b"BM") else "tiff"
    return None


def _extreure_ocr_pymupdf_local(
    file_bytes: bytes,
    *,
    max_pages: int = 3,
    dpi: int = 220,
) -> Tuple[str, List[Tuple[float, List[Any]]]]:
    """Executa OCR natiu PyMuPDF+Tesseract 100% en RAM (sense disc Hetzner) per PDFs escanejats i fotos.

    Retorna `(text_complet, [(alcada_pagina, words), ...])`. Si Tesseract no està instal·lat,
    retorna `("", [])` en <1ms per degradar netament cap a la IA local Vision.
    """
    filetype = _detectar_filetype_pymupdf(file_bytes)
    if not filetype:
        return "", []
    try:
        import pymupdf

        tessdata_dir = pymupdf.get_tessdata()
        if not tessdata_dir or not os.path.isdir(tessdata_dir):
            return "", []
        available = [
            lang
            for lang in ("cat", "spa", "eng")
            if os.path.isfile(os.path.join(tessdata_dir, f"{lang}.traineddata"))
        ]
        lang_str = "+".join(available) if available else "eng"
    except Exception:
        return "", []

    doc = None
    try:
        import pymupdf

        doc = pymupdf.open(stream=file_bytes, filetype=filetype)
        texts: List[str] = []
        pages_words: List[Tuple[float, List[Any]]] = []
        for idx in range(min(len(doc), max_pages)):
            page = doc[idx]
            tp = page.get_textpage_ocr(
                flags=0,
                language=lang_str,
                dpi=dpi,
                full=True,
                tessdata=tessdata_dir,
            )
            page_txt = page.get_text("text", textpage=tp) or ""
            if page_txt.strip():
                texts.append(page_txt.strip())
            words = page.get_text("words", textpage=tp) or []
            pages_words.append((float(page.rect.height), list(words)))
        return "\n".join(texts).strip(), pages_words
    except Exception as exc:
        logger.debug("OCR local PyMuPDF+Tesseract no aplicable (%s): %s", filetype, exc)
        return "", []
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _normalitzar_token_header_taula(word: str) -> str:
    clean = re.sub(r"[^a-zA-ZÀ-ÿ]", "", str(word or "")).upper()
    return (
        clean.replace("À", "A")
        .replace("È", "E")
        .replace("É", "E")
        .replace("Í", "I")
        .replace("Ò", "O")
        .replace("Ó", "O")
        .replace("Ú", "U")
        .replace("Ï", "I")
        .replace("Ü", "U")
    )


def _extreure_linies_columnars_des_de_paraules(
    pages_words: List[Tuple[float, List[Any]]],
) -> List[Dict[str, Any]]:
    """Extreu línies d'albarà/factura des de caixes de paraules `(x0, y0, x1, y1, word)` de PyMuPDF o Tesseract."""
    linies: List[Dict[str, Any]] = []
    num_re = r"\d+(?:\.\d{3})*(?:[.,]\d+)?"
    unit_re = (
        r"(?:uds?\.?|un\.?|uts?\.?|unitats?|unidades?|kit|kits|par|parells?|bob\.?|bobines?|"
        r"rotlles?|rollos?|barres?|barras?|ampolles?|botellas?|m\.?|mts?\.?|ml|cm|mm|kg|g|"
        r"l\.?|litres?|litros?|joc|jocs|u\.?|bid\.?|pcs|capsa|capses|caixes?|cajas?|pack|packs)"
    )
    curr_re = r"(?:€|eur\.?|¤|·|\?)(?:/[a-z]{1,4})?"

    # 4 columnes numèriques al final: qtat [unit] preu [€] [-]dte[%] total [€]
    pat_4col = re.compile(
        rf"(?P<qtat>{num_re})\s*(?:{unit_re})?\s+"
        rf"(?P<preu>{num_re})\s*(?:{curr_re})?\s+"
        rf"-?\s*(?P<dte>{num_re})\s*%?\s+"
        rf"(?P<total>{num_re})\s*(?:{curr_re})?\s*$",
        re.IGNORECASE,
    )
    # 3 columnes numèriques amb '%' explícit al final: qtat [unit] preu [€] [-]dte%
    pat_3col_dte = re.compile(
        rf"(?P<qtat>{num_re})\s*(?:{unit_re})?\s+"
        rf"(?P<preu>{num_re})\s*(?:{curr_re})?\s+"
        rf"-?\s*(?P<dte>{num_re})\s*%\s*$",
        re.IGNORECASE,
    )
    # 3 columnes numèriques sense '%': qtat [unit] preu [€] col3 [€] (total o dte)
    pat_3col = re.compile(
        rf"(?P<qtat>{num_re})\s*(?:{unit_re})?\s+"
        rf"(?P<preu>{num_re})\s*(?:{curr_re})?\s+"
        rf"(?P<col3>{num_re})\s*(?:{curr_re})?\s*$",
        re.IGNORECASE,
    )
    # 2 columnes numèriques: qtat [unit] preu [€]
    pat_2col = re.compile(
        rf"(?P<qtat>{num_re})\s*(?:{unit_re})?\s+"
        rf"(?P<preu>{num_re})\s*(?:{curr_re})?\s*$",
        re.IGNORECASE,
    )
    # Albarà sense valoració: codi + descripció + quantitat + unitat EXACTAMENT al final de línia
    unpriced_pat = re.compile(
        rf"^(?P<code>[A-Z0-9]{{2,8}}(?:[-/][A-Z0-9]{{2,8}})+)\s+(?P<nom>.+?)\s+"
        rf"(?P<qtat>{num_re})\s*(?:{unit_re})\s*$",
        re.IGNORECASE,
    )

    skip_non_item_re = re.compile(
        r"^(?:IBAN|COMPTE|CUENTA|PAGAMENT|PAGO|CIF|NIF|DNI|TEL|TELF|EMAIL|CORREU|"
        r"ADRE[ÇC]A|DIRECCI[ÓO]N|BASE\s+IMPOSABLE|SUBTOTAL|IMPORT\s+TOTAL|TOTAL\b|"
        r"IVA\b|DATA\b|FECHA\b|PROVE[ÏI]DOR|CLIENT\b|FACTURA\b|ALBAR[ÀA]\b|OBSERVACIONS\b)",
        re.IGNORECASE,
    )
    footer_line_re = re.compile(
        r"^(?:OBSERVACIONS\b|SUBTOTAL\b|BASE\s+IMPOSABLE\b|IMPORT\s+TOTAL\b|TOTAL\b|IBAN\b|FORMA\s+DE\s+PAG)",
        re.IGNORECASE,
    )
    header_tokens = {
        "CODI", "CODIGO", "REF", "REFERENCIA", "ARTICLE", "ARTICULO",
        "DESCRIPCIO", "DESCRIPCION", "CONCEPTE", "CONCEPTO", "PRODUCTE",
    }

    for page_h, words in pages_words:
        if not words:
            continue
        header_y = next(
            (w[1] for w in words if _normalitzar_token_header_taula(w[4]) in header_tokens),
            120.0,
        )
        all_words = sorted([w for w in words if w[1] > header_y + 8], key=lambda w: (w[1], w[0]))

        lines_grouped: List[Tuple[float, str]] = []
        curr_line: List[Any] = []
        curr_y: Optional[float] = None
        for w in all_words:
            if curr_y is None or abs(w[1] - curr_y) < 7:
                curr_line.append(w)
                curr_y = w[1] if curr_y is None else (curr_y + w[1]) / 2
            else:
                curr_line.sort(key=lambda x: x[0])
                lines_grouped.append((curr_y, " ".join([str(x[4]) for x in curr_line])))
                curr_line = [w]
                curr_y = w[1]
        if curr_line and curr_y is not None:
            curr_line.sort(key=lambda x: x[0])
            lines_grouped.append((curr_y, " ".join([str(x[4]) for x in curr_line])))

        unconsumed_desc = ""
        for y, lstr in lines_grouped:
            stripped = lstr.strip()
            if not stripped:
                continue
            if y > header_y + 30 and footer_line_re.match(stripped):
                break
            if y > max(page_h - 10.0, 700.0):
                break
            if skip_non_item_re.match(stripped):
                unconsumed_desc = ""
                continue

            qtat: Optional[float] = None
            preu: Optional[float] = None
            dte = 0.0
            match_start: Optional[int] = None

            m4 = pat_4col.search(stripped)
            if m4:
                qtat = _parse_float_segur(m4.group("qtat"), 1.0)
                preu = _parse_float_segur(m4.group("preu"), 0.0)
                dte_cand = _parse_float_segur(m4.group("dte"), 0.0)
                dte = dte_cand if 0.0 <= dte_cand <= 100.0 else 0.0
                match_start = m4.start()
            else:
                m3d = pat_3col_dte.search(stripped)
                if m3d:
                    qtat = _parse_float_segur(m3d.group("qtat"), 1.0)
                    preu = _parse_float_segur(m3d.group("preu"), 0.0)
                    dte_cand = _parse_float_segur(m3d.group("dte"), 0.0)
                    dte = dte_cand if 0.0 <= dte_cand <= 100.0 else 0.0
                    match_start = m3d.start()
                else:
                    m3 = pat_3col.search(stripped)
                    if m3:
                        qtat = _parse_float_segur(m3.group("qtat"), 1.0)
                        preu = _parse_float_segur(m3.group("preu"), 0.0)
                        col3 = _parse_float_segur(m3.group("col3"), 0.0)
                        expected_tot = qtat * preu
                        # Si col3 coincideix amb qtat*preu és el subtotal de línia (no un descompte)
                        if expected_tot > 0 and abs(expected_tot - col3) <= max(0.10, 0.02 * expected_tot):
                            dte = 0.0
                        elif 0.0 < col3 <= 100.0 and not re.search(rf"{re.escape(m3.group('col3'))}\s*(?:€|eur)", stripped, re.IGNORECASE):
                            dte = col3
                        match_start = m3.start()
                    else:
                        m2 = pat_2col.search(stripped)
                        if m2:
                            qtat = _parse_float_segur(m2.group("qtat"), 1.0)
                            preu = _parse_float_segur(m2.group("preu"), 0.0)
                            dte = 0.0
                            match_start = m2.start()

            if match_start is not None and qtat is not None and preu is not None:
                pre_text = stripped[:match_start].strip()
                if unconsumed_desc:
                    pre_text = f"{unconsumed_desc} {pre_text}".strip()
                    unconsumed_desc = ""

                code_m = re.search(r"\b([A-Z0-9]{2,8}(?:-[A-Z0-9]{2,8})+)\b", pre_text)
                if code_m:
                    code = code_m.group(1)
                    nom = re.sub(rf"\b{re.escape(code)}\b", "", pre_text).strip()
                    nom = re.sub(r"\s+", " ", nom)
                else:
                    tokens = pre_text.split()
                    if len(tokens) >= 2 and tokens[0].endswith("-"):
                        code = tokens[0] + tokens[1]
                        nom = " ".join(tokens[2:])
                    elif tokens:
                        code = tokens[0]
                        nom = " ".join(tokens[1:])
                    else:
                        code = f"ART-{len(linies)+1:03d}"
                        nom = "Article de Material"

                if not nom:
                    nom = f"Material {code}"
                linies.append(
                    {
                        "referencia": code,
                        "nom": nom,
                        "quantitat": qtat if qtat > 0 else 1.0,
                        "preu": preu,
                        "descompte_percent": dte,
                        "tipus": _classificar_tipus_article(nom, code),
                    }
                )
            else:
                unpriced_m = unpriced_pat.match(stripped)
                if unpriced_m and "€" not in stripped and "eur" not in stripped.lower():
                    code_u = unpriced_m.group("code").strip()
                    nom_u = unpriced_m.group("nom").strip()
                    q_u = _parse_float_segur(unpriced_m.group("qtat"), 1.0)
                    linies.append(
                        {
                            "referencia": code_u,
                            "nom": nom_u,
                            "quantitat": q_u if q_u > 0 else 1.0,
                            "preu": 0.0,
                            "descompte_percent": 0.0,
                            "tipus": _classificar_tipus_article(nom_u, code_u),
                        }
                    )
                    unconsumed_desc = ""
                else:
                    unconsumed_desc = stripped
    return linies


async def _resoldre_model_ocr_actiu(
    target_key: str,
    *,
    has_image: bool,
    vision_model_override: str,
    chat_model_override: str,
) -> str:
    """Selecciona el model òptim ja carregat al LM Studio local per evitar recàrregues JIT lentes."""
    default_vision = str(getattr(settings, "LM_STUDIO_VISION_MODEL", "qwen2.5-vl-7b-instruct") or "qwen2.5-vl-7b-instruct")

    loaded_models: List[str] = []
    try:
        status_info = await vault_tunnel_broker.get_status(target_key)
        health = status_info.get("health") if isinstance(status_info, dict) else {}
        raw_models = health.get("models") if isinstance(health, dict) else []
        if isinstance(raw_models, list):
            loaded_models = [str(m).strip() for m in raw_models if m and str(m).strip()]
    except Exception:
        loaded_models = []

    if not loaded_models:
        return vision_model_override or default_vision

    chat_models = [m for m in loaded_models if "embed" not in m.lower()]
    if not chat_models:
        chat_models = loaded_models

    def _match_loaded(candidate: str) -> Optional[str]:
        if not candidate:
            return None
        cand_low = candidate.strip().lower()
        for m in chat_models:
            if m.lower() == cand_low:
                return m
        return None

    if has_image:
        matched_vis = _match_loaded(vision_model_override)
        if matched_vis:
            return matched_vis
        vision_loaded = [m for m in chat_models if _es_model_visio(m)]
        if vision_loaded:
            return vision_loaded[0]
        return chat_models[0]

    # Text-only (PDF digital): prioritzar model ja carregat (xat ràpid abans que forçar càrrega JIT d'un VL)
    matched_chat = _match_loaded(chat_model_override)
    if matched_chat:
        return matched_chat
    matched_vis = _match_loaded(vision_model_override)
    if matched_vis:
        return matched_vis
    text_only = [m for m in chat_models if not _es_model_visio(m)]
    if text_only:
        return text_only[0]
    return chat_models[0]


async def _cridar_ia_vision(
    prompt_sistema: str,
    text_contingut: str = "",
    imatge_b64: Optional[str] = None,
    max_tokens: int = 2000,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
    empresa_id: Optional[str | uuid.UUID] = None,
) -> Optional[Dict[str, Any]]:
    """Crida el node local dedicat de l'empresa via Túnel WSS Únic (Zero fallback a Hetzner)."""
    emp_target_str: Optional[str] = str(empresa_id) if empresa_id is not None else extract_wss_tunnel_target(node_ia_url)
    if not emp_target_str:
        logger.info("Empresa sense túnel WSS d'IA dedicat actiu. Zero egress d'IA a Hetzner (Constitució §2.V).")
        return None

    try:
        target_key = empresa_target_key(emp_target_str)
    except ValueError:
        return None

    if not await vault_tunnel_broker.is_online(target_key):
        logger.info("Túnel WSS fora de línia per a OCR (%s). S'aplica extracció directa.", target_key)
        return None

    # Resoldre models del Harness sobirà (`Copilot.md`) al PC amb fallback segur
    vision_model_override = ""
    chat_model_override = ""
    try:
        from app.services.copilot.sovereign_loader import load_harness_optional

        harness = await load_harness_optional(uuid.UUID(emp_target_str))
        if harness is not None:
            vision_model_override = harness.effective_vision_model
            chat_model_override = harness.effective_chat_model
    except Exception as exc:
        logger.warning(
            "No s'ha pogut resoldre llm_vision_model del Harness sobirà (empresa=%s), s'aplica fallback: %s",
            emp_target_str,
            exc,
        )

    model_name = await _resoldre_model_ocr_actiu(
        target_key,
        has_image=bool(imatge_b64),
        vision_model_override=vision_model_override,
        chat_model_override=chat_model_override,
    )

    text_segur = (text_contingut or "").strip()
    if len(text_segur) > _OCR_MAX_TEXT_CHARS:
        head_n = int(_OCR_MAX_TEXT_CHARS * 0.75)
        tail_n = _OCR_MAX_TEXT_CHARS - head_n
        text_segur = f"{text_segur[:head_n]}\n[...]\n{text_segur[-tail_n:]}"

    user_content: Any = text_segur
    if imatge_b64:
        user_content = [
            {"type": "text", "text": text_segur or "Extreu les dades estructurades d'aquest document en format JSON."},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{imatge_b64}"}},
        ]

    base_payload: Dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": prompt_sistema},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "_sevalor_priority": "LOW",
    }
    payload = apply_qwen3_no_think_payload(model_name, base_payload)
    rpc_timeout = 240.0 if imatge_b64 else 120.0

    def _parse_llm_json(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        content_net, hit_len, reasoning_only = extract_choice_content_and_meta(data)
        if not content_net:
            choices = data.get("choices", [])
            if choices and isinstance(choices[0], dict):
                raw_content = str((choices[0].get("message") or {}).get("content") or "").strip()
                content_net = strip_think(raw_content)
        if not content_net:
            if reasoning_only or hit_len:
                logger.info(
                    "Resposta OCR IA buida per truncament/reasoning (model=%s, hit_length=%s, reasoning_only=%s).",
                    payload.get("model"),
                    hit_len,
                    reasoning_only,
                )
            return None
        return _reparar_json_truncat(content_net)

    try:
        data = await vault_tunnel_broker.call_llm_chat(target_key, payload, timeout=rpc_timeout)
        parsed = _parse_llm_json(data)
        if parsed is not None:
            return parsed
    except VaultTunnelRemoteError as e:
        if e.code != "LLM_OFFLINE" and e.status_code in (400, 404, 422):
            # Reintent net sense chat_template_kwargs i/o resolent model viu carregat a LM Studio
            try:
                retry_payload = dict(base_payload)
                retry_payload.pop("chat_template_kwargs", None)
                try:
                    m_res = await vault_tunnel_broker.call_llm_models(target_key, timeout=4.0)
                    loaded = [
                        str(m.get("id")).strip()
                        for m in (m_res.get("data") or [])
                        if isinstance(m, dict) and m.get("id")
                    ]
                    chat_m = [m for m in loaded if "embed" not in m.lower()]
                    if chat_m:
                        if imatge_b64:
                            vis_m = [m for m in chat_m if _es_model_visio(m)]
                            retry_payload["model"] = vis_m[0] if vis_m else chat_m[0]
                        else:
                            txt_m = [m for m in chat_m if not _es_model_visio(m)]
                            retry_payload["model"] = txt_m[0] if txt_m else chat_m[0]
                except Exception:
                    pass
                data_retry = await vault_tunnel_broker.call_llm_chat(
                    target_key, retry_payload, timeout=min(rpc_timeout, 95.0)
                )
                parsed_retry = _parse_llm_json(data_retry)
                if parsed_retry is not None:
                    return parsed_retry
            except Exception as inner_e:
                logger.info(
                    "Reintent OCR via WSS fallit (%s). S'aplica extracció directa.",
                    inner_e,
                )
                return None
        logger.info("Node d'IA local via WSS no disponible per a OCR (%s). S'aplica extracció directa.", e)
    except (VaultTunnelError, Exception) as e:
        logger.info("Node d'IA local via WSS no disponible per a OCR (%s). S'aplica extracció directa.", e)

    return None


@dataclass
class OcrInputBundle:
    """Resultat unificat de la Capa 1 d'ingesta OCR (text natiu, Tesseract en RAM o imatge pura)."""

    text: str = ""
    pages_words: List[Tuple[float, List[Any]]] = field(default_factory=list)
    source: str = "EMPTY"  # NATIVE_TEXT | TESSERACT_RAM | IMAGE_ONLY | EMPTY
    is_visual_file: bool = False
    ocr_ms: int = 0

    @property
    def has_usable_text(self) -> bool:
        return self.source in ("NATIVE_TEXT", "TESSERACT_RAM") and bool(self.text.strip())


def _te_text_ocr_usable(text: str, *, min_chars: int = 40) -> bool:
    """Valida que el text OCR té densitat alfanumèrica real i no és soroll/metadades EXIF."""
    clean = (text or "").strip()
    if len(clean) < min_chars:
        return False
    non_ws = [c for c in clean if not c.isspace()]
    if not non_ws:
        return False
    alnum = sum(1 for c in non_ws if c.isalnum())
    return (alnum / len(non_ws)) >= 0.35


async def _preparar_contingut_ocr(
    file_bytes: bytes,
    filename: Optional[str] = None,
) -> OcrInputBundle:
    """Capa 1 unificada per a TOTS els extractors OCR (albarans, operaris, vehicles, proveïdors, tiquets).

    1. Text natiu embegut (PDF digital amb caixes de paraules, DOCX, DOC, TXT/MD/CSV).
    2. Si és PDF escanejat o imatge (JPG/PNG/WEBP/TIFF/BMP) sense text seleccionable (<80 chars),
       executa PyMuPDF+Tesseract natiu 100% en RAM dins `asyncio.to_thread` (~1-2s).
    3. Si no hi ha text usable (foto manuscrita/borrosa o Tesseract absent), marca `IMAGE_ONLY`
       per escalar directament a Vision local (sense confondre 15 bytes d'EXIF amb text seleccionable).
    """
    t0 = time.perf_counter()
    if not file_bytes:
        return OcrInputBundle()

    filetype = _detectar_filetype_pymupdf(file_bytes)
    is_visual = filetype is not None
    native_text = _extreure_text_de_fitxer(file_bytes, filename=filename)

    # Per a PDFs digitals, capturar també les caixes de paraules en una sola passada
    native_pages_words: List[Tuple[float, List[Any]]] = []
    if filetype == "pdf" and len(native_text.strip()) >= 40:
        try:
            import pymupdf

            doc_pdf = pymupdf.open(stream=file_bytes, filetype="pdf")
            try:
                for page_idx in range(len(doc_pdf)):
                    page = doc_pdf[page_idx]
                    native_pages_words.append((float(page.rect.height), list(page.get_text("words") or [])))
            finally:
                doc_pdf.close()
        except Exception as exc:
            logger.debug("No s'han pogut llegir word boxes del PDF digital: %s", exc)

    # Fitxer no visual (TXT, MD, DOCX, DOC, CSV): qualsevol text natiu és la font real
    if not is_visual:
        source = "NATIVE_TEXT" if native_text.strip() else "EMPTY"
        return OcrInputBundle(
            text=native_text,
            pages_words=[],
            source=source,
            is_visual_file=False,
            ocr_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Fitxer visual (PDF digital amb text seleccionable real >= 80 caràcters)
    if filetype == "pdf" and len(native_text.strip()) >= 80:
        return OcrInputBundle(
            text=native_text,
            pages_words=native_pages_words,
            source="NATIVE_TEXT",
            is_visual_file=True,
            ocr_ms=int((time.perf_counter() - t0) * 1000),
        )

    # PDF escanejat o imatge (JPG/PNG/WEBP/TIFF/BMP): intentar Tesseract en RAM via PyMuPDF
    ocr_text, ocr_pages_words = await asyncio.to_thread(_extreure_ocr_pymupdf_local, file_bytes)
    if _te_text_ocr_usable(ocr_text, min_chars=40):
        return OcrInputBundle(
            text=ocr_text,
            pages_words=ocr_pages_words,
            source="TESSERACT_RAM",
            is_visual_file=True,
            ocr_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Si era un PDF curt (40-79 chars) o imatge amb metadades incrustades útils però sense Tesseract
    if filetype == "pdf" and native_text.strip():
        return OcrInputBundle(
            text=native_text,
            pages_words=native_pages_words,
            source="NATIVE_TEXT",
            is_visual_file=True,
            ocr_ms=int((time.perf_counter() - t0) * 1000),
        )

    return OcrInputBundle(
        text=native_text,
        pages_words=[],
        source="IMAGE_ONLY",
        is_visual_file=True,
        ocr_ms=int((time.perf_counter() - t0) * 1000),
    )


def _extreure_linies_text_pla(text: str) -> List[Dict[str, Any]]:
    """Intent C: Parser determinista línia per línia sobre text pla (DOCX/TXT/OCR sense coordenades)."""
    if not text or not text.strip():
        return []
    pseudo_words: List[Any] = []
    y_cursor = 140.0
    for raw_line in text.splitlines():
        line_clean = raw_line.strip()
        if not line_clean:
            continue
        x_cursor = 40.0
        for tok in line_clean.split():
            pseudo_words.append((x_cursor, y_cursor, x_cursor + len(tok) * 5.0, y_cursor + 10.0, tok))
            x_cursor += max(30.0, len(tok) * 6.0 + 10.0)
        y_cursor += 16.0
    if not pseudo_words:
        return []
    return _extreure_linies_columnars_des_de_paraules([(y_cursor + 40.0, pseudo_words)])


async def _invocar_llm_ocr_estrategic(
    *,
    prompt_sistema: str,
    bundle: OcrInputBundle,
    file_bytes: bytes,
    max_tokens: int = 1200,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
    empresa_id: Optional[str | uuid.UUID] = None,
    validator: Optional[Callable[[Dict[str, Any]], bool]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Capa 3 unificada d'invocació al Copilot local via WSS (Text-first -> Vision fallback).

    - Si `bundle.has_usable_text` (PDF digital o Tesseract net): crida primer en mode TEXT-ONLY
      (evita >900 tokens de visió i usa el model de xat ràpid).
    - Si venia de `TESSERACT_RAM` i el text OCR no ha estat suficient (`validator` fals o None),
      escala automàticament a Vision amb imatge retallada (`max_side=896`).
    - Si `bundle.source == "IMAGE_ONLY"`: invoca directament Vision amb imatge retallada.
    """
    if not node_ia_url and empresa_id is None:
        return None, None

    if bundle.has_usable_text:
        ai_txt = await _cridar_ia_vision(
            prompt_sistema,
            bundle.text,
            None,
            max_tokens=max_tokens,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            empresa_id=empresa_id,
        )
        if ai_txt is not None and (validator is None or validator(ai_txt)):
            return ai_txt, "LLM_TEXT"
        # Si el text venia d'un escaneig Tesseract sorollós i text-only no ha pogut resoldre, escalar a Vision
        if bundle.source == "TESSERACT_RAM" and bundle.is_visual_file and file_bytes:
            b64_esc = _preparar_imatge_ocr_b64(file_bytes, max_side=896, jpg_quality=75)
            if b64_esc:
                ai_vis = await _cridar_ia_vision(
                    prompt_sistema,
                    "",
                    b64_esc,
                    max_tokens=max_tokens,
                    node_ia_url=node_ia_url,
                    vault_token=vault_token,
                    empresa_id=empresa_id,
                )
                if ai_vis is not None:
                    return ai_vis, "LLM_VISION"
        return ai_txt, ("LLM_TEXT" if ai_txt is not None else None)

    if bundle.is_visual_file and file_bytes:
        b64 = _preparar_imatge_ocr_b64(file_bytes, max_side=896, jpg_quality=75)
        if b64:
            ai_vis = await _cridar_ia_vision(
                prompt_sistema,
                "",
                b64,
                max_tokens=max_tokens,
                node_ia_url=node_ia_url,
                vault_token=vault_token,
                empresa_id=empresa_id,
            )
            return ai_vis, ("LLM_VISION" if ai_vis is not None else None)

    return None, None


async def obtenir_context_ia_empresa(
    db: Any,
    empresa_id: str | uuid.UUID,
) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
    """Resol de forma uniforme `(node_ia_url, vault_token, empresa_context)` per a qualsevol endpoint OCR."""
    try:
        from sqlalchemy import select

        from app.models.models import Empresa

        emp_uuid = empresa_id if isinstance(empresa_id, uuid.UUID) else uuid.UUID(str(empresa_id))
        emp = (await db.execute(select(Empresa).where(Empresa.id == emp_uuid))).scalars().first()
        if not emp:
            return None, None, None
        empresa_context = {
            "nom": emp.nom,
            "rao_social_fiscal": emp.rao_social_fiscal,
            "nif": emp.nif,
            "adreca": emp.adreca,
            "email_facturacio": emp.email_facturacio,
        }
        node_ia_url = emp.node_ia_url if emp.node_ia_actiu else None
        return node_ia_url, emp.vault_token, empresa_context
    except Exception as exc:
        logger.debug("No s'ha pogut carregar context IA d'empresa %s: %s", empresa_id, exc)
        return None, None, None


ORDRE_JERARQUIA_CARNETS_OCR = {"AM": 1, "B": 2, "B+E": 3, "C": 4, "C+E": 5}


async def processar_ocr_document_operari(
    file_input: bytes | str,
    node_ia_url: Optional[str] = None,
    filename: Optional[str] = None,
    vault_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Extracció OCR d'un document d'operari (.md, .pdf, .jpg, .png, .txt, .doc, .docx):
    DNI/NIE, Permís de Conduir, Certificat PRL, Certificat CAP o Fitxa/Contracte RRHH.
    """
    file_bytes = b""
    if isinstance(file_input, bytes):
        file_bytes = file_input
    elif isinstance(file_input, str):
        try:
            with open(file_input, "rb") as f:
                file_bytes = f.read()
            if not filename:
                filename = file_input.rsplit("/", 1)[-1]
        except Exception as e:
            logger.warning(f"No s'ha pogut llegir el fitxer d'operari a {file_input}: {e}")

    t0 = time.perf_counter()
    hash_sha256 = hashlib.sha256(file_bytes).hexdigest() if file_bytes else ""
    bundle = await _preparar_contingut_ocr(file_bytes, filename=filename)
    text = bundle.text
    fname_lower = (filename or "").lower()
    text_lower = text.lower()

    # 1. Classificació del tipus de document de RRHH
    tipus_document = "DNI_NIE"
    if any(k in fname_lower or k in text_lower for k in ("prl", "prevenció", "prevencio", "riscos laborals", "riesgos laborales", "recurs preventiu", "grua", "alçada", "alcada", "risc elèctric", "riesgo electrico")):
        tipus_document = "CERTIFICAT_PRL"
    elif any(k in fname_lower or k in text_lower for k in ("cap", "aptitud professional", "aptitud profesional", "codi 95", "código 95", "codigo 95")) and not any(k in text_lower for k in ("permís de conduir", "permiso de conducción")):
        tipus_document = "CERTIFICAT_CAP"
    elif any(k in fname_lower or k in text_lower for k in ("carnet", "conduir", "conducción", "conduccion", "permís de conduir", "permiso de conducir", "dgt", "4b.")):
        tipus_document = "CARNET_CONDUIR"
    elif any(k in fname_lower or k in text_lower for k in ("contracte", "contrato", "tgss", "seguretat social", "seguridad social", "fitxa operari", "alta laboral", "rrhh")):
        tipus_document = "CONTRACTE_RRHH"
    elif any(k in fname_lower or k in text_lower for k in ("dni", "nie", "identitat", "identidad", "document nacional")):
        tipus_document = "DNI_NIE"

    res: Dict[str, Any] = {
        "status": ESTAT_REVISIO_MANUAL,
        "confidence": 0.0,
        "nom_fitxer": filename or f"{tipus_document.lower()}.pdf",
        "tipus_document": tipus_document,
        "hash_sha256": hash_sha256,
        "nif": None,
        "nom": None,
        "cognoms": None,
        "data_naixement": None,
        "dni_caducitat": None,
        "data_caducitat": None,
        "telefon": None,
        "email": None,
        "rol": None,
        "especialitat": None,
        "cost_hora_eur": None,
        "carnet_conduir": None,
        "carnet_caducitat": None,
        "te_cap_vigent": False,
        "cap_caducitat": None,
        "prl_certificat_vigencia": None,
        "certificats_prl": [],
    }

    if text:
        # Clean markdown bold/list markers for regex matching
        clean_text = re.sub(r"\*\*|__", "", text)

        # A. NIF / NIE (amb o sense guió: 47821948B, 47821948-B, X-1234567-L)
        nif_m = re.search(
            r"\b([0-9]{8}[-\s]?[A-Z]|[XYZ][-\s]?[0-9]{7}[-\s]?[A-Z])\b",
            clean_text.upper(),
        )
        if nif_m:
            res["nif"] = re.sub(r"[-\s]", "", nif_m.group(1))

        # B. Nom i Cognoms (suportant camps separats o camp únic Titular/Treballador)
        cognoms_m = re.search(
            r"(?:1\.?\s*)?(?:Cognoms\s*/\s*Apellidos|Apellidos\s*/\s*Cognoms|Cognoms|Apellidos|Primer\s+i\s+segon\s+cognom)[\s:]+([^\n\r|]+)",
            clean_text,
            re.IGNORECASE,
        )
        nom_m = re.search(
            r"(?:2\.?\s*)?(?:Nom\s*/\s*Nombre|Nombre\s*/\s*Nom|Nom\s+propi|Nom(?!\s*(?:complet|i\s+cognoms|del?\s+curs|empresa|fitxer))|Nombre(?!\s*completo))[\s:]+([^\n\r|]+)",
            clean_text,
            re.IGNORECASE,
        )
        if cognoms_m:
            c_val = cognoms_m.group(1).strip(" -*•\t")
            if c_val and not any(k in c_val.lower() for k in ("nif", "dni", "data", "fecha")):
                res["cognoms"] = c_val
        if nom_m:
            n_val = nom_m.group(1).strip(" -*•\t")
            if n_val and not any(k in n_val.lower() for k in ("nif", "dni", "data", "fecha")):
                res["nom"] = n_val

        # Si ve com a "Nom complet / Titular / Treballador / Operari / Alumne: ..."
        if not res["nom"]:
            titular_m = re.search(
                r"(?:Titular|Treballador/?a?|Operari/?a?|Alumne/?a?|Nom\s+complet|Nom\s+i\s+cognoms|Nombre\s+y\s+apellidos|Nombre\s+completo)[\s:]+([A-Za-zÀ-ÿ'\-\s]+)",
                clean_text,
                re.IGNORECASE,
            )
            if titular_m:
                full_line = titular_m.group(1).splitlines()[0].strip(" -*•\t")
                # Si ve en format "COGNOMS, NOM"
                if "," in full_line:
                    parts_comma = [p.strip() for p in full_line.split(",", 1)]
                    res["cognoms"] = parts_comma[0]
                    res["nom"] = parts_comma[1]
                else:
                    parts = full_line.split()
                    if len(parts) >= 3:
                        res["nom"] = parts[0]
                        res["cognoms"] = " ".join(parts[1:])
                    elif len(parts) == 2:
                        res["nom"] = parts[0]
                        res["cognoms"] = parts[1]
                    elif len(parts) == 1:
                        res["nom"] = parts[0]

        if res["nom"] and not res["cognoms"]:
            parts_n = res["nom"].split()
            if len(parts_n) >= 2:
                res["nom"] = parts_n[0]
                res["cognoms"] = " ".join(parts_n[1:])

        # C. Telèfon i Email
        tel_m = re.search(
            r"(?:Tel[èe]fon|Tel|M[òo]bil|Móvil|Phone|SMS)[\s:]*(\+?\d[\d\s\-]{7,14}\d)",
            clean_text,
            re.IGNORECASE,
        ) or re.search(r"(\+34[\s\-]?[6789]\d{2}[\s\-]?\d{3}[\s\-]?\d{3}|\b[67]\d{8}\b)", clean_text)
        if tel_m:
            res["telefon"] = re.sub(r"[\s\-]", "", tel_m.group(1))

        email_m = re.search(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b", clean_text)
        if email_m:
            res["email"] = email_m.group(1).lower()

        # D. Rol, Especialitat i Cost/Hora
        if re.search(r"\b(CAP[\s_]+DE[\s_]+COLLA|CAPATAZ|ENCARREGAT)\b", clean_text, re.IGNORECASE):
            res["rol"] = "CAP_DE_COLLA"
        elif re.search(r"\b(OPERARI|OFICIAL|PE[ÓO]|AJUDANT|T[ÈE]CNIC)\b", clean_text, re.IGNORECASE):
            res["rol"] = "OPERARI"

        if any(k in clean_text.lower() for k in ("electricitat", "elèctric", "electrico", "baixa tensió", "rebt")):
            res["especialitat"] = "ELECTRICITAT"
        elif any(k in clean_text.lower() for k in ("obra civil", "paleta", "construcció", "excavació", "rasa")):
            res["especialitat"] = "OBRA_CIVIL"
        elif any(k in clean_text.lower() for k in ("maquinària", "maquinaria", "tractor", "excavadora", "camió grua")):
            res["especialitat"] = "CONDUCTOR_MAQUINARIA"
        elif any(k in clean_text.lower() for k in ("fontaneria", "hidràulic", "hidraulica", "canonada")):
            res["especialitat"] = "FONTANERIA"
        elif any(k in clean_text.lower() for k in ("reg", "agricultura", "degoteig", "hidrant", "bombeig")):
            res["especialitat"] = "SISTEMES_REG"

        cost_m = re.search(
            r"(?:Cost\s*/?\s*hora|Tarifa\s+hor[àa]ria|Cost\s+horari)[\s:]*(\d+(?:[.,]\d+)?)\s*(?:€|eur)?",
            clean_text,
            re.IGNORECASE,
        )
        if cost_m:
            res["cost_hora_eur"] = float(cost_m.group(1).replace(",", "."))

        # E. Permís de conduir (Categories AM, B, B+E, C, C+E)
        carnets_trobats: List[str] = []
        if re.search(r"(?:Categories|Categoria|Perm[íi]s(?:os)?|Carnet(?:\s+de\s+conduir)?|9\.)[\s:]*([^\n\r]+)", clean_text, re.IGNORECASE):
            for m_cat in re.finditer(
                r"(?:Categories|Categoria|Perm[íi]s(?:os)?|Carnet(?:\s+de\s+conduir)?|9\.|Classe)[\s:]*([^\n\r]+)",
                clean_text,
                re.IGNORECASE,
            ):
                linia_cat = m_cat.group(1).upper()
                if re.search(r"\bC\s*\+\s*E\b", linia_cat):
                    carnets_trobats.append("C+E")
                if re.search(r"\bB\s*\+\s*E\b", linia_cat):
                    carnets_trobats.append("B+E")
                if re.search(r"\bC1?E?\b", linia_cat) and "C+E" not in carnets_trobats:
                    if re.search(r"\bC\b", linia_cat):
                        carnets_trobats.append("C")
                if re.search(r"\bB\b", linia_cat):
                    carnets_trobats.append("B")
                if re.search(r"\bAM\b", linia_cat):
                    carnets_trobats.append("AM")

        if carnets_trobats:
            carnets_trobats.sort(key=lambda c: ORDRE_JERARQUIA_CARNETS_OCR.get(c, 0), reverse=True)
            res["carnet_conduir"] = carnets_trobats[0]

        # F. CAP (Certificat d'Aptitud Professional / Codi 95)
        if re.search(r"\b(CAP\s+VIGENT|CERTIFICAT\s+D'APTITUD\s+PROFESSIONAL|APTITUD\s+PROFESIONAL|CODI\s*95|C[ÓO]DIGO\s*95|TARJETA\s+DE\s+CUALIFICACI[ÓO]N)\b", clean_text, re.IGNORECASE):
            res["te_cap_vigent"] = True

        # G. Certificats PRL específics
        prl_set = set()
        if re.search(r"\b(OPERADOR[_\s]+(?:DE\s+)?GRUA|GRUA\s+AUTOCARREGANT|GRUA\s+CAMI[ÓO]|CAMI[ÓO]\s+PLOMA)\b", clean_text, re.IGNORECASE):
            prl_set.add("OPERADOR_GRUA_CAMIO")
        if re.search(r"\b(TREBALLS?\s+(?:EN\s+)?AL[ÇC]ADA|TRABAJOS?\s+EN\s+ALTURA|PLATAFORMES\s+ELEVADORES|PEMP)\b", clean_text, re.IGNORECASE):
            prl_set.add("TREBALLS_ALCADA")
        if re.search(r"\b(RISC\s+EL[ÈE]CTRIC|RIESGO\s+EL[ÉE]CTRICO|BAIXA\s+TENSI[ÓO]\s+PRL| ALTA\s+TENSI[ÓO])\b", clean_text, re.IGNORECASE):
            prl_set.add("RISC_ELECTRIC_BT")
        if re.search(r"\b(60\s*H(?:ORES)?|RECURS\s+PREVENTIU|RECURSO\s+PREVENTIVO)\b", clean_text, re.IGNORECASE):
            prl_set.add("PRL_60H_RECURS_PREVENTIU")
        if re.search(r"\b(20\s*H(?:ORES)?|CONSTRUCCI[ÓO]|ALBA[ÑN]ILER[ÍI]A|MOVIMENT\s+DE\s+TERRES)\b", clean_text, re.IGNORECASE):
            prl_set.add("PRL_20H_CONSTRUCCIO")
        if re.search(r"\b(FITOSANITARIS?|APLICADOR\s+FITOSANITARI)\b", clean_text, re.IGNORECASE):
            prl_set.add("APLICADOR_FITOSANITARIS")
        if tipus_document == "CERTIFICAT_PRL" and not prl_set:
            prl_set.add("PRL_BASICA_SECTORIAL")
        res["certificats_prl"] = sorted(prl_set)

        # H. Extracció semàntica de Dates (Naixement, Caducitat DNI, Caducitat Carnet, Vigència PRL, CAP)
        date_pat = r"(\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{4}[/.-]\d{1,2}[/.-]\d{1,2})"

        naix_m = re.search(
            rf"(?:Naixement|Nacimiento|Data\s+de\s+naixement|Fecha\s+de\s+nacimiento|3\.)[\s:]*{date_pat}",
            clean_text,
            re.IGNORECASE,
        )
        if naix_m:
            res["data_naixement"] = _normalitzar_data_iso_general(naix_m.group(1))

        # Caducitat específica de Carnet de Conduir
        carnet_cad_m = re.search(
            rf"(?:Caducitat\s+(?:del\s+)?(?:carnet|perm[íi]s)|Validesa\s+(?:del\s+)?(?:carnet|perm[íi]s)|4b\.?(?:\s*Validesa|\s*Caducitat)?|Venciment\s+carnet)[\s:]*{date_pat}",
            clean_text,
            re.IGNORECASE,
        )
        if carnet_cad_m:
            res["carnet_caducitat"] = _normalitzar_data_iso_general(carnet_cad_m.group(1))

        # Caducitat / Vigència específica de PRL
        prl_cad_m = re.search(
            rf"(?:Vig[èe]ncia\s+PRL|Caducitat\s+PRL|Validesa\s+PRL|V[àa]lid\s+fins(?:\s+al)?|Data\s+venciment\s+PRL|Renovaci[óo]\s+PRL)[\s:]*{date_pat}",
            clean_text,
            re.IGNORECASE,
        )
        if prl_cad_m:
            res["prl_certificat_vigencia"] = _normalitzar_data_iso_general(prl_cad_m.group(1))

        # Caducitat específica de CAP
        cap_cad_m = re.search(
            rf"(?:Caducitat\s+CAP|Vig[èe]ncia\s+CAP|Validesa\s+CAP)[\s:]*{date_pat}",
            clean_text,
            re.IGNORECASE,
        )
        if cap_cad_m:
            res["cap_caducitat"] = _normalitzar_data_iso_general(cap_cad_m.group(1))

        # Caducitat genèrica del document segons el tipus_document
        gen_cad_m = re.search(
            rf"(?:Caducitat|Caducidad|Validesa|Validez|Venciment|Vencimiento| Vig[èe]ncia|Data\s+l[íi]mit|Expira)[\s:]*{date_pat}",
            clean_text,
            re.IGNORECASE,
        )
        gen_cad_iso = _normalitzar_data_iso_general(gen_cad_m.group(1)) if gen_cad_m else None

        if not gen_cad_iso:
            all_dates = [
                _normalitzar_data_iso_general(d)
                for d in re.findall(r"\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{4}[/.-]\d{1,2}[/.-]\d{1,2})\b", clean_text)
            ]
            valid_dates = [d for d in all_dates if d and d != res["data_naixement"]]
            if valid_dates:
                gen_cad_iso = max(valid_dates)

        if gen_cad_iso:
            res["data_caducitat"] = gen_cad_iso
            if tipus_document == "CARNET_CONDUIR" and not res["carnet_caducitat"]:
                res["carnet_caducitat"] = gen_cad_iso
            elif tipus_document == "CERTIFICAT_PRL" and not res["prl_certificat_vigencia"]:
                res["prl_certificat_vigencia"] = gen_cad_iso
            elif tipus_document == "CERTIFICAT_CAP" and not res["cap_caducitat"]:
                res["cap_caducitat"] = gen_cad_iso
            elif tipus_document == "DNI_NIE":
                res["dni_caducitat"] = gen_cad_iso

    # 2. Suport d'IA via pipeline unificat (Text-first -> Vision fallback) si falten dades clau
    llm_mode: Optional[str] = None
    if (not res["nif"] and not res["nom"]) and node_ia_url:
        prompt = (
            "Extractor OCR RRHH (DNI/NIE, Carnet Conduir, PRL, CAP). "
            "Retorna NOMÉS JSON minificat en 1 línia sense ``` ni claus null.\n"
            'Claus: tipus_document("DNI_NIE|CARNET_CONDUIR|CERTIFICAT_PRL|CERTIFICAT_CAP|CONTRACTE_RRHH"), '
            "nif, nom, cognoms, data_naixement(YYYY-MM-DD), dni_caducitat(YYYY-MM-DD), telefon, email, "
            "carnet_conduir(AM|B|B+E|C|C+E), carnet_caducitat(YYYY-MM-DD), te_cap_vigent(bool), "
            "prl_certificat_vigencia(YYYY-MM-DD), certificats_prl(llista)."
        )
        ai_res, llm_mode = await _invocar_llm_ocr_estrategic(
            prompt_sistema=prompt,
            bundle=bundle,
            file_bytes=file_bytes,
            max_tokens=600,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            validator=lambda d: bool(d.get("nif") or d.get("nom") or d.get("carnet_conduir")),
        )
        if ai_res and isinstance(ai_res, dict):
            for k in (
                "tipus_document", "nif", "nom", "cognoms", "data_naixement", "dni_caducitat",
                "data_caducitat", "telefon", "email", "rol", "especialitat", "carnet_conduir",
                "carnet_caducitat", "prl_certificat_vigencia", "cap_caducitat"
            ):
                if ai_res.get(k) and not res.get(k):
                    val = str(ai_res[k]).strip()
                    if "caducitat" in k or "vigencia" in k or "naixement" in k:
                        val = _normalitzar_data_iso_general(val) or val
                    res[k] = val
            if ai_res.get("te_cap_vigent") is True:
                res["te_cap_vigent"] = True
            if isinstance(ai_res.get("certificats_prl"), list) and not res["certificats_prl"]:
                res["certificats_prl"] = [str(x) for x in ai_res["certificats_prl"]]

    if res["dni_caducitat"] and not res["data_caducitat"]:
        res["data_caducitat"] = res["dni_caducitat"]

    trobat = bool(
        res.get("nif")
        or res.get("nom")
        or res.get("carnet_conduir")
        or res.get("carnet_caducitat")
        or res.get("prl_certificat_vigencia")
        or res.get("certificats_prl")
    )
    res["status"] = ESTAT_EXTRET_AUTOMATIC if trobat else ESTAT_REVISIO_MANUAL
    res["confidence"] = 0.96 if trobat else 0.0
    total_ms = int((time.perf_counter() - t0) * 1000)
    res["ocr_meta"] = {
        "source": bundle.source,
        "motor": llm_mode or bundle.source,
        "llm_usat": bool(llm_mode),
        "ocr_ms": bundle.ocr_ms,
        "durada_ms": total_ms,
    }
    logger.info(
        "[OCR] domini=OPERARI source=%s motor=%s llm=%s durada_ms=%d",
        bundle.source,
        llm_mode or bundle.source,
        bool(llm_mode),
        total_ms,
    )
    return res


def consolidar_i_validar_ocr_operari(
    docs: List[Dict[str, Any]],
    data_referencia: Optional[date] = None,
) -> Dict[str, Any]:
    """Consolida múltiples documents d'un operari (DNI, Carnet, PRL, CAP, Contracte),
    genera les alertes del Copilot per caducitat (caducat o a <= 30 dies / 1 mes de caducar)
    i informa de la manca de documents SENSE bloquejar mai l'alta de l'operari.
    """
    avui = data_referencia or date.today()

    consolidat: Dict[str, Any] = {
        "status": ESTAT_REVISIO_MANUAL,
        "confidence": 0.0,
        "nif": None,
        "nom": None,
        "cognoms": None,
        "data_naixement": None,
        "dni_caducitat": None,
        "data_caducitat": None,
        "telefon": None,
        "email": None,
        "rol": "OPERARI",
        "especialitat": "SISTEMES_REG",
        "cost_hora_eur": 22.50,
        "carnet_conduir": "B",
        "carnet_caducitat": None,
        "te_cap_vigent": False,
        "cap_caducitat": None,
        "prl_certificat_vigencia": None,
        "certificats_prl": [],
        "apte_alta_operari": True,
        "bloqueja_alta": False,
        "documents_aportats": [],
        "documents_pendents": [],
        "alertes_copilot": [],
        "documents_processats": [],
    }

    nifs_detectats: set[str] = set()
    tipus_aportats: set[str] = set()
    prl_acumulats: set[str] = set()
    millor_carnet = "B"
    millor_nivell_carnet = 0
    algun_extret = False

    for doc in docs:
        if doc.get("status") == ESTAT_EXTRET_AUTOMATIC:
            algun_extret = True
        t_doc = str(doc.get("tipus_document") or "DNI_NIE").upper()
        tipus_aportats.add(t_doc)

        if doc.get("nif"):
            nif_clean = str(doc["nif"]).strip().upper()
            nifs_detectats.add(nif_clean)
            if not consolidat["nif"]:
                consolidat["nif"] = nif_clean

        for camp in ("nom", "cognoms", "data_naixement", "dni_caducitat", "telefon", "email", "carnet_caducitat", "prl_certificat_vigencia", "cap_caducitat"):
            if doc.get(camp) and not consolidat.get(camp):
                consolidat[camp] = doc[camp]

        if doc.get("rol"):
            consolidat["rol"] = doc["rol"]
        if doc.get("especialitat"):
            consolidat["especialitat"] = doc["especialitat"]
        if doc.get("cost_hora_eur") is not None:
            consolidat["cost_hora_eur"] = float(doc["cost_hora_eur"])

        if doc.get("carnet_conduir"):
            c_doc = str(doc["carnet_conduir"]).upper().strip()
            niv = ORDRE_JERARQUIA_CARNETS_OCR.get(c_doc, 2)
            if niv > millor_nivell_carnet:
                millor_nivell_carnet = niv
                millor_carnet = c_doc
            # Inferència de tipus documental si el document aporta explícitament carnet
            if doc.get("carnet_caducitat"):
                tipus_aportats.add("CARNET_CONDUIR")

        if doc.get("prl_certificat_vigencia") or doc.get("certificats_prl"):
            tipus_aportats.add("CERTIFICAT_PRL")

        if doc.get("te_cap_vigent"):
            consolidat["te_cap_vigent"] = True
            tipus_aportats.add("CERTIFICAT_CAP")

        for prl_item in doc.get("certificats_prl") or []:
            prl_acumulats.add(str(prl_item))

        consolidat["documents_processats"].append(
            {
                "nom_fitxer": doc.get("nom_fitxer") or f"{t_doc.lower()}.pdf",
                "tipus_document": t_doc,
                "hash_sha256": doc.get("hash_sha256") or "",
                "data_caducitat": (
                    doc.get("carnet_caducitat")
                    or doc.get("prl_certificat_vigencia")
                    or doc.get("dni_caducitat")
                    or doc.get("data_caducitat")
                ),
                "accio_persistencia": "ARXIVAR_SOVEREIGN_STORAGE",
            }
        )

    if millor_nivell_carnet > 0:
        consolidat["carnet_conduir"] = millor_carnet
    consolidat["certificats_prl"] = sorted(prl_acumulats)
    consolidat["data_caducitat"] = (
        consolidat["dni_caducitat"]
        or consolidat["carnet_caducitat"]
        or consolidat["prl_certificat_vigencia"]
    )
    consolidat["documents_aportats"] = sorted(tipus_aportats)

    # 1. Validació de discrepància de NIF entre documents (no bloquejant però alerta Copilot)
    alertes: List[Dict[str, Any]] = []
    if len(nifs_detectats) > 1:
        alertes.append(
            {
                "codi": "DISCREPANCIA_NIF_DOCUMENTS",
                "severitat": "WARNING",
                "estat": "REVISIO_IDENTITAT",
                "concepte": "Identitat NIF/NIE",
                "bloquejant_alta": False,
                "missatge": f"S'han detectat NIFs diferents entre els documents adjuntats ({', '.join(sorted(nifs_detectats))}). Revisa que pertanyin al mateix operari.",
            }
        )

    # 2. Alertes del Copilot per caducitat (caducat o a <= 30 dies / 1 mes vista)
    venciments_check = [
        ("CARNET", "Carnet de Conduir", consolidat.get("carnet_caducitat")),
        ("PRL", "Certificat PRL", consolidat.get("prl_certificat_vigencia")),
        ("DNI", "DNI / NIE", consolidat.get("dni_caducitat")),
        ("CAP", "Certificat CAP", consolidat.get("cap_caducitat")),
    ]
    for prefix, nom_concepte, data_iso in venciments_check:
        if data_iso:
            try:
                d_venc = date.fromisoformat(str(data_iso)[:10])
                dies_restants = (d_venc - avui).days
                if dies_restants < 0:
                    alertes.append(
                        {
                            "codi": f"{prefix}_CADUCAT",
                            "severitat": "CRITICAL",
                            "estat": "CADUCAT",
                            "concepte": nom_concepte,
                            "data_caducitat": d_venc.isoformat(),
                            "dies_restants": dies_restants,
                            "bloquejant_alta": False,
                            "missatge": (
                                f"Alerta Copilot: El {nom_concepte} està CADUCAT des del {d_venc.isoformat()} "
                                f"({abs(dies_restants)} dies vençut). No bloqueja l'alta de l'operari, però cal renovar-lo."
                            ),
                        }
                    )
                elif dies_restants <= 30:
                    alertes.append(
                        {
                            "codi": f"{prefix}_PROPER_CADUCAR",
                            "severitat": "WARNING",
                            "estat": "PROPER_A_CADUCAR",
                            "concepte": nom_concepte,
                            "data_caducitat": d_venc.isoformat(),
                            "dies_restants": dies_restants,
                            "bloquejant_alta": False,
                            "missatge": (
                                f"Alerta Copilot: El {nom_concepte} caduca en menys d'un mes ({dies_restants} dies restants, "
                                f"venciment {d_venc.isoformat()})."
                            ),
                        }
                    )
            except Exception:
                pass

    # 3. Control de manca de documents (NO BLOQUEJANT per a l'alta de l'operari)
    docs_recomanats = [
        ("DNI_NIE", "DNI / NIE"),
        ("CARNET_CONDUIR", "Carnet de Conduir"),
        ("CERTIFICAT_PRL", "Certificat PRL"),
    ]
    pendents_codis: List[str] = []
    pendents_noms: List[str] = []
    for codi_doc, label_doc in docs_recomanats:
        if codi_doc not in tipus_aportats:
            pendents_codis.append(codi_doc)
            pendents_noms.append(label_doc)

    consolidat["documents_pendents"] = pendents_codis
    if pendents_codis:
        alertes.append(
            {
                "codi": "MANCA_DOCUMENTACIO_RRHH",
                "severitat": "INFO",
                "estat": "DOCUMENTACIO_INCOMPLETA_NO_BLOQUEJANT",
                "concepte": "Expedient Documental RRHH",
                "documents_pendents": pendents_codis,
                "bloquejant_alta": False,
                "missatge": (
                    f"Avís Copilot (No bloquejant): Manca adjuntar {', '.join(pendents_noms)}. "
                    "Pots completar l'alta de l'operari ara i pujar la resta de documents més endavant."
                ),
            }
        )

    consolidat["alertes_copilot"] = alertes
    consolidat["status"] = ESTAT_EXTRET_AUTOMATIC if algun_extret else ESTAT_REVISIO_MANUAL
    consolidat["confidence"] = 0.96 if algun_extret else 0.0
    consolidat["raw_data"] = {
        "nif": consolidat["nif"],
        "nom": consolidat["nom"],
        "cognoms": consolidat["cognoms"],
        "data_naixement": consolidat["data_naixement"],
        "data_caducitat": consolidat["data_caducitat"],
        "carnet_conduir": consolidat["carnet_conduir"],
        "carnet_caducitat": consolidat["carnet_caducitat"],
        "prl_certificat_vigencia": consolidat["prl_certificat_vigencia"],
    }
    return consolidat


async def processar_dni_ocr(
    file_bytes: bytes,
    node_ia_url: Optional[str] = None,
    filename: Optional[str] = None,
    vault_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Extracció OCR de DNI / NIE i documentació d'operari amb compatibilitat retroactiva."""
    doc_extret = await processar_ocr_document_operari(
        file_bytes, node_ia_url=node_ia_url, filename=filename, vault_token=vault_token
    )
    return consolidar_i_validar_ocr_operari([doc_extret])


def _normalitzar_text_cmp(valor: Optional[str]) -> str:
    """Normalitza text (sense accents, minúscules, sense puntuació) per a comparacions robustes."""
    if not valor:
        return ""
    import unicodedata

    nfd = unicodedata.normalize("NFD", str(valor))
    sense_accents = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    net = re.sub(r"[^a-z0-9\s]", " ", sense_accents.lower())
    return re.sub(r"\s+", " ", net).strip()


def _normalitzar_nif_cmp(nif: Optional[str]) -> str:
    """Normalitza un NIF/CIF eliminant espais, guions, punts i prefix ES."""
    if not nif:
        return ""
    net = re.sub(r"[^A-Z0-9]", "", str(nif).upper())
    if net.startswith("ES") and len(net) >= 10:
        net = net[2:]
    return net


def _coincideix_text_fuzzy(detectat: Optional[str], esperat: Optional[str], llindar: float = 0.5) -> bool:
    """Comprova si un nom o adreça detectada coincideix amb l'esperada de l'empresa."""
    n_det = _normalitzar_text_cmp(detectat)
    n_esp = _normalitzar_text_cmp(esperat)
    if not n_det or not n_esp:
        return False
    if n_det in n_esp or n_esp in n_det:
        return True
    stop = {"sl", "slu", "sa", "sau", "scp", "cb", "de", "del", "la", "el", "els", "les", "c", "carrer", "calle", "av", "avinguda", "num", "n"}
    t_det = {t for t in n_det.split() if len(t) >= 2 and t not in stop}
    t_esp = {t for t in n_esp.split() if len(t) >= 2 and t not in stop}
    if not t_det or not t_esp:
        return False
    inter = len(t_det & t_esp)
    ratio = inter / min(len(t_det), len(t_esp))
    return ratio >= llindar


def conciliar_empresa_destinataria(
    *,
    text_complet: str,
    receptor_nom: Optional[str],
    receptor_nif: Optional[str],
    receptor_adreca: Optional[str],
    empresa_context: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Valida si el destinatari/client de l'albarà correspon a l'empresa propietària."""
    emp = empresa_context or {}
    emp_nom = (emp.get("rao_social_fiscal") or emp.get("nom") or "").strip()
    emp_nom_comercial = (emp.get("nom") or "").strip()
    emp_nif = (emp.get("nif") or "").strip()
    emp_adreca = (emp.get("adreca") or "").strip()

    emp_nif_norm = _normalitzar_nif_cmp(emp_nif)
    rec_nif_norm = _normalitzar_nif_cmp(receptor_nif)
    text_norm_upper = re.sub(r"[^A-Z0-9]", "", (text_complet or "").upper())

    coincideix_nif = bool(emp_nif_norm and rec_nif_norm and emp_nif_norm == rec_nif_norm)
    if not coincideix_nif and emp_nif_norm and not rec_nif_norm and emp_nif_norm in text_norm_upper:
        coincideix_nif = True
        receptor_nif = emp_nif

    coincideix_nom = (
        _coincideix_text_fuzzy(receptor_nom, emp_nom, 0.5)
        or _coincideix_text_fuzzy(receptor_nom, emp_nom_comercial, 0.5)
    )
    if not coincideix_nom and not receptor_nom and text_complet:
        if (emp_nom and _normalitzar_text_cmp(emp_nom) in _normalitzar_text_cmp(text_complet)) or (
            emp_nom_comercial and _normalitzar_text_cmp(emp_nom_comercial) in _normalitzar_text_cmp(text_complet)
        ):
            coincideix_nom = True
            receptor_nom = emp_nom or emp_nom_comercial

    coincideix_adreca = _coincideix_text_fuzzy(receptor_adreca, emp_adreca, 0.45)
    if not coincideix_adreca and not receptor_adreca and emp_adreca and text_complet:
        if _coincideix_text_fuzzy(text_complet, emp_adreca, 0.6):
            coincideix_adreca = True
            receptor_adreca = emp_adreca

    hi_ha_dades_receptor = bool(receptor_nom or receptor_nif or receptor_adreca)

    if not emp_nif_norm and not emp_nom:
        estat = "NO_DETECTAT"
        missatge = "No hi ha dades fiscals configurades a l'empresa per validar el destinatari."
    elif coincideix_nif and (coincideix_nom or not receptor_nom):
        estat = "OK"
        missatge = f"Albarà conciliat correctament amb l'empresa ({emp_nom or emp_nom_comercial} · {emp_nif})."
    elif coincideix_nom and coincideix_adreca and not rec_nif_norm:
        estat = "OK"
        missatge = f"Destinatari conciliat per nom i adreça amb {emp_nom or emp_nom_comercial}."
    elif hi_ha_dades_receptor:
        estat = "ALERTA"
        discrepancies: List[str] = []
        if emp_nif_norm and not coincideix_nif:
            discrepancies.append(f"NIF/CIF ({receptor_nif or 'no detectat'} != {emp_nif})")
        if (emp_nom or emp_nom_comercial) and not coincideix_nom:
            discrepancies.append(f"Nom ({receptor_nom or 'no detectat'} != {emp_nom or emp_nom_comercial})")
        if emp_adreca and not coincideix_adreca:
            discrepancies.append(f"Adreça ({receptor_adreca or 'no detectada'} != {emp_adreca})")
        missatge = (
            "ATENCIÓ: L'albarà no coincideix amb les dades de la teva empresa. Discrepàncies: "
            + ", ".join(discrepancies)
        )
    else:
        estat = "NO_DETECTAT"
        missatge = (
            "No s'han pogut identificar automàticament les dades del destinatari/client a l'albarà. "
            f"Verifica manualment que estigui dirigit a {emp_nom or emp_nom_comercial} ({emp_nif})."
        )

    return {
        "estat": estat,
        "coincideix_nif": coincideix_nif,
        "coincideix_nom": coincideix_nom,
        "coincideix_adreca": coincideix_adreca,
        "empresa_esperada": {
            "nom": emp_nom or emp_nom_comercial,
            "nif": emp_nif,
            "adreca": emp_adreca,
        },
        "receptor_detectat": {
            "nom": receptor_nom or "",
            "nif": receptor_nif or "",
            "adreca": receptor_adreca or "",
        },
        "missatge": missatge,
    }


async def processar_albara_ocr(
    file_bytes: bytes,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
    empresa_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Extracció OCR d'Albarà/Factura de proveïdor amb conciliació d'empresa destinatària, IBAN i contacte."""
    t0 = time.perf_counter()
    bundle = await _preparar_contingut_ocr(file_bytes)
    text = bundle.text
    ocr_pages_words = bundle.pages_words
    emp_nif_norm = _normalitzar_nif_cmp((empresa_context or {}).get("nif"))
    emp_email_norm = str((empresa_context or {}).get("email_facturacio") or "").strip().lower()

    resultat: Dict[str, Any] = {
        "status": ESTAT_REVISIO_MANUAL,
        "confidence": 0.0,
        "proveidor_nif": None,
        "proveidor_nom": None,
        "proveidor_adreca": None,
        "proveidor_telefon": None,
        "proveidor_email": None,
        "proveidor_iban": None,
        "receptor_nom": None,
        "receptor_nif": None,
        "receptor_adreca": None,
        "tipus_document": "ALBARA",
        "numero_albarans_vinculats": [],
        "numero_albara": None,
        "data_albara": None,
        "linies": [],
        "validacio_empresa": None,
    }

    # 1. Extracció directa determinista sobre text de PDF
    if text:
        # 1a. Bloc de DESTINATARI / CLIENT (per conciliar amb l'empresa i no confondre amb el proveïdor)
        client_block = re.search(
            r"(?:DADES DEL CLIENT|DATOS DEL CLIENTE|DESTINATARI[OA]?|FACTURAR\s+A|CLIENT[E]?)[\s:\n\r]+([^\n\r]+(?:\n[^\n\r]+){0,4})",
            text,
            re.IGNORECASE,
        )
        if client_block:
            c_txt = client_block.group(1)
            c_lines = [ln.strip() for ln in c_txt.splitlines() if ln.strip()]
            c_nif_m = re.search(r"(?:NIF|CIF|DNI)[\s:]*([A-Z0-9-]{8,12})", c_txt, re.IGNORECASE) or re.search(
                r"\b([A-HJ-NP-SU-W][0-9]{7}[0-9A-J]|[0-9]{8}[A-Z])\b", c_txt.upper()
            )
            if c_nif_m:
                resultat["receptor_nif"] = c_nif_m.group(1).strip() if c_nif_m.lastindex else c_nif_m.group(0).strip()
            for cl in c_lines:
                cl_up = cl.upper()
                if re.match(r"^(?:NIF|CIF|DNI|TEL|EMAIL|CORREU|IBAN|DATA|FECHA|ALBAR)", cl_up):
                    continue
                if re.search(r"\b(?:C/|CARRER|CALLE|AV\.?|AVINGUDA|AVENIDA|POL\.?|POL[IÍ]GON|PL\.?|PLA[ÇC]A|CTRA\.?|\d{5})\b", cl_up):
                    if not resultat["receptor_adreca"]:
                        resultat["receptor_adreca"] = re.sub(r"^(?:ADRE[ÇC]A|DIRECCI[ÓO]N)[\s:]*", "", cl, flags=re.IGNORECASE).strip()
                elif not resultat["receptor_nom"]:
                    resultat["receptor_nom"] = re.sub(r"^(?:NOM|NOMBRE|RA[ÓO]\s*SOCIAL)[\s:]*", "", cl, flags=re.IGNORECASE).strip()

        # 1b. Bloc del PROVEÏDOR EMISSOR
        prov_block = re.search(
            r"DADES DEL PROVE[ÏI]DOR[\s:\n\r]+([^\n\r]+(?:\n[^\n\r]+){0,4})",
            text,
            re.IGNORECASE,
        )
        if prov_block:
            p_raw = prov_block.group(0)
            p_lines = [
                line.strip()
                for line in prov_block.group(1).splitlines()
                if line.strip() and not re.match(r"^(?:NIF|CIF|TEL|EMAIL|IBAN)", line.strip().upper())
            ]
            if p_lines:
                resultat["proveidor_nom"] = p_lines[0]
            nif_in_block = re.search(r"(?:NIF|CIF)[\s:]*([A-Z0-9-]{8,12})", p_raw, re.IGNORECASE)
            if nif_in_block:
                resultat["proveidor_nif"] = nif_in_block.group(1).strip()
            for pl in p_lines[1:]:
                if re.search(r"\b(?:C/|CARRER|CALLE|AV\.?|AVINGUDA|POL\.?|POL[IÍ]GON|\d{5})\b", pl.upper()):
                    resultat["proveidor_adreca"] = pl
                    break

        # Cerca global de tots els NIF/CIF evitant agafar el NIF de la pròpia empresa com a proveïdor
        if not resultat["proveidor_nif"]:
            tots_nifs = re.findall(
                r"\b(?:ES)?([A-HJ-NP-SU-W][0-9]{7}[0-9A-J]|[0-9]{8}[A-Z]|[A-Z]-?[0-9]{8})\b",
                text.upper(),
            )
            for cand_nif in tots_nifs:
                cand_norm = _normalitzar_nif_cmp(cand_nif)
                if emp_nif_norm and cand_norm == emp_nif_norm:
                    if not resultat["receptor_nif"]:
                        resultat["receptor_nif"] = cand_norm
                    continue
                resultat["proveidor_nif"] = cand_norm
                break

        # IBAN del proveïdor (format europeu / espanyol ES + 22 dígits, amb o sense espais/guions)
        iban_m = re.search(
            r"(?:IBAN|COMPTE|CUENTA|TRANSFER[ÈE]NCIA)?[\s:]*\b([A-Z]{2}\d{2}(?:[\s-]?\d{4}){4,6}(?:[\s-]?\d{1,4})?)\b",
            text.upper(),
        )
        if iban_m:
            iban_clean = re.sub(r"[\s-]+", "", iban_m.group(1))
            if 15 <= len(iban_clean) <= 34:
                resultat["proveidor_iban"] = iban_clean

        # Email del proveïdor (excloent l'email propi de l'empresa)
        for em in re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text):
            if emp_email_norm and em.lower() == emp_email_norm:
                continue
            resultat["proveidor_email"] = em.strip().lower()
            break

        # Telèfon del proveïdor
        tel_m = re.search(
            r"(?:Tel\.?|Telf\.?|Tel[èe]fon|Tel[ée]fono|M[òo]bil|M[óo]vil|Tfno\.?)[\s:]*(\+?\d[\d\s.\-]{7,15}\d)",
            text,
            re.IGNORECASE,
        ) or re.search(r"\b((?:\+34[\s.-]?)?[6789]\d{2}[\s.-]?\d{2,3}[\s.-]?\d{2,3})\b", text)
        if tel_m:
            resultat["proveidor_telefon"] = re.sub(r"\s+", " ", tel_m.group(1)).strip()

        # Adreça del proveïdor (si no trobada al bloc i diferent de la del receptor)
        if not resultat["proveidor_adreca"]:
            adr_m = re.search(
                r"(?:Adre[çc]a|Direcci[óo]n|Domicili[o]?)[\s:]+([^\n\r]{6,120})",
                text,
                re.IGNORECASE,
            )
            if adr_m:
                cand_adr = adr_m.group(1).strip()
                if not _coincideix_text_fuzzy(cand_adr, resultat.get("receptor_adreca"), 0.8):
                    resultat["proveidor_adreca"] = cand_adr

        # Detecció de tipus de document (FACTURA vs ALBARA) i albarans vinculats
        has_factura_hdr = bool(
            re.search(
                r"\b(?:FACTURA(?:\s+(?:N[ÚU]M\.?|Nº|COMPLETA|SIMPLIFICADA|RECTIFICATIVA))?|N[ÚU]M\.?\s*FACTURA|FRA-\d|FAC-\d)\b",
                text,
                re.IGNORECASE,
            )
        )
        has_albara_hdr = bool(
            re.search(
                r"^\s*(?:ALBAR[ÀA]|ALBARAN)\b|\b(?:N[ÚU]M\.?\s*ALBAR[ÀA]|ALBAR[ÀA]\s+N[ÚU]M\.?)\b",
                text,
                re.IGNORECASE | re.MULTILINE,
            )
        )
        if has_factura_hdr:
            resultat["tipus_document"] = "FACTURA"
        elif has_albara_hdr:
            resultat["tipus_document"] = "ALBARA"

        # Número de document (prioritzar número de factura si és FACTURA; exigir almenys 1 dígit per no capturar "DE" o "D")
        if resultat["tipus_document"] == "FACTURA":
            num_m = re.search(
                r"(?:N[úu]m\.?\s*Factura|Factura\s*(?:n[úu]m\.?|nº|#)|N[úu]m\.?\s*Document|N[úu]m\.?)[\s:]+([A-Z0-9\-_/]*\d[A-Z0-9\-_/]*)",
                text,
                re.IGNORECASE,
            ) or re.search(r"\b((?:FAC|FRA|FACT)-[0-9]{2,4}-[0-9A-Z]+)\b", text, re.IGNORECASE)
        else:
            num_m = re.search(
                r"(?:N[úu]m\.?\s*Albar[àa]|Albar[àa]\s*(?:n[úu]m\.?|nº|#)|Albar[àa]\s*:|N[úu]m\.?\s*Document|Codi\s*Albar[àa]|N[úu]m\.?)[\s:]+([A-Z0-9\-_/]*\d[A-Z0-9\-_/]*)",
                text,
                re.IGNORECASE,
            ) or re.search(r"\b(ALB[-/][0-9]{2,4}[-/][0-9A-Z]+)\b", text, re.IGNORECASE)
        if num_m:
            resultat["numero_albara"] = num_m.group(1).strip()

        # Extracció d'albarans vinculats quan entra una FACTURA
        if resultat["tipus_document"] == "FACTURA":
            albarans_trobats_txt: List[str] = []
            # a) Línies explícites "Albarans vinculats: ALB-2026-01, ALB-2026-02" / "Segons albarà: ..."
            for blk in re.findall(
                r"(?:Albar[àa]ns?\s*(?:vinculats?|relacionats?|n[úu]m\.?|nº)?|Albaranes?\s*(?:vinculados?|relacionados?|n[úu]m\.?|nº)?|Ref\.?\s*Albar[àa]n?|Segons\s+albar[àa]ns?)[\s:]+([^\n\r]+)",
                text,
                re.IGNORECASE,
            ):
                for tok in re.split(r"[,;\s]+", blk.strip()):
                    tok_clean = tok.strip(" .,:;#()")
                    if (
                        len(tok_clean) >= 4
                        and any(ch.isdigit() for ch in tok_clean)
                        and re.match(r"^[A-Z0-9][A-Z0-9\-_/]{2,35}$", tok_clean, re.IGNORECASE)
                        and tok_clean.upper() != str(resultat.get("numero_albara") or "").upper()
                    ):
                        if tok_clean not in albarans_trobats_txt:
                            albarans_trobats_txt.append(tok_clean)
            # b) Codis explícits ALB-YYYY-XXX o ALB/XXX a qualsevol punt del text
            for cod in re.findall(r"\b(ALB[-/][0-9A-Z]{2,}(?:[-/][0-9A-Z]+)*)\b", text, re.IGNORECASE):
                cod_up = cod.strip().upper()
                if cod_up != str(resultat.get("numero_albara") or "").upper() and cod_up not in [a.upper() for a in albarans_trobats_txt]:
                    albarans_trobats_txt.append(cod.strip())
            resultat["numero_albarans_vinculats"] = albarans_trobats_txt

        # Data
        data_m = re.search(r"\b(\d{2})[/.-](\d{2})[/.-](\d{4})\b", text)
        if data_m:
            resultat["data_albara"] = f"{data_m.group(3)}-{data_m.group(2)}-{data_m.group(1)}"
        else:
            data_iso = re.search(r"\b(\d{4})[/.-](\d{2})[/.-](\d{2})\b", text)
            if data_iso:
                resultat["data_albara"] = f"{data_iso.group(1)}-{data_iso.group(2)}-{data_iso.group(3)}"

        # Nom del proveïdor (evitar paraules reservades com REF, ALBARÀ, NIF, TOTAL)
        linies_prohibides = ("albarà", "albara", "factura", "ref", "nº", "núm", "num", "data", "fecha", "cif", "nif", "pàgina", "pagina", "client", "destinatari", "adreça", "adreca", "total", "subtotal", "iva", "iban")
        if not resultat["proveidor_nom"]:
            prov_m = re.search(r"(?:Proveïdor|Proveedor|Emissor|Emisor)[\s:]+([^(\n\r]+)", text, re.IGNORECASE)
            if prov_m and len(prov_m.group(1).strip()) > 3:
                cand = prov_m.group(1).strip()
                if not any(cand.lower().startswith(p) for p in linies_prohibides):
                    resultat["proveidor_nom"] = cand

        if not resultat["proveidor_nom"]:
            # Cercar línia amb forma jurídica (excloent el nom del receptor)
            for linia in text.splitlines():
                l_str = linia.strip()
                if not l_str or any(l_str.lower().startswith(p) for p in linies_prohibides):
                    continue
                if resultat.get("receptor_nom") and _coincideix_text_fuzzy(l_str, resultat["receptor_nom"], 0.8):
                    continue
                if re.search(r"\b(S\.?L\.?|S\.?A\.?|S\.?L\.?U\.?|S\.?C\.?P\.?|COOP)\b", l_str, re.IGNORECASE):
                    resultat["proveidor_nom"] = l_str
                    break

        if not resultat["proveidor_nom"]:
            # Fallback primera línia vàlida que no sigui capçalera ni receptor
            for linia in text.splitlines():
                l_str = linia.strip()
                if len(l_str) > 3 and not any(l_str.lower().startswith(p) for p in linies_prohibides):
                    if resultat.get("receptor_nom") and _coincideix_text_fuzzy(l_str, resultat["receptor_nom"], 0.8):
                        continue
                    resultat["proveidor_nom"] = l_str
                    break

        # ── Extracció de línies d'articles ─────────────────────────────────
        linies: List[Dict[str, Any]] = []

        # Intent A: Format delimitat per canonades / pipes (sense caure en peus de pàgina)
        capcaleres_taula = ("codi", "ref", "referencia", "referència", "article", "item", "pos", "posicio", "posició")
        descripcions_capcalera = ("descripcio", "descripció", "concepte", "nom", "article", "producte")

        for line in text.splitlines():
            line_str = line.strip()
            if "|" in line_str and not any(k in line_str.lower() for k in ("registre mercantil", "reg. mercantil", "pàgina", "pagina", "subtotal", "base imposable")):
                clean = line_str.lstrip("-*• ")
                parts = [p.strip() for p in clean.split("|")]
                if len(parts) >= 3:
                    ref = parts[0].strip()
                    nom = parts[1].strip()

                    # Saltar files que són la capçalera de la taula
                    if ref.lower() in capcaleres_taula or nom.lower() in descripcions_capcalera:
                        continue

                    q_m = re.search(r"(\d+(?:[.,]\d+)?)", parts[2])
                    qty = float(q_m.group(1).replace(",", ".")) if q_m else 1.0
                    p_m = re.search(r"(\d+(?:[.,]\d+)?)", parts[3]) if len(parts) > 3 else None
                    preu = float(p_m.group(1).replace(",", ".")) if p_m else 0.0

                    dte = 0.0
                    if len(parts) > 4:
                        part4_low = parts[4].lower()
                        # No confondre una columna d'import total ("50.00 EUR" / "50.00 €") amb un percentatge de descompte
                        is_currency_col = ("€" in part4_low or "eur" in part4_low) and "%" not in part4_low
                        if not is_currency_col:
                            dte_m = re.search(r"-?\s*(\d+(?:[.,]\d+)?)\s*%?", parts[4])
                            if dte_m:
                                val_dte = float(dte_m.group(1).replace(",", "."))
                                if 0.0 <= val_dte <= 100.0:
                                    dte = val_dte
                    elif len(parts) > 3 and "%" in parts[3]:
                        dte_m = re.search(r"-?\s*(\d+(?:[.,]\d+)?)\s*%", parts[3])
                        if dte_m:
                            val_dte = float(dte_m.group(1).replace(",", "."))
                            if 0.0 <= val_dte <= 100.0:
                                dte = val_dte

                    tipus = "MATERIAL"
                    if any(k in nom.lower() or k in ref.lower() for k in ("eina", "pinça", "pinca", "clau", "tornavís", "tornavis", "càmera", "camera", "mesurador", "pelacables", "arnès", "arnes", "trepant", "radial", "bomba")):
                        tipus = "EINA"

                    if ref and nom:
                        linies.append({
                            "referencia": ref,
                            "nom": nom,
                            "quantitat": qty,
                            "preu": preu,
                            "descompte_percent": dte,
                            "tipus": tipus,
                        })

        # Intent B: Format columnar / tabular de PDF digital o OCR local PyMuPDF+Tesseract
        if not linies and ocr_pages_words:
            try:
                linies = _extreure_linies_columnars_des_de_paraules(ocr_pages_words)
            except Exception as e:
                logger.info(f"Avís en extracció columnar de PDF/OCR: {e}")

        # Intent C: Format textual línia per línia (DOCX / TXT / OCR pla sense coordenades)
        if not linies and text:
            try:
                linies = _extreure_linies_text_pla(text)
            except Exception as e:
                logger.info(f"Avís en extracció textual d'albarà: {e}")

        if linies:
            resultat["linies"] = linies

    # 2. Control de qualitat determinista: si el document mostra imports explícits (€ + TOTAL)
    # però totes les línies extretes tenen preu 0, permetre que el Copilot les refini.
    te_imports_monetaris = bool(
        text
        and re.search(r"\b(?:TOTAL|SUBTOTAL|BASE\s+IMPOSABLE)\b", text, re.IGNORECASE)
        and len(re.findall(r"\d+[.,]\d{2}\s*(?:€|eur\b|¤|·)", text, re.IGNORECASE)) >= 2
    )
    linies_sense_preu_en_doc_valorat = bool(
        resultat["linies"]
        and te_imports_monetaris
        and all(float(ln.get("preu") or 0.0) == 0.0 for ln in resultat["linies"])
    )

    # Només cridar el node d'IA local si falta NIF, falten línies o s'han perdut els preus d'un doc valorat
    falta_camp_clau = (
        not resultat["proveidor_nif"]
        or not resultat["linies"]
        or linies_sense_preu_en_doc_valorat
    )
    llm_mode: Optional[str] = None
    if falta_camp_clau and node_ia_url:
        prompt = (
            "Extractor OCR d'albarans/factures. Retorna NOMÉS JSON minificat en 1 línia, sense ``` ni text extra.\n"
            'Esquema: {"p_nom":"proveïdor","p_nif":"NIF","p_adr":"adreça","p_tel":"tel","p_email":"email","p_iban":"IBAN",'
            '"r_nom":"client","r_nif":"NIF client","r_adr":"adreça client",'
            '"tipus":"ALBARA|FACTURA","num":"núm doc","data":"YYYY-MM-DD","vinc":[],'
            '"linies":[["ref","nom article",qtat,preu_unit,dte_pct]]}\n'
            "Regles: Omet les claus que no apareguin al document (i omet vinc en ALBARA). "
            "Extreu TOTES les línies de la taula (preu 0 si no valorat, dte_pct 0 si no té descompte). "
            "Mai inventis dades. Nombres amb punt decimal."
        )
        ai_res, llm_mode = await _invocar_llm_ocr_estrategic(
            prompt_sistema=prompt,
            bundle=bundle,
            file_bytes=file_bytes,
            max_tokens=1400,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            validator=lambda d: bool(d.get("linies") or d.get("p_nif") or d.get("proveidor_nif")),
        )
        if ai_res:
            # Suportar tant l'esquema compacte (`p_nom`, `r_nom`, `num`, ...) com l'esquema complet legacy
            key_aliases = (
                ("proveidor_nif", ("proveidor_nif", "p_nif")),
                ("proveidor_nom", ("proveidor_nom", "p_nom")),
                ("proveidor_adreca", ("proveidor_adreca", "p_adr")),
                ("proveidor_telefon", ("proveidor_telefon", "p_tel")),
                ("proveidor_email", ("proveidor_email", "p_email")),
                ("proveidor_iban", ("proveidor_iban", "p_iban")),
                ("receptor_nom", ("receptor_nom", "r_nom")),
                ("receptor_nif", ("receptor_nif", "r_nif")),
                ("receptor_adreca", ("receptor_adreca", "r_adr")),
                ("numero_albara", ("numero_albara", "num")),
                ("data_albara", ("data_albara", "data")),
            )
            for dest_k, aliases in key_aliases:
                if resultat.get(dest_k):
                    continue
                raw_v = next((ai_res.get(a) for a in aliases if _netejar_valor_str(ai_res.get(a))), None)
                val = _netejar_valor_str(raw_v)
                if not val:
                    continue
                if dest_k == "proveidor_iban":
                    val = re.sub(r"[\s-]+", "", val.upper())
                elif dest_k == "data_albara":
                    val = _normalitzar_data_iso_general(val) or val
                resultat[dest_k] = val

            tipus_ai = _netejar_valor_str(ai_res.get("tipus_document") or ai_res.get("tipus"))
            if tipus_ai and tipus_ai.upper() in ("ALBARA", "FACTURA"):
                resultat["tipus_document"] = tipus_ai.upper()

            raw_vinc = ai_res.get("numero_albarans_vinculats")
            if raw_vinc is None:
                raw_vinc = ai_res.get("vinc")
            if resultat["tipus_document"] == "ALBARA":
                resultat["numero_albarans_vinculats"] = []
            elif isinstance(raw_vinc, list) and not resultat["numero_albarans_vinculats"]:
                doc_num_up = str(resultat.get("numero_albara") or "").strip().upper()
                resultat["numero_albarans_vinculats"] = [
                    str(x).strip()
                    for x in raw_vinc
                    if _netejar_valor_str(x) and str(x).strip().upper() != doc_num_up
                ]

            raw_linies = ai_res.get("linies")
            if isinstance(raw_linies, list) and (not resultat["linies"] or linies_sense_preu_en_doc_valorat):
                linies_netes: List[Dict[str, Any]] = []
                tipus_tokens = {"M", "E", "MATERIAL", "EINA", "EINES", "TOOL", "HERRAMIENTA"}
                for ln in raw_linies:
                    if isinstance(ln, list) and len(ln) >= 2:
                        ref_s = _netejar_valor_str(ln[0]) or f"ART-{len(linies_netes) + 1:03d}"
                        nom_s = _netejar_valor_str(ln[1]) or ref_s
                        qtat_f = _parse_float_segur(ln[2] if len(ln) > 2 else 1.0, 1.0)
                        preu_f = _parse_float_segur(ln[3] if len(ln) > 3 else 0.0, 0.0)
                        # Parseig tolerant al tipus: suporta [ref,nom,qtat,preu,dte], [...,dte,"M|E"] i [....,"M|E",dte]
                        dte_f = 0.0
                        tipus_raw: Optional[str] = None
                        for extra_val in ln[4:6]:
                            if isinstance(extra_val, str) and extra_val.strip().upper() in tipus_tokens:
                                tipus_raw = extra_val.strip().upper()
                            elif extra_val is not None and not isinstance(extra_val, bool):
                                parsed_extra = _parse_float_segur(extra_val, -1.0)
                                if 0.0 <= parsed_extra <= 100.0:
                                    dte_f = parsed_extra
                        tipus_norm = _classificar_tipus_article(nom_s, ref_s, tipus_raw)
                        linies_netes.append(
                            {
                                "referencia": ref_s,
                                "nom": nom_s,
                                "quantitat": qtat_f if qtat_f > 0 else 1.0,
                                "preu": preu_f,
                                "descompte_percent": dte_f if 0.0 <= dte_f <= 100.0 else 0.0,
                                "tipus": tipus_norm,
                            }
                        )
                    elif isinstance(ln, dict):
                        ref_s = _netejar_valor_str(ln.get("referencia") or ln.get("ref")) or f"ART-{len(linies_netes) + 1:03d}"
                        nom_s = _netejar_valor_str(ln.get("nom") or ln.get("descripcio")) or ref_s
                        qtat_f = _parse_float_segur(ln.get("quantitat") if ln.get("quantitat") is not None else ln.get("qtat"), 1.0)
                        preu_f = _parse_float_segur(ln.get("preu"), 0.0)
                        dte_f = _parse_float_segur(
                            ln.get("descompte_percent") if ln.get("descompte_percent") is not None else ln.get("dte"),
                            0.0,
                        )
                        tipus_norm = _classificar_tipus_article(nom_s, ref_s, str(ln.get("tipus") or ""))
                        linies_netes.append(
                            {
                                "referencia": ref_s,
                                "nom": nom_s,
                                "quantitat": qtat_f if qtat_f > 0 else 1.0,
                                "preu": preu_f,
                                "descompte_percent": dte_f if 0.0 <= dte_f <= 100.0 else 0.0,
                                "tipus": tipus_norm,
                            }
                        )
                if linies_netes:
                    resultat["linies"] = linies_netes

    # 3. Conciliació obligatòria del destinatari contra les dades de l'empresa propietària
    if empresa_context is not None:
        resultat["validacio_empresa"] = conciliar_empresa_destinataria(
            text_complet=text or "",
            receptor_nom=resultat.get("receptor_nom"),
            receptor_nif=resultat.get("receptor_nif"),
            receptor_adreca=resultat.get("receptor_adreca"),
            empresa_context=empresa_context,
        )

    trobat = bool(resultat.get("proveidor_nif") or resultat.get("numero_albara") or resultat.get("linies"))
    resultat["status"] = ESTAT_EXTRET_AUTOMATIC if trobat else ESTAT_REVISIO_MANUAL
    resultat["confidence"] = 0.95 if trobat else 0.0
    total_ms = int((time.perf_counter() - t0) * 1000)
    resultat["ocr_meta"] = {
        "source": bundle.source,
        "motor": llm_mode or bundle.source,
        "llm_usat": bool(llm_mode),
        "ocr_ms": bundle.ocr_ms,
        "durada_ms": total_ms,
        "linies_extretes": len(resultat.get("linies") or []),
    }
    logger.info(
        "[OCR] domini=ALBARA source=%s motor=%s llm=%s linies=%d durada_ms=%d",
        bundle.source,
        llm_mode or bundle.source,
        bool(llm_mode),
        len(resultat.get("linies") or []),
        total_ms,
    )
    return resultat



def _normalitzar_data_iso(data_str: Optional[str]) -> Optional[str]:
    """Normalitza una data en format DD/MM/YYYY o YYYY/MM/DD a format estàndard ISO YYYY-MM-DD."""
    if not data_str:
        return None
    data_str = data_str.strip().replace(".", "/").replace("-", "/")
    m1 = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", data_str)
    if m1:
        d, m, y = m1.group(1), m1.group(2), m1.group(3)
        return f"{y}-{int(m):02d}-{int(d):02d}"
    m2 = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", data_str)
    if m2:
        y, m, d = m2.group(1), m2.group(2), m2.group(3)
        return f"{y}-{int(m):02d}-{int(d):02d}"
    return None


MARQUES_VEHICLES_CONEGUDES = [
    "MERCEDES-BENZ", "MERCEDES", "VOLKSWAGEN", "RENAULT", "FORD", "PEUGEOT",
    "CITROEN", "CITROËN", "IVECO", "FIAT", "TOYOTA", "NISSAN", "OPEL", "SEAT",
    "SKODA", "ŠKODA", "HYUNDAI", "KIA", "BMW", "AUDI", "VOLVO", "MAN", "SCANIA",
    "DAF", "ISUZU", "MITSUBISHI", "SUZUKI", "DACIA", "JEEP", "LAND ROVER",
    "KUBOTA", "JOHN DEERE", "CATERPILLAR", "JCB", "BOBCAT", "NEW HOLLAND",
    "KOMATSU", "LIEBHERR", "CASE", "YANMAR"
]

COMPANYIES_ASSEGURANCES_CONEGUDES = [
    "MAPFRE", "ALLIANZ", "AXA", "MUTUA MADRILEÑA", "MUTUA MADRILENYA", "GENERALI",
    "ZURICH", "CATALANA OCCIDENTE", "OCCIDENT", "REALE", "PELAYO", "LINEA DIRECTA",
    "LÍNEA DIRECTA", "LIBERTY", "FIATC", "HELVETIA", "CASER", "SANTA LUCIA", "SANTALUCIA"
]


async def processar_ocr_document_vehicle(
    file_input: bytes | str,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Extracció OCR completa de Permís de Circulació, Targeta ITV o Pòlissa d'Assegurança de vehicle."""
    file_bytes = b""
    if isinstance(file_input, bytes):
        file_bytes = file_input
    elif isinstance(file_input, str):
        try:
            with open(file_input, "rb") as f:
                file_bytes = f.read()
        except Exception as e:
            logger.warning(f"No s'ha pogut llegir el fitxer del vehicle a {file_input}: {e}")
    else:
        logger.warning(f"Tipus d'entrada no suportat per a OCR de vehicle: {type(file_input)}")

    t0 = time.perf_counter()
    bundle = await _preparar_contingut_ocr(file_bytes)
    text = bundle.text
    resultat: Dict[str, Any] = {
        "status": ESTAT_REVISIO_MANUAL,
        "confidence": 0.0,
        "matricula": None,
        "bastidor": None,
        "marca": None,
        "model": None,
        "titular": None,
        "titular_nif": None,
        "arrendatari_nif": None,
        "categoria_ue": None,
        "mma_kg": None,
        "tara_kg": None,
        "carrega_util_kg": None,
        "requereix_cap": False,
        "equipament_homologat": [],
        "empresa_renting": None,
        "num_contracte_renting": None,
        "data_venciment_renting": None,
        "dades_pesants": None,
        "tipus": None,
        "distintiu_ambiental": None,
        "odometre_acumulat": None,
        "estat_itv": None,
        "data_proxima_itv": None,
        "data_inspeccio_itv": None,
        "data_matriculacio": None,
        "companyia_asseguradora": None,
        "polissa_asseguranca": None,
        "data_caducitat_asseguranca": None,
        "regim_adquisicio": None,
        "renting_limit_km": None,
        "carnet_necessari": None,
        "tipus_document": None,
    }

    mmr_amb_fre_kg: Optional[int] = None
    dades_pesants_dict: Dict[str, Any] = {}
    equipament_detectat: List[str] = []

    if text:
        # 1. Matrícula espanyola: Codi UE (A) o cerca general
        mat_explicit = re.search(
            r"(?:(?:\(A\)|A\.)\s*Matr[íi]cula|Matr[íi]cula|Matricula|Placa)[\s:]*([0-9]{4}[ -]?[A-Z]{3}|[A-Z]{1,2}[ -]?[0-9]{4}[ -]?[A-Z]{1,2})",
            text,
            re.IGNORECASE,
        )
        if mat_explicit:
            resultat["matricula"] = mat_explicit.group(1).replace(" ", "-").upper()
        else:
            mat_m = re.search(r"\b([0-9]{4}[ -]?[A-Z]{3})\b", text.upper()) or re.search(
                r"\b([A-Z]{1,2}[ -]?[0-9]{4}[ -]?[A-Z]{1,2})\b", text.upper()
            )
            if mat_m:
                resultat["matricula"] = mat_m.group(1).replace(" ", "-").upper()

        # 2. VIN / Bastidor (Codi UE (E) o cerca alfanumèrica ISO)
        vin_explicit = re.search(
            r"(?:(?:\(E\)|E\.)\s*(?:N[úu]m\.?\s*Identificaci[oó]n\s*\(VIN\)|N[º°]\s*Identificaci[oó]n\s*\(VIN\)|VIN|Bastidor)|(?:VIN|Bastidor|N[úu]m\.?\s*Bastidor|N[º°]\s*Bastidor|N[úu]mero\s*de\s*bastidor))[\s:]*([A-HJ-NPR-Z0-9]{11,18})",
            text,
            re.IGNORECASE,
        )
        if vin_explicit:
            resultat["bastidor"] = vin_explicit.group(1).strip().upper()
        else:
            vin_m = re.search(r"\b([A-HJ-NPR-Z0-9]{17})\b", text.upper())
            if vin_m:
                resultat["bastidor"] = vin_m.group(1).upper()

        # 3. Marca i Model (Codi UE D.1 i D.3)
        marca_ue_m = re.search(r"(?:(?:\(D\.1\)|D\.1)\s*Marca)[\s:]*([^\n\r]+)", text, re.IGNORECASE)
        if marca_ue_m:
            raw_marca_line = marca_ue_m.group(1).strip()
            for m_cand in MARQUES_VEHICLES_CONEGUDES:
                if raw_marca_line.upper().startswith(m_cand):
                    resultat["marca"] = m_cand.title()
                    break
            if not resultat["marca"] and raw_marca_line:
                resultat["marca"] = raw_marca_line.split()[0].capitalize()

        if not resultat["marca"]:
            marca_m = re.search(
                r"(?:(?:\([A-Z0-9\.]+\)|[A-Z0-9\.]+\s*)?Marca\s*(?:[\/\&\|\-]\s*(?:Model|Modelo)|y\s*Modelo|i\s*Model)?|(?:\([A-Z0-9\.]+\)|[A-Z0-9\.]+\s*)?Marca)[\s:]*([^\n\r]+)",
                text,
                re.IGNORECASE,
            )
            if marca_m:
                raw_marca_line = marca_m.group(1).strip()
                raw_marca_line = re.sub(r"^(?:y|i|\/)?\s*(?:Model|Modelo)[\s:]*", "", raw_marca_line, flags=re.IGNORECASE).strip()
                for m_cand in MARQUES_VEHICLES_CONEGUDES:
                    if raw_marca_line.upper().startswith(m_cand):
                        resultat["marca"] = m_cand.title()
                        rest = raw_marca_line[len(m_cand):].strip(" -/,").strip()
                        if rest:
                            resultat["model"] = rest
                        break
                if not resultat["marca"]:
                    parts = raw_marca_line.split()
                    if parts:
                        resultat["marca"] = parts[0].capitalize()
                        if len(parts) > 1 and not resultat["model"]:
                            resultat["model"] = " ".join(parts[1:])

        # Prioritzar D.3 Denominación comercial explícita per sobre de D.2 Versión
        model_d3_m = re.search(
            r"(?:(?:\(D\.3\)|D\.3)\s*Denominaci[oó]n\s*comercial|Denominaci[oó]n\s*comercial|Denominaci[oó]\s*comercial)[\s:]*([^\n\r]+)",
            text,
            re.IGNORECASE,
        )
        if model_d3_m:
            cand_model = model_d3_m.group(1).strip().splitlines()[0]
            cand_model = re.sub(r"^[oO]\s*:\s*", "", cand_model).strip()
            if resultat.get("marca") and cand_model.upper().startswith(resultat["marca"].upper()):
                cand_model = cand_model[len(resultat["marca"]):].strip(" -/,")
            if cand_model:
                resultat["model"] = cand_model
        else:
            model_m = re.search(
                r"(?:Model\s*&\s*Versi[oó]|Modelo|Model|(?:(?:\(D\.2\)|D\.2)\s*)?(?:Tipo\s*\/\s*Variante\s*\/\s*Versi[oó]n|Versi[oó]n|Versi[oó]))[\s:]*([^\n\r]+)",
                text,
                re.IGNORECASE,
            )
            if model_m:
                cand_model = model_m.group(1).strip().splitlines()[0]
                cand_model = re.sub(r"^[oO]\s*:\s*", "", cand_model).strip()
                if resultat.get("marca") and cand_model.upper().startswith(resultat["marca"].upper()):
                    cand_model = cand_model[len(resultat["marca"]):].strip(" -/,")
                if cand_model:
                    resultat["model"] = cand_model

        # 4. Tipus de Propulsió (Combustible Codi UE P.3)
        comb_m = re.search(r"(?:(?:\(P\.3\)|P\.3)\s*Combustible|Combustible|Carburant|Propulsi[oó]|Propulsion|Motor)[\s:]*([^\n\r]+)", text, re.IGNORECASE)
        comb_str = (comb_m.group(1) if comb_m else "") + " " + text
        if re.search(r"\b(di[eè]sel|gasoil|gas[oó]leo|ga\b)\b", comb_str, re.IGNORECASE):
            resultat["tipus"] = "DIESEL"
        elif re.search(r"\b(gasolina|benzina)\b", comb_str, re.IGNORECASE):
            resultat["tipus"] = "GASOLINA"
        elif re.search(r"\b(el[eè]ctric|electric|ev\b|bev\b|100%\s*el[eè]ctric)\b", comb_str, re.IGNORECASE):
            resultat["tipus"] = "EV"
        elif re.search(r"\b(h[ií]brid|phev|hev|glp|gnc|enchufable)\b", comb_str, re.IGNORECASE):
            resultat["tipus"] = "PHEV"
        elif re.search(r"\b(maquin[aà]ria|tractor|excavadora|dumper|elevadora)\b", comb_str, re.IGNORECASE):
            resultat["tipus"] = "MAQUINARIA"
        elif re.search(r"\b(remolc|semiremolc|trailer)\b", comb_str, re.IGNORECASE):
            resultat["tipus"] = "REMOLC"

        # 5. Distintiu Ambiental DGT
        dist_m = re.search(r"(?:Distintiu|Etiqueta|DGT|Ambiental)[\s:]*([A-Z0-9]+)", text, re.IGNORECASE)
        if dist_m:
            val = dist_m.group(1).upper()
            if val in ("0", "ZERO", "CERO"):
                resultat["distintiu_ambiental"] = "ZERO"
            elif val == "ECO":
                resultat["distintiu_ambiental"] = "ECO"
            elif val == "C":
                resultat["distintiu_ambiental"] = "C"
            elif val == "B":
                resultat["distintiu_ambiental"] = "B"
            elif val in ("SENSE", "SIN"):
                resultat["distintiu_ambiental"] = "SENSE"

        if not resultat["distintiu_ambiental"]:
            if resultat.get("tipus") == "EV":
                resultat["distintiu_ambiental"] = "ZERO"
            elif resultat.get("tipus") == "PHEV":
                resultat["distintiu_ambiental"] = "ECO"
            elif resultat.get("tipus") in ("DIESEL", "GASOLINA"):
                resultat["distintiu_ambiental"] = "C"

        # 6. Classificació i Categoria UE (Codi UE J)
        cat_m = re.search(
            r"(?:(?:\(J\)|J\.)\s*Categor[íi]a\s*(?:del\s*veh[íi]culo)?|Categor[íi]a\s*(?:del\s*veh[íi]culo)?|Categoria)[\s:]*([MNOL][1-5]|N[123]|M[123]|O[1-4])",
            text,
            re.IGNORECASE,
        )
        if cat_m:
            resultat["categoria_ue"] = cat_m.group(1).upper()

        # 7. Masses i Pesos Harmonitzats: MMA (F.2/F.1), Tara (G), Càrrega Útil i MMR amb fre (O.1.2)
        mma_m = re.search(
            r"(?:(?:\(F\.2\)|F\.2)[^\n\r:]*|(?:\(F\.1\)|F\.1)[^\n\r:]*|(?:MMA|PMA\s*\(MMA\)|PMA|Masa\s*M[aá]xima\s*Autorizada|Pes\s*M[aà]xim\s*Autoritzat)[^\n\r:]*)[\s:]+([0-9\.\, ]+)\s*(?:kg)?",
            text,
            re.IGNORECASE,
        )
        if mma_m:
            clean_mma = re.sub(r"[^\d]", "", mma_m.group(1))
            if clean_mma:
                try:
                    resultat["mma_kg"] = int(clean_mma)
                except ValueError:
                    pass

        tara_m = re.search(
            r"(?:(?:\(G\)|G\.)[^\n\r:]*|(?:Masa\s*en\s*servicio|Masa\s*en\s*orden\s*de\s*marcha|Tara)[^\n\r:]*)[\s:]+([0-9\.\, ]+)\s*(?:kg)?",
            text,
            re.IGNORECASE,
        )
        if tara_m:
            clean_tara = re.sub(r"[^\d]", "", tara_m.group(1))
            if clean_tara:
                try:
                    resultat["tara_kg"] = int(clean_tara)
                except ValueError:
                    pass

        util_m = re.search(
            r"(?:Carga\s*[uú]til\s*(?:m[aá]xima)?|C[aà]rrega\s*[uú]til\s*(?:m[aà]xima)?|Capacitat\s*de\s*c[aà]rrega\s*[uú]til)[\s:]*([0-9\.\, ]+)\s*(?:kg)?",
            text,
            re.IGNORECASE,
        )
        if util_m:
            clean_util = re.sub(r"[^\d]", "", util_m.group(1))
            if clean_util:
                try:
                    resultat["carrega_util_kg"] = int(clean_util)
                except ValueError:
                    pass

        mmr_m = re.search(
            r"(?:(?:\(O\.1(?:\.2)?\)|O\.1(?:\.2)?)\s*(?:MMR\s*c\/f|MMR\s*con\s*freno)|MMR\s*c\/f)[\s:]*([0-9\.\, ]+)\s*(?:kg)?",
            text,
            re.IGNORECASE,
        )
        if mmr_m:
            clean_mmr = re.sub(r"[^\d]", "", mmr_m.group(1))
            if clean_mmr:
                try:
                    mmr_amb_fre_kg = int(clean_mmr)
                except ValueError:
                    pass

        # 8. Estat ITV Actual
        res_itv = re.search(r"(?:Resultat|Resultado|Estat\s*ITV|Veredicte)[\s:]*([^\n\r]+)", text, re.IGNORECASE)
        res_str = res_itv.group(1).upper() if res_itv else text.upper()
        if "FAVORABLE AMB DEFECTES LLEUS" in res_str or "DEFECTES LLEUS" in res_str or "DEFECTOS LEVES" in res_str or "LEVE" in res_str:
            resultat["estat_itv"] = "FAVORABLE_LEUS"
        elif "DESFAVORABLE" in res_str or "NO APTE" in res_str or "NO APTO" in res_str:
            resultat["estat_itv"] = "DESFAVORABLE"
        elif "NEGATIVA" in res_str or "INACTIVAT" in res_str:
            resultat["estat_itv"] = "NEGATIVA"
        elif "FAVORABLE" in res_str or "APTE" in res_str or "APTO" in res_str:
            resultat["estat_itv"] = "FAVORABLE"

        # 9. Data Pròxima ITV
        prox_matches = re.findall(
            r"(?:Pr[oò]xima\s*ITV|Propera\s*ITV|Venciment\s*ITV|Proper\s*venciment|Validesa\s*fins|V[aá]lida\s*hasta|V[aá]lida\s*fins|Pr[oó]xima\s*inspecci[oó]n|Caducitat\s*ITV|Data\s*(?:de\s*)?caducitat\s*(?:propera\s*)?itv)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if prox_matches:
            valid_dates: List[str] = [d for m in prox_matches if (d := _normalitzar_data_iso(m)) is not None]
            if valid_dates:
                resultat["data_proxima_itv"] = max(valid_dates)

        # 10. Data Inspecció ITV i Data Matriculació (Codi UE B)
        insp_m = re.search(
            r"(?:Data\s*Inspecci[oó]|Data\s*d'inspecci[oó]|Fecha\s*inspecci[oó]n)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if insp_m:
            resultat["data_inspeccio_itv"] = _normalitzar_data_iso(insp_m.group(1))

        matr_m = re.search(
            r"(?:(?:\(B\)|B\.)\s*(?:Fecha\s*(?:de\s*)?(?:primera|1[aª])\s*matr[íi]cula|Data\s*(?:de\s*)?(?:primera|1[aª])\s*matr[íi]cula)|(?:\([A-Z0-9\.]+\)|[A-Z0-9\.]+\s*)?(?:Data\s*Matriculaci[oó]|Data\s*1[aª]\s*matriculaci[oó]|Fecha\s*matriculaci[oó]n|Fecha\s*1[aª]\s*matriculaci[oó]n|Fecha\s*de\s*primera\s*matr[íi]cula))[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if matr_m:
            resultat["data_matriculacio"] = _normalitzar_data_iso(matr_m.group(1))

        # 11. Odòmetre / Quilometratge
        km_matches = re.findall(
            r"(?:Lectura\s*km|Quilometratge|Kilometraje|Od[oò]metre|Odometro|Lectura\s*od[oò]metre|(?:(?<!desde\s)(?<!des de\s)\bKm\b))[\s:]*([0-9\.\, ]+)",
            text,
            re.IGNORECASE,
        )
        if km_matches:
            km_vals: List[int] = []
            for km_str in km_matches:
                clean_km = re.sub(r"[^\d]", "", km_str)
                if clean_km:
                    try:
                        val_km = int(clean_km)
                        if val_km > 0 and not ("desde km" in text.lower() and val_km == 0):
                            km_vals.append(val_km)
                    except ValueError:
                        pass
            if km_vals:
                resultat["odometre_acumulat"] = max(km_vals)

        # 12. Assegurança (Companyia, Pòlissa, Caducitat)
        comp_m = re.search(
            r"(?:Companyia\s*asseguradora|Entitat\s*asseguradora|Companyia|Asseguradora|Aseguradora)[\s:]*([^\n\r]+)",
            text,
            re.IGNORECASE,
        )
        if comp_m:
            cand_comp = comp_m.group(1).strip()
            cand_comp = re.sub(r"^(?:Asseguradora|Aseguradora|Companyia)[\s:]*", "", cand_comp, flags=re.IGNORECASE).strip()
            for c_cand in COMPANYIES_ASSEGURANCES_CONEGUDES:
                if re.search(r"\b" + re.escape(c_cand) + r"\b", cand_comp, re.IGNORECASE):
                    cand_comp = c_cand.title()
                    break
            if len(cand_comp) > 2:
                resultat["companyia_asseguradora"] = cand_comp

        if not resultat["companyia_asseguradora"]:
            for c_cand in COMPANYIES_ASSEGURANCES_CONEGUDES:
                if re.search(r"\b" + re.escape(c_cand) + r"\b", text, re.IGNORECASE):
                    resultat["companyia_asseguradora"] = c_cand.title()
                    break

        pol_m = re.search(
            r"(?:(?:N[úu]m\.?|N[úu]mero|Nº)\s*(?:de\s*)?)?P[oòó]li(?:ss|[sz])a(?:\s*(?:de\s*)?(?:flota|colectiva|individual|n[úu]m\.?|nº|numero))?[\s:]+([A-Z0-9\-_/]{5,})",
            text,
            re.IGNORECASE,
        )
        if pol_m:
            cand_pol = pol_m.group(1).strip()
            if cand_pol.upper() not in ("FLOTA", "COLECTIVA", "INDIVIDUAL", "SEGUROS"):
                resultat["polissa_asseguranca"] = cand_pol

        cad_m = re.search(
            r"(?:Vencimiento\s*(?:de\s*la\s*anualidad)?|Venciment\s*(?:de\s*l'anualitat)?|Venciment\s*(?:asseguran[cç]a)?|Caducitat\s*(?:asseguran[cç]a)?|Vencimiento|Validesa\s*fins|Efecte\s*fins|Data\s*(?:de\s*)?venciment|Data\s*(?:de\s*)?caducitat)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if cad_m:
            resultat["data_caducitat_asseguranca"] = _normalitzar_data_iso(cad_m.group(1))

        # 13. Servei DGT i Règim d'Adquisició
        servei_dgt_m = re.search(r"(?:Servicio\s*(?:al\s*que\s*se\s*destina)?|C[oó]digo\s*DGT)[\s:]*([A-Z0-9]{3})", text, re.IGNORECASE)
        if servei_dgt_m:
            codi_srv = servei_dgt_m.group(1).upper()
            if codi_srv == "A12":
                resultat["regim_adquisicio"] = "RENTING"
            elif codi_srv in ("B00", "B09"):
                resultat["regim_adquisicio"] = "PROPIETAT"

        if not resultat["regim_adquisicio"]:
            if re.search(
                r"\b(l[ií]sing|leasing)\b|(?:arrendament\s*financer|arrendamiento\s*financiero|opci[oó]\s*de\s*compra|opci[oó]n\s*de\s*compra|valor\s*residual)",
                text,
                re.IGNORECASE,
            ) and not re.search(r"\b(renting|r[eèé]nting)\b", text, re.IGNORECASE):
                resultat["regim_adquisicio"] = "LEASING"
            elif re.search(
                r"\b(renting|leasing|l[ií]sing|arval|alphabet|leaseplan|ald\s*automotive|santander\s*consumer\s*renting|santander\s*renting|bbva\s*autorenting|bansacar|caixarenting|northgate|ayvens)\b|"
                r"(?:arrendament\s*financer|arrendamiento\s*financiero|arrendament\s*(?:operatiu\s*)?a\s*llarg\s*termini|arrendamiento\s*(?:operativo\s*)?a\s*largo\s*plazo|arrendament\s*sense\s*conductor|arrendamiento\s*sin\s*conductor|arrendatari\s*a\s*llarg\s*termini|arrendatario\s*largo\s*plazo|quota\s*(?:de\s*)?r[eèé]nting|cuota\s*(?:de\s*)?renting|contracte\s*de\s*r[eèé]nting|contrato\s*de\s*renting)",
                text,
                re.IGNORECASE,
            ):
                resultat["regim_adquisicio"] = "RENTING"
            elif re.search(
                r"\b(lloguer|alquiler|rent\s*a\s*car|rentacar|sixt|europcar|hertz|avis|enterprise|goldcar|centauro|record\s*go|budget|ok\s*mobility)\b|"
                r"(?:alquiler\s*sin\s*conductor|lloguer\s*sense\s*conductor|contracte\s*de\s*lloguer|contrato\s*de\s*alquiler|vehicle\s*de\s*lloguer|veh[íi]culo\s*de\s*alquiler)",
                text,
                re.IGNORECASE,
            ):
                resultat["regim_adquisicio"] = "LLOGUER"
            elif re.search(
                r"(?:regim|r[eèé]gimen)[\s:]*(?:substituci[oó]|sustituci[oó]n)|\b(vehicle\s*de\s*substituci[oó]\s*temporal|veh[íi]culo\s*de\s*sustituci[oó]n\s*temporal|vehicle\s*de\s*cortesia|veh[íi]culo\s*de\s*cortes[íi]a)\b",
                text,
                re.IGNORECASE,
            ):
                resultat["regim_adquisicio"] = "SUBSTITUCIO"
            elif re.search(
                r"(?:es\s*el\s*propietario|propietari\s*del\s*vehicle|propietario\s*del\s*veh[íi]culo|compraventa|compra-venda|factura\s*de\s*compra|adquisici[oó]n\s*en\s*propiedad|adquisici[oó]\s*en\s*propietat|adquirido\s*en\s*propiedad|adquirit\s*en\s*propietat|en\s*propiedad|en\s*propietat|compra\s*directa|tomador\s*(?:y|i|\/)\s*propietario)|\b(compra|propietat|propiedad)\b",
                text,
                re.IGNORECASE,
            ):
                resultat["regim_adquisicio"] = "PROPIETAT"

        # LÍMIT DE QUILÒMETRES CONTRACTUAL
        if resultat["regim_adquisicio"] in ("RENTING", "LEASING", "LLOGUER"):
            lim_m = re.search(
                r"(?:L[ií]mit\s*(?:contractual|de\s*km|anual)?|L[ií]mite\s*(?:contractual|de\s*km|anual)?|Km\s*(?:m[aá]ximos|contractuales))[\s\w]*(?:km)?[\s:]*([0-9\.\, ]+)",
                text,
                re.IGNORECASE,
            )
            if lim_m:
                try:
                    clean_lim = re.sub(r"[^\d]", "", lim_m.group(1))
                    if clean_lim and int(clean_lim) >= 1000:
                        resultat["renting_limit_km"] = int(clean_lim)
                except ValueError:
                    pass
        else:
            resultat["renting_limit_km"] = None

        # 14. Detalls de Rènting Estès
        if resultat.get("regim_adquisicio") == "RENTING" or re.search(r"\b(arval|alphabet|leaseplan|ald\s*automotive|bansacar|northgate)\b", text, re.IGNORECASE):
            if re.search(r"\barval\b", text, re.IGNORECASE):
                resultat["empresa_renting"] = "Arval Service Lease"
            elif re.search(r"\balphabet\b", text, re.IGNORECASE):
                resultat["empresa_renting"] = "Alphabet"
            elif re.search(r"\bleaseplan\b", text, re.IGNORECASE):
                resultat["empresa_renting"] = "LeasePlan"
            elif re.search(r"\bbansacar\b", text, re.IGNORECASE):
                resultat["empresa_renting"] = "Bansacar"

            contracte_m = re.search(
                r"(?:ANEXO\s*CONTRATO\s*VEH[ÍI]CULO|ANEXO\s*CONTRATO|CONTRATO\s*VEH[ÍI]CULO)[\s:]*([A-Z0-9\-_]{5,})",
                text,
                re.IGNORECASE,
            ) or re.search(
                r"(?:REFERENCIA\s*CONTRATO\s*MAESTRO|REFERENCIA\s*CONTRATO|N[ÚU]M(?:\.|ERO)?\s*CONTRATO)[\s:]*([A-Z0-9\-_]{5,})",
                text,
                re.IGNORECASE,
            )
            if contracte_m:
                resultat["num_contracte_renting"] = contracte_m.group(1).strip()

            venc_rent_m = re.search(
                r"(?:FECHA\s*DE\s*FINALIZACI[OÓ]N\s*CONTRATO|Venciment\s*contracte|vencen\s*el\s*pr[oó]ximo)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
                text,
                re.IGNORECASE,
            )
            if venc_rent_m:
                resultat["data_venciment_renting"] = _normalitzar_data_iso(venc_rent_m.group(1))

        # 15. Titular (Codi UE C.1.1), Titular NIF (Codi UE C.1.2) i Arrendatari NIF
        titular_m = re.search(
            r"(?:(?:\(C\.1(?:\.1)?\)|C\.1(?:\.1)?)\s*(?:Apellidos\s*o\s*raz[oó]n\s*social|Cognoms\s*o\s*ra[oó]\s*social)|(?:\([A-Z0-9\.]+\)|[A-Z0-9\.]+\s*)?(?:Apellidos\s*o\s*raz[oó]n\s*social|Cognoms\s*o\s*ra[oó]\s*social|Tomador\s*(?:\/|\s*y\s*|\s*i\s*)\s*Asegurado|Tomador|Titular))[\s:]+([A-Za-z0-9À-ÿ\s\.,\-]+)",
            text,
            re.IGNORECASE,
        )
        if titular_m:
            cand_tit = titular_m.group(1).strip().splitlines()[0].strip("[](){}:;").strip()
            if len(cand_tit) > 3 and not any(cand_tit.lower().startswith(x) for x in ("ford", "renault", "iveco", "data", "nif", "cif", "datos")):
                resultat["titular"] = cand_tit

        nif_tit_m = re.search(
            r"(?:(?:\(C\.1\.2\)|C\.1\.2)\s*(?:Nombre\s*\/)?\s*NIF|(?:(?:Tomador|Propietari[ao]|Titular)[^\n\r]*?NIF[^\n\r]*?|NIF\s*\/\s*CIF[^\n\r]*?(?:Tomador|Propietari|Titular)))[\s:]*([A-HJ-NP-SU-W0-9][0-9]{7}[A-Z0-9]|[A-Z]-[0-9]{7,8}-[A-Z0-9]|[0-9]{8}[A-Z])",
            text,
            re.IGNORECASE,
        )
        if nif_tit_m:
            resultat["titular_nif"] = nif_tit_m.group(1).strip().replace(" ", "")

        nif_arr_m = re.search(
            r"(?:"
            r"ARRENDATARIO\s*(?:A\s*LARGO\s*PLAZO|LARGO\s*PLAZO)[\s:]*"
            r"|NIF\s*(?:\/\s*CIF)?\s*(?:del\s*)?Arrendatari[ao]?[\s:\-]+"
            r"|Arrendatari[ao]?[^\n\r:]*?(?:NIF|CIF)[\s:\-]+"
            r"|Arrendatari[ao]?[^\n\r]*\n\s*(?:-\s*)?(?:NIF|CIF|NIF\s*\/\s*CIF)[\s:\-]+"
            r")"
            r"([A-HJ-NP-SU-W0-9][0-9]{7}[A-Z0-9]|[0-9]{8}[A-Z])",
            text,
            re.IGNORECASE,
        )
        if nif_arr_m:
            resultat["arrendatari_nif"] = nif_arr_m.group(1).strip().replace(" ", "")

        # 16. Dades Pesants (Tacògraf, Targeta de transport REAT/MITMA, Visat)
        targeta_trans_m = re.search(
            r"(?:CLAU\s*I\s*N[ÚU]MERO\s*D'AUTORITZACI[OÓ]|AUTORIZACI[OÓ]N\s*DE\s*TRANSPORTE|TARGETA\s*MPC|TARJETA\s*MPC)[\s:]*([A-Z0-9 \-]+)",
            text,
            re.IGNORECASE,
        )
        if targeta_trans_m:
            dades_pesants_dict["targeta_transport_num"] = targeta_trans_m.group(1).strip()

        visat_trans_m = re.search(
            r"(?:DATA\s*PROPER\s*VISAT\s*OBLIGATORI|PR[OÓ]XIMO\s*VISADO\s*OBLIGATORIO)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if visat_trans_m:
            dades_pesants_dict["data_visat_transport"] = _normalitzar_data_iso(visat_trans_m.group(1))

        tac_m = re.search(r"(?:Tac[oó]grafo?\s*(?:Digital)?|Tac[oó]graf)[\s:]*([^\n\r]+)", text, re.IGNORECASE)
        if tac_m:
            cand_tac = tac_m.group(1).strip().splitlines()[0]
            if len(cand_tac) > 2:
                dades_pesants_dict["tacograf_model"] = cand_tac

        calib_tac_m = re.search(
            r"(?:v[aà]lida\s*fins\s*al|calibrado\s*hasta|fecha\s*calibrado|calibratge\s*tac[oó]graf)[\s:]*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if calib_tac_m:
            dades_pesants_dict["data_calibratge_tacograf"] = _normalitzar_data_iso(calib_tac_m.group(1))

        if dades_pesants_dict:
            resultat["dades_pesants"] = dades_pesants_dict

        # 17. Equipament Homologat i Reformes Reglamentàries
        if re.search(r"\b(gr[uú]a|palfinger|hiab|fassi)\b", text, re.IGNORECASE):
            equipament_detectat.append("GRUA")
        if re.search(r"\btac[oó]grafo?\b", text, re.IGNORECASE):
            equipament_detectat.append("TACOGRAF")
        if re.search(r"\b(plataforma\s*elevadora|dhollandia|zepro)\b", text, re.IGNORECASE):
            equipament_detectat.append("PLATAFORMA ELEVADORA")
        if re.search(r"\b(enganche|ringfeder|bola\s*remolc|remolc|enganxall)\b", text, re.IGNORECASE):
            equipament_detectat.append("ENGANXALL")
        if re.search(r"\blimitador\s*de\s*velocidad\b", text, re.IGNORECASE):
            equipament_detectat.append("LIMITADOR VELOCITAT")
        if re.search(r"\b(caixa\s*oberta|caja\s*abierta|basculante)\b", text, re.IGNORECASE):
            equipament_detectat.append("CAIXA BASCULANT")

        resultat["equipament_homologat"] = sorted(list(set(equipament_detectat)))

        # 18. Tipus de document detectat
        if re.search(r"REGISTRE\s*REAT|TARGETA\s*MPC|AUTORITZACI[OÓ]\s*DE\s*TRANSPORT", text, re.IGNORECASE):
            resultat["tipus_document"] = "TARGETA_TRANSPORT"
        elif re.search(r"CERTIFICADO\s*DE\s*ARRENDAMIENTO|CONTRATO\s*DE\s*RENTING|RENTING\s*OPERATIVO", text, re.IGNORECASE):
            resultat["tipus_document"] = "CONTRACTE_RENTING"
        elif re.search(r"PERMISO\s*DE\s*CIRCULACI[OÓ]N|PERM[IÍ]S\s*DE\s*CIRCULACI[OÓ]", text, re.IGNORECASE):
            resultat["tipus_document"] = "PERMIS_CIRCULACIO"
        elif re.search(r"P[OÒÓ]LI(?:SS|[SZ])A|ASSEGURAN[CÇ]A|ASEGURADORA|PRIMA|TOMADOR|SEGURO\s*DE\s*VEH[IÍ]CULOS", text, re.IGNORECASE):
            resultat["tipus_document"] = "ASSEGURANCA"
        elif re.search(r"CONTRATO\s*DE\s*ALQUILER|ARRENDAMIENTO", text, re.IGNORECASE):
            resultat["tipus_document"] = "CONTRACTE"
        elif re.search(r"ITV|FITXA\s*T[EÈ]CNICA|INSPECCI[OÓ]|TARGETA\s*ITV", text, re.IGNORECASE):
            resultat["tipus_document"] = "ITV"
        elif re.search(r"REPARACI[OÓ]|TALLER|MANTENIMENT|CANVI\s*D'OLI", text, re.IGNORECASE):
            resultat["tipus_document"] = "MANTENIMENT"
        else:
            resultat["tipus_document"] = "GENERAL"

    # Suport d'IA via pipeline unificat (Text-first -> Vision fallback) si manca bastidor o matrícula
    llm_mode: Optional[str] = None
    if (not resultat["matricula"] or not resultat["bastidor"]) and node_ia_url:
        prompt = (
            "Extractor OCR documentació vehicle Espanya (eITV, Permís DGT, Assegurança, Rènting). "
            "Retorna NOMÉS JSON minificat en 1 línia sense ``` ometent claus null.\n"
            "Claus: matricula(A), data_matriculacio(B,YYYY-MM-DD), titular(C.1.1), titular_nif(C.1.2), "
            "arrendatari_nif, marca(D.1), model(D.3), bastidor(E,VIN 17 chars), mma_kg(F.2,int), "
            "tara_kg(G,int), carrega_util_kg(int), mmr_amb_fre_kg(O.1.2,int), categoria_ue(J), "
            "servei_dgt(A12/B00), tipus(DIESEL|GASOLINA|EV|PHEV|MAQUINARIA|REMOLC), "
            "distintiu_ambiental(ZERO|ECO|C|B|SENSE), odometre_acumulat(int), "
            "estat_itv(FAVORABLE|FAVORABLE_LEUS|DESFAVORABLE|NEGATIVA), data_proxima_itv(YYYY-MM-DD), "
            "data_inspeccio_itv(YYYY-MM-DD), companyia_asseguradora, polissa_asseguranca, "
            "data_caducitat_asseguranca(YYYY-MM-DD), regim_adquisicio(PROPIETAT|RENTING|LEASING|LLOGUER), "
            "empresa_renting, num_contracte_renting, data_venciment_renting(YYYY-MM-DD), "
            "renting_limit_km(int), equipament_homologat(llista)."
        )
        ai_res, llm_mode = await _invocar_llm_ocr_estrategic(
            prompt_sistema=prompt,
            bundle=bundle,
            file_bytes=file_bytes,
            max_tokens=800,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            validator=lambda d: bool(d.get("matricula") or d.get("bastidor") or d.get("polissa_asseguranca")),
        )
        if ai_res:
            for k in resultat:
                if ai_res.get(k) is not None and not resultat.get(k):
                    resultat[k] = ai_res[k]
            if ai_res.get("mmr_amb_fre_kg") and not mmr_amb_fre_kg:
                try:
                    mmr_amb_fre_kg = int(ai_res["mmr_amb_fre_kg"])
                except (ValueError, TypeError):
                    pass
            if ai_res.get("servei_dgt") and not resultat.get("regim_adquisicio"):
                if str(ai_res["servei_dgt"]).upper() == "A12":
                    resultat["regim_adquisicio"] = "RENTING"
                elif str(ai_res["servei_dgt"]).upper() in ("B00", "B09"):
                    resultat["regim_adquisicio"] = "PROPIETAT"

    # =========================================================================
    # NORMALITZACIÓ POST-OCR DETERMINISTA (Python Pur, Sense confiar en el LLM)
    # =========================================================================

    # 1. Sanitització de Matrícula (Format Modern ^\d{4}-[BCDFGHJKLMNPRSTVWXYZ]{3}$ o Històric Provincial)
    if resultat.get("matricula"):
        raw_m = str(resultat["matricula"]).strip().upper()
        modern_m = re.match(r"^(\d{4})[ -]?([BCDFGHJKLMNPRSTVWXYZ]{3})$", raw_m)
        if modern_m:
            resultat["matricula"] = f"{modern_m.group(1)}-{modern_m.group(2)}"
        else:
            prov_m = re.match(r"^([A-Z]{1,2})[ -]?(\d{4})[ -]?([A-Z]{1,2})$", raw_m)
            if prov_m:
                resultat["matricula"] = f"{prov_m.group(1)}-{prov_m.group(2)}-{prov_m.group(3)}"
            else:
                prov2_m = re.match(r"^([A-Z]{1,2})[ -]?(\d{6})$", raw_m)
                if prov2_m:
                    resultat["matricula"] = f"{prov2_m.group(1)}-{prov2_m.group(2)}"

    # 2. Sanitització de VIN Bastidor (ISO 3779: 17 caràcters alfanumèrics excloent I, O, Q)
    if resultat.get("bastidor"):
        raw_vin = re.sub(r"[\s\-_]", "", str(resultat["bastidor"]).strip().upper())
        if re.match(r"^[A-HJ-NPR-Z0-9]{17}$", raw_vin):
            resultat["bastidor"] = raw_vin
        elif len(raw_vin) == 17:
            # Correcció d'errors típics d'OCR (O -> 0, Q -> 0, I -> 1)
            fixed_vin = raw_vin.replace("O", "0").replace("Q", "0").replace("I", "1")
            if re.match(r"^[A-HJ-NPR-Z0-9]{17}$", fixed_vin):
                resultat["bastidor"] = fixed_vin
        elif re.match(r"^[A-HJ-NPR-Z0-9]{11,18}$", raw_vin):
            resultat["bastidor"] = raw_vin

    # 3. Càlcul determinista de Càrrega Útil (kg) si no ve explícit
    if not resultat.get("carrega_util_kg") and resultat.get("mma_kg") and resultat.get("tara_kg"):
        if resultat["mma_kg"] > resultat["tara_kg"]:
            resultat["carrega_util_kg"] = resultat["mma_kg"] - resultat["tara_kg"]

    # 4. Lògica determinista de Pesants, Carnet Requerit i CAP
    # Si mma_kg > 3500 o categoria_ue in ("N2", "N3"): forçar carnet_necessari = "C" i requereix_cap = True
    # (o "C+E" si mmr_amb_fre_kg > 750 i porta enganxall)
    is_pesant = False
    if resultat.get("mma_kg") and resultat["mma_kg"] > 3500:
        is_pesant = True
    if resultat.get("categoria_ue") in ("N2", "N3", "M2", "M3"):
        is_pesant = True

    has_trailer = False
    if (mmr_amb_fre_kg and mmr_amb_fre_kg > 750) and (
        "ENGANXALL" in (resultat.get("equipament_homologat") or [])
        or "enganche" in text.lower()
        or "remolc" in text.lower()
    ):
        has_trailer = True

    if is_pesant:
        resultat["requereix_cap"] = True
        if has_trailer:
            resultat["carnet_necessari"] = "C+E"
        else:
            resultat["carnet_necessari"] = "C"
    else:
        resultat["requereix_cap"] = False
        if not resultat.get("carnet_necessari"):
            resultat["carnet_necessari"] = "B+E" if has_trailer else "B"

    # Assegurar consistència de límit km segons règim d'adquisició
    if resultat.get("regim_adquisicio") not in ("RENTING", "LEASING", "LLOGUER"):
        resultat["renting_limit_km"] = None

    trobat = bool(
        resultat.get("matricula")
        or resultat.get("bastidor")
        or (resultat.get("companyia_asseguradora") and resultat.get("polissa_asseguranca"))
        or (resultat.get("marca") and resultat.get("model"))
        or resultat.get("data_proxima_itv")
    )
    resultat["status"] = ESTAT_EXTRET_AUTOMATIC if trobat else ESTAT_REVISIO_MANUAL
    resultat["confidence"] = 0.95 if trobat else 0.0
    total_ms = int((time.perf_counter() - t0) * 1000)
    resultat["ocr_meta"] = {
        "source": bundle.source,
        "motor": llm_mode or bundle.source,
        "llm_usat": bool(llm_mode),
        "ocr_ms": bundle.ocr_ms,
        "durada_ms": total_ms,
    }
    logger.info(
        "[OCR] domini=VEHICLE source=%s motor=%s llm=%s durada_ms=%d",
        bundle.source,
        llm_mode or bundle.source,
        bool(llm_mode),
        total_ms,
    )
    return resultat


async def processar_ocr_proveidor(
    file_bytes: bytes,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Extracció OCR per a alta ràpida de proveïdors a 1-clic."""
    t0 = time.perf_counter()
    bundle = await _preparar_contingut_ocr(file_bytes)
    text = bundle.text
    resultat: Dict[str, Any] = {
        "status": ESTAT_REVISIO_MANUAL,
        "confidence": 0.0,
        "nif": None,
        "rao_social": None,
        "nom_comercial": None,
        "adreca": None,
        "codi_postal": None,
        "poblacio": None,
        "provincia": None,
        "telefon": None,
        "email": None,
        "web": None,
        "persona_contacte": None,
        "iban": None,
    }

    if text:
        nif_m = re.search(r"\b([A-HJ-NP-SU-W][0-9]{7}[0-9A-J]|[0-9]{8}[A-Z])\b", text.upper()) or re.search(
            r"\b[A-Z]-?[0-9]{8}\b", text.upper()
        )
        if nif_m:
            resultat["nif"] = nif_m.group(0).replace(" ", "")

        tel_m = re.search(r"\b(?:\+34\s*)?[6789][0-9]{2}[\s.\-]?[0-9]{2,3}[\s.\-]?[0-9]{2,3}[\s.\-]?[0-9]{0,2}\b", text)
        if tel_m:
            resultat["telefon"] = tel_m.group(0).strip()

        email_m = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b", text)
        if email_m:
            resultat["email"] = email_m.group(0)

        web_m = re.search(r"\b(?:https?://|www\.)[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/[^\s]*)?", text, re.IGNORECASE)
        if web_m:
            resultat["web"] = web_m.group(0)

        iban_m = re.search(r"\bES\d{2}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{2}[\s-]?\d{10}\b", text.upper())
        if iban_m:
            resultat["iban"] = iban_m.group(0).replace(" ", "").replace("-", "")

        prov_m = re.search(r"(?:Raó Social|Rao Social|Proveïdor|Distribució|Companyia)[\s:]*([^(\n\r]+)", text, re.IGNORECASE)
        if prov_m:
            resultat["rao_social"] = prov_m.group(1).strip()
        else:
            primeres = [linia.strip() for linia in text.splitlines() if linia.strip()]
            if primeres:
                resultat["rao_social"] = primeres[0]

        adreca_m = re.search(r"(?:Adreça|Dirección|Domicili)[\s:]*([^(\n\r]+)", text, re.IGNORECASE)
        if adreca_m:
            resultat["adreca"] = adreca_m.group(1).strip()

        from app.services.pressupost_service import parsejar_adreca_fiscal

        parsed_adr = parsejar_adreca_fiscal(resultat["adreca"], None, None, None)
        if parsed_adr.get("codi_postal"):
            resultat["codi_postal"] = parsed_adr["codi_postal"]
        if parsed_adr.get("poblacio"):
            resultat["poblacio"] = parsed_adr["poblacio"]
        if parsed_adr.get("provincia"):
            resultat["provincia"] = parsed_adr["provincia"]

    llm_mode: Optional[str] = None
    if (not resultat["nif"] or not resultat["rao_social"] or not resultat["iban"]) and node_ia_url:
        prompt = (
            "Extractor OCR fiscal de proveïdor. Retorna NOMÉS JSON minificat en 1 línia sense ``` ometent claus null: "
            "nif, rao_social, nom_comercial, adreca, codi_postal, poblacio, provincia, telefon, email, web, persona_contacte, iban."
        )
        ai_res, llm_mode = await _invocar_llm_ocr_estrategic(
            prompt_sistema=prompt,
            bundle=bundle,
            file_bytes=file_bytes,
            max_tokens=360,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            validator=lambda d: bool(d.get("nif") or d.get("rao_social")),
        )
        if ai_res:
            for k in (
                "nif",
                "rao_social",
                "nom_comercial",
                "adreca",
                "codi_postal",
                "poblacio",
                "provincia",
                "telefon",
                "email",
                "web",
                "persona_contacte",
                "iban",
            ):
                if ai_res.get(k) and not resultat.get(k):
                    resultat[k] = ai_res[k]

    trobat = bool(resultat.get("nif") or resultat.get("rao_social"))
    resultat["status"] = ESTAT_EXTRET_AUTOMATIC if trobat else ESTAT_REVISIO_MANUAL
    resultat["confidence"] = 0.95 if trobat else 0.0
    total_ms = int((time.perf_counter() - t0) * 1000)
    resultat["ocr_meta"] = {
        "source": bundle.source,
        "motor": llm_mode or bundle.source,
        "llm_usat": bool(llm_mode),
        "ocr_ms": bundle.ocr_ms,
        "durada_ms": total_ms,
    }
    logger.info(
        "[OCR] domini=PROVEIDOR source=%s motor=%s llm=%s durada_ms=%d",
        bundle.source,
        llm_mode or bundle.source,
        bool(llm_mode),
        total_ms,
    )
    return resultat


async def processar_tiquet_ocr(
    file_bytes: bytes,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Extracció OCR de tiquets de carburant i despeses de camp."""
    t0 = time.perf_counter()
    bundle = await _preparar_contingut_ocr(file_bytes)
    text = bundle.text
    resultat: Dict[str, Any] = {
        "status": ESTAT_REVISIO_MANUAL,
        "import_euros": None,
        "litres": None,
        "data_tiquet": None,
        "nif_emissor": None,
    }

    if text:
        # NIF benzinera
        nif_m = re.search(r"\b([A-HJ-NP-SU-W][0-9]{7}[0-9A-J]|[0-9]{8}[A-Z])\b", text.upper())
        if nif_m:
            resultat["nif_emissor"] = nif_m.group(1)

        # Import total en euros (ex: Total: 65.40 €)
        imp_m = re.search(r"(?:Total|Import|Importe)[\s:]*(\d+(?:[.,]\d{1,2})?)\s*(?:€|EUR)?", text, re.IGNORECASE)
        if imp_m:
            resultat["import_euros"] = float(imp_m.group(1).replace(",", "."))

        # Litres de combustible (ex: 45.20 L)
        litres_m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*(?:L|litres|litros)\b", text, re.IGNORECASE)
        if litres_m:
            resultat["litres"] = float(litres_m.group(1).replace(",", "."))

        # Data
        data_m = re.search(r"\b(\d{2})[/.-](\d{2})[/.-](\d{4})\b", text)
        if data_m:
            resultat["data_tiquet"] = f"{data_m.group(3)}-{data_m.group(2)}-{data_m.group(1)}"

    # Si cal suport d'IA via pipeline unificat (Text-first -> Vision fallback)
    llm_mode: Optional[str] = None
    if resultat["import_euros"] is None and node_ia_url:
        prompt = (
            "Extractor OCR tiquets benzina/despeses. Retorna NOMÉS JSON minificat en 1 línia sense ``` ometent claus null: "
            "import_euros(float), litres(float), data_tiquet(YYYY-MM-DD), nif_emissor(str)."
        )
        ai_res, llm_mode = await _invocar_llm_ocr_estrategic(
            prompt_sistema=prompt,
            bundle=bundle,
            file_bytes=file_bytes,
            max_tokens=250,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            validator=lambda d: d.get("import_euros") is not None,
        )
        if ai_res:
            if ai_res.get("import_euros") is not None:
                try:
                    resultat["import_euros"] = float(ai_res["import_euros"])
                except Exception:
                    pass
            if ai_res.get("litres") is not None:
                try:
                    resultat["litres"] = float(ai_res["litres"])
                except Exception:
                    pass
            if ai_res.get("data_tiquet"):
                resultat["data_tiquet"] = str(ai_res["data_tiquet"])
            if ai_res.get("nif_emissor"):
                resultat["nif_emissor"] = str(ai_res["nif_emissor"])

    trobat = bool(resultat.get("import_euros") is not None or resultat.get("nif_emissor"))
    resultat["status"] = ESTAT_EXTRET_AUTOMATIC if trobat else ESTAT_REVISIO_MANUAL
    resultat["confidence"] = 0.95 if trobat else 0.0
    total_ms = int((time.perf_counter() - t0) * 1000)
    resultat["ocr_meta"] = {
        "source": bundle.source,
        "motor": llm_mode or bundle.source,
        "llm_usat": bool(llm_mode),
        "ocr_ms": bundle.ocr_ms,
        "durada_ms": total_ms,
    }
    logger.info(
        "[OCR] domini=TIQUET source=%s motor=%s llm=%s durada_ms=%d",
        bundle.source,
        llm_mode or bundle.source,
        bool(llm_mode),
        total_ms,
    )
    return resultat


@dataclass
class ReceiptOCRData:
    """Resultat normalitzat de l'extracció OCR de tiquets a /gestio."""

    confidence: float
    total_eur: float
    tax_base_eur: Optional[float]
    quota_iva_eur: Optional[float]
    iva_pct: float
    vendor_name: str
    vendor_nif: Optional[str]
    buyer_nif: Optional[str]
    date_str: str
    has_mixed_fuel_and_adblue: bool
    raw_text: str = ""


async def extract_receipt_ocr_data(
    file_bytes: bytes,
    *,
    filename: Optional[str] = None,
    node_ia_url: Optional[str] = None,
    vault_token: Optional[str] = None,
    empresa_nif: Optional[str] = None,
) -> ReceiptOCRData:
    """
    Motor OCR de /gestio per a tiquets de camp (Spec 018 RF-08, RF-08.1, RF-13, RF-17, EDGE-08).
    Extreu text incrustat/PDF/Tesseract i, si escau, invoca el node IA sobirà via pipeline unificat.
    """
    bundle = await _preparar_contingut_ocr(file_bytes, filename=filename)
    text = bundle.text

    confidence: Optional[float] = None
    total_eur: Optional[float] = None
    tax_base_eur: Optional[float] = None
    quota_iva_eur: Optional[float] = None
    iva_pct = 21.0
    vendor_name: Optional[str] = None
    vendor_nif: Optional[str] = None
    buyer_nif: Optional[str] = None
    date_str: Optional[str] = None
    has_mixed_fuel_and_adblue = False

    if text:
        low = text.lower()
        conf_m = re.search(r"(?:confidence|confiança|confianza)[\s:]*([01](?:[.,]\d+)?)", low)
        if conf_m:
            try:
                confidence = float(conf_m.group(1).replace(",", "."))
                if confidence > 1.0:
                    confidence = confidence / 100.0
            except ValueError:
                pass

        vend_m = re.search(
            r"(?:prove[iï]dor|proveedor|vendor|ra[oó]\s*social|establiment)[\s:]+([^\n;|]+)",
            text,
            re.IGNORECASE,
        )
        if vend_m:
            vendor_name = vend_m.group(1).strip()[:120]

        buyer_m = re.search(
            r"(?:nif\s*comprador|cif\s*comprador|nif\s*client[e]?|comprador|client[e]?)[\s:]+([A-HJ-NP-SU-W0-9]{8,10})",
            text,
            re.IGNORECASE,
        )
        if buyer_m:
            buyer_nif = buyer_m.group(1).upper()

        emissor_m = re.search(
            r"(?:nif\s*(?:emissor|prove[iï]dor|proveedor|vendor)|cif\s*(?:emissor|prove[iï]dor))[\s:]+([A-HJ-NP-SU-W0-9]{8,10})",
            text,
            re.IGNORECASE,
        )
        if emissor_m:
            vendor_nif = emissor_m.group(1).upper()

        # Fallback: tots els NIFs presents al text
        all_nifs = re.findall(
            r"\b([A-HJ-NP-SU-W][0-9]{7}[0-9A-J]|[0-9]{8}[A-Z])\b",
            text.upper(),
        )
        emp_nif_norm = empresa_nif.strip().upper() if empresa_nif else None
        for n in all_nifs:
            if emp_nif_norm and n == emp_nif_norm:
                buyer_nif = buyer_nif or n
            elif not vendor_nif and n != buyer_nif:
                vendor_nif = n

        tot_m = re.search(
            r"(?:total|import\s*total|importe\s*total|import|importe)[\s:=]*(\d+(?:[.,]\d{1,2})?)\s*(?:€|eur)?",
            text,
            re.IGNORECASE,
        )
        if tot_m:
            total_eur = float(tot_m.group(1).replace(",", "."))

        base_m = re.search(
            r"(?:base\s*imposable|base\s*imponible|base)[\s:=]*(\d+(?:[.,]\d{1,2})?)",
            text,
            re.IGNORECASE,
        )
        if base_m:
            tax_base_eur = float(base_m.group(1).replace(",", "."))

        iva_m = re.search(
            r"(?:quota\s*iva|cuota\s*iva|iva\s*\d+%?)[\s:=]*(\d+(?:[.,]\d{1,2})?)",
            text,
            re.IGNORECASE,
        )
        if iva_m:
            quota_iva_eur = float(iva_m.group(1).replace(",", "."))

        d_m = re.search(r"\b(\d{4}[-/]\d{2}[-/]\d{2}|\d{2}[/.-]\d{2}[/.-]\d{4})\b", text)
        if d_m:
            date_str = _normalitzar_data_iso_general(d_m.group(1))

        has_adblue = bool(re.search(r"\b(adblue|ad-blue|urea)\b", low))
        has_fuel = bool(
            re.search(r"\b(diesel|dièsel|gasoil|gasoleo|gasóleo|carburant|gasolina|b7)\b", low)
        )
        has_mixed_fuel_and_adblue = has_adblue and has_fuel

        if not vendor_name:
            first_line = next(
                (ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 3),
                "",
            )
            if first_line and not any(
                k in first_line.lower() for k in ("total:", "nif", "cif", "confidence", "base", "iva")
            ):
                vendor_name = first_line[:80]

    # IA fallback via pipeline unificat (Text-first -> Vision fallback) si manca import o confiança
    if (total_eur is None or confidence is None) and node_ia_url:
        prompt = (
            "Extractor OCR comptable tiquets camp. Retorna NOMÉS JSON minificat en 1 línia sense ``` ometent claus null: "
            "confidence(0..1), total_eur(float), tax_base_eur(float), quota_iva_eur(float), "
            "vendor_name, vendor_nif, buyer_nif, date_str(YYYY-MM-DD), has_mixed_fuel_and_adblue(bool)."
        )
        ai_res, _llm_mode = await _invocar_llm_ocr_estrategic(
            prompt_sistema=prompt,
            bundle=bundle,
            file_bytes=file_bytes,
            max_tokens=350,
            node_ia_url=node_ia_url,
            vault_token=vault_token,
            validator=lambda d: d.get("total_eur") is not None,
        )
        if ai_res:
            try:
                if ai_res.get("confidence") is not None:
                    confidence = float(ai_res["confidence"])
                if ai_res.get("total_eur") is not None:
                    total_eur = float(ai_res["total_eur"])
                if ai_res.get("tax_base_eur") is not None:
                    tax_base_eur = float(ai_res["tax_base_eur"])
                if ai_res.get("quota_iva_eur") is not None:
                    quota_iva_eur = float(ai_res["quota_iva_eur"])
                if ai_res.get("vendor_name"):
                    vendor_name = str(ai_res["vendor_name"])
                if ai_res.get("vendor_nif"):
                    vendor_nif = str(ai_res["vendor_nif"]).upper()
                if ai_res.get("buyer_nif"):
                    buyer_nif = str(ai_res["buyer_nif"]).upper()
                if ai_res.get("date_str"):
                    date_str = _normalitzar_data_iso_general(str(ai_res["date_str"])) or date_str
                if ai_res.get("has_mixed_fuel_and_adblue") is not None:
                    has_mixed_fuel_and_adblue = bool(ai_res["has_mixed_fuel_and_adblue"])
            except Exception:
                pass

    if confidence is None:
        if total_eur is not None and total_eur > 0 and (vendor_name or vendor_nif):
            confidence = 0.95
        elif total_eur is not None and total_eur > 0:
            confidence = 0.80
        elif text.strip():
            confidence = 0.40
        else:
            confidence = 0.0

    total_final = round(float(total_eur or 0.0), 2)
    if tax_base_eur is None and total_final > 0:
        tax_base_eur = round(total_final / (1.0 + iva_pct / 100.0), 2)
    if quota_iva_eur is None and tax_base_eur is not None and total_final > 0:
        quota_iva_eur = round(total_final - tax_base_eur, 2)

    return ReceiptOCRData(
        confidence=max(0.0, min(1.0, float(confidence))),
        total_eur=total_final,
        tax_base_eur=tax_base_eur,
        quota_iva_eur=quota_iva_eur,
        iva_pct=iva_pct,
        vendor_name=vendor_name or "PROVEIDOR",
        vendor_nif=vendor_nif,
        buyer_nif=buyer_nif,
        date_str=date_str or date.today().isoformat(),
        has_mixed_fuel_and_adblue=has_mixed_fuel_and_adblue,
        raw_text=text,
    )
