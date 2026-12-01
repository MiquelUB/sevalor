"""Carregador Sobirà Zero-Storage per a `Copilot.md` i `09_copilot_ia/skills/*/SKILL.md` (Copilot v4.0).

Garanties:
- ZERO PostgreSQL i ZERO Redis per a prompts, skills, plantilles o converses.
- Lectura en trànsit via túnel WSS (`SovereignStorageGateway`) en 1 sola crida d'índex
  i 1 sola crida de cossos; tota la informació del tenant viu només dins la petició.
- Filtratge RBAC estricte per `allowed_roles` abans d'exposar l'índex al LLM.
- Compatibilitat de transició (només lectura en memòria) amb `copilot_profile.json` v2
  si l'empresa encara no ha migrat al nou format `Copilot.md` + `skills/`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.copilot.schemas import (
    CopilotHarnessConfig,
    HardwareProfile,
    SkillFrontmatter,
    is_valid_skill_id,
    normalize_safe_asset_path,
    parse_harness_markdown,
    parse_markdown_frontmatter,
    parse_skill_frontmatter_safe,
    strip_html_markers,
)
from app.services.copilot.tools_registry import (
    SUBAGENT_ID_TO_SKILL_ID,
    TOOL_REGISTRY,
    get_specs_for_subagent,
)
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import VaultTunnelError, empresa_target_key, vault_tunnel_broker

logger = logging.getLogger("sevalor.copilot.sovereign_loader")


class CopilotNotConfiguredError(Exception):
    """Llançada quan l'empresa no té `Copilot.md` (ni perfil llegat) al seu disc sobirà."""


@dataclass
class LoadedCopilotContext:
    """Context declaratiu en trànsit d'una única petició del Copilot (es descarta al final)."""

    empresa_id: uuid.UUID
    harness: CopilotHarnessConfig
    skills_index: List[SkillFrontmatter] = field(default_factory=list)
    source: Literal["v4_markdown", "legacy_json_fallback"] = "v4_markdown"
    legacy_bodies: Dict[str, str] = field(default_factory=dict)

    @property
    def skills_by_id(self) -> Dict[str, SkillFrontmatter]:
        return {s.id: s for s in self.skills_index}

    def all_allowed_tool_names(self) -> List[str]:
        seen: set[str] = set()
        out: List[str] = []
        for s in self.skills_index:
            for t in s.tools:
                if t not in seen:
                    seen.add(t)
                    out.append(t)
        return out


# Triggers per defecte per a la conversió en memòria (només lectura) des d'un `copilot_profile.json` v2
_LEGACY_DOMAIN_META: Dict[str, Dict[str, Any]] = {
    "subagent_planificacio_equip": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA"],
        "trigger": "Ordres de treball, agenda, operaris disponibles, fitxatges, hores i incidències obertes.",
        "anti_trigger": "NO usar per a marges financers ni estoc de magatzem sense OT.",
    },
    "subagent_logistica_estoc": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA"],
        "trigger": "Estoc real, materials sota mínims, moviments de magatzem, eines, albarans i proveïdors.",
        "anti_trigger": "NO usar per a facturació a clients ni ITV de vehicles.",
    },
    "subagent_flota_despatx": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA"],
        "trigger": "Vehicles, matrícules, ITV, assegurances, manteniments, consum combustible i proximitat GPS.",
        "anti_trigger": "NO usar per a estoc de magatzem ni facturació.",
    },
    "subagent_auditoria_marge": {
        "allowed_roles": ["BOSS", "ADMIN"],
        "trigger": "Imports pendents de facturar, reconciliació post-obra, desviacions i fuites de marge.",
        "anti_trigger": "Restringit exclusivament a Direcció (BOSS/ADMIN).",
    },
    "subagent_peritatge_camp": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "OPERARI", "CAP_DE_COLLA"],
        "trigger": "Garanties d'equips/finques, defectes tècnics i redacció de memoràndums pericials HITL.",
        "anti_trigger": "NO usar per a consultes d'agenda o flota.",
    },
    "subagent_general_rag": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
        "trigger": "Clients, fitxa de client, historial 360, finques, pressupostos pendents, custòdia d'eines, protocols interns i manuals.",
        "anti_trigger": "NO usar quan existeixi una skill operativa específica més precisa.",
    },
    "subagent_ocr_vision": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
        "trigger": "Extracció OCR de línies d'albarà, tiquets de carburant, fitxes tècniques i CSV de clients.",
        "anti_trigger": "NO usar per a xat operatiu general sense documents.",
    },
    "subagent_client_telegram": {
        "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
        "trigger": "Notificacions d'arribada al client, pressupostos interactius i canal Telegram.",
        "anti_trigger": "NO usar per a operacions internes de magatzem o flota.",
    },
}


