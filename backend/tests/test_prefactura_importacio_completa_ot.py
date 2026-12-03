"""Tests de regressió: Importació completa de camps d'OT conciliada i Pressupost a Pre-factura."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.v1.operari_auth import create_access_token
from app.main import app
from app.models.models import (
    Article,
    Client,
    Empresa,
    EstocMagatzem,
    FullaPicking,
    HistorialAssignacioVehicle,
    LiniaPicking,
    Magatzem,
    OrdreTreball,
    OrdreTreballTramTemps,
    Pressupost,
    TiquetDespesa,
    Usuari,
    Vehicle,
)
from app.services.pressupost_service import desar_detalls_pressupost_disc
from app.services.sovereign_storage import inicialitzar_arbre_carpetes_disc


async def _seed_tenant_pref(admin_session, disc_root: Path, label: str) -> Dict[str, Any]:
    inicialitzar_arbre_carpetes_disc(disc_root)
    emp_id = uuid.uuid4()
    boss_id = uuid.uuid4()
    eng_id = uuid.uuid4()
    op_id = uuid.uuid4()
    cli_id = uuid.uuid4()
    mag_id = uuid.uuid4()
    veh_id = uuid.uuid4()
    art_picked_zero_cat_id = uuid.uuid4()
    art_unpicked_id = uuid.uuid4()

    admin_session.add(
        Empresa(
            id=emp_id,
            nom=f"Sevalor PrefComplet {label} SL",
            nif="B" + emp_id.hex[:8].upper(),
            subdomini=f"prefc-{label.lower()}-{emp_id.hex[:6]}",
            pla_subscripcio="PRO",
            estat_pagament="ACTIU",
            disc_dur_url=str(disc_root),
            node_ia_actiu=True,
        )
    )
    await admin_session.flush()

    for uid, nom_u, rol_u in [
        (boss_id, "Boss", "BOSS"),
        (eng_id, "Enginyer", "ENGINYER"),
        (op_id, "Operari", "OPERARI"),
    ]:
        admin_session.add(
            Usuari(
                id=uid,
                empresa_id=emp_id,
                nif=f"{rol_u[0]}{uid.hex[:7].upper()}P",
                nom=nom_u,
                cognoms=label,
                email=f"{rol_u.lower()}-{emp_id.hex[:6]}@sevalor.test",
                telefon="622333444",
                rol=rol_u,
                pin_hash="fake",
                password_hash="fake",
                estat="ACTIU",
                cost_hora_eur=22.0,
            )
        )

    admin_session.add(
        Client(
            id=cli_id,
            empresa_id=emp_id,
            codi=f"CLI-PC-{emp_id.hex[:5].upper()}",
            rao_social=f"Agrícola {label} S.L.",
            nif="A" + cli_id.hex[:8].upper(),
            adreca_fiscal="Carrer Major 10",
            actiu=True,
        )
    )
    admin_session.add(
        Magatzem(
            id=mag_id,
            empresa_id=emp_id,
            nom=f"Nau {label}",
            tipus="NAU",
            actiu=True,
        )
    )
    admin_session.add(
        Vehicle(
            id=veh_id,
            empresa_id=emp_id,
            matricula=f"{emp_id.hex[:4].upper()}ABC",
            marca="Ford",
            model="Transit",
            estat="ASSIGNAT",
            preu_km_exces_eur=0.60,
            odometre_acumulat=10050,
        )
    )
    admin_session.add_all(
        [
            Article(
                id=art_picked_zero_cat_id,
                empresa_id=emp_id,
                referencia_inventari=f"MAT1-{emp_id.hex[:4].upper()}",
                nom="Electrovàlvula 24V",
                unitat_mesura="UNITAT",
                preu_cost=12.00,
                preu_cost_mitja=12.00,
                pmp_actual=12.00,
                preu_venda=0.00,  # Catàleg a 0 € -> ha de prevaler el preu pactat del Pressupost!
                estoc_total_actual=50.0,
            ),
            Article(
                id=art_unpicked_id,
                empresa_id=emp_id,
                referencia_inventari=f"MAT2-{emp_id.hex[:4].upper()}",
                nom="Colze PE 63mm",
                unitat_mesura="UNITAT",
                preu_cost=5.00,
                preu_cost_mitja=5.00,
                pmp_actual=5.00,
                preu_venda=15.00,
                estoc_total_actual=100.0,
            ),
        ]
    )
    await admin_session.flush()

    admin_session.add_all(
        [
            EstocMagatzem(
                id=uuid.uuid4(),
                empresa_id=emp_id,
                magatzem_id=mag_id,
                article_id=art_picked_zero_cat_id,
                quantitat_fisica=50.0,
                quantitat_virtual_reservada=2.0,
                quantitat_cuarentena=0.0,
            ),
            EstocMagatzem(
                id=uuid.uuid4(),
                empresa_id=emp_id,
                magatzem_id=mag_id,
                article_id=art_unpicked_id,
                quantitat_fisica=100.0,
                quantitat_virtual_reservada=4.0,
                quantitat_cuarentena=0.0,
            ),
        ]
    )
    await admin_session.flush()

    def _hdr(uid: uuid.UUID, rol: str) -> Dict[str, str]:
        tok = create_access_token(str(uid), rol, str(emp_id), timedelta(minutes=30))
        return {"Authorization": f"Bearer {tok}", "X-Empresa-ID": str(emp_id)}

    return {
        "emp_id": emp_id,
        "boss_id": boss_id,
        "eng_id": eng_id,
        "op_id": op_id,
        "cli_id": cli_id,
        "mag_id": mag_id,
        "veh_id": veh_id,
        "art_picked_zero_cat_id": art_picked_zero_cat_id,
        "art_unpicked_id": art_unpicked_id,
        "headers_boss": _hdr(boss_id, "BOSS"),
        "headers_eng": _hdr(eng_id, "ENGINYER"),
    }


@pytest_asyncio.fixture
async def setup_pref_complet(admin_session, tmp_path: Path):
    ta = await _seed_tenant_pref(admin_session, tmp_path / "disc_pc_a", "A")
    tb = await _seed_tenant_pref(admin_session, tmp_path / "disc_pc_b", "B")
    await admin_session.commit()
    return {"a": ta, "b": tb}


@pytest.mark.asyncio
async def test_01_pressupost_a_ot_picking_parcial_i_prefactura_completa_460_eur(
    setup_pref_complet: Dict[str, Any],
    admin_session,
):
    """Verifica que passar-a-prefacturacio importa el 100% dels camps (460.20 €):
    mà d'obra, picking parcial sense perdre línies no picades, preu pactat pressupost,
    materials fora de picking, desplaçament, eines facturables i maquinària.
    """
    ta = setup_pref_complet["a"]
    emp_id = ta["emp_id"]

    pres = Pressupost(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=ta["cli_id"],
        numero=f"PRE-460-{emp_id.hex[:4].upper()}",
        total=460.20,
        estat="APROVAT",
    )
    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=ta["cli_id"],
        cap_de_colla_id=ta["op_id"],
        vehicle_id=ta["veh_id"],
        codi=f"OT-460-{emp_id.hex[:4].upper()}",
        titol="Instal·lació sector reg nord",
        adreca="Finca Nord, Parcel·la 12",
        estat="COMPLERT",
        data_planificacio=date.today(),
        data_finalitzacio_camp=date.today(),
        hora_inici_prevista=datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc),
        hora_fi_prevista=datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc),
        hores_imputades_facturables=4.0,
        preu_venda_hora_aplicat=45.00,
        km_imputats=40,
        import_pressupostat=460.20,
        import_pressupostat_net=380.33,
    )
    admin_session.add_all([pres, ot])
    await admin_session.flush()

    fp = FullaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        ordre_treball_id=ot.id,
        vehicle_id=ta["veh_id"],
        estat_picking="EN_CURS",
    )
    admin_session.add(fp)
    await admin_session.flush()

    # Picking parcial: 1 línia picada (amb preu_venda=0 al catàleg) i 1 línia sense pick-in (pick_in=0)
    lp_picked = LiniaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        picking_id=fp.id,
        article_id=ta["art_picked_zero_cat_id"],
        magatzem_id=ta["mag_id"],
        quantitat_prevista=2.0,
        quantitat_carregada_pick_in=2.0,
        quantitat_retornada_pick_out=0.0,
        quantitat_mermada=0.0,
        origen_estoc="NAU",
    )
    lp_unpicked = LiniaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        picking_id=fp.id,
        article_id=ta["art_unpicked_id"],
        magatzem_id=ta["mag_id"],
        quantitat_prevista=4.0,
        quantitat_carregada_pick_in=0.0,
        quantitat_retornada_pick_out=0.0,
        quantitat_mermada=0.0,
        origen_estoc="NAU",
    )
    admin_session.add_all([lp_picked, lp_unpicked])
    await admin_session.commit()

    # Desar detalls complets del pressupost vinculat al disc sobirà (total base = 380.33 €, IVA 21% = 79.87 €, total = 460.20 €)
    await desar_detalls_pressupost_disc(
        admin_session,
        emp_id,
        pres,
        {
            "ordre_treball_id": str(ot.id),
            "base_imposable": 380.33,
            "quota_iva": 79.87,
            "descompte_global_pct": 0.0,
            "desplacament_km": 40.0,
            "desplacament_preu_km": 0.50,
            "linies": [
                {
                    "tipus_linia": "MA_OBRA",
                    "seccio": "Mà d'obra i instal·lació",
                    "concepte": "Mà d'obra tècnica especialitzada",
                    "quantitat": 4.0,
                    "preu_unitari": 45.00,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 180.00,
                },
                {
                    "tipus_linia": "MATERIAL",
                    "article_id": str(ta["art_picked_zero_cat_id"]),
                    "seccio": "Materials i subministraments",
                    "concepte": "Electrovàlvula 24V",
                    "quantitat": 2.0,
                    "preu_unitari": 25.00,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 50.00,
                },
                {
                    "tipus_linia": "MATERIAL",
                    "article_id": str(ta["art_unpicked_id"]),
                    "seccio": "Materials i subministraments",
                    "concepte": "Colze PE 63mm",
                    "quantitat": 4.0,
                    "preu_unitari": 15.00,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 60.00,
                },
                {
                    "tipus_linia": "MATERIAL",
                    "seccio": "Materials i subministraments",
                    "concepte": "Junta especial tefló (fora catàleg)",
                    "quantitat": 1.0,
                    "preu_unitari": 30.00,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 30.00,
                },
                {
                    "tipus_linia": "DESPLACAMENT",
                    "seccio": "Desplaçament i vehicle",
                    "concepte": "Desplaçament Ford Transit",
                    "quantitat": 40.0,
                    "preu_unitari": 0.50,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 20.00,
                },
                {
                    "tipus_linia": "EINA",
                    "seccio": "Eines i maquinària",
                    "concepte": "Ús d'eina: Soldadora electrofusió",
                    "quantitat": 1.0,
                    "preu_unitari": 25.00,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 25.00,
                },
                {
                    "tipus_linia": "MAQUINARIA",
                    "seccio": "Desplaçament i vehicle",
                    "concepte": "Ús per hores miniexcavadora",
                    "quantitat": 1.0,
                    "preu_unitari": 15.33,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                    "subtotal": 15.33,
                },
            ],
        },
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as ac:
        # 1. La conciliació previsualitza exactament totes les 7 partides (460.20 €)
        r_conc = await ac.get(f"/gestio/feines/{ot.id}/conciliacio", headers=ta["headers_eng"])
        assert r_conc.status_code == 200, r_conc.text
        c_data = r_conc.json()
        prop = c_data["proposta_prefactura"]
        assert len(prop["linies"]) == 7
        assert prop["base_imposable"] == pytest.approx(380.33, abs=0.02)
        assert prop["liquid_exigible"] == pytest.approx(460.20, abs=0.02)

        # 2. Validar conciliació confirmant 4.0h i 40 km
        r_val = await ac.put(
            f"/gestio/feines/{ot.id}/validar-conciliacio",
            json={
                "hores_imputades_facturables": 4.0,
                "km_imputats": 40,
                "checklist_conciliacio": {
                    "hores_revisades": True,
                    "materials_conciliats": True,
                    "evidencies_comprovades": True,
                    "incidencies_tiquets": True,
                },
            },
            headers=ta["headers_eng"],
        )
        assert r_val.status_code == 200, r_val.text
        assert r_val.json()["proposta_prefactura"]["liquid_exigible"] == pytest.approx(460.20, abs=0.02)

        # 3. Generar Pre-factura -> ha d'importar exactament les 7 partides i 460.20 €!
        r_pref = await ac.post(
            f"/gestio/feines/{ot.id}/passar-a-prefacturacio",
            json={"incloure_tiquets_camp": True},
            headers=ta["headers_eng"],
        )
        assert r_pref.status_code == 201, r_pref.text
        pref = r_pref.json()
        assert len(pref["linies"]) == 7
        assert float(pref["base_imposable"]) == pytest.approx(380.33, abs=0.02)
        assert float(pref["liquid_exigible"]) == pytest.approx(460.20, abs=0.02)


@pytest.mark.asyncio
async def test_02_wip_prefacturar_importa_trams_odometre_picking_parcial_i_tiquets(
    setup_pref_complet: Dict[str, Any],
    admin_session,
):
    """Verifica que /wip-control/{ot_id}/prefacturar importa trams de temps (fallback quan hores=0),
    km derivats d'odòmetre vehicle, picking parcial i tiquets de camp sense pèrdues.
    """
    ta = setup_pref_complet["a"]
    emp_id = ta["emp_id"]

    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=ta["cli_id"],
        cap_de_colla_id=ta["op_id"],
        vehicle_id=ta["veh_id"],
        codi=f"OT-WIP-{emp_id.hex[:4].upper()}",
        titol="Reparació bomba hidràulica",
        adreca="Finca Sud",
        estat="TANCADA",
        data_planificacio=date.today(),
        data_finalitzacio_camp=date.today(),
        hores_imputades_facturables=0.0,  # Fallback a OrdreTreballTramTemps (2h = 7200s)
        preu_venda_hora_aplicat=50.00,
        km_imputats=0,  # Fallback a odòmetre (10050 - 10000 = 50 km * 0.60 = 30.00 €)
    )
    admin_session.add(ot)
    await admin_session.flush()

    now_utc = datetime.now(timezone.utc)
    admin_session.add(
        OrdreTreballTramTemps(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            ordre_treball_id=ot.id,
            operari_id=ta["op_id"],
            hora_inici=now_utc - timedelta(hours=2),
            hora_fi=now_utc,
            durada_segons=7200,
        )
    )
    admin_session.add(
        HistorialAssignacioVehicle(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            vehicle_id=ta["veh_id"],
            conductor_id=ta["op_id"],
            data_inici=now_utc - timedelta(hours=3),
            data_fi=now_utc,
            odometre_inici=10000,
            odometre_fi=10050,
        )
    )
    fp = FullaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        ordre_treball_id=ot.id,
        vehicle_id=ta["veh_id"],
        estat_picking="EN_CURS",
    )
    admin_session.add(fp)
    await admin_session.flush()

    admin_session.add(
        LiniaPicking(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            picking_id=fp.id,
            article_id=ta["art_unpicked_id"],
            magatzem_id=ta["mag_id"],
            quantitat_prevista=3.0,
            quantitat_carregada_pick_in=0.0,
            quantitat_retornada_pick_out=0.0,
            quantitat_mermada=0.0,
            origen_estoc="NAU",
        )
    )
    admin_session.add(
        TiquetDespesa(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            categoria="FERRETERIA",
            usuari_id=ta["op_id"],
            ordre_treball_id=ot.id,
            data_tiquet=date.today(),
            base_imposable=20.00,
            iva_pct=21.0,
            quota_iva=4.20,
            import_total=24.20,
            estat_aprovacio="APROVAT",
            estat_fiscal="PROCESSAT",
            nom_fitxer_visible="tiquet_wip.webp",
            foto_tiquet_path="08_tiquets/tiquet_wip.webp",
        )
    )
    await admin_session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as ac:
        r_pref = await ac.post(
            f"/gestio/comptabilitat/wip-control/{ot.id}/prefacturar",
            headers=ta["headers_boss"],
        )
        assert r_pref.status_code == 201, r_pref.text
        pref = r_pref.json()
        # Base = 2h*50 (100) + 3u*15 (45) + 50km*0.60 (30) + tiquet (20) = 195.00; IVA 21% = 40.95; Total = 235.95
        assert float(pref["liquid_exigible"]) == pytest.approx(235.95, abs=0.02)

        # RLS: Tenant B no pot veure la pre-factura del Tenant A
        tb = setup_pref_complet["b"]
        r_rls = await ac.get(
            f"/gestio/comptabilitat/factures/{pref['id']}",
            headers=tb["headers_boss"],
        )
        assert r_rls.status_code == 404


@pytest.mark.asyncio
async def test_03_ot_validada_tarifa_barema_zero_wip_i_prefactura_coherent(
    setup_pref_complet: Dict[str, Any],
    admin_session,
):
    """Regressió: una OT validada amb preu_venda_hora_aplicat=0 (defecte BD) ha d'agafar
    la tarifa del Barema (55 €/h), mostrar tots els valors reals a /wip-control (hores,
    materials sense pick-in, km i tiquets), permetre ajustar tarifa en validar-conciliacio,
    i generar la pre-factura amb compte_pgc correcte (705000 vs 700000) i metadades completes.
    """
    ta = setup_pref_complet["a"]
    tb = setup_pref_complet["b"]
    emp_id = ta["emp_id"]

    # OT amb preu_venda_hora_aplicat=0.00 (defecte SQL), hores_imputades=0 (fallback a previstes=3h),
    # km_imputats=25 (0.60 €/km = 15 €), 1 material sense pick-in (2u * 15 € = 30 €) i 1 tiquet (10 €)
    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=ta["cli_id"],
        cap_de_colla_id=ta["op_id"],
        vehicle_id=ta["veh_id"],
        codi=f"OT-BAR0-{emp_id.hex[:4].upper()}",
        titol="Manteniment bomba pou",
        adreca="Finca Oest",
        estat="COMPLERT",
        data_planificacio=date.today(),
        data_finalitzacio_camp=date.today(),
        hora_inici_prevista=datetime(2026, 6, 2, 8, 0, tzinfo=timezone.utc),
        hora_fi_prevista=datetime(2026, 6, 2, 11, 0, tzinfo=timezone.utc),
        hores_imputades_facturables=0.0,
        preu_venda_hora_aplicat=0.0,
        km_imputats=25,
    )
    admin_session.add(ot)
    await admin_session.flush()

    fp = FullaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        ordre_treball_id=ot.id,
        vehicle_id=ta["veh_id"],
        estat_picking="PENDENT",
    )
    admin_session.add(fp)
    await admin_session.flush()

    admin_session.add(
        LiniaPicking(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            picking_id=fp.id,
            article_id=ta["art_unpicked_id"],
            magatzem_id=ta["mag_id"],
            quantitat_prevista=2.0,
            quantitat_carregada_pick_in=0.0,
            quantitat_retornada_pick_out=0.0,
            quantitat_mermada=0.0,
            origen_estoc="NAU",
        )
    )
    admin_session.add(
        TiquetDespesa(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            categoria="FERRETERIA",
            usuari_id=ta["op_id"],
            ordre_treball_id=ot.id,
            data_tiquet=date.today(),
            base_imposable=10.00,
            iva_pct=21.0,
            quota_iva=2.10,
            import_total=12.10,
            estat_aprovacio="APROVAT",
            estat_fiscal="PROCESSAT",
            nom_fitxer_visible="tiquet_bar0.webp",
            foto_tiquet_path="08_tiquets/tiquet_bar0.webp",
        )
    )
    await admin_session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as ac:
        # 1. Configurar barema real a 55 €/h
        r_bar = await ac.put(
            "/gestio/configuracio/barema",
            json={"preu_hora_standard_eur": 55.0},
            headers=ta["headers_boss"],
        )
        assert r_bar.status_code == 200, r_bar.text

        # 2. Conciliació ha de resoldre 55 €/h (NO 0 €/h!) i 3.0 h previstes
        r_conc = await ac.get(f"/gestio/feines/{ot.id}/conciliacio", headers=ta["headers_boss"])
        assert r_conc.status_code == 200, r_conc.text
        c_data = r_conc.json()
        assert c_data["resum_comercial"]["preu_venda_hora_aplicat"] == pytest.approx(55.0, abs=0.01)
        # Base = 3h*55 (165) + 2u*15 (30) + 25km*0.60 (15) + tiquet (10) = 220.00
        assert c_data["proposta_prefactura"]["base_imposable"] == pytest.approx(220.00, abs=0.02)

        # 3. Validar conciliació ajustant la tarifa a 60 €/h sense passar hores explícites
        r_val = await ac.put(
            f"/gestio/feines/{ot.id}/validar-conciliacio",
            json={
                "preu_venda_hora_aplicat": 60.0,
                "km_imputats": 25,
                "checklist_conciliacio": {"hores_revisades": True, "materials_conciliats": True},
            },
            headers=ta["headers_boss"],
        )
        assert r_val.status_code == 200, r_val.text
        v_data = r_val.json()
        assert v_data["estat"] == "VALIDADA_PER_FACTURAR"
        assert v_data["resum_comercial"]["preu_venda_hora_aplicat"] == pytest.approx(60.0, abs=0.01)
        # Base nova = 3h*60 (180) + 2u*15 (30) + 25km*0.60 (15) + tiquet (10) = 235.00
        assert v_data["proposta_prefactura"]["base_imposable"] == pytest.approx(235.00, abs=0.02)

        # 4. /wip-control ha de reflectir exactament els valors de l'OT validada (235.00 €)
        r_wip = await ac.get("/gestio/comptabilitat/wip-control", headers=ta["headers_boss"])
        assert r_wip.status_code == 200, r_wip.text
        wip_item = next(
            i for i in r_wip.json()["items"] if i["ordre_treball_id"] == str(ot.id)
        )
        assert float(wip_item["hores_imputades"]) == pytest.approx(3.0, abs=0.01)
        assert float(wip_item["preu_hora_aplicat"]) == pytest.approx(60.0, abs=0.01)
        assert float(wip_item["pvp_materials"]) == pytest.approx(30.0, abs=0.01)
        assert float(wip_item["valor_wip_pvp"]) == pytest.approx(235.00, abs=0.02)

        # 5. Passar a pre-facturació des de Fulla 360° -> ha d'importar els 235.00 € (284.35 € IVA incl.)
        r_pref = await ac.post(
            f"/gestio/feines/{ot.id}/passar-a-prefacturacio",
            json={"incloure_tiquets_camp": True},
            headers=ta["headers_boss"],
        )
        assert r_pref.status_code == 201, r_pref.text
        pref = r_pref.json()
        assert float(pref["base_imposable"]) == pytest.approx(235.00, abs=0.02)
        assert float(pref["liquid_exigible"]) == pytest.approx(284.35, abs=0.02)

        # 6. Verificar a /gestio/comptabilitat/factures/{id} els comptes PGC i metadades completes
        r_fac = await ac.get(
            f"/gestio/comptabilitat/factures/{pref['id']}", headers=ta["headers_boss"]
        )
        assert r_fac.status_code == 200, r_fac.text
        fac = r_fac.json()
        assert fac["referencia_client"] == ot.codi
        assert fac["num_serie_verifactu"].startswith("PRE-")
        assert float(fac["import_total_verifactu"]) == pytest.approx(284.35, abs=0.02)
        pgc_by_concepte = {lin["concepte"]: lin["compte_pgc"] for lin in fac["linies"]}
        assert any("Mà d'obra" in c and pgc == "705000" for c, pgc in pgc_by_concepte.items())
        assert any("Material" in c and pgc == "700000" for c, pgc in pgc_by_concepte.items())

        # 7. Descartar esborrany retorna una OT prèviament validada a VALIDADA_PER_FACTURAR (no COMPLERT)
        r_del = await ac.delete(
            f"/gestio/comptabilitat/prefactures/{pref['id']}", headers=ta["headers_boss"]
        )
        assert r_del.status_code == 200, r_del.text
        r_ot_after = await ac.get(f"/gestio/feines/{ot.id}", headers=ta["headers_boss"])
        assert r_ot_after.status_code == 200
        assert r_ot_after.json()["estat"] == "VALIDADA_PER_FACTURAR"

        # 8. RLS: Tenant B no pot veure WIP ni OT del Tenant A
        r_wip_b = await ac.get("/gestio/comptabilitat/wip-control", headers=tb["headers_boss"])
        assert r_wip_b.status_code == 200
        assert all(i["ordre_treball_id"] != str(ot.id) for i in r_wip_b.json()["items"])


@pytest.mark.asyncio
async def test_04_barema_zero_no_trepitja_tarifa_45_i_pressupost_ma_obra_sense_franja(
    setup_pref_complet: Dict[str, Any],
    admin_session,
):
    """Regressió:
    1. Si el barema de l'empresa és 0.00 € (sense configurar), una OT sense pressupost amb
       tarifa explícita de 45.00 €/h NO pot quedar a 0.00 €/h.
    2. Si el barema és 55.00 €/h i una OT nova té preu_venda_hora_aplicat=0.00 (defecte SQL),
       ha d'agafar 55.00 €/h del barema (no 0.00 €!).
    3. Si una OT vinculada a un Pressupost (amb MA_OBRA + MATERIAL) no té franja horària
       prevista ni hores imputades, la partida de MA_OBRA del pressupost NO pot desaparèixer.
    """
    ta = setup_pref_complet["a"]
    emp_id = ta["emp_id"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as ac:
        # Escenari A: Barema a 0.00 € i OT creada després amb 45.00 €/h (sense pressupost)
        r_bar0 = await ac.put(
            "/gestio/configuracio/barema",
            json={"preu_hora_standard_eur": 0.0},
            headers=ta["headers_boss"],
        )
        assert r_bar0.status_code == 200, r_bar0.text

        ot_45 = OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            client_id=ta["cli_id"],
            cap_de_colla_id=ta["op_id"],
            codi=f"OT-45B0-{emp_id.hex[:4].upper()}",
            titol="Servei amb tarifa 45 i barema 0",
            adreca="Finca Est",
            estat="COMPLERT",
            data_planificacio=date.today(),
            data_finalitzacio_camp=date.today(),
            hores_imputades_facturables=2.0,
            preu_venda_hora_aplicat=45.00,
        )
        admin_session.add(ot_45)
        await admin_session.commit()

        r_c45 = await ac.get(f"/gestio/feines/{ot_45.id}/conciliacio", headers=ta["headers_boss"])
        assert r_c45.status_code == 200, r_c45.text
        assert r_c45.json()["resum_comercial"]["preu_venda_hora_aplicat"] == pytest.approx(45.00, abs=0.01)
        assert r_c45.json()["proposta_prefactura"]["base_imposable"] == pytest.approx(90.00, abs=0.02)

        # Escenari B: Barema a 55.00 € i OT creada després amb preu_venda_hora_aplicat=0.00
        r_bar55 = await ac.put(
            "/gestio/configuracio/barema",
            json={"preu_hora_standard_eur": 55.0},
            headers=ta["headers_boss"],
        )
        assert r_bar55.status_code == 200, r_bar55.text

        ot_0 = OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            client_id=ta["cli_id"],
            cap_de_colla_id=ta["op_id"],
            codi=f"OT-0B55-{emp_id.hex[:4].upper()}",
            titol="Servei amb tarifa 0 i barema 55",
            adreca="Finca Est",
            estat="COMPLERT",
            data_planificacio=date.today(),
            data_finalitzacio_camp=date.today(),
            hores_imputades_facturables=2.0,
            preu_venda_hora_aplicat=0.00,
        )
        admin_session.add(ot_0)
        await admin_session.commit()

        r_c0 = await ac.get(f"/gestio/feines/{ot_0.id}/conciliacio", headers=ta["headers_boss"])
        assert r_c0.status_code == 200, r_c0.text
        assert r_c0.json()["resum_comercial"]["preu_venda_hora_aplicat"] == pytest.approx(55.00, abs=0.01)
        assert r_c0.json()["proposta_prefactura"]["base_imposable"] == pytest.approx(110.00, abs=0.02)

        # Escenari C: OT vinculada a Pressupost (MA_OBRA 4h*45€ + MATERIAL 30€) sense franja horària ni hores imputades
        pres = Pressupost(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            client_id=ta["cli_id"],
            numero=f"PRE-NF-{emp_id.hex[:4].upper()}",
            total=254.10,
            estat="APROVAT",
        )
        ot_nf = OrdreTreball(
            id=uuid.uuid4(),
            empresa_id=emp_id,
            client_id=ta["cli_id"],
            cap_de_colla_id=ta["op_id"],
            codi=f"OT-NF-{emp_id.hex[:4].upper()}",
            titol="Revisió quadre elèctric",
            adreca="Finca Est",
            estat="COMPLERT",
            data_planificacio=date.today(),
            data_finalitzacio_camp=date.today(),
            hora_inici_prevista=None,
            hora_fi_prevista=None,
            hores_imputades_facturables=0.0,
            preu_venda_hora_aplicat=45.00,
            import_pressupostat=254.10,
            import_pressupostat_net=210.00,
        )
        admin_session.add_all([pres, ot_nf])
        await admin_session.commit()

        await desar_detalls_pressupost_disc(
            admin_session,
            emp_id,
            pres,
            {
                "ordre_treball_id": str(ot_nf.id),
                "base_imposable": 210.00,
                "quota_iva": 44.10,
                "linies": [
                    {
                        "tipus_linia": "MA_OBRA",
                        "seccio": "Mà d'obra",
                        "concepte": "Mà d'obra electricista",
                        "quantitat": 4.0,
                        "preu_unitari": 45.00,
                        "descompte_pct": 0.0,
                        "tipus_iva": 21.0,
                        "subtotal": 180.00,
                    },
                    {
                        "tipus_linia": "MATERIAL",
                        "seccio": "Materials",
                        "concepte": "Magnetotèrmic 25A",
                        "quantitat": 1.0,
                        "preu_unitari": 30.00,
                        "descompte_pct": 0.0,
                        "tipus_iva": 21.0,
                        "subtotal": 30.00,
                    },
                ],
            },
        )

        r_cnf = await ac.get(f"/gestio/feines/{ot_nf.id}/conciliacio", headers=ta["headers_boss"])
        assert r_cnf.status_code == 200, r_cnf.text
        c_nf = r_cnf.json()
        prop_nf = c_nf["proposta_prefactura"]
        # Ha d'incloure la mà d'obra del pressupost (4h * 45€ = 180€) + material (30€) = 210€!
        # (Tot i que el barema estigui a 55€, el pressupost pactat era a 45 €/h!)
        mo_lines = [lin for lin in prop_nf["linies"] if lin["origen"] == "MA_OBRA"]
        assert len(mo_lines) == 1
        assert mo_lines[0]["quantitat"] == pytest.approx(4.0, abs=0.01)
        assert mo_lines[0]["preu_venda_unitari"] == pytest.approx(45.0, abs=0.01)
        assert prop_nf["base_imposable"] == pytest.approx(210.00, abs=0.02)
        assert prop_nf["liquid_exigible"] == pytest.approx(254.10, abs=0.02)


@pytest.mark.asyncio
async def test_05_actualitzacio_ot_prefacturada_sincronitza_materials_eines_vehicles_costos_i_resync(
    setup_pref_complet: Dict[str, Any],
    admin_session,
):
    """Regressió integral: eines_resum, tarifa diària vehicle, marge material i auto-sync OT -> Pre-factura esborrany.

    Verifica que:
    1. Les eines de `eines_resum` (amb cost_eur > 0), la `tarifa_diaria_eur` del vehicle i els materials
       sense preu_venda (calculats via preu_cost + marge_guanys) s'importen a la pre-factura.
    2. En modificar una OT ja PREFACTURADA (materials amb pick_in previ, nou material, km/vehicle, hores i tarifa)
       — fins i tot des del rol ENGINYER (RLS `economics_boss_only`) — la pre-factura esborrany s'actualitza
       automàticament amb tots els nous imports, compte PGC i `cost_unitari_historic`.
    3. L'endpoint `POST /gestio/comptabilitat/prefactures/{id}/sincronitzar-ot` funciona per a esborranys,
       respecta RLS multi-tenant i bloqueja (400) factures ja emeses a Veri*factu.
    """
    from app.models.models import (
        Article,
        EstocMagatzem,
        FullaPicking,
        LiniaPicking,
        OrdreTreball,
        Pressupost,
        Vehicle,
    )
    from app.services.pressupost_service import desar_detalls_pressupost_disc

    ta = setup_pref_complet["a"]
    tb = setup_pref_complet["b"]
    emp_id = ta["emp_id"]

    # Vehicle amb tarifa diària de 60 €/dia (sense km inicialment)
    veh_dia = Vehicle(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        matricula=f"99{emp_id.hex[:2].upper()}DIA",
        marca="Iveco",
        model="Daily Elevador",
        estat="OPERATIU",
        regim_adquisicio="LLOGUER",
        tarifa_diaria_eur=60.00,
        preu_km_exces_eur=0.0,
        carnet_necessari="B",
    )
    # Material 1: sense preu_venda (0.0), però amb preu_cost=20 € i marge_guanys=25% -> PVP = 25.00 €
    art_cost_marge = Article(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        referencia_inventari=f"MAT-CM-{emp_id.hex[:4].upper()}",
        nom="Cable Blindat Marge",
        preu_cost=20.00,
        pmp_actual=20.00,
        marge_guanys=25.00,
        preu_venda=0.00,
        unitat_mesura="UNITAT",
    )
    # Material 2: per afegir després quan l'OT ja estigui prefacturada (PVP = 50.00 €, cost = 30.00 €)
    art_extra = Article(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        referencia_inventari=f"MAT-EX-{emp_id.hex[:4].upper()}",
        nom="Interruptor Diferencial Extra",
        preu_cost=30.00,
        pmp_actual=30.00,
        preu_venda=50.00,
        unitat_mesura="UNITAT",
    )
    admin_session.add_all([veh_dia, art_cost_marge, art_extra])
    await admin_session.flush()

    admin_session.add_all(
        [
            EstocMagatzem(
                id=uuid.uuid4(),
                empresa_id=emp_id,
                magatzem_id=ta["mag_id"],
                article_id=art_cost_marge.id,
                quantitat_fisica=20.0,
                quantitat_virtual_reservada=1.0,
            ),
            EstocMagatzem(
                id=uuid.uuid4(),
                empresa_id=emp_id,
                magatzem_id=ta["mag_id"],
                article_id=art_extra.id,
                quantitat_fisica=20.0,
                quantitat_virtual_reservada=0.0,
            ),
        ]
    )

    ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=ta["cli_id"],
        cap_de_colla_id=ta["op_id"],
        vehicle_id=veh_dia.id,
        codi=f"OT-SYNC-{emp_id.hex[:4].upper()}",
        titol="Manteniment integral amb eines i vehicle",
        adreca="Polígon Industrial Nord 14",
        estat="COMPLERT",
        data_planificacio=date.today(),
        data_finalitzacio_camp=date.today(),
        hores_imputades_facturables=2.0,
        preu_venda_hora_aplicat=50.00,
        km_imputats=0,
    )
    admin_session.add(ot)
    await admin_session.flush()

    fp = FullaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        ordre_treball_id=ot.id,
        vehicle_id=veh_dia.id,
        estat_picking="COMPLERT",
    )
    admin_session.add(fp)
    await admin_session.flush()

    lp1 = LiniaPicking(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        picking_id=fp.id,
        article_id=art_cost_marge.id,
        magatzem_id=ta["mag_id"],
        quantitat_prevista=1.0,
        quantitat_carregada_pick_in=1.0,
        quantitat_retornada_pick_out=0.0,
        quantitat_mermada=0.0,
    )
    admin_session.add(lp1)

    pres = Pressupost(
        id=uuid.uuid4(),
        empresa_id=emp_id,
        client_id=ta["cli_id"],
        numero=f"PRE-EINA-{emp_id.hex[:4].upper()}",
        estat="APROVAT",
        total=255.00,
    )
    admin_session.add(pres)
    await admin_session.commit()

    await desar_detalls_pressupost_disc(
        admin_session,
        emp_id,
        pres,
        {
            "ordre_treball_id": str(ot.id),
            "base_imposable": 255.00,
            "quota_iva": 53.55,
            "eines_resum": [
                {
                    "id": str(uuid.uuid4()),
                    "nom": "Martell Perforador Hilti",
                    "model": "TE-70",
                    "quantitat": 2.0,
                    "unitat": "dia",
                    "cost_eur": 35.00,
                }
            ],
            "linies": [],
        },
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as ac:
        # 1. Validar OT i passar a pre-facturació
        r_val = await ac.put(
            f"/gestio/feines/{ot.id}/validar-conciliacio",
            json={"checklist_conciliacio": {"hores_revisades": True}},
            headers=ta["headers_boss"],
        )
        assert r_val.status_code == 200, r_val.text

        r_pref = await ac.post(
            f"/gestio/feines/{ot.id}/passar-a-prefacturacio",
            json={"incloure_tiquets_camp": True},
            headers=ta["headers_boss"],
        )
        assert r_pref.status_code == 201, r_pref.text
        pref_init = r_pref.json()
        pref_id = pref_init["id"]
        # Base inicial: Mà d'obra (2h * 50 = 100) + Material (1 * 25 = 25) + Eina (2 * 35 = 70) + Vehicle tarifa diària (60) = 255.00 €
        assert float(pref_init["base_imposable"]) == pytest.approx(255.00, abs=0.02)
        assert float(pref_init["liquid_exigible"]) == pytest.approx(308.55, abs=0.02)
        assert any("Martell Perforador" in lin["concepte"] for lin in pref_init["linies"])
        assert any("Tarifa diària" in lin["concepte"] for lin in pref_init["linies"])

        # 2. Ara editem l'OT ja PREFACTURADA des del rol ENGINYER (provant RLS + auto-sync!):
        #    - Augmentem quantitat de Material 1 d'1 -> 3 (tot i tenir pick_in=1!)
        #    - Afegim Material 2 (2 uts * 50 € = 100 €)
        #    - Canviem hores a 3.0h, tarifa a 65 €/h (195 €) i km_imputats a 80 km (80 * 0.45 = 36 €)
        r_get_ot = await ac.get(f"/gestio/feines/{ot.id}", headers=ta["headers_eng"])
        assert r_get_ot.status_code == 200, r_get_ot.text
        versio_actual = r_get_ot.json()["versio"]

        r_upd = await ac.put(
            f"/gestio/feines/{ot.id}",
            json={
                "versio": versio_actual,
                "hores_previstes": 3.0,
                "preu_venda_hora_aplicat": 65.00,
                "km_imputats": 80,
                "linies_picking": [
                    {
                        "article_id": str(art_cost_marge.id),
                        "quantitat_prevista": 3.0,
                        "magatzem_id": str(ta["mag_id"]),
                    },
                    {
                        "article_id": str(art_extra.id),
                        "quantitat_prevista": 2.0,
                        "magatzem_id": str(ta["mag_id"]),
                    },
                ],
            },
            headers=ta["headers_eng"],
        )
        assert r_upd.status_code == 200, r_upd.text

        # 3. Comprovem que la pre-factura esborrany s'ha actualitzat AUTOMÀTICAMENT!
        #    Nova base esperada:
        #    - Mà d'obra: 3h * 65 = 195.00 € (PGC 705000)
        #    - Material 1: 3 * 25 = 75.00 € (PGC 700000)
        #    - Material 2: 2 * 50 = 100.00 € (PGC 700000)
        #    - Eina pressupost: 2 * 35 = 70.00 € (PGC 705000)
        #    - Desplaçament vehicle: 80 km * 0.45 = 36.00 € (PGC 705000)
        #    Total base = 476.00 € -> IVA 21% = 99.96 € -> Líquid = 575.96 €
        r_facs = await ac.get("/gestio/comptabilitat/factures", headers=ta["headers_boss"])
        assert r_facs.status_code == 200, r_facs.text
        fac_sync = next((f for f in r_facs.json() if f["id"] == pref_id), None)
        assert fac_sync is not None
        assert float(fac_sync["base_imposable"]) == pytest.approx(476.00, abs=0.02)
        assert float(fac_sync["quota_iva"]) == pytest.approx(99.96, abs=0.02)
        assert float(fac_sync["liquid_exigible"]) == pytest.approx(575.96, abs=0.02)
        assert any("Interruptor Diferencial Extra" in lin["concepte"] for lin in fac_sync["linies"])
        assert any("Martell Perforador" in lin["concepte"] for lin in fac_sync["linies"])

        # 4. Re-sincronització manual via endpoint dedicat + RLS Tenant B
        r_resync = await ac.post(
            f"/gestio/comptabilitat/prefactures/{pref_id}/sincronitzar-ot",
            headers=ta["headers_boss"],
        )
        assert r_resync.status_code == 200, r_resync.text
        assert float(r_resync.json()["base_imposable"]) == pytest.approx(476.00, abs=0.02)

        r_resync_b = await ac.post(
            f"/gestio/comptabilitat/prefactures/{pref_id}/sincronitzar-ot",
            headers=tb["headers_boss"],
        )
        assert r_resync_b.status_code in (400, 404)

        # 5. Un cop emesa a Veri*factu, la pre-factura és immutable -> sincronitzar-ot retorna 400
        r_em = await ac.post(
            f"/gestio/comptabilitat/prefactures/{pref_id}/emetre",
            json={"serie": "F", "confirmacio_humana_hitl": True},
            headers=ta["headers_boss"],
        )
        assert r_em.status_code == 200, r_em.text

        r_resync_emesa = await ac.post(
            f"/gestio/comptabilitat/prefactures/{pref_id}/sincronitzar-ot",
            headers=ta["headers_boss"],
        )
        assert r_resync_emesa.status_code == 400

