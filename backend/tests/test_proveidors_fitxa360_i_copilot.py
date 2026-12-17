"""Tests d'integració reals (Zero Mock, RLS, Veto Enginyer i Copilot WSS) per a /gestio/proveidors & CAE."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from app.main import app
from app.models.models import (
    Empresa,
    FacturaProveidor,
)
from app.services.copilot.disk_cache import request_disk_cache_scope
from app.services.copilot.handlers.auditoria_marge import SubagentAuditoriaMarge
from app.services.copilot.handlers.logistica import SubagentLogisticaEstoc
from app.services.sovereign_storage import inicialitzar_arbre_carpetes_disc
from tests.wss_test_helpers import live_empresa_wss_context


def _make_headers(empresa_id: uuid.UUID, rol: str, nom: str = "Usuari Test") -> dict[str, str]:
    tok = create_access_token(
        {
            "sub": str(uuid.uuid4()),
            "rol": rol,
            "empresa_id": str(empresa_id),
            "nom": nom,
        }
    )
    return {"Authorization": f"Bearer {tok}", "X-Empresa-ID": str(empresa_id)}


async def _seed_empresa_wss(admin_session, nom: str = "Empresa Proveïdors SL") -> tuple[uuid.UUID, str]:
    emp_id = uuid.uuid4()
    vtok = f"svlt_prv_{uuid.uuid4().hex[:12]}"
    admin_session.add(
        Empresa(
            id=emp_id,
            nom=nom,
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="prv-" + uuid.uuid4().hex[:6],
            vertical="CAMPOPRO",
            pla_subscripcio="PRO",
            estat_pagament="ACTIU",
            disc_dur_url=f"wss-tunnel://{emp_id}",
            node_ia_url=f"wss-tunnel://{emp_id}",
            vault_token=vtok,
            feature_copilot_ia=True,
            node_ia_actiu=True,
        )
    )
    await admin_session.flush()
    return emp_id, vtok


@pytest.mark.asyncio
async def test_proveidors_ocr_revisio_fusio_fitxa360_devolucions_notes_cae_rls_i_copilot(
    admin_session, tmp_path: Path
) -> None:
    emp_a, vtok_a = await _seed_empresa_wss(admin_session, "AgroReg A SL")
    emp_b, vtok_b = await _seed_empresa_wss(admin_session, "AgroReg B SL")

    disk_a = tmp_path / "disk_a"
    disk_b = tmp_path / "disk_b"
    inicialitzar_arbre_carpetes_disc(disk_a)
    inicialitzar_arbre_carpetes_disc(disk_b)

    h_boss_a = _make_headers(emp_a, "BOSS", "Joan Direcció")
    h_sec_a = _make_headers(emp_a, "SECRETARIA", "Maria Secretaria")
    h_eng_a = _make_headers(emp_a, "ENGINYER", "Pau Enginyer")
    h_boss_b = _make_headers(emp_b, "BOSS", "Altre Boss")

    async with live_empresa_wss_context(emp_a, vtok_a, disk_a):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Albarà OCR Magatzem crea proveïdor automàtic marcat pendent_revisio=True
            avui = date.today()
            r_alb = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                headers=h_boss_a,
                json={
                    "tipus_document": "ALBARA",
                    "numero_document": "ALB-2026-001",
                    "data_document": avui.isoformat(),
                    "proveidor": {
                        "nif": "B00000000",
                        "nom": "Proveïdor per revisar",
                        "adreca": "Pol. Ind. Segre 12, 25005 Lleida",
                    },
                    "linies": [
                        {
                            "referencia": "TUB-PE-32",
                            "nom": "Tub polietilè 32mm",
                            "quantitat": 100.0,
                            "preu": 2.5,
                            "descompte_percent": 10.0,
                            "tipus": "MATERIAL",
                        }
                    ],
                },
            )
            assert r_alb.status_code == 201, r_alb.text
            prov_ocr_id = r_alb.json()["proveidor_id"]
            albara_id = r_alb.json()["albara_id"]

            # Llistat detecta pendent_revisio=True, camps_incomplets, import d'albarà (100 * 2.5 * 0.9 = 225.0 €)
            r_list = await ac.get("/api/v1/gestio/proveidors?pendent_revisio=true", headers=h_boss_a)
            assert r_list.status_code == 200
            pendents = r_list.json()
            assert len(pendents) == 1
            p0 = pendents[0]
            assert p0["id"] == prov_ocr_id
            assert p0["pendent_revisio"] is True
            assert p0["origen_alta"] == "OCR_MAGATZEM"
            assert "NIF/CIF vàlid" in p0["camps_incomplets"]
            assert p0["ultim_albara_num"] == "ALB-2026-001"
            assert p0["gasto_mensual_eur"] == pytest.approx(225.0)
            assert p0["gasto_total_eur"] == pytest.approx(225.0)

            # 2. Revisar i completar TOTS els camps via validar-revisio
            r_val = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/validar-revisio",
                headers=h_boss_a,
                json={
                    "rao_social": "Hidràulics Ponent SL",
                    "nom_comercial": "HidroPonent",
                    "nif": "B25112233",
                    "telefon": "973112233",
                    "telefon_secundari": "600112233",
                    "email": "comandes@hidroponent.cat",
                    "web": "https://hidroponent.cat",
                    "persona_contacte": "Pere Comercial",
                    "adreca_fiscal": "Pol. Ind. Segre 12",
                    "codi_postal": "25005",
                    "poblacio": "Lleida",
                    "provincia": "Lleida",
                    "dades_contacte": "Horari 8h-18h",
                    "especialitat": "MATERIALS",
                    "condicions_pagament": "Transferència 60 dies",
                    "dies_pagament": 60,
                    "descompte_general_percent": 12.5,
                    "percentatge_retencio_garantia": 5.0,
                    "es_recc": True,
                    "aplica_isp_defecte": False,
                    "iban": "ES9121000418450200051332",
                    "notes": "Ports gratuïts a partir de 300 EUR.",
                },
            )
            assert r_val.status_code == 200, r_val.text
            assert r_val.json()["estat"] == "VALIDAT"
            p_val = r_val.json()["proveidor"]
            assert p_val["pendent_revisio"] is False
            assert p_val["nom_comercial"] == "HidroPonent"
            assert p_val["condicions_pagament"] == "Transferència 60 dies"
            assert p_val["descompte_general_percent"] == pytest.approx(12.5)
            assert p_val["iban_ofuscat"] == "****1332"

            # Intentar canviar IBAN existent via PUT normal -> 409 BEC obligatori
            r_put_iban = await ac.put(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}",
                headers=h_boss_a,
                json={
                    "rao_social": "Hidràulics Ponent SL",
                    "nif": "B25112233",
                    "iban": "ES7921000813610123456789",
                },
            )
            assert r_put_iban.status_code == 409

            # 3. Afegir una factura de proveïdor vinculada a un altre albarà + una factura pendent
            fac_1 = FacturaProveidor(
                empresa_id=emp_a,
                proveidor_id=uuid.UUID(prov_ocr_id),
                numero_factura="FAC-HP-100",
                data_factura=avui,
                data_venciment=avui - timedelta(days=5),
                base_imposable=1000.0,
                quota_iva=210.0,
                total=1210.0,
                albara_numero="ALB-2026-001",  # vinculada -> no duplicar els 225 € d'albarà!
                pagada=False,
                estat_pagament="PENDENT",
            )
            admin_session.add(fac_1)
            await admin_session.flush()

            # 4. Registrar devolució a proveïdor + marcar-la ABONADA (-100 €)
            r_dev = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/devolucions",
                headers=h_boss_a,
                json={
                    "albara_id": albara_id,
                    "descripcio": "Tub polietilè 32mm defectuós",
                    "quantitat": 10.0,
                    "import_eur": 100.0,
                    "motiu": "DEFECTUOS",
                    "notes": "Retornat al repartidor",
                },
            )
            assert r_dev.status_code == 201, r_dev.text
            dev_id = r_dev.json()["id"]
            assert r_dev.json()["numero_devolucio"].startswith("DEV-")

            r_dev_patch = await ac.patch(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/devolucions/{dev_id}",
                headers=h_boss_a,
                json={"estat": "ABONADA", "numero_abonament": "AB-991"},
            )
            assert r_dev_patch.status_code == 200, r_dev_patch.text
            assert r_dev_patch.json()["estat"] == "ABONADA"

            # 5. Afegir notes (GENERAL i COMPTABILITAT) + verificar que ENGINYER no pot crear ni veure COMPTABILITAT
            r_nota_gen = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/notes",
                headers=h_sec_a,
                json={"tipus": "COMERCIAL", "contingut": "Bona resposta en urgències d'estiu."},
            )
            assert r_nota_gen.status_code == 201, r_nota_gen.text

            r_nota_comp = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/notes",
                headers=h_boss_a,
                json={"tipus": "COMPTABILITAT", "contingut": "Ràpel del 3% si superem 15.000 EUR."},
            )
            assert r_nota_comp.status_code == 201, r_nota_comp.text

            r_nota_eng_forbid = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/notes",
                headers=h_eng_a,
                json={"tipus": "COMPTABILITAT", "contingut": "Intent enginyer"},
            )
            assert r_nota_eng_forbid.status_code == 403

            # 6. CAE: pujar AEAT vigent + Pòlissa RC caducada -> estat global HA DE SER CADUCAT!
            png_min = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
            r_cae_aeat = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/cae",
                data={
                    "tipus_document": "CORRENT_AEAT",
                    "data_caducitat": (avui + timedelta(days=120)).isoformat(),
                },
                files={"file": ("aeat.png", png_min, "image/png")},
                headers=h_boss_a,
            )
            assert r_cae_aeat.status_code == 201, r_cae_aeat.text

            r_cae_rc = await ac.post(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/cae",
                data={
                    "tipus_document": "POLISSA_RC",
                    "data_caducitat": (avui - timedelta(days=3)).isoformat(),
                },
                files={"file": ("rc.png", png_min, "image/png")},
                headers=h_boss_a,
            )
            assert r_cae_rc.status_code == 201, r_cae_rc.text

            # 7. Fitxa 360° per BOSS: comprovar comptabilitat neta (1210 - 100 = 1110 €, sense duplicar albarà!)
            r_f360_boss = await ac.get(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/fitxa-360", headers=h_boss_a
            )
            assert r_f360_boss.status_code == 200, r_f360_boss.text
            f360 = r_f360_boss.json()
            assert f360["proveidor"]["estat_cae"] == "CADUCAT"  # pitjor estat preval!
            assert len(f360["documents_cae"]) == 2
            assert f360["comptabilitat"]["total_facturat_eur"] == pytest.approx(1210.0)
            assert f360["comptabilitat"]["albarans_pendents_facturar_eur"] == pytest.approx(0.0)
            assert f360["comptabilitat"]["devolucions_abonades_eur"] == pytest.approx(100.0)
            assert f360["comptabilitat"]["gasto_mensual_eur"] == pytest.approx(1110.0)
            assert f360["comptabilitat"]["gasto_anual_eur"] == pytest.approx(1110.0)
            assert f360["comptabilitat"]["gasto_total_eur"] == pytest.approx(1110.0)
            assert f360["comptabilitat"]["pendent_pagament_eur"] == pytest.approx(1210.0)
            assert f360["comptabilitat"]["factures_vencudes_count"] == 1
            assert len(f360["comptabilitat"]["evolucio_mensual"]) == 12
            assert f360["ultim_albara"]["numero_albara"] == "ALB-2026-001"
            assert len(f360["albarans"]) == 1
            assert len(f360["factures"]) == 1
            assert len(f360["devolucions"]) == 1
            assert len(f360["notes_historial"]) == 2

            # 8. Fitxa 360° per ENGINYER (Veto Econòmic Principi VI)
            r_f360_eng = await ac.get(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/fitxa-360", headers=h_eng_a
            )
            assert r_f360_eng.status_code == 200
            f360_eng = r_f360_eng.json()
            assert f360_eng["comptabilitat"] is None
            assert f360_eng["factures"] == []
            assert f360_eng["proveidor"]["iban_ofuscat"] is None
            assert f360_eng["proveidor"]["gasto_total_eur"] is None
            assert f360_eng["albarans"][0]["import_total"] is None
            assert f360_eng["devolucions"][0]["import_eur"] is None
            assert len(f360_eng["notes_historial"]) == 1  # exclou COMPTABILITAT!
            assert f360_eng["notes_historial"][0]["tipus"] == "COMERCIAL"

            # 9. Aïllament RLS estricta: Tenant B NO pot veure Fitxa 360 ni CAE de Tenant A
            r_cross = await ac.get(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/fitxa-360", headers=h_boss_b
            )
            assert r_cross.status_code == 404

            # 10. Spotlight cerca el proveïdor i retorna enllaç /gestio/proveidors?id=...
            r_spot = await ac.get("/api/v1/gestio/cerca?q=HidroPonent", headers=h_boss_a)
            assert r_spot.status_code == 200
            assert any(
                item["entitat"] == "PROVEIDOR"
                and item["ref"] == f"/gestio/proveidors?id={prov_ocr_id}"
                for item in r_spot.json()
            )

            # 11. Fusió d'un segon proveïdor temporal OCR cap a Hidràulics Ponent SL
            r_alb2 = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                headers=h_boss_a,
                json={
                    "tipus_document": "ALBARA",
                    "numero_document": "ALB-2026-002",
                    "data_document": avui.isoformat(),
                    "proveidor": {"nif": "B00000000", "nom": "HidroPonent Temporal OCR"},
                    "linies": [
                        {
                            "referencia": "VALV-1",
                            "nom": "Vàlvula 1 polzada",
                            "quantitat": 2.0,
                            "preu": 25.0,
                            "tipus": "MATERIAL",
                        }
                    ],
                },
            )
            assert r_alb2.status_code == 201, r_alb2.text
            temp_prov_id = r_alb2.json()["proveidor_id"]
            assert temp_prov_id != prov_ocr_id

            r_merge = await ac.post(
                f"/api/v1/gestio/proveidors/{temp_prov_id}/validar-revisio",
                headers=h_boss_a,
                json={"fusionar_amb_proveidor_id": prov_ocr_id},
            )
            assert r_merge.status_code == 200, r_merge.text
            assert r_merge.json()["estat"] == "FUSIONAT"
            assert r_merge.json()["proveidor_desti_id"] == prov_ocr_id

            # Verificar que ara Hidràulics Ponent té 2 albarans i gasto total = 1110 + 50 (albarà 2 no facturat) = 1160 €
            r_f360_after = await ac.get(
                f"/api/v1/gestio/proveidors/{prov_ocr_id}/fitxa-360", headers=h_boss_a
            )
            assert len(r_f360_after.json()["albarans"]) == 2
            assert r_f360_after.json()["comptabilitat"]["gasto_total_eur"] == pytest.approx(1160.0)

        # 12. COPILOT IA LOCAL: lectura sobirana via WSS del disc dur (get_supplier_info, get_supplier_docs, get_supplier_spending)
        sub_log = SubagentLogisticaEstoc()
        sub_aud = SubagentAuditoriaMarge()

        with request_disk_cache_scope():
            # BOSS obté fitxa completa + comptabilitat + notes + devolucions + CAE
            res_info_boss = await sub_log.execute_tool(
                "get_supplier_info",
                {"proveidor_nom": "Hidràulics Ponent"},
                admin_session,
                emp_a,
                caller_role="BOSS",
            )
            assert res_info_boss["trobat"] is True
            p_cop = res_info_boss["proveidors"][0]
            assert p_cop["estat_cae"] == "CADUCAT"
            assert p_cop["persona_contacte"] == "Pere Comercial"
            assert p_cop["resum_economic"]["gasto_total_eur"] == pytest.approx(1160.0)
            assert len(p_cop["devolucions"]) == 1
            assert any("Ràpel" in c["contingut"] for c in p_cop["comentaris"])

            # ENGINYER obté dades operatives però ZERO imports econòmics ni notes de comptabilitat
            res_info_eng = await sub_log.execute_tool(
                "get_supplier_info",
                {"proveidor_nom": "Hidràulics Ponent"},
                admin_session,
                emp_a,
                caller_role="ENGINYER",
            )
            assert res_info_eng["trobat"] is True
            p_eng = res_info_eng["proveidors"][0]
            assert "resum_economic" not in p_eng
            assert "iban_ofuscat" not in p_eng
            assert all(c["tipus"] != "COMPTABILITAT" for c in p_eng["comentaris"])
            assert "import_eur" not in p_eng["devolucions"][0]

            # get_supplier_docs amb tipus="devolucio"
            res_docs_dev = await sub_log.execute_tool(
                "get_supplier_docs",
                {"proveidor_nom": "Hidràulics", "tipus": "devolucio"},
                admin_session,
                emp_a,
                caller_role="BOSS",
            )
            assert res_docs_dev["trobat"] is True
            assert res_docs_dev["documents"][0]["tipus"] == "DEVOLUCIO"
            assert res_docs_dev["documents"][0]["import_eur"] == pytest.approx(100.0)

            # get_supplier_spending (BOSS only)
            res_spend_boss = await sub_aud.execute_tool(
                "get_supplier_spending",
                {"proveidor_nom": "Hidràulics"},
                admin_session,
                emp_a,
                caller_role="BOSS",
            )
            assert res_spend_boss["trobat"] is True
            assert res_spend_boss["gasto_total_eur"] == pytest.approx(1160.0)
            assert res_spend_boss["gasto_mensual_total_eur"] == pytest.approx(1160.0)
            assert res_spend_boss["pendent_pagament_total_eur"] == pytest.approx(1210.0)

            res_spend_eng = await sub_aud.execute_tool(
                "get_supplier_spending",
                {},
                admin_session,
                emp_a,
                caller_role="ENGINYER",
            )
            assert res_spend_eng.get("denegat_per_rol") is True