def _filter_tools_by_role(tool_names: Sequence[str], caller_role: Optional[str]) -> List[str]:
    """2a barrera RBAC: intersecta les eines declarades al YAML amb `TOOL_REGISTRY[t].allowed_roles`."""
    role_up = (caller_role or "").strip().upper()
    out: List[str] = []
    for t in tool_names:
        spec = TOOL_REGISTRY.get(t)
        if spec is None:
            continue
        if role_up and role_up != "SUPERADMIN" and role_up not in spec.allowed_roles:
            continue
        if t not in out:
            out.append(t)
    return out


async def _load_legacy_profile_in_memory(
    empresa_id: uuid.UUID,
    caller_role: Optional[str],
    db: Optional[AsyncSession] = None,
) -> Optional[LoadedCopilotContext]:
    """Llegeix en memòria `copilot_profile.json` o `system_prompt.txt` llegats (zero escriptura a Hetzner)."""
    target_key = empresa_target_key(empresa_id)
    doc: Optional[Dict[str, Any]] = None
    try:
        items = await vault_tunnel_broker.json_get_list(
            target_key, "09_copilot_ia/prompt_sistema", timeout=8.0
        )
        for item in items:
            if isinstance(item, dict) and str(item.get("id") or "") == "copilot_profile":
                doc = item
                break
        if doc is None and items and isinstance(items[0], dict):
            doc = items[0]
    except VaultTunnelError:
        raise
    except Exception as exc:
        logger.warning("Error llegint copilot_profile.json llegat (empresa=%s): %s", empresa_id, exc)

    if doc is None:
        # Provar `system_prompt.txt` llegat
        try:
            raw_txt_bytes, _ = await vault_tunnel_broker.file_get(
                target_key, "09_copilot_ia/prompt_sistema/system_prompt.txt", timeout=8.0
            )
            txt = raw_txt_bytes.decode("utf-8", errors="replace").strip()
            if not txt:
                return None
            doc = {"system_prompt": txt}
        except VaultTunnelError as exc:
            if exc.status_code == 404 or exc.code == "NOT_FOUND":
                return None
            raise

    sys_prompt = str(doc.get("system_prompt") or "").strip()
    if not sys_prompt:
        return None

    rag_prompt = str(doc.get("rag_prompt") or "").strip()
    idiosincrasia = doc.get("idiosincrasia") if isinstance(doc.get("idiosincrasia"), dict) else {}
    contrast_rules = doc.get("contrast_rules") if isinstance(doc.get("contrast_rules"), list) else []

    body_parts: List[str] = [sys_prompt]
    if rag_prompt:
        body_parts.append(f"## Instruccions RAG\n{rag_prompt}")
    if contrast_rules:
        rules_md = "\n".join(f"- {str(r).strip()}" for r in contrast_rules if str(r or "").strip())
        if rules_md:
            body_parts.append(f"## Regles de contrast\n{rules_md}")
    if idiosincrasia:
        idio_lines = [
            f"- **{k}**: {str(v).strip()}"
            for k, v in idiosincrasia.items()
            if str(v or "").strip()
        ]
        if idio_lines:
            body_parts.append("## Idiosincràsia de l'empresa\n" + "\n".join(idio_lines))

    hw: HardwareProfile = (
        "16GB" if str(doc.get("hardware_profile") or "").strip().upper() == "16GB" else "32GB"
    )
    harness = CopilotHarnessConfig(
        llm_chat_model=str(doc.get("llm_chat_model") or doc.get("llm_model") or "").strip(),
        llm_vision_model=str(doc.get("llm_vision_model") or "").strip(),
        hardware_profile=hw,
        timeout_budget_s=doc.get("timeout_budget_s", 32.0 if hw == "16GB" else 24.0),
        router_timeout_s=doc.get("router_timeout_s", 12.0 if hw == "16GB" else 8.0),
        synthesis_max_tokens=doc.get("synthesis_max_tokens", 700),
        body="\n\n".join(body_parts),
    )

    raw_sub = doc.get("subagents")
    subagents_cfg: Dict[str, Any] = raw_sub if isinstance(raw_sub, dict) else {}
    raw_sp = doc.get("subagent_prompts")
    sub_prompts_cfg: Dict[str, Any] = raw_sp if isinstance(raw_sp, dict) else {}

    skills_index: List[SkillFrontmatter] = []
    legacy_bodies: Dict[str, str] = {}
    for sub_id, meta_def in _LEGACY_DOMAIN_META.items():
        skill_id = SUBAGENT_ID_TO_SKILL_ID.get(sub_id, sub_id)
        scfg = subagents_cfg.get(sub_id)
        enabled = bool(scfg.get("enabled", True)) if isinstance(scfg, dict) else True
        if not enabled:
            continue
        domain_tools = [s.name for s in get_specs_for_subagent(sub_id, caller_role=caller_role)]
        fm = SkillFrontmatter(
            id=skill_id,
            tipus="operativa",
            allowed_roles=list(meta_def["allowed_roles"]),
            trigger=str(meta_def["trigger"]),
            anti_trigger=str(meta_def["anti_trigger"]),
            tools=domain_tools,
            enabled=True,
        )
        if not fm.is_allowed_for_role(caller_role):
            continue
        skills_index.append(fm)
        p_txt = ""
        if isinstance(scfg, dict) and isinstance(scfg.get("prompt"), str):
            p_txt = scfg["prompt"].strip()
        elif isinstance(sub_prompts_cfg.get(sub_id), str):
            p_txt = sub_prompts_cfg[sub_id].strip()
        if p_txt:
            legacy_bodies[skill_id] = p_txt

    _ = db
    return LoadedCopilotContext(
        empresa_id=empresa_id,
        harness=harness,
        skills_index=skills_index,
        source="legacy_json_fallback",
        legacy_bodies=legacy_bodies,
    )


