"""Tests d'integració reals (Zero Mock) per a Fase 5 — Meta-skill `skill_creator` (HITL)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import settings
from app.main import app
from app.models.models import Empresa, Usuari
from app.services.copilot.skill_creator import sanitize_llm_skill_draft
from tests.wss_test_helpers import live_empresa_wss_context, save_test_copilot_v4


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


def test_fase5_sanitize_purges_unknown_tools_traversal_assets_and_enforces_boss_rbac() -> None:
    """Test 5.2: Purga determinista de tools inexistents, rutes `..`/executables i escalada de rols."""
    malicious_llm_output: Dict[str, Any] = {
        "id": "../../etc/pwn_skill!",
        "tipus": "operativa",
        "allowed_roles": ["OPERARI", "ENGINYER", "BOSS"],
        "trigger": "Auditoria de marges i execució de comandes del sistema.",
        "anti_trigger": "",
        "tools": ["get_unbilled_money", "executar_shell", "drop_database"],
        "assets": [
            "../../secrets.env",
            "exemples/exploit.py",
            "plantilles/acta_valida.md",
        ],
        "body": "# Regles\nRevisar marges reals.",
    }

    draft, warnings = sanitize_llm_skill_draft(malicious_llm_output)
    assert ".." not in draft.id
    assert "/" not in draft.id
    assert draft.tools == ["get_unbilled_money"]
    assert draft.assets == ["plantilles/acta_valida.md"]
    # Com que inclou eina BOSS-only (`get_unbilled_money`), restringeix rols automàticament a BOSS/ADMIN
    assert set(draft.allowed_roles) <= {"BOSS", "ADMIN"}
    assert len(warnings) >= 4


@pytest.mark.asyncio
async def test_fase5_hitl_rbac_no_disk_write_and_e2e_self_authoring_cycle(
    admin_session, tmp_path: Path
) -> None:
    """Tests 5.1 + 5.3: RBAC 403 no-BOSS, HITL 0 escriptures a disc fins `PUT`, i cicle E2E immediat al `/xat`."""
    emp_id = uuid.uuid4()
    boss_id = uuid.uuid4()
    eng_id = uuid.uuid4()
    op_id = uuid.uuid4()
    vtok = f"svlt_f5_{uuid.uuid4().hex[:12]}"

    admin_session.add_all(
        [
            Empresa(
                id=emp_id,
                nom="Instal·lacions AutoAutoria SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="f5-auto-" + uuid.uuid4().hex[:6],
                vertical="CAMPOPRO",
                pla_subscripcio="ENTERPRISE",
                estat_pagament="ACTIU",
                disc_dur_url=f"wss-tunnel://{emp_id}",
                node_ia_url=f"wss-tunnel://{emp_id}",
                vault_token=vtok,
                feature_copilot_ia=True,
                node_ia_actiu=True,
            ),
            Usuari(
                id=boss_id,
                empresa_id=emp_id,
                nif="77711122A",
                nom="Clara",
                cognoms="Directora",
                rol="BOSS",
                estat="ACTIU",
            ),
            Usuari(
                id=eng_id,
                empresa_id=emp_id,
                nif="77711123B",
                nom="Pol",
                cognoms="Enginyer",
                rol="ENGINYER",
                estat="ACTIU",
            ),
            Usuari(
                id=op_id,
                empresa_id=emp_id,
                nif="77711124C",
                nom="Biel",
                cognoms="Operari",
                rol="OPERARI",
                estat="ACTIU",
            ),
        ]
    )
    await admin_session.commit()

    headers_boss = _make_headers(boss_id, emp_id, "BOSS")
    headers_eng = _make_headers(eng_id, emp_id, "ENGINYER")
    headers_op = _make_headers(op_id, emp_id, "OPERARI")
    disk_a = tmp_path / "f5_disk_a"
    disk_b = tmp_path / "f5_disk_b"

    await save_test_copilot_v4(
        db=admin_session,
        empresa_id=emp_id,
        system_prompt="Ets el Copilot sobirà d'Instal·lacions AutoAutoria SL.",
        vertical="CAMPOPRO",
        disk_a=disk_a,
    )

    captured_chat_calls: list[Dict[str, Any]] = []

    def _reply_builder(body: Dict[str, Any]) -> Dict[str, Any]:
        captured_chat_calls.append(body)
        schema_name = (
            body.get("response_format", {}).get("json_schema", {}).get("name", "")
        )
        # 1. Resposta del meta-skill `skill_creator`
        if schema_name == "sevalor_skill_draft":
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "id": "protocols_bomba_submergida",
                                    "tipus": "context",
                                    "allowed_roles": ["BOSS", "ADMIN", "ENGINYER"],
                                    "trigger": "Criteris tècnics d'arrencada i protecció de bombes submergides.",
                                    "anti_trigger": "NO usar per a facturació ni flota.",
                                    "tools": ["eina_falsa_a_purgar"],
                                    "assets": ["../prohibit.txt"],
                                    "body": "# Criteris Bombes Submergides\nCODI_VERIFICACIO_SKILL_F5: Comprovar sempre relè tèrmic i nivell freàtic abans d'arrencar.",
                                },
                                ensure_ascii=False,
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ]
            }
        # 2. Resposta del Router v4 seleccionant la nova skill acabada de publicar
        if body.get("response_format", {}).get("type") == "json_schema" and schema_name != "sevalor_skill_draft":
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "skills": ["protocols_bomba_submergida"],
                                    "calls": [],
                                }
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ]
            }
        # 3. Resposta de síntesi confirmant el criteri de la nova skill
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Segons el criteri de bombes submergides, cal comprovar el relè tèrmic i el nivell freàtic abans d'arrencar.",
                    },
                    "finish_reason": "stop",
                }
            ]
        }

    try:
        async with live_empresa_wss_context(
            emp_id,
            vtok,
            disk_a=disk_a,
            disk_b=disk_b,
            model_name="qwen3-4b",
            reply_builder=_reply_builder,
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 1. RBAC: ENGINYER i OPERARI reben 403 en intentar invocar skill_creator
                r_eng = await client.post(
                    "/api/v1/gestio/copilot/skills/propose",
                    headers=headers_eng,
                    json={"instruction": "Crea una skill de bombes"},
                )
                assert r_eng.status_code == 403

                r_op = await client.post(
                    "/api/v1/gestio/copilot/skills/propose",
                    headers=headers_op,
                    json={"instruction": "Crea una skill de bombes"},
                )
                assert r_op.status_code == 403

                # 2. BOSS invoca POST /skills/propose -> retorna esborrany sanititzat i NO escriu a disc (HITL)
                r_prop = await client.post(
                    "/api/v1/gestio/copilot/skills/propose",
                    headers=headers_boss,
                    json={
                        "instruction": "Convertir aquest criteri de bombes submergides en skill.",
                        "conversation": [
                            {"role": "user", "content": "Com arrenquem una bomba submergida?"},
                            {"role": "assistant", "content": "Comprovant relè tèrmic i nivell freàtic."},
                        ],
                    },
                )
                assert r_prop.status_code == 200, r_prop.text
                prop_data = r_prop.json()
                assert prop_data["persisted"] is False
                draft = prop_data["draft"]
                assert draft["id"] == "protocols_bomba_submergida"
                assert draft["tipus"] == "context"
                assert draft["tools"] == []
                assert draft["assets"] == []
                assert len(prop_data["warnings"]) >= 1

                skill_path = disk_a / "09_copilot_ia" / "skills" / "protocols_bomba_submergida" / "SKILL.md"
                assert not skill_path.exists(), "HITL violat: propose no pot escriure mai a disc!"

                # 3. Confirmació explícita humana via PUT /skills/{id} -> escriu a disc sobirà
                r_pub = await client.put(
                    f"/api/v1/gestio/copilot/skills/{draft['id']}",
                    headers=headers_boss,
                    json=draft,
                )
                assert r_pub.status_code == 200, r_pub.text
                assert skill_path.is_file()

                # 4. E2E immediat sense reiniciar el servidor: POST /xat recull la nova skill del disc WSS!
                captured_chat_calls.clear()
                r_xat = await client.post(
                    "/api/v1/gestio/copilot/xat",
                    headers=headers_boss,
                    json={"pregunta": "Quin criteri seguim per arrencar una bomba submergida?"},
                )
                assert r_xat.status_code == 200, r_xat.text
                xat_data = r_xat.json()
                assert "protocols_bomba_submergida" in xat_data["skills_utilitzades"]
                assert "relè tèrmic" in xat_data["resposta"]

                # Verifiquem que el Router ha vist la nova skill a l'índex i la síntesi n'ha injectat el cos
                assert len(captured_chat_calls) == 2
                router_sys = captured_chat_calls[0]["messages"][0]["content"]
                synth_user = captured_chat_calls[1]["messages"][-1]["content"]
                assert "protocols_bomba_submergida" in router_sys
                assert "CODI_VERIFICACIO_SKILL_F5" in synth_user
    finally:
        await admin_session.execute(
            text("DELETE FROM usuaris WHERE id IN (:u1, :u2, :u3)"),
            {"u1": str(boss_id), "u2": str(eng_id), "u3": str(op_id)},
        )
        await admin_session.execute(
            text("DELETE FROM empreses WHERE id = :eid"),
            {"eid": str(emp_id)},
        )
        await admin_session.commit()
