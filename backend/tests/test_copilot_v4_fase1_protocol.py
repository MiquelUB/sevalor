"""Tests de Fase 1 (Copilot v4.0): Protocol WSS d'1 crida, anti path-traversal i degradació YAML segura."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from app.models.models import Empresa
from app.services.copilot.schemas import (
    CopilotHarnessConfig,
    SkillFrontmatter,
    normalize_safe_asset_path,
    parse_harness_markdown,
    parse_skill_frontmatter_safe,
    render_harness_markdown,
    render_skill_markdown,
)
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import (
    VaultTunnelRemoteError,
    empresa_target_key,
    vault_tunnel_broker,
)
from tests.wss_test_helpers import live_empresa_wss_context


@pytest.mark.asyncio
async def test_fase1_wss_copilot_index_single_roundtrip_and_lazy_assets(
    admin_session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test 1.1: `llegir_copilot_index` retorna Copilot.md + només frontmatters en 1 sola crida WSS."""
    emp_id = uuid.uuid4()
    token = f"svlt_v4f1_{uuid.uuid4().hex[:12]}"
    admin_session.add(
        Empresa(
            id=emp_id,
            nom="Empresa Skills F1 SL",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="skills-f1-" + uuid.uuid4().hex[:6],
            vertical="ELECTRICPRO",
            pla_subscripcio="PRO",
            estat_pagament="ACTIU",
            disc_dur_url=f"wss-tunnel://{emp_id}",
            node_ia_url=f"wss-tunnel://{emp_id}",
            vault_token=token,
            feature_copilot_ia=True,
            node_ia_actiu=True,
        )
    )
    await admin_session.commit()

    disk_a = tmp_path / "disk_a"
    disk_b = tmp_path / "disk_b"

    async with live_empresa_wss_context(
        empresa_id=emp_id,
        vault_token=token,
        disk_a=disk_a,
        disk_b=disk_b,
    ):
        # Verificar que l'estructura oficial continua sent exactament de 38 carpetes
        health = await vault_tunnel_broker.call(empresa_target_key(emp_id), "health", {})
        assert health["carpetes_count"] == 38

        harness = CopilotHarnessConfig(
            llm_chat_model="qwen3-4b",
            llm_vision_model="qwen2.5-vl-7b-instruct",
            hardware_profile="32GB",
            body="Identitat corporativa ElectricPro F1.",
        )
        await SovereignStorageGateway.desar_copilot_harness(
            emp_id, render_harness_markdown(harness)
        )

        meta_log = SkillFrontmatter(
            id="logistica_estoc",
            tipus="operativa",
            allowed_roles=["BOSS", "ADMIN", "ENGINYER"],
            trigger="Consultes d'estoc i magatzem.",
            anti_trigger="NO usar per a flota ni facturació.",
            tools=["get_real_stock", "get_low_stock_alerts"],
            assets=["exemples/albara_tipus.md"],
        )
        skill_body_secret = "COS_MARKDOWN_PESAT_NO_ENVIAR_A_INDEX_9988"
        asset_secret = "EXEMPLE_PESAT_ALBARA_NO_ENVIAR_A_INDEX_7766"
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "logistica_estoc",
            render_skill_markdown(meta_log, skill_body_secret),
            assets={"exemples/albara_tipus.md": asset_secret},
        )

        meta_ctx = SkillFrontmatter(
            id="glossari_marca",
            tipus="context",
            allowed_roles=["BOSS", "ADMIN", "ENGINYER", "OPERARI"],
            trigger="Quan apareguin noms interns de quadres o zones.",
            tools=[],
        )
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "glossari_marca",
            render_skill_markdown(meta_ctx, "Quadre A = Quadre principal nau sud."),
        )

        # Comptar les crides reals a vault_tunnel_broker.call durant llegir_copilot_index
        call_actions: list[str] = []
        orig_call = vault_tunnel_broker.call

        async def _spy_call(target_key: str, action: str, payload=None, **kwargs):
            call_actions.append(action)
            return await orig_call(target_key, action, payload, **kwargs)

        monkeypatch.setattr(vault_tunnel_broker, "call", _spy_call)

        index_resp = await SovereignStorageGateway.llegir_copilot_index(emp_id)
        assert call_actions == ["copilot_read_index"], "Ha de resoldre's en exactament 1 sola crida WSS."
        assert "Identitat corporativa ElectricPro F1." in (index_resp["harness_md"] or "")
        skills_idx = index_resp["skills_index"]
        assert [s["id"] for s in skills_idx] == ["glossari_marca", "logistica_estoc"]
        # El cos Markdown pesat i l'asset NO han de viatjar a l'índex del Torn 1
        for entry in skills_idx:
            assert skill_body_secret not in entry["frontmatter_raw"]
            assert asset_secret not in entry["frontmatter_raw"]

        # Càrrega mandrosa en 1 sola crida WSS dels cossos complets i lectura de l'asset
        call_actions.clear()
        bodies = await SovereignStorageGateway.llegir_copilot_skills(
            emp_id, ["logistica_estoc", "glossari_marca"]
        )
        assert call_actions == ["copilot_read_skills"]
        assert skill_body_secret in bodies["logistica_estoc"]
        assert "Quadre A = Quadre principal nau sud." in bodies["glossari_marca"]

        asset_txt = await SovereignStorageGateway.llegir_copilot_asset(
            emp_id, "logistica_estoc", "exemples/albara_tipus.md"
        )
        assert asset_txt == asset_secret

        # Eliminació neta d'una skill
        deleted = await SovereignStorageGateway.eliminar_copilot_skill(emp_id, "glossari_marca")
        assert deleted is True
        index_after = await SovereignStorageGateway.llegir_copilot_index(emp_id)
        assert [s["id"] for s in index_after["skills_index"]] == ["logistica_estoc"]