async def load_copilot_index(
    empresa_id: uuid.UUID,
    caller_role: Optional[str],
    *,
    db: Optional[AsyncSession] = None,
    timeout: float = 10.0,
) -> LoadedCopilotContext:
    """Recupera en 1 sola crida WSS `Copilot.md` + índex YAML de skills filtrat pel rol del JWT."""
    idx_resp = await SovereignStorageGateway.llegir_copilot_index(empresa_id, timeout=timeout)
    harness_md = idx_resp.get("harness_md")
    raw_skills = idx_resp.get("skills_index") or []
    has_legacy = bool(idx_resp.get("has_legacy_profile", False))

    if not isinstance(harness_md, str) or not harness_md.strip():
        if has_legacy:
            legacy_ctx = await _load_legacy_profile_in_memory(empresa_id, caller_role, db=db)
            if legacy_ctx is not None:
                return legacy_ctx
        raise CopilotNotConfiguredError(
            "COPILOT_NOT_CONFIGURED: Falta 09_copilot_ia/prompt_sistema/Copilot.md al disc sobirà."
        )

    harness = parse_harness_markdown(harness_md)
    if not harness.body.strip():
        raise CopilotNotConfiguredError(
            "COPILOT_NOT_CONFIGURED: Copilot.md existeix però el cos d'instruccions és buit."
        )

    allowed_tool_names = frozenset(TOOL_REGISTRY.keys())
    skills_index: List[SkillFrontmatter] = []
    if isinstance(raw_skills, list):
        for entry in raw_skills:
            if not isinstance(entry, dict):
                continue
            sid = str(entry.get("id") or "").strip()
            fm_raw = str(entry.get("frontmatter_raw") or "")
            fm = parse_skill_frontmatter_safe(
                sid, fm_raw, allowed_tool_names=allowed_tool_names
            )
            if fm is None:
                continue
            # 1a barrera RBAC: ocultar skills no autoritzades per al rol del JWT
            if not fm.is_allowed_for_role(caller_role):
                continue
            # 2a barrera RBAC: intersectar tools declarades amb `TOOL_REGISTRY[t].allowed_roles`
            if fm.tipus == "operativa":
                fm = fm.model_copy(update={"tools": _filter_tools_by_role(fm.tools, caller_role)})
            skills_index.append(fm)

    return LoadedCopilotContext(
        empresa_id=empresa_id,
        harness=harness,
        skills_index=skills_index,
        source="v4_markdown",
    )


