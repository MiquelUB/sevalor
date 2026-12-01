"""Servei pur de validació i classificació de multicàrrega `.md` per a Copilot v4.

Processa lots de fitxers `.md` (selecció múltiple o carpeta sencera) en memòria
(Zero-Storage a Hetzner) amb validació estricta contra `TOOL_REGISTRY` i
protecció anti path-traversal / binaris / YAML insegur.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import AbstractSet, Any, Dict, List, Optional, Tuple

from app.services.copilot.schemas import (
    CopilotHarnessConfig,
    SkillFrontmatter,
    is_valid_skill_id,
    normalize_safe_asset_path,
    parse_harness_markdown,
    parse_markdown_frontmatter,
    render_skill_markdown,
)

MAX_UPLOAD_FILES = 40
MAX_FILE_BYTES = 32 * 1024
MAX_SKILL_BYTES = 16 * 1024

_INFO_DOC_RE = re.compile(
    r"^(?:ref-0[01]_.*|.*(?:index|checklist|readme).*|master_prompt)\.md$",
    re.IGNORECASE,
)
_HARNESS_NAME_RE = re.compile(
    r"^(?:ref-\d+_)?copilot(?:_[a-z0-9_-]+)?\.md$",
    re.IGNORECASE,
)
_REF_EXAMPLE_RE = re.compile(r"^ref-e\d+_(.+\.md)$", re.IGNORECASE)
_SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._\-]{0,95}\.md$")


@dataclass
class RawUploadedFile:
    """Fitxer pujat en memòria (nom/ruta enviada pel navegador + bytes)."""

    filename: str
    raw_bytes: bytes


@dataclass
class ParsedAssetCandidate:
    """Fitxer `.md` candidat a exemple/plantilla d'una skill."""

    filename: str
    rel_path: str
    content: str
    explicit_skill_id: Optional[str] = None
    explicit_asset_path: Optional[str] = None


@dataclass
class UploadBatchPlan:
    """Resultat determinista de classificar un lot de fitxers `.md` abans d'escriure via WSS."""

    harness: Optional[CopilotHarnessConfig] = None
    harness_filename: Optional[str] = None
    skills: Dict[str, Tuple[SkillFrontmatter, str]] = field(default_factory=dict)
    assets_by_skill: Dict[str, Dict[str, str]] = field(default_factory=dict)
    pending_assets: List[ParsedAssetCandidate] = field(default_factory=list)
    skipped: List[Dict[str, str]] = field(default_factory=list)
    errors: List[Dict[str, str]] = field(default_factory=list)


def _normalize_rel_upload_path(raw_name: str) -> str:
    clean = str(raw_name or "").strip().replace("\\", "/")
    parts = [p for p in clean.split("/") if p and p not in (".", "..")]
    return "/".join(parts)


def _extract_skill_id_from_path(rel_path: str) -> Optional[str]:
    parts = rel_path.split("/")
    for idx, seg in enumerate(parts):
        if seg.lower() == "skills" and idx + 1 < len(parts):
            cand = parts[idx + 1].strip()
            if is_valid_skill_id(cand) and not cand.lower().endswith(".md"):
                return cand
    return None


def _extract_explicit_asset_location(rel_path: str) -> Tuple[Optional[str], Optional[str]]:
    """Detecta rutes del tipus `.../skills/<sid>/(exemples|plantilles)/<fitxer>.md`."""
    parts = rel_path.split("/")
    for idx, seg in enumerate(parts):
        if seg.lower() in ("exemples", "plantilles") and idx + 1 < len(parts):
            root_dir = seg.lower()
            rest = "/".join(parts[idx + 1 :])
            norm_asset = normalize_safe_asset_path(f"{root_dir}/{rest}")
            if not norm_asset:
                return None, None
            sid: Optional[str] = None
            if idx >= 1 and is_valid_skill_id(parts[idx - 1]):
                prev = parts[idx - 1].strip()
                if prev.lower() not in ("skills", "09_copilot_ia", "sevalormante-doc"):
                    sid = prev
            return sid, norm_asset
    return None, None


