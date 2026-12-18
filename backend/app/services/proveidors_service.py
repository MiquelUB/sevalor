"""Servei de domini per a Proveïdors, CAE, Comptabilitat de Compres, Devolucions i Sincronització Sobirana.

Font única de veritat compartida per:
- `backend/app/api/v1/gestio/proveidors.py` (llistat, Fitxa 360°, CAE, devolucions, notes)
- `backend/app/api/v1/gestio/magatzem.py` (consolidació d'albarans/factures OCR)
- `backend/app/services/sovereign_sync_service.py` (sincronització completa cap al disc dur sobirà)
- Handlers del Copilot IA local (`02_proveidors/fitxes/{id}.json`)
"""

from __future__ import annotations

import logging
import re
import uuid
from collections import defaultdict
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    AlbaraProveidor,
    Article,
    DevolucioProveidor,
    DocumentCAERC,
    FacturaProveidor,
    MovimentEstoc,
    NotaProveidor,
    Proveidor,
)
from app.services.sovereign_storage import SovereignStorageGateway

logger = logging.getLogger("sevalor.proveidors_service")

NIF_GENERICS = {"", "B00000000", "000000000", "PENDENT", "SENSE_NIF"}


def calcular_estat_cae_docs(
    docs: Sequence[DocumentCAERC],
    avui: Optional[date] = None,
) -> Tuple[str, Optional[int], str]:
    """Avalua l'estat CAE global d'un proveïdor considerant el document més recent de cada tipus.

    Evita falsos verds (RD 171/2004): si una Pòlissa RC està caducada i un certificat AEAT és vigent,
    preval l'estat més crític (`CADUCAT` > `CRITIC` <=5d > `URGENT` <=15d > `AVIS` <=30d > `EN_VIGOR`).
    """
    if not docs:
        return "SENSE_DOCUMENTS", None, "PENDENT"

    ref = avui or date.today()
    latest_by_type: Dict[str, DocumentCAERC] = {}
    for d in docs:
        tipus = (d.tipus_document or "GENERAL").strip().upper()
        prev = latest_by_type.get(tipus)
        if prev is None or d.data_caducitat > prev.data_caducitat:
            latest_by_type[tipus] = d

    min_dies: Optional[int] = None
    for d in latest_by_type.values():
        dies = (d.data_caducitat - ref).days
        if min_dies is None or dies < min_dies:
            min_dies = dies

    if min_dies is None:
        return "SENSE_DOCUMENTS", None, "PENDENT"
    if min_dies < 0:
        return "CADUCAT", min_dies, "BLOQUEJAT"
    if min_dies <= 5:
        return "CRITIC", min_dies, "CADUCITAT_IMMINENT"
    if min_dies <= 15:
        return "URGENT", min_dies, "CADUCITAT_PROPERA"
    if min_dies <= 30:
        return "AVIS", min_dies, "REVISAR"
    return "EN_VIGOR", min_dies, "OK"


def detectar_camps_incomplets(prov: Proveidor) -> List[str]:
    """Retorna la llista llegible de camps crítics que falten revisar/omplir en un proveïdor."""
    faltants: List[str] = []
    nif_net = (prov.nif or "").strip().upper()
    if nif_net in NIF_GENERICS or len(nif_net) < 8:
        faltants.append("NIF/CIF vàlid")
    rao_low = (prov.rao_social or "").strip().lower()
    if not rao_low or "revisar" in rao_low or rao_low == "proveïdor general":
        faltants.append("Raó social real")
    if not (prov.telefon or "").strip():
        faltants.append("Telèfon")
    if not (prov.email or "").strip():
        faltants.append("Email")
    if not (prov.adreca_fiscal or "").strip():
        faltants.append("Adreça fiscal")
    if not (prov.persona_contacte or "").strip():
        faltants.append("Persona de contacte")
    if not (prov.iban_xifrat_simetric or "").strip():
        faltants.append("IBAN")
    return faltants


def _albara_numeros_facturats(factures: Sequence[FacturaProveidor]) -> set[str]:
    """Extreu el conjunt de números d'albarà ja vinculats a alguna FacturaProveidor."""
    nums: set[str] = set()
    for f in factures:
        raw = (f.albara_numero or "").strip()
        if not raw:
            continue
        for token in re.split(r"[,;\s]+", raw):
            t = token.strip().upper()
            if t:
                nums.add(t)
    return nums


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _ultims_12_mesos_keys(avui: date) -> List[str]:
    keys: List[str] = []
    y, m = avui.year, avui.month
    for _ in range(12):
        keys.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    keys.reverse()
    return keys


