"""Servei unificat de conciliació post-obra, evidències PWA i auditoria d'OT (Zero Mock Data)."""

from __future__ import annotations

import base64
import binascii
import logging
import re
import uuid
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional, Tuple

import filetype  # type: ignore[import-untyped]
from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    Article,
    AuditoriaPostObra,
    CapaAnotacio,
    CapaVectorial,
    Client,
    EinaCustodia,
    FullaPicking,
    HistorialAssignacioVehicle,
    Incidencia,
    LiniaPicking,
    Magatzem,
    OrdreTreball,
    OrdreTreballOperari,
    OrdreTreballTramTemps,
    PlanolBase,
    Pressupost,
    TiquetDespesa,
    Usuari,
    Vehicle,
)
from app.services.barema_service import (
    calcular_cost_ma_obra_real,
    obtenir_barema_empresa,
    resoldre_preu_hora_control_panel,
)
from app.services.sovereign_storage import SovereignStorageGateway

logger = logging.getLogger("sevalor.reconciliacio_ot")

ESTATS_OT_CONCLOSES = frozenset(
    {
        "COMPLERT",
        "COMPLETADA",
        "FINALITZADA",
        "TANCADA",
        "EXECUTADA_PENDENT_VALIDACIO",
        "ALBARA_SIGNAT",
        "VALIDADA_PER_FACTURAR",
        "PREFACTURADA",
        "FACTURADA",
    }
)

ESTATS_OT_NO_CONCLOSES = frozenset(
    {
        "PENDENT",
        "ASSIGNADA",
        "PROGRAMADA",
        "EN_RUTA",
        "EN_CURS",
        "EN_OBRA",
        "PAUSADA",
        "BLOQUEJADA",
        "INCIDENCIA",
    }
)

LLINDAR_MERMA_CONTINUA_PCT = 250.0
LLINDAR_MARGE_CRITIC_PCT = 15.0
MAX_SIGNATURA_BYTES = 5 * 1024 * 1024  # 5 MB

_DATA_URI_IMG_RE = re.compile(
    r"^data:image/(png|webp|jpeg|jpg);base64,(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_ALLOWED_IMG_EXTS = {"png": "image/png", "webp": "image/webp", "jpg": "image/jpeg", "jpeg": "image/jpeg"}

_RE_REF_PREFIX = re.compile(r"^\[([^\]]+)\]\s*")
_SECCIONS_MA_OBRA_KW = (
    "mà d'obra",
    "ma d'obra",
    "mà dobra",
    "instal·lació",
    "instal.lacio",
    "instal·lacio",
    "instalacio",
    "treball",
    "hores",
    "tècnic",
    "tecnic",
)
_SECCIONS_MATERIAL_KW = (
    "material",
    "subministrament",
    "recanvi",
    "article",
    "producte",
    "equipament",
    "canonad",
    "tub",
)


def _es_linia_pressupost_ma_obra(lin: Dict[str, Any]) -> bool:
    tipus = str(lin.get("tipus_linia") or "").strip().upper()
    if tipus == "MA_OBRA":
        return True
    if lin.get("operari_id"):
        return True
    if tipus in ("MATERIAL", "EINA", "DESPLACAMENT", "MAQUINARIA"):
        return False
    if lin.get("article_id") or lin.get("eina_id") or lin.get("vehicle_id"):
        return False
    seccio_l = str(lin.get("seccio") or "").strip().lower()
    return any(kw in seccio_l for kw in _SECCIONS_MA_OBRA_KW)


def _es_linia_pressupost_material(lin: Dict[str, Any]) -> bool:
    if lin.get("article_id"):
        return True
    tipus = str(lin.get("tipus_linia") or "").strip().upper()
    if tipus == "MATERIAL":
        return True
    if tipus in ("MA_OBRA", "EINA", "DESPLACAMENT", "MAQUINARIA"):
        return False
    if lin.get("eina_id") or lin.get("vehicle_id") or lin.get("operari_id"):
        return False
    seccio_l = str(lin.get("seccio") or "").strip().lower()
    return any(kw in seccio_l for kw in _SECCIONS_MATERIAL_KW)


def _normalitzar_concepte_material(concepte: str) -> Tuple[Optional[str], str]:
    raw = str(concepte or "").strip()
    m = _RE_REF_PREFIX.match(raw)
    if m:
        ref = m.group(1).strip().lower()
        nom = raw[m.end() :].strip().lower()
        return (ref or None), nom
    return None, raw.lower()


def _preu_unitari_net_linia_pressupost(lin: Dict[str, Any]) -> Decimal:
    """Retorna el preu unitari net (després del descompte de línia) d'una línia de pressupost."""
    preu = Decimal(str(lin.get("preu_unitari") or 0))
    dto = min(Decimal("100.00"), max(Decimal("0.00"), Decimal(str(lin.get("descompte_pct") or 0))))
    factor = Decimal("1.00") - (dto / Decimal("100.00"))
    if preu > 0:
        return _q2(preu * factor)
    sub = Decimal(str(lin.get("subtotal") or 0))
    qt = Decimal(str(lin.get("quantitat") or 0))
    if sub > 0 and qt > 0:
        return _q2(sub / qt)
    return Decimal("0.00")


def _tipus_iva_linia_pressupost(lin: Dict[str, Any]) -> Decimal:
    raw = lin.get("tipus_iva")
    if raw is None:
        return Decimal("21.00")
    return _q2(max(Decimal("0.00"), Decimal(str(raw))))


def _resum_ma_obra_pressupost(
    pres_ma_obra_lines: List[Dict[str, Any]],
) -> Tuple[Decimal, Decimal]:
    """Retorna (hores_totals, preu_hora_mig_net) de les partides de mà d'obra del pressupost."""
    h_total = Decimal("0.00")
    h_amb_preu = Decimal("0.00")
    imp_amb_preu = Decimal("0.00")
    for p_mo in pres_ma_obra_lines:
        q_mo = max(Decimal("0.00"), Decimal(str(p_mo.get("quantitat") or 0)))
        u_mo = _preu_unitari_net_linia_pressupost(p_mo)
        if q_mo > 0:
            h_total += q_mo
            if u_mo > 0:
                h_amb_preu += q_mo
                imp_amb_preu += _q2(q_mo * u_mo)
    rate_mig = _q2(imp_amb_preu / h_amb_preu) if h_amb_preu > 0 and imp_amb_preu > 0 else Decimal("0.00")
    return _q2(h_total), rate_mig


def _compte_pgc_per_origen(origen: str) -> str:
    """Assigna el compte comptable PGC canònic segons l'origen de la partida de pre-factura."""
    if str(origen or "").upper() in ("MATERIAL_PICKING", "MATERIAL_PRESSUPOST"):
        return "700000"
    return "705000"


def _indexar_materials_pressupost(
    pressupost_linies: List[Dict[str, Any]],
) -> Tuple[Dict[str, List[int]], Dict[str, List[int]], Dict[str, List[int]]]:
    """Indexa les línies MATERIAL del pressupost per article_id, [REF] i nom normalitzat."""
    by_art_id: Dict[str, List[int]] = {}
    by_ref: Dict[str, List[int]] = {}
    by_nom: Dict[str, List[int]] = {}
    for idx, pl in enumerate(pressupost_linies):
        if not isinstance(pl, dict) or not _es_linia_pressupost_material(pl):
            continue
        art_id_s = str(pl.get("article_id") or "").strip()
        if art_id_s:
            by_art_id.setdefault(art_id_s, []).append(idx)
        ref_k, nom_k = _normalitzar_concepte_material(str(pl.get("concepte") or ""))
        if ref_k:
            by_ref.setdefault(ref_k, []).append(idx)
        if nom_k:
            by_nom.setdefault(nom_k, []).append(idx)
    return by_art_id, by_ref, by_nom


def _trobar_linia_pressupost_article(
    art: Article,
    pressupost_linies: List[Dict[str, Any]],
    by_art_id: Dict[str, List[int]],
    by_ref: Dict[str, List[int]],
    by_nom: Dict[str, List[int]],
    matched_indices: set[int],
) -> Optional[Dict[str, Any]]:
    """Troba i marca com a conciliada la línia de pressupost corresponent a un Article de picking."""
    candidates: List[int] = []
    art_id_s = str(art.id)
    if art_id_s in by_art_id:
        candidates.extend(by_art_id[art_id_s])
    ref_l = str(art.referencia_inventari or "").strip().lower()
    if ref_l and ref_l in by_ref:
        candidates.extend(by_ref[ref_l])
    nom_l = str(art.nom or "").strip().lower()
    if nom_l and nom_l in by_nom:
        candidates.extend(by_nom[nom_l])

    first_match: Optional[Dict[str, Any]] = None
    for idx in candidates:
        matched_indices.add(idx)
        if first_match is None:
            first_match = pressupost_linies[idx]
    return first_match


async def _carregar_pressupost_vinculat_ot(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    ordre_treball_id: uuid.UUID,
) -> Tuple[Optional[Pressupost], Optional[Dict[str, Any]]]:
    """Localitza el pressupost oficial vinculat a l'OT al disc sobirà i el valida contra BD (RLS)."""
    try:
        pres_json_items = await SovereignStorageGateway.llegir_entitats_json(
            db, empresa_id, "pressupostos"
        )
        for item in pres_json_items:
            if not isinstance(item, dict):
                continue
            if str(item.get("origen", "")).startswith("COPILOT_IA"):
                continue
            if str(item.get("ordre_treball_id") or "") == str(ordre_treball_id):
                raw_pid = item.get("id")
                if not raw_pid:
                    continue
                pres_db = (
                    await db.execute(
                        select(Pressupost).where(
                            Pressupost.id == uuid.UUID(str(raw_pid)),
                            Pressupost.empresa_id == empresa_id,
                        )
                    )
                ).scalars().first()
                if pres_db:
                    return pres_db, item
    except Exception:
        return None, None
    return None, None


def _q2(val: Decimal | float | int | None) -> Decimal:
    return Decimal(str(val if val is not None else 0)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def _q3(val: Decimal | float | int | None) -> Decimal:
    return Decimal(str(val if val is not None else 0)).quantize(
        Decimal("0.001"), rounding=ROUND_HALF_UP
    )


def _es_rol_costos_interns(rol_usuari: Optional[str]) -> bool:
    """Només BOSS i SECRETARIA poden veure costos interns (PMP, cost mà d'obra, marges)."""
    return str(rol_usuari or "").upper() in {"BOSS", "SECRETARIA"}


def validar_i_decodificar_signatura_base64(
    signatura_base64: str,
    *,
    exigir_magic_bytes: bool = False,
) -> Tuple[bytes, str, str]:
    """Valida i descodifica una signatura digital en base64.

    Args:
        signatura_base64: Cadena base64 pura o Data URI (`data:image/png;base64,...`).
        exigir_magic_bytes: Si True, exigeix capçalera binària PNG/WebP/JPEG real verificada per `filetype`.

    Returns:
        Tupla `(raw_bytes, ext, content_type)`.

    Raises:
        HTTPException(422): Si el format, MIME, base64 o mida són invàlids.
    """
    raw_str = (signatura_base64 or "").strip()
    if not raw_str:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La signatura digital no pot estar buida.",
        )

    declared_ext: Optional[str] = None
    b64_body = raw_str
    if raw_str.lower().startswith("data:"):
        match = _DATA_URI_IMG_RE.match(raw_str)
        if not match:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Format de signatura no permès. Només s'accepten imatges PNG, WebP o JPEG.",
            )
        declared_ext = match.group(1).lower()
        if declared_ext == "jpeg":
            declared_ext = "jpg"
        b64_body = match.group(2).strip()

    try:
        raw_bytes = base64.b64decode(b64_body, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La signatura base64 està corrupta o no és vàlida.",
        ) from exc

    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="El contingut binari de la signatura és buit.",
        )
    if len(raw_bytes) > MAX_SIGNATURA_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La signatura supera el límit màxim de 5 MB.",
        )

    kind = filetype.guess(raw_bytes)
    detected_ext: Optional[str] = None
    if kind is not None and kind.extension in _ALLOWED_IMG_EXTS:
        detected_ext = "jpg" if kind.extension == "jpeg" else str(kind.extension)
    elif raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_ext = "png"
    elif raw_bytes.startswith(b"\xff\xd8\xff"):
        detected_ext = "jpg"
    elif len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        detected_ext = "webp"

    if exigir_magic_bytes and detected_ext is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La signatura no conté Magic Bytes d'imatge vàlids (PNG, WebP o JPEG).",
        )

    final_ext = detected_ext or declared_ext
    if final_ext not in _ALLOWED_IMG_EXTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No s'ha pogut verificar el format d'imatge de la signatura.",
        )

    return raw_bytes, final_ext, _ALLOWED_IMG_EXTS[final_ext]