@pytest.mark.asyncio
async def test_fase1_wss_anti_path_traversal_symlinks_and_zero_executable(
    admin_session, tmp_path: Path
) -> None:
    """Test 1.2: Rebutja path traversal, enllaços simbòlics i fitxers executables dins skills."""
    emp_id = uuid.uuid4()
    token = f"svlt_v4sec_{uuid.uuid4().hex[:12]}"
    admin_session.add(
        Empresa(
            id=emp_id,
            nom="Empresa Seguretat F1 SL",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="sec-f1-" + uuid.uuid4().hex[:6],
            vertical="CAMPOPRO",
            pla_subscripcio="PRO",
            estat_pagament="ACTIU",
            disc_dur_url=f"wss-tunnel://{emp_id}",
            node_ia_url=f"wss-tunnel://{emp_id}",
            vault_token=token,
            feature_copilot_ia=True,
            node_ia_actiu=True,
        )
    )
    await admin_session.commit()

    disk_a = tmp_path / "disk_a"
    disk_b = tmp_path / "disk_b"

    async with live_empresa_wss_context(
        empresa_id=emp_id,
        vault_token=token,
        disk_a=disk_a,
        disk_b=disk_b,
    ):
        # 1. Path traversal a skill_id
        with pytest.raises(VaultTunnelRemoteError) as exc_id:
            await SovereignStorageGateway.desar_copilot_skill(emp_id, "../04_factures", "---\nid: x\n---")
        assert exc_id.value.code == "INVALID_SKILL_ID"

        # 2. Asset executable (.py / .sh) prohibit
        with pytest.raises(VaultTunnelRemoteError) as exc_exec:
            await SovereignStorageGateway.desar_copilot_skill(
                emp_id,
                "skill_test",
                "---\nid: skill_test\ntipus: context\ntrigger: prova\n---\nText",
                assets={"exemples/hack.py": "import os; os.system('id')"},
            )
        assert exc_exec.value.code == "EXECUTABLE_ASSET_FORBIDDEN"

        # 3. Asset fora d'exemples/ o plantilles/ prohibit
        with pytest.raises(VaultTunnelRemoteError) as exc_root:
            await SovereignStorageGateway.desar_copilot_skill(
                emp_id,
                "skill_test",
                "---\nid: skill_test\ntipus: context\ntrigger: prova\n---\nText",
                assets={"scripts/run.md": "nope"},
            )
        assert exc_root.value.code == "INVALID_ASSET_ROOT"

        # 4. Path traversal en lectura d'asset
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "skill_ok",
            "---\nid: skill_ok\ntipus: context\ntrigger: prova\n---\nText",
        )
        with pytest.raises(VaultTunnelRemoteError) as exc_trav:
            await SovereignStorageGateway.llegir_copilot_asset(
                emp_id, "skill_ok", "exemples/../../prompt_sistema/Copilot.md"
            )
        assert exc_trav.value.code == "PATH_TRAVERSAL"

        # 5. Symlink dins 09_copilot_ia/skills/ és ignorat a l'índex i bloquejat en lectura
        secret_outside = tmp_path / "secret.md"
        secret_outside.write_text("---\nid: evil\ntipus: context\ntrigger: x\n---\nSECRET", encoding="utf-8")
        skills_dir = disk_a / "09_copilot_ia" / "skills"
        evil_dir = skills_dir / "evil_link"
        evil_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(secret_outside, evil_dir / "SKILL.md")

        idx = await SovereignStorageGateway.llegir_copilot_index(emp_id)
        assert "evil_link" not in [s["id"] for s in idx["skills_index"]]
        loaded = await SovereignStorageGateway.llegir_copilot_skills(emp_id, ["evil_link"])
        assert "evil_link" not in loaded


