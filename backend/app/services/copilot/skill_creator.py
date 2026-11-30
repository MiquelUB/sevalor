"""Meta-skill `skill_creator` (Fase 5 — Auto-Autoria HITL sobre disc sobirà).

Principis inamovibles:
- **Zero-Storage Hetzner:** Cap esborrany ni historial es desa a PostgreSQL ni a Redis.
- **Human-in-the-Loop (HITL) estricte:** Aquest mòdul MAI escriu cap fitxer al disc dur
  del client. Només sintetitza i sanititza un esborrany Pydantic (`SkillDraftResult`) que
  la Direcció (BOSS/ADMIN) revisa i publica explícitament via `PUT /skills/{skill_id}`.
- **Execució declarativa:** Purga automàticament tota eina que no figuri al catàleg tancat
  `TOOL_REGISTRY`, rebutja rutes d'assets amb traversal o extensions executables i normalitza
  l'identificador a un slug segur (`^[a-z0-9][a-z0-9_-]{1,63}$`).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
import uuid
from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.copilot.schemas import (
    VALID_ROLES,
    SkillFrontmatter,
    SkillType,
    is_valid_skill_id,
    normalize_safe_asset_path,
)
from app.services.copilot.sovereign_loader import load_harness_optional
from app.services.copilot.tools_registry import TOOL_REGISTRY
from app.services.llm_utils import apply_qwen3_no_think, sanitize_llm_text, strip_think
from app.services.vault_tunnel import (
    VaultTunnelRemoteError,
    empresa_target_key,
    vault_tunnel_broker,
)

logger = logging.getLogger("sevalor.copilot.skill_creator")

_SKILL_CREATOR_SYSTEM_PROMPT = """Ets l'arquitecte de Skills declaratives de Sevalor Suite.
La teva única tasca és destil·lar una conversa o una instrucció de Direcció en una nova Skill Markdown/YAML reutilitzable.

REGLES ESTRICTES:
1. Genera una skill centrada en ofici, criteris de negoci, exemples reals (few-shot) i errors a evitar (evita receptes rígides pas a pas).
2. `id` ha de ser un slug curt en minúscules (`a-z`, `0-9`, `_` o `-`), ex: `manteniment_bombes_reg`.
3. `tipus`: usa `"operativa"` només si la skill necessita consultar o accionar dades amb eines del catàleg oficial proporcionat; usa `"context"` (amb `tools: []`) si són definicions, glossari, criteris de qualitat o normativa.
4. `tools`: NOMÉS pots triar noms exactes del catàleg d'eines autoritzades proporcionat. Mai inventis eines.
5. `allowed_roles`: tria entre BOSS, ADMIN, ENGINYER, SECRETARIA, OPERARI, CAP_DE_COLLA, CAP_DE_MAGATZEM. Si inclou dades econòmiques o marges, restringeix a `["BOSS", "ADMIN"]`.
6. `assets`: deixa buit `[]` llevat que sigui imprescindible una plantilla dins `exemples/` o `plantilles/`.
7. Respon EXCLUSIVAMENT amb un objecte JSON vàlid que compleixi l'esquema indicat, en català."""


class SkillDraftPayload(BaseModel):
    """Esborrany validat i sanititzat d'una Skill (mai persistit automàticament)."""

    id: str
    tipus: str = "operativa"
    allowed_roles: List[str] = Field(
        default_factory=lambda: ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"]
    )
    trigger: str
    anti_trigger: str = ""
    tools: List[str] = Field(default_factory=list)
    assets: List[str] = Field(default_factory=list)
    requires_body_before_call: bool = False
    enabled: bool = True
    body: str = ""


class SkillDraftResult(BaseModel):
    """Resposta completa del meta-skill `skill_creator` (HITL: `persisted=False` sempre)."""

    draft: SkillDraftPayload
    warnings: List[str] = Field(default_factory=list)
    persisted: bool = False
    model_used: str = ""