async def desar_signatura_client_ot(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    ordre_treball_id: uuid.UUID,
    signatura_base64: str,
    *,
    exigir_magic_bytes: bool = False,
) -> str:
    """Valida i desa la imatge de signatura del client al disc sobirà de l'empresa."""
    raw_bytes, ext, content_type = validar_i_decodificar_signatura_base64(
        signatura_base64,
        exigir_magic_bytes=exigir_magic_bytes,
    )
    nom_fitxer = f"ot_{ordre_treball_id}_signatura_client.{ext}"
    return await SovereignStorageGateway.pujar_fitxer_binari(
        db=db,
        empresa_id=empresa_id,
        categoria="ots_historic",
        nom_fitxer=nom_fitxer,
        content=raw_bytes,
        content_type=content_type,
    )


def calcular_estat_disclaimer_ot(
    estat_ot: str,
    *,
    te_tram_obert: bool,
    validada_per_id: Optional[uuid.UUID],
    factura_id: Optional[uuid.UUID],
    factura_estat_document: Optional[str],
) -> Dict[str, Any]:
    """Determina el disclaimer canònic del header de la Fulla 360° d'una OT."""
    estat_up = str(estat_ot or "").upper()
    if factura_id is not None:
        if str(factura_estat_document or "").upper() == "ESBORRANY_PREFACTURA":
            return {
                "codi": "PREFACTURADA",
                "titol": "CONCLOSA — Pendent de facturar (Pre-factura en esborrany)",
                "descripcio": "La pre-factura Sèrie PRE està generada i pendent d'emissió fiscal definitiva.",
                "nivell": "warning",
                "es_conclosa": True,
                "es_facturada": False,
                "pot_validar": False,
                "pot_prefacturar": False,
            }
        return {
            "codi": "FACTURADA",
            "titol": "CONCLOSA I FACTURADA — Factura Veri*factu emesa",
            "descripcio": "La tasca té una factura legal emesa i inalterable associada.",
            "nivell": "success",
            "es_conclosa": True,
            "es_facturada": True,
            "pot_validar": False,
            "pot_prefacturar": False,
        }

    es_conclosa = estat_up in ESTATS_OT_CONCLOSES and not te_tram_obert
    if not es_conclosa:
        return {
            "codi": "NO_CONCLOSA",
            "titol": "NO CONCLOSA — La feina no ha finalitzat",
            "descripcio": (
                "Hi ha un tram de temps actiu o l'operari encara no ha tancat l'ordre a camp. "
                "No es pot validar ni passar a pre-facturació."
            ),
            "nivell": "neutral",
            "es_conclosa": False,
            "es_facturada": False,
            "pot_validar": False,
            "pot_prefacturar": False,
        }

    es_validada = estat_up == "VALIDADA_PER_FACTURAR" or validada_per_id is not None
    if not es_validada:
        return {
            "codi": "CONCLOSA_PENDENT_VALIDACIO",
            "titol": "CONCLOSA A CAMP — Pendent de conciliació i validació",
            "descripcio": (
                "Revisa la documentació de la PWA (fotos QA, signatura, hores, materials i incidències) "
                "i valida la fulla abans de passar-la a pre-facturació."
            ),
            "nivell": "attention",
            "es_conclosa": True,
            "es_facturada": False,
            "pot_validar": True,
            "pot_prefacturar": False,
        }

    return {
        "codi": "VALIDADA_PENDENT_FACTURAR",
        "titol": "CONCLOSA I VALIDADA — Pendent de facturar",
        "descripcio": "La fulla 360° està actualitzada i conciliada. Llista per passar a pre-facturació.",
        "nivell": "info",
        "es_conclosa": True,
        "es_facturada": False,
        "pot_validar": True,
        "pot_prefacturar": True,
    }


