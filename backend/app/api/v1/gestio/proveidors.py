import logging
import mimetypes
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

import filetype
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context, set_tenant_context
from app.core.security import get_current_user_claims, require_roles
from app.models.models import (
    AlbaraProveidor,
    Article,
    DevolucioProveidor,
    DocumentCAERC,
    EstocMagatzem,
    FacturaProveidor,
    Magatzem,
    MovimentEstoc,
    NotaProveidor,
    Proveidor,
    RegistreEsdevenimentsSIF,
)
from app.schemas.comptabilitat import (
    FacturaProveidorPagamentRequestDTO,
    FacturaProveidorResponseDTO,
)
from app.services.codis_service import generar_seguent_codi
from app.services.economic_suite_service import EconomicSuiteService
from app.services.pressupost_service import parsejar_adreca_fiscal
from app.services.proveidors_service import (
    calcular_comptabilitat_proveidor,
    calcular_estat_cae_docs,
    calcular_import_net_linies_albara,
    detectar_camps_incomplets,
    estimar_imports_albarans,
    sincronitzar_fitxa_proveidor_disc,
)
from app.services.sovereign_storage import SovereignStorageGateway

logger = logging.getLogger("sevalor.proveidors")

router = APIRouter(
    prefix="/gestio/proveidors",
    tags=["Gestió Proveïdors"],
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"]))],
)

MOTIUS_DEVOLUCIO_VALIDS = {"DEFECTUOS", "ERROR_COMANDA", "SOBRANT_OBRA", "GARANTIA", "ALTRE"}
ESTATS_DEVOLUCIO_VALIDS = {"PENDENT_ABONAMENT", "ABONADA", "SUBSTITUIDA", "REBUTJADA"}
TIPUS_NOTES_VALIDS = {"GENERAL", "INCIDENCIA", "COMERCIAL", "COMPTABILITAT", "CAE"}


def _resolve_emp_uuid(request: Request, claims: Optional[dict[str, Any]] = None) -> uuid.UUID:
    raw = (
        getattr(request.state, "empresa_id", None)
        or (claims.get("empresa_id") if claims else None)
        or request.headers.get("X-Empresa-ID")
    )
    if not raw or str(raw) in ("undefined", "null", "None"):
        raise HTTPException(status_code=401, detail="No identificat")
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Identificador d'empresa invàlid") from exc


def _resolve_actor_name(claims: Optional[dict[str, Any]]) -> str:
    if not claims:
        return "Usuari Gestió"
    return str(
        claims.get("nom")
        or claims.get("name")
        or claims.get("email")
        or claims.get("rol")
        or "Usuari Gestió"
    )[:150]


class ProveidorCreate(BaseModel):
    codi: Optional[str] = Field(None, max_length=20)
    rao_social: str = Field(..., min_length=1, max_length=200)
    nom_comercial: Optional[str] = Field(None, max_length=200)
    nif: str = Field(..., min_length=1, max_length=20)
    telefon: Optional[str] = Field(None, max_length=30)
    telefon_secundari: Optional[str] = Field(None, max_length=30)
    email: Optional[str] = Field(None, max_length=200)
    adreca_fiscal: Optional[str] = Field(None, max_length=500)
    codi_postal: Optional[str] = Field(None, max_length=15)
    poblacio: Optional[str] = Field(None, max_length=100)
    provincia: Optional[str] = Field(None, max_length=100)
    web: Optional[str] = Field(None, max_length=255)
    persona_contacte: Optional[str] = Field(None, max_length=150)
    dades_contacte: Optional[str] = Field(None, max_length=2000)
    especialitat: str = Field("MATERIALS", max_length=50)
    condicions_pagament: Optional[str] = Field(None, max_length=100)
    dies_pagament: Optional[int] = Field(30, ge=0, le=365)
    descompte_general_percent: float = Field(0.0, ge=0.0, le=100.0)
    percentatge_retencio_garantia: float = Field(0.0, ge=0.0, le=100.0)
    iban: Optional[str] = Field(None, max_length=34)
    es_recc: bool = False
    aplica_isp_defecte: bool = False
    notes: Optional[str] = Field(None, max_length=4000)
    actiu: Optional[bool] = True
    marcar_revisat: Optional[bool] = False


class ProveidorResponse(BaseModel):
    id: uuid.UUID
    codi: str
    rao_social: str
    nom_comercial: Optional[str] = None
    nif: str
    telefon: Optional[str] = None
    telefon_secundari: Optional[str] = None
    email: Optional[str] = None
    adreca_fiscal: Optional[str] = None
    codi_postal: Optional[str] = None
    poblacio: Optional[str] = None
    provincia: Optional[str] = None
    web: Optional[str] = None
    persona_contacte: Optional[str] = None
    dades_contacte: Optional[str] = None
    especialitat: str = "MATERIALS"
    condicions_pagament: Optional[str] = None
    dies_pagament: Optional[int] = None
    descompte_general_percent: Optional[float] = None
    percentatge_retencio_garantia: Optional[float] = None
    iban: Optional[str] = None
    iban_ofuscat: Optional[str] = None
    iban_visible: Optional[str] = None
    actiu: bool = True
    es_recc: bool = False
    aplica_isp_defecte: bool = False
    notes: Optional[str] = None
    pendent_revisio: bool = False
    origen_alta: str = "MANUAL"
    camps_incomplets: List[str] = Field(default_factory=list)
    revisat_at: Optional[str] = None
    revisat_per_nom: Optional[str] = None
    estat_cae: str = "SENSE_DOCUMENTS"
    dies_restants_cae: Optional[int] = None
    alerta_cae: str = "PENDENT"
    bloqueig_bec: bool = False
    detall_antifrau: Optional[Dict[str, Any]] = None
    volum_compres_eur: Optional[float] = None
    gasto_mensual_eur: Optional[float] = None
    gasto_anual_eur: Optional[float] = None
    gasto_total_eur: Optional[float] = None
    total_facturat_eur: Optional[float] = None
    total_pagat_eur: Optional[float] = None
    albarans_pendents_facturar_eur: Optional[float] = None
    pendent_pagament_eur: Optional[float] = None
    total_devolucions_eur: Optional[float] = None
    retencio_salvaguarda_percent: Optional[float] = None
    ultim_albara_num: Optional[str] = None
    ultim_albara_data: Optional[str] = None
    ultim_albara_estat: Optional[str] = None
    num_albarans: int = 0
    num_factures: int = 0
    num_devolucions: int = 0
    num_notes: int = 0
    pot_eliminar: bool = False


class ValidarRevisioRequest(BaseModel):
    rao_social: Optional[str] = Field(None, max_length=200)
    nom_comercial: Optional[str] = Field(None, max_length=200)
    nif: Optional[str] = Field(None, max_length=20)
    telefon: Optional[str] = Field(None, max_length=30)
    telefon_secundari: Optional[str] = Field(None, max_length=30)
    email: Optional[str] = Field(None, max_length=200)
    adreca_fiscal: Optional[str] = Field(None, max_length=500)
    codi_postal: Optional[str] = Field(None, max_length=15)
    poblacio: Optional[str] = Field(None, max_length=100)
    provincia: Optional[str] = Field(None, max_length=100)
    web: Optional[str] = Field(None, max_length=255)
    persona_contacte: Optional[str] = Field(None, max_length=150)
    dades_contacte: Optional[str] = Field(None, max_length=2000)
    especialitat: Optional[str] = Field(None, max_length=50)
    condicions_pagament: Optional[str] = Field(None, max_length=100)
    dies_pagament: Optional[int] = Field(None, ge=0, le=365)
    descompte_general_percent: Optional[float] = Field(None, ge=0.0, le=100.0)
    percentatge_retencio_garantia: Optional[float] = Field(None, ge=0.0, le=100.0)
    es_recc: Optional[bool] = None
    aplica_isp_defecte: Optional[bool] = None
    iban: Optional[str] = Field(None, max_length=34)
    notes: Optional[str] = Field(None, max_length=4000)
    fusionar_amb_proveidor_id: Optional[uuid.UUID] = None


class CanviIBANRequest(BaseModel):
    nou_iban: str = Field(..., min_length=15, max_length=34)


class BecSolicitudRequest(BaseModel):
    proveidor_id: uuid.UUID
    nou_iban: str = Field(..., min_length=15, max_length=34)
    origen_deteccio: str = Field("VERIFICACIO_FACTURA", max_length=60)


class BecAutoritzarRequest(BaseModel):
    proveidor_id: uuid.UUID
    verificacio_telefonica_feta: bool = Field(...)
    persona_contactada: str = Field(..., min_length=2, max_length=200)
    observacions: Optional[str] = Field(None, max_length=500)


class ProveidorIBANResponse(BaseModel):
    id: uuid.UUID
    rao_social: str
    iban_xifrat_simetric: Optional[str]


class DevolucioCreateRequest(BaseModel):
    albara_id: Optional[uuid.UUID] = None
    article_id: Optional[uuid.UUID] = None
    data_devolucio: Optional[date] = None
    descripcio: str = Field(..., min_length=2, max_length=300)
    quantitat: float = Field(1.0, gt=0.0)
    import_eur: float = Field(0.0, ge=0.0)
    motiu: str = Field("DEFECTUOS", max_length=50)
    estat: str = Field("PENDENT_ABONAMENT", max_length=30)
    numero_abonament: Optional[str] = Field(None, max_length=100)
    descomptar_estoc: bool = False
    notes: Optional[str] = Field(None, max_length=2000)


class DevolucioUpdateRequest(BaseModel):
    estat: Optional[str] = Field(None, max_length=30)
    numero_abonament: Optional[str] = Field(None, max_length=100)
    import_eur: Optional[float] = Field(None, ge=0.0)
    motiu: Optional[str] = Field(None, max_length=50)
    notes: Optional[str] = Field(None, max_length=2000)


class NotaCreateRequest(BaseModel):
    tipus: str = Field("GENERAL", max_length=30)
    contingut: str = Field(..., min_length=1, max_length=4000)


def _normalitzar_iban_valid(iban_raw: Optional[str]) -> Optional[str]:
    if not iban_raw:
        return None
    net = iban_raw.upper().replace(" ", "").replace("-", "").strip()
    if not net:
        return None
    if len(net) < 15 or len(net) > 34 or not net.isalnum():
        raise HTTPException(status_code=422, detail="Format d'IBAN invàlid")
    return net