def _slugify_skill_id(raw: str) -> str:
    """Converteix qualsevol cadena en un slug segur compatible amb `SKILL_ID_RE`."""
    norm = unicodedata.normalize("NFKD", str(raw or ""))
    ascii_only = "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()
    # Eliminar segments de traversal explícits abans de netejar
    ascii_only = ascii_only.replace("..", " ")
    slug = re.sub(r"[^a-z0-9_-]+", "_", ascii_only).strip("_-")
    slug = re.sub(r"_{2,}", "_", slug)[:60]
    if len(slug) < 2 or not is_valid_skill_id(slug):
        return f"skill_{uuid.uuid4().hex[:6]}"
    return slug


def _build_draft_json_schema() -> Dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string"},
            "tipus": {"type": "string", "enum": ["operativa", "context"]},
            "allowed_roles": {"type": "array", "items": {"type": "string"}},
            "trigger": {"type": "string"},
            "anti_trigger": {"type": "string"},
            "tools": {"type": "array", "items": {"type": "string"}},
            "assets": {"type": "array", "items": {"type": "string"}},
            "requires_body_before_call": {"type": "boolean"},
            "body": {"type": "string"},
        },
        "required": ["id", "tipus", "allowed_roles", "trigger", "anti_trigger", "tools", "body"],
    }


def _extract_json_dict(raw_text: str) -> Optional[Dict[str, Any]]:
    cleaned = strip_think(raw_text or "")
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", cleaned)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


def sanitize_llm_skill_draft(raw: Dict[str, Any]) -> tuple[SkillDraftPayload, List[str]]:
    """Valida i purga determinísticament un diccionari generat per un LLM contra les regles Zero-Trust."""
    warnings: List[str] = []

    raw_id = str(raw.get("id") or "").strip()
    safe_id = raw_id if (len(raw_id) >= 2 and is_valid_skill_id(raw_id)) else _slugify_skill_id(raw_id)
    if safe_id != raw_id:
        warnings.append(
            f"Identificador de skill sanititzat automàticament ('{raw_id}' -> '{safe_id}')."
        )

    tipus_raw = str(raw.get("tipus") or "operativa").strip().lower()
    tipus_clean: SkillType = "context" if tipus_raw == "context" else "operativa"

    # Purga estricta de tools contra el catàleg tancat `TOOL_REGISTRY`
    raw_tools_val = raw.get("tools")
    raw_tools: List[Any] = raw_tools_val if isinstance(raw_tools_val, list) else []
    clean_tools: List[str] = []
    if tipus_clean == "context":
        if raw_tools:
            warnings.append("Les skills de tipus 'context' no admeten eines; array `tools` buidat.")
    else:
        for t in raw_tools:
            tname = str(t or "").strip()
            if not tname:
                continue
            if tname not in TOOL_REGISTRY:
                warnings.append(f"Eina inexistent descartada del catàleg tancat: '{tname}'.")
                continue
            if tname not in clean_tools:
                clean_tools.append(tname)

    # Purga estricta d'assets (només `exemples/` o `plantilles/`, zero traversal, zero executables)
    raw_assets_val = raw.get("assets")
    raw_assets: List[Any] = raw_assets_val if isinstance(raw_assets_val, list) else []
    clean_assets: List[str] = []
    for a in raw_assets:
        astr = str(a or "").strip()
        if not astr:
            continue
        norm_a = normalize_safe_asset_path(astr)
        if norm_a is None:
            warnings.append(f"Ruta d'asset no permesa descartada: '{astr}'.")
            continue
        if norm_a not in clean_assets:
            clean_assets.append(norm_a)

    # Rols vàlids (i si inclou alguna eina BOSS-only, restringir a BOSS/ADMIN)
    raw_roles_val = raw.get("allowed_roles")
    raw_roles: List[Any] = raw_roles_val if isinstance(raw_roles_val, list) else []
    clean_roles = [
        str(r).strip().upper()
        for r in raw_roles
        if str(r).strip().upper() in VALID_ROLES
    ]
    if not clean_roles:
        clean_roles = ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"]

    boss_only_selected = [
        t for t in clean_tools if TOOL_REGISTRY[t].allowed_roles <= {"BOSS", "ADMIN", "SUPERADMIN"}
    ]
    if boss_only_selected:
        filtered_boss = [r for r in clean_roles if r in ("BOSS", "ADMIN")] or ["BOSS", "ADMIN"]
        if filtered_boss != clean_roles:
            warnings.append(
                "Skill restringida automàticament a BOSS/ADMIN perquè usa eines financeres sensibles."
            )
            clean_roles = filtered_boss

    trigger_clean = sanitize_llm_text(str(raw.get("trigger") or "").strip(), max_length=400)
    if len(trigger_clean) < 3:
        trigger_clean = f"Consultes i gestió operativa de {safe_id.replace('_', ' ')}."
        warnings.append("Trigger completat automàticament per manca de descripció suficient.")

    anti_trigger_clean = sanitize_llm_text(str(raw.get("anti_trigger") or "").strip(), max_length=400)
    body_clean = sanitize_llm_text(str(raw.get("body") or "").strip(), max_length=8000)
    if not body_clean:
        body_clean = (
            "# Regles de negoci\n- Basa't exclusivament en dades verificades del disc sobirà.\n\n"
            "# Errors a evitar\n- No inventis xifres ni executis accions sense confirmació humana."
        )

    # Validació final contra el model oficial `SkillFrontmatter`
    fm = SkillFrontmatter(
        id=safe_id,
        tipus=tipus_clean,
        allowed_roles=clean_roles,
        trigger=trigger_clean,
        anti_trigger=anti_trigger_clean,
        tools=clean_tools,
        assets=clean_assets,
        requires_body_before_call=bool(raw.get("requires_body_before_call", False)),
        enabled=True,
    )

    draft = SkillDraftPayload(
        id=fm.id,
        tipus=fm.tipus,
        allowed_roles=list(fm.allowed_roles),
        trigger=fm.trigger,
        anti_trigger=fm.anti_trigger,
        tools=list(fm.tools),
        assets=list(fm.assets),
        requires_body_before_call=fm.requires_body_before_call,
        enabled=True,
        body=body_clean,
    )
    return draft, warnings


