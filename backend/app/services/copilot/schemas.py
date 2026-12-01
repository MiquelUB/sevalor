"""Esquemes Pydantic i parsejador segur YAML per a `Copilot.md` i `Skills/*/SKILL.md` (Copilot v4.0).

Principis de seguretat (security-and-hardening):
- Parseig exclusivament amb `yaml.safe_load` (prohibit `yaml.load`).
- Validació estricta d'identificadors (`^[a-z0-9][a-z0-9_-]{0,63}$`), rutes d'assets
  acotades a `exemples/` o `plantilles/` i extensions textuals (zero codi executable).
- Degradació segura: una skill malformada s'omet amb avís al log sense trencar el Copilot.
- Purga automàtica de qualsevol tool no existent al catàleg tancat del `codi_master`.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import AbstractSet, Any, Dict, List, Literal, Optional, Tuple

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger("sevalor.copilot.schemas")

HardwareProfile = Literal["32GB", "16GB"]
SkillType = Literal["operativa", "context"]

SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")
_HTML_MARKER_COMMENT_RE = re.compile(r"<!--.*?-->\n?", re.S)
ALLOWED_ASSET_ROOTS = ("exemples", "plantilles")
ALLOWED_ASSET_EXTS = frozenset({".md", ".txt", ".yaml", ".yml", ".json", ".csv"})
FORBIDDEN_EXEC_EXTS = frozenset(
    {".py", ".sh", ".bash", ".js", ".ts", ".exe", ".bat", ".ps1", ".rb", ".pl", ".php", ".so", ".dll"}
)
VALID_ROLES = frozenset(
    {"BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "COMPTABILITAT", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"}
)

DEFAULT_HARDWARE_PROFILE: HardwareProfile = "32GB"
DEFAULT_SYNTHESIS_MAX_TOKENS: int = 700
DEFAULT_ROUTER_TIMEOUT_32GB: float = 8.0
DEFAULT_ROUTER_TIMEOUT_16GB: float = 12.0
DEFAULT_TIMEOUT_BUDGET_32GB: float = 24.0
DEFAULT_TIMEOUT_BUDGET_16GB: float = 32.0
HARNESS_SCHEMA_VERSION: int = 4


def strip_html_markers(body: str) -> str:
    """Elimina comentaris HTML de demarcació (`<!-- sevalor:base v1 -->`, `<!-- empresa -->`) abans del LLM."""
    return _HTML_MARKER_COMMENT_RE.sub("", body or "").strip()


def is_valid_skill_id(skill_id: str) -> bool:
    """Valida que un identificador de skill no contingui path traversal ni caràcters prohibits."""
    return bool(SKILL_ID_RE.match((skill_id or "").strip()))


def normalize_safe_asset_path(raw_path: str) -> Optional[str]:
    """Normalitza i valida una ruta relativa d'asset dins `exemples/` o `plantilles/`."""
    clean = str(raw_path or "").strip().replace("\\", "/")
    if not clean or "\x00" in clean or clean.startswith("/"):
        return None
    parts = [p for p in clean.split("/") if p]
    if len(parts) < 2 or any(p in (".", "..") for p in parts):
        return None
    if parts[0] not in ALLOWED_ASSET_ROOTS:
        return None
    ext = Path(parts[-1]).suffix.lower()
    if ext not in ALLOWED_ASSET_EXTS:
        return None
    if any(Path(seg).suffix.lower() in FORBIDDEN_EXEC_EXTS for seg in parts):
        return None
    return "/".join(parts)


def parse_markdown_frontmatter(raw_markdown: str) -> Tuple[Dict[str, Any], str]:
    """Separa el frontmatter YAML (`--- ... ---`) del cos Markdown usant `yaml.safe_load`."""
    text = (raw_markdown or "").lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text.strip()
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text.strip()
    fm_raw = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :]).strip()
    try:
        parsed = yaml.safe_load(fm_raw)
    except yaml.YAMLError as exc:
        raise ValueError(f"Frontmatter YAML malformat: {exc}") from exc
    if parsed is None:
        return {}, body
    if not isinstance(parsed, dict):
        raise ValueError("El frontmatter YAML ha de ser un diccionari clau-valor.")
    return {str(k): v for k, v in parsed.items()}, body


def _default_timeout_budget(hw: HardwareProfile) -> float:
    return DEFAULT_TIMEOUT_BUDGET_16GB if hw == "16GB" else DEFAULT_TIMEOUT_BUDGET_32GB


def _default_router_timeout(hw: HardwareProfile) -> float:
    return DEFAULT_ROUTER_TIMEOUT_16GB if hw == "16GB" else DEFAULT_ROUTER_TIMEOUT_32GB


