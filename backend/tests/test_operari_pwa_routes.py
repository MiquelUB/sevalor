import uuid
from datetime import date, datetime, timedelta, timezone

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import settings
from app.main import app
from app.models.models import (
    Article,
    CapaAnotacio,
    Client,
    DocumentCAERC,
    Empresa,
    EstocMagatzem,
    FullaPicking,
    LiniaPicking,
    Magatzem,
    OrdreTreball,
    OrdreTreballOperari,
    Proveidor,
    RegistreJornadaLaboral,
    TiquetDespesa,
    Usuari,
    Vehicle,
)


def _crear_token_operari(usuari_id: str, empresa_id: str, rol: str = "OPERARI") -> str:
    payload = {
        "sub": usuari_id,
        "rol": rol,
        "empresa_id": empresa_id,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


@pytest.mark.asyncio
async def test_feines_and_alias_route(admin_session):
    """Verifica que tant /operari/feines com /operari_pwa/feines retornin les feines assignades."""
    emp_id = uuid.uuid4()
    operari_id = uuid.uuid4()
    nif = "B" + str(uuid.uuid4())[:8].upper()

    empresa = Empresa(
        id=emp_id,
        nom="Empresa Feines Test",
        nif=nif,
        subdomini="feines-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(
        id=operari_id,
        empresa_id=emp_id,
        nif=nif + "O",
        nom="Operari Joan",
        rol="OPERARI",
        pin_hash="dummy_hash",
    )
    admin_session.add(usuari)
    await admin_session.flush()

    client = Client(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="CLI-01",
        rao_social="Client Feines",
        nif="B87654321",
    )
    admin_session.add(client)
    await admin_session.flush()

    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="OT-FEINES-1",
        client_id=client.id,
        titol="Instal·lació de reg sector 4",
        estat="PENDENT",
        adreca="Camí Ral 10",
        data_planificacio=date.today(),
        cap_de_colla_id=operari_id,
    )
    admin_session.add(ot)
    await admin_session.flush()

    token = _crear_token_operari(str(operari_id), str(emp_id), rol="OPERARI")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Ruta estàndard
        res1 = await ac.get("/api/v1/operari/feines", headers=headers)
        assert res1.status_code == 200
        data1 = res1.json()
        assert len(data1) == 1
        assert data1[0]["codi"] == "OT-FEINES-1"

        # Ruta àlies per a compatibilitat PWA
        res2 = await ac.get("/api/v1/operari_pwa/feines", headers=headers)
        assert res2.status_code == 200
        data2 = res2.json()
        assert len(data2) == 1
        assert data2[0]["codi"] == "OT-FEINES-1"


@pytest.mark.asyncio
async def test_feines_cap_de_colla_role(admin_session):
    """Verifica que un usuari amb rol CAP_DE_COLLA pugui consultar /operari/feines."""
    emp_id = uuid.uuid4()
    cap_id = uuid.uuid4()
    nif = "B" + str(uuid.uuid4())[:8].upper()

    empresa = Empresa(
        id=emp_id,
        nom="Empresa Colla Test",
        nif=nif,
        subdomini="colla-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(
        id=cap_id,
        empresa_id=emp_id,
        nif=nif + "C",
        nom="Pau Baixa",
        rol="CAP_DE_COLLA",
        pin_hash="dummy_hash",
    )
    admin_session.add(usuari)
    await admin_session.flush()

    client = Client(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="CLI-COLLA-01",
        rao_social="Client Colla",
        nif="B99887766",
    )
    admin_session.add(client)
    await admin_session.flush()

    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="OT-COLLA-1",
        client_id=client.id,
        titol="Instal·lació elèctrica nau industrial",
        estat="ASSIGNADA",
        adreca="Polígon Industrial 5",
        data_planificacio=date.today(),
        cap_de_colla_id=cap_id,
    )
    admin_session.add(ot)
    await admin_session.flush()

    token = _crear_token_operari(str(cap_id), str(emp_id), rol="CAP_DE_COLLA")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/api/v1/operari/feines", headers=headers)
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["codi"] == "OT-COLLA-1"
        assert data[0]["client_nom"] == "Client Colla"



