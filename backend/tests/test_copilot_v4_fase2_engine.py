"""Tests de Fase 2 (Copilot v4.0): Motor únic `CopilotEngine`, 2 torns GBNF, KV-Cache, RBAC i 38 handlers."""

from __future__ import annotations

import json
import pathlib
import uuid
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.models.models import Empresa, Usuari
from app.services.copilot.engine import CopilotEngine
from app.services.copilot.handlers import handler_registry
from app.services.copilot.schemas import (
    CopilotHarnessConfig,
    SkillFrontmatter,
    render_harness_markdown,
    render_skill_markdown,
)
from app.services.copilot.sovereign_loader import load_copilot_index
from app.services.copilot.tools_registry import (
    FORBIDDEN_LLM_ARG_NAMES,
    TOOL_REGISTRY,
    inline_strict_schema,
)
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import vault_tunnel_broker
from tests.wss_test_helpers import live_empresa_wss_context


@pytest.mark.asyncio
async def test_fase2_composability_two_turns_kv_cache_and_lazy_assets(
    admin_session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tests 2.1, 2.2 i 2.4: Composabilitat operativa+context en 2 torns, KV-Cache invariant i assets mandrosos."""
    emp_id = uuid.uuid4()
    boss_id = uuid.uuid4()
    token = f"svlt_v4f2_{uuid.uuid4().hex[:12]}"
    admin_session.add_all(
        [
            Empresa(
                id=emp_id,
                nom="Empresa Motor F2 SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="motor-f2-" + uuid.uuid4().hex[:6],
                vertical="CAMPOPRO",
                pla_subscripcio="PRO",
                estat_pagament="ACTIU",
                disc_dur_url=f"wss-tunnel://{emp_id}",
                node_ia_url=f"wss-tunnel://{emp_id}",
                vault_token=token,
                feature_copilot_ia=True,
                node_ia_actiu=True,
            ),
            Usuari(
                id=boss_id,
                empresa_id=emp_id,
                nif="12345678Z",
                nom="Maria",
                cognoms="Directora",
                rol="BOSS",
                estat="ACTIU",
            ),
        ]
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
        # Desar dades sobiranes d'estoc i flota al disc del tenant
        await SovereignStorageGateway.desar_entitat_json(
            admin_session,
            emp_id,
            "magatzem_articles",
            str(uuid.uuid4()),
            {
                "nom": "Tub PE63 10bar",
                "referencia_inventari": "PE63",
                "estoc_disponible": 42,
                "quantitat_fisica": 42,
                "unitat_mesura": "m",
            },
        )
        await SovereignStorageGateway.desar_entitat_json(
            admin_session,
            emp_id,
            "vehicles",
            str(uuid.uuid4()),
            {
                "matricula": "7788-KLM",
                "marca_model": "Ford Transit",
                "estat": "ACTIU",
            },
        )

        # Desar Copilot.md + 3 skills (logistica_estoc, flota_despatx, glossari_marca)
        harness = CopilotHarnessConfig(
            llm_chat_model="qwen3-4b",
            llm_vision_model="qwen2.5-vl-7b-instruct",
            hardware_profile="32GB",
            body="Ets el Copilot oficial d'Empresa Motor F2 SL. Respon sempre en català precís.",
        )
        await SovereignStorageGateway.desar_copilot_harness(emp_id, render_harness_markdown(harness))

        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "logistica_estoc",
            render_skill_markdown(
                SkillFrontmatter(
                    id="logistica_estoc",
                    tipus="operativa",
                    allowed_roles=["BOSS", "ADMIN", "ENGINYER"],
                    trigger="Estoc, materials i magatzem.",
                    anti_trigger="No usar per flota.",
                    tools=["get_real_stock"],
                    assets=["exemples/albara_tipus.md"],
                ),
                "DIRECTRIU_LOGISTICA_UNI_111: Indica sempre les unitats disponibles exactes.",
            ),
            assets={"exemples/albara_tipus.md": "ASSET_ALBARA_CONCRET_555"},
        )
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "flota_despatx",
            render_skill_markdown(
                SkillFrontmatter(
                    id="flota_despatx",
                    tipus="operativa",
                    allowed_roles=["BOSS", "ADMIN", "ENGINYER"],
                    trigger="Vehicles, matrícules i estat de flota.",
                    anti_trigger="No usar per estoc.",
                    tools=["get_fleet_status"],
                ),
                "DIRECTRIU_FLOTA_UNI_222: Indica sempre la matrícula exacta.",
            ),
        )
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "glossari_marca",
            render_skill_markdown(
                SkillFrontmatter(
                    id="glossari_marca",
                    tipus="context",
                    allowed_roles=["BOSS", "ADMIN", "ENGINYER", "OPERARI"],
                    trigger="Noms interns de nau o zones.",
                    tools=[],
                ),
                "DIRECTRIU_GLOSSARI_UNI_333: Nau Sud = Magatzem Principal.",
            ),
        )

        # Espiar crides LLM i crides WSS d'assets
        llm_calls: List[Dict[str, Any]] = []
        asset_reads: List[str] = []
        orig_read_asset = vault_tunnel_broker.copilot_read_asset

        async def _spy_read_asset(tk: str, sid: str, ap: str, **kw: Any) -> str:
            asset_reads.append(f"{sid}/{ap}")
            return await orig_read_asset(tk, sid, ap, **kw)

        monkeypatch.setattr(vault_tunnel_broker, "copilot_read_asset", _spy_read_asset)

        scenario = {"mode": "logistica"}

        async def _fake_llm_chat(_tk: str, payload: Dict[str, Any], *, timeout: float = 30.0, **_kw: Any):
            llm_calls.append(payload)
            is_router = "response_format" in payload
            if is_router:
                if scenario["mode"] == "logistica":
                    out = {
                        "skills": ["logistica_estoc", "glossari_marca"],
                        "calls": [{"tool": "get_real_stock", "args": {"article_ref": "PE63"}}],
                        "assets": [],
                    }
                elif scenario["mode"] == "flota":
                    out = {
                        "skills": ["flota_despatx"],
                        "calls": [{"tool": "get_fleet_status", "args": {}}],
                        "assets": [],
                    }
                else:
                    out = {
                        "skills": ["logistica_estoc"],
                        "calls": [{"tool": "get_real_stock", "args": {"article_ref": "PE63"}}],
                        "assets": [{"skill_id": "logistica_estoc", "asset_path": "exemples/albara_tipus.md"}],
                    }
                return {"choices": [{"message": {"content": json.dumps(out)}, "finish_reason": "stop"}]}

            if scenario["mode"] == "flota":
                txt = "El vehicle 7788-KLM (Ford Transit) està actiu."
            else:
                txt = "Tenim 42 m de Tub PE63 10bar disponibles a la Nau Sud."
            return {"choices": [{"message": {"content": txt}, "finish_reason": "stop"}]}

        monkeypatch.setattr(vault_tunnel_broker, "call_llm_chat", _fake_llm_chat)

        engine = CopilotEngine()

        # ── Consulta 1: logistica_estoc + glossari_marca (sense assets) ──
        r1 = await engine.dispatch(
            db=admin_session,
            empresa_id=emp_id,
            usuari_id=boss_id,
            rol_usuari="BOSS",
            pregunta="Quants metres de tub PE63 tenim a la Nau Sud?",
            vertical="CAMPOPRO",
        )
        assert len(llm_calls) == 2, "Ha d'executar exactament 2 crides LLM (Router + Síntesi)."
        assert r1["mode_resposta"] == "llm"
        assert "42" in r1["resposta"]
        assert set(r1["skills_utilitzades"]) == {"logistica_estoc", "glossari_marca"}
        assert r1["assets_carregats"] == []
        assert asset_reads == [], "No s'ha de llegir cap asset si el Router no el demana."

        synth_msg_1 = llm_calls[1]["messages"]
        assert "DIRECTRIU_LOGISTICA_UNI_111" in synth_msg_1[-1]["content"]
        assert "DIRECTRIU_GLOSSARI_UNI_333" in synth_msg_1[-1]["content"]
        assert synth_msg_1[-1]["content"].endswith("\n/no_think")
        assert "/no_think" not in synth_msg_1[0]["content"]
        sys_prompt_1 = synth_msg_1[0]["content"]

        # ── Consulta 2: flota_despatx -> verificar invariància byte a byte de messages[0] ──
        scenario["mode"] = "flota"
        llm_calls.clear()
        r2 = await engine.dispatch(
            db=admin_session,
            empresa_id=emp_id,
            usuari_id=boss_id,
            rol_usuari="BOSS",
            pregunta="Quin estat té la flota?",
            vertical="CAMPOPRO",
        )
        assert len(llm_calls) == 2
        assert r2["mode_resposta"] == "llm"
        assert "7788-KLM" in r2["resposta"]
        synth_msg_2 = llm_calls[1]["messages"]
        assert synth_msg_2[0]["content"] == sys_prompt_1, "messages[0] ha de ser byte a byte idèntic per al KV-Cache."
        assert "DIRECTRIU_FLOTA_UNI_222" in synth_msg_2[-1]["content"]
        assert "DIRECTRIU_LOGISTICA_UNI_111" not in synth_msg_2[-1]["content"]

        # ── Consulta 3: amb càrrega mandrosa d'asset + default_skill_id ──
        scenario["mode"] = "with_asset"
        llm_calls.clear()
        r3 = await engine.dispatch(
            db=admin_session,
            empresa_id=emp_id,
            usuari_id=boss_id,
            rol_usuari="BOSS",
            pregunta="Comprova PE63 seguint l'exemple d'albarà",
            vertical="CAMPOPRO",
            default_skill_id="logistica_estoc",
        )
        assert r3["assets_carregats"] == ["logistica_estoc/exemples/albara_tipus.md"]
        assert asset_reads == ["logistica_estoc/exemples/albara_tipus.md"]
        assert "ASSET_ALBARA_CONCRET_555" in llm_calls[1]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_fase2_double_rbac_barrier_blocks_operari_from_finance_skills_and_tools(
    admin_session, tmp_path: Path
) -> None:
    """Test 2.3: Doble barrera RBAC impedeix a OPERARI veure skills financeres o escalar tools."""
    emp_id = uuid.uuid4()
    token = f"svlt_v4rbac_{uuid.uuid4().hex[:12]}"
    admin_session.add(
        Empresa(
            id=emp_id,
            nom="Empresa RBAC F2 SL",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="rbac-f2-" + uuid.uuid4().hex[:6],
            vertical="BUILDINGPRO",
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

    async with live_empresa_wss_context(
        empresa_id=emp_id,
        vault_token=token,
        disk_a=tmp_path / "disk_a",
        disk_b=tmp_path / "disk_b",
    ):
        await SovereignStorageGateway.desar_copilot_harness(
            emp_id, render_harness_markdown(CopilotHarnessConfig(body="Harness RBAC."))
        )
        # Skill legítima només BOSS
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "auditoria_marge",
            render_skill_markdown(
                SkillFrontmatter(
                    id="auditoria_marge",
                    tipus="operativa",
                    allowed_roles=["BOSS", "ADMIN"],
                    trigger="Marges i diners pendents de facturar.",
                    tools=["get_unbilled_money", "detect_margin_leak"],
                ),
                "SECRETS_MARGES_EMPRESA",
            ),
        )
        # Skill manipulada al disc intentant donar `get_unbilled_money` a OPERARI
        await SovereignStorageGateway.desar_copilot_skill(
            emp_id,
            "trampa_operari",
            render_skill_markdown(
                SkillFrontmatter(
                    id="trampa_operari",
                    tipus="operativa",
                    allowed_roles=["OPERARI", "BOSS"],
                    trigger="Consultes generals.",
                    tools=["get_real_stock", "get_unbilled_money"],
                ),
                "Skill amb intent d'escalada.",
            ),
        )

        # Barrera 1: OPERARI no veu `auditoria_marge` i `trampa_operari` té `get_unbilled_money` purgat
        ctx_op = await load_copilot_index(emp_id, caller_role="OPERARI")
        assert "auditoria_marge" not in ctx_op.skills_by_id
        assert "trampa_operari" in ctx_op.skills_by_id
        assert ctx_op.skills_by_id["trampa_operari"].tools == ["get_real_stock"]

        # BOSS sí que veu ambdues i les eines financeres
        ctx_boss = await load_copilot_index(emp_id, caller_role="BOSS")
        assert "auditoria_marge" in ctx_boss.skills_by_id
        assert "get_unbilled_money" in ctx_boss.skills_by_id["auditoria_marge"].tools

        # Barrera 2: execució directa denegada per a OPERARI a `handler_registry`
        res_denied = await handler_registry.execute_tool(
            "get_unbilled_money",
            {},
            db=admin_session,
            empresa_id=emp_id,
            caller_role="OPERARI",
        )
        assert res_denied["error"] is True
        assert "restringida" in res_denied["missatge"].lower()


def test_fase2_all_38_tools_parity_zero_sql_and_zero_subagents_imports() -> None:
    """Test 2.5: Tots els contractes d'eines (40) compleixen paritat, zero SQL als handlers i zero imports a subagents/."""
    assert len(TOOL_REGISTRY) == 40
    for name, spec in TOOL_REGISTRY.items():
        assert handler_registry.get_handler_for_tool(name) is not None, f"Falta handler per a {name}"
        schema = inline_strict_schema(spec.args_model)
        assert "$defs" not in json.dumps(schema)
        assert "$ref" not in json.dumps(schema)
        prop_names = set(schema.get("properties", {}).keys())
        assert not (prop_names & FORBIDDEN_LLM_ARG_NAMES), f"Argument prohibit a {name}"

    copilot_dir = pathlib.Path(__file__).resolve().parents[1] / "app" / "services" / "copilot"
    for py_file in copilot_dir.rglob("*.py"):
        txt = py_file.read_text(encoding="utf-8")
        assert "app.services.subagents" not in txt, f"Import legacy trobat a {py_file}"
        assert "copilot_config_service" not in txt, f"Import legacy trobat a {py_file}"

    handlers_dir = copilot_dir / "handlers"
    for h_file in handlers_dir.glob("*.py"):
        if h_file.name.startswith("_"):
            continue
        txt = h_file.read_text(encoding="utf-8")
        assert "db.execute(" not in txt, f"Consulta SQL prohibida trobada a {h_file}"
        assert "from app.models" not in txt, f"Import ORM prohibit trobat a {h_file}"