class CopilotHarnessConfig(BaseModel):
    """Configuració declarativa de Capa 2 (`09_copilot_ia/prompt_sistema/Copilot.md`)."""

    model_config = ConfigDict(extra="ignore")

    version: int = HARNESS_SCHEMA_VERSION
    llm_chat_model: str = ""
    llm_vision_model: str = ""
    hardware_profile: HardwareProfile = DEFAULT_HARDWARE_PROFILE
    timeout_budget_s: float = DEFAULT_TIMEOUT_BUDGET_32GB
    router_timeout_s: float = DEFAULT_ROUTER_TIMEOUT_32GB
    synthesis_max_tokens: int = DEFAULT_SYNTHESIS_MAX_TOKENS
    idioma: str = "ca"
    tractament: str = "de tu"
    body: str = ""

    @field_validator("hardware_profile", mode="before")
    @classmethod
    def _norm_hw(cls, v: Any) -> HardwareProfile:
        return "16GB" if str(v or "").strip().upper() == "16GB" else "32GB"

    @field_validator("synthesis_max_tokens", mode="before")
    @classmethod
    def _norm_tokens(cls, v: Any) -> int:
        try:
            n = int(v)
        except (TypeError, ValueError):
            return DEFAULT_SYNTHESIS_MAX_TOKENS
        return max(250, min(n, 1500))

    @field_validator("timeout_budget_s", mode="before")
    @classmethod
    def _norm_budget(cls, v: Any) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return DEFAULT_TIMEOUT_BUDGET_32GB
        return max(12.0, min(f, 60.0))

    @field_validator("router_timeout_s", mode="before")
    @classmethod
    def _norm_router_timeout(cls, v: Any) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return DEFAULT_ROUTER_TIMEOUT_32GB
        return max(4.0, min(f, 30.0))

    @property
    def effective_chat_model(self) -> str:
        return (self.llm_chat_model or "").strip()

    @property
    def effective_vision_model(self) -> str:
        vis = (self.llm_vision_model or "").strip()
        if vis:
            return vis
        chat = (self.llm_chat_model or "").strip()
        if "-vl-" in chat.lower() or "vision" in chat.lower():
            return chat
        return ""


def parse_harness_markdown(raw_markdown: str) -> CopilotHarnessConfig:
    """Parseja `Copilot.md` amb degradació segura si el frontmatter YAML és absent o parcial."""
    try:
        meta, body = parse_markdown_frontmatter(raw_markdown)
    except ValueError as exc:
        logger.warning("Frontmatter YAML invàlid a Copilot.md; s'aplica degradació segura: %s", exc)
        meta = {}
        body = (raw_markdown or "").strip()

    hw: HardwareProfile = "16GB" if str(meta.get("hardware_profile") or "").strip().upper() == "16GB" else "32GB"
    return CopilotHarnessConfig(
        version=int(meta.get("version") or HARNESS_SCHEMA_VERSION),
        llm_chat_model=str(meta.get("llm_chat_model") or meta.get("llm_model") or "").strip(),
        llm_vision_model=str(meta.get("llm_vision_model") or "").strip(),
        hardware_profile=hw,
        timeout_budget_s=meta.get("timeout_budget_s", _default_timeout_budget(hw)),
        router_timeout_s=meta.get("router_timeout_s", _default_router_timeout(hw)),
        synthesis_max_tokens=meta.get("synthesis_max_tokens", DEFAULT_SYNTHESIS_MAX_TOKENS),
        idioma=str(meta.get("idioma") or "ca").strip() or "ca",
        tractament=str(meta.get("tractament") or "de tu").strip() or "de tu",
        body=body,
    )


def render_harness_markdown(harness: CopilotHarnessConfig) -> str:
    """Serialitza `CopilotHarnessConfig` a format Markdown canònic amb frontmatter YAML."""
    fm_dict: Dict[str, Any] = {
        "version": harness.version,
        "hardware_profile": harness.hardware_profile,
        "timeout_budget_s": harness.timeout_budget_s,
        "router_timeout_s": harness.router_timeout_s,
        "synthesis_max_tokens": harness.synthesis_max_tokens,
        "llm_chat_model": harness.llm_chat_model,
        "llm_vision_model": harness.llm_vision_model,
        "idioma": (harness.idioma or "ca").strip() or "ca",
        "tractament": (harness.tractament or "de tu").strip() or "de tu",
    }
    fm_yaml = yaml.safe_dump(fm_dict, sort_keys=False, allow_unicode=True).strip()
    body_clean = (harness.body or "").strip()
    return f"---\n{fm_yaml}\n---\n\n{body_clean}\n"


