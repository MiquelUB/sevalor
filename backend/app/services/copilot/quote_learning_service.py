"""Motor d'Autoaprenentatge HITL per a la Generació Intel·ligent de Pressupostos (Copilot v4).

A partir del `titol` i `descripcio` d'un pressupost nou:
1. Llegeix exclusivament dades reals del disc sobirà de l'empresa (amb fallback de lectura al catàleg
   RLS del tenant si alguna carpeta encara no s'ha sincronitzat — Zero Mock Data).
2. Compara amb pressupostos anteriors reals (`04_factures/prefactures_i_pressupostos`) i OTs tancades
   (`06_ordres_treball/historic_tancades` + `informes_post_obra`) amb títol o descripció semblant
   per aprendre materials habituals, eines i hores reals d'execució.
3. Selecciona:
   - Materials reals del catàleg (amb quantitats apreses o detectades al text i PVP real del tenant),
   - Eines necessàries disponibles (`magatzem_eines` no ocupades en OTs actives de la data prevista),
   - Vehicle lliure (`vehicles` operatius no assignats a OTs actives de la data prevista),
   - Operari per especialitat (`operaris` actius ponderant `especialitat`, experiència en OTs similars i disponibilitat),
   - Hores de treball proposades (ponderant pressupostos aprovats previs i hores reals d'OTs tancades).
4. Aplica les directrius de la skill `pressupostos_ia/SKILL.md` en una única inferència local via WSS
   i retorna un esborrany `PENDENT_AUDITORIA` per a revisió i edició humana (Man-in-the-Loop).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import set_tenant_context
from app.models.models import (
    Article,
    EinaCustodia,
    Empresa,
    EstocMagatzem,
    Usuari,
    Vehicle,
)
from app.services.barema_service import obtenir_barema_empresa
from app.services.copilot.schemas import CopilotHarnessConfig
from app.services.copilot.sovereign_loader import (
    CopilotNotConfiguredError,
    load_copilot_index,
    load_skills_bodies,
)
from app.services.llm_utils import apply_qwen3_no_think, sanitize_llm_text, strip_think
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import (
    VaultTunnelError,
    VaultTunnelRemoteError,
    VaultTunnelTimeoutError,
    empresa_target_key,
    vault_tunnel_broker,
)

logger = logging.getLogger("sevalor.copilot.quote_learning")

_CLOSED_OT_ESTATS = frozenset({"TANCADA", "FINALITZADA", "FACTURADA", "CANCELADA", "ANULADA"})
_UNAVAILABLE_VEHICLE_ESTATS = frozenset({"TALLER", "AVARIAT", "BAIXA", "INACTIU", "EN_RUTA", "SINIESTRE"})
_UNAVAILABLE_TOOL_ESTATS = frozenset({"BAIXA", "AVARIAT", "AVARIADA", "MANTENIMENT", "TALLER", "PERDUDA"})

_STOPWORDS: Set[str] = {
    "amb", "per", "del", "dels", "les", "els", "una", "uns", "unes", "que", "com", "mes",
    "més", "sense", "sobre", "entre", "fins", "cap", "tot", "tota", "tots", "totes",
    "para", "con", "los", "las", "por", "una", "uno", "unos", "unas", "este", "esta",
    "obra", "feina", "treball", "servei", "client", "pressupost", "esborrany", "nou", "nova",
    "instal", "lacio", "lació", "subministrament", "reparacio", "reparació", "revisio", "revisió",
    "manteniment", "canvi", "substitucio", "substitució", "muntatge",
}

# Dominis tècnics per emparellar especialitat d'operari, eines i vehicles sense hardcoding de marques
_DOMAIN_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "CLIMATITZACIO_FRED": (
        "fred", "frigorif", "cambra", "refriger", "gas", "r32", "r410", "r449", "r407",
        "climatitz", "aire", "condicionat", "split", "chiller", "compressor", "evaporador",
        "condensador", "valvula expansio", "buit", "nitrogen", "caf", "aeroterm", "freda",
    ),
    "CALEFACCIO_FONTANERIA": (
        "caldera", "calefacc", "acs", "radiador", "cremador", "fontaner", "aigua", "fuga",
        "fuita", "canonada", "tub", "tuberia", "bomba", "grup pressio", "termos", "roca",
        "ferroli", "multicapa", "coure", "clau pas",
    ),
    "ELECTRICITAT_SOLAR": (
        "electr", "quadre", "diferencial", "magnetoterm", "cable", "cablejat", "llums",
        "enllumenat", "solar", "placa", "panell", "fotovolt", "inversor", "bateria", "rebt",
        "tensio", "potencia", "trifasic", "comptador", "endoll", "800w", "kw",
    ),
    "SISTEMES_REG": (
        "reg", "degoteig", "electrovalvul", "aspersor", "finca", "parcel", "pou", "bassa",
        "submergibl", "hidraulic", "polietil", "pe100", "pe63", "filtre anell", "programador",
    ),
    "EDIFICACIO_TANCAMENTS": (
        "tanca", "perimetral", "malla", "pilo", "pilons", "acacia", "obra", "paleta",
        "mur", "bastida", "coberta", "teulada", "paviment", "formigo", "excav", "reforma",
    ),
}

_ESPECIALITAT_TO_DOMAIN: Dict[str, str] = {
    "FRIGORISTA": "CLIMATITZACIO_FRED",
    "CLIMATITZACIO": "CLIMATITZACIO_FRED",
    "FRED": "CLIMATITZACIO_FRED",
    "CLIMA": "CLIMATITZACIO_FRED",
    "HVAC": "CLIMATITZACIO_FRED",
    "FONTANERIA": "CALEFACCIO_FONTANERIA",
    "CALEFACCIO": "CALEFACCIO_FONTANERIA",
    "HYDRO": "CALEFACCIO_FONTANERIA",
    "CALDERES": "CALEFACCIO_FONTANERIA",
    "ELECTRICITAT": "ELECTRICITAT_SOLAR",
    "ELECTRICISTA": "ELECTRICITAT_SOLAR",
    "BAIXA_TENSIO": "ELECTRICITAT_SOLAR",
    "SOLAR": "ELECTRICITAT_SOLAR",
    "FOTOVOLTAICA": "ELECTRICITAT_SOLAR",
    "SISTEMES_REG": "SISTEMES_REG",
    "REG": "SISTEMES_REG",
    "AGRICULTURA": "SISTEMES_REG",
    "HIDRAULICA": "SISTEMES_REG",
    "EDIFICACIO": "EDIFICACIO_TANCAMENTS",
    "OBRA": "EDIFICACIO_TANCAMENTS",
    "TANCAMENTS": "EDIFICACIO_TANCAMENTS",
    "PALETA": "EDIFICACIO_TANCAMENTS",
    "MANTENIMENT": "CALEFACCIO_FONTANERIA",
}


def _norm(text: str) -> str:
    raw = unicodedata.normalize("NFKD", str(text or "").lower())
    no_acc = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", no_acc).strip()


def _tokenize(text: str, *, keep_action_words: bool = False) -> Set[str]:
    base = _norm(text)
    tokens: Set[str] = set()
    for tok in base.split():
        if len(tok) < 3:
            continue
        if not keep_action_words and tok in _STOPWORDS:
            continue
        tokens.add(tok)
        if len(tok) >= 6:
            tokens.add(tok[:5])
    return tokens


def _infer_domains(text: str) -> List[str]:
    norm_txt = _norm(text)
    scores: Dict[str, int] = {}
    for dom, kws in _DOMAIN_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in norm_txt)
        if hits > 0:
            scores[dom] = hits
    return [d for d, _ in sorted(scores.items(), key=lambda x: -x[1])]


def _jaccard_weighted(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    # Combina coeficient Dice/Jaccard per premiar coincidències rellevants en textos curts
    return round((2.0 * inter) / (len(a) + len(b)), 4)


def _round_half_hour(hours: float) -> float:
    return max(0.5, round(hours * 2.0) / 2.0)


def _parse_iso_date(val: Any) -> Optional[date]:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    if not isinstance(val, str) or not val.strip():
        return None
    try:
        return date.fromisoformat(val.strip()[:10])
    except ValueError:
        return None


def _extract_explicit_quantity(prompt_norm: str, item_tokens: Set[str]) -> Optional[float]:
    """Detecta quantitats explícites al text properes a un material (ex: '50 m cable', '3 filtres')."""
    if not prompt_norm or not item_tokens:
        return None
    for tok in sorted(item_tokens, key=len, reverse=True):
        if len(tok) < 4:
            continue
        m_before = re.search(rf"\b(\d+(?:[.,]\d+)?)\s*(?:u|ut|uts|unitats|m|ml|metres|kg|l|km)?\s+(?:de\s+)?{re.escape(tok)}", prompt_norm)
        if m_before:
            try:
                val = float(m_before.group(1).replace(",", "."))
                if 0.0 < val <= 10000:
                    return val
            except ValueError:
                pass
        m_after = re.search(rf"{re.escape(tok)}\w*\s*[:x×-]?\s*(\d+(?:[.,]\d+)?)\s*(?:u|ut|uts|unitats|m|ml|metres|kg|l|km)\b", prompt_norm)
        if m_after:
            try:
                val = float(m_after.group(1).replace(",", "."))
                if 0.0 < val <= 10000:
                    return val
            except ValueError:
                pass
    return None


def _extract_quote_hours(quote: Dict[str, Any]) -> Optional[float]:
    """Extreu les hores totals de mà d'obra d'un pressupost anterior real."""
    linies = quote.get("linies")
    if not isinstance(linies, list):
        return None
    total_h = 0.0
    for lin in linies:
        if not isinstance(lin, dict):
            continue
        tipus = str(lin.get("tipus_linia") or "").upper()
        concepte_n = _norm(str(lin.get("concepte") or ""))
        if tipus == "MA_OBRA" or lin.get("operari_id") or "ma d obra" in concepte_n or "hores" in concepte_n:
            try:
                qt = float(lin.get("quantitat") or 0.0)
                if 0.0 < qt <= 500.0:
                    total_h += qt
            except (TypeError, ValueError):
                pass
    return round(total_h, 2) if total_h > 0 else None


def _extract_ot_real_hours(ot: Dict[str, Any], audit_by_ot: Dict[str, Dict[str, Any]]) -> Optional[float]:
    oid = str(ot.get("id") or "")
    aud = audit_by_ot.get(oid)
    for raw in (
        aud.get("hores_reals") if isinstance(aud, dict) else None,
        ot.get("hores_imputades_facturables"),
        ot.get("hores_reals"),
        ot.get("hores_previstes"),
    ):
        if raw is not None:
            try:
                val = float(raw)
                if 0.0 < val <= 500.0:
                    return round(val, 2)
            except (TypeError, ValueError):
                pass
    return None


def _match_operari_domain(especialitat: Optional[str]) -> Optional[str]:
    if not especialitat:
        return None
    esp_up = _norm(especialitat).upper().replace(" ", "_")
    if esp_up in _ESPECIALITAT_TO_DOMAIN:
        return _ESPECIALITAT_TO_DOMAIN[esp_up]
    for key, dom in _ESPECIALITAT_TO_DOMAIN.items():
        if key in esp_up or esp_up in key:
            return dom
    return None


def _build_quote_llm_schema() -> Dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "resum_tecnic": {"type": "string"},
            "hores_proposades": {"type": ["number", "null"]},
            "termini_execucio": {"type": ["string", "null"]},
            "notes_exclusions": {"type": ["string", "null"]},
            "article_ids_seleccionats": {"type": "array", "items": {"type": "string"}},
            "eina_ids_seleccionades": {"type": "array", "items": {"type": "string"}},
            "vehicle_id_seleccionat": {"type": ["string", "null"]},
            "operari_id_seleccionat": {"type": ["string", "null"]},
        },
        "required": [
            "resum_tecnic",
            "hores_proposades",
            "termini_execucio",
            "notes_exclusions",
            "article_ids_seleccionats",
            "eina_ids_seleccionades",
            "vehicle_id_seleccionat",
            "operari_id_seleccionat",
        ],
    }


async def _call_local_quote_llm(
    *,
    target_key: str,
    configured_model: str,
    system_prompt: str,
    user_prompt: str,
    budget_s: float,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Executa 1 sola crida local via WSS (amb `json_schema` i degradació neta a text pla)."""
    model_name = (configured_model or "").strip()
    if not model_name:
        try:
            st = await vault_tunnel_broker.get_status(target_key)
            health = st.get("health") if isinstance(st, dict) else {}
            models_raw = health.get("models") if isinstance(health, dict) else []
            models = models_raw if isinstance(models_raw, list) else []
            chat_m = [str(m) for m in models if m and "embed" not in str(m).lower()]
            text_only = [m for m in chat_m if "-vl-" not in m.lower() and "vision" not in m.lower()]
            model_name = text_only[0] if text_only else (chat_m[0] if chat_m else "qwen3-4b")
        except Exception:
            model_name = "qwen3-4b"

    messages = apply_qwen3_no_think(
        model_name,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    payload: Dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": 0.15,
        "max_tokens": 360,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "sevalor_quote_proposal",
                "strict": True,
                "schema": _build_quote_llm_schema(),
            },
        },
    }

    async def _invoke(req_payload: Dict[str, Any], timeout_val: float) -> Optional[str]:
        res = await vault_tunnel_broker.call_llm_chat(
            target_key, req_payload, timeout=timeout_val, priority="HIGH"
        )
        choices = res.get("choices", [])
        if not choices:
            return None
        raw_content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
        return strip_think(raw_content) or raw_content or None

    raw_text: Optional[str] = None
    try:
        raw_text = await _invoke(payload, budget_s)
    except VaultTunnelTimeoutError:
        raise
    except VaultTunnelRemoteError as exc:
        if exc.code == "LLM_OFFLINE":
            return None, None
        # Model no carregat o backend sense suport `json_schema`: reintent amb model viu / text net
        live_model = model_name
        try:
            m_res = await vault_tunnel_broker.call_llm_models(target_key, timeout=4.0)
            loaded = [
                str(m.get("id"))
                for m in m_res.get("data", [])
                if isinstance(m, dict) and m.get("id") and "embed" not in str(m.get("id")).lower()
            ]
            text_only = [m for m in loaded if "-vl-" not in m.lower() and "vision" not in m.lower()]
            if text_only:
                live_model = text_only[0]
            elif loaded:
                live_model = loaded[0]
        except Exception:
            pass

        retry_payload = dict(payload)
        retry_payload["model"] = live_model
        retry_payload.pop("response_format", None)
        retry_payload["messages"] = apply_qwen3_no_think(
            live_model,
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        try:
            raw_text = await _invoke(retry_payload, min(budget_s, 55.0))
        except VaultTunnelTimeoutError:
            raise
        except VaultTunnelError:
            return None, None
    except VaultTunnelError:
        return None, None

    if not raw_text:
        return None, None

    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed, str(parsed.get("resum_tecnic") or "").strip() or None
    except json.JSONDecodeError:
        m_obj = re.search(r"\{[\s\S]*\}", cleaned)
        if m_obj:
            try:
                parsed = json.loads(m_obj.group(0))
                if isinstance(parsed, dict):
                    return parsed, str(parsed.get("resum_tecnic") or "").strip() or None
            except json.JSONDecodeError:
                pass

    return None, cleaned


async def generar_proposta_pressupost_autoaprenentatge(
    *,
    db: AsyncSession,
    empresa: Empresa,
    rol: str,
    titol: Optional[str] = None,
    descripcio: Optional[str] = None,
    prompt: Optional[str] = None,
    client_id: Optional[uuid.UUID] = None,
    finca_id: Optional[uuid.UUID] = None,
    adreca_obra: Optional[str] = None,
    data_prevista: Optional[date] = None,
) -> Dict[str, Any]:
    """Genera una proposta completa de pressupost HITL amb autoaprenentatge d'històric real."""
    empresa_id = empresa.id
    target_key = empresa_target_key(empresa_id)
    if not await vault_tunnel_broker.is_online(target_key):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "NODE_IA_OFFLINE",
                "message": "L'ordinador dedicat de l'empresa no està connectat al túnel WSS de Sevalor. Zero fallback a Hetzner.",
            },
        )

    titol_clean = sanitize_llm_text(titol or "", max_length=200)
    desc_clean = sanitize_llm_text(descripcio or "", max_length=1800)
    prompt_clean = sanitize_llm_text(prompt or "", max_length=2000)

    if not titol_clean and prompt_clean:
        # Si només arriba `prompt` (ex: "Títol — descripció"), separem títol i descripció
        parts_p = re.split(r"\s+[—–-]\s+", prompt_clean, maxsplit=1)
        titol_clean = parts_p[0].strip()[:200]
        if len(parts_p) > 1 and not desc_clean:
            desc_clean = parts_p[1].strip()
    prompt_eff = prompt_clean or " — ".join(p for p in (titol_clean, desc_clean) if p)

    if not prompt_eff:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cal indicar un títol o descripció de la feina per generar la proposta amb el Copilot IA.",
        )

    target_date = data_prevista or datetime.now(ZoneInfo("Europe/Madrid")).date()
    rol_up = (rol or "").strip().upper()
    pot_veure_preus = rol_up in ("BOSS", "ADMIN", "SECRETARIA")

    # Drenar qualsevol fitxa encuada en trànsit abans de llegir Copilot.md i catàlegs sobirans
    if SovereignStorageGateway.comptar_cua_transit_empresa(empresa_id) > 0:
        try:
            await SovereignStorageGateway.drenar_cua_transit_empresa(db, empresa_id)
        except Exception:
            pass

    # Carregar Copilot.md + índex de skills en 1 sola crida WSS (amb suport fallback v2 via `db=db`)
    idx_ctx = None
    try:
        idx_ctx = await load_copilot_index(empresa_id, rol_up, db=db, timeout=8.0)
    except CopilotNotConfiguredError:
        raise HTTPException(
            status_code=422,
            detail="COPILOT_NOT_CONFIGURED: Aquesta empresa no té Copilot.md configurat a /gestio/copilot/.",
        )
    except VaultTunnelError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "NODE_IA_OFFLINE", "message": exc.detail},
        ) from exc

    cfg_copilot: CopilotHarnessConfig = idx_ctx.harness
    if not (cfg_copilot.body or "").strip():
        raise HTTPException(
            status_code=422,
            detail="COPILOT_NOT_CONFIGURED: Aquesta empresa no té Copilot.md configurat a /gestio/copilot/.",
        )

    # 1. Lectures del disc sobirà en paral·lel pur WSS (`db=None` -> zero concurrència asyncpg)
    wanted_skills = [
        sid for sid in ("pressupostos_ia", "glossari_i_criteris") if sid in idx_ctx.skills_by_id
    ]
    (
        articles_res,
        eines_res,
        vehicles_res,
        operaris_res,
        pressupostos_res,
        ots_act_res,
        ots_hist_res,
        ots_inf_res,
        skills_bodies_res,
    ) = await asyncio.gather(
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "magatzem_articles"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "magatzem_eines"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "vehicles"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "operaris"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "pressupostos"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "ots_actives"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "ots_historic"),
        SovereignStorageGateway.llegir_entitats_json(None, empresa_id, "ots_informes"),
        (
            load_skills_bodies(empresa_id, wanted_skills, idx_ctx, timeout=6.0)
            if wanted_skills
            else asyncio.sleep(0, result={})
        ),
        return_exceptions=True,
    )

    articles_disc: List[Dict[str, Any]] = [
        a
        for a in (articles_res if isinstance(articles_res, list) else [])
        if isinstance(a, dict)
        and a.get("tipus_registre") != "MOVIMENT_ESTOC"
        and not a.get("tipus_moviment")
        and (a.get("nom") or a.get("referencia_inventari") or a.get("referencia"))
    ]
    eines_disc: List[Dict[str, Any]] = [
        e for e in (eines_res if isinstance(eines_res, list) else []) if isinstance(e, dict)
    ]
    vehicles_disc: List[Dict[str, Any]] = [
        v for v in (vehicles_res if isinstance(vehicles_res, list) else []) if isinstance(v, dict)
    ]
    operaris_disc: List[Dict[str, Any]] = [
        u for u in (operaris_res if isinstance(operaris_res, list) else []) if isinstance(u, dict)
    ]
    pressupostos_disc: List[Dict[str, Any]] = [
        p
        for p in (pressupostos_res if isinstance(pressupostos_res, list) else [])
        if isinstance(p, dict) and not str(p.get("origen") or "").startswith("COPILOT_IA")
    ]
    ots_actives: List[Dict[str, Any]] = [
        o for o in (ots_act_res if isinstance(ots_act_res, list) else []) if isinstance(o, dict)
    ]
    ots_historic: List[Dict[str, Any]] = [
        o for o in (ots_hist_res if isinstance(ots_hist_res, list) else []) if isinstance(o, dict)
    ]
    ots_informes: List[Dict[str, Any]] = [
        i for i in (ots_inf_res if isinstance(ots_inf_res, list) else []) if isinstance(i, dict)
    ]

    skill_pressupostos_body = ""
    if isinstance(skills_bodies_res, dict):
        skill_pressupostos_body = "\n\n".join(
            f"### {sid}\n{txt[:1400]}"
            for sid, txt in skills_bodies_res.items()
            if isinstance(txt, str) and txt.strip()
        )

    # Restaurar context RLS del tenant abans de lectures de fallback a BD (post-commit segur)
    await set_tenant_context(db, str(empresa_id), is_superadmin=False, role=rol_up or "BOSS")

    # Fallback de lectura al catàleg real de BD del tenant (només si una carpeta encara no s'ha sincronitzat)
    if not articles_disc:
        db_arts = (
            await db.execute(
                select(Article).where(Article.empresa_id == empresa_id, Article.actiu.is_(True)).limit(250)
            )
        ).scalars().all()
        estocs_rows = (
            await db.execute(select(EstocMagatzem).where(EstocMagatzem.empresa_id == empresa_id))
        ).scalars().all()
        estoc_by_art: Dict[str, float] = {}
        for er in estocs_rows:
            aid = str(er.article_id)
            estoc_by_art[aid] = estoc_by_art.get(aid, 0.0) + (
                float(er.quantitat_fisica or 0.0) - float(er.quantitat_virtual_reservada or 0.0)
            )
        articles_disc = [
            {
                "id": str(a.id),
                "nom": a.nom,
                "referencia_inventari": a.referencia_inventari,
                "familia": a.familia,
                "unitat_mesura": a.unitat_mesura or "UNITAT",
                "preu_venda": float(a.preu_venda) if a.preu_venda is not None else None,
                "estoc_disponible": estoc_by_art.get(str(a.id), float(a.estoc_total_actual or 0.0)),
            }
            for a in db_arts
        ]

    if not eines_disc:
        db_eines = (
            await db.execute(select(EinaCustodia).where(EinaCustodia.empresa_id == empresa_id).limit(150))
        ).scalars().all()
        eines_disc = [
            {
                "id": str(e.id),
                "nom": e.nom,
                "model": e.model,
                "numero_serie": e.numero_serie,
                "estat": e.estat,
                "ordre_treball_id": str(e.ordre_treball_id) if e.ordre_treball_id else None,
                "observacions": e.observacions,
            }
            for e in db_eines
        ]

    if not vehicles_disc:
        db_vehs = (
            await db.execute(select(Vehicle).where(Vehicle.empresa_id == empresa_id).limit(100))
        ).scalars().all()
        vehicles_disc = [
            {
                "id": str(v.id),
                "matricula": v.matricula,
                "marca": v.marca,
                "model": v.model,
                "estat": v.estat,
                "tipus": getattr(v, "tipus", None),
                "equipament": getattr(v, "equipament_especial", None),
                "data_proxima_itv": (
                    v.data_proxima_itv.isoformat() if v.data_proxima_itv is not None else None
                ),
            }
            for v in db_vehs
        ]

    # Sempre llegim `cost_hora_eur` i `especialitat` reals d'Usuari si falten al disc
    db_ops = (
        await db.execute(
            select(Usuari).where(
                Usuari.empresa_id == empresa_id,
                Usuari.estat == "ACTIU",
                Usuari.rol.in_(["OPERARI", "CAP_DE_COLLA", "ENGINYER", "BOSS"]),
            )
        )
    ).scalars().all()
    db_ops_by_id = {str(u.id): u for u in db_ops}
    if not operaris_disc and db_ops:
        operaris_disc = [
            {
                "id": str(u.id),
                "nom": u.nom,
                "cognoms": u.cognoms or "",
                "rol": u.rol,
                "estat": u.estat,
                "estat_operatiu": getattr(u, "estat_operatiu", "DISPONIBLE"),
                "especialitat": u.especialitat,
                "cost_hora_eur": float(u.cost_hora_eur) if u.cost_hora_eur is not None else None,
            }
            for u in db_ops
        ]
    else:
        for op in operaris_disc:
            u_db = db_ops_by_id.get(str(op.get("id") or ""))
            if u_db is not None:
                if not op.get("especialitat") and u_db.especialitat:
                    op["especialitat"] = u_db.especialitat
                if op.get("cost_hora_eur") is None and u_db.cost_hora_eur is not None:
                    op["cost_hora_eur"] = float(u_db.cost_hora_eur)
                if not op.get("estat_operatiu"):
                    op["estat_operatiu"] = getattr(u_db, "estat_operatiu", "DISPONIBLE")

    barema_cfg: Dict[str, Any] = {}
    try:
        b_obj = await obtenir_barema_empresa(db, empresa_id)
        if isinstance(b_obj, dict):
            barema_cfg = b_obj
        elif b_obj is not None:
            barema_cfg = {
                "preu_hora_normal_eur": float(getattr(b_obj, "preu_hora_normal_eur", 0.0) or 0.0),
                "suplement_desplacament_eur": float(getattr(b_obj, "suplement_desplacament_eur", 0.0) or 0.0),
                "preu_km_eur": float(getattr(b_obj, "preu_km_eur", 0.0) or 0.0),
            }
    except Exception:
        barema_cfg = {}

    # 2. Motor d'Autoaprenentatge: Similitud amb pressupostos anteriors i OTs tancades
    titol_tokens = _tokenize(titol_clean or prompt_eff, keep_action_words=True)
    all_query_tokens = _tokenize(f"{titol_clean} {desc_clean} {prompt_eff}", keep_action_words=False)
    query_domains = _infer_domains(f"{titol_clean} {desc_clean} {prompt_eff}")
    prompt_norm = _norm(f"{titol_clean} {desc_clean} {prompt_eff}")

    audit_by_ot: Dict[str, Dict[str, Any]] = {
        str(inf.get("ordre_treball_id")): inf
        for inf in ots_informes
        if inf.get("ordre_treball_id")
    }

    similar_quotes: List[Tuple[float, Dict[str, Any]]] = []
    for p in pressupostos_disc:
        p_titol = str(p.get("titol") or "")
        p_desc = str(p.get("descripcio") or "")
        p_lin_txt = " ".join(
            str(lin_item.get("concepte") or "")
            for lin_item in (p.get("linies") or [])
            if isinstance(lin_item, dict)
        )
        if not (p_titol or p_desc or p_lin_txt):
            continue
        sim_t = _jaccard_weighted(titol_tokens, _tokenize(p_titol, keep_action_words=True))
        sim_d = _jaccard_weighted(all_query_tokens, _tokenize(f"{p_titol} {p_desc} {p_lin_txt}"))
        p_domains = _infer_domains(f"{p_titol} {p_desc} {p_lin_txt}")
        dom_bonus = 0.15 if (query_domains and p_domains and query_domains[0] in p_domains) else 0.0
        raw_score = (sim_t * 0.65) + (sim_d * 0.35) + dom_bonus
        if raw_score < 0.20:
            continue
        estat_p = str(p.get("estat") or "").upper()
        weight_estat = 1.35 if estat_p == "APROVAT" else (0.45 if estat_p == "REBUTJAT" else 1.0)
        final_score = min(1.0, round(raw_score * weight_estat, 4))
        similar_quotes.append((final_score, p))
    similar_quotes.sort(key=lambda x: -x[0])
    top_similar_quotes = similar_quotes[:5]

    similar_ots: List[Tuple[float, Dict[str, Any]]] = []
    for o in ots_historic:
        o_titol = str(o.get("titol") or "")
        o_desc = str(o.get("descripcio") or "")
        sim_t = _jaccard_weighted(titol_tokens, _tokenize(o_titol, keep_action_words=True))
        sim_d = _jaccard_weighted(all_query_tokens, _tokenize(f"{o_titol} {o_desc}"))
        o_domains = _infer_domains(f"{o_titol} {o_desc}")
        dom_bonus = 0.12 if (query_domains and o_domains and query_domains[0] in o_domains) else 0.0
        sc = round((sim_t * 0.6) + (sim_d * 0.4) + dom_bonus, 4)
        if sc >= 0.22:
            similar_ots.append((min(1.0, sc), o))
    similar_ots.sort(key=lambda x: -x[0])
    top_similar_ots = similar_ots[:5]

    # 3. Materials: combinació d'autoaprenentatge (pressupostos similars) + coincidència directa al catàleg
    articles_by_id: Dict[str, Dict[str, Any]] = {
        str(a.get("id")): a for a in articles_disc if a.get("id")
    }
    learned_art_scores: Dict[str, Tuple[float, List[float]]] = {}
    for sc, pq in top_similar_quotes:
        for lin in pq.get("linies") or []:
            if not isinstance(lin, dict):
                continue
            tipus_l = str(lin.get("tipus_linia") or "").upper()
            aid = str(lin.get("article_id") or "")
            if not aid and tipus_l == "MATERIAL":
                # Resoldre per nom contra catàleg actual
                c_norm = _norm(str(lin.get("concepte") or ""))
                for cand_id, cand_a in articles_by_id.items():
                    if c_norm and c_norm in _norm(str(cand_a.get("nom") or "")):
                        aid = cand_id
                        break
            if aid and aid in articles_by_id:
                qt_val = float(lin.get("quantitat") or 1.0)
                prev_sc, prev_qts = learned_art_scores.get(aid, (0.0, []))
                learned_art_scores[aid] = (prev_sc + sc, [*prev_qts, max(0.5, qt_val)])

    # Coincidència directa del text amb articles del catàleg
    direct_tokens = [t for t in re.split(r"[\s,;:.!?—–\-/]+", prompt_eff.lower()) if len(t) >= 3 and _norm(t) not in _STOPWORDS]
    article_candidates: Dict[str, Dict[str, Any]] = {}
    for aid, (w_sc, qts) in sorted(learned_art_scores.items(), key=lambda x: -x[1][0]):
        art = articles_by_id[aid]
        avg_qt = round(sum(qts) / len(qts), 2)
        explicit_qt = _extract_explicit_quantity(prompt_norm, _tokenize(str(art.get("nom") or "")))
        article_candidates[aid] = {
            "article": art,
            "score": round(w_sc + 0.5, 3),
            "quantitat": explicit_qt if explicit_qt is not None else (int(avg_qt) if avg_qt.is_integer() else avg_qt),
            "origen": "aprenentatge_historic",
        }

    for art in articles_disc:
        aid = str(art.get("id") or "")
        nom_art = str(art.get("nom") or "")
        ref_art = str(art.get("referencia_inventari") or art.get("referencia") or "")
        fam_art = str(art.get("familia") or "")
        blob = _norm(f"{nom_art} {ref_art} {fam_art}")
        hits = sum(1 for tok in direct_tokens if _norm(tok) and _norm(tok) in blob)
        if hits == 0:
            continue
        key = aid or f"nom:{nom_art}"
        explicit_qt = _extract_explicit_quantity(prompt_norm, _tokenize(f"{nom_art} {ref_art}"))
        if key in article_candidates:
            article_candidates[key]["score"] += hits * 0.4
            if explicit_qt is not None:
                article_candidates[key]["quantitat"] = explicit_qt
        else:
            article_candidates[key] = {
                "article": art,
                "score": round(hits * 0.4, 3),
                "quantitat": explicit_qt if explicit_qt is not None else 1,
                "origen": "cataleg_directe",
            }

    ordered_articles = sorted(article_candidates.values(), key=lambda x: -x["score"])[:8]

    # 4. Ocupació real en la data prevista (`ots_actives`) per trobar vehicle lliure, eines disponibles i operari disponible
    busy_vehicle_ids: Set[str] = set()
    busy_ot_ids_today: Set[str] = set()
    operari_load_today: Dict[str, int] = {}
    for o in ots_actives:
        o_est = str(o.get("estat") or "").upper()
        if o_est in _CLOSED_OT_ESTATS:
            continue
        o_date = _parse_iso_date(o.get("data_planificacio"))
        if o_date == target_date or o_est == "EN_CURS":
            oid = str(o.get("id") or "")
            if oid:
                busy_ot_ids_today.add(oid)
            vid = str(o.get("vehicle_id") or "")
            if vid:
                busy_vehicle_ids.add(vid)
            op_id = str(o.get("cap_de_colla_id") or "")
            if op_id:
                operari_load_today[op_id] = operari_load_today.get(op_id, 0) + 1

    # 5. Eines necessàries disponibles (aprenentatge d'històric + coincidència de domini/text)
    eines_by_id: Dict[str, Dict[str, Any]] = {str(e.get("id")): e for e in eines_disc if e.get("id")}
    learned_tool_weights: Dict[str, float] = {}
    for sc, pq in top_similar_quotes:
        for eid in pq.get("eines_ids") or []:
            eid_s = str(eid)
            if eid_s in eines_by_id:
                learned_tool_weights[eid_s] = learned_tool_weights.get(eid_s, 0.0) + sc
        for er in pq.get("eines_resum") or []:
            if isinstance(er, dict) and er.get("id") and str(er["id"]) in eines_by_id:
                eid_s = str(er["id"])
                learned_tool_weights[eid_s] = learned_tool_weights.get(eid_s, 0.0) + sc

    eines_scored: List[Tuple[float, Dict[str, Any], str]] = []
    for e in eines_disc:
        eid = str(e.get("id") or "")
        e_est = str(e.get("estat") or "DISPONIBLE").upper()
        if e_est in _UNAVAILABLE_TOOL_ESTATS:
            continue
        linked_ot = str(e.get("ordre_treball_id") or "")
        if linked_ot and linked_ot in busy_ot_ids_today:
            continue
        blob = _norm(f"{e.get('nom', '')} {e.get('model', '')} {e.get('observacions', '')}")
        sc_e = learned_tool_weights.get(eid, 0.0) * 2.0
        motiu = "Usada en pressupostos similars anteriors" if eid in learned_tool_weights else ""
        tok_hits = sum(1 for tok in all_query_tokens if tok in blob)
        if tok_hits > 0:
            sc_e += tok_hits * 0.45
            motiu = motiu or "Coincidència directa amb la descripció de la feina"
        e_domains = _infer_domains(blob)
        if query_domains and e_domains and query_domains[0] in e_domains:
            sc_e += 0.65
            motiu = motiu or f"Adequada per a l'especialitat {query_domains[0].lower().replace('_', ' ')}"
        if sc_e > 0.0:
            eines_scored.append((round(sc_e, 3), e, motiu))
    eines_scored.sort(key=lambda x: -x[0])
    eines_proposades: List[Dict[str, Any]] = [
        {
            "id": str(e.get("id")),
            "nom": e.get("nom"),
            "model": e.get("model"),
            "numero_serie": e.get("numero_serie"),
            "estat": e.get("estat") or "DISPONIBLE",
            "quantitat": 1.0,
            "unitat": "ut",
            "motiu": mot,
        }
        for _, e, mot in eines_scored[:4]
    ]

    # 6. Vehicle lliure (excloure ocupats a `data_prevista` i vehicles en taller/baixa)
    learned_vehicle_weights: Dict[str, float] = {}
    for sc, pq in top_similar_quotes:
        vid_q = str(pq.get("vehicle_id") or "")
        if vid_q:
            learned_vehicle_weights[vid_q] = learned_vehicle_weights.get(vid_q, 0.0) + sc
        for sl in pq.get("vehicles_desplacaments") or []:
            if isinstance(sl, dict) and sl.get("vehicle_id"):
                v_s = str(sl["vehicle_id"])
                learned_vehicle_weights[v_s] = learned_vehicle_weights.get(v_s, 0.0) + sc

    vehicles_lliures: List[Tuple[float, Dict[str, Any], str]] = []
    for v in vehicles_disc:
        vid = str(v.get("id") or "")
        if not vid or vid in busy_vehicle_ids:
            continue
        v_est = str(v.get("estat") or "DISPONIBLE").upper()
        if v_est in _UNAVAILABLE_VEHICLE_ESTATS:
            continue
        itv_d = _parse_iso_date(v.get("data_proxima_itv"))
        if itv_d is not None and itv_d < target_date:
            continue  # No proposar vehicles amb ITV caducada
        sc_v = 1.0
        motiu_v = f"Vehicle disponible lliure per al {target_date.strftime('%d/%m/%Y')}"
        if vid in learned_vehicle_weights:
            sc_v += 2.0 + learned_vehicle_weights[vid]
            motiu_v = "Vehicle lliure habitual en feines similars"
        v_blob = _norm(f"{v.get('marca', '')} {v.get('model', '')} {v.get('tipus', '')} {v.get('equipament', '')}")
        if any(k in prompt_norm for k in ("grua", "pesant", "camio", "excav")) and any(
            k in v_blob for k in ("grua", "camio", "n2", "n3")
        ):
            sc_v += 1.5
            motiu_v = "Vehicle pesant/equipat lliure adequat a la càrrega"
        elif "furgoneta" in v_blob or "taller" in v_blob or "transit" in v_blob or "master" in v_blob or "berlingo" in v_blob or "kangoo" in v_blob:
            sc_v += 0.3
        vehicles_lliures.append((round(sc_v, 3), v, motiu_v))
    vehicles_lliures.sort(key=lambda x: -x[0])

    vehicle_proposat: Optional[Dict[str, Any]] = None
    if vehicles_lliures:
        _, best_v, best_v_mot = vehicles_lliures[0]
        parts_v = [
            str(best_v.get(k)).strip()
            for k in ("matricula", "marca", "model")
            if best_v.get(k) and str(best_v.get(k)).strip()
        ]
        vehicle_proposat = {
            "id": str(best_v.get("id")),
            "matricula": best_v.get("matricula"),
            "marca": best_v.get("marca"),
            "model": best_v.get("model"),
            "nom_complet": " · ".join(parts_v) if parts_v else str(best_v.get("matricula") or "Vehicle"),
            "estat": best_v.get("estat") or "DISPONIBLE",
            "lliure": True,
            "suplement_desplacament_eur": (
                barema_cfg.get("suplement_desplacament_eur")
                if pot_veure_preus and barema_cfg.get("suplement_desplacament_eur")
                else None
            ),
            "preu_km_eur": (
                barema_cfg.get("preu_km_eur")
                if pot_veure_preus and barema_cfg.get("preu_km_eur")
                else None
            ),
            "motiu": best_v_mot,
        }

    # 7. Operari per especialitat + experiència històrica + disponibilitat real
    hist_op_weights: Dict[str, float] = {}
    for sc, pq in top_similar_quotes:
        for lin in pq.get("linies") or []:
            if isinstance(lin, dict) and lin.get("operari_id"):
                oid = str(lin["operari_id"])
                hist_op_weights[oid] = hist_op_weights.get(oid, 0.0) + sc
    for sc, o in top_similar_ots:
        oid = str(o.get("cap_de_colla_id") or "")
        if oid:
            hist_op_weights[oid] = hist_op_weights.get(oid, 0.0) + sc

    op_candidates: List[Tuple[float, Dict[str, Any], str]] = []
    field_roles = {"OPERARI", "CAP_DE_COLLA", "ENGINYER"}
    has_field_ops = any(str(u.get("rol") or "").upper() in field_roles for u in operaris_disc)

    for u in operaris_disc:
        uid = str(u.get("id") or "")
        if not uid:
            continue
        u_rol = str(u.get("rol") or "").upper()
        if str(u.get("estat") or "ACTIU").upper() != "ACTIU":
            continue
        if str(u.get("estat_operatiu") or "DISPONIBLE").upper() in ("BAIXA", "VACANCES", "INACTIU"):
            continue
        if has_field_ops and u_rol not in field_roles:
            continue
        if not has_field_ops and u_rol not in ("BOSS", "ADMIN", *field_roles):
            continue

        esp_raw = str(u.get("especialitat") or "").strip()
        op_dom = _match_operari_domain(esp_raw)
        sc_op = 1.0
        reasons: List[str] = []

        if query_domains and op_dom and op_dom in query_domains:
            sc_op += 5.0 if op_dom == query_domains[0] else 3.0
            reasons.append(f"especialitat {esp_raw}")
        elif esp_raw and any(tok in _norm(esp_raw) for tok in all_query_tokens):
            sc_op += 4.5
            reasons.append(f"especialitat {esp_raw}")

        if uid in hist_op_weights:
            sc_op += min(3.5, 1.5 + hist_op_weights[uid])
            reasons.append("experiència en feines similars")

        load_day = operari_load_today.get(uid, 0)
        if load_day == 0:
            sc_op += 1.5
            reasons.append("disponible sense càrrega el dia previst")
        else:
            sc_op -= min(1.5, load_day * 0.4)

        op_candidates.append((round(sc_op, 3), u, ", ".join(reasons) or "tècnic actiu disponible"))
    op_candidates.sort(key=lambda x: -x[0])

    operari_proposat: Optional[Dict[str, Any]] = None
    if op_candidates:
        _, best_u, best_u_mot = op_candidates[0]
        nom_comp = f"{best_u.get('nom') or ''} {best_u.get('cognoms') or ''}".strip() or "Tècnic"
        raw_cost_h = best_u.get("cost_hora_eur")
        if raw_cost_h is None and barema_cfg.get("preu_hora_normal_eur"):
            raw_cost_h = barema_cfg["preu_hora_normal_eur"]
        cost_h_vis = float(raw_cost_h) if (pot_veure_preus and raw_cost_h is not None and float(raw_cost_h) > 0) else None
        operari_proposat = {
            "id": str(best_u.get("id")),
            "nom_complet": nom_comp,
            "rol": best_u.get("rol") or "OPERARI",
            "especialitat": best_u.get("especialitat"),
            "cost_hora_eur": cost_h_vis,
            "carrega_dia_ots": operari_load_today.get(str(best_u.get("id")), 0),
            "motiu": best_u_mot,
        }

    # 8. Autoaprenentatge d'hores de treball proposades (pressupostos previs + OTs tancades reals)
    quote_hours_samples: List[Tuple[float, float]] = []
    for sc, pq in top_similar_quotes:
        qh = _extract_quote_hours(pq)
        if qh is not None:
            quote_hours_samples.append((sc, qh))

    ot_hours_samples: List[Tuple[float, float]] = []
    for sc, o in top_similar_ots:
        oh = _extract_ot_real_hours(o, audit_by_ot)
        if oh is not None:
            ot_hours_samples.append((sc, oh))

    hores_proposades: Optional[float] = None
    origen_hores = "sense_historic"
    if quote_hours_samples and ot_hours_samples:
        avg_q = sum(w * h for w, h in quote_hours_samples) / sum(w for w, _ in quote_hours_samples)
        avg_o = sum(w * h for w, h in ot_hours_samples) / sum(w for w, _ in ot_hours_samples)
        # Ponderem 60% hores reals d'OT tancada + 40% hores pressupostades prèvies (autoaprenentatge real)
        hores_proposades = _round_half_hour(avg_o * 0.60 + avg_q * 0.40)
        origen_hores = "aprenentatge_pressupostos_i_ots"
    elif ot_hours_samples:
        avg_o = sum(w * h for w, h in ot_hours_samples) / sum(w for w, _ in ot_hours_samples)
        hores_proposades = _round_half_hour(avg_o)
        origen_hores = "aprenentatge_ots_tancades"
    elif quote_hours_samples:
        avg_q = sum(w * h for w, h in quote_hours_samples) / sum(w for w, _ in quote_hours_samples)
        hores_proposades = _round_half_hour(avg_q)
        origen_hores = "aprenentatge_pressupostos_similars"
    elif operari_proposat is not None:
        # Sense històric similar: només suggerim estimació inicial d'hores si el títol/descripció
        # implica execució/muntatge/reparació/manteniment (i no un pur subministrament de material).
        _labour_verbs = (
            "instal",
            "repar",
            "munt",
            "manten",
            "revis",
            "substitu",
            "canvi",
            "obra",
            "averia",
            "posada en marxa",
            "diagnost",
            "neteja",
            "reforma",
            "col·loc",
            "colloc",
            "hores",
        )
        _pure_supply = "subministr" in prompt_norm and not any(v in prompt_norm for v in _labour_verbs)
        if not _pure_supply and (
            any(v in prompt_norm for v in _labour_verbs)
            or str(operari_proposat.get("rol") or "").upper() in ("OPERARI", "CAP_DE_COLLA")
        ):
            hores_proposades = 2.0
            origen_hores = "estimacio_inicial_hitl"

    # 9. Resum històric transparent per a la UI HITL i per a l'única inferència LLM local
    pressupostos_similars_resum: List[Dict[str, Any]] = [
        {
            "id": str(pq.get("id")),
            "numero": pq.get("numero"),
            "titol": pq.get("titol") or pq.get("numero"),
            "estat": pq.get("estat"),
            "similitud_pct": int(round(sc * 100)),
            "hores_ma_obra": _extract_quote_hours(pq),
            "total": (
                float(pq["total"])
                if (pot_veure_preus and isinstance(pq.get("total"), (int, float, str)))
                else None
            ),
        }
        for sc, pq in top_similar_quotes[:3]
    ]

    # 10. Única inferència LLM local (compacta, Zero Hallucination, budget 65-78s)
    budget_s = min(
        max(65.0, float(getattr(cfg_copilot, "timeout_budget_s", None) or 65.0)),
        78.0,
    )
    first_para = (cfg_copilot.body or "").strip().split("\n\n")[0].strip()[:450]
    sys_llm = (
        f"{first_para}\n\n"
        "Ets l'assistent de pressupostos HITL de l'empresa. "
        "Retorna JSON amb `resum_tecnic` (màxim 4 línies en català clar per al client), "
        "`hores_proposades`, `termini_execucio`, `notes_exclusions` i només IDs exactes dels candidats proporcionats."
    )
    if skill_pressupostos_body:
        sys_llm += f"\n\n<skill_pressupostos>\n{skill_pressupostos_body[:1600]}\n</skill_pressupostos>"

    compact_ctx = {
        "titol": titol_clean,
        "descripcio": desc_clean,
        "pressupostos_anteriors_similars": [
            {
                "numero": p["numero"],
                "titol": p["titol"],
                "similitud_pct": p["similitud_pct"],
                "hores": p["hores_ma_obra"],
            }
            for p in pressupostos_similars_resum
        ],
        "ots_tancades_similars": len(top_similar_ots),
        "hores_apreses_calculades": hores_proposades,
        "articles_candidats": [
            {"id": str(c["article"].get("id") or ""), "nom": c["article"].get("nom"), "qt": c["quantitat"]}
            for c in ordered_articles[:8]
        ],
        "eines_disponibles": [
            {"id": e["id"], "nom": e["nom"]} for e in eines_proposades
        ],
        "vehicle_lliure": (
            {"id": vehicle_proposat["id"], "nom": vehicle_proposat["nom_complet"]}
            if vehicle_proposat
            else None
        ),
        "operari_especialista": (
            {
                "id": operari_proposat["id"],
                "nom": operari_proposat["nom_complet"],
                "especialitat": operari_proposat["especialitat"],
            }
            if operari_proposat
            else None
        ),
    }
    user_llm = (
        f"Prepara la justificació tècnica i valida els recursos per a aquest pressupost:\n"
        f"{json.dumps(compact_ctx, ensure_ascii=False)}"
    )

    try:
        llm_json, llm_summary = await _call_local_quote_llm(
            target_key=target_key,
            configured_model=cfg_copilot.effective_chat_model,
            system_prompt=sys_llm,
            user_prompt=user_llm,
            budget_s=budget_s,
        )
    except VaultTunnelTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "NODE_IA_TIMEOUT",
                "message": (
                    f"El Copilot IA local no ha completat la resposta en {int(budget_s)} s. "
                    "Verifica a LM Studio del PC dedicat que el model estigui carregat en memòria i no hi hagi cues."
                ),
            },
        ) from exc

    if llm_summary is None:
        models_vius: List[str] = []
        llm_port_ok = False
        try:
            m_probe = await vault_tunnel_broker.call_llm_models(target_key, timeout=3.5)
            llm_port_ok = True
            models_vius = [
                str(m.get("id"))
                for m in m_probe.get("data", [])
                if isinstance(m, dict) and m.get("id") and "embed" not in str(m.get("id")).lower()
            ]
        except Exception:
            pass

        msg_503 = (
            "LM Studio al PC de l'empresa respon al port 1234, però no té cap model de xat carregat en memòria. "
            "Carrega un model a LM Studio i torna-ho a provar."
            if (llm_port_ok and not models_vius)
            else "El PC de l'empresa està connectat, però LM Studio/Ollama local no respon a 127.0.0.1:1234 (comprova que 'Local Server' estigui iniciat). Zero fallback a Hetzner."
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "NODE_IA_OFFLINE", "message": msg_503},
        )

    # 11. Refinament estricte (Grounding 100% contra UUIDs reals — cap al·lucinació possible)
    termini_suggerit: Optional[str] = None
    notes_exclusions_suggerides: Optional[str] = None
    if isinstance(llm_json, dict):
        if isinstance(llm_json.get("termini_execucio"), str) and llm_json["termini_execucio"].strip():
            termini_suggerit = llm_json["termini_execucio"].strip()[:180]
        if isinstance(llm_json.get("notes_exclusions"), str) and llm_json["notes_exclusions"].strip():
            notes_exclusions_suggerides = llm_json["notes_exclusions"].strip()[:600]
        # Si no hi havia històric, acceptar ajust raonable d'hores del LLM dins rang [0.5, 40]
        raw_llm_h = llm_json.get("hores_proposades")
        if (
            origen_hores == "estimacio_inicial_hitl"
            and isinstance(raw_llm_h, (int, float))
            and 0.5 <= float(raw_llm_h) <= 40.0
        ):
            hores_proposades = _round_half_hour(float(raw_llm_h))

    # 12. Construcció de línies estructurades (MATERIALS + MÀ D'OBRA amb operari i hores apreses)
    linies: List[Dict[str, Any]] = []
    total_calculat = 0.0
    te_preus_reals = True

    for cand in ordered_articles:
        art = cand["article"]
        qt = float(cand["quantitat"] or 1.0)
        pvp_raw = art.get("preu_venda")
        pvp = float(pvp_raw) if (pot_veure_preus and pvp_raw is not None and float(pvp_raw) > 0) else None
        sub = round(qt * pvp, 2) if pvp is not None else None
        if sub is None:
            te_preus_reals = False
        else:
            total_calculat += sub
        linies.append(
            {
                "article_id": str(art["id"]) if art.get("id") else None,
                "seccio": "Materials i subministraments",
                "tipus_linia": "MATERIAL",
                "concepte": str(art.get("nom") or art.get("referencia_inventari") or "Material"),
                "detall": (
                    f"Basat en pressupostos anteriors similars · Estoc: {art.get('estoc_disponible')}"
                    if cand["origen"] == "aprenentatge_historic" and art.get("estoc_disponible") is not None
                    else None
                ),
                "quantitat": qt,
                "preu_unitari": pvp,
                "total": sub,
            }
        )

    # Afegir línia de Mà d'obra només si hi ha operari real o hores apreses d'històric real
    if hores_proposades is not None and (operari_proposat is not None or origen_hores != "estimacio_inicial_hitl"):
        preu_h: Optional[float] = None
        if pot_veure_preus:
            if operari_proposat and operari_proposat.get("cost_hora_eur") is not None:
                preu_h = float(operari_proposat["cost_hora_eur"])
            elif barema_cfg.get("preu_hora_normal_eur") and float(barema_cfg["preu_hora_normal_eur"]) > 0:
                preu_h = float(barema_cfg["preu_hora_normal_eur"])
        sub_mo = round(hores_proposades * preu_h, 2) if preu_h is not None else None
        if sub_mo is None:
            te_preus_reals = False
        else:
            total_calculat += sub_mo
        op_nom_lbl = (
            f"Mà d'obra tècnica — {operari_proposat['nom_complet']}"
            + (f" ({operari_proposat['especialitat']})" if operari_proposat.get("especialitat") else "")
            if operari_proposat
            else "Mà d'obra tècnica especialitzada"
        )
        linies.append(
            {
                "operari_id": operari_proposat["id"] if operari_proposat else None,
                "seccio": "Mà d'obra i instal·lació",
                "tipus_linia": "MA_OBRA",
                "concepte": op_nom_lbl[:200],
                "detall": (
                    f"Hores estimades per autoaprenentatge ({len(top_similar_quotes)} pressupostos + {len(top_similar_ots)} OTs tancades similars)"
                    if (top_similar_quotes or top_similar_ots)
                    else "Estimació inicial pendent de validació humana (HITL)"
                ),
                "quantitat": hores_proposades,
                "preu_unitari": preu_h,
                "total": sub_mo,
            }
        )

    if not linies:
        te_preus_reals = False
        linies.append(
            {
                "seccio": "Mà d'obra i instal·lació",
                "tipus_linia": "MA_OBRA",
                "concepte": (titol_clean or prompt_eff)[:120],
                "quantitat": 1,
                "preu_unitari": None,
                "total": None,
            }
        )

    draft_id = str(uuid.uuid4())
    total_estimat = (
        round(total_calculat, 2)
        if (pot_veure_preus and te_preus_reals and total_calculat > 0)
        else None
    )

    aprenentatge_meta: Dict[str, Any] = {
        "pressupostos_similars_comparats": len(top_similar_quotes),
        "ots_tancades_comparades": len(top_similar_ots),
        "origen_hores": origen_hores,
        "hores_proposades": hores_proposades,
        "domini_detectat": query_domains[0] if query_domains else None,
        "pressupostos_referencia": pressupostos_similars_resum,
        "skill_pressupostos_activa": bool(skill_pressupostos_body),
    }

    draft_payload: Dict[str, Any] = {
        "titol": titol_clean or f"Esborrany Pressupost Copilot — {prompt_eff[:60]}",
        "resum_tecnic": llm_summary,
        "feines_historiques_similars": len(top_similar_ots),
        "pressupostos_similars": pressupostos_similars_resum,
        "hores_proposades": hores_proposades,
        "operari_proposat": operari_proposat,
        "vehicle_proposat": vehicle_proposat,
        "eines_proposades": eines_proposades,
        "termini_execucio": termini_suggerit,
        "notes_exclusions": notes_exclusions_suggerides,
        "aprenentatge_historic": aprenentatge_meta,
        "linies": linies,
        "total_estimat": total_estimat,
    }

    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=empresa_id,
        categoria="pressupostos",
        item_id=f"draft_{draft_id}",
        dades={
            "id": draft_id,
            "client_id": str(client_id) if client_id else None,
            "finca_id": str(finca_id) if finca_id else None,
            "adreca_obra": adreca_obra,
            "estat": "PENDENT_AUDITORIA",
            "origen": "COPILOT_IA",
            "titol": titol_clean,
            "descripcio": desc_clean,
            "prompt": prompt_eff,
            "draft": draft_payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    return {
        "id": draft_id,
        "status": "PENDENT_AUDITORIA",
        "estat": "PENDENT_AUDITORIA",
        "draft": draft_payload,
        "missatge": (
            f"Proposta HITL generada ({len(linies)} partides"
            + (f", {len(eines_proposades)} eines" if eines_proposades else "")
            + (f", vehicle lliure {vehicle_proposat['matricula']}" if vehicle_proposat and vehicle_proposat.get("matricula") else "")
            + (f", {hores_proposades:g} h · {operari_proposat['nom_complet']}" if operari_proposat and hores_proposades else "")
            + "). Revisa i ajusta abans de desar."
        ),
    }
