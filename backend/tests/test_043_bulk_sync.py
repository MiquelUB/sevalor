import pytest
import uuid
from httpx import ASGITransport, AsyncClient
from app.main import app
from app.models.models import Empresa, Usuari

@pytest.fixture(scope="function")
async def setup_sync(admin_session, boss_token):
    token, empresa_id = boss_token

    # 0. Crear empresa i usuari per satisfer FKs
    boss_nif = "B" + str(uuid.uuid4())[:8].upper()
    import jwt
    from app.core.config import settings
    payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    user_id = payload["sub"]

    empresa = Empresa(id=uuid.UUID(empresa_id), nom='Test Sync', nif=boss_nif, subdomini='sync-' + str(uuid.uuid4())[:5], pla_subscripcio='STARTER', estat_pagament='ACTIU')
    admin_session.add(empresa)
    await admin_session.flush()

    usuari = Usuari(id=uuid.UUID(user_id), empresa_id=empresa.id, nif=str(uuid.uuid4())[:9], email=f"user_{user_id}@test.com", nom="Operari", password_hash="pass", rol="CAP_DE_COLLA", estat="ACTIU")
    admin_session.add(usuari)
    await admin_session.commit()

    from app.core.security import create_access_token
    operari_token = create_access_token({"sub": str(user_id), "rol": "CAP_DE_COLLA", "empresa_id": str(empresa_id)})

    return {
        "empresa_id": empresa_id,
        "token": operari_token,
        "user_id": user_id
    }

@pytest.mark.asyncio
async def test_bulk_sync_push(setup_sync):
    data = setup_sync
    headers = {"Authorization": f"Bearer {data['token']}", "X-Empresa-ID": data["empresa_id"]}

    payload = {
        "accions": [
            {
                "id": str(uuid.uuid4()),
                "accio": "FITXAR_JORNADA",
                "payload": {"tipus": "ENTRADA", "latitud": 41.0, "longitud": 2.0}
            },
            {
                "id": str(uuid.uuid4()),
                "accio": "CREAR_TIQUET",
                "payload": {"categoria": "CARBURANT", "import": 50.0}
            },
            {
                "id": str(uuid.uuid4()),
                "accio": "REPORTAR_INCIDENCIA",
                "payload": {"tipus": "AVARIA_VEHICLE", "descripcio": "Roda punxada"}
            },
            {
                "id": str(uuid.uuid4()),
                "accio": "INICIAR_TRAJECTE",
                "payload": {"ordre_id": str(uuid.uuid4())}
            },
            {
                "id": str(uuid.uuid4()),
                "accio": "FINALITZAR_ORDRE",
                "payload": {"ordre_id": str(uuid.uuid4()), "estat": "COMPLETADA"}
            }
        ]
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post("/api/v1/operari_pwa/sync/push", json=payload, headers=headers)

        assert res.status_code == 200
        json_resp = res.json()
        assert json_resp["status"] == "ok"
        assert json_resp["processades"] == 5
