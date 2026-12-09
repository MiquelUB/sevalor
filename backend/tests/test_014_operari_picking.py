import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.models.models import Client, Empresa, Usuari


@pytest_asyncio.fixture
async def setup_picking_test(admin_session):
    empresa_id = str(uuid.uuid4())
    operari_id = str(uuid.uuid4())
    nif_rand = "NIF-" + str(uuid.uuid4())[:5]

    # Empresa i Operari
    admin_session.add(Empresa(
        id=uuid.UUID(empresa_id), nom='Test Picking', nif=nif_rand, subdomini='pickpwa-' + str(uuid.uuid4())[:8], pla_subscripcio='STARTER', estat_pagament='ACTIU'
    ))
    await admin_session.flush()
    admin_session.add(Usuari(
        id=uuid.UUID(operari_id), empresa_id=uuid.UUID(empresa_id), nif=nif_rand + 'P', nom='Pere Picking', rol='CAP_DE_COLLA', pin_hash='hash', pin_bloquejat=False, intents_pin_fallits=0
    ))
    await admin_session.flush()

    # Client i Ordre
    client_id = str(uuid.uuid4())
    admin_session.add(Client(
        id=uuid.UUID(client_id), empresa_id=uuid.UUID(empresa_id), codi='CLI-1', rao_social='C', nif='B12345678'
    ))
    await admin_session.flush()
    ordre_id = str(uuid.uuid4())
    from app.models.models import Article, OrdreTreball
    admin_session.add(OrdreTreball(
        id=uuid.UUID(ordre_id), empresa_id=uuid.UUID(empresa_id), codi='OT-1', client_id=uuid.UUID(client_id), titol='OT picking', estat='PENDENT', adreca='Adreça de prova', data_planificacio=None
    ))
    await admin_session.flush()

    # Article
    article_id = str(uuid.uuid4())
    admin_session.add(Article(
        id=uuid.UUID(article_id), empresa_id=uuid.UUID(empresa_id), referencia_inventari='REF-1', nom='Article Picking'
    ))
    await admin_session.flush()
    await admin_session.flush()

    return {"empresa_id": empresa_id, "operari_id": operari_id, "ordre_id": ordre_id, "article_id": article_id}

@pytest.mark.asyncio
async def test_crear_picking(setup_picking_test):
    data = setup_picking_test
    from datetime import datetime, timedelta, timezone

    import jwt

    from app.core.config import settings

    payload = {
        "sub": data["operari_id"],
        "rol": "CAP_DE_COLLA",
        "empresa_id": data["empresa_id"],
        "exp": datetime.now(timezone.utc) + timedelta(minutes=60)
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Alta Fulla de Picking
        res_fulla = await ac.post("/api/v1/operari/picking", json={"ordre_treball_id": data["ordre_id"]}, headers=headers)
        assert res_fulla.status_code == 201
        picking_id = res_fulla.json()["id"]

        # Inserir línia
        linia_payload = {
            "picking_id": picking_id,
            "article_id": data["article_id"],
            "quantitat_prevista": 2.5
        }
        res_linia = await ac.post(f"/api/v1/operari/picking/{picking_id}/linies", json=linia_payload, headers=headers)
        assert res_linia.status_code == 201
        assert res_linia.json()["quantitat_prevista"] == 2.5