@pytest.mark.asyncio
async def test_materials_and_alias_route(admin_session):
    """Verifica que tant /operari/materials com /materials/operari retornin els materials de picking."""
    emp_id = uuid.uuid4()
    operari_id = uuid.uuid4()
    nif = "B" + str(uuid.uuid4())[:8].upper()

    empresa = Empresa(
        id=emp_id,
        nom="Empresa Materials Test",
        nif=nif,
        subdomini="mat-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(
        id=operari_id,
        empresa_id=emp_id,
        nif=nif + "O",
        nom="Operari Materials",
        rol="CAP_DE_COLLA",
        pin_hash="dummy_hash",
    )
    admin_session.add(usuari)
    await admin_session.flush()

    client = Client(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="CLI-02",
        rao_social="Client Materials",
        nif="B87654322",
    )
    admin_session.add(client)
    await admin_session.flush()

    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="OT-MAT-1",
        client_id=client.id,
        titol="Manteniment canonada",
        estat="PENDENT",
        adreca="Polígon Sud",
    )
    admin_session.add(ot)
    await admin_session.flush()

    art = Article(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        referencia_inventari="TUB-PE-32",
        nom="Tub Polietilè 32mm",
        unitat_mesura="METRES_LINEALS",
        es_material_continu=True,
        familia="CANONADES",
    )
    admin_session.add(art)
    await admin_session.flush()

    picking = FullaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        ordre_treball_id=ot.id,
        estat_picking="PENDENT",
    )
    admin_session.add(picking)
    await admin_session.flush()

    linia = LiniaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        picking_id=picking.id,
        article_id=art.id,
        quantitat_prevista=50.0,
        quantitat_carregada_pick_in=0.0,
        quantitat_retornada_pick_out=0.0,
    )
    admin_session.add(linia)
    await admin_session.flush()

    token = _crear_token_operari(str(operari_id), str(emp_id), rol="CAP_DE_COLLA")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # /api/v1/operari/materials
        res1 = await ac.get("/api/v1/operari/materials", headers=headers)
        assert res1.status_code == 200
        data1 = res1.json()
        assert len(data1) == 1
        assert data1[0]["nom"] == "Tub Polietilè 32mm"
        assert data1[0]["quantitat_programada"] == 50.0
        assert data1[0]["format_continu"] is True

        # /api/v1/materials/operari
        res2 = await ac.get("/api/v1/materials/operari", headers=headers)
        assert res2.status_code == 200
        data2 = res2.json()
        assert len(data2) == 1
        assert data2[0]["referencia"] == "TUB-PE-32"


@pytest.mark.asyncio
async def test_vehicles_stock_and_alias_route(admin_session):
    """Verifica que tant /operari/vehicles/stock com /operari_pwa/vehicles/stock retornin l'estoc."""
    emp_id = uuid.uuid4()
    operari_id = uuid.uuid4()
    nif = "B" + str(uuid.uuid4())[:8].upper()

    empresa = Empresa(
        id=emp_id,
        nom="Empresa Vehicles Stock Test",
        nif=nif,
        subdomini="vstock-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(
        id=operari_id,
        empresa_id=emp_id,
        nif=nif + "O",
        nom="Operari Furgoneta",
        rol="CAP_DE_COLLA",
        pin_hash="dummy_hash",
    )
    admin_session.add(usuari)
    await admin_session.flush()

    veh = Vehicle(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        matricula="5678BCD",
        marca="Renault",
        model="Master",
        estat="OPERATIU",
    )
    admin_session.add(veh)
    await admin_session.flush()

    mag = Magatzem(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Furgoneta 5678BCD",
        tipus="FURGONETA",
        vehicle_id=veh.id,
    )
    admin_session.add(mag)
    await admin_session.flush()

    art = Article(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        referencia_inventari="BRIDA-100",
        nom="Brida niló 100mm",
        unitat_mesura="UNITAT",
        estoc_optim=100.0,
        familia="FIXACIO",
    )
    admin_session.add(art)
    await admin_session.flush()

    estoc = EstocMagatzem(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        article_id=art.id,
        magatzem_id=mag.id,
        quantitat_fisica=45.0,
    )
    admin_session.add(estoc)
    await admin_session.flush()

    token = _crear_token_operari(str(operari_id), str(emp_id), rol="CAP_DE_COLLA")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # /api/v1/operari/vehicles/stock
        res1 = await ac.get("/api/v1/operari/vehicles/stock", headers=headers)
        assert res1.status_code == 200
        data1 = res1.json()
        assert len(data1) == 1
        assert data1[0]["nom"] == "Brida niló 100mm"
        assert data1[0]["quantitat_actual"] == 45.0
        assert data1[0]["quantitat_optima"] == 100.0

        # /api/v1/operari_pwa/vehicles/stock
        res2 = await ac.get("/api/v1/operari_pwa/vehicles/stock", headers=headers)
        assert res2.status_code == 200
        data2 = res2.json()
        assert len(data2) == 1
        assert data2[0]["referencia"] == "BRIDA-100"


