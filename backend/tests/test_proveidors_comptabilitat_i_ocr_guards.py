"""Tests d'integració reals (Zero Mock, RLS, Veto Enginyer i WSS Sobirà):
- Guàrdia OCR dades insuficients (no crear proveïdor ni albarà sense línies vàlides)
- Recuperació d'imports d'albarans 100% EINA (cas EINES PROFESSIONALS MONTSEC M-7720)
- Eliminació controlada de proveïdors (només si 0 factures; permès amb albarans)
- Consulta detallada d'albarans i factures des de Fitxa 360°
- Registre de pagaments de factures de proveïdors (mai albarans) i sincronització amb /gestio/comptabilitat
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.security import create_access_token
from app.main import app
from app.models.models import (
    AlbaraProveidor,
    Article,
    Empresa,
    Proveidor,
)
from app.services.sovereign_storage import (
    SovereignStorageGateway,
    inicialitzar_arbre_carpetes_disc,
)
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


async def _seed_empresa_wss(admin_session, nom: str) -> tuple[uuid.UUID, str]:
    emp_id = uuid.uuid4()
    vtok = f"svlt_pcg_{uuid.uuid4().hex[:12]}"
    admin_session.add(
        Empresa(
            id=emp_id,
            nom=nom,
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="pcg-" + uuid.uuid4().hex[:6],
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
async def test_ocr_dades_insuficients_no_crea_proveidor_ni_albara(
    admin_session, tmp_path: Path
) -> None:
    emp_id, vtok = await _seed_empresa_wss(admin_session, "Empresa OCR Guard SL")
    disk = tmp_path / "disk_ocr_guard"
    inicialitzar_arbre_carpetes_disc(disk)
    headers = _make_headers(emp_id, "BOSS")

    async with live_empresa_wss_context(emp_id, vtok, disk):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            avui = date.today().isoformat()

            # 1. Confirmar albarà sense cap línia -> 422 i 0 proveïdors creats
            r1 = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                headers=headers,
                json={
                    "tipus_document": "ALBARA",
                    "numero_document": "ALB-BUIT-001",
                    "data_document": avui,
                    "proveidor": {"nif": "B00000000", "nom": "Proveïdor per revisar"},
                    "linies": [],
                },
            )
            assert r1.status_code == 422, r1.text
            assert "dades insuficients" in r1.json()["detail"].lower()

            # 2. Desar pendent amb línia invàlida (nom/ref buits o quantitat <= 0) -> 422
            r2 = await ac.post(
                "/api/v1/gestio/magatzem/albarans/desar-pendent",
                headers=headers,
                json={
                    "tipus_document": "ALBARA",
                    "numero_document": "ALB-BUIT-002",
                    "data_document": avui,
                    "proveidor": {"nif": "B00000000", "nom": "Proveïdor per revisar"},
                    "linies": [
                        {
                            "referencia": "",
                            "nom": "   ",
                            "quantitat": 0,
                            "preu": 0,
                            "descompte_percent": 0,
                            "tipus": "MATERIAL",
                        }
                    ],
                },
            )
            assert r2.status_code == 422, r2.text
            assert "dades insuficients" in r2.json()["detail"].lower()

            # 3. Verifiquem a PostgreSQL i a l'API que NO s'ha creat cap proveïdor ni albarà
            r_provs = await ac.get("/api/v1/gestio/proveidors", headers=headers)
            assert r_provs.status_code == 200
            assert r_provs.json() == []

            albs = (
                await admin_session.execute(
                    select(AlbaraProveidor).where(AlbaraProveidor.empresa_id == emp_id)
                )
            ).scalars().all()
            assert albs == []


@pytest.mark.asyncio
async def test_albara_eina_historic_a_zero_recupera_import_i_permet_consulta_i_eliminacio(
    admin_session, tmp_path: Path
) -> None:
    """Reprodueix el cas real d'EINES PROFESSIONALS MONTSEC (albarà 100% EINA amb import_total=0 a BD)."""
    emp_a, vtok_a = await _seed_empresa_wss(admin_session, "Empresa Montsec A SL")
    emp_b, vtok_b = await _seed_empresa_wss(admin_session, "Empresa Altres B SL")

    disk_a = tmp_path / "disk_a"
    disk_b = tmp_path / "disk_b"
    inicialitzar_arbre_carpetes_disc(disk_a)
    inicialitzar_arbre_carpetes_disc(disk_b)

    h_boss_a = _make_headers(emp_a, "BOSS")
    h_eng_a = _make_headers(emp_a, "ENGINYER")
    h_boss_b = _make_headers(emp_b, "BOSS")

    # Creem proveïdor + albarà amb import_total=0.0 a PostgreSQL + article vinculat
    prov = Proveidor(
        id=uuid.uuid4(),
        empresa_id=emp_a,
        codi="PRV-0001",
        rao_social="EINES PROFESSIONALS MONTSEC",
        nif="B25891234",
        especialitat="EINES",
        pendent_revisio=True,
        origen_alta="OCR_MAGATZEM",
    )
    admin_session.add(prov)
    await admin_session.flush()

    art = Article(
        id=uuid.uuid4(),
        empresa_id=emp_a,
        proveidor_id=prov.id,
        referencia_inventari="REF-EINA-TEST",
        nom="Broca SDS Plus",
        unitat_mesura="UNITAT",
        familia="EINES",
        preu_cost=12.0,
        preu_venda=20.0,
    )
    admin_session.add(art)

    albara = AlbaraProveidor(
        id=uuid.uuid4(),
        empresa_id=emp_a,
        proveidor_id=prov.id,
        numero_albara="M-7720",
        data_albara=date.today(),
        estat="CONSOLIDAT",
        import_total=0.0,  # Històric pre-migració sense import_total calculat
    )
    admin_session.add(albara)
    await admin_session.flush()

    linies_montsec = [
        {"referencia": "H-01", "nom": "Martell percutor SDS-Max", "quantitat": 1, "preu": 489.0, "descompte_percent": 5.0, "tipus": "EINA"},
        {"referencia": "H-02", "nom": "Radial 230mm 2400W", "quantitat": 2, "preu": 185.5, "descompte_percent": 0.0, "tipus": "EINA"},
        {"referencia": "H-03", "nom": "Nivell làser autonivellant", "quantitat": 1, "preu": 622.39, "descompte_percent": 0.0, "tipus": "EINA"},
    ]
    # Total esperat = 489*0.95 (464.55) + 371.00 + 622.39 = 1457.94 €
    esperat = 1457.94

    async with live_empresa_wss_context(emp_a, vtok_a, disk_a):
        await SovereignStorageGateway.desar_entitat_json(
            db=admin_session,
            empresa_id=emp_a,
            categoria="albarans",
            item_id=str(albara.id),
            dades={
                "id": str(albara.id),
                "proveidor_id": str(prov.id),
                "proveidor_nom": prov.rao_social,
                "numero_albara": albara.numero_albara,
                "data_albara": albara.data_albara.isoformat(),
                "estat": "CONSOLIDAT",
                "linies": linies_montsec,
            },
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Llistat de proveïdors calcula 1457.94 € d'albarans pendents de facturar i 0.00 € pendent de pagament
            r_list = await ac.get("/api/v1/gestio/proveidors", headers=h_boss_a)
            assert r_list.status_code == 200, r_list.text
            items = r_list.json()
            assert len(items) == 1
            p_dto = items[0]
            assert p_dto["gasto_total_eur"] == pytest.approx(esperat)
            assert p_dto["albarans_pendents_facturar_eur"] == pytest.approx(esperat)
            assert p_dto["pendent_pagament_eur"] == pytest.approx(0.0)
            assert p_dto["pot_eliminar"] is True

            # 2. Dashboard comptable reflecteix exactament els mateixos valors (albarans sense factura vs 0 pendent factures)
            r_dash = await ac.get(
                "/api/v1/gestio/comptabilitat/dashboard-economic",
                headers=h_boss_a,
            )
            assert r_dash.status_code == 200, r_dash.text
            dash = r_dash.json()
            assert float(dash["albarans_pendents_facturar_eur"]) == pytest.approx(esperat)
            assert float(dash["pendent_pagament_proveidors_eur"]) == pytest.approx(0.0)

            # 3. Consulta detallada de l'albarà des de Fitxa 360° (BOSS veu imports, ENGINYER preus emmascarats)
            r_det_boss = await ac.get(
                f"/api/v1/gestio/proveidors/{prov.id}/albarans/{albara.id}",
                headers=h_boss_a,
            )
            assert r_det_boss.status_code == 200, r_det_boss.text
            det_b = r_det_boss.json()
            assert det_b["numero_albara"] == "M-7720"
            assert det_b["import_total"] == pytest.approx(esperat)
            assert det_b["es_pagable"] is False
            assert det_b["facturat"] is False
            assert len(det_b["linies"]) == 3
            assert all(lin["tipus"] == "EINA" for lin in det_b["linies"])

            r_det_eng = await ac.get(
                f"/api/v1/gestio/proveidors/{prov.id}/albarans/{albara.id}",
                headers=h_eng_a,
            )
            assert r_det_eng.status_code == 200
            det_e = r_det_eng.json()
            assert det_e["import_total"] is None
            assert all(
                lin["preu_unitari"] is None and lin["import_net"] is None for lin in det_e["linies"]
            )

            # 4. Veto Enginyer i RLS cross-tenant en eliminació
            r_del_eng = await ac.delete(f"/api/v1/gestio/proveidors/{prov.id}", headers=h_eng_a)
            assert r_del_eng.status_code == 403

            r_del_b = await ac.delete(f"/api/v1/gestio/proveidors/{prov.id}", headers=h_boss_b)
            assert r_del_b.status_code == 404

            # 5. BOSS pot esborrar proveïdor que només té albarans (0 factures)
            r_del_ok = await ac.delete(f"/api/v1/gestio/proveidors/{prov.id}", headers=h_boss_a)
            assert r_del_ok.status_code == 200, r_del_ok.text
            assert r_del_ok.json()["estat"] == "ELIMINAT"
            assert r_del_ok.json()["albarans_eliminats"] == 1

            # Fitxer JSON de l'albarà netejat del disc sobirà
            assert not (disk_a / "03_magatzem" / "albarans_compra" / f"{albara.id}.json").exists()

            # Article preservat però desvinculat (proveidor_id = None)
            art_post = (
                await admin_session.execute(select(Article).where(Article.id == art.id))
            ).scalar_one()
            assert art_post.proveidor_id is None


@pytest.mark.asyncio
async def test_factura_proveidor_bloqueja_eliminacio_i_sincronitza_pagaments_amb_comptabilitat(
    admin_session, tmp_path: Path
) -> None:
    """Verifica el cicle complet: Albarà -> Factura Proveïdor -> Bloqueig eliminació (409) -> Pagament parcial/total sincronitzat."""
    emp_a, vtok_a = await _seed_empresa_wss(admin_session, "Empresa Factures A SL")
    emp_b, vtok_b = await _seed_empresa_wss(admin_session, "Empresa Factures B SL")

    disk_a = tmp_path / "disk_fa"
    disk_b = tmp_path / "disk_fb"
    inicialitzar_arbre_carpetes_disc(disk_a)
    inicialitzar_arbre_carpetes_disc(disk_b)

    h_boss_a = _make_headers(emp_a, "BOSS")
    h_sec_a = _make_headers(emp_a, "SECRETARIA")
    h_eng_a = _make_headers(emp_a, "ENGINYER")
    h_boss_b = _make_headers(emp_b, "BOSS")

    avui = date.today()
    data_alb = avui - timedelta(days=5)

    async with live_empresa_wss_context(emp_a, vtok_a, disk_a):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Confirmar Albarà (10 unitats x 100 € = 1000 € base)
            r_alb = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                headers=h_boss_a,
                json={
                    "tipus_document": "ALBARA",
                    "numero_document": "ALB-FAC-100",
                    "data_document": data_alb.isoformat(),
                    "proveidor": {
                        "nif": "B25445566",
                        "nom": "Subministraments Ponent SA",
                    },
                    "linies": [
                        {
                            "referencia": "BOMBA-5CV",
                            "nom": "Bomba submergible 5CV",
                            "quantitat": 10.0,
                            "preu": 100.0,
                            "descompte_percent": 0.0,
                            "tipus": "MATERIAL",
                        }
                    ],
                },
            )
            assert r_alb.status_code == 201, r_alb.text
            prov_id = r_alb.json()["proveidor_id"]

            # 2. Confirmar Factura vinculada a l'albarà (Base 1000 € + IVA 210 € = 1210 €)
            r_fac = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                headers=h_boss_a,
                json={
                    "tipus_document": "FACTURA",
                    "numero_document": "FAC-2026-900",
                    "data_document": avui.isoformat(),
                    "numero_albarans_vinculats": ["ALB-FAC-100"],
                    "proveidor": {
                        "nif": "B25445566",
                        "nom": "Subministraments Ponent SA",
                    },
                    "linies": [
                        {
                            "referencia": "BOMBA-5CV",
                            "nom": "Bomba submergible 5CV",
                            "quantitat": 10.0,
                            "preu": 100.0,
                            "descompte_percent": 0.0,
                            "tipus": "MATERIAL",
                        }
                    ],
                },
            )
            assert r_fac.status_code == 201, r_fac.text
            fac_id = r_fac.json()["factura_id"]

            # 3. Intentar eliminar el proveïdor ara que té 1 factura -> 409 Conflict!
            r_del = await ac.delete(f"/api/v1/gestio/proveidors/{prov_id}", headers=h_boss_a)
            assert r_del.status_code == 409, r_del.text
            assert "factura" in r_del.json()["detail"].lower()

            # 4. Consultar detall de factura des de Fitxa 360° (BOSS ok, ENGINYER 403, Tenant B 404)
            r_fdet = await ac.get(
                f"/api/v1/gestio/proveidors/{prov_id}/factures/{fac_id}",
                headers=h_boss_a,
            )
            assert r_fdet.status_code == 200, r_fdet.text
            fdet = r_fdet.json()
            assert fdet["numero_factura"] == "FAC-2026-900"
            assert float(fdet["total"]) == pytest.approx(1210.0)
            assert float(fdet["import_pendent"]) == pytest.approx(1210.0)
            assert fdet["pagada"] is False
            assert fdet["estat_pagament"] == "PENDENT"
            assert len(fdet["linies"]) == 1
            assert fdet["linies"][0]["referencia"] == "BOMBA-5CV"

            assert (
                await ac.get(
                    f"/api/v1/gestio/proveidors/{prov_id}/factures/{fac_id}",
                    headers=h_eng_a,
                )
            ).status_code == 403
            assert (
                await ac.get(
                    f"/api/v1/gestio/proveidors/{prov_id}/factures/{fac_id}",
                    headers=h_boss_b,
                )
            ).status_code == 404

            # 5. Comprovar visibilitat idèntica a /gestio/comptabilitat/factures-proveidors i dashboard
            r_c_list = await ac.get(
                "/api/v1/gestio/comptabilitat/factures-proveidors",
                headers=h_sec_a,
            )
            assert r_c_list.status_code == 200, r_c_list.text
            c_list = r_c_list.json()
            assert len(c_list) == 1
            assert c_list[0]["id"] == fac_id
            assert float(c_list[0]["import_pendent"]) == pytest.approx(1210.0)

            r_dash1 = await ac.get(
                "/api/v1/gestio/comptabilitat/dashboard-economic",
                headers=h_boss_a,
            )
            assert r_dash1.status_code == 200
            d1 = r_dash1.json()
            assert float(d1["compres_proveidors_facturades_eur"]) == pytest.approx(1210.0)
            assert float(d1["pagat_proveidors_eur"]) == pytest.approx(0.0)
            assert float(d1["pendent_pagament_proveidors_eur"]) == pytest.approx(1210.0)
            assert float(d1["albarans_pendents_facturar_eur"]) == pytest.approx(0.0)
            assert int(d1["num_factures_proveidors_pendents"]) == 1

            # 6. Pagament PARCIAL de 500 € des de Fitxa 360° (SECRETARIA)
            r_pag1 = await ac.patch(
                f"/api/v1/gestio/proveidors/{prov_id}/factures/{fac_id}/pagament",
                headers=h_sec_a,
                json={
                    "estat_pagament": "PARCIAL",
                    "import_pagat": 500.0,
                    "data_pagament_real": avui.isoformat(),
                    "notes": "Transferència avançament",
                },
            )
            assert r_pag1.status_code == 200, r_pag1.text
            assert r_pag1.json()["estat_pagament"] == "PARCIAL"
            assert r_pag1.json()["pagada"] is False
            assert float(r_pag1.json()["import_pagat"]) == pytest.approx(500.0)
            assert float(r_pag1.json()["import_pendent"]) == pytest.approx(710.0)

            # Veto Enginyer i RLS en pagament
            assert (
                await ac.patch(
                    f"/api/v1/gestio/comptabilitat/factures-proveidors/{fac_id}/pagament",
                    headers=h_eng_a,
                    json={"estat_pagament": "PAGADA"},
                )
            ).status_code == 403
            assert (
                await ac.patch(
                    f"/api/v1/gestio/comptabilitat/factures-proveidors/{fac_id}/pagament",
                    headers=h_boss_b,
                    json={"estat_pagament": "PAGADA"},
                )
            ).status_code == 404

            # 7. Pagament TOTAL (PAGADA) des de /gestio/comptabilitat
            r_pag2 = await ac.patch(
                f"/api/v1/gestio/comptabilitat/factures-proveidors/{fac_id}/pagament",
                headers=h_boss_a,
                json={
                    "estat_pagament": "PAGADA",
                    "data_pagament_real": avui.isoformat(),
                    "notes": "Liquidació total SEPA",
                },
            )
            assert r_pag2.status_code == 200, r_pag2.text
            assert r_pag2.json()["pagada"] is True
            assert r_pag2.json()["estat_pagament"] == "PAGADA"
            assert float(r_pag2.json()["import_pagat"]) == pytest.approx(1210.0)
            assert float(r_pag2.json()["import_pendent"]) == pytest.approx(0.0)

            # 8. Verificar que /gestio/proveidors i /gestio/comptabilitat coincideixen a 0.00 € pendent
            r_prov_post = await ac.get("/api/v1/gestio/proveidors", headers=h_boss_a)
            assert r_prov_post.status_code == 200
            p_post = r_prov_post.json()[0]
            assert p_post["pot_eliminar"] is False
            assert p_post["total_facturat_eur"] == pytest.approx(1210.0)
            assert p_post["total_pagat_eur"] == pytest.approx(1210.0)
            assert p_post["pendent_pagament_eur"] == pytest.approx(0.0)

            r_dash2 = await ac.get(
                "/api/v1/gestio/comptabilitat/dashboard-economic",
                headers=h_boss_a,
            )
            assert r_dash2.status_code == 200
            d2 = r_dash2.json()
            assert float(d2["pagat_proveidors_eur"]) == pytest.approx(1210.0)
            assert float(d2["pendent_pagament_proveidors_eur"]) == pytest.approx(0.0)
            assert int(d2["num_factures_proveidors_pendents"]) == 0
