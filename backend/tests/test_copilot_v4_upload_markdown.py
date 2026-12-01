"""Tests reals (Zero Mock) per a multicàrrega `.md` de Skills/Exemples/Copilot.md i detecció de models."""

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
from app.services.copilot.sovereign_loader import load_copilot_index, load_skills_bodies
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
async def test_multiupload_markdown_skills_examples_harness_and_security(
    admin_session, tmp_path: Path
) -> None:
    """Valida multicàrrega `.md` (Copilot.md + skills + exemples + RBAC + anti-binaris + strip_markers)."""
    emp_id = uuid.uuid4()
    boss_id = uuid.uuid4()
    eng_id = uuid.uuid4()
    vtok = f"svlt_up_{uuid.uuid4().hex[:12]}"

    admin_session.add_all(
        [
            Empresa(
                id=emp_id,
                nom="SEVALORMANTE Test SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="svm-up-" + uuid.uuid4().hex[:6],
                vertical="SEVALOR",
                pla_subscripcio="PRO",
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
                nif="55555551A",
                nom="Anna",
                cognoms="Direccio",
                rol="BOSS",
                estat="ACTIU",
            ),
            Usuari(
                id=eng_id,
                empresa_id=emp_id,
                nif="55555552B",
                nom="Marc",
                cognoms="Tecnic",
                rol="ENGINYER",
                estat="ACTIU",
            ),
        ]
    )
    await admin_session.commit()

    headers_boss = _make_headers(boss_id, emp_id, "BOSS")
    headers_eng = _make_headers(eng_id, emp_id, "ENGINYER")
    disk_a = tmp_path / "svm_disk_a"
    disk_b = tmp_path / "svm_disk_b"

    copilot_md = (
        "---\n"
        "version: 4\n"
        'llm_chat_model: "qwen3-4b"\n'
        'llm_vision_model: "qwen2.5-vl-7b-instruct"\n'
        'hardware_profile: "32GB"\n'
        'idioma: "ca"\n'
        'tractament: "de tu"\n'
        "---\n\n"
        "# Copilot de SEVALORMANTE\n\n"
        "Empresa de manteniment de fred i calor.\n"
    )
    skill_plan = (
        "---\n"
        "id: planificacio_equip\n"
        "tipus: operativa\n"
        "enabled: true\n"
        'allowed_roles: ["BOSS", "ADMIN", "ENGINYER", "OPERARI"]\n'
        'trigger: "OTs d avui, agenda i equip."\n'
        'anti_trigger: "Estoc ni factures."\n'
        'tools: ["get_work_orders", "exec_shell_prohibit"]\n'
        'assets: ["exemples/resum_mati.md"]\n'
        "---\n\n"
        "# Planificació i equip\n\n"
        "<!-- sevalor:base v1 -->\n"
        "## Com treballar\n"
        "- Ordena per franja horària.\n"
        "<!-- /sevalor:base -->\n\n"
        "<!-- empresa -->\n"
        "## Criteris SEVALORMANTE\n"
        "- Màxim 4 OTs preventives al dia.\n"
        "<!-- /empresa -->\n"
    )
    skill_tel = (
        "---\n"
        "id: client_telegram\n"
        "tipus: operativa\n"
        "enabled: true\n"
        'allowed_roles: ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"]\n'
        'trigger: "Avisar el client per Telegram."\n'
        'tools: ["notify_technician_arrival"]\n'
        'assets: ["exemples/to_missatges_client.md"]\n'
        "---\n\n"
        "# Comunicació amb el client\n"
        "- Signatura: Equip Tècnic SEVALORMANTE.\n"
    )
    skill_ctx = (
        "---\n"
        "id: glossari_i_criteris\n"
        "tipus: context\n"
        "enabled: true\n"
        'allowed_roles: ["BOSS", "ADMIN", "ENGINYER", "OPERARI"]\n'
        'trigger: "Termes interns i SLA."\n'
        'tools: ["get_work_orders"]\n'
        "---\n\n"
        "# Glossari\n"
        "- OT-U: Urgència < 2h.\n"
    )
    example_plan = "# Resum Matí\n- OT-100: Cambra 1.\n"
    example_tel = "# Missatges Client\nBon dia, el tècnic arriba.\n"
    index_doc = "# Índex del paquet\nInformatiu.\n"

    try:
        async with live_empresa_wss_context(
            emp_id, vault_token=vtok, disk_a=disk_a, disk_b=disk_b
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 1. RBAC: ENGINYER no pot pujar fitxers .md (403)
                r_eng = await client.post(
                    "/api/v1/gestio/copilot/skills/upload",
                    headers=headers_eng,
                    files=[("files", ("REF-S01_planificacio_equip.md", skill_plan.encode("utf-8"), "text/markdown"))],
                )
                assert r_eng.status_code == 403

                # 2. BOSS puja una carpeta sencera amb Copilot.md + 3 skills + 2 exemples + 1 índex + 1 .py + 1 binari
                multipart_files = [
                    ("files", ("sevalormante-doc/REF-00_INDEX_SEVALORMANTE.md", index_doc.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/REF-02_Copilot_SEVALORMANTE.md", copilot_md.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/skills/REF-S01_planificacio_equip.md", skill_plan.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/skills/REF-S08_client_telegram.md", skill_tel.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/skills/REF-S09_glossari_i_criteris.md", skill_ctx.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/exemples/REF-E01_planificacio_equip_resum_mati.md", example_plan.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/exemples/REF-E08_client_telegram_to_missatges_client.md", example_tel.encode("utf-8"), "text/markdown")),
                    ("files", ("sevalormante-doc/malicious.py", b"import os; os.system('id')", "text/x-python")),
                    ("files", ("sevalormante-doc/fake_binary.md", b"\x00\x01\x02binari", "application/octet-stream")),
                ]
                r_up = await client.post(
                    "/api/v1/gestio/copilot/skills/upload",
                    headers=headers_boss,
                    files=multipart_files,
                )
                assert r_up.status_code == 200, r_up.text
                data = r_up.json()

                assert data["uploaded_harness"] is True
                assert set(data["uploaded_skills"]) == {
                    "planificacio_equip",
                    "client_telegram",
                    "glossari_i_criteris",
                }
                assert set(data["uploaded_assets"]) == {
                    "planificacio_equip/exemples/resum_mati.md",
                    "client_telegram/exemples/to_missatges_client.md",
                }
                skipped_names = {s["filename"] for s in data["skipped"]}
                assert "sevalormante-doc/REF-00_INDEX_SEVALORMANTE.md" in skipped_names
                assert "sevalormante-doc/malicious.py" in skipped_names
                assert any(e["filename"] == "sevalormante-doc/fake_binary.md" for e in data["errors"])

                # 3. Verificació física al disc sobirà (Zero-Storage Hetzner)
                assert (disk_a / "09_copilot_ia" / "prompt_sistema" / "Copilot.md").is_file()
                assert (disk_a / "09_copilot_ia" / "skills" / "planificacio_equip" / "SKILL.md").is_file()
                assert (disk_a / "09_copilot_ia" / "skills" / "planificacio_equip" / "exemples" / "resum_mati.md").is_file()
                assert (disk_a / "09_copilot_ia" / "skills" / "client_telegram" / "exemples" / "to_missatges_client.md").is_file()
                assert not (disk_a / "09_copilot_ia" / "skills" / "malicious.py").exists()

                # 4. Purga de tools no registrades (`exec_shell_prohibit`) i 0 tools en skill `context`
                r_list = await client.get("/api/v1/gestio/copilot/skills", headers=headers_boss)
                assert r_list.status_code == 200
                by_id = {s["id"]: s for s in r_list.json()["skills"]}
                assert by_id["planificacio_equip"]["tools"] == ["get_work_orders"]
                assert by_id["glossari_i_criteris"]["tools"] == []

                # 5. `load_skills_bodies` elimina els comentaris `<!-- sevalor:base v1 -->` i `<!-- empresa -->`
                ctx = await load_copilot_index(emp_id, caller_role="BOSS")
                assert ctx.harness.idioma == "ca"
                assert ctx.harness.tractament == "de tu"
                bodies = await load_skills_bodies(emp_id, ["planificacio_equip"], ctx)
                assert "<!-- sevalor:base" not in bodies["planificacio_equip"]
                assert "<!-- empresa -->" not in bodies["planificacio_equip"]
                assert "Màxim 4 OTs preventives al dia." in bodies["planificacio_equip"]
    finally:
        await admin_session.execute(text("DELETE FROM usuaris WHERE empresa_id = :eid"), {"eid": emp_id})
        await admin_session.execute(text("DELETE FROM empreses WHERE id = :eid"), {"eid": emp_id})
        await admin_session.commit()