async def _resolve_creator_model(empresa_id: uuid.UUID, target_key: str) -> str:
    harness = await load_harness_optional(empresa_id)
    configured = (harness.effective_chat_model if harness else "").strip()
    if configured:
        return configured
    try:
        st = await vault_tunnel_broker.get_status(target_key)
        health = st.get("health") if isinstance(st, dict) else {}
        models = health.get("models") if isinstance(health, dict) else []
        if isinstance(models, list) and models:
            chat_models = [str(m) for m in models if "embed" not in str(m).lower()]
            text_only = [
                m for m in chat_models if "-vl-" not in m.lower() and "vision" not in m.lower()
            ]
            pref = str(getattr(settings, "LM_STUDIO_MODEL", "qwen3-4b") or "").strip()
            if text_only:
                for m in text_only:
                    if m.lower() == pref.lower():
                        return m
                return text_only[0]
            if chat_models:
                return chat_models[0]
    except Exception:
        pass
    return str(getattr(settings, "LM_STUDIO_MODEL", "qwen3-4b") or "qwen3-4b")


async def propose_skill_from_conversation(
    empresa_id: uuid.UUID,
    *,
    instruction: str = "",
    conversation: Optional[Sequence[Dict[str, Any]]] = None,
    existing_skill_ids: Optional[Sequence[str]] = None,
    timeout_s: float = 22.0,
) -> SkillDraftResult:
    """Proposa un esborrany de Skill declarativa a partir de la conversa o instrucció (MAI persisteix a disc)."""
    target_key = empresa_target_key(empresa_id)
    model_name = await _resolve_creator_model(empresa_id, target_key)

    catalog_lines = [
        f"- {spec.name} (domini={spec.subagent_id}, rols={','.join(sorted(spec.allowed_roles))}): {spec.description}"
        for spec in sorted(TOOL_REGISTRY.values(), key=lambda s: (s.subagent_id, s.name))
    ]

    conv_lines: List[str] = []
    for turn in (conversation or [])[-12:]:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("role") or turn.get("sender") or "user").strip().lower()
        text = sanitize_llm_text(str(turn.get("content") or turn.get("text") or ""), max_length=600)
        if text:
            conv_lines.append(f"[{role}] {text}")

    clean_instr = sanitize_llm_text(instruction or "", max_length=1200)
    if not clean_instr and not conv_lines:
        raise ValueError("Cal indicar una instrucció o una conversa per proposar una nova Skill.")

    user_parts: List[str] = []
    if clean_instr:
        user_parts.append(f"INSTRUCCIÓ DE DIRECCIÓ:\n{clean_instr}")
    if conv_lines:
        user_parts.append("CONVERSA DE REFERÈNCIA:\n" + "\n".join(conv_lines))
    if existing_skill_ids:
        user_parts.append(
            "SKILLS EXISTENTS (evita duplicar-ne l'ID si és una skill nova): "
            + ", ".join(sorted(set(existing_skill_ids)))
        )
    user_parts.append("CATÀLEG TANCAT D'EINES AUTORITZADES:\n" + "\n".join(catalog_lines))

    payload: Dict[str, Any] = {
        "model": model_name,
        "messages": apply_qwen3_no_think(
            model_name,
            [
                {"role": "system", "content": _SKILL_CREATOR_SYSTEM_PROMPT},
                {"role": "user", "content": "\n\n".join(user_parts)},
            ],
        ),
        "temperature": 0.15,
        "max_tokens": 900,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "sevalor_skill_draft",
                "strict": True,
                "schema": _build_draft_json_schema(),
            },
        },
    }

    try:
        resp = await vault_tunnel_broker.call_llm_chat(target_key, payload, timeout=timeout_s)
    except VaultTunnelRemoteError as exc:
        if exc.code == "LLM_OFFLINE":
            raise
        payload["response_format"] = {"type": "json_object"}
        resp = await vault_tunnel_broker.call_llm_chat(target_key, payload, timeout=timeout_s)

    raw_content = ""
    choices = resp.get("choices") if isinstance(resp, dict) else None
    if isinstance(choices, list) and choices:
        msg = choices[0].get("message") if isinstance(choices[0], dict) else {}
        if isinstance(msg, dict):
            raw_content = str(msg.get("content") or "")

    parsed = _extract_json_dict(raw_content)
    if parsed is None:
        # Degradació segura determinista si el model no ha retornat JSON estructurat
        fallback_seed = clean_instr or (conv_lines[-1] if conv_lines else "nova_skill")
        parsed = {
            "id": _slugify_skill_id(fallback_seed[:36]),
            "tipus": "context",
            "allowed_roles": ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
            "trigger": fallback_seed[:220],
            "anti_trigger": "NO usar fora de l'àmbit indicat per Direcció.",
            "tools": [],
            "assets": [],
            "body": (
                f"# Context i criteris d'ofici\n{fallback_seed}\n\n"
                "# Errors a evitar\n- No inventis dades ni xifres."
            ),
        }
        draft, warns = sanitize_llm_skill_draft(parsed)
        warns.insert(
            0,
            "El model local no ha retornat JSON estructurat; s'ha generat un esborrany base editable.",
        )
        return SkillDraftResult(draft=draft, warnings=warns, persisted=False, model_used=model_name)

    draft, warns = sanitize_llm_skill_draft(parsed)
    return SkillDraftResult(draft=draft, warnings=warns, persisted=False, model_used=model_name)
