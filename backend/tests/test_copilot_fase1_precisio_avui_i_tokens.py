"""Fase 1 — Verificació de precisió temporal (avui/en curs), separació FACTURADA i estalvi de tokens.

Reprodueix el cas real de producció reportat («eines actives en curs?» / «feines actives en curs?»)
amb PostgreSQL real + Túnel Invers WSS real + verificació d'aïllament multi-tenant RLS (Zero Mock).
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict
from zoneinfo import ZoneInfo

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app
from app.models.models import Client, EinaCustodia, Empresa, Magatzem, OrdreTreball, Usuari
from app.services.copilot.engine import _serialize_compact_executions
from app.services.sovereign_storage import inicialitzar_arbre_carpetes_disc
from app.services.sovereign_sync_service import sincronitzar_entitats_empresa_al_disc
from tests.wss_test_helpers import live_empresa_wss_context, save_test_copilot_v4


def _make_jwt(usuari_id: uuid.UUID, empresa_id: uuid.UUID, rol: str = "BOSS") -> str:
    return jwt.encode(
        {
            "sub": str(usuari_id),
            "empresa_id": str(empresa_id),
            "rol": rol,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )


@pytest.mark.asyncio
async def test_fase1_cas_real_eines_i_feines_actives_avui_estalvi_tokens_i_rls(
    admin_session: Any, tmp_path: Path
) -> None:
    """Verifica:
    1) OT-7261 (FACTURADA) es sincronitza a `ots_historic` i MAI a `ots_actives`.
    2) Amb 5 OTs ASSIGNADA d'altres dies (20/11, 26/11, 27/11) i 0 d'avui, tant
       «eines actives en curs?» com «feines actives en curs?» validen data d'avui i retornen 0 actives avui.
    3) Quan es crea una OT activa per avui amb una eina assignada, ambdues consultes retornen només la d'avui.
    4) El Router rep `DATA ACTUAL: YYYY-MM-DD` sense duplicar les 38 descripcions d'eines,
       i `<dades_empresa>` elimina duplicats (`ordres_treball` + `missatge` quan hi ha files).
    5) RLS multi-tenant: una Empresa B no pot veure ni OTs ni eines de l'Empresa A.
    """
    avui = datetime.now(ZoneInfo("Europe/Madrid")).date()
    data_passada_1 = date(2026, 11, 26) if avui != date(2026, 11, 26) else avui - timedelta(days=5)
    data_passada_2 = date(2026, 11, 27) if avui != date(2026, 11, 27) else avui - timedelta(days=4)
    data_passada_3 = date(2026, 11, 20) if avui != date(2026, 11, 20) else avui - timedelta(days=10)
    data_facturada = date(2026, 11, 2) if avui != date(2026, 11, 2) else avui - timedelta(days=25)

    emp_a = uuid.uuid4()
    emp_b = uuid.uuid4()
    tok_a = f"svlt_f1a_{uuid.uuid4().hex[:12]}"
    tok_b = f"svlt_f1b_{uuid.uuid4().hex[:12]}"
    disc_a = tmp_path / f"disc_f1_a_{emp_a.hex[:6]}"
    disc_b = tmp_path / f"disc_f1_b_{emp_b.hex[:6]}"
    inicialitzar_arbre_carpetes_disc(disc_a)
    inicialitzar_arbre_carpetes_disc(disc_b)

    boss_a = uuid.uuid4()
    boss_b = uuid.uuid4()
    op_marc = uuid.uuid4()
    op_pau = uuid.uuid4()

    admin_session.add_all(
        [
            Empresa(
                id=emp_a,
                nom="SEVALORMANTE",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="sevmante-" + uuid.uuid4().hex[:5],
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
                nom="Altra Empresa Aïllada SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="altra-" + uuid.uuid4().hex[:5],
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
            Usuari(id=boss_a, empresa_id=emp_a, nif="11111111A", nom="Direcció", cognoms="Sevalormante", rol="BOSS"),
            Usuari(id=op_marc, empresa_id=emp_a, nif="22222222B", nom="MARC", cognoms="ROVIRA CURTO", rol="OPERARI"),
            Usuari(id=op_pau, empresa_id=emp_a, nif="33333333C", nom="Pau", cognoms="Baixa", rol="OPERARI"),
            Usuari(id=boss_b, empresa_id=emp_b, nif="44444444D", nom="Boss", cognoms="Altra", rol="BOSS"),
        ]
    )
    cli_id = uuid.uuid4()
    mag_id = uuid.uuid4()
    admin_session.add_all(
        [
            Client(
                id=cli_id,
                empresa_id=emp_a,
                codi="CLI-SM-01",
                rao_social="Ingeniería Cantábrica S.A.",
                nif="A39001122",
                adreca_fiscal="Polígon Nord 12",
            ),
            Magatzem(id=mag_id, empresa_id=emp_a, nom="Magatzem Central", tipus="CENTRAL"),
        ]
    )
    await admin_session.flush()

    # Exactament les 6 OTs del cas real reportat
    ot_e0a509 = uuid.uuid4()
    ots_seed = [
        OrdreTreball(
            id=ot_e0a509,
            empresa_id=emp_a,
            codi="OT-E0A509",
            client_id=cli_id,
            titol="Reparacio canvi de tanca perimetral",
            adreca="Polígon Nord 12",
            estat="ASSIGNADA",
            data_planificacio=data_passada_1,
            cap_de_colla_id=op_marc,
        ),
        OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_a,
            codi="OT-2731",
            client_id=cli_id,
            titol="Revisio Instalacio Solar 800W",
            adreca="Polígon Sud 4",
            estat="ASSIGNADA",
            data_planificacio=data_passada_2,
            cap_de_colla_id=op_pau,
        ),
        OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_a,
            codi="OT-2839",
            client_id=cli_id,
            titol="Instalacio equip solar",
            adreca="C/ Indústria 8",
            estat="ASSIGNADA",
            data_planificacio=data_passada_1,
            cap_de_colla_id=op_pau,
        ),
        OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_a,
            codi="OT-6999",
            client_id=cli_id,
            titol="Instalacio Caldera de Gas",
            adreca="Av. Catalunya 22",
            estat="ASSIGNADA",
            data_planificacio=data_passada_1,
            cap_de_colla_id=op_pau,
        ),
        OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_a,
            codi="OT-7261",
            client_id=cli_id,
            titol="reparacio caldera Roca",
            adreca="C/ Major 15",
            estat="FACTURADA",
            data_planificacio=data_facturada,
            cap_de_colla_id=op_pau,
        ),
        OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_a,
            codi="OT-7380",
            client_id=cli_id,
            titol="Instalacio placa solar",
            adreca="Camí Ral 3",
            estat="ASSIGNADA",
            data_planificacio=data_passada_3,
            cap_de_colla_id=op_pau,
        ),
    ]
    admin_session.add_all(ots_seed)
    await admin_session.flush()

    # Eina vinculada a una OT antiga (NO d'avui) i una eina disponible a nau
    admin_session.add_all(
        [
            EinaCustodia(
                id=uuid.uuid4(),
                empresa_id=emp_a,
                nom="Bomba de buit doble efecte",
                model="Rothenberger RoAirVac",
                numero_serie=f"SN-VAC-{uuid.uuid4().hex[:6]}",
                estat="ASSIGNADA",
                custodiat_per_operari_id=op_marc,
                ordre_treball_id=ot_e0a509,
                magatzem_id=mag_id,
            ),
            EinaCustodia(
                id=uuid.uuid4(),
                empresa_id=emp_a,
                nom="Detector de fuites electrònic",
                model="Testo 316-3",
                numero_serie=f"SN-DET-{uuid.uuid4().hex[:6]}",
                estat="DISPONIBLE",
                magatzem_id=mag_id,
            ),
        ]
    )
    await admin_session.commit()

    def _smart_router_and_synth(req_body: Dict[str, Any]) -> Dict[str, Any]:
        msgs = req_body.get("messages") or []
        resp_fmt = req_body.get("response_format") or {}
        user_txt = str((msgs[-1] or {}).get("content") or "")

        if resp_fmt.get("type") in ("json_schema", "json_object"):
            import re as _re

            q_low = user_txt.lower()
            if _re.search(r"\beines\s+actives\b", q_low):
                content = json.dumps(
                    {
                        "skills": ["logistica_estoc"],
                        "calls": [{"tool": "get_eines_stock", "args": {"nomes_actives": True}}],
                    }
                )
            else:
                content = json.dumps(
                    {
                        "skills": ["planificacio_equip"],
                        "calls": [{"tool": "get_work_orders", "args": {"data": "avui", "estat": "EN_CURS"}}],
                    }
                )
        else:
            # En síntesi, llegeix realment `<dades_empresa>` per validar coherència numèrica
            if '"total": 0' in user_txt or '"ordres": []' in user_txt or '"eines": []' in user_txt:
                content = f"Avui ({avui.strftime('%d/%m/%Y')}) no hi ha cap element actiu en curs."
            elif "OT-AVUI-01" in user_txt or "Recuperadora de gas R-32" in user_txt:
                if "Recuperadora de gas R-32" in user_txt:
                    content = f"Avui ({avui.strftime('%d/%m/%Y')}) hi ha 1 eina activa en curs: Recuperadora de gas R-32 a OT-AVUI-01."
                else:
                    content = f"Avui ({avui.strftime('%d/%m/%Y')}) hi ha 1 ordre activa en curs: OT-AVUI-01."
            else:
                content = "Consulta completada."

        return {
            "id": "chatcmpl-f1",
            "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        }

    await save_test_copilot_v4(
        db=admin_session,
        empresa_id=emp_a,
        system_prompt="Ets el Copilot de SEVALORMANTE.",
        vertical="CLIMAPRO",
        disk_a=disc_a,
    )
    await save_test_copilot_v4(
        db=admin_session,
        empresa_id=emp_b,
        system_prompt="Ets el Copilot d'Altra Empresa.",
        vertical="ELECTRICPRO",
        disk_a=disc_b,
    )

    headers_a = {"Authorization": f"Bearer {_make_jwt(boss_a, emp_a, 'BOSS')}"}
    headers_b = {"Authorization": f"Bearer {_make_jwt(boss_b, emp_b, 'BOSS')}"}

    async with live_empresa_wss_context(
        emp_a, tok_a, disc_a, model_name="qwen3-4b", reply_builder=_smart_router_and_synth
    ) as wss_a:
        sync_res = await sincronitzar_entitats_empresa_al_disc(
            admin_session,
            emp_a,
            categories=["clients", "operaris", "ots_actives", "ots_historic", "magatzem_eines"],
            only_missing=False,
        )
        assert sync_res["online"] is True

        # 1) OT-7261 (FACTURADA) MAI ha d'estar a `06_ordres_treball/actives_buffer`
        actives_files = list((disc_a / "06_ordres_treball" / "actives_buffer").glob("*.json"))
        historic_files = list((disc_a / "06_ordres_treball" / "historic_tancades").glob("*.json"))
        actives_codis = {json.loads(p.read_text(encoding="utf-8"))["codi"] for p in actives_files}
        historic_codis = {json.loads(p.read_text(encoding="utf-8"))["codi"] for p in historic_files}
        assert "OT-7261" not in actives_codis
        assert "OT-7261" in historic_codis

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 2) «eines actives en curs?» -> 0 eines actives avui (cap OT coincideix amb data d'avui)
            r_eines = await ac.post(
                "/api/v1/gestio/copilot/xat",
                json={"pregunta": "eines actives en curs?"},
                headers=headers_a,
            )
            assert r_eines.status_code == 200, r_eines.text
            d_eines = r_eines.json()
            assert d_eines["tool_utilitzada"] == "get_eines_stock"
            assert d_eines["tool_resultat"]["total"] == 0
            assert d_eines["tool_resultat"]["ordres_actives_avui"] == 0
            assert "OT-7261" not in d_eines["resposta"]
            assert "OT-E0A509" not in d_eines["resposta"]

            # Verificar que el Router ha rebut DATA ACTUAL i no duplica 38 descripcions d'eines
            post_calls = [c["body"] for c in wss_a["llm_calls"] if c.get("method") == "POST"]
            assert len(post_calls) >= 1
            router_req = post_calls[0]
            router_sys_txt = router_req["messages"][0]["content"]
            router_usr_txt = router_req["messages"][1]["content"]
            assert f"DATA ACTUAL: {avui.isoformat()}" in router_usr_txt
            assert "Eines autoritzades:\n-" not in router_sys_txt
            assert len(router_sys_txt) < 4800  # Estalvi ~48% sobre els ~8.600 caràcters anteriors

            # 3) «feines actives en curs?» -> 0 OTs per avui (cap de les 5 obertes és d'avui)
            r_feines = await ac.post(
                "/api/v1/gestio/copilot/xat",
                json={"pregunta": "feines actives en curs?"},
                headers=headers_a,
            )
            assert r_feines.status_code == 200, r_feines.text
            d_feines = r_feines.json()
            assert d_feines["tool_utilitzada"] == "get_work_orders"
            assert d_feines["tool_resultat"]["total"] == 0
            assert d_feines["tool_resultat"]["total_avui"] == 0
            assert d_feines["tool_resultat"]["ordres_obertes_altres_dates"] == 5
            assert "OT-7261" not in d_feines["resposta"]

            # 4) Afegim 1 OT real planificada AVUI + 1 eina assignada a aquesta OT
            ot_avui_id = uuid.uuid4()
            admin_session.add(
                OrdreTreball(
                    id=ot_avui_id,
                    empresa_id=emp_a,
                    codi="OT-AVUI-01",
                    client_id=cli_id,
                    titol="Urgència cambra frigorífica CF-02",
                    adreca="Polígon Nord 12",
                    estat="EN_CURS",
                    data_planificacio=avui,
                    cap_de_colla_id=op_marc,
                )
            )
            await admin_session.flush()
            admin_session.add(
                EinaCustodia(
                    id=uuid.uuid4(),
                    empresa_id=emp_a,
                    nom="Recuperadora de gas R-32",
                    model="Promax RG5410A",
                    numero_serie=f"SN-REC-{uuid.uuid4().hex[:6]}",
                    estat="ASSIGNADA",
                    custodiat_per_operari_id=op_marc,
                    ordre_treball_id=ot_avui_id,
                    magatzem_id=mag_id,
                )
            )
            await admin_session.commit()
            await sincronitzar_entitats_empresa_al_disc(
                admin_session,
                emp_a,
                categories=["ots_actives", "magatzem_eines"],
                only_missing=False,
            )

            r_eines_avui = await ac.post(
                "/api/v1/gestio/copilot/xat",
                json={"pregunta": "eines actives en curs?"},
                headers=headers_a,
            )
            assert r_eines_avui.status_code == 200
            res_tool_e = r_eines_avui.json()["tool_resultat"]
            assert res_tool_e["total"] == 1
            assert res_tool_e["eines"][0]["nom"] == "Recuperadora de gas R-32"
            assert res_tool_e["eines"][0]["ordre_treball_codi"] == "OT-AVUI-01"

            r_feines_avui = await ac.post(
                "/api/v1/gestio/copilot/xat",
                json={"pregunta": "feines actives en curs?"},
                headers=headers_a,
            )
            assert r_feines_avui.status_code == 200
            res_tool_f = r_feines_avui.json()["tool_resultat"]
            assert res_tool_f["total"] == 1
            assert res_tool_f["ordres"][0]["codi"] == "OT-AVUI-01"

    # 5) Verificació d'estalvi de tokens a `_serialize_compact_executions`
    sample_exec = [
        {
            "skill": "planificacio_equip",
            "tool": "get_work_orders",
            "resultat": {
                "trobat": True,
                "total": 2,
                "ordres": [
                    {"codi": "OT-1", "titol": "Revisió", "estat": "ASSIGNADA", "data_planificacio": str(avui)},
                    {"codi": "OT-2", "titol": "Muntatge", "estat": "EN_CURS", "data_planificacio": str(avui)},
                ],
                "ordres_treball": [
                    {"codi": "OT-1", "titol": "Revisió", "estat": "ASSIGNADA", "data_planificacio": str(avui)},
                    {"codi": "OT-2", "titol": "Muntatge", "estat": "EN_CURS", "data_planificacio": str(avui)},
                ],
                "missatge": "S'han trobat 2 ordres de treball:\n• OT-1 - Revisió...\n• OT-2 - Muntatge...",
            },
        }
    ]
    raw_len = len(json.dumps(sample_exec, ensure_ascii=False))
    compact_str, _, _ = _serialize_compact_executions(sample_exec)
    parsed_compact = json.loads(compact_str)[0]["resultat"]
    assert "ordres_treball" not in parsed_compact
    assert "missatge" not in parsed_compact
    assert len(compact_str) < raw_len * 0.75

    # 6) Verificació RLS: Empresa B té 0 accés a dades d'Empresa A
    async with live_empresa_wss_context(
        emp_b, tok_b, disc_b, model_name="qwen3-4b", reply_builder=_smart_router_and_synth
    ):
        await sincronitzar_entitats_empresa_al_disc(
            admin_session, emp_b, categories=["ots_actives", "magatzem_eines"], only_missing=False
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_b = await ac.post(
                "/api/v1/gestio/copilot/xat",
                json={"pregunta": "eines actives en curs?"},
                headers=headers_b,
            )
            assert r_b.status_code == 200
            assert r_b.json()["tool_resultat"]["total"] == 0
            assert "OT-AVUI-01" not in r_b.json()["resposta"]
            assert "Recuperadora" not in r_b.json()["resposta"]