class ReconciliacioOTService:
    """Motor real (Zero-Mock) de conciliació documental, tècnica i econòmica d'Ordres de Treball."""

    @classmethod
    async def obtenir_conciliacio_completa(
        cls,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        ordre_treball_id: uuid.UUID,
        rol_usuari: Optional[str] = "ENGINYER",
    ) -> Dict[str, Any]:
        """Consolida totes les dades reals de camp (PWA), oficina i facturació d'una OT.

        Respecta la Barrera Econòmica:
        - `ENGINYER` veu totes les dades tècniques i les dades comercials del client
          (pressupost, tarifa PVP/h, PVP materials, pre-factura i factura final).
        - Només `BOSS` i `SECRETARIA` reben costos interns (PMP, cost mà d'obra real, marges).
        """
        mostrar_costos_interns = _es_rol_costos_interns(rol_usuari)

        ot = (
            await db.execute(
                select(OrdreTreball).where(
                    OrdreTreball.id == ordre_treball_id,
                    OrdreTreball.empresa_id == empresa_id,
                )
            )
        ).scalars().first()
        if not ot:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Ordre de treball no trobada",
            )

        # 1. Entitats base relacionades
        client_obj = (
            await db.execute(
                select(Client).where(Client.id == ot.client_id, Client.empresa_id == empresa_id)
            )
        ).scalars().first()

        validador_nom: Optional[str] = None
        if ot.validada_per_id:
            val_u = (
                await db.execute(
                    select(Usuari).where(
                        Usuari.id == ot.validada_per_id,
                        Usuari.empresa_id == empresa_id,
                    )
                )
            ).scalars().first()
            if val_u:
                validador_nom = f"{val_u.nom} {val_u.cognoms or ''}".strip()

        # 1b. Pressupost vinculat (carregat d'entrada per aplicar preus pactats, IVA i partides addicionals)
        pres_db_obj, pres_detalls_dict = await _carregar_pressupost_vinculat_ot(
            db, empresa_id, ot.id
        )
        pressupost_linies_raw: List[Dict[str, Any]] = (
            [lin for lin in (pres_detalls_dict.get("linies") or []) if isinstance(lin, dict)]
            if isinstance(pres_detalls_dict, dict)
            else []
        )
        pressupost_info: Optional[Dict[str, Any]] = (
            {
                "id": str(pres_db_obj.id),
                "numero": pres_db_obj.numero,
                "estat": pres_db_obj.estat,
                "total": float(_q2(pres_db_obj.total or 0)),
                "base_imposable": float(
                    _q2(
                        pres_detalls_dict.get("base_imposable")
                        if pres_detalls_dict and pres_detalls_dict.get("base_imposable") is not None
                        else (pres_db_obj.total or 0)
                    )
                ),
                "descompte_global_pct": float(
                    _q2(pres_detalls_dict.get("descompte_global_pct") or 0)
                    if pres_detalls_dict
                    else 0
                ),
                "created_at": pres_db_obj.created_at.isoformat() if pres_db_obj.created_at else None,
                "total_linies": len(pressupost_linies_raw),
            }
            if pres_db_obj
            else None
        )

        # Preu km pactat al pressupost (si existeix)
        pres_preu_km = Decimal("0.00")
        if isinstance(pres_detalls_dict, dict):
            raw_pkm = pres_detalls_dict.get("desplacament_preu_km")
            if raw_pkm is not None and Decimal(str(raw_pkm)) > 0:
                pres_preu_km = Decimal(str(raw_pkm))
            else:
                for sl in pres_detalls_dict.get("vehicles_desplacaments") or []:
                    if isinstance(sl, dict) and sl.get("preu_km") is not None and Decimal(str(sl["preu_km"])) > 0:
                        pres_preu_km = Decimal(str(sl["preu_km"]))
                        break

        vehicle_info: Optional[Dict[str, Any]] = None
        veh_cost_per_km = Decimal("0.32")
        veh_preu_km_facturable = pres_preu_km if pres_preu_km > 0 else Decimal("0.45")
        km_imputats_val = int(ot.km_imputats or 0)
        valor_desplacament_pvp = _q2(Decimal(km_imputats_val) * veh_preu_km_facturable) if km_imputats_val > 0 else Decimal("0.00")
        odometre_inici_reg: Optional[int] = None
        odometre_fi_reg: Optional[int] = None
        vehicle_pickout_estat: str = "PENDENT"
        veh_obj_loaded: Optional[Vehicle] = None

        if ot.vehicle_id:
            veh = (
                await db.execute(
                    select(Vehicle).where(
                        Vehicle.id == ot.vehicle_id,
                        Vehicle.empresa_id == empresa_id,
                    )
                )
            ).scalars().first()
            if veh:
                veh_obj_loaded = veh
                c_km_raw = getattr(veh, "cost_per_km_eur", None)
                if c_km_raw is not None and Decimal(str(c_km_raw)) > 0:
                    veh_cost_per_km = Decimal(str(c_km_raw))
                else:
                    p_exces_raw = getattr(veh, "preu_km_exces_eur", None)
                    if p_exces_raw is not None and Decimal(str(p_exces_raw)) > 0:
                        veh_cost_per_km = Decimal(str(p_exces_raw))
                if pres_preu_km <= 0:
                    p_km_raw = getattr(veh, "preu_km_exces_eur", None)
                    if p_km_raw is not None and Decimal(str(p_km_raw)) > 0:
                        veh_preu_km_facturable = Decimal(str(p_km_raw))

                # Comprovar si hi ha odòmetre registrat o moviment d'assignació
                odo_actual = getattr(veh, "odometre_acumulat", None)
                if odo_actual is not None:
                    odometre_fi_reg = int(odo_actual)

                # Si l'OT té data de planificació, consultar si hi ha historial
                hist_row = (
                    await db.execute(
                        select(HistorialAssignacioVehicle)
                        .where(
                            HistorialAssignacioVehicle.empresa_id == empresa_id,
                            HistorialAssignacioVehicle.vehicle_id == veh.id,
                        )
                        .order_by(HistorialAssignacioVehicle.data_inici.desc())
                    )
                ).scalars().first()
                if hist_row:
                    odometre_inici_reg = hist_row.odometre_inici
                    if hist_row.odometre_fi is not None:
                        odometre_fi_reg = hist_row.odometre_fi
                        vehicle_pickout_estat = "COMPLERT"
                    elif hist_row.data_fi is not None:
                        vehicle_pickout_estat = "COMPLERT"
                    else:
                        vehicle_pickout_estat = "RETORNAT" if str(ot.estat or "").upper() in ESTATS_OT_CONCLOSES else "EN_TRAJECTE"
                elif str(ot.estat or "").upper() in ESTATS_OT_CONCLOSES:
                    vehicle_pickout_estat = "COMPLERT"

                # Si no s'havia imputat km manualment però tenim odòmetres, derivar km_imputats
                if km_imputats_val <= 0 and odometre_inici_reg is not None and odometre_fi_reg is not None:
                    km_diff = odometre_fi_reg - odometre_inici_reg
                    if km_diff > 0:
                        km_imputats_val = km_diff

                valor_desplacament_pvp = _q2(Decimal(km_imputats_val) * veh_preu_km_facturable)

                vehicle_info = {
                    "id": str(veh.id),
                    "matricula": veh.matricula,
                    "marca_model": f"{veh.marca} {veh.model}".strip(),
                    "carnet_necessari": getattr(veh, "carnet_necessari", None),
                    "cost_per_km_eur": float(_q2(veh_cost_per_km)) if mostrar_costos_interns else None,
                    "preu_km_facturable": float(_q2(veh_preu_km_facturable)),
                    "km_imputats": km_imputats_val,
                    "odometre_inici": odometre_inici_reg,
                    "odometre_fi": odometre_fi_reg,
                    "estat_pickout": vehicle_pickout_estat,
                    "valor_desplacament_pvp": float(valor_desplacament_pvp),
                }
        else:
            valor_desplacament_pvp = _q2(Decimal(km_imputats_val) * veh_preu_km_facturable) if km_imputats_val > 0 else Decimal("0.00")

        # Quadrilla assignada (Cap de colla + Operaris)
        ops_rows = (
            await db.execute(
                select(OrdreTreballOperari, Usuari)
                .join(Usuari, OrdreTreballOperari.operari_id == Usuari.id)
                .where(
                    OrdreTreballOperari.empresa_id == empresa_id,
                    OrdreTreballOperari.ordre_treball_id == ot.id,
                )
                .order_by(OrdreTreballOperari.es_cap_de_colla.desc(), Usuari.nom.asc())
            )
        ).all()
        operaris_list: List[Dict[str, Any]] = [
            {
                "id": str(u.id),
                "nom": f"{u.nom} {u.cognoms or ''}".strip(),
                "rol": u.rol,
                "es_cap_de_colla": bool(oto.es_cap_de_colla),
                "telefon": u.telefon,
            }
            for oto, u in ops_rows
        ]

        planol_info: Optional[Dict[str, Any]] = None
        if ot.planol_id:
            pl = (
                await db.execute(
                    select(PlanolBase).where(
                        PlanolBase.id == ot.planol_id,
                        PlanolBase.empresa_id == empresa_id,
                    )
                )
            ).scalars().first()
            if pl:
                planol_info = {
                    "id": str(pl.id),
                    "titol": pl.titol,
                    "codi_referencia": pl.codi_referencia,
                    "tipus_fitxer": pl.tipus_fitxer,
                }

        # 2. Trams de temps, hores reals i desviacions GPS
        trams = list(
            (
                await db.execute(
                    select(OrdreTreballTramTemps)
                    .where(
                        OrdreTreballTramTemps.empresa_id == empresa_id,
                        OrdreTreballTramTemps.ordre_treball_id == ot.id,
                    )
                    .order_by(OrdreTreballTramTemps.hora_inici.asc())
                )
            )
            .scalars()
            .all()
        )
        te_tram_obert = any(t.hora_fi is None for t in trams) or (
            str(ot.estat or "").upper() == "EN_CURS"
            and ot.hora_inici_real is not None
            and ot.hora_fi_real is None
        )
        temps_segons = sum(int(t.durada_segons or 0) for t in trams if t.hora_fi is not None)
        hores_reals = _q2(ot.hores_imputades_facturables or 0)
        if hores_reals <= Decimal("0.00") and temps_segons > 0:
            hores_reals = _q2(Decimal(temps_segons) / Decimal("3600"))
        if (
            hores_reals <= Decimal("0.00")
            and ot.hora_inici_real
            and ot.hora_fi_real
            and ot.hora_fi_real > ot.hora_inici_real
        ):
            hores_reals = _q2(
                Decimal(str((ot.hora_fi_real - ot.hora_inici_real).total_seconds()))
                / Decimal("3600")
            )

        pres_ma_obra_lines_conc = [
            pl_item for pl_item in pressupost_linies_raw if _es_linia_pressupost_ma_obra(pl_item)
        ]
        hores_pres_mo, preu_hora_pres_mo = _resum_ma_obra_pressupost(pres_ma_obra_lines_conc)

        hores_previstes = Decimal("0.00")
        if ot.hora_inici_prevista and ot.hora_fi_prevista and ot.hora_fi_prevista > ot.hora_inici_prevista:
            diff_sec = (ot.hora_fi_prevista - ot.hora_inici_prevista).total_seconds()
            hores_previstes = _q2(Decimal(str(diff_sec)) / Decimal("3600"))
        if hores_previstes <= Decimal("0.00") and hores_pres_mo > Decimal("0.00"):
            hores_previstes = hores_pres_mo
        desviacio_hores = _q2(hores_reals - hores_previstes)

        # Càlcul de format humà sexagesimal per a conciliació exacta (ex: 1.43h -> 1h 26m)
        total_min_reals = int(round(float(hores_reals) * 60))
        h_reals_int = total_min_reals // 60
        m_reals_int = total_min_reals % 60
        hores_reals_human = f"{h_reals_int}h {m_reals_int:02d}m" if hores_reals > 0 else "0h 00m"

        total_min_prev = int(round(float(hores_previstes) * 60))
        h_prev_int = total_min_prev // 60
        m_prev_int = total_min_prev % 60
        hores_previstes_human = f"{h_prev_int}h {m_prev_int:02d}m" if hores_previstes > 0 else "0h 00m"

        desviacions_gps: List[Dict[str, Any]] = []
        if ot.desviacio_geovalla or ot.justificacio_geovalla:
            desviacions_gps.append(
                {
                    "origen": "OT",
                    "justificacio": ot.justificacio_geovalla,
                    "foto_evidencia": bool(ot.foto_evidencia_desviacio),
                }
            )
        for idx, t in enumerate(trams, start=1):
            if t.desviacio_geovalla or t.justificacio_gps:
                desviacions_gps.append(
                    {
                        "origen": f"TRAM_{idx}",
                        "tram_id": str(t.id),
                        "justificacio": t.justificacio_gps,
                    }
                )

        # 3. Protocol de 3 Fotos QA al Disc Sobirà
        fotos_qa: Dict[str, bool] = {}
        for tipus_f in ("inicial", "intermedia", "final"):
            nom_f = f"ot_{ot.id}_foto_{tipus_f}.webp"
            try:
                exists_active = await SovereignStorageGateway.existeix_fitxer_categoria(
                    db=db,
                    empresa_id=empresa_id,
                    categoria="ots_actives",
                    nom_fitxer=nom_f,
                )
                if not exists_active:
                    exists_historic = await SovereignStorageGateway.existeix_fitxer_categoria(
                        db=db,
                        empresa_id=empresa_id,
                        categoria="ots_historic",
                        nom_fitxer=nom_f,
                    )
                    fotos_qa[tipus_f] = exists_historic
                else:
                    fotos_qa[tipus_f] = True
            except Exception:
                fotos_qa[tipus_f] = False
        protocol_fotos_complet = all(fotos_qa.values())

        # 4. Materials (Fulla de Picking + Furgoneta)
        pk_rows = (
            await db.execute(
                select(FullaPicking, LiniaPicking, Article, Magatzem)
                .join(LiniaPicking, LiniaPicking.picking_id == FullaPicking.id)
                .join(Article, LiniaPicking.article_id == Article.id)
                .outerjoin(Magatzem, LiniaPicking.magatzem_id == Magatzem.id)
                .where(
                    FullaPicking.empresa_id == empresa_id,
                    FullaPicking.ordre_treball_id == ot.id,
                )
                .order_by(LiniaPicking.created_at.asc())
            )
        ).all()

        materials_list: List[Dict[str, Any]] = []
        valor_materials_pvp_calc = Decimal("0.00")
        cost_materials_previst_pmp = Decimal("0.00")
        cost_materials_real_pmp = Decimal("0.00")
        cost_mermes_real_pmp = Decimal("0.00")
        estat_picking_global: Optional[str] = None
        alerta_consum_excessiu = False
        detall_merma_msgs: List[str] = []

        pres_by_art_id, pres_by_ref, pres_by_nom = _indexar_materials_pressupost(
            pressupost_linies_raw
        )
        matched_pres_mat_indices: set[int] = set()

        for fp, lp, art, mag in pk_rows:
            estat_picking_global = fp.estat_picking
            q_prev = _q3(lp.quantitat_prevista or 0)
            q_in = _q3(lp.quantitat_carregada_pick_in or 0)
            q_out = _q3(lp.quantitat_retornada_pick_out or 0)
            q_merma = _q3(lp.quantitat_mermada or 0)

            # Si hi ha pick_in registrat, consum real = max(0, pick_in - pick_out); si encara no hi ha pick_in, 0
            q_consum = max(Decimal("0.000"), _q3(q_in - q_out)) if q_in > 0 else Decimal("0.000")
            q_base_factura = q_consum if q_in > 0 else q_prev
            desviacio_q = _q3(q_consum - q_prev) if q_in > 0 else Decimal("0.000")

            # Prioritza el preu net i IVA pactats al pressupost vinculat (si existeix i > 0)
            pres_lin_match = _trobar_linia_pressupost_article(
                art,
                pressupost_linies_raw,
                pres_by_art_id,
                pres_by_ref,
                pres_by_nom,
                matched_pres_mat_indices,
            )
            pvp_cat = _q2(art.preu_venda or 0)
            pvp_pres_net = (
                _preu_unitari_net_linia_pressupost(pres_lin_match)
                if pres_lin_match is not None
                else Decimal("0.00")
            )
            pvp_u = pvp_pres_net if pvp_pres_net > 0 else pvp_cat
            tipus_iva_mat = (
                _tipus_iva_linia_pressupost(pres_lin_match)
                if pres_lin_match is not None
                else Decimal("21.00")
            )

            pmp_raw = art.preu_cost_mitja if float(art.preu_cost_mitja or 0) > 0 else art.preu_cost
            pmp_u = Decimal(str(pmp_raw or 0))

            sub_pvp = _q2(q_base_factura * pvp_u)
            valor_materials_pvp_calc += sub_pvp

            cost_prev_lin = _q2(q_prev * pmp_u)
            cost_real_lin = _q2(q_base_factura * pmp_u)
            cost_merma_lin = _q2(q_merma * pmp_u)
            cost_materials_previst_pmp += cost_prev_lin
            cost_materials_real_pmp += cost_real_lin
            cost_mermes_real_pmp += cost_merma_lin

            if q_prev > 0 and q_in > 0:
                ratio_pct = float((q_consum / q_prev) * Decimal("100"))
                if ratio_pct >= LLINDAR_MERMA_CONTINUA_PCT:
                    alerta_consum_excessiu = True
                    detall_merma_msgs.append(
                        f"Consum de {art.nom} excedit ({ratio_pct:.0f}% del previst: {float(q_consum)} vs {float(q_prev)})."
                    )

            origen_estoc = str(getattr(lp, "origen_estoc", None) or "NAU").upper()
            mat_item: Dict[str, Any] = {
                "linia_id": str(lp.id),
                "picking_id": str(fp.id),
                "article_id": str(art.id),
                "article_nom": art.nom,
                "referencia_inventari": art.referencia_inventari,
                "unitat_mesura": art.unitat_mesura or "UNITAT",
                "origen_estoc": origen_estoc,
                "magatzem_id": str(lp.magatzem_id) if lp.magatzem_id else None,
                "magatzem_nom": mag.nom if mag else None,
                "quantitat_prevista": float(q_prev),
                "quantitat_carregada_pick_in": float(q_in),
                "quantitat_retornada_pick_out": float(q_out),
                "quantitat_mermada": float(q_merma),
                "consum_real": float(q_consum),
                "quantitat_facturable": float(q_base_factura),
                "desviacio_quantitat": float(desviacio_q),
                "consum_aplicat_magatzem": float(_q3(getattr(lp, "consum_aplicat_magatzem", 0) or 0)),
                "preu_venda_unitari": float(pvp_u),
                "tipus_iva": float(tipus_iva_mat),
                "subtotal_pvp": float(sub_pvp),
            }
            if mostrar_costos_interns:
                mat_item["preu_cost_pmp"] = float(_q2(pmp_u))
                mat_item["cost_real_pmp"] = float(cost_real_lin)
                mat_item["cost_merma_pmp"] = float(cost_merma_lin)
            else:
                mat_item["preu_cost_pmp"] = None
                mat_item["cost_real_pmp"] = None
                mat_item["cost_merma_pmp"] = None

            materials_list.append(mat_item)

        # 5. Eines en custòdia (incloses les assignades a l'OT o en custòdia dels operaris de la quadrilla)
        eina_conds = [EinaCustodia.ordre_treball_id == ot.id]
        colla_op_ids = [uuid.UUID(str(op["id"])) for op in operaris_list if op.get("id")]
        if ot.cap_de_colla_id and ot.cap_de_colla_id not in colla_op_ids:
            colla_op_ids.append(ot.cap_de_colla_id)

        if colla_op_ids:
            eina_conds.append(
                and_(
                    EinaCustodia.custodiat_per_operari_id.in_(colla_op_ids),
                    EinaCustodia.estat.in_(["CUSTODIADA", "EN_VEHICLE", "AVARIADA"]),
                )
            )

        eines_rows = list(
            (
                await db.execute(
                    select(EinaCustodia).where(
                        EinaCustodia.empresa_id == empresa_id,
                        or_(*eina_conds),
                    ).order_by(EinaCustodia.nom.asc())
                )
            )
            .scalars()
            .all()
        )
        # Deduplicar per ID
        seen_eines_ids = set()
        dedup_eines_rows = []
        for e in eines_rows:
            if e.id not in seen_eines_ids:
                seen_eines_ids.add(e.id)
                dedup_eines_rows.append(e)

        eines_list = [
            {
                "id": str(e.id),
                "nom": e.nom,
                "model": getattr(e, "model", None),
                "numero_serie": e.numero_serie,
                "estat": e.estat,
                "en_custodia_efectiva": bool(e.estat in ("CUSTODIADA", "EN_VEHICLE", "AVARIADA")),
                "requereix_pickout": bool(e.estat == "AVARIADA" or e.estat == "CUSTODIADA" or e.estat == "EN_VEHICLE"),
                "custodiat_per_id": str(e.custodiat_per_operari_id) if e.custodiat_per_operari_id else None,
            }
            for e in dedup_eines_rows
        ]

        # 6. Incidències d'obra vinculades a l'OT
        inc_rows = list(
            (
                await db.execute(
                    select(Incidencia)
                    .where(
                        Incidencia.empresa_id == empresa_id,
                        Incidencia.ordre_treball_id == ot.id,
                    )
                    .order_by(Incidencia.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        incidencies_list = [
            {
                "id": str(inc.id),
                "ambit": inc.ambit,
                "tipus": inc.tipus,
                "gravetat": inc.gravetat,
                "estat": inc.estat,
                "text_observacions": inc.text_observacions,
                "te_foto": bool(inc.foto_path),
                "te_audio": bool(inc.audio_path),
                "created_at": inc.created_at.isoformat() if inc.created_at else None,
            }
            for inc in inc_rows
        ]
        incidencies_obertes_count = sum(
            1 for inc in inc_rows if str(inc.estat or "").upper() not in {"VERD", "RESOLTA", "TANCADA"}
        )

        # 7. Tiquets de despesa de camp vinculats a l'OT
        tiquets_rows = list(
            (
                await db.execute(
                    select(TiquetDespesa)
                    .where(
                        TiquetDespesa.empresa_id == empresa_id,
                        TiquetDespesa.ordre_treball_id == ot.id,
                    )
                    .order_by(TiquetDespesa.data_tiquet.desc(), TiquetDespesa.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        total_tiquets_camp = _q2(sum((Decimal(str(t.import_total or 0)) for t in tiquets_rows), Decimal("0.00")))
        tiquets_list = []
        for tq in tiquets_rows:
            t_item: Dict[str, Any] = {
                "id": str(tq.id),
                "categoria": tq.categoria,
                "data_tiquet": tq.data_tiquet.isoformat() if tq.data_tiquet else None,
                "rao_social": tq.rao_social,
                "import_total": float(_q2(tq.import_total or 0)),
                "estat_aprovacio": tq.estat_aprovacio,
                "te_foto": bool(tq.foto_tiquet_path),
            }
            if mostrar_costos_interns:
                t_item["subcompte_pgc"] = tq.subcompte_pgc
                t_item["base_imposable"] = float(_q2(tq.base_imposable or 0))
                t_item["quota_iva"] = float(_q2(tq.quota_iva or 0))
            tiquets_list.append(t_item)

        # 8. Capes GIS As-Built vinculades a l'OT
        capes_vec = list(
            (
                await db.execute(
                    select(CapaVectorial)
                    .where(
                        CapaVectorial.empresa_id == empresa_id,
                        CapaVectorial.ordre_treball_id == ot.id,
                    )
                    .order_by(CapaVectorial.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        capes_anot = list(
            (
                await db.execute(
                    select(CapaAnotacio)
                    .where(
                        CapaAnotacio.empresa_id == empresa_id,
                        CapaAnotacio.ordre_treball_id == ot.id,
                    )
                    .order_by(CapaAnotacio.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        capes_gis_list: List[Dict[str, Any]] = [
            {
                "id": str(c.id),
                "tipus": "VECTORIAL",
                "nom": c.nom,
                "disciplina": c.disciplina,
                "color_hex": c.color_hex,
                "num_elements": len((c.geometries_geojson or {}).get("features", [])),
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in capes_vec
        ] + [
            {
                "id": str(c.id),
                "tipus": "ANOTACIO",
                "nom": c.nom_capa,
                "disciplina": "GENERAL",
                "color_hex": "#0284c7",
                "num_elements": 0,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in capes_anot
        ]

        # 9. Partides del Pressupost vinculat pendents de facturar o addicionals (materials no inclosos al picking, desplaçament, maquinària, eines facturables, altres)
        linies_pendents_facturar: List[Dict[str, Any]] = []
        partides_pressupost_addicionals: List[Dict[str, Any]] = []
        valor_partides_pressupost_pvp = Decimal("0.00")
        if pressupost_linies_raw:
            for idx_pl, pl_item in enumerate(pressupost_linies_raw):
                if _es_linia_pressupost_ma_obra(pl_item):
                    continue
                c_nom = str(pl_item.get("concepte") or "").strip()
                if not c_nom:
                    continue
                qt_pl = _q3(pl_item.get("quantitat") or 1)
                pvp_net_pl = _preu_unitari_net_linia_pressupost(pl_item)
                iva_pl = _tipus_iva_linia_pressupost(pl_item)
                sub_pl = _q2(qt_pl * pvp_net_pl)
                tipus_pl = str(pl_item.get("tipus_linia") or "ALTRE").strip().upper()

                if _es_linia_pressupost_material(pl_item):
                    if idx_pl not in matched_pres_mat_indices:
                        item_p = {
                            "tipus_linia": "MATERIAL",
                            "concepte": c_nom,
                            "quantitat": float(qt_pl),
                            "preu_unitari": float(pvp_net_pl),
                            "tipus_iva": float(iva_pl),
                            "subtotal": float(sub_pl),
                        }
                        linies_pendents_facturar.append(item_p)
                        if sub_pl > 0:
                            partides_pressupost_addicionals.append(item_p)
                            valor_partides_pressupost_pvp += sub_pl
                elif pvp_net_pl > 0 and qt_pl > 0:
                    partides_pressupost_addicionals.append(
                        {
                            "tipus_linia": tipus_pl,
                            "concepte": c_nom,
                            "quantitat": float(qt_pl),
                            "preu_unitari": float(pvp_net_pl),
                            "tipus_iva": float(iva_pl),
                            "subtotal": float(sub_pl),
                        }
                    )
                    valor_partides_pressupost_pvp += sub_pl

        # 10. Pre-factura o Factura final vinculada a l'OT (via funció SECURITY DEFINER acotada a l'OT,
        # preservant intactes les polítiques RLS `economics_boss_only` sobre consultes globals)
        factura_info: Optional[Dict[str, Any]] = None
        res_fact_fn = await db.execute(
            text("SELECT public.obtenir_factura_comercial_ot(:emp_id, :ot_id)"),
            {"emp_id": empresa_id, "ot_id": ot.id},
        )
        raw_fact = res_fact_fn.scalar_one_or_none()
        if isinstance(raw_fact, dict):
            factura_info = {
                "id": str(raw_fact["id"]),
                "serie": raw_fact.get("serie"),
                "numero_factura": raw_fact.get("numero_factura"),
                "estat_document": raw_fact.get("estat_document"),
                "estat_cobrament": raw_fact.get("estat_cobrament"),
                "data_emissio": raw_fact.get("data_emissio"),
                "data_venciment": raw_fact.get("data_venciment"),
                "base_imposable": float(_q2(raw_fact.get("base_imposable") or 0)),
                "quota_iva": float(_q2(raw_fact.get("quota_iva") or 0)),
                "liquid_exigible": float(_q2(raw_fact.get("liquid_exigible") or 0)),
                "linies": [
                    {
                        "id": str(fl.get("id")),
                        "concepte": fl.get("concepte"),
                        "quantitat": float(_q3(fl.get("quantitat") or 0)),
                        "preu_venda_unitari": float(_q2(fl.get("preu_venda_unitari") or 0)),
                        "tipus_iva": float(_q2(fl.get("tipus_iva") or 0)),
                        "subtotal": float(_q2(fl.get("subtotal") or 0)),
                    }
                    for fl in (raw_fact.get("linies") or [])
                ],
            }

        # 11. Valoració comercial (tots 3 rols) vs. Costos i Marges interns (només BOSS / SECRETARIA)
        barema_empresa = await obtenir_barema_empresa(db, empresa_id)
        ot_rate_explicit = _q2(ot.preu_venda_hora_aplicat or 0)
        if preu_hora_pres_mo > Decimal("0.00") and (
            ot_rate_explicit <= Decimal("0.00") or ot_rate_explicit == preu_hora_pres_mo
        ):
            preu_hora_pvp = preu_hora_pres_mo
        else:
            preu_hora_pvp = _q2(
                await resoldre_preu_hora_control_panel(
                    db,
                    empresa_id,
                    ot,
                    barema_cache=barema_empresa,
                    barema_fetched=True,
                )
            )
            if preu_hora_pvp <= Decimal("0.00") and preu_hora_pres_mo > Decimal("0.00"):
                preu_hora_pvp = preu_hora_pres_mo

        valor_ma_obra_previst_pvp = _q2(hores_previstes * preu_hora_pvp)
        valor_ma_obra_pvp = _q2(hores_reals * preu_hora_pvp)
        pvp_materials_ot = _q2(ot.pvp_materials_aplicat or 0)
        valor_materials_pvp = (
            valor_materials_pvp_calc if valor_materials_pvp_calc > 0 else pvp_materials_ot
        )
        import_pressupostat = _q2(ot.import_pressupostat_net or ot.import_pressupostat or 0)
        if import_pressupostat <= 0 and pressupost_info:
            import_pressupostat = _q2(pressupost_info["total"])

        total_previst_pvp = _q2(valor_ma_obra_previst_pvp + valor_materials_pvp)
        total_valorat_pvp = _q2(valor_ma_obra_pvp + valor_materials_pvp)
        base_ingressos = (
            _q2(factura_info["base_imposable"])
            if factura_info and Decimal(str(factura_info["base_imposable"] or 0)) > 0
            else (
                import_pressupostat
                if import_pressupostat > 0
                else (total_valorat_pvp if total_valorat_pvp > 0 else total_previst_pvp)
            )
        )

        # 11b. Proposta canònica de Pre-factura (font única de veritat per a la Fulla 360° i els endpoints de pre-facturació)
        proposta_prefactura = await cls.construir_proposta_prefactura_ot(
            db=db,
            empresa_id=empresa_id,
            ot=ot,
            incloure_tiquets_camp=True,
            preloaded={
                "trams": trams,
                "pk_rows": [(lp, art) for _, lp, art, _ in pk_rows],
                "tiquets_rows": tiquets_rows,
                "pressupost_detalls": pres_detalls_dict,
                "barema_empresa": barema_empresa,
                "preu_hora_pvp": preu_hora_pvp,
                "veh": veh_obj_loaded,
                "km_imputats_val": km_imputats_val,
                "veh_preu_km_facturable": veh_preu_km_facturable,
            },
        )

        # Costos reals interns
        if cost_materials_real_pmp <= 0 and Decimal(str(ot.cost_materials_pmp or 0)) > 0:
            cost_materials_real_pmp = _q2(ot.cost_materials_pmp)
        elif cost_materials_real_pmp <= 0 and Decimal(str(ot.cost_materials_picking_pmp or 0)) > 0:
            cost_materials_real_pmp = _q2(ot.cost_materials_picking_pmp)
        if cost_materials_previst_pmp <= 0 and cost_materials_real_pmp > 0:
            cost_materials_previst_pmp = cost_materials_real_pmp

        cost_ma_obra_previst = Decimal("0.00")
        if hores_previstes > 0:
            cost_ma_obra_previst = _q2(
                await calcular_cost_ma_obra_real(db, empresa_id, ot, [], float(hores_previstes))
            )

        cost_ma_obra_real = _q2(ot.cost_ma_obra_real or 0)
        if cost_ma_obra_real <= 0 and hores_reals > 0:
            cost_ma_obra_real = _q2(
                await calcular_cost_ma_obra_real(db, empresa_id, ot, trams, float(hores_reals))
            )
        cost_flota_real = _q2(ot.cost_flota_real or 0)

        cost_total_previst = _q2(
            cost_materials_previst_pmp + cost_ma_obra_previst + cost_flota_real
        )
        marge_previst_eur = _q2(base_ingressos - cost_total_previst)
        marge_previst_pct = (
            _q2((marge_previst_eur / base_ingressos) * Decimal("100"))
            if base_ingressos > 0
            else Decimal("0.00")
        )

        cost_total_real = _q2(
            cost_materials_real_pmp
            + cost_mermes_real_pmp
            + cost_ma_obra_real
            + cost_flota_real
            + total_tiquets_camp
        )
        marge_real_eur = _q2(base_ingressos - cost_total_real)
        marge_real_pct = (
            _q2((marge_real_eur / base_ingressos) * Decimal("100"))
            if base_ingressos > 0
            else Decimal("0.00")
        )
        bloqueig_marge_critic = bool(
            base_ingressos > 0 and float(marge_real_pct) < LLINDAR_MARGE_CRITIC_PCT
        )

        # 12. Auditoria post-obra existent (si n'hi ha)
        auditoria_obj = (
            await db.execute(
                select(AuditoriaPostObra).where(
                    AuditoriaPostObra.empresa_id == empresa_id,
                    AuditoriaPostObra.ordre_treball_id == ot.id,
                )
            )
        ).scalars().first()

        # 13. Disclaimer i comprovació de preparació per pre-facturar
        disclaimer = calcular_estat_disclaimer_ot(
            ot.estat,
            te_tram_obert=te_tram_obert,
            validada_per_id=ot.validada_per_id,
            factura_id=uuid.UUID(factura_info["id"]) if factura_info else ot.factura_id,
            factura_estat_document=(
                str(factura_info.get("estat_document") or "") if factura_info else None
            ),
        )

        motius_bloqueig: List[str] = []
        if not disclaimer["es_conclosa"]:
            motius_bloqueig.append("La feina no ha finalitzat a camp.")
        if te_tram_obert:
            motius_bloqueig.append("Hi ha un tram de temps actiu pendent de tancar.")
        if disclaimer["es_conclosa"] and not disclaimer["es_facturada"] and disclaimer["codi"] == "CONCLOSA_PENDENT_VALIDACIO":
            motius_bloqueig.append("Cal completar i validar la conciliació tècnica de la Fulla 360°.")

        resum_comercial: Dict[str, Any] = {
            "import_pressupostat": float(import_pressupostat),
            "hores_previstes": float(hores_previstes),
            "hores_reals": float(hores_reals),
            "desviacio_hores": float(desviacio_hores),
            "km_imputats": km_imputats_val,
            "preu_venda_hora_aplicat": float(preu_hora_pvp),
            "valor_ma_obra_previst_pvp": float(valor_ma_obra_previst_pvp),
            "valor_ma_obra_pvp": float(valor_ma_obra_pvp),
            "valor_materials_pvp": float(valor_materials_pvp),
            "valor_desplacament_pvp": float(valor_desplacament_pvp),
            "valor_partides_pressupost_pvp": float(_q2(valor_partides_pressupost_pvp)),
            "total_tiquets_camp": float(total_tiquets_camp),
            "total_previst_pvp": float(total_previst_pvp),
            "total_valorat_pvp": float(total_valorat_pvp),
            "total_prefactura_base": float(proposta_prefactura["base_imposable"]),
            "total_prefactura_iva": float(proposta_prefactura["quota_iva"]),
            "total_prefactura_liquid": float(proposta_prefactura["liquid_exigible"]),
        }

        resum_intern: Dict[str, Any] = {
            "cost_materials_previst_pmp": float(cost_materials_previst_pmp)
            if mostrar_costos_interns
            else None,
            "cost_materials_pmp": float(cost_materials_real_pmp)
            if mostrar_costos_interns
            else None,
            "cost_mermes_pmp": float(cost_mermes_real_pmp) if mostrar_costos_interns else None,
            "cost_ma_obra_previst": float(cost_ma_obra_previst) if mostrar_costos_interns else None,
            "cost_ma_obra_real": float(cost_ma_obra_real) if mostrar_costos_interns else None,
            "cost_flota_real": float(cost_flota_real) if mostrar_costos_interns else None,
            "cost_tiquets_camp": float(total_tiquets_camp) if mostrar_costos_interns else None,
            "cost_total_previst": float(cost_total_previst) if mostrar_costos_interns else None,
            "cost_total_real": float(cost_total_real) if mostrar_costos_interns else None,
            "marge_previst_eur": float(marge_previst_eur) if mostrar_costos_interns else None,
            "marge_previst_percentatge": float(marge_previst_pct) if mostrar_costos_interns else None,
            "marge_real_eur": float(marge_real_eur) if mostrar_costos_interns else None,
            "marge_real_percentatge": float(marge_real_pct) if mostrar_costos_interns else None,
            "bloqueig_marge_critic": bloqueig_marge_critic if mostrar_costos_interns else None,
        }

        return {
            "ordre_treball_id": str(ot.id),
            "codi": ot.codi,
            "titol": ot.titol,
            "estat": ot.estat,
            "versio": ot.versio,
            "client_id": str(ot.client_id),
            "client_nom": client_obj.rao_social if client_obj else None,
            "vehicle": vehicle_info,
            "operaris_assignats": operaris_list,
            "planol": planol_info,
            "disclaimer": disclaimer,
            "validacio": {
                "validada": bool(ot.validada_per_id is not None or str(ot.estat or "").upper() == "VALIDADA_PER_FACTURAR"),
                "validada_per_id": str(ot.validada_per_id) if ot.validada_per_id else None,
                "validada_per_nom": validador_nom,
                "data_validacio": ot.data_validacio.isoformat() if ot.data_validacio else None,
                "notes_validacio_tecnica": ot.notes_validacio_tecnica,
                "checklist_conciliacio": dict(ot.checklist_conciliacio or {}),
            },
            "temps_i_gps": {
                "te_tram_obert": te_tram_obert,
                "temps_acumulat_segons": temps_segons,
                "hores_previstes": float(hores_previstes),
                "hores_previstes_human": hores_previstes_human,
                "hores_reals": float(hores_reals),
                "hores_reals_human": hores_reals_human,
                "desviacio_hores": float(desviacio_hores),
                "hora_inici_real": ot.hora_inici_real.isoformat() if ot.hora_inici_real else None,
                "hora_fi_real": ot.hora_fi_real.isoformat() if ot.hora_fi_real else None,
                "desviacio_geovalla": bool(ot.desviacio_geovalla or bool(desviacions_gps)),
                "justificacio_geovalla": ot.justificacio_geovalla,
                "te_foto_geovalla": bool(ot.foto_evidencia_desviacio),
                "desviacions_gps": desviacions_gps,
                "trams_count": len(trams),
            },
            "fotos_qa": {
                "inicial": fotos_qa["inicial"],
                "intermedia": fotos_qa["intermedia"],
                "final": fotos_qa["final"],
                "total_pujades": sum(1 for v in fotos_qa.values() if v),
                "protocol_complet": protocol_fotos_complet,
            },
            "signatura": {
                "present": bool(ot.signatura_client_path),
                "path": ot.signatura_client_path,
                "nom_receptor": ot.nom_receptor,
                "dni_receptor": ot.dni_receptor,
                "observacions_tancament": ot.observacions_tancament,
                "data_signatura": ot.data_signatura.isoformat() if ot.data_signatura else None,
            },
            "materials": {
                "estat_picking": estat_picking_global,
                "total_linies": len(materials_list),
                "alerta_consum_excessiu": alerta_consum_excessiu,
                "detall_merma": " ".join(detall_merma_msgs) if detall_merma_msgs else None,
                "linies": materials_list,
                "linies_pendents_facturar": linies_pendents_facturar,
                "partides_pressupost_addicionals": partides_pressupost_addicionals,
            },
            "eines": eines_list,
            "incidencies": {
                "total": len(incidencies_list),
                "obertes": incidencies_obertes_count,
                "items": incidencies_list,
            },
            "tiquets": {
                "total": len(tiquets_list),
                "import_total": float(total_tiquets_camp),
                "items": tiquets_list,
            },
            "capes_gis": capes_gis_list,
            "pressupost": pressupost_info,
            "factura": factura_info,
            "proposta_prefactura": proposta_prefactura,
            "resum_comercial": resum_comercial,
            "resum_intern": resum_intern,
            "auditoria_post_obra": {
                "id": str(auditoria_obj.id),
                "estat": auditoria_obj.estat,
                "alerta_merma_operativa": auditoria_obj.alerta_merma_operativa,
                "bloqueig_consum_excessiu": auditoria_obj.bloqueig_consum_excessiu,
                "bloqueig_sync_pendent": auditoria_obj.bloqueig_sync_pendent,
                "data_aprovacio": auditoria_obj.data_aprovacio.isoformat()
                if auditoria_obj.data_aprovacio
                else None,
            }
            if auditoria_obj
            else None,
            "preparada_per_prefacturar": bool(disclaimer["pot_prefacturar"] and not motius_bloqueig),
            "motius_bloqueig_prefacturacio": motius_bloqueig,
        }

    @classmethod
    async def construir_proposta_prefactura_ot(
        cls,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        ot: OrdreTreball,
        *,
        incloure_tiquets_camp: bool = True,
        preloaded: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Construeix de manera canònica i unificada totes les línies facturables d'una OT conciliada.

        Importa sense pèrdues:
        1. Mà d'obra conciliada (hores imputades -> trams de temps -> hores previstes; tarifa control panel -> pressupost)
        2. Materials de picking línia a línia (consum real si hi ha pick-in; quantitat prevista si no s'ha fet pick-in; preu net i IVA del pressupost si existeix)
        3. Materials del pressupost sense picking vinculat
        4. Partides de desplaçament / km (del pressupost o dels km imputats / odòmetre del vehicle)
        5. Maquinària, eines facturables i altres partides del pressupost vinculat
        6. Tiquets de despesa de camp aprovats/pendents (excloent rebutjats)
        7. Descompte comercial global del pressupost (si n'hi ha)
        """
        pl_data = preloaded or {}

        # 1. Pressupost vinculat
        if "pressupost_detalls" in pl_data:
            pres_detalls: Optional[Dict[str, Any]] = pl_data["pressupost_detalls"]
        else:
            _, pres_detalls = await _carregar_pressupost_vinculat_ot(db, empresa_id, ot.id)

        pres_linies: List[Dict[str, Any]] = (
            [lin for lin in (pres_detalls.get("linies") or []) if isinstance(lin, dict)]
            if isinstance(pres_detalls, dict)
            else []
        )

        # 2. Trams de temps i hores
        if "trams" in pl_data:
            trams: List[OrdreTreballTramTemps] = list(pl_data["trams"])
        else:
            trams = list(
                (
                    await db.execute(
                        select(OrdreTreballTramTemps).where(
                            OrdreTreballTramTemps.empresa_id == empresa_id,
                            OrdreTreballTramTemps.ordre_treball_id == ot.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
        temps_segons = sum(int(t.durada_segons or 0) for t in trams if t.hora_fi is not None)
        hores_previstes = Decimal("0.00")
        if ot.hora_inici_prevista and ot.hora_fi_prevista and ot.hora_fi_prevista > ot.hora_inici_prevista:
            diff_sec = (ot.hora_fi_prevista - ot.hora_inici_prevista).total_seconds()
            hores_previstes = _q2(Decimal(str(diff_sec)) / Decimal("3600"))

        pres_ma_obra_lines = [p for p in pres_linies if _es_linia_pressupost_ma_obra(p)]
        hores_pres_mo, preu_hora_pres_mo = _resum_ma_obra_pressupost(pres_ma_obra_lines)
        pres_maq_lines = [
            p for p in pres_linies if str(p.get("tipus_linia") or "").strip().upper() == "MAQUINARIA"
        ]

        hores_fact = _q2(ot.hores_imputades_facturables or 0)
        if hores_fact <= Decimal("0.00") and temps_segons > 0:
            hores_fact = _q2(Decimal(temps_segons) / Decimal("3600"))
        if (
            hores_fact <= Decimal("0.00")
            and ot.hora_inici_real
            and ot.hora_fi_real
            and ot.hora_fi_real > ot.hora_inici_real
        ):
            hores_fact = _q2(
                Decimal(str((ot.hora_fi_real - ot.hora_inici_real).total_seconds()))
                / Decimal("3600")
            )
        if (
            hores_fact <= Decimal("0.00")
            and hores_previstes > Decimal("0.00")
            and not (not pres_ma_obra_lines and pres_maq_lines)
        ):
            hores_fact = hores_previstes
        if hores_fact <= Decimal("0.00") and hores_pres_mo > Decimal("0.00"):
            hores_fact = hores_pres_mo

        barema_emp: Optional[Dict[str, Any]] = (
            pl_data["barema_empresa"]
            if "barema_empresa" in pl_data
            else await obtenir_barema_empresa(db, empresa_id)
        )

        if "preu_hora_pvp" in pl_data:
            preu_hora = _q2(pl_data["preu_hora_pvp"])
        else:
            ot_rate_explicit = _q2(ot.preu_venda_hora_aplicat or 0)
            if preu_hora_pres_mo > Decimal("0.00") and (
                ot_rate_explicit <= Decimal("0.00") or ot_rate_explicit == preu_hora_pres_mo
            ):
                preu_hora = preu_hora_pres_mo
            else:
                preu_hora = _q2(
                    await resoldre_preu_hora_control_panel(
                        db,
                        empresa_id,
                        ot,
                        barema_cache=barema_emp,
                        barema_fetched=True,
                    )
                )
                if preu_hora <= Decimal("0.00") and preu_hora_pres_mo > Decimal("0.00"):
                    preu_hora = preu_hora_pres_mo

        marge_materials_barema_pct = Decimal("0.00")
        suplement_desplacament_barema = Decimal("0.00")
        if isinstance(barema_emp, dict):
            if barema_emp.get("marge_materials_defecte_pct") is not None:
                marge_materials_barema_pct = max(
                    Decimal("0.00"), Decimal(str(barema_emp["marge_materials_defecte_pct"]))
                )
            if barema_emp.get("suplement_desplacament_eur") is not None:
                suplement_desplacament_barema = max(
                    Decimal("0.00"), _q2(barema_emp["suplement_desplacament_eur"])
                )

        iva_ma_obra = (
            _tipus_iva_linia_pressupost(pres_ma_obra_lines[0])
            if pres_ma_obra_lines
            else Decimal("21.00")
        )

        # 3. Vehicle i km reals (imputats o derivats d'odòmetre)
        veh_obj: Optional[Vehicle] = pl_data.get("veh")
        if "km_imputats_val" in pl_data and "veh_preu_km_facturable" in pl_data:
            km_imputats_val = int(pl_data["km_imputats_val"] or 0)
            veh_preu_km = Decimal(str(pl_data["veh_preu_km_facturable"] or "0.45"))
        else:
            km_imputats_val = int(ot.km_imputats or 0)
            pres_pkm = Decimal("0.00")
            if isinstance(pres_detalls, dict):
                raw_pkm = pres_detalls.get("desplacament_preu_km")
                if raw_pkm is not None and Decimal(str(raw_pkm)) > 0:
                    pres_pkm = Decimal(str(raw_pkm))
                else:
                    for sl in pres_detalls.get("vehicles_desplacaments") or []:
                        if isinstance(sl, dict) and sl.get("preu_km") is not None and Decimal(str(sl["preu_km"])) > 0:
                            pres_pkm = Decimal(str(sl["preu_km"]))
                            break
            veh_preu_km = pres_pkm if pres_pkm > 0 else Decimal("0.45")

            if ot.vehicle_id:
                if veh_obj is None:
                    veh_obj = (
                        await db.execute(
                            select(Vehicle).where(
                                Vehicle.id == ot.vehicle_id,
                                Vehicle.empresa_id == empresa_id,
                            )
                        )
                    ).scalars().first()
                if veh_obj is not None:
                    if pres_pkm <= 0:
                        p_km_raw = getattr(veh_obj, "preu_km_exces_eur", None)
                        if p_km_raw is not None and Decimal(str(p_km_raw)) > 0:
                            veh_preu_km = Decimal(str(p_km_raw))
                    if km_imputats_val <= 0:
                        hist_row = (
                            await db.execute(
                                select(HistorialAssignacioVehicle)
                                .where(
                                    HistorialAssignacioVehicle.empresa_id == empresa_id,
                                    HistorialAssignacioVehicle.vehicle_id == veh_obj.id,
                                )
                                .order_by(HistorialAssignacioVehicle.data_inici.desc())
                            )
                        ).scalars().first()
                        odo_ini = hist_row.odometre_inici if hist_row else None
                        odo_fi = (
                            hist_row.odometre_fi
                            if (hist_row and hist_row.odometre_fi is not None)
                            else getattr(veh_obj, "odometre_acumulat", None)
                        )
                        if odo_ini is not None and odo_fi is not None and int(odo_fi) > int(odo_ini):
                            km_imputats_val = int(odo_fi) - int(odo_ini)

        # 4. Materials de picking
        if "pk_rows" in pl_data:
            pk_pairs: List[Tuple[LiniaPicking, Article]] = list(pl_data["pk_rows"])
        else:
            pk_pairs = [
                (lp, art)
                for lp, art in (
                    await db.execute(
                        select(LiniaPicking, Article)
                        .join(FullaPicking, LiniaPicking.picking_id == FullaPicking.id)
                        .join(Article, LiniaPicking.article_id == Article.id)
                        .where(
                            FullaPicking.ordre_treball_id == ot.id,
                            FullaPicking.empresa_id == empresa_id,
                            LiniaPicking.empresa_id == empresa_id,
                        )
                        .order_by(LiniaPicking.created_at.asc())
                    )
                ).all()
            ]

        linies: List[Dict[str, Any]] = []

        def _afegir_linia(
            *,
            concepte: str,
            quantitat: Decimal,
            preu_unitari: Decimal,
            tipus_iva: Decimal,
            origen: str,
            article_id: Optional[str] = None,
            cost_unitari_historic: Optional[Decimal] = None,
        ) -> None:
            q_norm = _q3(quantitat)
            p_norm = _q2(preu_unitari)
            iva_norm = _q2(tipus_iva)
            sub_norm = _q2(q_norm * p_norm)
            cost_norm = (
                Decimal(str(cost_unitari_historic)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                if cost_unitari_historic is not None
                else Decimal("0.0000")
            )
            linies.append(
                {
                    "concepte": concepte[:200],
                    "quantitat": float(q_norm),
                    "preu_venda_unitari": float(p_norm),
                    "tipus_iva": float(iva_norm),
                    "article_id": article_id,
                    "compte_pgc": _compte_pgc_per_origen(origen),
                    "cost_unitari_historic": float(cost_norm),
                    "subtotal": float(sub_norm),
                    "origen": origen,
                }
            )

        # SECCIÓ A: Mà d'obra conciliada
        if hores_fact > Decimal("0.00"):
            cost_mo_total_est = _q2(ot.cost_ma_obra_real or 0)
            if cost_mo_total_est <= Decimal("0.00"):
                cost_mo_total_est = _q2(
                    await calcular_cost_ma_obra_real(db, empresa_id, ot, trams, float(hores_fact))
                )
            cost_mo_unit = (
                (cost_mo_total_est / hores_fact).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                if hores_fact > Decimal("0.00") and cost_mo_total_est > Decimal("0.00")
                else Decimal("0.0000")
            )
            _afegir_linia(
                concepte=f"Mà d'obra tècnica OT {ot.codi} ({ot.titol})",
                quantitat=hores_fact,
                preu_unitari=preu_hora,
                tipus_iva=iva_ma_obra,
                origen="MA_OBRA",
                cost_unitari_historic=cost_mo_unit,
            )

        # SECCIÓ B: Materials del Picking (línia per línia, sense descartar línies sense pick-in!)
        pres_by_art_id, pres_by_ref, pres_by_nom = _indexar_materials_pressupost(pres_linies)
        matched_pres_mat_indices: set[int] = set()
        afegit_material = False

        for lp, art in pk_pairs:
            q_prev = _q3(lp.quantitat_prevista or 0)
            q_in = _q3(lp.quantitat_carregada_pick_in or 0)
            q_out = _q3(lp.quantitat_retornada_pick_out or 0)

            pres_match = _trobar_linia_pressupost_article(
                art,
                pres_linies,
                pres_by_art_id,
                pres_by_ref,
                pres_by_nom,
                matched_pres_mat_indices,
            )

            # Si hi ha pick_in > 0, facturem el consum net real (pick_in - pick_out).
            # Si no s'ha fet pick_in ni pick_out en aquesta línia, mantenim quantitat_prevista
            # perquè un picking parcial d'altres articles mai no esborri aquesta línia!
            if q_in > Decimal("0.000"):
                q_fact = max(Decimal("0.000"), _q3(q_in - q_out))
            elif q_out > Decimal("0.000"):
                q_fact = Decimal("0.000")
            else:
                q_fact = q_prev

            if q_fact <= Decimal("0.000"):
                continue

            pvp_cat = _q2(art.preu_venda or 0)
            cost_art_pmp = Decimal(
                str(
                    getattr(art, "pmp_actual", None)
                    or getattr(art, "preu_cost_mitja", None)
                    or art.preu_cost
                    or 0
                )
            )
            if pvp_cat <= Decimal("0.00") and cost_art_pmp > Decimal("0.00"):
                marge_art = Decimal(str(getattr(art, "marge_guanys", 0) or 0))
                marge_eff = marge_art if marge_art > Decimal("0.00") else marge_materials_barema_pct
                pvp_cat = _q2(cost_art_pmp * (Decimal("1.00") + (marge_eff / Decimal("100.00"))))
            pvp_pres = (
                _preu_unitari_net_linia_pressupost(pres_match)
                if pres_match is not None
                else Decimal("0.00")
            )
            pvp_eff = pvp_pres if pvp_pres > Decimal("0.00") else pvp_cat
            iva_eff = (
                _tipus_iva_linia_pressupost(pres_match)
                if pres_match is not None
                else Decimal("21.00")
            )

            origen_lbl = (
                " [Furgoneta]"
                if str(getattr(lp, "origen_estoc", "NAU") or "NAU").upper() == "FURGONETA"
                else ""
            )
            _afegir_linia(
                concepte=f"Material {art.nom}{origen_lbl} (OT {ot.codi})",
                quantitat=q_fact,
                preu_unitari=pvp_eff,
                tipus_iva=iva_eff,
                origen="MATERIAL_PICKING",
                article_id=str(art.id),
                cost_unitari_historic=cost_art_pmp,
            )
            afegit_material = True

        # SECCIÓ C: Partides del Pressupost vinculat no representades al picking
        # (Materials sense article de catàleg, Desplaçament, Maquinària, Eines facturables, Altres)
        te_desplacament_pressupost = False
        pres_km_total = Decimal("0.000")
        if isinstance(pres_detalls, dict):
            raw_slots = [
                sl for sl in (pres_detalls.get("vehicles_desplacaments") or []) if isinstance(sl, dict)
            ]
            if raw_slots:
                for sl in raw_slots:
                    if sl.get("km") is not None:
                        pres_km_total += max(Decimal("0.000"), _q3(sl["km"]))
            elif pres_detalls.get("desplacament_km") is not None:
                pres_km_total = max(Decimal("0.000"), _q3(pres_detalls["desplacament_km"]))

        eines_pressupost_facturades_ids: set[str] = set()
        eines_pressupost_facturades_noms: set[str] = set()
        for idx_pl, pl in enumerate(pres_linies):
            if _es_linia_pressupost_ma_obra(pl):
                continue
            concepte_pl = str(pl.get("concepte") or "").strip()
            if not concepte_pl:
                continue
            qt_pl = _q3(pl.get("quantitat") or 1)
            pvp_net_pl = _preu_unitari_net_linia_pressupost(pl)
            iva_pl = _tipus_iva_linia_pressupost(pl)
            tipus_pl = str(pl.get("tipus_linia") or "ALTRE").strip().upper()

            if _es_linia_pressupost_material(pl):
                if idx_pl in matched_pres_mat_indices:
                    continue
                if qt_pl > 0 and pvp_net_pl > 0:
                    _afegir_linia(
                        concepte=f"{concepte_pl} (OT {ot.codi})",
                        quantitat=qt_pl,
                        preu_unitari=pvp_net_pl,
                        tipus_iva=iva_pl,
                        origen="MATERIAL_PRESSUPOST",
                        article_id=str(pl["article_id"]) if pl.get("article_id") else None,
                    )
                    afegit_material = True
                continue

            if tipus_pl == "DESPLACAMENT":
                te_desplacament_pressupost = True
                if qt_pl > 0 and pvp_net_pl > 0:
                    qt_desp = qt_pl
                    # Si la línia era estrictament per km i s'han conciliat km reals diferents, actualitzem km
                    if (
                        km_imputats_val > 0
                        and pres_km_total > Decimal("1.000")
                        and qt_pl == pres_km_total
                        and Decimal(km_imputats_val) != pres_km_total
                    ):
                        qt_desp = _q3(km_imputats_val)
                    _afegir_linia(
                        concepte=f"{concepte_pl} (OT {ot.codi})",
                        quantitat=qt_desp,
                        preu_unitari=pvp_net_pl,
                        tipus_iva=iva_pl,
                        origen="DESPLACAMENT",
                    )
            elif tipus_pl == "MAQUINARIA":
                if qt_pl > 0 and pvp_net_pl > 0:
                    _afegir_linia(
                        concepte=f"{concepte_pl} (OT {ot.codi})",
                        quantitat=qt_pl,
                        preu_unitari=pvp_net_pl,
                        tipus_iva=iva_pl,
                        origen="MAQUINARIA",
                    )
            elif tipus_pl == "EINA":
                if pl.get("eina_id"):
                    eines_pressupost_facturades_ids.add(str(pl["eina_id"]).strip())
                eines_pressupost_facturades_noms.add(concepte_pl.lower())
                if qt_pl > 0 and pvp_net_pl > 0:
                    _afegir_linia(
                        concepte=f"{concepte_pl} (OT {ot.codi})",
                        quantitat=qt_pl,
                        preu_unitari=pvp_net_pl,
                        tipus_iva=iva_pl,
                        origen="EINA",
                    )
            else:
                if qt_pl > 0 and pvp_net_pl > 0:
                    _afegir_linia(
                        concepte=f"{concepte_pl} (OT {ot.codi})",
                        quantitat=qt_pl,
                        preu_unitari=pvp_net_pl,
                        tipus_iva=iva_pl,
                        origen="PARTIDA_PRESSUPOST",
                    )

        # SECCIÓ C2: Eines amb cost assignat a `eines_resum` del pressupost vinculat no duplicades a `pres_linies`
        if isinstance(pres_detalls, dict):
            for e_item in pres_detalls.get("eines_resum") or []:
                if not isinstance(e_item, dict):
                    continue
                e_cost = _q2(e_item.get("cost_eur") or 0)
                if e_cost <= Decimal("0.00"):
                    continue
                e_id_s = str(e_item.get("id") or "").strip()
                e_nom = str(e_item.get("nom") or "").strip()
                if not e_nom:
                    continue
                if e_id_s and e_id_s in eines_pressupost_facturades_ids:
                    continue
                if any(e_nom.lower() in n for n in eines_pressupost_facturades_noms):
                    continue
                e_qt = _q3(e_item.get("quantitat") or 1)
                if e_qt <= Decimal("0.000"):
                    continue
                e_model = str(e_item.get("model") or "").strip()
                e_lbl = f"{e_nom} ({e_model})" if e_model else e_nom
                _afegir_linia(
                    concepte=f"Eina / Equipament {e_lbl} (OT {ot.codi})",
                    quantitat=e_qt,
                    preu_unitari=e_cost,
                    tipus_iva=Decimal("21.00"),
                    origen="EINA",
                )
                if e_id_s:
                    eines_pressupost_facturades_ids.add(e_id_s)
                eines_pressupost_facturades_noms.add(e_nom.lower())

        # SECCIÓ D: Fallback materials OT si no hi havia línies de picking ni de pressupost amb import
        pvp_mat_ot = _q2(ot.pvp_materials_aplicat or 0)
        valor_materials_afegits = sum(
            (
                _q2(l_it["subtotal"])
                for l_it in linies
                if str(l_it.get("origen") or "") in ("MATERIAL_PICKING", "MATERIAL_PRESSUPOST")
            ),
            Decimal("0.00"),
        )
        if (not afegit_material or valor_materials_afegits <= Decimal("0.00")) and pvp_mat_ot > Decimal("0.00"):
            if afegit_material and valor_materials_afegits <= Decimal("0.00"):
                linies[:] = [
                    l_it
                    for l_it in linies
                    if not (
                        str(l_it.get("origen") or "") in ("MATERIAL_PICKING", "MATERIAL_PRESSUPOST")
                        and _q2(l_it["subtotal"]) <= Decimal("0.00")
                    )
                ]
            _afegir_linia(
                concepte=f"Subministrament i materials OT {ot.codi}",
                quantitat=Decimal("1.000"),
                preu_unitari=pvp_mat_ot,
                tipus_iva=Decimal("21.00"),
                origen="MATERIAL_PICKING",
                cost_unitari_historic=_q2(ot.cost_materials_pmp or 0),
            )

        # SECCIÓ E: Desplaçament / Vehicle (slots pressupost, km imputats/odòmetre, tarifa diària vehicle o suplement barema)
        afegit_desplacament = te_desplacament_pressupost
        if not afegit_desplacament and isinstance(pres_detalls, dict):
            desp_slots = [
                sl for sl in (pres_detalls.get("vehicles_desplacaments") or []) if isinstance(sl, dict)
            ]
            if not desp_slots:
                desp_slots = [
                    {
                        "vehicle_nom": pres_detalls.get("vehicle_nom"),
                        "km": pres_detalls.get("desplacament_km"),
                        "preu_km": pres_detalls.get("desplacament_preu_km"),
                        "import_fix": pres_detalls.get("desplacament_import_fix"),
                        "hores": pres_detalls.get("desplacament_hores"),
                        "preu_hora": pres_detalls.get("desplacament_preu_hora"),
                    }
                ]
            for sl in desp_slots:
                v_nom_sl = str(sl.get("vehicle_nom") or "").strip()
                v_lbl_sl = f" ({v_nom_sl})" if v_nom_sl else (f" ({veh_obj.matricula})" if veh_obj and veh_obj.matricula else "")
                imp_fix = _q2(sl.get("import_fix") or 0)
                if imp_fix > Decimal("0.00"):
                    _afegir_linia(
                        concepte=f"Desplaçament vehicle{v_lbl_sl} — Import fix OT {ot.codi}",
                        quantitat=Decimal("1.000"),
                        preu_unitari=imp_fix,
                        tipus_iva=Decimal("21.00"),
                        origen="DESPLACAMENT",
                    )
                    afegit_desplacament = True
                h_desp = _q3(sl.get("hores") or 0)
                ph_desp = _q2(sl.get("preu_hora") or 0)
                if h_desp > Decimal("0.000") and ph_desp > Decimal("0.00"):
                    _afegir_linia(
                        concepte=f"Desplaçament vehicle{v_lbl_sl} — Temps trajecte OT {ot.codi}",
                        quantitat=h_desp,
                        preu_unitari=ph_desp,
                        tipus_iva=Decimal("21.00"),
                        origen="DESPLACAMENT",
                    )
                    afegit_desplacament = True

        if not te_desplacament_pressupost and km_imputats_val > 0 and veh_preu_km > Decimal("0.00"):
            veh_lbl = f" ({veh_obj.matricula})" if veh_obj and veh_obj.matricula else ""
            cost_flota_unit = (
                (Decimal(str(ot.cost_flota_real or 0)) / Decimal(km_imputats_val)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )
                if float(ot.cost_flota_real or 0) > 0
                else Decimal("0.3200")
            )
            _afegir_linia(
                concepte=f"Desplaçament vehicle{veh_lbl} — OT {ot.codi}",
                quantitat=_q3(km_imputats_val),
                preu_unitari=_q2(veh_preu_km),
                tipus_iva=Decimal("21.00"),
                origen="DESPLACAMENT",
                cost_unitari_historic=cost_flota_unit,
            )
            afegit_desplacament = True

        if not afegit_desplacament and veh_obj is not None:
            tarifa_dia_veh = _q2(getattr(veh_obj, "tarifa_diaria_eur", 0) or 0)
            if tarifa_dia_veh > Decimal("0.00"):
                veh_desc = " ".join(p for p in [veh_obj.marca, veh_obj.model] if p).strip()
                veh_lbl = f"{veh_desc} ({veh_obj.matricula})" if veh_desc else veh_obj.matricula
                _afegir_linia(
                    concepte=f"Vehicle / Equipament {veh_lbl} — Tarifa diària OT {ot.codi}",
                    quantitat=Decimal("1.000"),
                    preu_unitari=tarifa_dia_veh,
                    tipus_iva=Decimal("21.00"),
                    origen="DESPLACAMENT",
                    cost_unitari_historic=tarifa_dia_veh,
                )
                afegit_desplacament = True
            elif suplement_desplacament_barema > Decimal("0.00"):
                _afegir_linia(
                    concepte=f"Desplaçament vehicle ({veh_obj.matricula}) — OT {ot.codi}",
                    quantitat=Decimal("1.000"),
                    preu_unitari=suplement_desplacament_barema,
                    tipus_iva=Decimal("21.00"),
                    origen="DESPLACAMENT",
                )
                afegit_desplacament = True

        # SECCIÓ F: Descompte comercial global del pressupost (aplicat abans dels tiquets extra de camp)
        dto_global_pct = (
            min(
                Decimal("100.00"),
                max(Decimal("0.00"), Decimal(str(pres_detalls.get("descompte_global_pct") or 0))),
            )
            if isinstance(pres_detalls, dict)
            else Decimal("0.00")
        )
        if dto_global_pct > Decimal("0.00") and linies:
            bases_per_iva: Dict[Decimal, Decimal] = {}
            for l_it in linies:
                iva_k = _q2(l_it["tipus_iva"])
                bases_per_iva[iva_k] = bases_per_iva.get(iva_k, Decimal("0.00")) + _q2(l_it["subtotal"])
            for iva_k in sorted(bases_per_iva.keys()):
                dto_imp = _q2(bases_per_iva[iva_k] * (dto_global_pct / Decimal("100.00")))
                if dto_imp > Decimal("0.00"):
                    _afegir_linia(
                        concepte=f"Descompte comercial pressupost (-{float(dto_global_pct):g}%) OT {ot.codi}",
                        quantitat=Decimal("1.000"),
                        preu_unitari=-dto_imp,
                        tipus_iva=iva_k,
                        origen="DESCOMPTE_GLOBAL",
                    )

        # SECCIÓ G: Tiquets de despesa de camp vinculats a l'OT (excloent rebutjats)
        if incloure_tiquets_camp:
            if "tiquets_rows" in pl_data:
                tiq_rows = [
                    t
                    for t in pl_data["tiquets_rows"]
                    if str(getattr(t, "estat_aprovacio", "") or "").upper() != "REBUTJAT"
                ]
            else:
                tiq_rows = list(
                    (
                        await db.execute(
                            select(TiquetDespesa).where(
                                TiquetDespesa.empresa_id == empresa_id,
                                TiquetDespesa.ordre_treball_id == ot.id,
                                TiquetDespesa.estat_aprovacio != "REBUTJAT",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            for tiq in tiq_rows:
                imp_tiq = _q2(tiq.base_imposable or tiq.import_total or 0)
                if imp_tiq > Decimal("0.00"):
                    iva_tiq_raw = getattr(tiq, "iva_pct", None)
                    iva_tiq = (
                        _q2(iva_tiq_raw)
                        if (iva_tiq_raw is not None and tiq.base_imposable is not None and Decimal(str(tiq.base_imposable)) > 0)
                        else Decimal("21.00")
                    )
                    _afegir_linia(
                        concepte=f"Despesa camp ({tiq.categoria}) OT {ot.codi}",
                        quantitat=Decimal("1.000"),
                        preu_unitari=imp_tiq,
                        tipus_iva=iva_tiq,
                        origen="TIQUET_CAMP",
                    )

        # SECCIÓ H: Fallback absolut si no hi ha cap línia generada
        if not linies:
            pressup = _q2(ot.import_pressupostat_net or ot.import_pressupostat or 0)
            _afegir_linia(
                concepte=f"Treballs tècnics executats OT {ot.codi} ({ot.titol})",
                quantitat=Decimal("1.000"),
                preu_unitari=pressup,
                tipus_iva=Decimal("21.00"),
                origen="FALLBACK",
            )

        # Càlcul exacte de totals per cub d'IVA (Spec 007 RF-07, idèntic a EconomicSuiteService i crear_prefactura_ot_autoritzada)
        bases_iva_totals: Dict[Decimal, Decimal] = {}
        for l_it in linies:
            sub_l = _q2(Decimal(str(l_it["quantitat"])) * Decimal(str(l_it["preu_venda_unitari"])))
            iva_pct_l = _q2(l_it["tipus_iva"])
            bases_iva_totals[iva_pct_l] = bases_iva_totals.get(iva_pct_l, Decimal("0.00")) + sub_l
        base_total = _q2(sum(bases_iva_totals.values(), Decimal("0.00")))
        iva_total = Decimal("0.00")
        for iva_pct_k, base_k in bases_iva_totals.items():
            iva_total += _q2(base_k * (iva_pct_k / Decimal("100.00")))
        iva_total = _q2(iva_total)
        liquid_total = _q2(base_total + iva_total)

        return {
            "linies": linies,
            "base_imposable": float(_q2(base_total)),
            "quota_iva": float(_q2(iva_total)),
            "liquid_exigible": float(liquid_total),
            "te_pressupost_vinculat": bool(pres_detalls),
        }

    @classmethod
    async def executar_auditoria_post_obra(
        cls,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        ordre_treball_id: uuid.UUID,
        rol_usuari: Optional[str] = "BOSS",
        *,
        materials_override: Optional[List[Dict[str, Any]]] = None,
        hores_reals_override: Optional[float] = None,
        hores_previstes_override: Optional[float] = None,
        km_reals_override: Optional[float] = None,
        despeses_camp_override: Optional[float] = None,
        sync_pendent: bool = False,
        incidencies_registrades_override: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Executa i persisteix l'AuditoriaPostObra amb càlculs 100% reals (Zero Mock Data)."""
        mostrar_costos_interns = _es_rol_costos_interns(rol_usuari)

        # Carregar dades reals completes amb context intern (filtrarem la sortida segons rol_usuari)
        conc = await cls.obtenir_conciliacio_completa(
            db=db,
            empresa_id=empresa_id,
            ordre_treball_id=ordre_treball_id,
            rol_usuari="BOSS" if mostrar_costos_interns else rol_usuari,
        )

        # Upsert helper (auditories_post_obra té RLS restrictive economics_boss_only: només BOSS/SUPERADMIN hi escriuen)
        pot_persistir_auditoria = str(rol_usuari or "").upper() in {"BOSS", "SUPERADMIN"}
        auditoria: Optional[AuditoriaPostObra] = None
        if pot_persistir_auditoria:
            auditoria = (
                await db.execute(
                    select(AuditoriaPostObra).where(
                        AuditoriaPostObra.empresa_id == empresa_id,
                        AuditoriaPostObra.ordre_treball_id == ordre_treball_id,
                    )
                )
            ).scalars().first()

        if sync_pendent:
            auditoria_id_sync: Optional[str] = None
            if pot_persistir_auditoria:
                if not auditoria:
                    auditoria = AuditoriaPostObra(
                        empresa_id=empresa_id,
                        ordre_treball_id=ordre_treball_id,
                        desviacio_hores=0.0,
                        desviacio_materials=[],
                        desviacio_km=0.0,
                        despeses_camp=0.0,
                        marge_previst_percentatge=0.0,
                        marge_real_liquidat_percentatge=0.0,
                        bloqueig_sync_pendent=True,
                        estat="PENDENT_CONFIRMACIO",
                        detall_merma="Sincronització de fotos de camp pendent des de zona blanca.",
                    )
                    db.add(auditoria)
                else:
                    auditoria.bloqueig_sync_pendent = True
                    auditoria.estat = "PENDENT_CONFIRMACIO"
                    auditoria.detall_merma = "Sincronització de fotos de camp pendent des de zona blanca."
                await db.commit()
                auditoria_id_sync = str(auditoria.id)
            return {
                "auditoria_id": auditoria_id_sync,
                "estat_conciliacio": "Pendent de Campo",
                "bloqueig_facturacio": True,
                "missatge": (
                    "Sincronització de camp offline pendent; la línia de Triple Conciliació roman "
                    "en estat 'Pendent de Campo' fins al sincronitzat complet a nau."
                ),
            }

        resum_com = conc["resum_comercial"]
        resum_int = conc["resum_intern"]
        incidencies_reals = int(conc["incidencies"]["total"])
        incidencies_total = (
            incidencies_registrades_override
            if incidencies_registrades_override is not None and incidencies_registrades_override > 0
            else incidencies_reals
        )

        hores_prev = (
            Decimal(str(hores_previstes_override))
            if hores_previstes_override is not None and hores_previstes_override > 0
            else Decimal(str(resum_com["hores_previstes"] or 0))
        )
        hores_real = (
            Decimal(str(hores_reals_override))
            if hores_reals_override is not None and hores_reals_override > 0
            else Decimal(str(resum_com["hores_reals"] or 0))
        )
        desviacio_hores = _q2(hores_real - hores_prev)
        km_reals = (
            _q2(km_reals_override)
            if km_reals_override is not None and km_reals_override > 0
            else _q2(resum_com["km_imputats"] or 0)
        )
        despeses_camp = (
            _q2(despeses_camp_override)
            if despeses_camp_override is not None and despeses_camp_override > 0
            else _q2(resum_com["total_tiquets_camp"] or 0)
        )

        # Desviacions de materials (prioritza picking real de BD; si s'envien overrides explícits i no hi ha picking, els avalua sense preus inventats)
        bloqueig_merma = False
        detall_merma_parts: List[str] = []
        desviacions_materials_llista: List[Dict[str, Any]] = []
        desviacio_materials_import = Decimal("0.00")

        mat_linies_bd = conc["materials"]["linies"]
        if mat_linies_bd:
            for ml in mat_linies_bd:
                prev_q = Decimal(str(ml["quantitat_prevista"]))
                real_net_q = Decimal(str(ml["consum_real"]))
                desv_q = _q3(real_net_q - prev_q)
                pvp_u = Decimal(str(ml["preu_venda_unitari"] or 0))
                desviacio_materials_import += _q2(desv_q * pvp_u)
                desviacions_materials_llista.append(
                    {
                        "article_id": ml["article_id"],
                        "nom": ml["article_nom"],
                        "previst": float(prev_q),
                        "real_net": float(real_net_q),
                        "desviacio": float(desv_q),
                    }
                )
                if prev_q > 0:
                    ratio_consum = float((real_net_q / prev_q) * Decimal("100"))
                    if ratio_consum >= LLINDAR_MERMA_CONTINUA_PCT and incidencies_total == 0:
                        bloqueig_merma = True
                        detall_merma_parts.append(
                            f"Consum de {ml['article_nom']} excedit en +{float(desv_q):.1f} "
                            f"({ratio_consum:.0f}%, >250%) sense cap incidència de camp reportada."
                        )
        elif materials_override:
            for mat in materials_override:
                nom_mat = str(mat.get("nom") or mat.get("article") or "Material")
                prev_q = _q3(mat.get("previst", 0.0))
                real_q = _q3(mat.get("real", mat.get("quantitat_real", 0.0)))
                ret_q = _q3(mat.get("retornat", 0.0))
                real_net_q = max(Decimal("0.000"), _q3(real_q - ret_q))
                desv_q = _q3(real_net_q - prev_q)
                desviacions_materials_llista.append(
                    {
                        "nom": nom_mat,
                        "previst": float(prev_q),
                        "real_net": float(real_net_q),
                        "desviacio": float(desv_q),
                    }
                )
                if prev_q > 0:
                    ratio_consum = float((real_net_q / prev_q) * Decimal("100"))
                    if ratio_consum >= LLINDAR_MERMA_CONTINUA_PCT and incidencies_total == 0:
                        bloqueig_merma = True
                        detall_merma_parts.append(
                            f"Consum de {nom_mat} excedit en +{float(desv_q):.1f} "
                            f"({ratio_consum:.0f}%, >250%) sense cap incidència de camp reportada."
                        )

        preu_hora_pvp = _q2(resum_com["preu_venda_hora_aplicat"] or 0)
        partides_inicials = _q2(resum_com["import_pressupostat"] or 0)
        desviacio_ma_obra_import = _q2(desviacio_hores * preu_hora_pvp)
        total_proposat_corregit = _q2(
            partides_inicials + desviacio_materials_import + desviacio_ma_obra_import + despeses_camp
        )

        # Càlcul 100% real de marges (sense cap constant hardcodejada)
        cost_previst_total = _q2(resum_int["cost_materials_previst_pmp"] or 0)
        marge_previst_pct = (
            _q2(((partides_inicials - cost_previst_total) / partides_inicials) * Decimal("100"))
            if partides_inicials > 0
            else Decimal("0.00")
        )
        cost_real_total = _q2(
            Decimal(str(resum_int["cost_materials_pmp"] or 0))
            + Decimal(str(resum_int["cost_mermes_pmp"] or 0))
            + Decimal(str(resum_int["cost_ma_obra_real"] or 0))
            + Decimal(str(resum_int["cost_flota_real"] or 0))
            + despeses_camp
        )
        base_marge = partides_inicials if partides_inicials > 0 else total_proposat_corregit
        marge_real_pct = (
            _q2(((base_marge - cost_real_total) / base_marge) * Decimal("100"))
            if base_marge > 0
            else Decimal("0.00")
        )
        caiguda_marge = marge_previst_pct - marge_real_pct
        alerta_merma = bool(
            bloqueig_merma
            or (base_marge > 0 and float(marge_real_pct) < LLINDAR_MARGE_CRITIC_PCT)
            or (partides_inicials > 0 and caiguda_marge >= Decimal("5.00"))
        )
        detall_merma = " ".join(detall_merma_parts) if detall_merma_parts else None

        pressupost_corregit = {
            "partides_inicials": float(partides_inicials),
            "desviacio_materials_import": float(_q2(desviacio_materials_import)),
            "desviacio_ma_obra_import": float(desviacio_ma_obra_import),
            "despeses_camp_import": float(despeses_camp),
            "total_proposat_corregit": float(total_proposat_corregit),
            "data_proposta": datetime.now(timezone.utc).isoformat(),
            "estat_proposta": "PENDENT_CONFIRMACIO_ENGINYER",
        }

        auditoria_id_str: Optional[str] = None
        estat_auditoria = "PENDENT_CONFIRMACIO"

        if pot_persistir_auditoria:
            if not auditoria:
                auditoria = AuditoriaPostObra(
                    empresa_id=empresa_id,
                    ordre_treball_id=ordre_treball_id,
                    desviacio_hores=float(desviacio_hores),
                    desviacio_materials=desviacions_materials_llista,
                    desviacio_km=float(km_reals),
                    despeses_camp=float(despeses_camp),
                    marge_previst_percentatge=float(marge_previst_pct),
                    marge_real_liquidat_percentatge=float(marge_real_pct),
                    alerta_merma_operativa=alerta_merma,
                    detall_merma=detall_merma,
                    bloqueig_consum_excessiu=bloqueig_merma,
                    bloqueig_sync_pendent=False,
                    pressupost_corregit_proposta=pressupost_corregit,
                    estat="PENDENT_CONFIRMACIO",
                )
                db.add(auditoria)
            else:
                auditoria.desviacio_hores = float(desviacio_hores)
                auditoria.desviacio_materials = desviacions_materials_llista
                auditoria.desviacio_km = float(km_reals)
                auditoria.despeses_camp = float(despeses_camp)
                auditoria.marge_previst_percentatge = float(marge_previst_pct)
                auditoria.marge_real_liquidat_percentatge = float(marge_real_pct)
                auditoria.alerta_merma_operativa = alerta_merma
                auditoria.detall_merma = detall_merma
                auditoria.bloqueig_consum_excessiu = bloqueig_merma
                auditoria.bloqueig_sync_pendent = False
                auditoria.pressupost_corregit_proposta = pressupost_corregit

            await db.commit()
            auditoria_id_str = str(auditoria.id)
            estat_auditoria = auditoria.estat

            # Persistir al disc sobirà de l'empresa
            try:
                await SovereignStorageGateway.desar_entitat_json(
                    db=db,
                    empresa_id=empresa_id,
                    categoria="copilot_mermes_preus",
                    item_id=auditoria_id_str,
                    dades={
                        "id": auditoria_id_str,
                        "ordre_treball_id": str(auditoria.ordre_treball_id),
                        "desviacio_hores": float(auditoria.desviacio_hores),
                        "desviacio_materials": auditoria.desviacio_materials,
                        "marge_previst_percentatge": float(auditoria.marge_previst_percentatge),
                        "marge_real_liquidat_percentatge": float(
                            auditoria.marge_real_liquidat_percentatge
                        ),
                        "alerta_merma_operativa": auditoria.alerta_merma_operativa,
                        "detall_merma": auditoria.detall_merma,
                        "bloqueig_consum_excessiu": auditoria.bloqueig_consum_excessiu,
                        "pressupost_corregit_proposta": auditoria.pressupost_corregit_proposta,
                        "estat": auditoria.estat,
                    },
                )
            except Exception as exc:
                logger.warning("No s'ha pogut desar l'auditoria al disc del client: %s", exc)

        return {
            "auditoria_id": auditoria_id_str,
            "ordre_treball_id": str(ordre_treball_id),
            "desviacio_hores": float(desviacio_hores),
            "desviacio_materials": desviacions_materials_llista,
            "marge_previst_percentatge": float(marge_previst_pct)
            if mostrar_costos_interns
            else None,
            "marge_real_liquidat_percentatge": float(marge_real_pct)
            if mostrar_costos_interns
            else None,
            "alerta_merma_operativa": alerta_merma,
            "bloqueig_consum_excessiu": bloqueig_merma,
            "detall_merma": detall_merma,
            "pressupost_corregit_proposta": pressupost_corregit,
            "estat": estat_auditoria,
            "missatge": (
                "Auditoria post-obra realitzada amb dades reals de BD. "
                "Proposta pendent de confirmació humana (HITL)."
            ),
        }