def test_fase1_yaml_safe_degradation_rbac_and_tool_purging() -> None:
    """Test 1.3: Degradació segura amb YAML trencat, purga de tools inventades i validació d'assets."""
    allowed_tools = frozenset({"get_real_stock", "get_low_stock_alerts"})

    # 1. YAML trencat -> retorna None sense llançar excepció
    assert (
        parse_skill_frontmatter_safe(
            "trencada", "id: trencada\ntrigger: [sense tancar", allowed_tool_names=allowed_tools
        )
        is None
    )

    # 2. Skill vàlida però amb tool inventada + asset executable -> purga només els invàlids
    fm = parse_skill_frontmatter_safe(
        "logistica_estoc",
        (
            "id: un_altre_id\n"
            "tipus: operativa\n"
            "allowed_roles: [BOSS, ENGINYER, ROL_INVENTAT]\n"
            "trigger: Consultes d'estoc i magatzem.\n"
            "tools: [get_real_stock, drop_database, exec_shell]\n"
            "assets: [exemples/ok.md, exemples/hack.sh, ../../etc/passwd]\n"
        ),
        allowed_tool_names=allowed_tools,
    )
    assert fm is not None
    assert fm.id == "logistica_estoc"
    assert fm.tools == ["get_real_stock"]
    assert fm.assets == ["exemples/ok.md"]
    assert fm.allowed_roles == ["BOSS", "ENGINYER"]
    assert fm.is_allowed_for_role("BOSS") is True
    assert fm.is_allowed_for_role("OPERARI") is False

    # 3. Skill de context pur mai pot declarar tools encara que el YAML en posi
    fm_ctx = parse_skill_frontmatter_safe(
        "glossari_marca",
        "id: glossari_marca\ntipus: context\ntrigger: Glossari intern.\ntools: [get_real_stock]\n",
        allowed_tool_names=allowed_tools,
    )
    assert fm_ctx is not None
    assert fm_ctx.tools == []

    # 4. Round-trip de Copilot.md amb degradació segura
    h_in = CopilotHarnessConfig(
        llm_chat_model="qwen3-4b",
        llm_vision_model="qwen2.5-vl-7b-instruct",
        hardware_profile="16GB",
        timeout_budget_s=32.0,
        router_timeout_s=12.0,
        body="Normes globals de l'empresa.",
    )
    h_out = parse_harness_markdown(render_harness_markdown(h_in))
    assert h_out.effective_chat_model == "qwen3-4b"
    assert h_out.effective_vision_model == "qwen2.5-vl-7b-instruct"
    assert h_out.hardware_profile == "16GB"
    assert h_out.router_timeout_s == 12.0
    assert h_out.body == "Normes globals de l'empresa."

    assert normalize_safe_asset_path("plantilles/pressupost.md") == "plantilles/pressupost.md"
    assert normalize_safe_asset_path("exemples/script.py") is None
    assert normalize_safe_asset_path("../secret.md") is None