def calcular_import_net_linies_albara(linies: Any) -> float:
    """Calcula l'import net total d'una llista de línies (MATERIAL i EINA) amb descompte aplicat."""
    if not isinstance(linies, list):
        return 0.0
    total = 0.0
    for lin in linies:
        if not isinstance(lin, dict):
            continue
        try:
            qty = float(lin.get("quantitat") or 0.0)
            raw_preu = lin.get("preu")
            if raw_preu is None:
                raw_preu = lin.get("preu_unitari")
            preu = float(raw_preu or 0.0)
            dte = float(lin.get("descompte_percent") or 0.0)
        except (TypeError, ValueError):
            continue
        if qty <= 0.0 or preu <= 0.0:
            continue
        dte_clamped = max(0.0, min(100.0, dte))
        total += (qty * preu) * (1.0 - (dte_clamped / 100.0))
    return round(total, 2)


async def estimar_imports_albarans(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    albarans: Sequence[AlbaraProveidor],
    *,
    json_albarans: Optional[List[Dict[str, Any]]] = None,
) -> Dict[uuid.UUID, float]:
    """Retorna l'import de cada albarà:
    1) Usa `AlbaraProveidor.import_total` si > 0.
    2) Si és 0 (p. ex. albarans històrics o amb línies 100% EINA), llegeix les línies del JSON
       del disc sobirà (`03_magatzem/albarans_compra/*.json`) incloent MATERIAL i EINA.
    3) Com a últim recurs, calcula via `MovimentEstoc * PMP`.
    """
    result: Dict[uuid.UUID, float] = {}
    sense_import: List[AlbaraProveidor] = []
    for a in albarans:
        imp = float(a.import_total or 0.0)
        if imp > 0.0:
            result[a.id] = round(imp, 2)
        else:
            result[a.id] = 0.0
            sense_import.append(a)

    if not sense_import:
        return result

    # 2. Recuperar imports reals des dels JSON del disc sobirà (inclou línies EINA i MATERIAL)
    docs_json = json_albarans
    if docs_json is None:
        try:
            docs_json = await SovereignStorageGateway.llegir_entitats_json(
                db, empresa_id, "albarans"
            )
        except Exception as exc:
            logger.debug(
                "No s'han pogut llegir els JSON d'albarans per estimar imports (%s): %s",
                empresa_id,
                exc,
            )
            docs_json = []

    by_id_json: Dict[str, Dict[str, Any]] = {}
    by_num_json: Dict[str, Dict[str, Any]] = {}
    for doc in docs_json or []:
        if not isinstance(doc, dict):
            continue
        doc_id = str(doc.get("id") or "").strip()
        if doc_id:
            by_id_json[doc_id] = doc
        doc_num = str(doc.get("numero_albara") or "").strip().upper()
        if doc_num:
            by_num_json[doc_num] = doc

    encara_sense_import: List[AlbaraProveidor] = []
    for a in sense_import:
        doc_match = by_id_json.get(str(a.id)) or by_num_json.get((a.numero_albara or "").strip().upper())
        imp_json = 0.0
        if doc_match:
            try:
                imp_doc = float(doc_match.get("import_total") or 0.0)
            except (TypeError, ValueError):
                imp_doc = 0.0
            imp_linies = calcular_import_net_linies_albara(doc_match.get("linies"))
            imp_json = round(imp_doc if imp_doc > 0.0 else imp_linies, 2)
        if imp_json > 0.0:
            result[a.id] = imp_json
        elif (a.numero_albara or "").strip():
            encara_sense_import.append(a)

    if not encara_sense_import:
        return result

    # 3. Fallback final via MovimentEstoc * PMP per albarans històrics sense JSON
    nums = list({a.numero_albara.strip() for a in encara_sense_import if a.numero_albara})
    if not nums:
        return result

    stmt = (
        select(
            MovimentEstoc.referencia_document,
            func.coalesce(
                func.sum(
                    MovimentEstoc.quantitat
                    * func.coalesce(
                        func.nullif(Article.preu_cost_ultim, 0),
                        func.nullif(Article.pmp_actual, 0),
                        Article.preu_cost,
                        0,
                    )
                ),
                0,
            ),
        )
        .join(Article, MovimentEstoc.article_id == Article.id)
        .where(
            MovimentEstoc.empresa_id == empresa_id,
            MovimentEstoc.tipus_moviment == "ENTRADA",
            MovimentEstoc.referencia_document.in_(nums),
        )
        .group_by(MovimentEstoc.referencia_document)
    )
    rows = (await db.execute(stmt)).all()
    by_ref = {str(ref).strip(): round(float(val or 0.0), 2) for ref, val in rows if ref}
    for a in encara_sense_import:
        ref = (a.numero_albara or "").strip()
        if ref in by_ref and by_ref[ref] > 0:
            result[a.id] = by_ref[ref]
    return result