async def load_skills_bodies(
    empresa_id: uuid.UUID,
    skill_ids: Sequence[str],
    ctx: LoadedCopilotContext,
    *,
    timeout: float = 10.0,
) -> Dict[str, str]:
    """Llegeix en 1 sola crida WSS els cossos Markdown de les skills autoritzades a `ctx`."""
    allowed_map = ctx.skills_by_id
    valid_ids = [
        sid for sid in dict.fromkeys(skill_ids) if is_valid_skill_id(sid) and sid in allowed_map
    ]
    if not valid_ids:
        return {}

    if ctx.source == "legacy_json_fallback":
        return {sid: ctx.legacy_bodies[sid] for sid in valid_ids if sid in ctx.legacy_bodies}

    raw_map = await SovereignStorageGateway.llegir_copilot_skills(
        empresa_id, valid_ids, timeout=timeout
    )
    bodies: Dict[str, str] = {}
    for sid in valid_ids:
        raw_md = raw_map.get(sid)
        if not raw_md:
            continue
        try:
            _meta, body = parse_markdown_frontmatter(raw_md)
        except ValueError:
            body = raw_md.strip()
        body = strip_html_markers(body)
        if body:
            bodies[sid] = body
    return bodies


async def load_skill_asset_safe(
    empresa_id: uuid.UUID,
    skill_id: str,
    asset_path: str,
    ctx: LoadedCopilotContext,
    *,
    timeout: float = 10.0,
) -> Optional[str]:
    """Llegeix un asset només si la skill és autoritzada i l'asset consta declarat al frontmatter."""
    fm = ctx.skills_by_id.get(skill_id)
    if fm is None:
        return None
    norm = normalize_safe_asset_path(asset_path)
    if norm is None or norm not in fm.assets:
        logger.warning(
            "Asset '%s' denegat per a skill '%s' (no declarat al frontmatter o ruta invàlida).",
            asset_path,
            skill_id,
        )
        return None
    if ctx.source == "legacy_json_fallback":
        return None
    return await SovereignStorageGateway.llegir_copilot_asset(
        empresa_id, skill_id, norm, timeout=timeout
    )


async def load_harness_optional(
    empresa_id: uuid.UUID,
    *,
    timeout: float = 5.0,
) -> Optional[CopilotHarnessConfig]:
    """Llegeix únicament `Copilot.md` (o fallback llegat) per resoldre models de xat/OCR."""
    try:
        ctx = await load_copilot_index(empresa_id, caller_role="BOSS", timeout=timeout)
        return ctx.harness
    except (CopilotNotConfiguredError, VaultTunnelError):
        return None
    except Exception as exc:
        logger.warning("No s'ha pogut llegir Copilot.md per empresa=%s: %s", empresa_id, exc)
        return None