def _serialitzar_proveidor_item(
    p: Proveidor,
    *,
    is_enginyer: bool,
    estat_cae: str = "SENSE_DOCUMENTS",
    dies_restants_cae: Optional[int] = None,
    alerta_cae: str = "PENDENT",
    detall_bec: Optional[Dict[str, Any]] = None,
    compt: Optional[Dict[str, Any]] = None,
    ultim_albara: Optional[AlbaraProveidor] = None,
    num_albarans: int = 0,
    num_factures: int = 0,
    num_devolucions: int = 0,
    num_notes: int = 0,
) -> Dict[str, Any]:
    iban_ocult = f"****{p.iban_xifrat_simetric[-4:]}" if p.iban_xifrat_simetric else None
    parsed_adr = parsejar_adreca_fiscal(
        p.adreca_fiscal, p.codi_postal, p.poblacio, p.provincia
    )

    retencio_cfg = float(p.percentatge_retencio_garantia or 0.0)
    if retencio_cfg <= 0.0 and p.especialitat == "SUBCONTRACTA":
        retencio_eff = 60.0
    else:
        retencio_eff = retencio_cfg

    gasto_mensual = None if is_enginyer else (compt.get("gasto_mensual_eur", 0.0) if compt else 0.0)
    gasto_anual = None if is_enginyer else (compt.get("gasto_anual_eur", 0.0) if compt else 0.0)
    gasto_total = None if is_enginyer else (compt.get("gasto_total_eur", 0.0) if compt else 0.0)
    total_facturat = None if is_enginyer else (compt.get("total_facturat_eur", 0.0) if compt else 0.0)
    total_pagat = None if is_enginyer else (compt.get("total_pagat_eur", 0.0) if compt else 0.0)
    albarans_pend_eur = (
        None if is_enginyer else (compt.get("albarans_pendents_facturar_eur", 0.0) if compt else 0.0)
    )
    pendent_pag = None if is_enginyer else (compt.get("pendent_pagament_eur", 0.0) if compt else 0.0)
    tot_dev = None if is_enginyer else (compt.get("total_devolucions_eur", 0.0) if compt else 0.0)

    return {
        "id": p.id,
        "codi": p.codi,
        "rao_social": p.rao_social,
        "nom_comercial": p.nom_comercial,
        "nif": p.nif,
        "telefon": p.telefon,
        "telefon_secundari": p.telefon_secundari,
        "email": p.email,
        "adreca_fiscal": p.adreca_fiscal,
        "codi_postal": p.codi_postal or parsed_adr["codi_postal"],
        "poblacio": p.poblacio or parsed_adr["poblacio"],
        "provincia": p.provincia or parsed_adr["provincia"],
        "web": p.web,
        "persona_contacte": p.persona_contacte,
        "dades_contacte": p.dades_contacte,
        "especialitat": p.especialitat,
        "condicions_pagament": None if is_enginyer else p.condicions_pagament,
        "dies_pagament": None if is_enginyer else p.dies_pagament,
        "descompte_general_percent": None if is_enginyer else float(p.descompte_general_percent or 0.0),
        "percentatge_retencio_garantia": None if is_enginyer else retencio_cfg,
        "iban": None,  # mai exposem l'IBAN complet al llistat
        "iban_ofuscat": None if is_enginyer else iban_ocult,
        "iban_visible": "**** (Restringit)" if is_enginyer else (iban_ocult or "Sense IBAN"),
        "actiu": bool(p.actiu) if p.actiu is not None else True,
        "es_recc": bool(p.es_recc),
        "aplica_isp_defecte": bool(p.aplica_isp_defecte),
        "notes": p.notes,
        "pendent_revisio": bool(p.pendent_revisio),
        "origen_alta": p.origen_alta or "MANUAL",
        "camps_incomplets": detectar_camps_incomplets(p),
        "revisat_at": p.revisat_at.isoformat() if p.revisat_at else None,
        "revisat_per_nom": p.revisat_per_nom,
        "estat_cae": estat_cae,
        "dies_restants_cae": dies_restants_cae,
        "alerta_cae": alerta_cae,
        "bloqueig_bec": False if is_enginyer else (detall_bec is not None),
        "detall_antifrau": None if is_enginyer else detall_bec,
        "volum_compres_eur": gasto_total,
        "gasto_mensual_eur": gasto_mensual,
        "gasto_anual_eur": gasto_anual,
        "gasto_total_eur": gasto_total,
        "total_facturat_eur": total_facturat,
        "total_pagat_eur": total_pagat,
        "albarans_pendents_facturar_eur": albarans_pend_eur,
        "pendent_pagament_eur": pendent_pag,
        "total_devolucions_eur": tot_dev,
        "retencio_salvaguarda_percent": None if is_enginyer else retencio_eff,
        "ultim_albara_num": ultim_albara.numero_albara if ultim_albara else None,
        "ultim_albara_data": (
            ultim_albara.data_albara.isoformat()
            if ultim_albara and ultim_albara.data_albara
            else None
        ),
        "ultim_albara_estat": ultim_albara.estat if ultim_albara else None,
        "num_albarans": num_albarans,
        "num_factures": 0 if is_enginyer else num_factures,
        "num_devolucions": num_devolucions,
        "num_notes": num_notes,
        "pot_eliminar": (not is_enginyer) and (num_factures == 0),
    }


async def _llegir_bec_map(
    db: AsyncSession,
    emp_uuid: uuid.UUID,
) -> Dict[uuid.UUID, Dict[str, Any]]:
    bec_map: Dict[uuid.UUID, Dict[str, Any]] = {}
    try:
        entitats_prov = await SovereignStorageGateway.llegir_entitats_json(
            db, emp_uuid, "proveidors"
        )
    except Exception:
        return bec_map

    for item in entitats_prov:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if not item_id.startswith("bec_pend_"):
            continue
        if item.get("estat") != "BLOQUEIG_ANTIFRAU_IBAN":
            continue
        pid_str = str(item.get("proveidor_id") or "")
        try:
            pid_uuid = uuid.UUID(pid_str)
        except ValueError:
            continue
        bec_map[pid_uuid] = {
            "estat": "BLOQUEIG_ANTIFRAU_IBAN",
            "iban_vell": item.get("iban_vell") or "Sense IBAN previ",
            "iban_nou": item.get("iban_nou"),
            "origen": item.get("origen") or "VERIFICACIO_MANUAL",
            "data_deteccio": item.get("data_deteccio"),
        }
    return bec_map


@router.get("", response_model=List[ProveidorResponse])
async def llistar_proveidors(
    request: Request,
    q: Optional[str] = None,
    especialitat: Optional[str] = None,
    pendent_revisio: Optional[bool] = None,
    limit: int = 100,
    offset: int = 0,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[Dict[str, Any]]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    stmt = select(Proveidor).where(Proveidor.empresa_id == emp_uuid)

    if q:
        search_term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Proveidor.codi.ilike(search_term),
                Proveidor.rao_social.ilike(search_term),
                Proveidor.nom_comercial.ilike(search_term),
                Proveidor.nif.ilike(search_term),
                Proveidor.poblacio.ilike(search_term),
                Proveidor.persona_contacte.ilike(search_term),
            )
        )
    if especialitat and especialitat.upper() != "TOTS":
        stmt = stmt.where(Proveidor.especialitat == especialitat.upper())
    if pendent_revisio is not None:
        stmt = stmt.where(Proveidor.pendent_revisio.is_(pendent_revisio))

    stmt = (
        stmt.limit(limit)
        .offset(offset)
        .order_by(Proveidor.pendent_revisio.desc(), Proveidor.created_at.desc())
    )

    proveidors = (await db.execute(stmt)).scalars().all()
    prov_ids = [p.id for p in proveidors]

    cae_by_prov: Dict[uuid.UUID, List[DocumentCAERC]] = defaultdict(list)
    albarans_by_prov: Dict[uuid.UUID, List[AlbaraProveidor]] = defaultdict(list)
    factures_by_prov: Dict[uuid.UUID, List[FacturaProveidor]] = defaultdict(list)
    devolucions_by_prov: Dict[uuid.UUID, List[DevolucioProveidor]] = defaultdict(list)
    notes_count_by_prov: Dict[uuid.UUID, int] = defaultdict(int)
    bec_map: Dict[uuid.UUID, Dict[str, Any]] = {}
    imports_alb: Dict[uuid.UUID, float] = {}

    if prov_ids:
        res_docs = await db.execute(
            select(DocumentCAERC)
            .where(
                DocumentCAERC.empresa_id == emp_uuid,
                DocumentCAERC.proveidor_id.in_(prov_ids),
            )
            .order_by(DocumentCAERC.data_caducitat.desc())
        )
        for doc in res_docs.scalars().all():
            cae_by_prov[doc.proveidor_id].append(doc)

        res_alb = await db.execute(
            select(AlbaraProveidor)
            .where(
                AlbaraProveidor.empresa_id == emp_uuid,
                AlbaraProveidor.proveidor_id.in_(prov_ids),
            )
            .order_by(AlbaraProveidor.data_albara.desc(), AlbaraProveidor.created_at.desc())
        )
        tots_albarans = res_alb.scalars().all()
        for alb in tots_albarans:
            albarans_by_prov[alb.proveidor_id].append(alb)

        res_dev = await db.execute(
            select(DevolucioProveidor)
            .where(
                DevolucioProveidor.empresa_id == emp_uuid,
                DevolucioProveidor.proveidor_id.in_(prov_ids),
            )
            .order_by(DevolucioProveidor.data_devolucio.desc())
        )
        for dev in res_dev.scalars().all():
            devolucions_by_prov[dev.proveidor_id].append(dev)

        stmt_notes = (
            select(NotaProveidor.proveidor_id, func.count(NotaProveidor.id))
            .where(
                NotaProveidor.empresa_id == emp_uuid,
                NotaProveidor.proveidor_id.in_(prov_ids),
            )
            .group_by(NotaProveidor.proveidor_id)
        )
        if is_enginyer:
            stmt_notes = stmt_notes.where(NotaProveidor.tipus != "COMPTABILITAT")
        for pid, cnt in (await db.execute(stmt_notes)).all():
            notes_count_by_prov[pid] = int(cnt or 0)

        if not is_enginyer:
            imports_alb = await estimar_imports_albarans(db, emp_uuid, tots_albarans)
            res_fac = await db.execute(
                select(FacturaProveidor)
                .where(
                    FacturaProveidor.empresa_id == emp_uuid,
                    FacturaProveidor.proveidor_id.in_(prov_ids),
                )
                .order_by(FacturaProveidor.data_factura.desc())
            )
            for fac in res_fac.scalars().all():
                factures_by_prov[fac.proveidor_id].append(fac)

            bec_map = await _llegir_bec_map(db, emp_uuid)

    avui = date.today()
    resultat = []
    for p in proveidors:
        estat_cae, dies_restants, alerta_cae = calcular_estat_cae_docs(cae_by_prov.get(p.id, []), avui)
        albs_p = albarans_by_prov.get(p.id, [])
        facs_p = factures_by_prov.get(p.id, [])
        devs_p = devolucions_by_prov.get(p.id, [])
        compt = (
            None
            if is_enginyer
            else calcular_comptabilitat_proveidor(facs_p, albs_p, imports_alb, devs_p, avui)
        )
        resultat.append(
            _serialitzar_proveidor_item(
                p,
                is_enginyer=is_enginyer,
                estat_cae=estat_cae,
                dies_restants_cae=dies_restants,
                alerta_cae=alerta_cae,
                detall_bec=bec_map.get(p.id),
                compt=compt,
                ultim_albara=albs_p[0] if albs_p else None,
                num_albarans=len(albs_p),
                num_factures=len(facs_p),
                num_devolucions=len(devs_p),
                num_notes=notes_count_by_prov.get(p.id, 0),
            )
        )
    return resultat


