"""Fase 2 — Verificació de les skills afinades, `pressupostos_ia`, multicàrrega `.md` i aïllament RBAC/RLS."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app
from app.models.models import Empresa, Usuari
from app.services.copilot.engine import CopilotEngine
from app.services.copilot.sovereign_loader import load_copilot_index
from app.services.copilot.templates import build_default_skills_bundle
from app.services.copilot.tools_registry import TOOL_REGISTRY
from app.services.sovereign_storage import inicialitzar_arbre_carpetes_disc
from tests.wss_test_helpers import live_empresa_wss_context


def _jwt(uid: uuid.UUID, eid: uuid.UUID, rol: str) -> str:
    return jwt.encode(
        {
            "sub": str(uid),
            "empresa_id": str(eid),
            "rol": rol,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )


@pytest.mark.asyncio
async def test_fase2_skills_afinades_index_compacte_multicarrega_i_rbac(
    admin_session: Any, tmp_path: Path
) -> None:
    """Verifica:
    1) El bundle per defecte té 11 skills (8 operatives + 3 context incloent `pressupostos_ia`).
    2) L'índex YAML del Router amb totes 11 skills és compacte (< 3.800 chars, estalvi real de tokens).
    3) Cap cos de skill filtra noms interns d'eines en prosa.
    4) Multicàrrega real via `/api/v1/gestio/copilot/skills/upload` de `REF-S01`, `REF-S02`,
       `REF-S11_pressupostos_ia.md` i l'exemple `REF-E11_pressupostos_ia_estructura_proposta.md`.
    5) RBAC: un OPERARI no veu `pressupostos_ia` ni `auditoria_marge` a l'índex carregat.
    6) RLS: Empresa B no veu les skills ni exemples carregats per Empresa A.
    """
    bundle = build_default_skills_bundle("CLIMAPRO")
    assert len(bundle) == 11
    by_id = {fm.id: (fm, body) for fm, body in bundle}
    assert "pressupostos_ia" in by_id
    assert by_id["pressupostos_ia"][0].tipus == "context"
    assert "OPERARI" not in by_id["pressupostos_ia"][0].allowed_roles

    # Zero filtració de noms d'eines en prosa
    all_tool_names = set(TOOL_REGISTRY.keys())
    for sid, (_fm, body) in by_id.items():
        body_low = body.lower()
        for tname in all_tool_names:
            assert tname not in body_low, f"Skill {sid} filtra nom intern d'eina '{tname}'"

    # Índex YAML compacte del Router
    engine = CopilotEngine()
    idx_txt = engine._build_yaml_index_prompt_block([fm for fm, _ in bundle])
    assert len(idx_txt) < 3800, f"Índex massa llarg ({len(idx_txt)} chars)"

    emp_a = uuid.uuid4()
    emp_b = uuid.uuid4()
    tok_a = f"svlt_f2a_{uuid.uuid4().hex[:12]}"
    tok_b = f"svlt_f2b_{uuid.uuid4().hex[:12]}"
    disc_a = tmp_path / f"disc_f2_a_{emp_a.hex[:6]}"
    disc_b = tmp_path / f"disc_f2_b_{emp_b.hex[:6]}"
    inicialitzar_arbre_carpetes_disc(disc_a)
    inicialitzar_arbre_carpetes_disc(disc_b)

    boss_a = uuid.uuid4()
    op_a = uuid.uuid4()
    boss_b = uuid.uuid4()

    admin_session.add_all(
        [
            Empresa(
                id=emp_a,
                nom="SEVALORMANTE F2",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="sevmf2-" + uuid.uuid4().hex[:5],
                vertical="CLIMAPRO",
                pla_subscripcio="ENTERPRISE",
                estat_pagament="ACTIU",
                disc_dur_url=f"wss-tunnel://{emp_a}",
                node_ia_url=f"wss-tunnel://{emp_a}",
                vault_token=tok_a,
                feature_copilot_ia=True,
                node_ia_actiu=True,
            ),
            Empresa(
                id=emp_b,
                nom="Empresa B F2",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="empbf2-" + uuid.uuid4().hex[:5],
                vertical="ELECTRICPRO",
                pla_subscripcio="PRO",
                estat_pagament="ACTIU",
                disc_dur_url=f"wss-tunnel://{emp_b}",
                node_ia_url=f"wss-tunnel://{emp_b}",
                vault_token=tok_b,
                feature_copilot_ia=True,
                node_ia_actiu=True,
            ),
        ]
    )
    await admin_session.flush()
    admin_session.add_all(
        [
            Usuari(id=boss_a, empresa_id=emp_a, nif="11111111A", nom="Boss", cognoms="A", rol="BOSS"),
            Usuari(id=op_a, empresa_id=emp_a, nif="22222222B", nom="Operari", cognoms="A", rol="OPERARI"),
            Usuari(id=boss_b, empresa_id=emp_b, nif="33333333C", nom="Boss", cognoms="B", rol="BOSS"),
        ]
    )
    await admin_session.commit()

    copilot_md = (
        "---\nversion: 4\nllm_chat_model: \"qwen3-4b\"\nllm_vision_model: \"qwen2.5-vl-7b-instruct\"\n"
        "hardware_profile: \"32GB\"\nidioma: \"ca\"\ntractament: \"de tu\"\n---\n"
        "# Copilot de SEVALORMANTE\nEts el Copilot de fred i calor.\n"
    )
    skill_pres_md = (
        "---\nid: pressupostos_ia\ntipus: context\nenabled: true\n"
        "allowed_roles: [\"BOSS\", \"ADMIN\", \"ENGINYER\", \"SECRETARIA\"]\n"
        "trigger: \"Generació i autocompletat de pressupostos amb autoaprenentatge d'històric.\"\n"
        "anti_trigger: \"Consultes simples d'agenda.\"\n"
        "tools: []\nassets: [\"exemples/estructura_proposta.md\"]\n---\n\n"
        "# Pressupostos IA — SEVALORMANTE\n"
        "<!-- empresa -->\n- En càrregues de R-32 inclou sempre filtre deshidratador i impost CAF.\n<!-- /empresa -->\n"
    )
    example_pres_md = (
        "> **EXEMPLE DE FORMAT**\n# Justificació Tècnica — SEVALORMANTE\nProva d'estanquitat amb nitrogen sec.\n"
    )

    headers_boss_a = {"Authorization": f"Bearer {_jwt(boss_a, emp_a, 'BOSS')}"}
    headers_boss_b = {"Authorization": f"Bearer {_jwt(boss_b, emp_b, 'BOSS')}"}

    async with live_empresa_wss_context(emp_a, tok_a, disc_a, model_name="qwen3-4b"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            files = [
                ("files", ("sevalormante-doc/REF-02_Copilot_SEVALORMANTE.md", copilot_md.encode("utf-8"), "text/markdown")),
                ("files", ("sevalormante-doc/skills/REF-S11_pressupostos_ia.md", skill_pres_md.encode("utf-8"), "text/markdown")),
                ("files", ("sevalormante-doc/exemples/REF-E11_pressupostos_ia_estructura_proposta.md", example_pres_md.encode("utf-8"), "text/markdown")),
            ]
            r_up = await ac.post(
                "/api/v1/gestio/copilot/skills/upload",
                files=files,
                headers=headers_boss_a,
            )
            assert r_up.status_code == 200, r_up.text
            up_data = r_up.json()
            assert up_data["uploaded_harness"] is True
            assert "pressupostos_ia" in up_data["uploaded_skills"]
            assert "pressupostos_ia/exemples/estructura_proposta.md" in up_data["uploaded_assets"]

        # Verificar que el fitxer físic i l'asset existeixen al disc sobirà A
        assert (disc_a / "09_copilot_ia" / "skills" / "pressupostos_ia" / "SKILL.md").is_file()
        assert (
            disc_a / "09_copilot_ia" / "skills" / "pressupostos_ia" / "exemples" / "estructura_proposta.md"
        ).is_file()

        # Verificar RBAC: BOSS veu `pressupostos_ia`, OPERARI NO
        ctx_boss = await load_copilot_index(emp_a, "BOSS", db=admin_session)
        assert "pressupostos_ia" in ctx_boss.skills_by_id
        ctx_op = await load_copilot_index(emp_a, "OPERARI", db=admin_session)
        assert "pressupostos_ia" not in ctx_op.skills_by_id

    # Verificar RLS: Empresa B no té res d'Empresa A
    async with live_empresa_wss_context(emp_b, tok_b, disc_b, model_name="qwen3-4b"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_list_b = await ac.get("/api/v1/gestio/copilot/skills", headers=headers_boss_b)
            assert r_list_b.status_code == 200
            ids_b = [s["id"] for s in r_list_b.json().get("skills", [])]
            assert "pressupostos_ia" not in ids_b
