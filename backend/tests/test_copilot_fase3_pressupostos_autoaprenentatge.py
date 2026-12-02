"""Fase 3 — Verificació del Copilot de Pressupostos amb Autoaprenentatge HITL (Zero Mock + RLS).

Comprova amb PostgreSQL real + Túnel Invers WSS real:
1) Comparació amb pressupostos anteriors aprovats i OTs tancades similars (autoaprenentatge d'hores i materials).
2) Autocompletat d'eines disponibles, vehicle lliure (excloent ocupats avui i en taller) i operari per especialitat.
3) Integració de la skill `pressupostos_ia/SKILL.md` en 1 sola inferència local.
4) Principi Man-in-the-Loop (`PENDENT_AUDITORIA`, 0 pressupostos definitius creats sense confirmació).
5) RBAC `ENGINYER` (oculta preus preservant recursos operatius) i aïllament multi-tenant RLS.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict
from zoneinfo import ZoneInfo

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.main import app
from app.models.models import (
    Article,
    Client,
    EinaCustodia,
    Empresa,
    Magatzem,
    OrdreTreball,
    Pressupost,
    Usuari,
    Vehicle,
)
from app.services.sovereign_storage import SovereignStorageGateway, inicialitzar_arbre_carpetes_disc
from app.services.sovereign_sync_service import sincronitzar_entitats_empresa_al_disc
from tests.wss_test_helpers import live_empresa_wss_context, save_test_copilot_v4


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
async def test_fase3_pressupost_copilot_autoaprenentatge_recursos_hitl_rbac_i_rls(
    admin_session: Any, tmp_path: Path
) -> None:
    avui = datetime.now(ZoneInfo("Europe/Madrid")).date()

    emp_a = uuid.uuid4()
    emp_b = uuid.uuid4()
    tok_a = f"svlt_f3a_{uuid.uuid4().hex[:12]}"
    tok_b = f"svlt_f3b_{uuid.uuid4().hex[:12]}"
    disc_a = tmp_path / f"disc_f3_a_{emp_a.hex[:6]}"
    disc_b = tmp_path / f"disc_f3_b_{emp_b.hex[:6]}"
    inicialitzar_arbre_carpetes_disc(disc_a)
    inicialitzar_arbre_carpetes_disc(disc_b)

    boss_a = uuid.uuid4()
    eng_a = uuid.uuid4()
    op_frigo = uuid.uuid4()
    op_elec = uuid.uuid4()
    boss_b = uuid.uuid4()

    admin_session.add_all(
        [
            Empresa(
                id=emp_a,
                nom="SEVALORMANTE Pressupostos",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="sevmf3-" + uuid.uuid4().hex[:5],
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
                nom="Empresa Rival F3 SL",
                nif="B" + uuid.uuid4().hex[:8].upper(),
                subdomini="rivf3-" + uuid.uuid4().hex[:5],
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
            Usuari(id=boss_a, empresa_id=emp_a, nif="11111111A", nom="Direcció", cognoms="A", rol="BOSS"),
            Usuari(id=eng_a, empresa_id=emp_a, nif="22222222B", nom="Enginyer", cognoms="A", rol="ENGINYER"),
            Usuari(
                id=op_frigo,
                empresa_id=emp_a,
                nif="33333333C",
                nom="Pau",
                cognoms="Frigorista",
                rol="OPERARI",
                especialitat="FRIGORISTA",
                estat_operatiu="DISPONIBLE",
                cost_hora_eur=48.0,
            ),
            Usuari(
                id=op_elec,
                empresa_id=emp_a,
                nif="44444444D",
                nom="Marc",
                cognoms="Electricista",
                rol="OPERARI",
                especialitat="ELECTRICITAT",
                estat_operatiu="DISPONIBLE",
                cost_hora_eur=45.0,
            ),
            Usuari(id=boss_b, empresa_id=emp_b, nif="55555555E", nom="Boss", cognoms="B", rol="BOSS"),
        ]
    )

    cli_a = uuid.uuid4()
    mag_a = uuid.uuid4()
    admin_session.add_all(
        [
            Client(
                id=cli_a,
                empresa_id=emp_a,
                codi="CLI-FR-01",
                rao_social="Mercat Frigorífic del Vallès S.L.",
                nif="B66778899",
                adreca_fiscal="Polígon Nord 4, Granollers",
            ),
            Magatzem(id=mag_a, empresa_id=emp_a, nom="Magatzem Central", tipus="CENTRAL"),
        ]
    )

    # Articles reals
    art_gas = uuid.uuid4()
    art_filtre = uuid.uuid4()
    art_valvula = uuid.uuid4()
    art_cable = uuid.uuid4()
    admin_session.add_all(
        [
            Article(
                id=art_gas,
                empresa_id=emp_a,
                referencia_inventari="GAS-R449A",
                nom="Gas refrigerant R-449A",
                familia="REFRIGERANTS",
                unitat_mesura="KG",
                preu_cost=30.0,
                preu_venda=58.0,
                estoc_total_actual=45.0,
            ),
            Article(
                id=art_filtre,
                empresa_id=emp_a,
                referencia_inventari="FIL-DES-38",
                nom="Filtre deshidratador 3/8",
                familia="RECANVIS_FRED",
                unitat_mesura="UNITAT",
                preu_cost=15.0,
                preu_venda=35.0,
                estoc_total_actual=12.0,
            ),
            Article(
                id=art_valvula,
                empresa_id=emp_a,
                referencia_inventari="VAL-EXP-DF",
                nom="Vàlvula d'expansió Danfoss",
                familia="RECANVIS_FRED",
                unitat_mesura="UNITAT",
                preu_cost=80.0,
                preu_venda=145.0,
                estoc_total_actual=4.0,
            ),
            Article(
                id=art_cable,
                empresa_id=emp_a,
                referencia_inventari="CAB-6MM",
                nom="Cable elèctric 6mm2 lliure halògens",
                familia="ELECTRICITAT",
                unitat_mesura="METRE",
                preu_cost=1.1,
                preu_venda=2.4,
                estoc_total_actual=300.0,
            ),
        ]
    )

    # Vehicles reals: 1 ocupat AVUI, 1 lliure AVUI (ITV vigent), 1 en taller
    veh_ocupat = uuid.uuid4()
    veh_lliure = uuid.uuid4()
    veh_taller = uuid.uuid4()
    admin_session.add_all(
        [
            Vehicle(
                id=veh_ocupat,
                empresa_id=emp_a,
                matricula="1111-AAA",
                marca="Renault",
                model="Master Furgoneta",
                estat="DISPONIBLE",
                data_proxima_itv=avui + timedelta(days=180),
            ),
            Vehicle(
                id=veh_lliure,
                empresa_id=emp_a,
                matricula="2222-BBB",
                marca="Ford",
                model="Transit Furgoneta Taller",
                estat="DISPONIBLE",
                data_proxima_itv=avui + timedelta(days=200),
            ),
            Vehicle(
                id=veh_taller,
                empresa_id=emp_a,
                matricula="3333-CCC",
                marca="Citroën",
                model="Berlingo",
                estat="TALLER",
                data_proxima_itv=avui + timedelta(days=90),
            ),
        ]
    )
    await admin_session.flush()

    # OT activa AVUI que ocupa `veh_ocupat` i `eina_ocupada`
    ot_avui_busy = uuid.uuid4()
    ot_hist_fred = uuid.uuid4()
    admin_session.add_all(
        [
            OrdreTreball(
                id=ot_avui_busy,
                empresa_id=emp_a,
                codi="OT-BUSY-AVUI",
                client_id=cli_a,
                titol="Revisió quadre elèctric",
                adreca="C/ Indústria 1",
                estat="EN_CURS",
                data_planificacio=avui,
                cap_de_colla_id=op_elec,
                vehicle_id=veh_ocupat,
            ),
            OrdreTreball(
                id=ot_hist_fred,
                empresa_id=emp_a,
                codi="OT-HIST-FRED-01",
                client_id=cli_a,
                titol="Reparació fuita cambra frigorífica sector nord",
                descripcio="Fuita de refrigerant R-449A i canvi de filtre deshidratador",
                adreca="Polígon Nord 4",
                estat="FINALITZADA",
                data_planificacio=avui - timedelta(days=15),
                cap_de_colla_id=op_frigo,
                vehicle_id=veh_lliure,
                hores_imputades_facturables=5.0,
            ),
        ]
    )
    await admin_session.flush()

    eina_buit = uuid.uuid4()
    eina_det = uuid.uuid4()
    eina_ocupada = uuid.uuid4()
    admin_session.add_all(
        [
            EinaCustodia(
                id=eina_buit,
                empresa_id=emp_a,
                nom="Bomba de buit doble efecte",
                model="Rothenberger RoAirVac",
                numero_serie=f"SN-BV-{uuid.uuid4().hex[:6]}",
                estat="DISPONIBLE",
                magatzem_id=mag_a,
                observacions="Equip frigorífic de buit i nitrogen",
            ),
            EinaCustodia(
                id=eina_det,
                empresa_id=emp_a,
                nom="Detector de fuites de gas refrigerant",
                model="Testo 316-3",
                numero_serie=f"SN-DT-{uuid.uuid4().hex[:6]}",
                estat="DISPONIBLE",
                magatzem_id=mag_a,
            ),
            EinaCustodia(
                id=eina_ocupada,
                empresa_id=emp_a,
                nom="Bomba de buit auxiliar",
                model="Value V-i240",
                numero_serie=f"SN-OC-{uuid.uuid4().hex[:6]}",
                estat="ASSIGNADA",
                ordre_treball_id=ot_avui_busy,
                magatzem_id=mag_a,
            ),
        ]
    )
    await admin_session.commit()

    def _quote_llm_reply(req_body: Dict[str, Any]) -> Dict[str, Any]:
        content = json.dumps(
            {
                "resum_tecnic": (
                    "Localització i reparació de fuita de refrigerant R-449A a cambra frigorífica, "
                    "substitució de filtre deshidratador, prova d'estanquitat amb nitrogen sec, buit profund i càrrega."
                ),
                "hores_proposades": 4.5,
                "termini_execucio": "Execució en 1 jornada laboral",
                "notes_exclusions": "Taxa CAF del refrigerant subjecta als quilos nets reals carregats.",
                "article_ids_seleccionats": [str(art_gas), str(art_filtre)],
                "eina_ids_seleccionades": [str(eina_buit), str(eina_det)],
                "vehicle_id_seleccionat": str(veh_lliure),
                "operari_id_seleccionat": str(op_frigo),
            }
        )
        return {
            "id": "chatcmpl-f3-quote",
            "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        }

    await save_test_copilot_v4(
        db=admin_session,
        empresa_id=emp_a,
        system_prompt="Ets el Copilot de SEVALORMANTE (fred industrial i climatització).",
        vertical="CLIMAPRO",
        disk_a=disc_a,
    )
    await save_test_copilot_v4(
        db=admin_session,
        empresa_id=emp_b,
        system_prompt="Ets el Copilot d'Empresa Rival F3.",
        vertical="ELECTRICPRO",
        disk_a=disc_b,
    )

    headers_boss_a = {"Authorization": f"Bearer {_jwt(boss_a, emp_a, 'BOSS')}"}
    headers_eng_a = {"Authorization": f"Bearer {_jwt(eng_a, emp_a, 'ENGINYER')}"}
    headers_boss_b = {"Authorization": f"Bearer {_jwt(boss_b, emp_b, 'BOSS')}"}

    async with live_empresa_wss_context(
        emp_a, tok_a, disc_a, model_name="qwen3-4b", reply_builder=_quote_llm_reply
    ) as wss_a:
        await sincronitzar_entitats_empresa_al_disc(
            admin_session,
            emp_a,
            categories=[
                "clients",
                "operaris",
                "vehicles",
                "magatzem_articles",
                "magatzem_eines",
                "ots_actives",
                "ots_historic",
            ],
            only_missing=False,
        )

        # Desar 2 pressupostos històrics APROVATS reals al disc sobirà per provar l'autoaprenentatge
        await SovereignStorageGateway.desar_entitat_json(
            admin_session,
            emp_a,
            "pressupostos",
            str(uuid.uuid4()),
            {
                "id": str(uuid.uuid4()),
                "numero": "P-2026/014",
                "titol": "Reparació fuita gas cambra frigorífica",
                "descripcio": "Fuita de gas R-449A i substitució de filtre deshidratador",
                "estat": "APROVAT",
                "vehicle_id": str(veh_lliure),
                "eines_ids": [str(eina_buit), str(eina_det)],
                "linies": [
                    {"article_id": str(art_filtre), "tipus_linia": "MATERIAL", "concepte": "Filtre deshidratador 3/8", "quantitat": 2.0, "preu_unitari": 35.0},
                    {"article_id": str(art_valvula), "tipus_linia": "MATERIAL", "concepte": "Vàlvula d'expansió Danfoss", "quantitat": 1.0, "preu_unitari": 145.0},
                    {"operari_id": str(op_frigo), "tipus_linia": "MA_OBRA", "concepte": "Mà d'obra frigorista", "quantitat": 4.0, "preu_unitari": 48.0},
                ],
                "total": 407.0,
            },
        )
        await SovereignStorageGateway.desar_entitat_json(
            admin_session,
            emp_a,
            "pressupostos",
            str(uuid.uuid4()),
            {
                "id": str(uuid.uuid4()),
                "numero": "P-2026/019",
                "titol": "Recàrrega refrigerant R-449A cambra frigorífica",
                "descripcio": "Recuperació i recàrrega de gas R-449A",
                "estat": "APROVAT",
                "vehicle_id": str(veh_lliure),
                "eines_ids": [str(eina_buit)],
                "linies": [
                    {"article_id": str(art_gas), "tipus_linia": "MATERIAL", "concepte": "Gas refrigerant R-449A", "quantitat": 5.0, "preu_unitari": 58.0},
                    {"operari_id": str(op_frigo), "tipus_linia": "MA_OBRA", "concepte": "Mà d'obra frigorista", "quantitat": 3.5, "preu_unitari": 48.0},
                ],
                "total": 458.0,
            },
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1) Generació completa com a BOSS
            r_boss = await ac.post(
                "/api/v1/gestio/pressupostos/generar-ia",
                json={
                    "titol": "Reparació fuita cambra frigorífica",
                    "descripcio": "Pèrdua de gas R-449A i canvi de filtre deshidratador",
                    "client_id": str(cli_a),
                    "data_prevista": avui.isoformat(),
                },
                headers=headers_boss_a,
            )
            assert r_boss.status_code == 200, r_boss.text
            d_boss = r_boss.json()
            assert d_boss["status"] == "PENDENT_AUDITORIA"
            draft = d_boss["draft"]

            # Autoaprenentatge real d'històric (2 pressupostos aprovats + 1 OT tancada de 5.0h -> ~4.5h)
            apr = draft["aprenentatge_historic"]
            assert apr["pressupostos_similars_comparats"] >= 2
            assert apr["ots_tancades_comparades"] >= 1
            assert apr["origen_hores"] == "aprenentatge_pressupostos_i_ots"
            assert apr["skill_pressupostos_activa"] is True
            assert draft["hores_proposades"] == pytest.approx(4.5)

            # Operari per especialitat FRIGORISTA (mai l'electricista)
            assert draft["operari_proposat"] is not None
            assert draft["operari_proposat"]["id"] == str(op_frigo)
            assert draft["operari_proposat"]["especialitat"] == "FRIGORISTA"
            assert draft["operari_proposat"]["cost_hora_eur"] == pytest.approx(48.0)

            # Vehicle LLIURE avui (`2222-BBB`, mai `1111-AAA` ocupat ni `3333-CCC` en taller)
            assert draft["vehicle_proposat"] is not None
            assert draft["vehicle_proposat"]["matricula"] == "2222-BBB"
            assert draft["vehicle_proposat"]["lliure"] is True

            # Eines disponibles i pertinents (inclou Bomba de buit, MAI l'eina ocupada en OT d'avui)
            eina_ids_prop = {e["id"] for e in draft["eines_proposades"]}
            assert str(eina_buit) in eina_ids_prop
            assert str(eina_ocupada) not in eina_ids_prop

            # Partides: materials apresos + línia MA_OBRA amb hores apreses i operari especialista
            mat_ids = {lin.get("article_id") for lin in draft["linies"] if lin.get("tipus_linia") == "MATERIAL"}
            assert str(art_filtre) in mat_ids
            assert str(art_gas) in mat_ids
            assert str(art_cable) not in mat_ids  # Distractor elèctric exclòs
            mo_lines = [lin for lin in draft["linies"] if lin.get("tipus_linia") == "MA_OBRA"]
            assert len(mo_lines) == 1
            assert mo_lines[0]["operari_id"] == str(op_frigo)
            assert mo_lines[0]["quantitat"] == pytest.approx(4.5)
            assert mo_lines[0]["preu_unitari"] == pytest.approx(48.0)
            assert draft["total_estimat"] is not None and draft["total_estimat"] > 0

            # Verificar que la skill `pressupostos_ia` ha viatjat al prompt del LLM local amb Qwen3 no-think ràpid
            post_calls = [c["body"] for c in wss_a["llm_calls"] if c.get("method") == "POST"]
            assert len(post_calls) == 1
            assert "<skill_pressupostos>" in post_calls[0]["messages"][0]["content"]
            assert "### glossari_i_criteris" not in post_calls[0]["messages"][0]["content"]
            assert post_calls[0].get("chat_template_kwargs") == {"enable_thinking": False}
            assert post_calls[0].get("reasoning_effort") == "none"
            assert "response_format" not in post_calls[0]
            assert int(post_calls[0].get("max_tokens") or 0) <= 360

            # HITL estricte: 0 pressupostos definitius creats a PostgreSQL sense validació humana
            pres_bd = (
                await admin_session.execute(select(Pressupost).where(Pressupost.empresa_id == emp_a))
            ).scalars().all()
            assert len(pres_bd) == 0

            # 2) RBAC ENGINYER: manté tots els recursos operatius però oculta preus i total
            r_eng = await ac.post(
                "/api/v1/gestio/pressupostos/generar-ia",
                json={
                    "titol": "Reparació fuita cambra frigorífica",
                    "descripcio": "Pèrdua de gas R-449A i canvi de filtre deshidratador",
                    "client_id": str(cli_a),
                    "data_prevista": avui.isoformat(),
                },
                headers=headers_eng_a,
            )
            assert r_eng.status_code == 200, r_eng.text
            d_eng = r_eng.json()["draft"]
            assert d_eng["total_estimat"] is None
            assert all(lin["preu_unitari"] is None for lin in d_eng["linies"])
            assert d_eng["operari_proposat"]["id"] == str(op_frigo)
            assert d_eng["operari_proposat"]["cost_hora_eur"] is None
            assert d_eng["vehicle_proposat"]["matricula"] == "2222-BBB"

    # 3) Aïllament RLS multi-tenant: Empresa B mai veu l'històric ni recursos d'Empresa A
    async with live_empresa_wss_context(
        emp_b, tok_b, disc_b, model_name="qwen3-4b", reply_builder=_quote_llm_reply
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_b = await ac.post(
                "/api/v1/gestio/pressupostos/generar-ia",
                json={
                    "titol": "Reparació fuita cambra frigorífica",
                    "descripcio": "Pèrdua de gas R-449A",
                },
                headers=headers_boss_b,
            )
            assert r_b.status_code == 200, r_b.text
            d_b = r_b.json()["draft"]
            assert d_b["aprenentatge_historic"]["pressupostos_similars_comparats"] == 0
            assert d_b["aprenentatge_historic"]["ots_tancades_comparades"] == 0
            assert d_b["vehicle_proposat"] is None
            assert d_b["eines_proposades"] == []
            assert d_b["operari_proposat"] is None or d_b["operari_proposat"]["id"] != str(op_frigo)


@pytest.mark.asyncio
async def test_fase3_qwen3_reasoning_truncat_cap_503_fals_avis_especialitat_i_filtre_outlier_hores(
    admin_session: Any, tmp_path: Path
) -> None:
    """Reprodueix el log real de producció de LM Studio (`qwen3-4b`, `content: ""`, `reasoning_content`,
    `finish_reason: "length"`, 358/360 tokens) i verifica:
    1) Cap 503 fals 'LM Studio/Ollama local no respon a 127.0.0.1:1234' quan el servidor respon HTTP 200.
    2) Recuperació neta en el reintent sense `json_schema` (Sub-escenari A -> `origen_resum == "llm_local"`).
    3) Recuperació determinista HITL si el model persisteix truncat en `reasoning_content` (Sub-escenari B).
    4) Avís HITL quan l'únic operari disponible té una especialitat d'un altre domini (`OBRA_CIVIL` vs elèctric).
    5) Filtre d'outliers d'hores: un pressupost gran antic de 96 h a baixa similitud no infla les hores.
    """
    avui = datetime.now(ZoneInfo("Europe/Madrid")).date()
    emp_id = uuid.uuid4()
    tok = f"svlt_qwen3len_{uuid.uuid4().hex[:10]}"
    disc = tmp_path / f"disc_qwen3_{emp_id.hex[:6]}"
    inicialitzar_arbre_carpetes_disc(disc)

    boss_id = uuid.uuid4()
    op_civil = uuid.uuid4()
    cli_id = uuid.uuid4()
    mag_id = uuid.uuid4()
    art_bat = uuid.uuid4()
    veh_id = uuid.uuid4()

    admin_session.add(
        Empresa(
            id=emp_id,
            nom="SEVALORMANTE",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="sevm-q3-" + uuid.uuid4().hex[:5],
            vertical="ELECTRICPRO",
            pla_subscripcio="ENTERPRISE",
            estat_pagament="ACTIU",
            disc_dur_url=f"wss-tunnel://{emp_id}",
            node_ia_url=f"wss-tunnel://{emp_id}",
            vault_token=tok,
            feature_copilot_ia=True,
            node_ia_actiu=True,
        )
    )
    await admin_session.flush()

    admin_session.add_all(
        [
            Usuari(id=boss_id, empresa_id=emp_id, nif="10101010A", nom="Miquel", cognoms="Direcció", rol="BOSS", estat="ACTIU"),
            Usuari(
                id=op_civil,
                empresa_id=emp_id,
                nif="20202020B",
                nom="Pau",
                cognoms="Baixa",
                rol="OPERARI",
                estat="ACTIU",
                especialitat="OBRA_CIVIL",
                cost_hora_eur=Decimal("42.00"),
            ),
            Client(id=cli_id, empresa_id=emp_id, codi="CLI-BAT", rao_social="Client Bateria SL", nif="B99988877"),
            Magatzem(id=mag_id, empresa_id=emp_id, nom="Magatzem Central", tipus="CENTRAL"),
            Article(
                id=art_bat,
                empresa_id=emp_id,
                referencia_inventari="BAT-MOD-48V",
                nom="Mòdul Bateria LFP 48V 5kWh",
                familia="ELECTRICITAT",
                unitat_mesura="UNITAT",
                preu_venda=Decimal("980.00"),
                estoc_total_actual=Decimal("4.00"),
                actiu=True,
            ),
            Vehicle(
                id=veh_id,
                empresa_id=emp_id,
                matricula="5555-ELE",
                marca="Iveco",
                model="Daily",
                estat="DISPONIBLE",
                data_proxima_itv=avui + timedelta(days=180),
            ),
        ]
    )
    await admin_session.commit()

    await save_test_copilot_v4(
        db=admin_session,
        empresa_id=emp_id,
        system_prompt="Ets el Copilot de SEVALORMANTE.",
        vertical="ELECTRICPRO",
        disk_a=disc,
    )

    # Resposta exacta del log real de LM Studio (358 reasoning_tokens, content="", finish_reason="length")
    truncated_qwen3_resp: Dict[str, Any] = {
        "id": "chatcmpl-real-qwen3-truncated",
        "object": "chat.completion",
        "model": "qwen3-4b",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "Okay, let's tackle this. The user wants me to prepare the technical justification...",
                    "tool_calls": [],
                },
                "finish_reason": "length",
            }
        ],
        "usage": {
            "prompt_tokens": 900,
            "completion_tokens": 360,
            "total_tokens": 1260,
            "completion_tokens_details": {"reasoning_tokens": 358},
        },
    }

    mode_holder = {"mode": "normal_text"}

    def _qwen3_reply_builder(req_body: Dict[str, Any]) -> Dict[str, Any]:
        # Mai ha d'intentar carregar un model multimodal `-vl-` (evita cold-load de 31s)
        assert "-vl-" not in str(req_body.get("model") or "").lower()
        if mode_holder["mode"] == "normal_text":
            return {
                "id": "chatcmpl-fast-text-ok",
                "object": "chat.completion",
                "model": req_body.get("model", "qwen3-4b"),
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "Intervenció elèctrica per a reparació i verificació de bateria 48V amb substitució de mòdul i proves de seguretat.",
                        },
                    }
                ],
            }
        # Mode truncat real de Qwen3 (`content=""`, `reasoning_content`, `finish_reason="length"`)
        return truncated_qwen3_resp

    headers_boss = {"Authorization": f"Bearer {_jwt(boss_id, emp_id, 'BOSS')}"}

    async with live_empresa_wss_context(
        emp_id, tok, disc, model_name="qwen3-4b", reply_builder=_qwen3_reply_builder
    ) as wss_ctx:
        await sincronitzar_entitats_empresa_al_disc(
            admin_session,
            emp_id,
            categories=["clients", "operaris", "vehicles", "magatzem_articles", "magatzem_eines"],
            only_missing=False,
        )

        # Pressupost gran antic de 96 h amb similitud moderada (outlier que NO ha d'inflar les hores)
        await SovereignStorageGateway.desar_entitat_json(
            admin_session,
            emp_id,
            "pressupostos",
            str(uuid.uuid4()),
            {
                "id": str(uuid.uuid4()),
                "numero": "P-2025/099",
                "titol": "Instal·lació elèctrica nau industrial completa i bateria",
                "descripcio": "Quadres generals, escomesa, cablejat complet de nau i sala de bateries",
                "estat": "APROVAT",
                "linies": [
                    {"operari_id": str(op_civil), "tipus_linia": "MA_OBRA", "concepte": "Mà d'obra nau", "quantitat": 96.0, "preu_unitari": 42.0},
                ],
                "total": 4032.0,
            },
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # Sub-escenari A: 1 sola crida ràpida en text pla sense GBNF pesat -> 200 OK immediat!
            r_a = await ac.post(
                "/api/v1/gestio/pressupostos/generar-ia",
                json={
                    "titol": "Reparació Bateria",
                    "descripcio": "Reparació de mòdul de bateria en instal·lació elèctrica 48V",
                    "client_id": str(cli_id),
                    "data_prevista": avui.isoformat(),
                },
                headers=headers_boss,
            )
            assert r_a.status_code == 200, r_a.text
            d_a = r_a.json()["draft"]
            assert d_a["aprenentatge_historic"]["origen_resum"] == "llm_local"
            assert "bateria" in (d_a["resum_tecnic"] or "").lower()
            # Avís HITL: l'únic operari és OBRA_CIVIL en una feina d'ELECTRICITAT_SOLAR
            assert d_a["operari_proposat"]["id"] == str(op_civil)
            assert d_a["operari_proposat"]["especialitat_coincident"] is False
            assert "avís HITL" in d_a["operari_proposat"]["motiu"]
            # Filtre d'outlier: les 96 h de la nau industrial NO s'han d'heretar com a 58 h ni 96 h
            assert d_a["hores_proposades"] is not None and d_a["hores_proposades"] <= 10.0

            # Sub-escenari B: Qwen3 retorna `content=""` + `reasoning_content` + `finish_reason="length"` ->
            # degrada directament en 1 sola crida (MAI reintent lent amb qwen2.5-vl ni 503 fals!) a 200 OK HITL
            mode_holder["mode"] = "always_truncated"
            r_b = await ac.post(
                "/api/v1/gestio/pressupostos/generar-ia",
                json={
                    "titol": "Reparació Bateria",
                    "descripcio": "Reparació de mòdul de bateria en instal·lació elèctrica 48V",
                    "client_id": str(cli_id),
                    "data_prevista": avui.isoformat(),
                },
                headers=headers_boss,
            )
            assert r_b.status_code == 200, r_b.text
            d_b = r_b.json()["draft"]
            assert d_b["aprenentatge_historic"]["origen_resum"] == "determinista_per_truncament_reasoning"
            assert d_b["resum_tecnic"] and "Reparació Bateria" in d_b["resum_tecnic"]
            assert d_b["vehicle_proposat"]["matricula"] == "5555-ELE"
            assert any(lin.get("article_id") == str(art_bat) for lin in d_b["linies"])

            # Exactament 2 POSTs totals (1 per petició, 0 reintents lents, 0 cold-load de `-vl-`)
            post_bodies = [c["body"] for c in wss_ctx["llm_calls"] if c.get("method") == "POST"]
            assert len(post_bodies) == 2
            assert all(b.get("chat_template_kwargs") == {"enable_thinking": False} for b in post_bodies)
            assert all(b.get("reasoning_effort") == "none" for b in post_bodies)
            assert all("response_format" not in b for b in post_bodies)