@router.get("/subcontractes-alternatives")
async def llistar_subcontractes_alternatives(
    request: Request,
    exclou_id: Optional[uuid.UUID] = None,
    especialitat: str = "SUBCONTRACTA",
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[Dict[str, Any]]:
    """Retorna subcontractes homologades actives amb CAE en vigor i sense bloqueig BEC (Spec 003 RF-14)."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    stmt = select(Proveidor).where(
        Proveidor.empresa_id == emp_uuid,
        Proveidor.actiu.is_(True),
        Proveidor.especialitat == especialitat.upper(),
    )
    if exclou_id:
        stmt = stmt.where(Proveidor.id != exclou_id)

    provs = (await db.execute(stmt)).scalars().all()
    if not provs:
        return []

    prov_ids = [p.id for p in provs]
    docs_by_prov: Dict[uuid.UUID, List[DocumentCAERC]] = defaultdict(list)
    res_docs = await db.execute(
        select(DocumentCAERC).where(
            DocumentCAERC.empresa_id == emp_uuid,
            DocumentCAERC.proveidor_id.in_(prov_ids),
        )
    )
    for d in res_docs.scalars().all():
        docs_by_prov[d.proveidor_id].append(d)

    bec_map = await _llegir_bec_map(db, emp_uuid)
    avui = date.today()
    alternatives = []
    for p in provs:
        if p.id in bec_map:
            continue
        estat_cae, dies_restants, _ = calcular_estat_cae_docs(docs_by_prov.get(p.id, []), avui)
        if estat_cae == "EN_VIGOR":
            alternatives.append(
                {
                    "id": str(p.id),
                    "codi": p.codi,
                    "rao_social": p.rao_social,
                    "nom_comercial": p.nom_comercial,
                    "telefon": p.telefon,
                    "email": p.email,
                    "persona_contacte": p.persona_contacte,
                    "poblacio": p.poblacio,
                    "estat_cae": estat_cae,
                    "dies_restants_cae": dies_restants,
                }
            )
    alternatives.sort(key=lambda x: -(int(x["dies_restants_cae"]) if isinstance(x["dies_restants_cae"], int) else 0))
    return alternatives


@router.get("/{proveidor_id}/fitxa-360")
async def obtenir_fitxa_360_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Fitxa 360° completa del proveïdor: dades, comptabilitat, albarans, factures, devolucions, CAE, notes i articles."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    docs_cae = (
        await db.execute(
            select(DocumentCAERC)
            .where(DocumentCAERC.empresa_id == emp_uuid, DocumentCAERC.proveidor_id == prov.id)
            .order_by(DocumentCAERC.data_caducitat.desc())
        )
    ).scalars().all()

    albarans = (
        await db.execute(
            select(AlbaraProveidor)
            .where(AlbaraProveidor.empresa_id == emp_uuid, AlbaraProveidor.proveidor_id == prov.id)
            .order_by(AlbaraProveidor.data_albara.desc(), AlbaraProveidor.created_at.desc())
        )
    ).scalars().all()

    devolucions = (
        await db.execute(
            select(DevolucioProveidor)
            .where(
                DevolucioProveidor.empresa_id == emp_uuid,
                DevolucioProveidor.proveidor_id == prov.id,
            )
            .order_by(DevolucioProveidor.data_devolucio.desc(), DevolucioProveidor.created_at.desc())
        )
    ).scalars().all()

    stmt_notes = (
        select(NotaProveidor)
        .where(NotaProveidor.empresa_id == emp_uuid, NotaProveidor.proveidor_id == prov.id)
        .order_by(NotaProveidor.created_at.desc())
    )
    if is_enginyer:
        stmt_notes = stmt_notes.where(NotaProveidor.tipus != "COMPTABILITAT")
    notes_hist = (await db.execute(stmt_notes)).scalars().all()

    articles = (
        await db.execute(
            select(Article)
            .where(Article.empresa_id == emp_uuid, Article.proveidor_id == prov.id)
            .order_by(Article.nom.asc())
            .limit(100)
        )
    ).scalars().all()

    # Estoc real per article vinculat
    estoc_map: Dict[uuid.UUID, float] = defaultdict(float)
    if articles:
        art_ids = [a.id for a in articles]
        res_est = await db.execute(
            select(
                EstocMagatzem.article_id,
                func.coalesce(
                    func.sum(EstocMagatzem.quantitat_fisica - EstocMagatzem.quantitat_virtual_reservada),
                    0,
                ),
            )
            .where(
                EstocMagatzem.empresa_id == emp_uuid,
                EstocMagatzem.article_id.in_(art_ids),
            )
            .group_by(EstocMagatzem.article_id)
        )
        for aid, qty in res_est.all():
            estoc_map[aid] = float(qty or 0.0)

    factures: List[FacturaProveidor] = []
    imports_alb: Dict[uuid.UUID, float] = {}
    bec_map: Dict[uuid.UUID, Dict[str, Any]] = {}
    if not is_enginyer:
        factures = list(
            (
                await db.execute(
                    select(FacturaProveidor)
                    .where(
                        FacturaProveidor.empresa_id == emp_uuid,
                        FacturaProveidor.proveidor_id == prov.id,
                    )
                    .order_by(FacturaProveidor.data_factura.desc())
                )
            )
            .scalars()
            .all()
        )
        imports_alb = await estimar_imports_albarans(db, emp_uuid, albarans)
        bec_map = await _llegir_bec_map(db, emp_uuid)

    avui = date.today()
    estat_cae, dies_restants_cae, alerta_cae = calcular_estat_cae_docs(docs_cae, avui)
    compt = (
        None
        if is_enginyer
        else calcular_comptabilitat_proveidor(factures, albarans, imports_alb, devolucions, avui)
    )

    # Mapa invers: número d'albarà -> número de factura vinculada
    albara_a_factura: Dict[str, str] = {}
    for f in factures:
        if f.albara_numero:
            for tok in f.albara_numero.replace(";", ",").split(","):
                t = tok.strip().upper()
                if t:
                    albara_a_factura[t] = f.numero_factura

    albara_num_map = {a.id: a.numero_albara for a in albarans}
    article_nom_map = {a.id: f"{a.referencia_inventari} — {a.nom}" for a in articles}

    ultim_albara_dto = None
    if albarans:
        ua = albarans[0]
        num_up = (ua.numero_albara or "").strip().upper()
        ultim_albara_dto = {
            "id": str(ua.id),
            "numero_albara": ua.numero_albara,
            "data_albara": ua.data_albara.isoformat() if ua.data_albara else None,
            "estat": ua.estat,
            "import_total": None if is_enginyer else imports_alb.get(ua.id, 0.0),
            "factura_vinculada": None if is_enginyer else albara_a_factura.get(num_up),
        }

    prov_dto = _serialitzar_proveidor_item(
        prov,
        is_enginyer=is_enginyer,
        estat_cae=estat_cae,
        dies_restants_cae=dies_restants_cae,
        alerta_cae=alerta_cae,
        detall_bec=bec_map.get(prov.id),
        compt=compt,
        ultim_albara=albarans[0] if albarans else None,
        num_albarans=len(albarans),
        num_factures=len(factures),
        num_devolucions=len(devolucions),
        num_notes=len(notes_hist),
    )

    return {
        "proveidor": prov_dto,
        "comptabilitat": compt,
        "ultim_albara": ultim_albara_dto,
        "albarans": [
            {
                "id": str(a.id),
                "numero_albara": a.numero_albara,
                "data_albara": a.data_albara.isoformat() if a.data_albara else None,
                "estat": a.estat,
                "import_total": None if is_enginyer else imports_alb.get(a.id, 0.0),
                "facturat": (
                    False
                    if is_enginyer
                    else ((a.numero_albara or "").strip().upper() in albara_a_factura)
                ),
                "factura_numero": (
                    None
                    if is_enginyer
                    else albara_a_factura.get((a.numero_albara or "").strip().upper())
                ),
                "notes": a.notes,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in albarans
        ],
        "factures": (
            []
            if is_enginyer
            else [
                {
                    "id": str(f.id),
                    "numero_factura": f.numero_factura,
                    "data_factura": f.data_factura.isoformat() if f.data_factura else None,
                    "data_venciment": f.data_venciment.isoformat() if f.data_venciment else None,
                    "data_pagament_real": f.data_pagament_real.isoformat() if f.data_pagament_real else None,
                    "base_imposable": float(f.base_imposable or 0.0),
                    "quota_iva": float(f.quota_iva or 0.0),
                    "total": float(f.total or 0.0),
                    "import_pagat": float(
                        max(float(f.import_pagat or 0.0), float(f.total or 0.0))
                        if (f.pagada or str(f.estat_pagament or "").upper() == "PAGADA")
                        else float(f.import_pagat or 0.0)
                    ),
                    "import_pendent": round(
                        max(
                            0.0,
                            float(f.total or 0.0)
                            - (
                                max(float(f.import_pagat or 0.0), float(f.total or 0.0))
                                if (f.pagada or str(f.estat_pagament or "").upper() == "PAGADA")
                                else float(f.import_pagat or 0.0)
                            ),
                        ),
                        2,
                    ),
                    "pagada": bool(f.pagada or str(f.estat_pagament or "").upper() == "PAGADA"),
                    "estat": f.estat,
                    "estat_pagament": str(f.estat_pagament or ("PAGADA" if f.pagada else "PENDENT")).upper(),
                    "estat_conciliacio": f.estat_conciliacio,
                    "albara_numero": f.albara_numero,
                    "vencuda": bool(
                        not f.pagada
                        and str(f.estat_pagament or "").upper() != "PAGADA"
                        and f.data_venciment
                        and f.data_venciment < avui
                    ),
                }
                for f in factures
            ]
        ),
        "devolucions": [
            {
                "id": str(dev.id),
                "numero_devolucio": dev.numero_devolucio,
                "data_devolucio": dev.data_devolucio.isoformat() if dev.data_devolucio else None,
                "albara_id": str(dev.albara_id) if dev.albara_id else None,
                "albara_numero": albara_num_map.get(dev.albara_id) if dev.albara_id else None,
                "article_id": str(dev.article_id) if dev.article_id else None,
                "article_nom": article_nom_map.get(dev.article_id) if dev.article_id else None,
                "descripcio": dev.descripcio,
                "quantitat": float(dev.quantitat or 0.0),
                "import_eur": None if is_enginyer else float(dev.import_eur or 0.0),
                "motiu": dev.motiu,
                "estat": dev.estat,
                "numero_abonament": dev.numero_abonament,
                "descomptat_estoc": bool(dev.descomptat_estoc),
                "notes": dev.notes,
                "usuari_nom": dev.usuari_nom,
                "created_at": dev.created_at.isoformat() if dev.created_at else None,
            }
            for dev in devolucions
        ],
        "documents_cae": [
            {
                "id": str(d.id),
                "tipus_document": d.tipus_document,
                "data_caducitat": d.data_caducitat.isoformat(),
                "dies_restants": (d.data_caducitat - avui).days,
                "estat": "CADUCAT" if d.data_caducitat < avui else d.estat,
                "fitxer_path": d.fitxer_path,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in docs_cae
        ],
        "notes_historial": [
            {
                "id": str(n.id),
                "tipus": n.tipus,
                "contingut": n.contingut,
                "autor_nom": n.autor_nom,
                "autor_rol": n.autor_rol,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notes_hist
        ],
        "articles": [
            {
                "id": str(art.id),
                "referencia_inventari": art.referencia_inventari,
                "nom": art.nom,
                "unitat_mesura": art.unitat_mesura,
                "estoc_disponible": estoc_map.get(art.id, float(art.estoc_total_actual or 0.0)),
                "estoc_minim": float(art.estoc_minim or 0.0),
                "preu_cost": None if is_enginyer else float(art.preu_cost or 0.0),
                "descompte_proveidor": (
                    None if is_enginyer else float(art.descompte_proveidor or 0.0)
                ),
            }
            for art in articles
        ],
    }


@router.post("", response_model=ProveidorResponse, status_code=status.HTTP_201_CREATED)
async def alta_proveidor(
    request: Request,
    proveidor: ProveidorCreate,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    nif_net = proveidor.nif.strip().upper()
    stmt_nif = select(Proveidor).where(
        Proveidor.empresa_id == emp_uuid,
        Proveidor.nif == nif_net,
    )
    if (await db.execute(stmt_nif)).scalars().first():
        raise HTTPException(
            status_code=400, detail="El NIF/CIF ja es troba registrat en el sistema"
        )

    codi_auto = await generar_seguent_codi(db, Proveidor, emp_uuid, "PRV")
    iban_net = None if is_enginyer else _normalitzar_iban_valid(proveidor.iban)
    parsed_adr = parsejar_adreca_fiscal(
        proveidor.adreca_fiscal, proveidor.codi_postal, proveidor.poblacio, proveidor.provincia
    )

    nou_proveidor = Proveidor(
        empresa_id=emp_uuid,
        codi=codi_auto,
        rao_social=proveidor.rao_social.strip(),
        nom_comercial=(proveidor.nom_comercial or "").strip() or None,
        nif=nif_net,
        telefon=(proveidor.telefon or "").strip() or None,
        telefon_secundari=(proveidor.telefon_secundari or "").strip() or None,
        email=(proveidor.email or "").strip().lower() or None,
        adreca_fiscal=(proveidor.adreca_fiscal or "").strip() or None,
        codi_postal=(proveidor.codi_postal or parsed_adr["codi_postal"] or "").strip() or None,
        poblacio=(proveidor.poblacio or parsed_adr["poblacio"] or "").strip() or None,
        provincia=(proveidor.provincia or parsed_adr["provincia"] or "").strip() or None,
        web=(proveidor.web or "").strip() or None,
        persona_contacte=(proveidor.persona_contacte or "").strip() or None,
        dades_contacte=(proveidor.dades_contacte or "").strip() or None,
        especialitat=proveidor.especialitat.strip().upper(),
        condicions_pagament=None if is_enginyer else ((proveidor.condicions_pagament or "").strip() or None),
        dies_pagament=30 if is_enginyer else (proveidor.dies_pagament if proveidor.dies_pagament is not None else 30),
        descompte_general_percent=0.0 if is_enginyer else float(proveidor.descompte_general_percent or 0.0),
        percentatge_retencio_garantia=(
            0.0 if is_enginyer else float(proveidor.percentatge_retencio_garantia or 0.0)
        ),
        es_recc=False if is_enginyer else bool(proveidor.es_recc),
        aplica_isp_defecte=False if is_enginyer else bool(proveidor.aplica_isp_defecte),
        iban_xifrat_simetric=iban_net,
        notes=(proveidor.notes or "").strip() or None,
        pendent_revisio=False,
        origen_alta="MANUAL",
        actiu=True if proveidor.actiu is None else bool(proveidor.actiu),
    )

    db.add(nou_proveidor)
    await db.commit()

    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, nou_proveidor, rol=rol)

    return _serialitzar_proveidor_item(nou_proveidor, is_enginyer=is_enginyer)


# ---------------------------------------------------------------------------
# Canvi d'IBAN amb autorització i registre SIF (Spec 003 RF-09 / EDGE-01)
# ---------------------------------------------------------------------------


@router.get(
    "/{proveidor_id}/iban",
    response_model=ProveidorIBANResponse,
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def obtenir_iban_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Retorna l'IBAN complet del proveïdor. Només BOSS/SECRETARIA (403 per Enginyer)."""
    emp_uuid = _resolve_emp_uuid(request, claims)

    res = await db.execute(
        select(Proveidor).where(
            Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid
        )
    )
    prov = res.scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    return {
        "id": prov.id,
        "rao_social": prov.rao_social,
        "iban_xifrat_simetric": prov.iban_xifrat_simetric,
    }


@router.put(
    "/{proveidor_id}/iban",
    response_model=ProveidorIBANResponse,
    dependencies=[Depends(require_roles(["BOSS"]))],
)
async def canviar_iban_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    payload: CanviIBANRequest,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
) -> Dict[str, Any]:
    """Canvia l'IBAN d'un proveïdor amb autorització de BOSS i registre SIF (EDGE-01, RF-09)."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    nou_iban_net = _normalitzar_iban_valid(payload.nou_iban)
    if not nou_iban_net:
        raise HTTPException(status_code=422, detail="Cal indicar un IBAN vàlid")

    res = await db.execute(
        select(Proveidor).where(
            Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid
        )
    )
    prov = res.scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    iban_anterior = prov.iban_xifrat_simetric
    prov.iban_xifrat_simetric = nou_iban_net
    await db.commit()

    await db.execute(
        RegistreEsdevenimentsSIF.__table__.insert().values(  # type: ignore
            empresa_id=emp_uuid,
            codi_esdeveniment="EV-05",
            usuari_id=None,
            descripcio=f"Canvi d'IBAN del proveïdor {prov.rao_social}",
            hash_sello=f"canvi-iban-{uuid.uuid4()}",
            dades_event={
                "iban_anterior_digest": f"****{iban_anterior[-4:] if iban_anterior else ''}",
                "usuari_sub": claims.get("sub"),
            },
        )
    )
    await db.commit()
    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol="BOSS")

    return {
        "id": prov.id,
        "rao_social": prov.rao_social,
        "iban_xifrat_simetric": prov.iban_xifrat_simetric,
    }


@router.post(
    "/canvi-iban",
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def registrar_alerta_canvi_iban(
    request: Request,
    payload: BecSolicitudRequest,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Registra una sol·licitud o detecció de canvi d'IBAN bloquejant-la fins autorització BOSS."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    nou_iban_net = _normalitzar_iban_valid(payload.nou_iban)
    if not nou_iban_net:
        raise HTTPException(status_code=422, detail="Cal indicar un IBAN vàlid")

    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == payload.proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    iban_anterior = (
        f"****{prov.iban_xifrat_simetric[-4:]}" if prov.iban_xifrat_simetric else "Sense IBAN previ"
    )
    ara_iso = datetime.now(timezone.utc).isoformat()
    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=emp_uuid,
        categoria="proveidors",
        item_id=f"bec_pend_{prov.id}",
        dades={
            "id": f"bec_pend_{prov.id}",
            "proveidor_id": str(prov.id),
            "iban_vell": iban_anterior,
            "iban_nou": nou_iban_net,
            "origen": payload.origen_deteccio,
            "estat": "BLOQUEIG_ANTIFRAU_IBAN",
            "data_deteccio": ara_iso,
            "usuari_sub": claims.get("sub"),
        },
    )
    if str(claims.get("rol", "")).upper() in ("BOSS", "SECRETARIA"):
        await db.execute(
            RegistreEsdevenimentsSIF.__table__.insert().values(  # type: ignore
                empresa_id=emp_uuid,
                codi_esdeveniment="EV-BEC",
                usuari_id=None,
                descripcio=f"Bloqueig antifrau BEC per canvi IBAN de {prov.rao_social}",
                hash_sello=f"bec-req-{uuid.uuid4()}",
                dades_event={
                    "proveidor_id": str(prov.id),
                    "iban_vell": iban_anterior,
                    "iban_nou_digest": f"****{nou_iban_net[-4:]}",
                    "origen": payload.origen_deteccio,
                    "estat": "BLOQUEIG_ANTIFRAU_IBAN",
                    "data_deteccio": ara_iso,
                    "usuari_sub": claims.get("sub"),
                },
            )
        )
        await db.commit()
    return {
        "estat": "BLOQUEIG_ANTIFRAU_IBAN",
        "proveidor_id": str(prov.id),
        "iban_vell": iban_anterior,
        "iban_nou": nou_iban_net,
    }


@router.post(
    "/autoritzar-canvi-iban",
    dependencies=[Depends(require_roles(["BOSS"]))],
)
async def autoritzar_canvi_iban_bec(
    request: Request,
    payload: BecAutoritzarRequest,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Doble verificació telefònica BOSS per desbloquejar i aplicar el nou IBAN amb traça SIF."""
    if not payload.verificacio_telefonica_feta:
        raise HTTPException(
            status_code=422, detail="Cal confirmar la verificació telefònica prèvia."
        )
    emp_uuid = _resolve_emp_uuid(request, claims)

    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == payload.proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    entitats_prov = await SovereignStorageGateway.llegir_entitats_json(
        db, emp_uuid, "proveidors"
    )
    bec_pendent = None
    for item in entitats_prov:
        if (
            isinstance(item, dict)
            and str(item.get("id") or "") == f"bec_pend_{prov.id}"
            and item.get("estat") == "BLOQUEIG_ANTIFRAU_IBAN"
        ):
            bec_pendent = item
            break
    if not bec_pendent or not bec_pendent.get("iban_nou"):
        raise HTTPException(
            status_code=404,
            detail="No hi ha cap canvi d'IBAN pendent d'autorització per a aquest proveïdor.",
        )

    nou_iban = str(bec_pendent["iban_nou"])
    iban_anterior = prov.iban_xifrat_simetric
    prov.iban_xifrat_simetric = nou_iban

    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=emp_uuid,
        categoria="proveidors",
        item_id=f"bec_pend_{prov.id}",
        dades={
            **bec_pendent,
            "id": f"bec_pend_{prov.id}",
            "estat": "AUTORITZAT",
            "autoritzat_a": datetime.now(timezone.utc).isoformat(),
            "persona_contactada": payload.persona_contactada,
        },
    )

    await db.execute(
        RegistreEsdevenimentsSIF.__table__.insert().values(  # type: ignore
            empresa_id=emp_uuid,
            codi_esdeveniment="EV-05",
            usuari_id=None,
            descripcio=f"Autorització telefònica BEC canvi IBAN de {prov.rao_social}",
            hash_sello=f"canvi-iban-{uuid.uuid4()}",
            dades_event={
                "proveidor_id": str(prov.id),
                "iban_anterior_digest": f"****{iban_anterior[-4:] if iban_anterior else ''}",
                "persona_contactada": payload.persona_contactada,
                "observacions": payload.observacions,
                "usuari_sub": claims.get("sub"),
            },
        )
    )
    await db.commit()
    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol="BOSS")
    return {
        "estat": "AUTORITZAT",
        "proveidor_id": str(prov.id),
        "iban_ofuscat": f"****{nou_iban[-4:]}",
    }