def _is_harness_candidate(basename: str, meta: Dict[str, Any]) -> bool:
    if _HARNESS_NAME_RE.match(basename):
        return True
    has_harness_keys = any(
        k in meta for k in ("llm_chat_model", "llm_vision_model", "hardware_profile")
    )
    has_skill_keys = "id" in meta and "trigger" in meta
    return has_harness_keys and not has_skill_keys


def classify_markdown_upload_batch(
    files: List[RawUploadedFile],
    *,
    allowed_tool_names: AbstractSet[str],
    existing_skills: Optional[Dict[str, SkillFrontmatter]] = None,
) -> UploadBatchPlan:
    """Valida i classifica un lot de fitxers `.md` en `Copilot.md`, Skills i Assets."""
    plan = UploadBatchPlan()
    existing_map = dict(existing_skills or {})

    for item in files:
        rel_path = _normalize_rel_upload_path(item.filename)
        basename = Path(rel_path).name if rel_path else "fitxer_sense_nom"
        if not rel_path:
            plan.errors.append({"filename": basename, "error": "Nom de fitxer invàlid."})
            continue

        if Path(basename).suffix.lower() != ".md":
            plan.skipped.append(
                {
                    "filename": rel_path,
                    "reason": "Ignorat: només s'accepten fitxers Markdown (.md).",
                }
            )
            continue

        if len(item.raw_bytes) == 0:
            plan.errors.append({"filename": rel_path, "error": "Fitxer buit."})
            continue

        if len(item.raw_bytes) > MAX_FILE_BYTES:
            plan.errors.append(
                {
                    "filename": rel_path,
                    "error": f"Supera el límit màxim de {MAX_FILE_BYTES // 1024} KB.",
                }
            )
            continue

        if b"\x00" in item.raw_bytes:
            plan.errors.append(
                {
                    "filename": rel_path,
                    "error": "Contingut binari rebutjat (només text UTF-8).",
                }
            )
            continue

        try:
            text = item.raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            plan.errors.append(
                {"filename": rel_path, "error": "Codificació invàlida (cal UTF-8)."}
            )
            continue

        if _INFO_DOC_RE.match(basename):
            plan.skipped.append(
                {
                    "filename": rel_path,
                    "reason": "Document informatiu/control (índex, checklist o README): omès.",
                }
            )
            continue

        try:
            meta, body = parse_markdown_frontmatter(text)
        except ValueError as exc:
            plan.errors.append({"filename": rel_path, "error": str(exc)})
            continue

        # 1) Harness Global (`Copilot.md`)
        if _is_harness_candidate(basename, meta):
            harness_cfg = parse_harness_markdown(text)
            if not harness_cfg.body.strip():
                plan.errors.append(
                    {
                        "filename": rel_path,
                        "error": "Copilot.md no té cos d'instruccions Markdown.",
                    }
                )
                continue
            plan.harness = harness_cfg
            plan.harness_filename = rel_path
            continue

        # 2) Skill Declarativa (`SKILL.md` o `REF-S*.md` amb frontmatter `id` + `trigger`)
        path_sid = _extract_skill_id_from_path(rel_path)
        declared_id = str(meta.get("id") or "").strip() if meta else ""
        has_trigger = bool(meta and str(meta.get("trigger") or "").strip())

        if (declared_id or (basename.lower() == "skill.md" and path_sid)) and has_trigger:
            sid = declared_id or (path_sid or "")
            if not is_valid_skill_id(sid):
                plan.errors.append(
                    {
                        "filename": rel_path,
                        "error": f"Identificador de skill invàlid: {sid!r}.",
                    }
                )
                continue

            tipus_clean = (
                "context"
                if str(meta.get("tipus") or "operativa").strip().lower() == "context"
                else "operativa"
            )
            raw_tools = meta.get("tools") or []
            clean_tools: List[str] = []
            if tipus_clean == "operativa" and isinstance(raw_tools, list):
                for t in raw_tools:
                    t_name = str(t or "").strip()
                    if t_name in allowed_tool_names and t_name not in clean_tools:
                        clean_tools.append(t_name)

            try:
                fm_data: Dict[str, Any] = {
                    "id": sid,
                    "tipus": tipus_clean,
                    "allowed_roles": meta.get("allowed_roles"),
                    "trigger": meta.get("trigger"),
                    "anti_trigger": meta.get("anti_trigger", ""),
                    "tools": clean_tools,
                    "assets": meta.get("assets", []),
                    "requires_body_before_call": bool(meta.get("requires_body_before_call", False)),
                    "enabled": bool(meta.get("enabled", True)),
                }
                fm = SkillFrontmatter.model_validate(fm_data)
            except Exception as exc:
                plan.errors.append(
                    {"filename": rel_path, "error": f"Frontmatter YAML invàlid: {exc}"}
                )
                continue

            rendered = render_skill_markdown(fm, body)
            if len(rendered.encode("utf-8")) > MAX_SKILL_BYTES:
                plan.errors.append(
                    {
                        "filename": rel_path,
                        "error": f"La skill '{sid}' supera el límit màxim de {MAX_SKILL_BYTES // 1024} KB.",
                    }
                )
                continue

            plan.skills[sid] = (fm, body.strip())
            continue

        # 3) Asset d'exemple o plantilla (`exemples/` / `plantilles/` o `REF-E*`)
        explicit_sid, explicit_asset = _extract_explicit_asset_location(rel_path)
        plan.pending_assets.append(
            ParsedAssetCandidate(
                filename=basename,
                rel_path=rel_path,
                content=text.strip() + "\n",
                explicit_skill_id=explicit_sid,
                explicit_asset_path=explicit_asset,
            )
        )

    # Segona passada: resoldre candidats a assets contra skills del lot o ja existents al disc
    all_skills_meta: Dict[str, SkillFrontmatter] = dict(existing_map)
    for sid, (fm, _body) in plan.skills.items():
        all_skills_meta[sid] = fm

    for cand in plan.pending_assets:
        target_sid: Optional[str] = cand.explicit_skill_id
        target_asset_path: Optional[str] = cand.explicit_asset_path

        # 3a) Si no venia sota `skills/<sid>/exemples/...`, mirar patró `REF-E01_<sid>_<nom>.md`
        if not target_sid:
            m_ref = _REF_EXAMPLE_RE.match(cand.filename)
            if m_ref:
                remainder = m_ref.group(1)
                for sid in sorted(all_skills_meta.keys(), key=len, reverse=True):
                    prefix = f"{sid}_"
                    if remainder.lower().startswith(prefix.lower()):
                        clean_leaf = remainder[len(prefix) :]
                        if _SAFE_FILENAME_RE.match(clean_leaf):
                            target_sid = sid
                            target_asset_path = normalize_safe_asset_path(
                                f"exemples/{clean_leaf}"
                            )
                            break

        # 3b) Si encara no està assignat, buscar coincidència exacta per nom d'asset declarat a les skills
        if not target_sid:
            leaf_candidates = [cand.filename]
            m_ref = _REF_EXAMPLE_RE.match(cand.filename)
            if m_ref:
                leaf_candidates.append(m_ref.group(1))
            for sid, fm in all_skills_meta.items():
                for decl_asset in fm.assets:
                    decl_leaf = Path(decl_asset).name
                    if any(
                        c.lower() == decl_leaf.lower() or c.lower().endswith("_" + decl_leaf.lower())
                        for c in leaf_candidates
                    ):
                        target_sid = sid
                        target_asset_path = decl_asset
                        break
                if target_sid:
                    break

        if target_sid and target_asset_path and target_sid in all_skills_meta:
            safe_path = normalize_safe_asset_path(target_asset_path)
            if safe_path:
                plan.assets_by_skill.setdefault(target_sid, {})[safe_path] = cand.content
                if target_sid in plan.skills:
                    fm, body = plan.skills[target_sid]
                    if safe_path not in fm.assets:
                        fm = fm.model_copy(update={"assets": [*fm.assets, safe_path]})
                        plan.skills[target_sid] = (fm, body)
                continue

        plan.errors.append(
            {
                "filename": cand.rel_path,
                "error": (
                    "Fitxer .md sense frontmatter YAML de skill (`id` i `trigger`) "
                    "ni ruta/nom associable a un exemple d'una skill existent."
                ),
            }
        )

    return plan
