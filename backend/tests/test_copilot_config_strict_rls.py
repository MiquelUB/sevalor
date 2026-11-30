"""Tests d'integració reals (Zero Mock) per a la configuració sobirana del Copilot v4 (`Copilot.md` + `Skills`) i Zero-Storage Hetzner."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import settings
from app.main import app
from app.models.models import Empresa, Usuari
from app.services.copilot.sovereign_loader import load_copilot_index, load_harness_optional
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import VaultTunnelOfflineError, vault_tunnel_broker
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
async def test_copilot_config_force_rls_isolation_and_endpoints(
    admin_session, tmp_path: Path
) -> None:
    """Verifica aïllament multi-tenant, RBAC, KV Prefix Cache en Copilot.md, Zero-Storage i CRUD RAG."""
    reg_chk = await admin_session.execute(text("SELECT to_regclass('public.copilot_configs')"))
    assert reg_chk.scalar() is None, "La taula residual public.copilot_configs ha d'estar eliminada."

    emp_a_id = uuid.uuid4()
    emp_b_id = uuid.uuid4()
    boss_a_id = uuid.uuid4()
    eng_a_id = uuid.uuid4()
    boss_b_id = uuid.uuid4()
    token_a = f"svlt_cfg_a_{uuid.uuid4().hex[:12]}"
    token_b = f"svlt_cfg_b_{uuid.uuid4().hex[:12]}"

    admin_session.add_all(
        [
            Empresa(
                id=emp_a_id,
                nom="Empresa Alfa SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="alfa-" + uuid.uuid4().hex[:6],
                vertical="BUILDINGPRO",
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
                nom="Empresa Beta SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="beta-" + uuid.uuid4().hex[:6],
                vertical="CAMPOPRO",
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
                nif="11111111A",
                nom="Anna",
                cognoms="Alfa",
                rol="BOSS",
                estat="ACTIU",
            ),
            Usuari(
                id=eng_a_id,
                empresa_id=emp_a_id,
                nif="22222222B",
                nom="Marc",
                cognoms="Enginyer",
                rol="ENGINYER",
                estat="ACTIU",
            ),
            Usuari(
                id=boss_b_id,
                empresa_id=emp_b_id,
                nif="33333333C",
                nom="Joan",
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

    try:
        async with live_empresa_wss_context(
            emp_a_id,
            token_a,
            tmp_path / "disc_alfa",
            model_name="qwen3-4b",
            default_reply="Resposta aïllada d'Alfa.",
        ) as ctx_a:
            async with live_empresa_wss_context(
                emp_b_id,
                token_b,
                tmp_path / "disc_beta",
                model_name="qwen3-4b",
                default_reply="Resposta Beta.",
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as ac:
                    # 1. Sense Copilot.md -> /config retorna system_prompt buit i /xat retorna 422
                    r_empty = await ac.get("/api/v1/gestio/copilot/config", headers=headers_boss_a)
                    assert r_empty.status_code == 200
                    assert r_empty.json()["system_prompt"] == ""

                    r_xat_422 = await ac.post(
                        "/api/v1/gestio/copilot/xat",
                        headers=headers_boss_a,
                        json={"pregunta": "Quines feines tenim avui?"},
                    )
                    assert r_xat_422.status_code == 422

                    # 2. ENGINYER no pot editar /config ni /harness (403)
                    r_eng_put = await ac.put(
                        "/api/v1/gestio/copilot/config",
                        headers=headers_eng_a,
                        json={"system_prompt": "No permès"},
                    )
                    assert r_eng_put.status_code == 403

                    # 3. BOSS A desa via /config -> persisteix Copilot.md + inicialitza skills base v4
                    r_put_a = await ac.put(
                        "/api/v1/gestio/copilot/config",
                        headers=headers_boss_a,
                        json={
                            "system_prompt": "PROMPT_EXCLUSIU_ALFA_123",
                            "rag_prompt": "RAG_EXCLUSIU_ALFA_456",
                            "llm_model": "qwen3-4b",
                        },
                    )
                    assert r_put_a.status_code == 200, r_put_a.text
                    assert "PROMPT_EXCLUSIU_ALFA_123" in r_put_a.json()["system_prompt"]

                    # 4. ENGINYER A sí que pot llegir /config
                    r_eng_get = await ac.get("/api/v1/gestio/copilot/config", headers=headers_eng_a)
                    assert r_eng_get.status_code == 200
                    assert "PROMPT_EXCLUSIU_ALFA_123" in r_eng_get.json()["system_prompt"]

                    # 5. Aïllament Multi-Tenant: Empresa B NO veu la configuració d'Empresa A
                    r_get_b = await ac.get("/api/v1/gestio/copilot/config", headers=headers_boss_b)
                    assert r_get_b.status_code == 200
                    assert r_get_b.json()["system_prompt"] == ""
                    assert await load_harness_optional(emp_b_id) is None

                    # 6. Inferència real via WSS amb KV Prefix Cache byte-a-byte idèntic a messages[0]
                    r_xat_1 = await ac.post(
                        "/api/v1/gestio/copilot/xat",
                        headers=headers_boss_a,
                        json={"pregunta": "Quines feines tenim avui?"},
                    )
                    assert r_xat_1.status_code == 200, r_xat_1.text
                    chat_calls_1 = [c for c in ctx_a["llm_calls"] if c["path"] == "/v1/chat/completions"]
                    assert len(chat_calls_1) >= 2
                    sys_msg_1 = chat_calls_1[-1]["body"]["messages"][0]["content"]
                    assert "PROMPT_EXCLUSIU_ALFA_123" in sys_msg_1
                    assert "RAG_EXCLUSIU_ALFA_456" in sys_msg_1

                    r_xat_2 = await ac.post(
                        "/api/v1/gestio/copilot/xat",
                        headers=headers_boss_a,
                        json={"pregunta": "Quin estoc tenim al magatzem?"},
                    )
                    assert r_xat_2.status_code == 200, r_xat_2.text
                    chat_calls_2 = [c for c in ctx_a["llm_calls"] if c["path"] == "/v1/chat/completions"]
                    assert len(chat_calls_2) >= len(chat_calls_1) + 2
                    assert chat_calls_2[-1]["body"]["messages"][0]["content"] == sys_msg_1

                    # Verificació física Zero-Storage: Copilot.md i skills al disc sobirà
                    harness_path = tmp_path / "disc_alfa" / "09_copilot_ia" / "prompt_sistema" / "Copilot.md"
                    assert harness_path.is_file()
                    assert "PROMPT_EXCLUSIU_ALFA_123" in harness_path.read_text(encoding="utf-8")
                    assert (tmp_path / "disc_alfa" / "09_copilot_ia" / "skills" / "logistica_estoc" / "SKILL.md").is_file()

                    # 7. CRUD complet de protocols RAG al disc sobirà via WSS
                    r_rag_create = await ac.post(
                        "/api/v1/gestio/copilot/rag/document",
                        headers=headers_boss_a,
                        json={
                            "titol": "Protocol Bomba Pressió",
                            "contingut": "Revisar pressostat a 3.5 bar abans d'arrencar.",
                            "tags": "bomba, pressio",
                        },
                    )
                    assert r_rag_create.status_code == 201, r_rag_create.text
                    rag_doc_id = r_rag_create.json()["id"]

                    r_rag_edit = await ac.put(
                        f"/api/v1/gestio/copilot/rag/document/{rag_doc_id}",
                        headers=headers_boss_a,
                        json={
                            "titol": "Protocol Bomba Pressió v2",
                            "contingut": "Revisar pressostat a 4.0 bar i purgar aire.",
                            "tags": "bomba, pressio, purga",
                        },
                    )
                    assert r_rag_edit.status_code == 200, r_rag_edit.text

                    r_rag_del = await ac.delete(
                        f"/api/v1/gestio/copilot/rag/document/{rag_doc_id}",
                        headers=headers_boss_a,
                    )
                    assert r_rag_del.status_code == 200, r_rag_del.text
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


@pytest.mark.asyncio
async def test_copilot_v4_legacy_json_readonly_fallback_and_503(
    admin_session, tmp_path: Path
) -> None:
    """Verifica fallback read-only de `copilot_profile.json` legacy sense reescriure el disc i propagació 503."""
    emp_id = uuid.uuid4()
    tok = f"svlt_mig_{uuid.uuid4().hex[:12]}"
    admin_session.add(
        Empresa(
            id=emp_id,
            nom="Empresa Migració SL",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="mig-" + uuid.uuid4().hex[:6],
            vertical="HYDROPRO",
            pla_subscripcio="PRO",
            estat_pagament="ACTIU",
            disc_dur_url=f"wss-tunnel://{emp_id}",
            node_ia_url=f"wss-tunnel://{emp_id}",
            vault_token=tok,
            feature_copilot_ia=True,
            node_ia_actiu=True,
        )
    )
    await admin_session.commit()

    try:
        # 1. Caiguda momentània del túnel WSS durant `file_get` -> ha de propagar HTTP 503
        with (
            patch.object(vault_tunnel_broker, "is_online", new=AsyncMock(return_value=True)),
            patch.object(
                vault_tunnel_broker,
                "file_get",
                new=AsyncMock(side_effect=VaultTunnelOfflineError("Túnel caigut en trànsit.")),
            ),
        ):
            with pytest.raises(HTTPException) as exc_503:
                await SovereignStorageGateway.llegir_text_fitxer(
                    admin_session, emp_id, "copilot_prompt", "Copilot.md"
                )
            assert exc_503.value.status_code == 503

        # 2. Amb només `copilot_profile.json` legacy al disc (sense Copilot.md), el loader v4 fa fallback read-only
        disc = tmp_path / "disc_mig"
        legacy_dir = disc / "09_copilot_ia" / "prompt_sistema"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "copilot_profile.json").write_text(
            json.dumps(
                {
                    "id": "copilot_profile",
                    "version": 2,
                    "system_prompt": "PROMPT_LEGACY_HYDRO_999",
                    "llm_chat_model": "qwen3-4b",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        async with live_empresa_wss_context(
            emp_id, tok, disc, model_name="qwen3-4b", default_reply="OK"
        ):
            ctx = await load_copilot_index(emp_id, caller_role="BOSS", db=admin_session)
            assert ctx.source == "legacy_json_fallback"
            assert "PROMPT_LEGACY_HYDRO_999" in ctx.harness.body
            assert len(ctx.skills_index) >= 8
            # Read-only: no reescriu Copilot.md automàticament
            assert not (legacy_dir / "Copilot.md").exists()
    finally:
        await admin_session.execute(
            text("DELETE FROM empreses WHERE id = :eid"), {"eid": str(emp_id)}
        )
        await admin_session.commit()