def calcular_comptabilitat_proveidor(
    factures: Sequence[FacturaProveidor],
    albarans: Sequence[AlbaraProveidor],
    imports_albarans: Dict[uuid.UUID, float],
    devolucions: Sequence[DevolucioProveidor],
    avui: Optional[date] = None,
) -> Dict[str, Any]:
    """Calcula totes les mètriques comptables reals d'un proveïdor sense doble comptabilització.

    Despesa neta = Factures de proveïdor + Albarans consolidats encara no facturats - Devolucions abonades.
    """
    ref = avui or date.today()
    mes_actual = _month_key(ref)
    any_actual = ref.year
    albarans_ja_facturats = _albara_numeros_facturats(factures)

    mensual_facturat: Dict[str, float] = defaultdict(float)
    mensual_albarans_pend: Dict[str, float] = defaultdict(float)
    mensual_devolucions: Dict[str, float] = defaultdict(float)

    total_facturat = 0.0
    total_base_imposable = 0.0
    total_iva = 0.0
    total_pagat = 0.0
    pendent_pagament = 0.0
    factures_vencudes_count = 0
    factures_vencudes_eur = 0.0

    facturat_mes = 0.0
    facturat_any = 0.0

    for f in factures:
        tot = float(f.total or 0.0)
        base = float(f.base_imposable or 0.0)
        iva = float(f.quota_iva or 0.0)
        pagat = float(f.import_pagat or 0.0)
        if f.pagada or str(f.estat_pagament or "").upper() == "PAGADA":
            pagat = max(pagat, tot)
        pend = max(0.0, tot - pagat)

        total_facturat += tot
        total_base_imposable += base
        total_iva += iva
        total_pagat += pagat
        pendent_pagament += pend

        if pend > 0.01 and f.data_venciment and f.data_venciment < ref:
            factures_vencudes_count += 1
            factures_vencudes_eur += pend

        if f.data_factura:
            mk = _month_key(f.data_factura)
            mensual_facturat[mk] += tot
            if mk == mes_actual:
                facturat_mes += tot
            if f.data_factura.year == any_actual:
                facturat_any += tot

    # Albarans consolidats pendents de facturar (no duplicar amb FacturaProveidor)
    albarans_pend_total = 0.0
    albarans_pend_mes = 0.0
    albarans_pend_any = 0.0
    albarans_pend_count = 0

    for a in albarans:
        num_up = (a.numero_albara or "").strip().upper()
        if num_up and num_up in albarans_ja_facturats:
            continue
        if str(a.estat or "").upper() == "ANULAT":
            continue
        imp = float(imports_albarans.get(a.id, 0.0) or 0.0)
        albarans_pend_count += 1
        albarans_pend_total += imp
        if a.data_albara:
            mk = _month_key(a.data_albara)
            mensual_albarans_pend[mk] += imp
            if mk == mes_actual:
                albarans_pend_mes += imp
            if a.data_albara.year == any_actual:
                albarans_pend_any += imp

    # Devolucions a proveïdor
    devolucions_abonades_total = 0.0
    devolucions_abonades_mes = 0.0
    devolucions_abonades_any = 0.0
    devolucions_pendents_eur = 0.0
    devolucions_total_eur = 0.0

    for dev in devolucions:
        imp = float(dev.import_eur or 0.0)
        est = str(dev.estat or "").upper()
        if est == "REBUTJADA":
            continue
        devolucions_total_eur += imp
        if est == "ABONADA":
            devolucions_abonades_total += imp
            if dev.data_devolucio:
                mk = _month_key(dev.data_devolucio)
                mensual_devolucions[mk] += imp
                if mk == mes_actual:
                    devolucions_abonades_mes += imp
                if dev.data_devolucio.year == any_actual:
                    devolucions_abonades_any += imp
        elif est == "PENDENT_ABONAMENT":
            devolucions_pendents_eur += imp

    gasto_mensual = round(max(0.0, facturat_mes + albarans_pend_mes - devolucions_abonades_mes), 2)
    gasto_anual = round(max(0.0, facturat_any + albarans_pend_any - devolucions_abonades_any), 2)
    gasto_total = round(max(0.0, total_facturat + albarans_pend_total - devolucions_abonades_total), 2)

    evolucio_mensual = []
    for mk in _ultims_12_mesos_keys(ref):
        f_m = round(mensual_facturat.get(mk, 0.0), 2)
        a_m = round(mensual_albarans_pend.get(mk, 0.0), 2)
        d_m = round(mensual_devolucions.get(mk, 0.0), 2)
        evolucio_mensual.append(
            {
                "mes": mk,
                "facturat_eur": f_m,
                "albarans_pendents_eur": a_m,
                "devolucions_eur": d_m,
                "net_eur": round(max(0.0, f_m + a_m - d_m), 2),
            }
        )

    return {
        "mes_referencia": mes_actual,
        "any_referencia": any_actual,
        "gasto_mensual_eur": gasto_mensual,
        "gasto_anual_eur": gasto_anual,
        "gasto_total_eur": gasto_total,
        "total_facturat_eur": round(total_facturat, 2),
        "total_base_imposable_eur": round(total_base_imposable, 2),
        "total_iva_eur": round(total_iva, 2),
        "albarans_pendents_facturar_eur": round(albarans_pend_total, 2),
        "albarans_pendents_facturar_count": albarans_pend_count,
        "total_pagat_eur": round(total_pagat, 2),
        "pendent_pagament_eur": round(pendent_pagament, 2),
        "factures_vencudes_count": factures_vencudes_count,
        "factures_vencudes_eur": round(factures_vencudes_eur, 2),
        "total_devolucions_eur": round(devolucions_total_eur, 2),
        "devolucions_abonades_eur": round(devolucions_abonades_total, 2),
        "devolucions_pendents_eur": round(devolucions_pendents_eur, 2),
        "num_factures": len(factures),
        "num_albarans": len(albarans),
        "num_devolucions": len(devolucions),
        "evolucio_mensual": evolucio_mensual,
    }