class SkillFrontmatter(BaseModel):
    """Contracte estricte del frontmatter YAML de `09_copilot_ia/skills/<id>/SKILL.md`."""

    model_config = ConfigDict(extra="ignore")

    id: str
    tipus: SkillType = "operativa"
    allowed_roles: List[str] = Field(
        default_factory=lambda: ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA"]
    )
    trigger: str = Field(..., min_length=3, max_length=600)
    anti_trigger: str = Field(default="", max_length=600)
    tools: List[str] = Field(default_factory=list)
    assets: List[str] = Field(default_factory=list)
    requires_body_before_call: bool = False
    enabled: bool = True

    @field_validator("id", mode="before")
    @classmethod
    def _val_id(cls, v: Any) -> str:
        sid = str(v or "").strip()
        if not is_valid_skill_id(sid):
            raise ValueError(f"Identificador de skill invàlid: {sid!r}")
        return sid

    @field_validator("allowed_roles", mode="before")
    @classmethod
    def _val_roles(cls, v: Any) -> List[str]:
        if v is None:
            return ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA"]
        if not isinstance(v, list):
            raise ValueError("'allowed_roles' ha de ser una llista de rols.")
        clean = []
        for item in v:
            role_up = str(item or "").strip().upper()
            if role_up in VALID_ROLES and role_up not in clean:
                clean.append(role_up)
        return clean or ["BOSS", "ADMIN"]

    @field_validator("tools", mode="before")
    @classmethod
    def _val_tools_list(cls, v: Any) -> List[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("'tools' ha de ser una llista d'identificadors d'eines.")
        return [str(x).strip() for x in v if str(x or "").strip()]

    @field_validator("assets", mode="before")
    @classmethod
    def _val_assets_list(cls, v: Any) -> List[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("'assets' ha de ser una llista de rutes relatives.")
        valid: List[str] = []
        for raw in v:
            norm = normalize_safe_asset_path(str(raw))
            if norm is None:
                logger.warning("Asset rebutjat per seguretat (path traversal o executable): %r", raw)
                continue
            if norm not in valid:
                valid.append(norm)
        return valid

    def is_allowed_for_role(self, role: Optional[str]) -> bool:
        """Verifica si el rol autenticat pel JWT pot veure i carregar aquesta skill."""
        if not self.enabled:
            return False
        role_up = (role or "").strip().upper()
        if not role_up:
            return False
        if role_up == "SUPERADMIN":
            return True
        return role_up in {r.upper() for r in self.allowed_roles}


def parse_skill_frontmatter_safe(
    skill_id_dir: str,
    frontmatter_raw: str,
    *,
    allowed_tool_names: AbstractSet[str],
) -> Optional[SkillFrontmatter]:
    """Valida el frontmatter YAML d'una skill amb degradació segura i purga d'eines no registrades."""
    if not is_valid_skill_id(skill_id_dir):
        logger.warning("Skill ignorada per nom de directori invàlid: %r", skill_id_dir)
        return None
    if not (frontmatter_raw or "").strip():
        logger.warning("Skill '%s' sense frontmatter YAML vàlid; omesa.", skill_id_dir)
        return None
    try:
        raw_dict = yaml.safe_load(frontmatter_raw)
    except yaml.YAMLError as exc:
        logger.warning("Skill '%s' omesa per error de sintaxi YAML: %s", skill_id_dir, exc)
        return None
    if not isinstance(raw_dict, dict):
        logger.warning("Skill '%s' omesa: el frontmatter YAML no és un objecte.", skill_id_dir)
        return None

    data = {str(k): v for k, v in raw_dict.items()}
    # Forçar coherència entre la carpeta física i l'ID declarat
    declared_id = str(data.get("id") or skill_id_dir).strip()
    if declared_id != skill_id_dir:
        logger.warning(
            "Skill '%s' declara id='%s'; es força l'identificador físic de carpeta '%s'.",
            skill_id_dir,
            declared_id,
            skill_id_dir,
        )
        data["id"] = skill_id_dir

    # Purgar qualsevol eina fora del catàleg tancat del `codi_master`
    raw_tools = data.get("tools") or []
    if isinstance(raw_tools, list):
        clean_tools: List[str] = []
        for t in raw_tools:
            t_name = str(t or "").strip()
            if not t_name:
                continue
            if t_name not in allowed_tool_names:
                logger.warning(
                    "Skill '%s' referencia una eina inexistent o no autoritzada '%s'; purgada.",
                    skill_id_dir,
                    t_name,
                )
                continue
            if t_name not in clean_tools:
                clean_tools.append(t_name)
        data["tools"] = clean_tools

    # Les skills de context pur mai poden declarar tools
    if str(data.get("tipus") or "operativa").strip().lower() == "context":
        data["tools"] = []

    try:
        return SkillFrontmatter.model_validate(data)
    except Exception as exc:
        logger.warning("Skill '%s' omesa per error de validació Pydantic: %s", skill_id_dir, exc)
        return None


def render_skill_markdown(meta: SkillFrontmatter, body: str) -> str:
    """Serialitza `SkillFrontmatter` + cos Markdown a fitxer `SKILL.md` canònic."""
    fm_dict: Dict[str, Any] = {
        "id": meta.id,
        "tipus": meta.tipus,
        "allowed_roles": list(meta.allowed_roles),
        "trigger": meta.trigger,
        "anti_trigger": meta.anti_trigger,
        "tools": [] if meta.tipus == "context" else list(meta.tools),
        "assets": list(meta.assets),
        "requires_body_before_call": bool(meta.requires_body_before_call),
        "enabled": bool(meta.enabled),
    }
    fm_yaml = yaml.safe_dump(fm_dict, sort_keys=False, allow_unicode=True).strip()
    body_clean = (body or "").strip()
    return f"---\n{fm_yaml}\n---\n\n{body_clean}\n"
