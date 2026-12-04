"""Tests integrals per al RBAC dinàmic de la PWA /operari, GPS silenciós i Control Horari /gestio."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from app.main import app
from app.models.models import Client, Empresa, OrdreTreball, OrdreTreballOperari, Usuari


def _hash_pin(pin: str) -> str:
    return bcrypt.hashpw(pin.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _hash_pwd(pwd: str) -> str:
    return bcrypt.hashpw(pwd.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _make_headers(empresa_id: uuid.UUID, user: Usuari) -> dict[str, str]:
    token = create_access_token(
        {"sub": str(user.id), "rol": user.rol, "empresa_id": str(empresa_id)},
        expires_delta=timedelta(hours=1),
    )
    return {
        "Authorization": f"Bearer {token}",
        "X-Empresa-ID": str(empresa_id),
    }


@pytest_asyncio.fixture
async def setup_rbac_ch(admin_session):
    emp_id = uuid.uuid4()
    suffix = str(uuid.uuid4())[:6]
    empresa = Empresa(
        id=emp_id,
        nom=f"Empresa RBAC {suffix}",
        nif=f"B{suffix}99",
        subdomini=f"rbac-{suffix}",
        pla_subscripcio="PRO",
        estat_pagament="ACTIU",
    )
    admin_session.add(empresa)
    await admin_session.flush()

    client = Client(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        codi=f"CLI-{suffix}",
        rao_social="Client Prova RBAC",
        nif=f"C{suffix}11",
    )
    admin_session.add(client)
    await admin_session.flush()

    pin_hash = _hash_pin("4321")
    pwd_hash = _hash_pwd("SuperSecret123!")

    boss = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Joan Boss",
        email=f"boss-{suffix}@test.cat",
        nif=f"BS{suffix}",
        rol="BOSS",
        password_hash=pwd_hash,
        pin_hash=pin_hash,
        estat="ACTIU",
    )
    secretaria = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Anna Sec",
        email=f"sec-{suffix}@test.cat",
        nif=f"SC{suffix}",
        rol="SECRETARIA",
        password_hash=pwd_hash,
        pin_hash=pin_hash,
        estat="ACTIU",
    )
    enginyer = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Marc Eng",
        email=f"eng-{suffix}@test.cat",
        nif=f"EN{suffix}",
        rol="ENGINYER",
        password_hash=pwd_hash,
        pin_hash=pin_hash,
        estat="ACTIU",
    )
    cap_colla = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Pau Cap",
        email=f"cap-{suffix}@test.cat",
        nif=f"CC{suffix}",
        rol="CAP_DE_COLLA",
        password_hash=pwd_hash,
        pin_hash=pin_hash,
        estat="ACTIU",
    )
    op_amb_cap = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Oriol Equip",
        nif=f"OA{suffix}",
        rol="OPERARI",
        pin_hash=pin_hash,
        estat="ACTIU",
    )
    op_sol = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Pol Solitari",
        nif=f"OS{suffix}",
        rol="OPERARI",
        pin_hash=pin_hash,
        estat="ACTIU",
    )
    admin_session.add_all([boss, secretaria, enginyer, cap_colla, op_amb_cap, op_sol])
    await admin_session.flush()

    # OT 1: Cap de colla + op_amb_cap (operari subordinat -> FITXATGE_ONLY)
    ot_equip = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=client.id,
        codi=f"OT-EQ-{suffix}",
        titol="Obra en equip",
        adreca="Carrer Prova 1, Barcelona",
        estat="ASSIGNADA",
        cap_de_colla_id=cap_colla.id,
        latitud=41.3874,
        longitud=2.1686,
    )
    # OT 2: op_sol en solitari (sense Cap de Colla -> FULL)
    ot_sol = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=client.id,
        codi=f"OT-SOL-{suffix}",
        titol="Obra en solitari",
        adreca="Carrer Prova 2, Barcelona",
        estat="ASSIGNADA",
        cap_de_colla_id=op_sol.id,
        latitud=41.3874,
        longitud=2.1686,
    )
    admin_session.add_all([ot_equip, ot_sol])
    await admin_session.flush()

    admin_session.add_all(
        [
            OrdreTreballOperari(
                empresa_id=emp_id,
                ordre_treball_id=ot_equip.id,
                operari_id=cap_colla.id,
                es_cap_de_colla=True,
            ),
            OrdreTreballOperari(
                empresa_id=emp_id,
                ordre_treball_id=ot_equip.id,
                operari_id=op_amb_cap.id,
                es_cap_de_colla=False,
            ),
            OrdreTreballOperari(
                empresa_id=emp_id,
                ordre_treball_id=ot_sol.id,
                operari_id=op_sol.id,
                es_cap_de_colla=False,
            ),
        ]
    )
    await admin_session.flush()

    return {
        "empresa_id": emp_id,
        "client": client,
        "boss": boss,
        "secretaria": secretaria,
        "enginyer": enginyer,
        "cap_colla": cap_colla,
        "op_amb_cap": op_amb_cap,
        "op_sol": op_sol,
        "ot_equip": ot_equip,
        "ot_sol": ot_sol,
        "pin": "4321",
        "pwd": "SuperSecret123!",
    }


@pytest.mark.asyncio
async def test_operari_amb_cap_de_colla_nomes_fitxatge(setup_rbac_ch):
    ctx = setup_rbac_ch
    emp_id = ctx["empresa_id"]
    op = ctx["op_amb_cap"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Login PIN -> pwa_mode == FITXATGE_ONLY
        res_login = await ac.post(
            "/api/v1/operari_auth/login",
            json={"nif": op.nif, "pin": ctx["pin"]},
            headers={"X-Empresa-ID": str(emp_id)},
        )
        assert res_login.status_code == 200, res_login.text
        data_login = res_login.json()
        assert data_login["pwa_mode"] == "FITXATGE_ONLY"
        assert data_login["effective_role"] == "OPERARI_FITXATGE"

        headers = {
            "Authorization": f"Bearer {data_login['access_token']}",
            "X-Empresa-ID": str(emp_id),
        }

        # 2. Pot iniciar i finalitzar jornada (fitxatge)
        res_inici = await ac.post(
            "/api/v1/operari/jornada/inici",
            json={"latitud": 41.3874, "longitud": 2.1686},
            headers=headers,
        )
        assert res_inici.status_code == 201, res_inici.text
        jornada_id = res_inici.json()["id"]

        res_fi = await ac.post(
            f"/api/v1/operari/jornada/{jornada_id}/fi",
            json={"latitud": 41.3875, "longitud": 2.1687},
            headers=headers,
        )
        assert res_fi.status_code == 200, res_fi.text

        # 3. NO pot accedir a feines, vehicles, tiquets, incidències ni copilot (403)
        for path in (
            "/api/v1/operari/feines",
            "/api/v1/operari/vehicles",
            "/api/v1/operari/tiquets",
            "/api/v1/operari/incidencies",
        ):
            r = await ac.get(path, headers=headers)
            assert r.status_code == 403, f"Esperat 403 a {path}, obtingut {r.status_code}"

        # 4. Sync offline només admet FITXAR_JORNADA
        res_sync = await ac.post(
            "/api/v1/sync/push",
            json={
                "accions": [
                    {
                        "id": "a1",
                        "accio": "CREAR_INCIDENCIA",
                        "payload": {"text_observacions": "Bloquejada"},
                    }
                ]
            },
            headers=headers,
        )
        assert res_sync.status_code == 200
        assert res_sync.json()["processades"] == 0
        assert len(res_sync.json()["errors"]) == 1


@pytest.mark.asyncio
async def test_operari_en_solitari_te_acces_cap_de_colla_i_gps_silencios(setup_rbac_ch):
    ctx = setup_rbac_ch
    emp_id = ctx["empresa_id"]
    op_sol = ctx["op_sol"]
    ot_sol = ctx["ot_sol"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res_login = await ac.post(
            "/api/v1/operari_auth/login",
            json={"nif": op_sol.nif, "pin": ctx["pin"]},
            headers={"X-Empresa-ID": str(emp_id)},
        )
        assert res_login.status_code == 200, res_login.text
        assert res_login.json()["pwa_mode"] == "FULL"
        assert res_login.json()["effective_role"] == "CAP_DE_COLLA"

        headers = {
            "Authorization": f"Bearer {res_login.json()['access_token']}",
            "X-Empresa-ID": str(emp_id),
        }

        res_feines = await ac.get("/api/v1/operari/feines", headers=headers)
        assert res_feines.status_code == 200, res_feines.text

        # GPS silenciós: fora del radi de 50m NO retorna 400 ni alarma; registra desviació silenciosament
        res_comencar = await ac.put(
            f"/api/v1/operari/feines/{ot_sol.id}/comencar",
            json={"lat": 41.5000, "lng": 2.3000},
            headers=headers,
        )
        assert res_comencar.status_code == 200, res_comencar.text
        assert res_comencar.json()["desviacio_geovalla"] is True


@pytest.mark.asyncio
async def test_boss_enginyer_sense_ot_denegat_i_amb_ot_permes(setup_rbac_ch, admin_session):
    ctx = setup_rbac_ch
    emp_id = ctx["empresa_id"]
    enginyer = ctx["enginyer"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Sense OT activa -> 403 al login PWA i 403 a endpoints PWA
        res_denied = await ac.post(
            "/api/v1/operari_auth/login",
            json={"nif": enginyer.nif, "pin": ctx["pin"]},
            headers={"X-Empresa-ID": str(emp_id)},
        )
        assert res_denied.status_code == 403, res_denied.text

        # Assignem una OT activa a l'enginyer
        ot_eng = OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            client_id=ctx["client"].id,
            codi=f"OT-ENG-{str(uuid.uuid4())[:5]}",
            titol="Revisió tècnica",
            adreca="Carrer Tècnic 3, Barcelona",
            estat="ASSIGNADA",
            cap_de_colla_id=enginyer.id,
        )
        admin_session.add(ot_eng)
        await admin_session.flush()

        # Ara SÍ pot entrar a /operari amb rol efectiu CAP_DE_COLLA
        res_ok = await ac.post(
            "/api/v1/operari_auth/login",
            json={"nif": enginyer.nif, "pin": ctx["pin"]},
            headers={"X-Empresa-ID": str(emp_id)},
        )
        assert res_ok.status_code == 200, res_ok.text
        assert res_ok.json()["pwa_mode"] == "FULL"
        assert res_ok.json()["effective_role"] == "CAP_DE_COLLA"


@pytest.mark.asyncio
async def test_cap_de_colla_bloquejat_al_login_oficina(setup_rbac_ch):
    ctx = setup_rbac_ch
    cap = ctx["cap_colla"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/auth/login",
            json={"email": cap.email, "password": ctx["pwd"]},
        )
        assert res.status_code == 403, res.text


@pytest.mark.asyncio
async def test_control_horari_oficina_tots_rols_i_registre_pdf_nomes_boss_secretaria(setup_rbac_ch):
    ctx = setup_rbac_ch
    emp_id = ctx["empresa_id"]
    boss_h = _make_headers(emp_id, ctx["boss"])
    sec_h = _make_headers(emp_id, ctx["secretaria"])
    eng_h = _make_headers(emp_id, ctx["enginyer"])
    cap_h = _make_headers(emp_id, ctx["cap_colla"])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Enginyer pot fitxar la seva jornada d'oficina (sense GPS)
        r_start = await ac.post("/api/v1/gestio/control-horari/meu-inici", headers=eng_h)
        assert r_start.status_code == 201, r_start.text
        assert r_start.json()["jornada_activa"] is True

        r_state = await ac.get("/api/v1/gestio/control-horari/meu-estat", headers=eng_h)
        assert r_state.status_code == 200
        assert r_state.json()["jornada_activa"] is True

        r_end = await ac.post("/api/v1/gestio/control-horari/meu-fi", headers=eng_h)
        assert r_end.status_code == 200, r_end.text
        assert r_end.json()["jornada_activa"] is False
        assert r_end.json()["estat"] == "COMPLERT"

        # 2. Enginyer i Cap de Colla NO poden veure el registre global ni exportar PDF (403)
        assert (await ac.get("/api/v1/gestio/control-horari/registres", headers=eng_h)).status_code == 403
        assert (await ac.get("/api/v1/gestio/control-horari/export-pdf", headers=eng_h)).status_code == 403
        assert (await ac.get("/api/v1/gestio/control-horari/registres", headers=cap_h)).status_code == 403

        # 3. BOSS i SECRETARIA sí poden consultar tots els treballadors i exportar el PDF mensual
        mes_actual = datetime.now(timezone.utc).strftime("%Y-%m")
        r_boss = await ac.get(
            f"/api/v1/gestio/control-horari/registres?mes={mes_actual}",
            headers=boss_h,
        )
        assert r_boss.status_code == 200, r_boss.text
        body = r_boss.json()
        # Inclou tots els treballadors (boss, secretaria, enginyer, cap_colla, op_amb_cap, op_sol = 6)
        assert len(body["treballadors"]) >= 6
        assert any(r["usuari_rol"] == "ENGINYER" and r["origen"] == "OFICINA" for r in body["registres"])

        r_sec_pdf = await ac.get(
            f"/api/v1/gestio/control-horari/export-pdf?mes={mes_actual}",
            headers=sec_h,
        )
        assert r_sec_pdf.status_code == 200, r_sec_pdf.text
        assert r_sec_pdf.headers["content-type"] == "application/pdf"
        assert r_sec_pdf.content.startswith(b"%PDF")
