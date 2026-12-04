"""Tests per a la conciliació d'empresa en OCR d'albarans, IBAN/contacte de proveïdor i marge/descompte a Fitxa 360."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.security import create_access_token
from app.main import app
from app.models.models import Article, Empresa, Proveidor, Usuari


@pytest_asyncio.fixture
async def setup_magatzem_ocr(admin_session):
    emp_id = uuid.uuid4()
    suffix = str(uuid.uuid4())[:6]
    empresa = Empresa(
        id=emp_id,
        nom="Sevalormante",
        rao_social_fiscal="Sevalormante S.L.",
        nif="B65432198",
        adreca="Carrer Major 42, 08001 Barcelona",
        email_facturacio="facturacio@sevalormante.cat",
        subdomini=f"sevalormante-{suffix}",
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    boss = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Boss Sevalormante",
        email=f"boss-{suffix}@sevalormante.cat",
        nif=f"BS{suffix}",
        rol="BOSS",
        estat="ACTIU",
    )
    admin_session.add(boss)
    await admin_session.flush()

    token = create_access_token(
        {"sub": str(boss.id), "rol": "BOSS", "empresa_id": str(emp_id)},
        expires_delta=timedelta(hours=1),
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }
    return {"empresa_id": emp_id, "headers": headers}


@pytest.mark.asyncio
async def test_albara_ocr_concilia_empresa_ok_i_extreu_iban_i_contacte(setup_magatzem_ocr):
    ctx = setup_magatzem_ocr
    headers = ctx["headers"]

    albara_txt = (
        "DADES DEL PROVEIDOR\n"
        "Subministraments Industrials Delta S.L.\n"
        "NIF: B12345678\n"
        "Carrer de la Industria 15, 08200 Sabadell\n"
        "Tel: +34 937 123 456\n"
        "Email: vendes@delta-subministraments.cat\n"
        "IBAN: ES91 2100 0418 4502 0005 1332\n"
        "\n"
        "DADES DEL CLIENT\n"
        "Sevalormante S.L.\n"
        "NIF: B65432198\n"
        "Carrer Major 42, 08001 Barcelona\n"
        "\n"
        "Albara num: ALB-2026-901\n"
        "Data: 04/12/2026\n"
        "CODI | DESCRIPCIO | QUANTITAT | PREU | DTE\n"
        "TUB-PE-32 | Tub Polietile 32mm | 10 | 100.00 | 15%\n"
    ).encode("utf-8")

    with patch(
        "app.services.barema_service.obtenir_barema_empresa",
        new=AsyncMock(return_value={"id": "barema_preus", "marge_materials_defecte_pct": 30.0}),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.post(
                "/api/v1/gestio/magatzem/albara/ocr",
                files={"fitxer": ("albara.txt", albara_txt, "text/plain")},
                headers=headers,
            )
            assert res.status_code == 202, res.text
            data = res.json()

            # 1. Conciliació d'empresa destinatària == OK
            val = data["validacio_empresa"]
            assert val is not None
            assert val["estat"] == "OK"
            assert val["coincideix_nif"] is True
            assert val["coincideix_nom"] is True
            assert val["coincideix_adreca"] is True

            # 2. Dades del proveïdor emissor incloent IBAN i contacte
            prov = data["proveidor"]
            assert prov["nif"] == "B12345678"
            assert "Delta" in prov["nom"]
            assert prov["iban"] == "ES9121000418450200051332"
            assert prov["email"] == "vendes@delta-subministraments.cat"
            assert "937 123 456" in prov["telefon"]

            # 3. Línia amb descompte 15% i marge configurat 30%
            assert data["marge_materials_defecte_pct"] == 30.0
            assert len(data["linies"]) == 1
            assert data["linies"][0]["descompte_percent"] == 15.0


@pytest.mark.asyncio
async def test_albara_ocr_alerta_si_destinatari_no_es_empresa(setup_magatzem_ocr):
    ctx = setup_magatzem_ocr
    headers = ctx["headers"]

    albara_altre_client = (
        "DADES DEL PROVEIDOR\n"
        "Ferreteria Nord S.L.\n"
        "NIF: B99887766\n"
        "\n"
        "DADES DEL CLIENT\n"
        "Altra Empresa Desconeguda S.A.\n"
        "NIF: A11111111\n"
        "Avinguda Diagonal 999, Madrid\n"
        "\n"
        "Albara num: ALB-2026-999\n"
        "CODI | DESCRIPCIO | QUANTITAT | PREU | DTE\n"
        "CABLE-25 | Cable 2.5mm | 5 | 20.00 | 0%\n"
    ).encode("utf-8")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/gestio/magatzem/albara/ocr",
            files={"fitxer": ("albara_altre.txt", albara_altre_client, "text/plain")},
            headers=headers,
        )
        assert res.status_code == 202, res.text
        val = res.json()["validacio_empresa"]
        assert val["estat"] == "ALERTA"
        assert val["coincideix_nif"] is False
        assert val["coincideix_nom"] is False


@pytest.mark.asyncio
async def test_confirmar_albara_persisteix_iban_proveidor_descompte_i_marge_configuracio(
    setup_magatzem_ocr, admin_session
):
    ctx = setup_magatzem_ocr
    emp_id = ctx["empresa_id"]
    headers = ctx["headers"]

    payload = {
        "proveidor": {
            "nif": "B12345678",
            "nom": "Subministraments Industrials Delta S.L.",
            "adreca": "Carrer de la Industria 15, Sabadell",
            "telefon": "+34 937 123 456",
            "email": "vendes@delta-subministraments.cat",
            "iban": "ES91 2100 0418 4502 0005 1332",
        },
        "numero_document": "ALB-2026-901",
        "tipus_document": "ALBARA",
        "data_document": date.today().isoformat(),
        "linies": [
            {
                "referencia": "TUB-PE-32",
                "nom": "Tub Polietile 32mm",
                "quantitat": 10,
                "preu": 100.0,
                "descompte_percent": 15.0,
                "tipus": "MATERIAL",
            }
        ],
    }

    with patch(
        "app.services.barema_service.obtenir_barema_empresa",
        new=AsyncMock(return_value={"id": "barema_preus", "marge_materials_defecte_pct": 30.0}),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                json=payload,
                headers=headers,
            )
            assert res.status_code == 201, res.text

            # Verificar Proveidor creat amb IBAN, email i telèfon
            prov = (
                await admin_session.execute(
                    select(Proveidor).where(
                        Proveidor.empresa_id == emp_id,
                        Proveidor.nif == "B12345678",
                    )
                )
            ).scalars().first()
            assert prov is not None
            assert prov.iban_xifrat_simetric == "ES9121000418450200051332"
            assert prov.email == "vendes@delta-subministraments.cat"
            assert prov.telefon == "+34 937 123 456"

            # Verificar Article 360: descompte 15%, cost net 85€, marge configurat 30%, PVP = 110.50€
            art = (
                await admin_session.execute(
                    select(Article).where(
                        Article.empresa_id == emp_id,
                        Article.referencia_inventari == "TUB-PE-32",
                    )
                )
            ).scalars().first()
            assert art is not None
            assert float(art.descompte_proveidor) == 15.0
            assert float(art.marge_guanys) == 30.0
            assert round(float(art.preu_cost), 2) == 85.0
            assert round(float(art.preu_venda), 2) == 110.50

            # Segon albarà amb descompte actualitzat a 20% -> actualitza descompte_proveidor i recalcula PVP
            payload2 = {
                **payload,
                "numero_document": "ALB-2026-902",
                "linies": [
                    {
                        "referencia": "TUB-PE-32",
                        "nom": "Tub Polietile 32mm",
                        "quantitat": 10,
                        "preu": 100.0,
                        "descompte_percent": 20.0,
                        "tipus": "MATERIAL",
                    }
                ],
            }
            res2 = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                json=payload2,
                headers=headers,
            )
            assert res2.status_code == 201, res2.text

            await admin_session.refresh(art)
            assert float(art.descompte_proveidor) == 20.0
            assert float(art.marge_guanys) == 30.0
            # PMP = (10*85 + 10*80)/20 = 82.5 -> PVP = 82.5 * 1.30 = 107.25
            assert round(float(art.preu_cost), 2) == 82.5
            assert round(float(art.preu_venda), 2) == 107.25


@pytest.mark.asyncio
async def test_factura_ocr_concilia_albarans_sense_discordancies(setup_magatzem_ocr):
    ctx = setup_magatzem_ocr
    headers = ctx["headers"]

    prov_payload = {
        "nif": "B12345678",
        "nom": "Subministraments Industrials Delta S.L.",
        "adreca": "Carrer de la Industria 15, Sabadell",
        "telefon": "+34 937 123 456",
        "email": "vendes@delta-subministraments.cat",
        "iban": "ES9121000418450200051332",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Confirmar dos albarans prèviament
        for num_alb, ref, nom, qty, preu, dte in [
            ("ALB-2026-801", "TUB-PE-32", "Tub Polietile 32mm", 10, 100.0, 15.0),
            ("ALB-2026-802", "VALV-32", "Valvula Esfera 32mm", 4, 25.0, 10.0),
        ]:
            r_alb = await ac.post(
                "/api/v1/gestio/magatzem/albara/confirmar",
                json={
                    "proveidor": prov_payload,
                    "numero_document": num_alb,
                    "tipus_document": "ALBARA",
                    "data_document": "2026-12-01",
                    "linies": [
                        {
                            "referencia": ref,
                            "nom": nom,
                            "quantitat": qty,
                            "preu": preu,
                            "descompte_percent": dte,
                            "tipus": "MATERIAL",
                        }
                    ],
                },
                headers=headers,
            )
            assert r_alb.status_code == 201, r_alb.text

        # 2. Pujar FACTURA via OCR referenciant tots dos albarans exactament
        factura_txt = (
            "FACTURA\n"
            "Num. Factura: FAC-2026-500\n"
            "Data: 04/12/2026\n"
            "Albarans vinculats: ALB-2026-801, ALB-2026-802\n"
            "\n"
            "DADES DEL PROVEIDOR\n"
            "Subministraments Industrials Delta S.L.\n"
            "NIF: B12345678\n"
            "IBAN: ES91 2100 0418 4502 0005 1332\n"
            "\n"
            "DADES DEL CLIENT\n"
            "Sevalormante S.L.\n"
            "NIF: B65432198\n"
            "Carrer Major 42, 08001 Barcelona\n"
            "\n"
            "CODI | DESCRIPCIO | QUANTITAT | PREU | DTE\n"
            "TUB-PE-32 | Tub Polietile 32mm | 10 | 100.00 | 15%\n"
            "VALV-32 | Valvula Esfera 32mm | 4 | 25.00 | 10%\n"
        ).encode("utf-8")

        res_fac = await ac.post(
            "/api/v1/gestio/magatzem/albara/ocr",
            files={"fitxer": ("factura.txt", factura_txt, "text/plain")},
            headers=headers,
        )
        assert res_fac.status_code == 202, res_fac.text
        data = res_fac.json()

        assert data["tipus_document"] == "FACTURA"
        assert set(data["numero_albarans_vinculats"]) == {"ALB-2026-801", "ALB-2026-802"}
        conc = data["conciliacio_factura"]
        assert conc is not None
        assert conc["estat"] == "CONCILIADA"
        assert conc["discordancies"] == []
        assert len(conc["albarans_trobats"]) == 2
        assert conc["diferencia_eur"] == 0.0
        # 10*100*0.85 + 4*25*0.90 = 850 + 90 = 940.0
        assert conc["total_factura_net"] == 940.0
        assert conc["total_albarans_net"] == 940.0


@pytest.mark.asyncio
async def test_factura_ocr_detecta_i_remarca_discordancies(setup_magatzem_ocr):
    ctx = setup_magatzem_ocr
    headers = ctx["headers"]

    prov_payload = {
        "nif": "B12345678",
        "nom": "Subministraments Industrials Delta S.L.",
        "iban": "ES9121000418450200051332",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_alb = await ac.post(
            "/api/v1/gestio/magatzem/albara/confirmar",
            json={
                "proveidor": prov_payload,
                "numero_document": "ALB-2026-810",
                "tipus_document": "ALBARA",
                "data_document": "2026-12-01",
                "linies": [
                    {
                        "referencia": "TUB-PE-32",
                        "nom": "Tub Polietile 32mm",
                        "quantitat": 10,
                        "preu": 100.0,
                        "descompte_percent": 15.0,
                        "tipus": "MATERIAL",
                    }
                ],
            },
            headers=headers,
        )
        assert r_alb.status_code == 201, r_alb.text

        # Factura amb: albarà inexistent, quantitat 12 (vs 10), preu 110 (vs 100), dte 5% (vs 15%) i article extra
        factura_disc = (
            "FACTURA\n"
            "Num. Factura: FAC-2026-501\n"
            "Data: 04/12/2026\n"
            "Albarans vinculats: ALB-2026-810, ALB-2026-999\n"
            "\n"
            "DADES DEL PROVEIDOR\n"
            "Subministraments Industrials Delta S.L.\n"
            "NIF: B12345678\n"
            "\n"
            "DADES DEL CLIENT\n"
            "Sevalormante S.L.\n"
            "NIF: B65432198\n"
            "\n"
            "CODI | DESCRIPCIO | QUANTITAT | PREU | DTE\n"
            "TUB-PE-32 | Tub Polietile 32mm | 12 | 110.00 | 5%\n"
            "EXTRA-01 | Carrec Extra No Lliurat | 1 | 50.00 | 0%\n"
        ).encode("utf-8")

        res_fac = await ac.post(
            "/api/v1/gestio/magatzem/albara/ocr",
            files={"fitxer": ("factura_disc.txt", factura_disc, "text/plain")},
            headers=headers,
        )
        assert res_fac.status_code == 202, res_fac.text
        conc = res_fac.json()["conciliacio_factura"]

        assert conc["estat"] == "DISCORDANCIA"
        assert "ALB-2026-999" in conc["albarans_no_trobats"]
        tipus_detectats = {d["tipus"] for d in conc["discordancies"]}
        assert "ALBARA_NO_TROBAT" in tipus_detectats
        assert "QUANTITAT" in tipus_detectats
        assert "PREU" in tipus_detectats
        assert "DESCOMPTE" in tipus_detectats
        assert "EXTRA_A_FACTURA" in tipus_detectats
        assert "IMPORT_TOTAL" in tipus_detectats
        assert "TUB-PE-32" in conc["referencies_amb_discordancia"]
        assert "EXTRA-01" in conc["referencies_amb_discordancia"]