# ---------------------------------------------------------------------------
# Gestió Documental CAE & Pòlissa RC (RD 171/2004)
# ---------------------------------------------------------------------------


@router.get("/{proveidor_id}/cae")
async def llistar_documents_cae(
    request: Request,
    proveidor_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[Dict[str, Any]]:
    """Llista tots els documents CAE i pòlisses RC registrats per al proveïdor."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    prov = (
        await db.execute(
            select(Proveidor.id).where(
                Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid
            )
        )
    ).scalar_one_or_none()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    docs = (
        await db.execute(
            select(DocumentCAERC)
            .where(
                DocumentCAERC.empresa_id == emp_uuid,
                DocumentCAERC.proveidor_id == proveidor_id,
            )
            .order_by(DocumentCAERC.data_caducitat.desc())
        )
    ).scalars().all()

    avui = date.today()
    return [
        {
            "id": str(d.id),
            "proveidor_id": str(d.proveidor_id),
            "tipus_document": d.tipus_document,
            "data_caducitat": d.data_caducitat.isoformat(),
            "dies_restants": (d.data_caducitat - avui).days,
            "estat": "CADUCAT" if d.data_caducitat < avui else d.estat,
            "fitxer_path": d.fitxer_path,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in docs
    ]


@router.post(
    "/{proveidor_id}/cae",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def pujar_document_cae(
    request: Request,
    proveidor_id: uuid.UUID,
    tipus_document: str = Form("POLISSA_RC"),
    data_caducitat: date = Form(...),
    file: UploadFile = File(...),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Puja un document CAE / Pòlissa RC validat per Magic Bytes al disc sobirà del client."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "BOSS")).upper()
    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=422, detail="El fitxer CAE és buit")
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=422, detail="El fitxer CAE supera el màxim de 10 MB")

    kind = filetype.guess(content)
    mime = kind.mime if kind else ""
    allowed_mimes = {
        "application/pdf": "pdf",
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
    }
    if mime not in allowed_mimes:
        raise HTTPException(
            status_code=422,
            detail="Format invàlid (Magic Bytes): només s'admeten PDF, JPG, PNG o WEBP per documents CAE.",
        )

    ext = allowed_mimes[mime]
    nom_uuid = f"cae_{prov.id}_{uuid.uuid4().hex[:8]}.{ext}"
    ruta_disc = await SovereignStorageGateway.pujar_fitxer_binari(
        db=db,
        empresa_id=emp_uuid,
        categoria="proveidors",
        nom_fitxer=nom_uuid,
        content=content,
        content_type=mime,
    )

    estat_doc = "CADUCAT" if data_caducitat < date.today() else "VALIDAT"
    doc = DocumentCAERC(
        empresa_id=emp_uuid,
        proveidor_id=prov.id,
        tipus_document=tipus_document.strip().upper()[:30],
        data_caducitat=data_caducitat,
        fitxer_path=ruta_disc,
        estat=estat_doc,
    )
    db.add(doc)
    await db.commit()

    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)

    return {
        "id": str(doc.id),
        "proveidor_id": str(prov.id),
        "tipus_document": doc.tipus_document,
        "data_caducitat": doc.data_caducitat.isoformat(),
        "dies_restants": (doc.data_caducitat - date.today()).days,
        "estat": doc.estat,
        "fitxer_path": doc.fitxer_path,
    }


@router.get("/{proveidor_id}/cae/{doc_id}/descarregar")
async def descarregar_document_cae(
    request: Request,
    proveidor_id: uuid.UUID,
    doc_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Response:
    """Serveix el fitxer CAE des del disc sobirà de l'empresa via Túnel WSS."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    doc = (
        await db.execute(
            select(DocumentCAERC).where(
                DocumentCAERC.id == doc_id,
                DocumentCAERC.proveidor_id == proveidor_id,
                DocumentCAERC.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document CAE no trobat")

    mime, _ = mimetypes.guess_type(doc.fitxer_path)
    return await SovereignStorageGateway.servir_fitxer(
        db=db,
        empresa_id=emp_uuid,
        fitxer_path=doc.fitxer_path,
        media_type=mime or "application/octet-stream",
        disposition="inline",
    )


@router.delete(
    "/{proveidor_id}/cae/{doc_id}",
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def eliminar_document_cae(
    request: Request,
    proveidor_id: uuid.UUID,
    doc_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "BOSS")).upper()
    doc = (
        await db.execute(
            select(DocumentCAERC).where(
                DocumentCAERC.id == doc_id,
                DocumentCAERC.proveidor_id == proveidor_id,
                DocumentCAERC.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document CAE no trobat")

    prov = (
        await db.execute(
            select(Proveidor).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalars().first()

    fitxer_path = doc.fitxer_path
    await db.delete(doc)
    await db.commit()

    try:
        if fitxer_path:
            await SovereignStorageGateway.esborrar_fitxer_binari(db, emp_uuid, fitxer_path)
    except Exception as exc:
        logger.warning("No s'ha pogut esborrar fitxer físic CAE %s: %s", fitxer_path, exc)

    if prov:
        await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)
    return {"estat": "ELIMINAT", "id": str(doc_id)}


# ---------------------------------------------------------------------------
# Edició completa i Validació de Proveïdors OCR (Revisió / Fusió)
# ---------------------------------------------------------------------------


@router.put("/{proveidor_id}", response_model=ProveidorResponse)
async def editar_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    proveidor: ProveidorCreate,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Edita la fitxa completa del proveïdor amb filtre multi-tenant obligatori i Veto d'Enginyer."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    nif_net = proveidor.nif.strip().upper()
    if prov.nif != nif_net:
        stmt_nif = select(Proveidor).where(
            Proveidor.empresa_id == emp_uuid,
            Proveidor.nif == nif_net,
            Proveidor.id != proveidor_id,
        )
        if (await db.execute(stmt_nif)).scalars().first():
            raise HTTPException(
                status_code=400, detail="Aquest NIF ja pertany a un altre proveïdor"
            )

    # Validar IBAN i conflicte BEC ABANS de mutar cap atribut de l'objecte ORM
    iban_to_set: Optional[str] = None
    if not is_enginyer and proveidor.iban is not None and proveidor.iban.strip():
        iban_net = _normalitzar_iban_valid(proveidor.iban)
        if prov.iban_xifrat_simetric and prov.iban_xifrat_simetric != iban_net:
            raise HTTPException(
                status_code=409,
                detail=(
                    "El proveïdor ja té un IBAN acreditat. Per modificar-lo cal utilitzar "
                    "el protocol antifrau BEC (Canvi d'IBAN amb doble verificació telefònica)."
                ),
            )
        iban_to_set = iban_net

    parsed_adr = parsejar_adreca_fiscal(
        proveidor.adreca_fiscal, proveidor.codi_postal, proveidor.poblacio, proveidor.provincia
    )

    # El codi del proveïdor s'assigna automàticament i no s'altera manualment
    prov.rao_social = proveidor.rao_social.strip()
    prov.nom_comercial = (proveidor.nom_comercial or "").strip() or None
    prov.nif = nif_net
    prov.telefon = (proveidor.telefon or "").strip() or None
    prov.telefon_secundari = (proveidor.telefon_secundari or "").strip() or None
    prov.email = (proveidor.email or "").strip().lower() or None
    prov.adreca_fiscal = (proveidor.adreca_fiscal or "").strip() or None
    prov.codi_postal = (proveidor.codi_postal or parsed_adr["codi_postal"] or "").strip() or None
    prov.poblacio = (proveidor.poblacio or parsed_adr["poblacio"] or "").strip() or None
    prov.provincia = (proveidor.provincia or parsed_adr["provincia"] or "").strip() or None
    prov.web = (proveidor.web or "").strip() or None
    prov.persona_contacte = (proveidor.persona_contacte or "").strip() or None
    prov.dades_contacte = (proveidor.dades_contacte or "").strip() or None
    prov.especialitat = proveidor.especialitat.strip().upper()
    prov.notes = (proveidor.notes or "").strip() or None
    if proveidor.actiu is not None:
        prov.actiu = bool(proveidor.actiu)

    if not is_enginyer:
        prov.condicions_pagament = (proveidor.condicions_pagament or "").strip() or None
        prov.dies_pagament = proveidor.dies_pagament
        prov.descompte_general_percent = float(proveidor.descompte_general_percent or 0.0)
        prov.percentatge_retencio_garantia = float(proveidor.percentatge_retencio_garantia or 0.0)
        prov.es_recc = bool(proveidor.es_recc)
        prov.aplica_isp_defecte = bool(proveidor.aplica_isp_defecte)
        if iban_to_set is not None:
            prov.iban_xifrat_simetric = iban_to_set

    if proveidor.marcar_revisat:
        prov.pendent_revisio = False
        prov.revisat_at = datetime.now(timezone.utc)
        prov.revisat_per_nom = _resolve_actor_name(claims)

    prov.updated_at = datetime.now(timezone.utc)
    await db.commit()

    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)

    docs_cae = (
        await db.execute(
            select(DocumentCAERC).where(
                DocumentCAERC.empresa_id == emp_uuid, DocumentCAERC.proveidor_id == prov.id
            )
        )
    ).scalars().all()
    estat_cae, dies_restants, alerta_cae = calcular_estat_cae_docs(docs_cae)

    return _serialitzar_proveidor_item(
        prov,
        is_enginyer=is_enginyer,
        estat_cae=estat_cae,
        dies_restants_cae=dies_restants,
        alerta_cae=alerta_cae,
    )


@router.post("/{proveidor_id}/validar-revisio")
async def validar_revisio_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    payload: ValidarRevisioRequest,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Revisa i valida un proveïdor pendent (creat per OCR Magatzem) o el fusiona amb un proveïdor existent."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"
    actor_nom = _resolve_actor_name(claims)

    prov = (
        await db.execute(
            select(Proveidor).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    # Cas A: Fusió amb un proveïdor existent (quan l'OCR va crear un duplicat temporal)
    if payload.fusionar_amb_proveidor_id:
        if payload.fusionar_amb_proveidor_id == proveidor_id:
            raise HTTPException(status_code=422, detail="No es pot fusionar un proveïdor amb si mateix")
        desti = (
            await db.execute(
                select(Proveidor).where(
                    Proveidor.id == payload.fusionar_amb_proveidor_id,
                    Proveidor.empresa_id == emp_uuid,
                )
            )
        ).scalars().first()
        if not desti:
            raise HTTPException(status_code=404, detail="Proveïdor destí no trobat")

        # Evitar col·lisions d'albarans amb mateix número al destí
        albs_desti_nums = {
            a.numero_albara
            for a in (
                await db.execute(
                    select(AlbaraProveidor).where(
                        AlbaraProveidor.empresa_id == emp_uuid,
                        AlbaraProveidor.proveidor_id == desti.id,
                    )
                )
            ).scalars().all()
        }
        albs_origen = (
            await db.execute(
                select(AlbaraProveidor).where(
                    AlbaraProveidor.empresa_id == emp_uuid,
                    AlbaraProveidor.proveidor_id == prov.id,
                )
            )
        ).scalars().all()
        for a in albs_origen:
            if a.numero_albara in albs_desti_nums:
                a.numero_albara = f"{a.numero_albara}-{str(a.id)[:4].upper()}"
            a.proveidor_id = desti.id

        await db.execute(
            update(Article)
            .where(Article.empresa_id == emp_uuid, Article.proveidor_id == prov.id)
            .values(proveidor_id=desti.id)
        )
        await db.execute(
            update(DocumentCAERC)
            .where(DocumentCAERC.empresa_id == emp_uuid, DocumentCAERC.proveidor_id == prov.id)
            .values(proveidor_id=desti.id)
        )
        await db.execute(
            update(DevolucioProveidor)
            .where(
                DevolucioProveidor.empresa_id == emp_uuid,
                DevolucioProveidor.proveidor_id == prov.id,
            )
            .values(proveidor_id=desti.id)
        )
        await db.execute(
            update(NotaProveidor)
            .where(NotaProveidor.empresa_id == emp_uuid, NotaProveidor.proveidor_id == prov.id)
            .values(proveidor_id=desti.id)
        )
        if not is_enginyer:
            facs_desti_nums = {
                f.numero_factura
                for f in (
                    await db.execute(
                        select(FacturaProveidor).where(
                            FacturaProveidor.empresa_id == emp_uuid,
                            FacturaProveidor.proveidor_id == desti.id,
                        )
                    )
                ).scalars().all()
            }
            facs_origen = (
                await db.execute(
                    select(FacturaProveidor).where(
                        FacturaProveidor.empresa_id == emp_uuid,
                        FacturaProveidor.proveidor_id == prov.id,
                    )
                )
            ).scalars().all()
            for f in facs_origen:
                if f.numero_factura in facs_desti_nums:
                    f.numero_factura = f"{f.numero_factura}-{str(f.id)[:4].upper()}"
                f.proveidor_id = desti.id

        # Completar camps buits del destí amb les dades de l'origen si n'hi havia
        if not desti.telefon and prov.telefon:
            desti.telefon = prov.telefon
        if not desti.email and prov.email:
            desti.email = prov.email
        if not desti.adreca_fiscal and prov.adreca_fiscal:
            desti.adreca_fiscal = prov.adreca_fiscal

        nota_fusio = NotaProveidor(
            empresa_id=emp_uuid,
            proveidor_id=desti.id,
            tipus="GENERAL",
            contingut=f"Fusionat proveïdor temporal OCR {prov.codi} ({prov.rao_social}, NIF {prov.nif}) dins aquesta fitxa.",
            autor_nom=actor_nom,
            autor_rol=rol,
        )
        db.add(nota_fusio)

        orphan_id = str(prov.id)
        await db.delete(prov)
        await db.commit()

        try:
            await SovereignStorageGateway.esborrar_entitat_json(
                db, emp_uuid, "proveidors", orphan_id
            )
        except Exception:
            pass
        await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, desti, rol=rol)

        return {
            "estat": "FUSIONAT",
            "proveidor_origen_id": orphan_id,
            "proveidor_desti_id": str(desti.id),
            "proveidor_desti_codi": desti.codi,
            "proveidor_desti_nom": desti.rao_social,
        }

    # Cas B: Validar NIF i IBAN ABANS de mutar cap atribut de l'objecte ORM
    nif_nou: Optional[str] = None
    if payload.nif is not None and payload.nif.strip():
        nif_net = payload.nif.strip().upper()
        if nif_net != prov.nif:
            dup = (
                await db.execute(
                    select(Proveidor).where(
                        Proveidor.empresa_id == emp_uuid,
                        Proveidor.nif == nif_net,
                        Proveidor.id != prov.id,
                    )
                )
            ).scalars().first()
            if dup:
                raise HTTPException(
                    status_code=409,
                    detail=f"El NIF {nif_net} ja existeix al proveïdor {dup.codi} ({dup.rao_social}). Pots fusionar-lo directament.",
                )
            nif_nou = nif_net

    iban_nou: Optional[str] = None
    if not is_enginyer and payload.iban is not None and payload.iban.strip():
        iban_net = _normalitzar_iban_valid(payload.iban)
        if prov.iban_xifrat_simetric and prov.iban_xifrat_simetric != iban_net:
            raise HTTPException(
                status_code=409,
                detail="El proveïdor ja té un IBAN registrat; usa el protocol BEC per canviar-lo.",
            )
        iban_nou = iban_net

    if payload.rao_social is not None and payload.rao_social.strip():
        prov.rao_social = payload.rao_social.strip()
    if payload.nom_comercial is not None:
        prov.nom_comercial = payload.nom_comercial.strip() or None
    if nif_nou is not None:
        prov.nif = nif_nou
    if payload.telefon is not None:
        prov.telefon = payload.telefon.strip() or None
    if payload.telefon_secundari is not None:
        prov.telefon_secundari = payload.telefon_secundari.strip() or None
    if payload.email is not None:
        prov.email = payload.email.strip().lower() or None
    if payload.adreca_fiscal is not None:
        prov.adreca_fiscal = payload.adreca_fiscal.strip() or None
    parsed_adr = parsejar_adreca_fiscal(
        prov.adreca_fiscal, payload.codi_postal or prov.codi_postal, payload.poblacio or prov.poblacio, payload.provincia or prov.provincia
    )
    if payload.codi_postal is not None or parsed_adr["codi_postal"]:
        prov.codi_postal = (payload.codi_postal or parsed_adr["codi_postal"] or "").strip() or None
    if payload.poblacio is not None or parsed_adr["poblacio"]:
        prov.poblacio = (payload.poblacio or parsed_adr["poblacio"] or "").strip() or None
    if payload.provincia is not None or parsed_adr["provincia"]:
        prov.provincia = (payload.provincia or parsed_adr["provincia"] or "").strip() or None
    if payload.web is not None:
        prov.web = payload.web.strip() or None
    if payload.persona_contacte is not None:
        prov.persona_contacte = payload.persona_contacte.strip() or None
    if payload.dades_contacte is not None:
        prov.dades_contacte = payload.dades_contacte.strip() or None
    if payload.especialitat is not None and payload.especialitat.strip():
        prov.especialitat = payload.especialitat.strip().upper()
    if payload.notes is not None:
        prov.notes = payload.notes.strip() or None

    if not is_enginyer:
        if payload.condicions_pagament is not None:
            prov.condicions_pagament = payload.condicions_pagament.strip() or None
        if payload.dies_pagament is not None:
            prov.dies_pagament = payload.dies_pagament
        if payload.descompte_general_percent is not None:
            prov.descompte_general_percent = float(payload.descompte_general_percent)
        if payload.percentatge_retencio_garantia is not None:
            prov.percentatge_retencio_garantia = float(payload.percentatge_retencio_garantia)
        if payload.es_recc is not None:
            prov.es_recc = bool(payload.es_recc)
        if payload.aplica_isp_defecte is not None:
            prov.aplica_isp_defecte = bool(payload.aplica_isp_defecte)
        if iban_nou is not None:
            prov.iban_xifrat_simetric = iban_nou

    prov.pendent_revisio = False
    prov.revisat_at = datetime.now(timezone.utc)
    prov.revisat_per_nom = actor_nom
    prov.updated_at = datetime.now(timezone.utc)
    await db.commit()

    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)
    return {
        "estat": "VALIDAT",
        "proveidor": _serialitzar_proveidor_item(prov, is_enginyer=is_enginyer),
    }


# ---------------------------------------------------------------------------
# Devolucions a Proveïdor
# ---------------------------------------------------------------------------


@router.get("/{proveidor_id}/devolucions")
async def llistar_devolucions_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[Dict[str, Any]]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    is_enginyer = str(claims.get("rol", "")).upper() == "ENGINYER"

    exists = (
        await db.execute(
            select(Proveidor.id).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalar_one_or_none()
    if not exists:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    devs = (
        await db.execute(
            select(DevolucioProveidor)
            .where(
                DevolucioProveidor.empresa_id == emp_uuid,
                DevolucioProveidor.proveidor_id == proveidor_id,
            )
            .order_by(DevolucioProveidor.data_devolucio.desc(), DevolucioProveidor.created_at.desc())
        )
    ).scalars().all()

    return [
        {
            "id": str(d.id),
            "numero_devolucio": d.numero_devolucio,
            "data_devolucio": d.data_devolucio.isoformat() if d.data_devolucio else None,
            "albara_id": str(d.albara_id) if d.albara_id else None,
            "article_id": str(d.article_id) if d.article_id else None,
            "descripcio": d.descripcio,
            "quantitat": float(d.quantitat or 0.0),
            "import_eur": None if is_enginyer else float(d.import_eur or 0.0),
            "motiu": d.motiu,
            "estat": d.estat,
            "numero_abonament": d.numero_abonament,
            "descomptat_estoc": bool(d.descomptat_estoc),
            "notes": d.notes,
            "usuari_nom": d.usuari_nom,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in devs
    ]


@router.post("/{proveidor_id}/devolucions", status_code=status.HTTP_201_CREATED)
async def crear_devolucio_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    payload: DevolucioCreateRequest,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Registra una devolució de material a proveïdor amb opció de descompte atòmic d'estoc."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    prov = (
        await db.execute(
            select(Proveidor).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    motiu_net = payload.motiu.strip().upper()
    if motiu_net not in MOTIUS_DEVOLUCIO_VALIDS:
        raise HTTPException(status_code=422, detail=f"Motiu de devolució invàlid: {motiu_net}")

    estat_net = payload.estat.strip().upper()
    if estat_net not in ESTATS_DEVOLUCIO_VALIDS:
        raise HTTPException(status_code=422, detail=f"Estat de devolució invàlid: {estat_net}")

    if payload.albara_id:
        alb_ok = (
            await db.execute(
                select(AlbaraProveidor.id).where(
                    AlbaraProveidor.id == payload.albara_id,
                    AlbaraProveidor.proveidor_id == prov.id,
                    AlbaraProveidor.empresa_id == emp_uuid,
                )
            )
        ).scalar_one_or_none()
        if not alb_ok:
            raise HTTPException(status_code=404, detail="Albarà vinculat no trobat per a aquest proveïdor")

    # Generar número correlatiu DEV-XXXX per empresa
    total_exist = (
        await db.execute(
            select(func.count(DevolucioProveidor.id)).where(DevolucioProveidor.empresa_id == emp_uuid)
        )
    ).scalar() or 0
    num_dev = f"DEV-{date.today().year}-{int(total_exist) + 1:04d}"

    descomptat = False
    if payload.descomptar_estoc and payload.article_id:
        art = (
            await db.execute(
                select(Article)
                .where(Article.id == payload.article_id, Article.empresa_id == emp_uuid)
                .with_for_update()
            )
        ).scalars().first()
        if not art:
            raise HTTPException(status_code=404, detail="Article vinculat no trobat")

        mag = (
            await db.execute(
                select(Magatzem).where(
                    Magatzem.empresa_id == emp_uuid,
                    Magatzem.tipus == "NAU_CENTRAL",
                )
            )
        ).scalars().first()
        if not mag:
            mag = (
                await db.execute(select(Magatzem).where(Magatzem.empresa_id == emp_uuid).limit(1))
            ).scalars().first()

        if mag:
            estoc = (
                await db.execute(
                    select(EstocMagatzem)
                    .where(
                        EstocMagatzem.empresa_id == emp_uuid,
                        EstocMagatzem.magatzem_id == mag.id,
                        EstocMagatzem.article_id == art.id,
                    )
                    .with_for_update()
                )
            ).scalars().first()
            if estoc:
                nova_q = max(0.0, float(estoc.quantitat_fisica or 0.0) - float(payload.quantitat))
                estoc.quantitat_fisica = nova_q
                art.estoc_total_actual = max(
                    0.0, float(art.estoc_total_actual or 0.0) - float(payload.quantitat)
                )
                db.add(
                    MovimentEstoc(
                        empresa_id=emp_uuid,
                        magatzem_id=mag.id,
                        article_id=art.id,
                        tipus_moviment="DEVOLUCIO",
                        quantitat=float(payload.quantitat),
                        referencia_document=num_dev,
                        notes=f"Devolució a proveïdor {prov.rao_social[:80]} ({motiu_net})",
                    )
                )
                descomptat = True

    dev = DevolucioProveidor(
        empresa_id=emp_uuid,
        proveidor_id=prov.id,
        albara_id=payload.albara_id,
        article_id=payload.article_id,
        numero_devolucio=num_dev,
        data_devolucio=payload.data_devolucio or date.today(),
        descripcio=payload.descripcio.strip(),
        quantitat=float(payload.quantitat),
        import_eur=0.0 if is_enginyer else float(payload.import_eur or 0.0),
        motiu=motiu_net,
        estat=estat_net,
        numero_abonament=(payload.numero_abonament or "").strip() or None,
        descomptat_estoc=descomptat,
        notes=(payload.notes or "").strip() or None,
        usuari_nom=_resolve_actor_name(claims),
    )
    db.add(dev)
    await db.commit()

    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)

    return {
        "id": str(dev.id),
        "numero_devolucio": dev.numero_devolucio,
        "data_devolucio": dev.data_devolucio.isoformat(),
        "albara_id": str(dev.albara_id) if dev.albara_id else None,
        "article_id": str(dev.article_id) if dev.article_id else None,
        "descripcio": dev.descripcio,
        "quantitat": float(dev.quantitat),
        "import_eur": None if is_enginyer else float(dev.import_eur),
        "motiu": dev.motiu,
        "estat": dev.estat,
        "numero_abonament": dev.numero_abonament,
        "descomptat_estoc": dev.descomptat_estoc,
        "notes": dev.notes,
        "usuari_nom": dev.usuari_nom,
    }


@router.patch("/{proveidor_id}/devolucions/{devolucio_id}")
async def actualitzar_devolucio_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    devolucio_id: uuid.UUID,
    payload: DevolucioUpdateRequest,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    dev = (
        await db.execute(
            select(DevolucioProveidor).where(
                DevolucioProveidor.id == devolucio_id,
                DevolucioProveidor.proveidor_id == proveidor_id,
                DevolucioProveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not dev:
        raise HTTPException(status_code=404, detail="Devolució no trobada")

    prov = (
        await db.execute(
            select(Proveidor).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalars().first()

    if payload.estat is not None:
        estat_net = payload.estat.strip().upper()
        if estat_net not in ESTATS_DEVOLUCIO_VALIDS:
            raise HTTPException(status_code=422, detail=f"Estat invàlid: {estat_net}")
        dev.estat = estat_net
    if payload.motiu is not None:
        motiu_net = payload.motiu.strip().upper()
        if motiu_net not in MOTIUS_DEVOLUCIO_VALIDS:
            raise HTTPException(status_code=422, detail=f"Motiu invàlid: {motiu_net}")
        dev.motiu = motiu_net
    if payload.numero_abonament is not None:
        dev.numero_abonament = payload.numero_abonament.strip() or None
    if payload.import_eur is not None and not is_enginyer:
        dev.import_eur = float(payload.import_eur)
    if payload.notes is not None:
        dev.notes = payload.notes.strip() or None

    dev.updated_at = datetime.now(timezone.utc)
    await db.commit()

    if prov:
        await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)

    return {
        "id": str(dev.id),
        "numero_devolucio": dev.numero_devolucio,
        "estat": dev.estat,
        "numero_abonament": dev.numero_abonament,
        "import_eur": None if is_enginyer else float(dev.import_eur or 0.0),
        "motiu": dev.motiu,
        "notes": dev.notes,
    }


# ---------------------------------------------------------------------------
# Notes i Comentaris Cronològics del Proveïdor
# ---------------------------------------------------------------------------


@router.get("/{proveidor_id}/notes")
async def llistar_notes_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[Dict[str, Any]]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    is_enginyer = str(claims.get("rol", "")).upper() == "ENGINYER"

    stmt = (
        select(NotaProveidor)
        .where(
            NotaProveidor.empresa_id == emp_uuid,
            NotaProveidor.proveidor_id == proveidor_id,
        )
        .order_by(NotaProveidor.created_at.desc())
    )
    if is_enginyer:
        stmt = stmt.where(NotaProveidor.tipus != "COMPTABILITAT")
    notes = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(n.id),
            "tipus": n.tipus,
            "contingut": n.contingut,
            "autor_nom": n.autor_nom,
            "autor_rol": n.autor_rol,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        }
        for n in notes
    ]


@router.post("/{proveidor_id}/notes", status_code=status.HTTP_201_CREATED)
async def crear_nota_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    payload: NotaCreateRequest,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    tipus_net = payload.tipus.strip().upper()
    if tipus_net not in TIPUS_NOTES_VALIDS:
        raise HTTPException(status_code=422, detail=f"Tipus de nota invàlid: {tipus_net}")
    if rol == "ENGINYER" and tipus_net == "COMPTABILITAT":
        raise HTTPException(
            status_code=403,
            detail="Veto d'Enginyer: les notes de comptabilitat són exclusives de Direcció/Secretaria.",
        )

    prov = (
        await db.execute(
            select(Proveidor).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    nota = NotaProveidor(
        empresa_id=emp_uuid,
        proveidor_id=prov.id,
        tipus=tipus_net,
        contingut=payload.contingut.strip(),
        autor_nom=_resolve_actor_name(claims),
        autor_rol=rol,
    )
    db.add(nota)
    await db.commit()

    await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)

    return {
        "id": str(nota.id),
        "tipus": nota.tipus,
        "contingut": nota.contingut,
        "autor_nom": nota.autor_nom,
        "autor_rol": nota.autor_rol,
        "created_at": nota.created_at.isoformat() if nota.created_at else None,
    }


@router.delete(
    "/{proveidor_id}/notes/{note_id}",
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def eliminar_nota_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    note_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "BOSS")).upper()

    nota = (
        await db.execute(
            select(NotaProveidor).where(
                NotaProveidor.id == note_id,
                NotaProveidor.proveidor_id == proveidor_id,
                NotaProveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not nota:
        raise HTTPException(status_code=404, detail="Nota no trobada")

    prov = (
        await db.execute(
            select(Proveidor).where(Proveidor.id == proveidor_id, Proveidor.empresa_id == emp_uuid)
        )
    ).scalars().first()

    await db.delete(nota)
    await db.commit()

    if prov:
        await sincronitzar_fitxa_proveidor_disc(db, emp_uuid, prov, rol=rol)
    return {"estat": "ELIMINADA", "id": str(note_id)}


@router.post("/ocr-draft")
async def ocr_proveidor_draft(
    request: Request,
    file: UploadFile = File(...),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """(RF-00 Alta Màgica OCR) Processa una targeta CIF o factura proforma per extreure dades del Proveïdor."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()

    file_bytes = await file.read()

    from app.services.ocr_service import obtenir_context_ia_empresa, processar_ocr_proveidor

    node_ia_url, vault_token, _ = await obtenir_context_ia_empresa(db, str(emp_uuid))
    resultat = await processar_ocr_proveidor(
        file_bytes,
        node_ia_url=node_ia_url,
        vault_token=vault_token,
    )
    if rol == "ENGINYER":
        resultat["iban"] = None
    return resultat


# ---------------------------------------------------------------------------
# Eliminació controlada de Proveïdor (només si 0 factures emeses/registrades)
# ---------------------------------------------------------------------------


@router.delete(
    "/{proveidor_id}",
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def eliminar_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Elimina un proveïdor (i els seus albarans/notes/devolucions/CAE) NOMÉS si no té cap factura registrada.

    Si el proveïdor té >= 1 `FacturaProveidor`, bloqueja l'eliminació amb HTTP 409 Conflict per
    integritat fiscal i comptable. Si només té albarans (o 0 documents), permet esborrar-lo i
    neteja també les fitxes del disc sobirà de l'empresa.
    """
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "BOSS")).upper()

    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    num_factures = int(
        (
            await db.execute(
                select(func.count(FacturaProveidor.id)).where(
                    FacturaProveidor.empresa_id == emp_uuid,
                    FacturaProveidor.proveidor_id == prov.id,
                )
            )
        ).scalar_one()
        or 0
    )
    if num_factures > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"No es pot esborrar el proveïdor «{prov.rao_social}»: "
                f"té {num_factures} factura(es) de proveïdor registrada(es) amb impacte comptable."
            ),
        )

    # Recollir recursos del disc sobirà per netejar-los després del commit
    albarans_rows = (
        await db.execute(
            select(AlbaraProveidor).where(
                AlbaraProveidor.empresa_id == emp_uuid,
                AlbaraProveidor.proveidor_id == prov.id,
            )
        )
    ).scalars().all()
    albara_ids = [str(a.id) for a in albarans_rows]

    cae_rows = (
        await db.execute(
            select(DocumentCAERC).where(
                DocumentCAERC.empresa_id == emp_uuid,
                DocumentCAERC.proveidor_id == prov.id,
            )
        )
    ).scalars().all()
    cae_paths = [d.fitxer_path for d in cae_rows if d.fitxer_path]

    rao_social_eliminada = prov.rao_social

    # Desvincular articles del proveïdor (SET NULL) abans d'eliminar
    await db.execute(
        update(Article)
        .where(Article.empresa_id == emp_uuid, Article.proveidor_id == prov.id)
        .values(proveidor_id=None)
    )

    # Eliminar entitats dependents i el proveïdor
    await db.execute(
        delete(DevolucioProveidor).where(
            DevolucioProveidor.empresa_id == emp_uuid,
            DevolucioProveidor.proveidor_id == prov.id,
        )
    )
    await db.execute(
        delete(NotaProveidor).where(
            NotaProveidor.empresa_id == emp_uuid,
            NotaProveidor.proveidor_id == prov.id,
        )
    )
    await db.execute(
        delete(DocumentCAERC).where(
            DocumentCAERC.empresa_id == emp_uuid,
            DocumentCAERC.proveidor_id == prov.id,
        )
    )
    await db.execute(
        delete(AlbaraProveidor).where(
            AlbaraProveidor.empresa_id == emp_uuid,
            AlbaraProveidor.proveidor_id == prov.id,
        )
    )
    await db.delete(prov)
    await db.commit()

    # Neteja al disc sobirà de l'empresa via WSS
    try:
        await set_tenant_context(db, str(emp_uuid), role=rol)
        await SovereignStorageGateway.esborrar_entitat_json(db, emp_uuid, "proveidors", str(proveidor_id))
        await SovereignStorageGateway.esborrar_entitat_json(
            db, emp_uuid, "proveidors", f"bec_pend_{proveidor_id}"
        )
        for aid in albara_ids:
            await SovereignStorageGateway.esborrar_entitat_json(db, emp_uuid, "albarans", aid)
        for cpath in cae_paths:
            await SovereignStorageGateway.esborrar_fitxer_binari(db, emp_uuid, cpath)
    except Exception as exc:
        logger.warning("No s'ha pogut netejar disc sobirà en eliminar proveïdor %s: %s", proveidor_id, exc)

    return {
        "estat": "ELIMINAT",
        "id": str(proveidor_id),
        "rao_social": rao_social_eliminada,
        "albarans_eliminats": len(albara_ids),
    }


# ---------------------------------------------------------------------------
# Consulta detallada d'Albarans i Factures de Proveïdor des de Fitxa 360°
# ---------------------------------------------------------------------------


@router.get("/{proveidor_id}/albarans/{albara_id}")
async def obtenir_detall_albara_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    albara_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Retorna el detall complet d'un albarà de proveïdor (capçalera, línies MATERIAL/EINA, import i factura vinculada)."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "")).upper()
    is_enginyer = rol == "ENGINYER"

    prov = (
        await db.execute(
            select(Proveidor).where(
                Proveidor.id == proveidor_id,
                Proveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not prov:
        raise HTTPException(status_code=404, detail="Proveïdor no trobat")

    albara = (
        await db.execute(
            select(AlbaraProveidor).where(
                AlbaraProveidor.id == albara_id,
                AlbaraProveidor.proveidor_id == proveidor_id,
                AlbaraProveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not albara:
        raise HTTPException(status_code=404, detail="Albarà no trobat per a aquest proveïdor")

    # Carregar línies del disc sobirà (inclou MATERIAL i EINA)
    doc_json: Optional[Dict[str, Any]] = None
    try:
        docs_alb = await SovereignStorageGateway.llegir_entitats_json(db, emp_uuid, "albarans")
        doc_json = next(
            (
                d
                for d in docs_alb
                if isinstance(d, dict)
                and (
                    str(d.get("id") or "") == str(albara.id)
                    or (
                        albara.numero_albara
                        and str(d.get("numero_albara") or "").strip().upper()
                        == albara.numero_albara.strip().upper()
                    )
                )
            ),
            None,
        )
    except Exception:
        doc_json = None

    linies_out: List[Dict[str, Any]] = []
    if doc_json and isinstance(doc_json.get("linies"), list) and doc_json["linies"]:
        for lin in doc_json["linies"]:
            if not isinstance(lin, dict):
                continue
            qty = float(lin.get("quantitat") or 0.0)
            raw_preu = lin.get("preu")
            if raw_preu is None:
                raw_preu = lin.get("preu_unitari")
            preu = float(raw_preu or 0.0)
            dte = max(0.0, min(100.0, float(lin.get("descompte_percent") or 0.0)))
            imp_net = round((qty * preu) * (1.0 - dte / 100.0), 2)
            linies_out.append(
                {
                    "referencia": str(lin.get("referencia") or "").strip() or None,
                    "nom": str(lin.get("nom") or "Article").strip(),
                    "tipus": str(lin.get("tipus") or "MATERIAL").upper(),
                    "quantitat": qty,
                    "preu_unitari": None if is_enginyer else round(preu, 2),
                    "descompte_percent": None if is_enginyer else round(dte, 2),
                    "import_net": None if is_enginyer else imp_net,
                }
            )
    elif albara.numero_albara:
        # Fallback: reconstruir línies des de MovimentEstoc
        rows_mov = (
            await db.execute(
                select(MovimentEstoc, Article)
                .join(Article, MovimentEstoc.article_id == Article.id)
                .where(
                    MovimentEstoc.empresa_id == emp_uuid,
                    MovimentEstoc.tipus_moviment == "ENTRADA",
                    MovimentEstoc.referencia_document == albara.numero_albara,
                )
            )
        ).all()
        for mov, art in rows_mov:
            qty = float(mov.quantitat or 0.0)
            preu = float(art.preu_cost_ultim or art.pmp_actual or art.preu_cost or 0.0)
            linies_out.append(
                {
                    "referencia": art.referencia_inventari,
                    "nom": art.nom,
                    "tipus": "MATERIAL",
                    "quantitat": qty,
                    "preu_unitari": None if is_enginyer else round(preu, 2),
                    "descompte_percent": None if is_enginyer else 0.0,
                    "import_net": None if is_enginyer else round(qty * preu, 2),
                }
            )

    import_total_real = float(albara.import_total or 0.0)
    if import_total_real <= 0.0 and doc_json:
        import_total_real = float(doc_json.get("import_total") or 0.0) or calcular_import_net_linies_albara(
            doc_json.get("linies")
        )
    if import_total_real <= 0.0 and linies_out and not is_enginyer:
        import_total_real = round(sum(float(lin.get("import_net") or 0.0) for lin in linies_out), 2)

    factura_vinc_id: Optional[str] = None
    factura_vinc_num: Optional[str] = None
    if not is_enginyer and albara.numero_albara:
        facs = (
            await db.execute(
                select(FacturaProveidor).where(
                    FacturaProveidor.empresa_id == emp_uuid,
                    FacturaProveidor.proveidor_id == prov.id,
                )
            )
        ).scalars().all()
        num_up = albara.numero_albara.strip().upper()
        for f in facs:
            toks = [t.strip().upper() for t in (f.albara_numero or "").replace(";", ",").split(",") if t.strip()]
            if num_up in toks:
                factura_vinc_id = str(f.id)
                factura_vinc_num = f.numero_factura
                break

    return {
        "id": str(albara.id),
        "proveidor_id": str(prov.id),
        "proveidor_nom": prov.rao_social,
        "proveidor_nif": prov.nif,
        "numero_albara": albara.numero_albara,
        "data_albara": albara.data_albara.isoformat() if albara.data_albara else None,
        "estat": albara.estat,
        "import_total": None if is_enginyer else round(import_total_real, 2),
        "notes": albara.notes,
        "facturat": factura_vinc_num is not None,
        "factura_id": None if is_enginyer else factura_vinc_id,
        "factura_numero": None if is_enginyer else factura_vinc_num,
        "es_pagable": False,
        "avis_comptable": "Els albarans no es paguen directament; passen a pagament quan s'emet i vincula la factura del proveïdor.",
        "linies": linies_out,
    }


@router.get(
    "/{proveidor_id}/factures/{factura_id}",
    response_model=FacturaProveidorResponseDTO,
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def obtenir_detall_factura_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    factura_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> FacturaProveidorResponseDTO:
    """Retorna el detall complet d'una factura de proveïdor (línies, imports, pagament i albarans vinculats). Només BOSS/SECRETARIA."""
    emp_uuid = _resolve_emp_uuid(request, claims)

    row = (
        await db.execute(
            select(FacturaProveidor, Proveidor)
            .join(Proveidor, FacturaProveidor.proveidor_id == Proveidor.id)
            .where(
                FacturaProveidor.id == factura_id,
                FacturaProveidor.proveidor_id == proveidor_id,
                FacturaProveidor.empresa_id == emp_uuid,
            )
        )
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Factura de proveïdor no trobada")
    factura, prov = row
    linies = await EconomicSuiteService.carregar_linies_factura_proveidor(db, emp_uuid, factura)
    return EconomicSuiteService._serialitzar_factura_proveidor_dto(factura, prov, linies)


@router.get(
    "/{proveidor_id}/factures/{factura_id}/pdf",
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def descarregar_pdf_factura_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    factura_id: uuid.UUID,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Response:
    """Descarrega el PDF adjunt d'una factura de proveïdor des del disc sobirà (si existeix)."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    factura = (
        await db.execute(
            select(FacturaProveidor).where(
                FacturaProveidor.id == factura_id,
                FacturaProveidor.proveidor_id == proveidor_id,
                FacturaProveidor.empresa_id == emp_uuid,
            )
        )
    ).scalars().first()
    if not factura:
        raise HTTPException(status_code=404, detail="Factura de proveïdor no trobada")
    if not factura.fitxer_pdf_path:
        raise HTTPException(status_code=404, detail="Aquesta factura no té cap PDF adjunt")

    return await SovereignStorageGateway.servir_fitxer(
        db,
        emp_uuid,
        factura.fitxer_pdf_path,
        media_type="application/pdf",
        disposition="inline",
    )


@router.patch(
    "/{proveidor_id}/factures/{factura_id}/pagament",
    response_model=FacturaProveidorResponseDTO,
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA"]))],
)
async def registrar_pagament_factura_des_de_proveidor(
    request: Request,
    proveidor_id: uuid.UUID,
    factura_id: uuid.UUID,
    payload: FacturaProveidorPagamentRequestDTO,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> FacturaProveidorResponseDTO:
    """Marca una factura de proveïdor com a PAGADA, PARCIAL o PENDENT des de la Fitxa 360° del proveïdor."""
    emp_uuid = _resolve_emp_uuid(request, claims)
    rol = str(claims.get("rol", "BOSS")).upper()
    raw_uid = claims.get("sub") or claims.get("user_id")
    try:
        usuari_id = uuid.UUID(str(raw_uid))
    except Exception:
        usuari_id = uuid.uuid4()

    return await EconomicSuiteService.registrar_pagament_factura_proveidor(
        db=db,
        empresa_id=emp_uuid,
        usuari_id=usuari_id,
        factura_id=factura_id,
        payload=payload,
        proveidor_id=proveidor_id,
        rol=rol,
    )
