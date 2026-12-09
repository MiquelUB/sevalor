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


@pytest.mark.asyncio
async def test_operari_sense_tasca_directa_nomes_fitxatge(setup_rbac_ch, admin_session):
    """Punt 1: Un OPERARI sense cap OT assignada directament (o dins quadrilla) pot fitxar jornada però només té accés a fitxatge."""
    ctx = setup_rbac_ch
    emp_id = ctx["empresa_id"]
    suffix = str(uuid.uuid4())[:6]

    op_sense_ot = Usuari(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Lluc SenseTasca",
        nif=f"ON{suffix}",
        rol="OPERARI",
        pin_hash=_hash_pin("4321"),
        estat="ACTIU",
    )
    admin_session.add(op_sense_ot)
    await admin_session.flush()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res_login = await ac.post(
            "/api/v1/operari_auth/login",
            json={"nif": op_sense_ot.nif, "pin": "4321"},
            headers={"X-Empresa-ID": str(emp_id)},
        )
        assert res_login.status_code == 200, res_login.text
        body = res_login.json()
        assert body["pwa_mode"] == "FITXATGE_ONLY"
        assert body["effective_role"] == "OPERARI_FITXATGE"

        headers = {
            "Authorization": f"Bearer {body['access_token']}",
            "X-Empresa-ID": str(emp_id),
        }

        # Pot fitxar entrada, consultar jornada activa i fitxar sortida
        r_inici = await ac.post(
            "/api/v1/operari/jornada/inici",
            json={"latitud": 41.3874, "longitud": 2.1686},
            headers=headers,
        )
        assert r_inici.status_code == 201, r_inici.text
        jid = r_inici.json()["id"]

        r_act = await ac.get("/api/v1/operari/jornada/activa", headers=headers)
        assert r_act.status_code == 200, r_act.text
        assert r_act.json()["id"] == jid
        assert r_act.json()["estat"] == "EN_CURS"

        r_fi = await ac.post(
            f"/api/v1/operari/jornada/{jid}/fi",
            json={"latitud": 41.3875, "longitud": 2.1687},
            headers=headers,
        )
        assert r_fi.status_code == 200, r_fi.text
        assert r_fi.json()["estat"] == "COMPLERT"

        # Té accés al seu Carnet CAE i codi QR públic d'identificació
        r_id = await ac.get("/api/v1/operari/identificacio", headers=headers)
        assert r_id.status_code == 200, r_id.text
        id_body = r_id.json()
        assert id_body["pwa_mode"] == "FITXATGE_ONLY"
        assert id_body["operari_id"] == str(op_sense_ot.id)
        assert f"/api/v1/public/identificacio/{op_sense_ot.id}" in id_body["public_url"]

        r_pub_qr = await ac.get(f"/api/v1/public/identificacio/{op_sense_ot.id}?format=json")
        assert r_pub_qr.status_code == 200, r_pub_qr.text
        assert r_pub_qr.json()["operari_id"] == str(op_sense_ot.id)

        # NO té accés als mòduls operatius (feines, materials, vehicles, picking)
        for path in (
            "/api/v1/operari/feines",
            "/api/v1/operari/materials",
            "/api/v1/operari/vehicles",
            "/api/v1/operari/picking/vehicle-stock",
        ):
            r = await ac.get(path, headers=headers)
            assert r.status_code == 403, f"Esperat 403 a {path}, obtingut {r.status_code}"


