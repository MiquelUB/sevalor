"""Tests reals (Zero Mock) per a lectura i interpretació de factures pendents i auto-reparació de disc sobirà."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

import pytest

from app.models.models import (
    Client,
    Empresa,
    FacturaCapcalera,
    FacturaProveidor,
    Proveidor,
)
from app.services.copilot.disk_cache import request_disk_cache_scope
from app.services.copilot.handlers.auditoria_marge import SubagentAuditoriaMarge
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.sovereign_sync_service import _READ_REPAIR_LAST_TS
from tests.wss_test_helpers import live_empresa_wss_context


@pytest.mark.asyncio
async def test_copilot_reads_pending_invoices_prefactures_supplier_bills_and_repairs_stale_disk(
    admin_session, tmp_path: Path
) -> None:
    """Reprodueix el cas de producció 'factura pendent?': disc parcial/obsolet + lectura i interpretació real."""
    emp_id = uuid.uuid4()
    cli_id = uuid.uuid4()
    prov_id = uuid.uuid4()
    vtok = f"svlt_bill_{uuid.uuid4().hex[:12]}"

    f_pend_id = uuid.uuid4()
    f_cob_id = uuid.uuid4()
    f_pre_id = uuid.uuid4()
    f_prov_id = uuid.uuid4()

    admin_session.add(
        Empresa(
            id=emp_id,
            nom="SEVALORMANTE Billing SL",
            nif="B" + uuid.uuid4().hex[:8].upper(),
            subdomini="svm-bill-" + uuid.uuid4().hex[:6],
            vertical="SEVALOR",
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

    admin_session.add_all(
        [
            Client(
                id=cli_id,
                empresa_id=emp_id,
                codi="CLI-001",
                rao_social="Frigorífics del Vallès SL",
                nif="B12345678",
                telefon="600111222",
            ),
            Proveidor(
                id=prov_id,
                empresa_id=emp_id,
                codi="PRV-001",
                rao_social="Pecomark Refrigeració SA",
                nif="A87654321",
            ),
        ]
    )
    await admin_session.flush()

    admin_session.add_all(
        [
            FacturaCapcalera(
                id=f_pend_id,
                empresa_id=emp_id,
                exercici=2026,
                serie="F",
                numero_factura=1,
                num_serie_verifactu="F-2026-00001",
                client_id=cli_id,
                base_imposable=1000.0,
                quota_iva=210.0,
                import_total_verifactu=1210.0,
                liquid_exigible=1210.0,
                import_cobrat=0.0,
                data_emissio=date(2026, 11, 20),
                data_venciment=date(2026, 12, 20),
                estat_document="EMESA",
                estat_cobrament="PENDENT",
                estat_enviament="ACCEPTADA",
                hash_sha256="a" * 64,
            ),
            FacturaCapcalera(
                id=f_cob_id,
                empresa_id=emp_id,
                exercici=2026,
                serie="F",
                numero_factura=2,
                num_serie_verifactu="F-2026-00002",
                client_id=cli_id,
                base_imposable=413.22,
                quota_iva=86.78,
                import_total_verifactu=500.0,
                liquid_exigible=500.0,
                import_cobrat=500.0,
                data_emissio=date(2026, 11, 10),
                estat_document="EMESA",
                estat_cobrament="COBRADA",
                estat_enviament="ACCEPTADA",
                hash_sha256="b" * 64,
            ),
            FacturaCapcalera(
                id=f_pre_id,
                empresa_id=emp_id,
                exercici=2026,
                serie="PRE",
                numero_factura=1,
                num_serie_verifactu="PRE-2026-00001",
                client_id=cli_id,
                base_imposable=289.26,
                quota_iva=60.74,
                import_total_verifactu=350.0,
                liquid_exigible=350.0,
                import_cobrat=0.0,
                data_emissio=date(2026, 11, 28),
                estat_document="ESBORRANY_PREFACTURA",
                estat_cobrament="PENDENT",
                estat_enviament="PENDENT",
                hash_sha256="c" * 64,
            ),
            FacturaProveidor(
                id=f_prov_id,
                empresa_id=emp_id,
                proveidor_id=prov_id,
                numero_factura="PEC-9981",
                data_factura=date(2026, 11, 18),
                data_venciment=date(2026, 12, 18),
                base_imposable=694.21,
                quota_iva=145.79,
                total=840.0,
                estat="VALIDADA",
                estat_pagament="PENDENT",
                pagada=False,
            ),
        ]
    )
    await admin_session.flush()

    disk_a = tmp_path / "bill_disk_a"
    disk_b = tmp_path / "bill_disk_b"

    # Netejar cooldown de reparació per aquesta empresa
    for k in [k for k in list(_READ_REPAIR_LAST_TS.keys()) if k[0] == str(emp_id)]:
        _READ_REPAIR_LAST_TS.pop(k, None)

    async with live_empresa_wss_context(
        emp_id, vault_token=vtok, disk_a=disk_a, disk_b=disk_b
    ):
        # Simular estat REAL que provocava el bug: al disc només hi ha 1 fitxa vella sense `estat_cobrament`
        await SovereignStorageGateway.desar_entitat_json(
            db=admin_session,
            empresa_id=emp_id,
            categoria="factures_pdf",
            item_id="FACTURA_F_00001",
            dades={
                "serie": "F",
                "numero_factura": 1,
                "base_imposable": 1000.0,
                "liquid_exigible": 1210.0,
            },
        )

        handler = SubagentAuditoriaMarge()
        with request_disk_cache_scope():
            res = await handler.execute_tool(
                "get_unbilled_money",
                {},
                admin_session,
                emp_id,
                caller_role="BOSS",
            )

        assert res["trobat"] is True
        # 1. Deduplicada i llegida del disc sobirà reparat: exactament 1 factura pendent de cobrar (1210€)
        assert len(res["factures_pendents_cobrament"]) == 1
        f_pend = res["factures_pendents_cobrament"][0]
        assert f_pend["numero"] == "F-2026-00001"
        assert f_pend["client"] == "Frigorífics del Vallès SL"
        assert f_pend["pendent"] == pytest.approx(1210.0)
        assert res["total_pendent_cobrament"] == pytest.approx(1210.0)

        # 2. Prefactura pendent d'emetre detectada (350€)
        assert len(res["prefactures_pendents_emetre"]) == 1
        assert res["total_prefactures_pendents"] == pytest.approx(350.0)

        # 3. Factura de proveïdor pendent de pagament detectada (840€)
        assert len(res["factures_proveidors_pendents_pagament"]) == 1
        assert res["factures_proveidors_pendents_pagament"][0]["proveidor"] == "Pecomark Refrigeració SA"
        assert res["total_proveidors_pendent_pagament"] == pytest.approx(840.0)

        # 4. Missatge clar i sense el fals '0.00€'
        assert "1210.00€" in res["missatge"]
        assert "350.00€" in res["missatge"]
        assert "840.00€" in res["missatge"]
        assert "material consumit a PVP de 0.00€" not in res["missatge"]

        # 5. Verificació física que els fitxers JSON canònics s'han escrit al disc sobirà
        assert (disk_a / "04_factures" / "emeses_verifactu_pdf" / f"{f_pend_id}.json").is_file()
        assert (disk_a / "04_factures" / "factures_proveidors" / f"{f_prov_id}.json").is_file()
