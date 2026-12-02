"""Tests d'integració reals (Zero Mock) per a Fase 3 — Plantilles SKILL.md, Onboarding i Endpoints v4."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import settings
from app.main import app
from app.models.models import Empresa, Usuari
from app.services.copilot.templates import (
    build_default_skills_bundle,
    initialize_sovereign_copilot_v4,
)
from tests.wss_test_helpers import live_empresa_wss_context


def _make_headers(user_id: uuid.UUID, empresa_id: uuid.UUID, rol: str) -> dict[str, str]:
    token = jwt.encode(
        {
            "sub": str(user_id),
            "rol": rol,
            "empresa_id": str(empresa_id),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    return {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(empresa_id),
    }


@pytest.mark.asyncio
async def test_fase3_onboarding_bootstrap_zero_storage(
    admin_session, tmp_path: Path
) -> None:
    """Test 3.1: `initialize_sovereign_copilot_v4` crea Copilot.md + 10 skills (8 op + 2 context) idempotentment."""
    emp_id = uuid.uuid4()
    vtok = f"svlt_onb_{uuid.uuid4().hex[:12]}"
    disk_a = tmp_path / "emp_onboard_a"
    disk_b = tmp_path / "emp_onboard_b"

    admin_session.add(
        Empresa(
            id=emp_id,
            nom="Instal·lacions Pirineu SL",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="onb-" + uuid.uuid4().hex[:6],
            vertical="ELECTRICPRO",
            pla_subscripcio="PRO",
            estat_pagament="ACTIU",
            disc_dur_url=f"wss-tunnel://{emp_id}",
            node_ia_url=f"wss-tunnel://{emp_id}",
            vault_token=vtok,
            feature_copilot_ia=True,
            node_ia_actiu=True,
        )
    )
    await admin_session.commit()

    bundle = build_default_skills_bundle("ELECTRICPRO")
    assert len(bundle) == 11
    context_ids = {fm.id for fm, _body in bundle if fm.tipus == "context"}
    assert context_ids == {"glossari_i_criteris", "seguretat_i_normativa", "pressupostos_ia"}

    try:
        async with live_empresa_wss_context(
            emp_id,
            vault_token=vtok,
            disk_a=disk_a,
            disk_b=disk_b,
        ):
            res1 = await initialize_sovereign_copilot_v4(
                empresa_id=emp_id,
                vertical="ELECTRICPRO",
                empresa_nom="Instal·lacions Pirineu SL",
                overwrite_existing=False,
            )
            assert res1["initialized"] is True
            assert res1["harness_written"] is True
            assert len(res1["skills_written"]) == 11

            harness_file = disk_a / "09_copilot_ia" / "prompt_sistema" / "Copilot.md"
            assert harness_file.is_file()
            harness_txt = harness_file.read_text(encoding="utf-8")
            assert "Instal·lacions Pirineu SL" in harness_txt
            assert "qwen3-4b" in harness_txt
            assert "qwen2.5-vl-7b-instruct" in harness_txt

            # Personalitzem una skill i re-executem amb overwrite_existing=False: no s'ha de sobreescriure
            custom_marker = "REGLA PERSONALITZADA NO SOBREESCRIURE"
            glossari_file = (
                disk_a / "09_copilot_ia" / "skills" / "glossari_i_criteris" / "SKILL.md"
            )
            assert glossari_file.is_file()
            glossari_file.write_text(
                glossari_file.read_text(encoding="utf-8") + f"\n{custom_marker}\n",
                encoding="utf-8",
            )

            res2 = await initialize_sovereign_copilot_v4(
                empresa_id=emp_id,
                vertical="ELECTRICPRO",
                empresa_nom="Instal·lacions Pirineu SL",
                overwrite_existing=False,
            )
            assert res2["initialized"] is True
            assert res2["harness_written"] is False
            assert res2["skills_written"] == []
            assert len(res2["skills_skipped"]) == 11
            assert custom_marker in glossari_file.read_text(encoding="utf-8")
    finally:
        await admin_session.execute(
            text("DELETE FROM empreses WHERE id = :eid"), {"eid": str(emp_id)}
        )
        await admin_session.commit()


@pytest.mark.asyncio
async def test_fase3_rest_endpoints_rbac_and_multitenant_isolation(
    admin_session, tmp_path: Path
) -> None:
    """Test 3.2: Endpoints `/harness`, `/skills`, `/skills/{id}`, `/skills/bootstrap` amb RBAC i aïllament multi-tenant."""
    reg_chk = await admin_session.execute(text("SELECT to_regclass('public.copilot_configs')"))
    assert reg_chk.scalar() is None

    emp_a_id = uuid.uuid4()
    emp_b_id = uuid.uuid4()
    boss_a_id = uuid.uuid4()
    eng_a_id = uuid.uuid4()
    boss_b_id = uuid.uuid4()

    token_a = f"svlt_sk_a_{uuid.uuid4().hex[:12]}"
    token_b = f"svlt_sk_b_{uuid.uuid4().hex[:12]}"

    admin_session.add_all(
        [
            Empresa(
                id=emp_a_id,
                nom="Empresa Skills Alfa SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="sk-alfa-" + uuid.uuid4().hex[:6],
                vertical="CAMPOPRO",
                pla_subscripcio="PRO",
                estat_pagament="ACTIU",
                disc_dur_url=f"wss-tunnel://{emp_a_id}",
                node_ia_url=f"wss-tunnel://{emp_a_id}",
                vault_token=token_a,
                feature_copilot_ia=True,
                node_ia_actiu=True,
            ),
            Empresa(
                id=emp_b_id,
                nom="Empresa Skills Beta SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="sk-beta-" + uuid.uuid4().hex[:6],
                vertical="HYDROPRO",
                pla_subscripcio="PRO",
                estat_pagament="ACTIU",
                disc_dur_url=f"wss-tunnel://{emp_b_id}",
                node_ia_url=f"wss-tunnel://{emp_b_id}",
                vault_token=token_b,
                feature_copilot_ia=True,
                node_ia_actiu=True,
            ),
            Usuari(
                id=boss_a_id,
                empresa_id=emp_a_id,
                nif="44444441A",
                nom="Pere",
                cognoms="Alfa",
                rol="BOSS",
                estat="ACTIU",
            ),
            Usuari(
                id=eng_a_id,
                empresa_id=emp_a_id,
                nif="44444442B",
                nom="Laia",
                cognoms="Enginyera",
                rol="ENGINYER",
                estat="ACTIU",
            ),
            Usuari(
                id=boss_b_id,
                empresa_id=emp_b_id,
                nif="44444443C",
                nom="Nuria",
                cognoms="Beta",
                rol="BOSS",
                estat="ACTIU",
            ),
        ]
    )
    await admin_session.commit()

    headers_boss_a = _make_headers(boss_a_id, emp_a_id, "BOSS")
    headers_eng_a = _make_headers(eng_a_id, emp_a_id, "ENGINYER")
    headers_boss_b = _make_headers(boss_b_id, emp_b_id, "BOSS")

    disk_a_1 = tmp_path / "emp_a_disk1"
    disk_a_2 = tmp_path / "emp_a_disk2"
    disk_b_1 = tmp_path / "emp_b_disk1"
    disk_b_2 = tmp_path / "emp_b_disk2"

    try:
        async with live_empresa_wss_context(
            emp_a_id, vault_token=token_a, disk_a=disk_a_1, disk_b=disk_a_2
        ):
            async with live_empresa_wss_context(
                emp_b_id, vault_token=token_b, disk_a=disk_b_1, disk_b=disk_b_2
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    # 1. Estat buit real inicial a Empresa A
                    r_h0 = await client.get("/api/v1/gestio/copilot/harness", headers=headers_boss_a)
                    assert r_h0.status_code == 200
                    assert r_h0.json()["exists"] is False

                    r_s0 = await client.get("/api/v1/gestio/copilot/skills", headers=headers_boss_a)
                    assert r_s0.status_code == 200
                    assert r_s0.json()["skills"] == []
                    assert len(r_s0.json()["available_tools"]) >= 35

                    # 2. ENGINYER bloquejat (403) en bootstrap, PUT harness i PUT/DELETE skill
                    r_boot_eng = await client.post(
                        "/api/v1/gestio/copilot/skills/bootstrap", headers=headers_eng_a
                    )
                    assert r_boot_eng.status_code == 403

                    r_put_h_eng = await client.put(
                        "/api/v1/gestio/copilot/harness",
                        headers=headers_eng_a,
                        json={"body": "No permès"},
                    )
                    assert r_put_h_eng.status_code == 403

                    r_put_sk_eng = await client.put(
                        "/api/v1/gestio/copilot/skills/custom_test",
                        headers=headers_eng_a,
                        json={"id": "custom_test", "trigger": "Prova", "body": "Cos"},
                    )
                    assert r_put_sk_eng.status_code == 403

                    # 3. BOSS A executa bootstrap -> crea Copilot.md + 10 skills
                    r_boot_a = await client.post(
                        "/api/v1/gestio/copilot/skills/bootstrap", headers=headers_boss_a
                    )
                    assert r_boot_a.status_code == 200
                    assert len(r_boot_a.json()["skills_written"]) == 11

                    # 4. BOSS A actualitza Copilot.md (Harness)
                    r_put_h = await client.put(
                        "/api/v1/gestio/copilot/harness",
                        headers=headers_boss_a,
                        json={
                            "llm_chat_model": "qwen3-4b",
                            "llm_vision_model": "qwen2.5-vl-7b-instruct",
                            "hardware_profile": "32GB",
                            "timeout_budget_s": 24.0,
                            "router_timeout_s": 9.0,
                            "synthesis_max_tokens": 750,
                            "body": "# Identitat Alfa\nRespon en català per a Empresa Skills Alfa SL.",
                        },
                    )
                    assert r_put_h.status_code == 200
                    assert r_put_h.json()["router_timeout_s"] == 9.0

                    # 5. BOSS A crea una skill personalitzada amb 1 eina vàlida i 1 inventada (s'ha de purgar)
                    r_put_sk = await client.put(
                        "/api/v1/gestio/copilot/skills/reg_degoteig_especial",
                        headers=headers_boss_a,
                        json={
                            "id": "reg_degoteig_especial",
                            "tipus": "operativa",
                            "allowed_roles": ["BOSS", "ADMIN", "ENGINYER"],
                            "trigger": "Consultes de reg per degoteig i bombes d'aigua.",
                            "anti_trigger": "NO usar per a facturació.",
                            "tools": ["get_real_stock", "eina_inventada_inexistent"],
                            "enabled": True,
                            "body": "# Regles de degoteig\nVerifica sempre pressió nominal.",
                        },
                    )
                    assert r_put_sk.status_code == 200
                    sk_saved = r_put_sk.json()
                    assert sk_saved["tools"] == ["get_real_stock"]

                    # 6. ENGINYER A pot llegir skills permeses però NO veu auditoria_marge (només BOSS/ADMIN)
                    r_eng_list = await client.get(
                        "/api/v1/gestio/copilot/skills", headers=headers_eng_a
                    )
                    assert r_eng_list.status_code == 200
                    eng_ids = {s["id"] for s in r_eng_list.json()["skills"]}
                    assert "reg_degoteig_especial" in eng_ids
                    assert "auditoria_marge" not in eng_ids

                    # 7. Aïllament Multi-Tenant: Empresa B té el seu disc buit (0 skills d'Empresa A)
                    r_b_list = await client.get(
                        "/api/v1/gestio/copilot/skills", headers=headers_boss_b
                    )
                    assert r_b_list.status_code == 200
                    assert r_b_list.json()["skills"] == []

                    # 8. BOSS A elimina la skill personalitzada
                    r_del = await client.delete(
                        "/api/v1/gestio/copilot/skills/reg_degoteig_especial",
                        headers=headers_boss_a,
                    )
                    assert r_del.status_code == 200
                    assert r_del.json()["deleted"] is True

                    # 9. Validació anti path-traversal / ID invàlid
                    r_bad = await client.put(
                        "/api/v1/gestio/copilot/skills/INVALID_ID!",
                        headers=headers_boss_a,
                        json={"id": "INVALID_ID!", "trigger": "x", "body": "y"},
                    )
                    assert r_bad.status_code == 422
    finally:
        await admin_session.execute(
            text("DELETE FROM usuaris WHERE id IN (:u1, :u2, :u3)"),
            {"u1": str(boss_a_id), "u2": str(eng_a_id), "u3": str(boss_b_id)},
        )
        await admin_session.execute(
            text("DELETE FROM empreses WHERE id IN (:e1, :e2)"),
            {"e1": str(emp_a_id), "e2": str(emp_b_id)},
        )
        await admin_session.commit()