@pytest.mark.asyncio
async def test_aillament_per_ot_i_magatzem_furgoneta_gestio_operari(setup_rbac_ch, admin_session):
    """Punts 2 i 5: OTs concloses desapareixen de /operari, cada OT aïlla picking/vehicle/furgoneta, i traspàs Gestió <-> Operari és 100% funcional."""
    from app.models.models import (
        Article,
        EstocMagatzem,
        FullaPicking,
        LiniaPicking,
        Magatzem,
        Vehicle,
    )

    ctx = setup_rbac_ch
    emp_id = ctx["empresa_id"]
    cap = ctx["cap_colla"]
    boss = ctx["boss"]
    client = ctx["client"]
    suffix = str(uuid.uuid4())[:6]

    boss_h = _make_headers(emp_id, boss)
    cap_h = _make_headers(emp_id, cap)

    # 1. Crear Nau Central + 2 Vehicles (Van A i Van B) via Gestió
    nau = Magatzem(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        nom="Nau Central Prova",
        tipus="NAU_CENTRAL",
        actiu=True,
    )
    veh_a = Vehicle(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        matricula=f"1111{suffix[:3].upper()}",
        marca="Ford",
        model="Transit A",
        estat="OPERATIU",
    )
    veh_b = Vehicle(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        matricula=f"2222{suffix[:3].upper()}",
        marca="Renault",
        model="Trafic B",
        estat="OPERATIU",
    )
    art_a = Article(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        referencia_inventari=f"ART-A-{suffix}",
        nom="Vàlvula A",
        unitat_mesura="UNITAT",
        familia="VALVULERIA",
        estoc_optim=20.0,
        preu_venda=15.0,
    )
    art_b = Article(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        referencia_inventari=f"ART-B-{suffix}",
        nom="Tub B",
        unitat_mesura="METRES_LINEALS",
        familia="TUBERIA",
        es_material_continu=True,
        estoc_optim=50.0,
        preu_venda=8.0,
    )
    admin_session.add_all([nau, veh_a, veh_b, art_a, art_b])
    await admin_session.flush()

    admin_session.add(
        EstocMagatzem(
            empresa_id=emp_id,
            magatzem_id=nau.id,
            article_id=art_a.id,
            quantitat_fisica=30.0,
            quantitat_virtual_reservada=0.0,
        )
    )
    await admin_session.flush()

    # 2. Crear OT A (amb Van A), OT B (amb Van B) i OT Tancada (FINALITZADA)
    ot_a = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=client.id,
        codi=f"OT-A-{suffix}",
        titol="Feina A",
        adreca="Carrer A",
        estat="EN_CURS",
        cap_de_colla_id=cap.id,
        vehicle_id=veh_a.id,
    )
    ot_b = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=client.id,
        codi=f"OT-B-{suffix}",
        titol="Feina B",
        adreca="Carrer B",
        estat="ASSIGNADA",
        cap_de_colla_id=cap.id,
        vehicle_id=veh_b.id,
    )
    ot_fin = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=client.id,
        codi=f"OT-FIN-{suffix}",
        titol="Feina Conclosa",
        adreca="Carrer Fi",
        estat="FINALITZADA",
        cap_de_colla_id=cap.id,
        vehicle_id=veh_a.id,
    )
    admin_session.add_all([ot_a, ot_b, ot_fin])
    await admin_session.flush()

    fp_a = FullaPicking(empresa_id=emp_id, ordre_treball_id=ot_a.id, vehicle_id=veh_a.id, estat_picking="PENDENT")
    fp_b = FullaPicking(empresa_id=emp_id, ordre_treball_id=ot_b.id, vehicle_id=veh_b.id, estat_picking="PENDENT")
    fp_fin = FullaPicking(empresa_id=emp_id, ordre_treball_id=ot_fin.id, vehicle_id=veh_a.id, estat_picking="RECONCILIAT")
    admin_session.add_all([fp_a, fp_b, fp_fin])
    await admin_session.flush()

    admin_session.add_all(
        [
            LiniaPicking(empresa_id=emp_id, picking_id=fp_a.id, article_id=art_a.id, quantitat_prevista=5.0),
            LiniaPicking(empresa_id=emp_id, picking_id=fp_b.id, article_id=art_b.id, quantitat_prevista=10.0),
            LiniaPicking(empresa_id=emp_id, picking_id=fp_fin.id, article_id=art_a.id, quantitat_prevista=3.0),
        ]
    )
    await admin_session.flush()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # A. OT conclosa (FINALITZADA) NO apareix a /operari/feines ni a /operari/materials
        r_feines = await ac.get("/api/v1/operari/feines", headers=cap_h)
        assert r_feines.status_code == 200, r_feines.text
        ids_feines = {f["id"] for f in r_feines.json()}
        assert str(ot_a.id) in ids_feines
        assert str(ot_b.id) in ids_feines
        assert str(ot_fin.id) not in ids_feines

        # B. Materials strictly scoped per OT
        r_mat_a = await ac.get(f"/api/v1/operari/materials?ordre_treball_id={ot_a.id}", headers=cap_h)
        assert r_mat_a.status_code == 200
        assert [m["article_id"] for m in r_mat_a.json()] == [str(art_a.id)]

        r_mat_b = await ac.get(f"/api/v1/operari/materials?ordre_treball_id={ot_b.id}", headers=cap_h)
        assert r_mat_b.status_code == 200
        assert [m["article_id"] for m in r_mat_b.json()] == [str(art_b.id)]

        r_mat_fin = await ac.get(f"/api/v1/operari/materials?ordre_treball_id={ot_fin.id}", headers=cap_h)
        assert r_mat_fin.status_code == 200
        assert r_mat_fin.json() == []

        # C. Vehicles strictly scoped per OT
        r_veh_a = await ac.get(f"/api/v1/operari/vehicles?ordre_treball_id={ot_a.id}", headers=cap_h)
        assert r_veh_a.status_code == 200
        assert [v["id"] for v in r_veh_a.json()] == [str(veh_a.id)]

        r_veh_b = await ac.get(f"/api/v1/operari/vehicles?ordre_treball_id={ot_b.id}", headers=cap_h)
        assert r_veh_b.status_code == 200
        assert [v["id"] for v in r_veh_b.json()] == [str(veh_b.id)]

        # D. Gestió llista magatzems (crea/sincronitza FURGONETA) i traspassa 10 uts a Van A
        r_mags = await ac.get("/api/v1/gestio/magatzem/magatzems", headers=boss_h)
        assert r_mags.status_code == 200, r_mags.text
        mags = r_mags.json()
        mag_van_a = next((m for m in mags if m.get("vehicle_id") == str(veh_a.id)), None)
        assert mag_van_a is not None

        r_traspas = await ac.post(
            "/api/v1/gestio/magatzem/traspas-furgoneta",
            json={
                "article_id": str(art_a.id),
                "origen_magatzem_id": str(nau.id),
                "desti_magatzem_id": mag_van_a["id"],
                "quantitat": 10.0,
            },
            headers=boss_h,
        )
        assert r_traspas.status_code == 200, r_traspas.text
        assert r_traspas.json()["estoc_desti_actual"] == 10.0

        # E. /operari veu l'estoc actualitzat a Van A (per OT A) i 0 a Van B (per OT B)
        r_vs_a = await ac.get(f"/api/v1/operari/picking/vehicle-stock?ordre_treball_id={ot_a.id}", headers=cap_h)
        assert r_vs_a.status_code == 200, r_vs_a.text
        assert len(r_vs_a.json()["items"]) == 1
        assert r_vs_a.json()["items"][0]["quantitat_disponible"] == 10.0

        r_vs_b = await ac.get(f"/api/v1/operari/picking/vehicle-stock?ordre_treball_id={ot_b.id}", headers=cap_h)
        assert r_vs_b.status_code == 200, r_vs_b.text
        assert r_vs_b.json()["items"] == []

        r_stock_veh_a = await ac.get(f"/api/v1/operari/vehicles/stock?ordre_treball_id={ot_a.id}", headers=cap_h)
        assert r_stock_veh_a.status_code == 200
        assert len(r_stock_veh_a.json()) == 1
        assert r_stock_veh_a.json()[0]["quantitat_actual"] == 10.0

        # F. Operari consumeix 4 uts de Van A a OT A -> estoc baixa a 6 a /operari i /gestio
        r_cons = await ac.post(
            "/api/v1/operari/picking/consum-vehicle",
            json={
                "ordre_treball_id": str(ot_a.id),
                "article_id": str(art_a.id),
                "quantitat": 4.0,
            },
            headers=cap_h,
        )
        assert r_cons.status_code == 201, r_cons.text
        assert r_cons.json()["estoc_restant_furgoneta"] == 6.0
        linia_van_id = r_cons.json()["linia_id"]

        r_gestio_estoc = await ac.get(
            f"/api/v1/gestio/magatzem/magatzems/{mag_van_a['id']}/estoc",
            headers=boss_h,
        )
        assert r_gestio_estoc.status_code == 200
        assert r_gestio_estoc.json()[0]["quantitat_disponible"] == 6.0

        # G. Operari retorna 2 uts a Van A -> estoc torna a 8 a /operari i /gestio
        r_ret = await ac.put(
            f"/api/v1/operari/picking/linies/{linia_van_id}",
            json={"quantitat_carregada_pick_in": 4.0, "quantitat_retornada_pick_out": 2.0},
            headers=cap_h,
        )
        assert r_ret.status_code == 200, r_ret.text

        r_gestio_estoc2 = await ac.get(
            f"/api/v1/gestio/magatzem/magatzems/{mag_van_a['id']}/estoc",
            headers=boss_h,
        )
        assert r_gestio_estoc2.status_code == 200
        assert r_gestio_estoc2.json()[0]["quantitat_disponible"] == 8.0