@pytest.mark.asyncio
async def test_planols_and_alias_route(admin_session):
    """Verifica que tant /operari/planols com /planols/operari retornin les capes d'anotació."""
    emp_id = uuid.uuid4()
    operari_id = uuid.uuid4()
    nif = "B" + str(uuid.uuid4())[:8].upper()

    empresa = Empresa(
        id=emp_id,
        nom="Empresa Planols Test",
        nif=nif,
        subdomini="planols-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(
        id=operari_id,
        empresa_id=emp_id,
        nif=nif + "O",
        nom="Operari Dibuix",
        rol="CAP_DE_COLLA",
        pin_hash="dummy_hash",
    )
    admin_session.add(usuari)
    await admin_session.flush()

    client = Client(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="CLI-03",
        rao_social="Client Plànols",
        nif="B87654323",
    )
    admin_session.add(client)
    await admin_session.flush()

    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi="OT-PLANOL-1",
        client_id=client.id,
        titol="Plànol topogràfic obra",
        estat="PENDENT",
        adreca="Av. Catalunya 4",
    )
    admin_session.add(ot)
    await admin_session.flush()

    capa = CapaAnotacio(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        ordre_treball_id=ot.id,
        nom_capa="Capa Acometida Elèctrica",
        fitxer_vectorial_path="/docs/capes/capa_1.geojson",
        operari_id=operari_id,
        estat_capa="ACTIVA",
    )
    admin_session.add(capa)
    await admin_session.flush()

    token = _crear_token_operari(str(operari_id), str(emp_id), rol="CAP_DE_COLLA")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # /api/v1/operari/planols
        res1 = await ac.get("/api/v1/operari/planols", headers=headers)
        assert res1.status_code == 200
        data1 = res1.json()
        assert len(data1) == 1
        assert data1[0]["nom"] == "Capa Acometida Elèctrica"
        assert data1[0]["es_tancada"] is False

        # /api/v1/planols/operari
        res2 = await ac.get("/api/v1/planols/operari", headers=headers)
        assert res2.status_code == 200
        data2 = res2.json()
        assert len(data2) == 1
        assert data2[0]["id"] == str(capa.id)