async def construir_payload_sobirana_proveidor(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    prov: Proveidor,
    *,
    docs_cae: Optional[Sequence[DocumentCAERC]] = None,
    albarans: Optional[Sequence[AlbaraProveidor]] = None,
    factures: Optional[Sequence[FacturaProveidor]] = None,
    devolucions: Optional[Sequence[DevolucioProveidor]] = None,
    notes_hist: Optional[Sequence[NotaProveidor]] = None,
    articles: Optional[Sequence[Article]] = None,
) -> Dict[str, Any]:
    """Construeix el JSON complet de la Fitxa 360 del proveïdor per al disc sobirà i el Copilot IA.

    Mai desa l'IBAN complet en clar dins el JSON consultat pel LLM (només `iban_ofuscat` i `te_iban`).
    """
    if docs_cae is None:
        docs_cae = (
            await db.execute(
                select(DocumentCAERC)
                .where(DocumentCAERC.empresa_id == empresa_id, DocumentCAERC.proveidor_id == prov.id)
                .order_by(DocumentCAERC.data_caducitat.desc())
            )
        ).scalars().all()

    if albarans is None:
        albarans = (
            await db.execute(
                select(AlbaraProveidor)
                .where(AlbaraProveidor.empresa_id == empresa_id, AlbaraProveidor.proveidor_id == prov.id)
                .order_by(AlbaraProveidor.data_albara.desc(), AlbaraProveidor.created_at.desc())
            )
        ).scalars().all()

    if factures is None:
        try:
            factures = (
                await db.execute(
                    select(FacturaProveidor)
                    .where(
                        FacturaProveidor.empresa_id == empresa_id,
                        FacturaProveidor.proveidor_id == prov.id,
                    )
                    .order_by(FacturaProveidor.data_factura.desc())
                )
            ).scalars().all()
        except Exception:
            factures = []

    if devolucions is None:
        devolucions = (
            await db.execute(
                select(DevolucioProveidor)
                .where(
                    DevolucioProveidor.empresa_id == empresa_id,
                    DevolucioProveidor.proveidor_id == prov.id,
                )
                .order_by(DevolucioProveidor.data_devolucio.desc(), DevolucioProveidor.created_at.desc())
            )
        ).scalars().all()

    if notes_hist is None:
        notes_hist = (
            await db.execute(
                select(NotaProveidor)
                .where(NotaProveidor.empresa_id == empresa_id, NotaProveidor.proveidor_id == prov.id)
                .order_by(NotaProveidor.created_at.desc())
            )
        ).scalars().all()

    if articles is None:
        articles = (
            await db.execute(
                select(Article)
                .where(Article.empresa_id == empresa_id, Article.proveidor_id == prov.id)
                .order_by(Article.nom.asc())
                .limit(100)
            )
        ).scalars().all()

    avui = date.today()
    estat_cae, dies_restants_cae, alerta_cae = calcular_estat_cae_docs(docs_cae, avui)
    imports_alb = await estimar_imports_albarans(db, empresa_id, albarans)
    compt = calcular_comptabilitat_proveidor(factures, albarans, imports_alb, devolucions, avui)

    ultim_albara = None
    if albarans:
        ua = albarans[0]
        ultim_albara = {
            "id": str(ua.id),
            "numero_albara": ua.numero_albara,
            "data_albara": ua.data_albara.isoformat() if ua.data_albara else None,
            "estat": ua.estat,
            "import_total": imports_alb.get(ua.id, 0.0),
        }

    iban_ofuscat = f"****{prov.iban_xifrat_simetric[-4:]}" if prov.iban_xifrat_simetric else None

    return {
        "id": str(prov.id),
        "empresa_id": str(empresa_id),
        "codi": prov.codi,
        "rao_social": prov.rao_social,
        "nom_comercial": prov.nom_comercial,
        "nif": prov.nif,
        "telefon": prov.telefon,
        "telefon_secundari": prov.telefon_secundari,
        "email": prov.email,
        "adreca_fiscal": prov.adreca_fiscal,
        "codi_postal": prov.codi_postal,
        "poblacio": prov.poblacio,
        "provincia": prov.provincia,
        "web": prov.web,
        "persona_contacte": prov.persona_contacte,
        "dades_contacte": prov.dades_contacte,
        "especialitat": prov.especialitat,
        "condicions_pagament": prov.condicions_pagament,
        "dies_pagament": prov.dies_pagament,
        "descompte_general_percent": float(prov.descompte_general_percent or 0.0),
        "percentatge_retencio_garantia": float(prov.percentatge_retencio_garantia or 0.0),
        "es_recc": bool(prov.es_recc),
        "aplica_isp_defecte": bool(prov.aplica_isp_defecte),
        "te_iban": bool(prov.iban_xifrat_simetric),
        "iban_ofuscat": iban_ofuscat,
        "notes": prov.notes,
        "pendent_revisio": bool(prov.pendent_revisio),
        "origen_alta": prov.origen_alta or "MANUAL",
        "camps_incomplets": detectar_camps_incomplets(prov),
        "revisat_at": prov.revisat_at.isoformat() if prov.revisat_at else None,
        "revisat_per_nom": prov.revisat_per_nom,
        "actiu": bool(prov.actiu) if prov.actiu is not None else True,
        "estat_cae": estat_cae,
        "dies_restants_cae": dies_restants_cae,
        "alerta_cae": alerta_cae,
        "documents_cae": [
            {
                "id": str(d.id),
                "tipus_document": d.tipus_document,
                "data_caducitat": d.data_caducitat.isoformat(),
                "dies_restants": (d.data_caducitat - avui).days,
                "estat": "CADUCAT" if d.data_caducitat < avui else d.estat,
            }
            for d in docs_cae
        ],
        "ultim_albara": ultim_albara,
        "albarans": [
            {
                "id": str(a.id),
                "numero_albara": a.numero_albara,
                "data_albara": a.data_albara.isoformat() if a.data_albara else None,
                "estat": a.estat,
                "import_total": imports_alb.get(a.id, 0.0),
            }
            for a in albarans[:30]
        ],
        "factures": [
            {
                "id": str(f.id),
                "numero_factura": f.numero_factura,
                "data_factura": f.data_factura.isoformat() if f.data_factura else None,
                "data_venciment": f.data_venciment.isoformat() if f.data_venciment else None,
                "data_pagament_real": f.data_pagament_real.isoformat() if f.data_pagament_real else None,
                "base_imposable": float(f.base_imposable or 0.0),
                "quota_iva": float(f.quota_iva or 0.0),
                "total": float(f.total or 0.0),
                "import_pagat": float(f.import_pagat or 0.0),
                "pagada": bool(f.pagada or str(f.estat_pagament or "").upper() == "PAGADA"),
                "estat_pagament": str(f.estat_pagament or ("PAGADA" if f.pagada else "PENDENT")).upper(),
                "albara_numero": f.albara_numero,
            }
            for f in factures[:30]
        ],
        "devolucions": [
            {
                "id": str(dev.id),
                "numero_devolucio": dev.numero_devolucio,
                "data_devolucio": dev.data_devolucio.isoformat() if dev.data_devolucio else None,
                "descripcio": dev.descripcio,
                "quantitat": float(dev.quantitat or 0.0),
                "import_eur": float(dev.import_eur or 0.0),
                "motiu": dev.motiu,
                "estat": dev.estat,
                "numero_abonament": dev.numero_abonament,
                "notes": dev.notes,
            }
            for dev in devolucions[:30]
        ],
        "comentaris": [
            {
                "id": str(n.id),
                "tipus": n.tipus,
                "contingut": n.contingut,
                "autor_nom": n.autor_nom,
                "autor_rol": n.autor_rol,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notes_hist[:40]
        ],
        "articles_principals": [
            {
                "id": str(art.id),
                "referencia": art.referencia_inventari,
                "nom": art.nom,
                "unitat_mesura": art.unitat_mesura,
                "descompte_proveidor": float(art.descompte_proveidor or 0.0),
            }
            for art in articles[:40]
        ],
        "resum_economic": compt,
        "created_at": prov.created_at.isoformat() if prov.created_at else None,
        "updated_at": prov.updated_at.isoformat() if prov.updated_at else None,
    }


async def sincronitzar_fitxa_proveidor_disc(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    prov: Proveidor,
    *,
    rol: str = "BOSS",
) -> Optional[str]:
    """Desa el JSON 360 complet del proveïdor al disc sobirà (`02_proveidors/fitxes/{id}.json`).

    Reinjecta `set_tenant_context` perquè funcioni amb seguretat després de `db.commit()` en producció RLS.
    Si el rol és `ENGINYER` (sense accés RLS a `factures_proveidor`), preserva el `resum_economic` previ del disc
    sense elevar privilegis ni esborrar dades comptables.
    """
    try:
        from app.core.db import set_tenant_context

        rol_up = (rol or "BOSS").upper()
        await set_tenant_context(db, str(empresa_id), role=rol_up)

        dades = await construir_payload_sobirana_proveidor(db, empresa_id, prov)

        if rol_up not in ("BOSS", "SUPERADMIN", "SECRETARIA", "COMPTABILITAT"):
            try:
                existents = await SovereignStorageGateway.llegir_entitats_json(
                    db, empresa_id, "proveidors"
                )
                prev = next(
                    (
                        item
                        for item in existents
                        if isinstance(item, dict) and str(item.get("id")) == str(prov.id)
                    ),
                    None,
                )
                if prev and isinstance(prev.get("resum_economic"), dict):
                    dades["resum_economic"] = prev["resum_economic"]
            except Exception:
                pass

        ruta = await SovereignStorageGateway.desar_entitat_json(
            db=db,
            empresa_id=empresa_id,
            categoria="proveidors",
            item_id=str(prov.id),
            dades=dades,
        )
        if not str(ruta).startswith("transit://"):
            await SovereignStorageGateway.drenar_cua_transit_empresa(db, empresa_id)
        return str(ruta)
    except Exception as exc:
        logger.warning(
            "No s'ha pogut sincronitzar la fitxa 360 del proveïdor %s al disc sobirà: %s",
            prov.id,
            exc,
        )
        return None