@pytest.mark.asyncio
async def test_superadmin_segregation_on_marca(admin_session):
    """Verifica que un Superadmin no pugui cridar /gestio/configuracio/marca (Zero-Trust Segregation 403)."""
    superadmin_payload = {
        "sub": str(uuid.uuid4()),
        "email": "superadmin@sevalor.com",
        "is_superadmin": True,
        "rol": "SUPERADMIN",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    sa_token = jwt.encode(superadmin_payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    sa_headers = {"Authorization": f"Bearer {sa_token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/api/v1/gestio/configuracio/marca", headers=sa_headers)
        # Haurà de retornar 403 Forbidden per mandat Zero-Trust
        assert res.status_code == 403
        assert "Zero-Trust Segregation" in res.json().get("detail", "")


@pytest.mark.asyncio
async def test_operari_identificacio_and_public_cae_endpoint(admin_session):
    """Verifica l'endpoint autenticat /operari/identificacio i el públic /public/identificacio/{id}."""
    emp_id = uuid.uuid4()
    operari_id = uuid.uuid4()
    nif_empresa = "B" + str(uuid.uuid4())[:8].upper()
    nif_operari = "47" + str(uuid.uuid4())[:6].upper() + "Z"

    empresa = Empresa(
        id=emp_id,
        nom="Instal·lacions Elèctriques del Nord SL",
        nif=nif_empresa,
        subdomini="nord-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
        adreca="Carrer Major, 12, Girona",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(
        id=operari_id,
        empresa_id=emp_id,
        nif=nif_operari,
        nom="Marc",
        cognoms="Soler Roca",
        rol="OPERARI",
        pin_hash="pin_hash_1234",
    )
    admin_session.add(usuari)
    await admin_session.flush()

    token = _crear_token_operari(str(operari_id), str(emp_id), rol="OPERARI")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Sense autenticació a /operari/identificacio -> 401
        res_no_auth = await ac.get("/api/v1/operari/identificacio")
        assert res_no_auth.status_code == 401

        # 2. Amb autenticació a /operari/identificacio -> 200 (ZERO MOCK: sense docs reals -> llista buida)
        res_me = await ac.get("/api/v1/operari/identificacio", headers=headers)
        assert res_me.status_code == 200
        data_me = res_me.json()
        assert data_me["operari_id"] == str(operari_id)
        assert data_me["nom_complet"] == "Marc Soler Roca"
        assert data_me["nif"] == nif_operari
        assert data_me["empresa"]["nom"] == "Instal·lacions Elèctriques del Nord SL"
        assert f"/api/v1/public/identificacio/{operari_id}" in data_me["public_url"]
        assert data_me["validacions"] == []
        assert data_me["alta_seguretat_social"] is False

        # 3. Endpoint públic JSON sense documents -> llista buida (cap dada inventada)
        res_pub_json = await ac.get(f"/api/v1/public/identificacio/{operari_id}?format=json")
        assert res_pub_json.status_code == 200
        data_pub = res_pub_json.json()
        assert data_pub["validacions"] == []

        # 4. Endpoint públic HTML sense documents -> estat buit honest (no nombra docs inexistents)
        res_pub_html = await ac.get(f"/api/v1/public/identificacio/{operari_id}")
        assert res_pub_html.status_code == 200
        assert "text/html" in res_pub_html.headers.get("content-type", "")
        html_empty = res_pub_html.text
        assert "Marc Soler Roca" in html_empty
        assert nif_operari in html_empty
        assert "Alta Seguretat Social" not in html_empty
        assert "Certificat Mèdic" not in html_empty
        assert "Assegurança RC" not in html_empty

        # 5. Afegir documentació REAL a BD (PRL vigent + DocumentCAERC validat) amb context RLS
        await admin_session.execute(
            text("SELECT set_config('app.current_empresa_id', :eid, true)"),
            {"eid": str(emp_id)},
        )
        usuari.prl_certificat_vigencia = date.today() + timedelta(days=180)
        prov = Proveidor(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            codi="PRV-" + str(uuid.uuid4())[:6].upper(),
            rao_social="Mútua i PRL Oficial SL",
            nif="B" + str(uuid.uuid4())[:8].upper(),
        )
        admin_session.add(prov)
        await admin_session.flush()

        doc_cae = DocumentCAERC(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            proveidor_id=prov.id,
            tipus_document="ALTA_SS",
            estat="VALIDAT",
            data_caducitat=date.today() + timedelta(days=90),
            fitxer_path="cae/alta_ss_marc.pdf",
        )
        admin_session.add(doc_cae)
        await admin_session.flush()

        res_me_docs = await ac.get("/api/v1/operari/identificacio", headers=headers)
        assert res_me_docs.status_code == 200
        data_me_docs = res_me_docs.json()
        titols = [v["titol"] for v in data_me_docs["validacions"]]
        assert len(titols) == 2
        assert "Certificat de Formació PRL" in titols
        assert "Alta Seguretat Social" in titols
        assert "Certificat Mèdic d'Aptitud" not in titols
        assert data_me_docs["alta_seguretat_social"] is True

        res_pub_html_docs = await ac.get(f"/api/v1/public/identificacio/{operari_id}")
        assert res_pub_html_docs.status_code == 200
        assert "Alta Seguretat Social" in res_pub_html_docs.text
        assert "Certificat de Formació PRL" in res_pub_html_docs.text

        # 6. Operari inexistent -> 404
        bad_id = uuid.uuid4()
        res_bad = await ac.get(f"/api/v1/public/identificacio/{bad_id}")
        assert res_bad.status_code == 404


@pytest.mark.asyncio
async def test_estat_tancament_jornada_copilot_material_tiquets_i_vehicle_no_inventa_km(
    admin_session,
):
    """Verifica el tancament condicional (copilot/material/tiquets/picking) i no inventar km."""
    emp_id = uuid.uuid4()
    operari_id = uuid.uuid4()
    vehicle_id = uuid.uuid4()
    nif = "B" + str(uuid.uuid4())[:8].upper()

    empresa = Empresa(
        id=emp_id,
        nom="Empresa Tancament Test SL",
        nif=nif,
        subdomini="tanc-" + str(uuid.uuid4())[:6],
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    vehicle = Vehicle(
        id=vehicle_id,
        empresa_id=emp_id,
        matricula="4321XYZ",
        marca="Ford",
        model="Transit",
        odometre_acumulat=45000,
    )
    admin_session.add(vehicle)
    await admin_session.flush()

    usuari = Usuari(
        id=operari_id,
        empresa_id=emp_id,
        nif="Y" + str(uuid.uuid4())[:7].upper(),
        nom="Laia Copilot",
        rol="CAP_DE_COLLA",
        pin_hash="pin_hash_9999",
        vehicle_assignat_id=None,
    )
    admin_session.add(usuari)
    await admin_session.flush()

    jornada = RegistreJornadaLaboral(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        usuari_id=operari_id,
        hora_inici=datetime.now(timezone.utc),
        estat="EN_CURS",
    )
    admin_session.add(jornada)
    await admin_session.flush()

    token = _crear_token_operari(str(operari_id), str(emp_id), rol="CAP_DE_COLLA")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(emp_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Copilot sense vehicle, sense material, sense tiquets -> tot False
        res_empty = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_empty.status_code == 200
        d0 = res_empty.json()
        assert d0["te_vehicle_assignat"] is False
        assert d0["te_material_pendent_retorn"] is False
        assert d0["te_tiquets_pendents_custodia"] is False
        assert d0["te_picking_pendent"] is False

        # 2. Assignar vehicle a la jornada (amb foto odòmetre real, sense inventar km) -> te_vehicle_assignat = True
        res_asg = await ac.post(
            f"/api/v1/operari/jornada/{jornada.id}/vehicle",
            headers=headers,
            json={
                "vehicle_id": str(vehicle_id),
                "odometre_foto_path": "jornades/odometre_inici.webp",
            },
        )
        assert res_asg.status_code == 200
        res_with_v = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_with_v.status_code == 200
        assert res_with_v.json()["te_vehicle_assignat"] is True
        assert res_with_v.json()["vehicle_matricula"] == "4321XYZ"

        # 3. Check-in i check-out sense lectura numèrica -> NO inventa km ni sobreescriu 45000 amb 0
        res_ci = await ac.post(
            f"/api/v1/operari/vehicles/{vehicle_id}/checkin",
            headers=headers,
            json={"odometre_inicial": None, "nivell_combustible": "1/2"},
        )
        assert res_ci.status_code in (200, 201)
        assert res_ci.json()["odometre"] == 45000

        res_co = await ac.post(
            f"/api/v1/operari/vehicles/{vehicle_id}/checkout",
            headers=headers,
            json={"odometre_final": None, "nivell_combustible": "1/2"},
        )
        assert res_co.status_code in (200, 201)
        co_data = res_co.json()
        assert co_data["km_recorreguts"] is None
        assert co_data["odometre_pendent_ocr"] is True

        # 4. Canviar a copilot (vehicle_id = None) -> desassigna vehicle
        res_un = await ac.post(
            f"/api/v1/operari/jornada/{jornada.id}/vehicle",
            headers=headers,
            json={"vehicle_id": None},
        )
        assert res_un.status_code == 200
        res_after_un = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_after_un.json()["te_vehicle_assignat"] is False

        # 5. Material pendent de pick-in -> te_picking_pendent = True; carregat -> pendent retorn; retornat -> False
        await admin_session.execute(
            text("SELECT set_config('app.current_empresa_id', :eid, true)"),
            {"eid": str(emp_id)},
        )
        client = Client(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            codi="CLI-TANC-1",
            rao_social="Finca Picking Test",
            nif="C" + str(uuid.uuid4())[:8].upper(),
        )
        article = Article(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            referencia_inventari="ART-TANC-" + str(uuid.uuid4())[:4],
            nom="Tub PE 32mm",
            unitat_mesura="METRES_LINEALS",
            es_material_continu=True,
            familia="CANONADES",
        )
        admin_session.add_all([client, article])
        await admin_session.flush()

        ot = OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            client_id=client.id,
            codi="OT-TANC-1",
            titol="Instal·lació reg",
            adreca="Polígon Nord, 1",
            estat="EN_CURS",
        )
        admin_session.add(ot)
        await admin_session.flush()

        ot_op = OrdreTreballOperari(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            ordre_treball_id=ot.id,
            operari_id=operari_id,
        )
        admin_session.add(ot_op)
        await admin_session.flush()

        fulla = FullaPicking(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            ordre_treball_id=ot.id,
            estat_picking="PENDENT",
        )
        admin_session.add(fulla)
        await admin_session.flush()

        linia = LiniaPicking(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            picking_id=fulla.id,
            article_id=article.id,
            quantitat_prevista=10,
            quantitat_carregada_pick_in=0,
            quantitat_retornada_pick_out=0,
            quantitat_mermada=0,
        )
        admin_session.add(linia)
        await admin_session.flush()

        res_pick1 = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_pick1.json()["te_picking_pendent"] is True
        assert res_pick1.json()["te_material_pendent_retorn"] is False

        # Carregat però no retornat encara
        linia.quantitat_carregada_pick_in = 10
        await admin_session.flush()
        res_pick2 = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_pick2.json()["te_picking_pendent"] is False
        assert res_pick2.json()["te_material_pendent_retorn"] is True

        # Ja retornat completament -> box desapareix!
        linia.quantitat_retornada_pick_out = 10
        await admin_session.flush()
        res_pick3 = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_pick3.json()["te_material_pendent_retorn"] is False

        # 6. Tiquet d'avui pendent de custòdia -> True; després de confirmar -> False
        await admin_session.execute(
            text("SELECT set_config('app.current_empresa_id', :eid, true)"),
            {"eid": str(emp_id)},
        )
        tiquet = TiquetDespesa(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            usuari_id=operari_id,
            categoria="FERRETERIA",
            foto_tiquet_path="tiquets/t1.webp",
            estat_aprovacio="PENDENT",
            custodia_paper_confirmada=False,
        )
        admin_session.add(tiquet)
        await admin_session.flush()

        res_tiq1 = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_tiq1.json()["te_tiquets_pendents_custodia"] is True

        tiquet.custodia_paper_confirmada = True
        await admin_session.flush()
        res_tiq2 = await ac.get("/api/v1/operari/jornada/estat-tancament", headers=headers)
        assert res_tiq2.json()["te_tiquets_pendents_custodia"] is False


