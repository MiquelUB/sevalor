"""Endpoints per a la gestió completa de Pressupostos, plantilla HTML/PDF WeasyPrint, edició prèvia i enviament multi-canal."""

import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context
from app.core.security import get_current_user_claims, require_roles
from app.models.models import (
    Article,
    Client,
    EinaCustodia,
    Empresa,
    EstocMagatzem,
    Finca,
    FullaPicking,
    LiniaPicking,
    OrdreTreball,
    OrdreTreballOperari,
    Pressupost,
    SlotJornada,
    Usuari,
    Vehicle,
)
from app.services.barema_service import obtenir_barema_empresa
from app.services.flota_service import JERARQUIA_CARNETS, validar_permis_conduir
from app.services.geocoding_service import geocodificar_adreca
from app.services.picking_stock_service import _resoldre_pmp_article
from app.services.pressupost_service import (
    DEFAULT_VALIDESA_DIES,
    calcular_totals_pressupost_complet,
    carregar_detalls_pressupostos_map,
    construir_acceptacio_url,
    construir_mailto_url,
    desar_detalls_pressupost_disc,
    enviar_pressupost_email_smtp,
    extreure_contacte_fallback,
    generar_pdf_pressupost_bytes,
    generar_token_acceptacio_pressupost,
    parsejar_adreca_fiscal,
    renderitzar_html_pressupost,
)
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.telegram_service import telegram_service

logger = logging.getLogger("sevalor.pressupostos")

router = APIRouter(
    prefix="/gestio/pressupostos",
    tags=["Gestió Pressupostos i Telegram"],
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"]))],
)


# ---------------------------------------------------------------------------
# DTOs / Esquemes Pydantic
# ---------------------------------------------------------------------------


class PressupostLiniaIn(BaseModel):
    article_id: Optional[uuid.UUID] = None
    vehicle_id: Optional[uuid.UUID] = None
    eina_id: Optional[uuid.UUID] = None
    operari_id: Optional[uuid.UUID] = None
    seccio: Optional[str] = Field(None, max_length=120)
    tipus_linia: str = Field(default="ALTRE", max_length=30)
    concepte: str = Field(..., min_length=1, max_length=200)
    detall: Optional[str] = Field(None, max_length=600)
    quantitat: float = Field(default=1.0, gt=0)
    preu_unitari: float = Field(default=0.0, ge=0.0)
    descompte_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    tipus_iva: float = Field(default=21.0, ge=0.0, le=100.0)


class PressupostLiniaOut(BaseModel):
    article_id: Optional[str] = None
    vehicle_id: Optional[str] = None
    eina_id: Optional[str] = None
    operari_id: Optional[str] = None
    seccio: Optional[str] = None
    tipus_linia: str = "ALTRE"
    concepte: str
    detall: Optional[str] = None
    quantitat: float = 1.0
    preu_unitari: float = 0.0
    descompte_pct: float = 0.0
    tipus_iva: float = 21.0
    subtotal: float = 0.0


class EinaAssignadaIn(BaseModel):
    id: Optional[uuid.UUID] = None
    nom: Optional[str] = Field(None, max_length=200)
    model: Optional[str] = Field(None, max_length=120)
    numero_serie: Optional[str] = Field(None, max_length=120)
    quantitat: float = Field(default=1.0, gt=0)
    unitat: str = Field(default="ut", max_length=20)
    cost_eur: Optional[float] = Field(default=None, ge=0.0)


class EinaResumOut(BaseModel):
    id: str
    nom: str
    model: Optional[str] = None
    numero_serie: Optional[str] = None
    quantitat: float = 1.0
    unitat: str = "ut"
    cost_eur: Optional[float] = None


class VehicleDesplacamentSlotIn(BaseModel):
    vehicle_id: Optional[uuid.UUID] = None
    vehicle_nom: Optional[str] = Field(None, max_length=200)
    km: Optional[float] = Field(None, ge=0.0)
    preu_km: Optional[float] = Field(None, ge=0.0)
    import_fix: Optional[float] = Field(None, ge=0.0)
    hores: Optional[float] = Field(None, ge=0.0)
    preu_hora: Optional[float] = Field(None, ge=0.0)


class VehicleDesplacamentSlotOut(BaseModel):
    vehicle_id: Optional[str] = None
    vehicle_nom: Optional[str] = None
    km: Optional[float] = None
    preu_km: Optional[float] = None
    import_fix: Optional[float] = None
    hores: Optional[float] = None
    preu_hora: Optional[float] = None


class OperariImputacioOut(BaseModel):
    id: str
    nom: str
    cognoms: str = ""
    nom_complet: str
    rol: str
    especialitat: Optional[str] = None
    cost_hora_eur: Optional[float] = None


class PressupostCreate(BaseModel):
    client_id: uuid.UUID
    numero: str = Field(..., max_length=30)
    total: float = Field(default=0.00, ge=0.0)
    titol: Optional[str] = Field(None, max_length=200)
    descripcio: Optional[str] = None
    data_pressupost: Optional[date] = None
    validesa_dies: int = Field(default=DEFAULT_VALIDESA_DIES, ge=1, le=365)
    referencia_client: Optional[str] = Field(None, max_length=120)
    elaborat_per: Optional[str] = Field(None, max_length=150)

    # Dades de client autocompletables i editables per a aquest pressupost
    client_codi: Optional[str] = Field(None, max_length=30)
    client_rao_social: Optional[str] = Field(None, max_length=200)
    client_nif: Optional[str] = Field(None, max_length=30)
    client_adreca: Optional[str] = Field(None, max_length=300)
    client_codi_postal: Optional[str] = Field(None, max_length=15)
    client_poblacio: Optional[str] = Field(None, max_length=100)
    client_provincia: Optional[str] = Field(None, max_length=100)
    client_persona_contacte: Optional[str] = Field(None, max_length=150)
    client_dades_contacte: Optional[str] = Field(None, max_length=500)
    client_email: Optional[str] = Field(None, max_length=200)
    client_telefon: Optional[str] = Field(None, max_length=40)

    # Ubicació i recursos operatius
    finca_id: Optional[uuid.UUID] = None
    adreca_obra: Optional[str] = Field(None, max_length=300)
    vehicle_id: Optional[uuid.UUID] = None
    vehicle_nom: Optional[str] = Field(None, max_length=200)
    eines_ids: List[uuid.UUID] = Field(default_factory=list)
    eines_assignades: Optional[List[EinaAssignadaIn]] = None
    desplacament_km: Optional[float] = Field(None, ge=0.0)
    desplacament_preu_km: Optional[float] = Field(None, ge=0.0)
    desplacament_import_fix: Optional[float] = Field(None, ge=0.0)
    desplacament_hores: Optional[float] = Field(None, ge=0.0)
    desplacament_preu_hora: Optional[float] = Field(None, ge=0.0)
    vehicles_desplacaments: Optional[List[VehicleDesplacamentSlotIn]] = None

    # Econòmics, condicions i notes (plantilla oficial)
    descompte_global_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    forma_pagament: Optional[str] = Field(None, max_length=200)
    percentatge_acompte: float = Field(default=0.0, ge=0.0, le=100.0)
    termini_execucio: Optional[str] = Field(None, max_length=200)
    notes_exclusions: Optional[str] = None
    mencio_legal: Optional[str] = None
    nom_signant_client: Optional[str] = Field(None, max_length=150)

    linies: Optional[List[PressupostLiniaIn]] = None
    autocompletar_tarifes_ot: bool = False


class PressupostUpdate(BaseModel):
    client_id: Optional[uuid.UUID] = None
    numero: Optional[str] = Field(None, max_length=30)
    titol: Optional[str] = Field(None, max_length=200)
    descripcio: Optional[str] = None
    data_pressupost: Optional[date] = None
    validesa_dies: Optional[int] = Field(None, ge=1, le=365)
    referencia_client: Optional[str] = Field(None, max_length=120)
    elaborat_per: Optional[str] = Field(None, max_length=150)

    client_codi: Optional[str] = Field(None, max_length=30)
    client_rao_social: Optional[str] = Field(None, max_length=200)
    client_nif: Optional[str] = Field(None, max_length=30)
    client_adreca: Optional[str] = Field(None, max_length=300)
    client_codi_postal: Optional[str] = Field(None, max_length=15)
    client_poblacio: Optional[str] = Field(None, max_length=100)
    client_provincia: Optional[str] = Field(None, max_length=100)
    client_persona_contacte: Optional[str] = Field(None, max_length=150)
    client_dades_contacte: Optional[str] = Field(None, max_length=500)
    client_email: Optional[str] = Field(None, max_length=200)
    client_telefon: Optional[str] = Field(None, max_length=40)

    finca_id: Optional[uuid.UUID] = None
    adreca_obra: Optional[str] = Field(None, max_length=300)
    vehicle_id: Optional[uuid.UUID] = None
    vehicle_nom: Optional[str] = Field(None, max_length=200)
    eines_ids: Optional[List[uuid.UUID]] = None
    eines_assignades: Optional[List[EinaAssignadaIn]] = None
    desplacament_km: Optional[float] = Field(None, ge=0.0)
    desplacament_preu_km: Optional[float] = Field(None, ge=0.0)
    desplacament_import_fix: Optional[float] = Field(None, ge=0.0)
    desplacament_hores: Optional[float] = Field(None, ge=0.0)
    desplacament_preu_hora: Optional[float] = Field(None, ge=0.0)
    vehicles_desplacaments: Optional[List[VehicleDesplacamentSlotIn]] = None

    descompte_global_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    forma_pagament: Optional[str] = Field(None, max_length=200)
    percentatge_acompte: Optional[float] = Field(None, ge=0.0, le=100.0)
    termini_execucio: Optional[str] = Field(None, max_length=200)
    notes_exclusions: Optional[str] = None
    mencio_legal: Optional[str] = None
    nom_signant_client: Optional[str] = Field(None, max_length=150)

    total: Optional[float] = Field(None, ge=0.0)
    linies: Optional[List[PressupostLiniaIn]] = None
    autocompletar_tarifes_ot: bool = False


class PressupostEnviarEmailRequest(BaseModel):
    email_destinatari: Optional[str] = Field(None, max_length=200)
    assumpte: Optional[str] = Field(None, max_length=255)
    missatge: Optional[str] = None


class PressupostRegistrarEnviamentRequest(BaseModel):
    canal: str = Field(..., max_length=30)  # WHATSAPP, ENLLAC, EMAIL_MANUAL
    destinatari: Optional[str] = Field(None, max_length=200)


class PressupostConvertirPickingLiniaIn(BaseModel):
    article_id: uuid.UUID
    quantitat_prevista: float = Field(..., gt=0)
    magatzem_id: Optional[uuid.UUID] = None


class PressupostConvertirOTRequest(BaseModel):
    codi: Optional[str] = Field(None, max_length=20)
    titol: Optional[str] = Field(None, max_length=200)
    descripcio: Optional[str] = None
    adreca: Optional[str] = Field(None, max_length=255)
    finca_id: Optional[uuid.UUID] = None
    planol_id: Optional[uuid.UUID] = None
    data_planificacio: Optional[date] = None
    hores_previstes: Optional[float] = Field(None, ge=0.0)
    hora_inici_prevista: Optional[datetime] = None
    hora_fi_prevista: Optional[datetime] = None
    preu_venda_hora_aplicat: Optional[float] = Field(None, ge=0.0)
    cap_de_colla_id: Optional[uuid.UUID] = None
    operaris_ids: Optional[List[uuid.UUID]] = None
    vehicle_id: Optional[uuid.UUID] = None
    km_imputats: Optional[int] = Field(None, ge=0)
    eina_ids: Optional[List[uuid.UUID]] = None
    magatzem_id: Optional[uuid.UUID] = None
    linies_picking: Optional[List[PressupostConvertirPickingLiniaIn]] = None
    latitud: Optional[float] = None
    longitud: Optional[float] = None
    forcar_si_pendent: bool = False


class GenerarPressupostIABody(BaseModel):
    prompt: Optional[str] = Field(None, max_length=2000)
    titol: Optional[str] = Field(None, max_length=200)
    descripcio: Optional[str] = Field(None, max_length=1800)
    client_id: Optional[uuid.UUID] = None
    finca_id: Optional[uuid.UUID] = None
    adreca_obra: Optional[str] = Field(None, max_length=300)
    data_prevista: Optional[date] = None


class PressupostResponse(BaseModel):
    id: uuid.UUID
    empresa_id: uuid.UUID
    client_id: uuid.UUID
    client_codi: Optional[str] = None
    client_nom: Optional[str] = None
    client_rao_social: Optional[str] = None
    client_nif: Optional[str] = None
    client_adreca: Optional[str] = None
    client_codi_postal: Optional[str] = None
    client_poblacio: Optional[str] = None
    client_provincia: Optional[str] = None
    client_persona_contacte: Optional[str] = None
    client_dades_contacte: Optional[str] = None
    client_email: Optional[str] = None
    client_telefon: Optional[str] = None
    client_te_telegram: bool = False

    numero: str
    titol: Optional[str] = None
    descripcio: Optional[str] = None
    data_pressupost: Optional[str] = None
    validesa_dies: int = DEFAULT_VALIDESA_DIES
    referencia_client: Optional[str] = None
    elaborat_per: Optional[str] = None

    finca_id: Optional[str] = None
    adreca_obra: Optional[str] = None
    vehicle_id: Optional[str] = None
    vehicle_nom: Optional[str] = None
    eines_ids: List[str] = Field(default_factory=list)
    eines_resum: List[EinaResumOut] = Field(default_factory=list)
    desplacament_km: Optional[float] = None
    desplacament_preu_km: Optional[float] = None
    desplacament_import_fix: Optional[float] = None
    desplacament_hores: Optional[float] = None
    desplacament_preu_hora: Optional[float] = None
    vehicles_desplacaments: List[VehicleDesplacamentSlotOut] = Field(default_factory=list)

    subtotal_brut: float = 0.0
    descompte_global_pct: float = 0.0
    descompte_global_import: float = 0.0
    base_imposable: float = 0.0
    quota_iva: float = 0.0
    total: float

    forma_pagament: Optional[str] = None
    percentatge_acompte: float = 0.0
    import_acompte: float = 0.0
    termini_execucio: Optional[str] = None
    notes_exclusions: Optional[str] = None
    mencio_legal: Optional[str] = None
    nom_signant_client: Optional[str] = None

    estat: str
    token_signatura: Optional[str] = None
    canal_enviament: Optional[str] = None
    email_destinatari: Optional[str] = None
    data_enviament: Optional[str] = None
    acceptacio_url: Optional[str] = None
    ordre_treball_id: Optional[str] = None
    motiu_canvis_client: Optional[str] = None
    linies: List[PressupostLiniaOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Helpers de serialització i resolució de recursos
# ---------------------------------------------------------------------------


def _resolve_origin(request: Optional[Request]) -> Optional[str]:
    if not request:
        return None
    origin = request.headers.get("origin")
    if origin:
        return origin
    xf_host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    xf_proto = request.headers.get("x-forwarded-proto") or "https"
    if xf_host and not xf_host.startswith("test"):
        return f"{xf_proto}://{xf_host}"
    return None


async def _resoldre_nom_elaborador(
    db: AsyncSession, empresa_id: uuid.UUID, claims: Dict[str, Any]
) -> Optional[str]:
    sub = claims.get("sub")
    if not sub:
        return None
    try:
        u_id = uuid.UUID(str(sub))
    except ValueError:
        return None
    u = (
        await db.execute(select(Usuari).where(Usuari.id == u_id, Usuari.empresa_id == empresa_id))
    ).scalar_one_or_none()
    if not u:
        return None
    nom_complet = f"{u.nom or ''} {u.cognoms or ''}".strip()
    return nom_complet or u.email or None


async def _resoldre_vehicle_nom(
    db: AsyncSession, empresa_id: uuid.UUID, vehicle_id: Optional[uuid.UUID], fallback_nom: Optional[str]
) -> Optional[str]:
    if not vehicle_id:
        return (fallback_nom or "").strip() or None
    veh = (
        await db.execute(
            select(Vehicle).where(Vehicle.id == vehicle_id, Vehicle.empresa_id == empresa_id)
        )
    ).scalar_one_or_none()
    if not veh:
        return (fallback_nom or "").strip() or None
    parts = [p for p in [veh.matricula, veh.marca, veh.model] if p and str(p).strip()]
    return " · ".join(parts) if parts else (fallback_nom or "").strip() or None


async def _resoldre_eines_resum(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    eines_ids: List[uuid.UUID],
    eines_assignades: Optional[List[EinaAssignadaIn]] = None,
) -> tuple[List[str], List[Dict[str, Any]]]:
    """Resol l'inventari d'eines seleccionades preservant quantitat, unitat i cost assignat (€)."""
    all_uuids: List[uuid.UUID] = list(eines_ids or [])
    if eines_assignades:
        for ea in eines_assignades:
            if ea.id and ea.id not in all_uuids:
                all_uuids.append(ea.id)

    by_id: Dict[uuid.UUID, EinaCustodia] = {}
    if all_uuids:
        rows = (
            await db.execute(
                select(EinaCustodia).where(
                    EinaCustodia.empresa_id == empresa_id,
                    EinaCustodia.id.in_(all_uuids),
                )
            )
        ).scalars().all()
        by_id = {e.id: e for e in rows}

    out: List[Dict[str, Any]] = []
    seen_ids: List[str] = []

    if eines_assignades is not None:
        for idx, ea in enumerate(eines_assignades):
            eina_db = by_id.get(ea.id) if ea.id else None
            e_id = str(ea.id) if ea.id else f"custom-{idx + 1}"
            nom = (ea.nom or (eina_db.nom if eina_db else "") or "").strip()
            if not nom:
                continue
            if ea.id:
                seen_ids.append(str(ea.id))
            out.append(
                {
                    "id": e_id,
                    "nom": nom,
                    "model": (ea.model or (eina_db.model if eina_db else None)),
                    "numero_serie": (
                        ea.numero_serie or (eina_db.numero_serie if eina_db else None)
                    ),
                    "quantitat": float(ea.quantitat or 1.0),
                    "unitat": (ea.unitat or "ut").strip()[:20] or "ut",
                    "cost_eur": float(ea.cost_eur) if ea.cost_eur is not None else None,
                }
            )
        return seen_ids, out

    for eid in all_uuids:
        eina = by_id.get(eid)
        if eina:
            seen_ids.append(str(eina.id))
            out.append(
                {
                    "id": str(eina.id),
                    "nom": eina.nom,
                    "model": eina.model,
                    "numero_serie": eina.numero_serie,
                    "quantitat": 1.0,
                    "unitat": "ut",
                    "cost_eur": None,
                }
            )
    return seen_ids, out


async def _resoldre_vehicles_desplacaments(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    slots: Optional[List[VehicleDesplacamentSlotIn]],
) -> List[Dict[str, Any]]:
    if not slots:
        return []
    out: List[Dict[str, Any]] = []
    for sl in slots:
        v_nom = await _resoldre_vehicle_nom(db, empresa_id, sl.vehicle_id, sl.vehicle_nom)
        if not any(
            x is not None
            for x in (
                sl.vehicle_id,
                v_nom,
                sl.km,
                sl.preu_km,
                sl.import_fix,
                sl.hores,
                sl.preu_hora,
            )
        ):
            continue
        out.append(
            {
                "vehicle_id": str(sl.vehicle_id) if sl.vehicle_id else None,
                "vehicle_nom": v_nom,
                "km": sl.km,
                "preu_km": sl.preu_km,
                "import_fix": sl.import_fix,
                "hores": sl.hores,
                "preu_hora": sl.preu_hora,
            }
        )
    return out


async def _carregar_logotip_empresa_safe(
    db: AsyncSession, empresa: Optional[Empresa]
) -> tuple[Optional[bytes], str]:
    if not empresa or not empresa.logotip_path:
        return None, "image/png"
    try:
        content, filename = await SovereignStorageGateway.obtenir_bytes_fitxer(
            db=db, empresa_id=empresa.id, fitxer_path=empresa.logotip_path
        )
        if content:
            lower = (filename or "").lower()
            mime = "image/png"
            if lower.endswith((".jpg", ".jpeg")):
                mime = "image/jpeg"
            elif lower.endswith(".webp"):
                mime = "image/webp"
            elif lower.endswith(".svg"):
                mime = "image/svg+xml"
            return bytes(content), mime
    except Exception:
        pass
    return None, "image/png"


def _construir_snapshot_client(
    client: Optional[Client], dades: PressupostCreate | PressupostUpdate, existing: Optional[Dict[str, Any]] = None
) -> Dict[str, Optional[str]]:
    ext = existing or {}

    def pick(field: str, client_attr: str) -> Optional[str]:
        val = getattr(dades, field, None)
        if val is not None:
            return str(val).strip() or None
        if field in ext and ext.get(field) is not None:
            return str(ext[field]).strip() or None
        if client is not None:
            c_val = getattr(client, client_attr, None)
            if c_val is not None:
                return str(c_val).strip() or None
        return None

    raw_adr = pick("client_adreca", "adreca_fiscal")
    raw_cp = pick("client_codi_postal", "codi_postal")
    raw_pob = pick("client_poblacio", "poblacio")
    raw_prov = pick("client_provincia", "provincia")
    parsed_adr = parsejar_adreca_fiscal(raw_adr, raw_cp, raw_pob, raw_prov)

    dades_contacte = pick("client_dades_contacte", "dades_contacte")
    em_fb, tel_fb = extreure_contacte_fallback(
        pick("client_email", "email"),
        pick("client_telefon", "telefon"),
        dades_contacte,
    )

    return {
        "client_codi": pick("client_codi", "codi"),
        "client_rao_social": pick("client_rao_social", "rao_social"),
        "client_nif": pick("client_nif", "nif"),
        "client_adreca": parsed_adr["adreca"],
        "client_codi_postal": parsed_adr["codi_postal"],
        "client_poblacio": parsed_adr["poblacio"],
        "client_provincia": parsed_adr["provincia"],
        "client_persona_contacte": pick("client_persona_contacte", "persona_contacte"),
        "client_dades_contacte": dades_contacte,
        "client_email": em_fb,
        "client_telefon": tel_fb,
    }


def _serialitzar_pressupost(
    pressupost: Pressupost,
    client: Optional[Client],
    detalls: Dict[str, Any],
    origin: Optional[str],
    amagar_imports: bool = False,
) -> PressupostResponse:
    token = generar_token_acceptacio_pressupost(pressupost.empresa_id, pressupost.id)
    acceptacio_url = construir_acceptacio_url(origin, token)
    raw_linies = detalls.get("linies") or []
    linies_out = [
        PressupostLiniaOut(
            article_id=lin.get("article_id"),
            vehicle_id=lin.get("vehicle_id"),
            eina_id=lin.get("eina_id"),
            operari_id=lin.get("operari_id"),
            seccio=lin.get("seccio"),
            tipus_linia=str(lin.get("tipus_linia") or "ALTRE"),
            concepte=str(lin.get("concepte") or ""),
            detall=lin.get("detall"),
            quantitat=float(lin.get("quantitat") or 1.0),
            preu_unitari=0.0 if amagar_imports else float(lin.get("preu_unitari") or 0.0),
            descompte_pct=float(lin.get("descompte_pct") or 0.0),
            tipus_iva=float(lin.get("tipus_iva") if lin.get("tipus_iva") is not None else 21.0),
            subtotal=0.0 if amagar_imports else float(lin.get("subtotal") or 0.0),
        )
        for lin in raw_linies
    ]
    total_raw = float(pressupost.total) if pressupost.total is not None else 0.0
    total_val = 0.0 if amagar_imports else total_raw
    raw_base = detalls.get("base_imposable")
    base_val = 0.0 if amagar_imports else (float(raw_base) if raw_base is not None else total_raw)
    iva_val = 0.0 if amagar_imports else float(detalls.get("quota_iva") or 0.0)
    subtotal_brut_raw = detalls.get("subtotal_brut")
    subtotal_brut_val = (
        0.0
        if amagar_imports
        else (float(subtotal_brut_raw) if subtotal_brut_raw is not None else base_val)
    )
    dto_global_pct = float(detalls.get("descompte_global_pct") or 0.0)
    dto_global_imp = 0.0 if amagar_imports else float(detalls.get("descompte_global_import") or 0.0)
    pct_acompte = float(detalls.get("percentatge_acompte") or 0.0)
    imp_acompte = (
        0.0
        if amagar_imports
        else float(
            (Decimal(str(total_val)) * Decimal(str(pct_acompte)) / Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
    )

    eines_resum_out = [
        EinaResumOut(
            id=str(e.get("id") or ""),
            nom=str(e.get("nom") or ""),
            model=e.get("model"),
            numero_serie=e.get("numero_serie"),
            quantitat=float(e.get("quantitat") or 1.0),
            unitat=str(e.get("unitat") or "ut"),
            cost_eur=(
                None
                if amagar_imports or e.get("cost_eur") is None
                else float(e["cost_eur"])
            ),
        )
        for e in (detalls.get("eines_resum") or [])
        if isinstance(e, dict) and e.get("nom")
    ]

    raw_slots = detalls.get("vehicles_desplacaments") or []
    vehicles_slots_out = [
        VehicleDesplacamentSlotOut(
            vehicle_id=str(sl["vehicle_id"]) if sl.get("vehicle_id") else None,
            vehicle_nom=sl.get("vehicle_nom"),
            km=sl.get("km"),
            preu_km=None if amagar_imports else sl.get("preu_km"),
            import_fix=None if amagar_imports else sl.get("import_fix"),
            hores=sl.get("hores"),
            preu_hora=None if amagar_imports else sl.get("preu_hora"),
        )
        for sl in raw_slots
        if isinstance(sl, dict)
    ]

    cli_codi = detalls.get("client_codi") or (getattr(client, "codi", None) if client else None)
    cli_rao = detalls.get("client_rao_social") or (client.rao_social if client else None)
    cli_dades_contacte = detalls.get("client_dades_contacte") or (
        getattr(client, "dades_contacte", None) if client else None
    )
    cli_email, cli_tel = extreure_contacte_fallback(
        detalls.get("client_email") or (client.email if client else None),
        detalls.get("client_telefon") or (client.telefon if client else None),
        cli_dades_contacte,
    )
    parsed_adr = parsejar_adreca_fiscal(
        detalls.get("client_adreca") or (client.adreca_fiscal if client else None),
        detalls.get("client_codi_postal") or (getattr(client, "codi_postal", None) if client else None),
        detalls.get("client_poblacio") or (getattr(client, "poblacio", None) if client else None),
        detalls.get("client_provincia") or (getattr(client, "provincia", None) if client else None),
    )

    return PressupostResponse(
        id=pressupost.id,
        empresa_id=pressupost.empresa_id,
        client_id=pressupost.client_id,
        client_codi=cli_codi,
        client_nom=cli_rao,
        client_rao_social=cli_rao,
        client_nif=detalls.get("client_nif") or (client.nif if client else None),
        client_adreca=parsed_adr["adreca"],
        client_codi_postal=parsed_adr["codi_postal"],
        client_poblacio=parsed_adr["poblacio"],
        client_provincia=parsed_adr["provincia"],
        client_persona_contacte=detalls.get("client_persona_contacte")
        or (getattr(client, "persona_contacte", None) if client else None),
        client_dades_contacte=cli_dades_contacte,
        client_email=cli_email,
        client_telefon=cli_tel,
        client_te_telegram=bool(
            client and client.telegram_chat_id and client.estat_canal_telegram == "ACTIU"
        ),
        numero=pressupost.numero,
        titol=detalls.get("titol"),
        descripcio=detalls.get("descripcio"),
        data_pressupost=detalls.get("data_pressupost")
        or (pressupost.created_at.date().isoformat() if pressupost.created_at else None),
        validesa_dies=int(detalls.get("validesa_dies") or DEFAULT_VALIDESA_DIES),
        referencia_client=detalls.get("referencia_client") or cli_codi,
        elaborat_per=detalls.get("elaborat_per"),
        finca_id=detalls.get("finca_id"),
        adreca_obra=detalls.get("adreca_obra"),
        vehicle_id=detalls.get("vehicle_id"),
        vehicle_nom=detalls.get("vehicle_nom"),
        eines_ids=[str(x) for x in (detalls.get("eines_ids") or [])],
        eines_resum=eines_resum_out,
        desplacament_km=detalls.get("desplacament_km"),
        desplacament_preu_km=detalls.get("desplacament_preu_km"),
        desplacament_import_fix=detalls.get("desplacament_import_fix"),
        desplacament_hores=detalls.get("desplacament_hores"),
        desplacament_preu_hora=detalls.get("desplacament_preu_hora"),
        vehicles_desplacaments=vehicles_slots_out,
        subtotal_brut=subtotal_brut_val,
        descompte_global_pct=dto_global_pct,
        descompte_global_import=dto_global_imp,
        base_imposable=base_val,
        quota_iva=iva_val,
        total=total_val,
        forma_pagament=detalls.get("forma_pagament"),
        percentatge_acompte=pct_acompte,
        import_acompte=imp_acompte,
        termini_execucio=detalls.get("termini_execucio"),
        notes_exclusions=detalls.get("notes_exclusions"),
        mencio_legal=detalls.get("mencio_legal"),
        nom_signant_client=detalls.get("nom_signant_client"),
        estat=pressupost.estat,
        token_signatura=pressupost.token_signatura,
        canal_enviament=detalls.get("canal_enviament"),
        email_destinatari=detalls.get("email_destinatari"),
        data_enviament=detalls.get("data_enviament"),
        acceptacio_url=acceptacio_url,
        ordre_treball_id=detalls.get("ordre_treball_id"),
        motiu_canvis_client=detalls.get("motiu_canvis_client"),
        linies=linies_out,
        created_at=pressupost.created_at,
        updated_at=pressupost.updated_at,
    )


async def _carregar_pressupost_i_client(
    db: AsyncSession, empresa_id: uuid.UUID, pressupost_id: uuid.UUID
) -> tuple[Pressupost, Optional[Client]]:
    stmt = select(Pressupost).where(
        Pressupost.id == pressupost_id, Pressupost.empresa_id == empresa_id
    )
    pressupost = (await db.execute(stmt)).scalars().first()
    if not pressupost:
        raise HTTPException(status_code=404, detail="Pressupost no trobat.")
    cli = (
        await db.execute(
            select(Client).where(Client.id == pressupost.client_id, Client.empresa_id == empresa_id)
        )
    ).scalars().first()
    return pressupost, cli


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/seguent-numero")
async def obtenir_seguent_numero_pressupost(
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
) -> Dict[str, Any]:
    """Proposa el següent número correlatiu de pressupost de l'exercici actual (ex: P-2026/001)."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)
    any_actual = date.today().year
    prefix = f"P-{any_actual}/"

    rows = (
        await db.execute(
            select(Pressupost.numero).where(
                Pressupost.empresa_id == empresa_id,
                Pressupost.numero.like(f"{prefix}%"),
            )
        )
    ).scalars().all()

    max_seq = 0
    for num in rows:
        m = re.search(r"/(\d+)$", str(num or ""))
        if m:
            max_seq = max(max_seq, int(m.group(1)))

    seguent = f"{prefix}{max_seq + 1:03d}"
    elaborat_per = await _resoldre_nom_elaborador(db, empresa_id, claims)
    return {
        "numero": seguent,
        "any": any_actual,
        "sequencia": max_seq + 1,
        "elaborat_per": elaborat_per,
    }


@router.get("/operaris-imputacio", response_model=List[OperariImputacioOut])
async def llistar_operaris_imputacio_pressupost(
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
) -> List[OperariImputacioOut]:
    """Llista operaris i tècnics actius amb el seu 'Cost/Hora Imputació d'Obra (€/h)' per imputar mà d'obra al pressupost."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)
    rol_caller = str(claims.get("rol") or "").upper()
    amagar_cost_intern = rol_caller == "ENGINYER"

    stmt = (
        select(Usuari)
        .where(
            Usuari.empresa_id == empresa_id,
            Usuari.rol.in_(["OPERARI", "CAP_DE_COLLA", "ENGINYER", "BOSS"]),
            Usuari.estat == "ACTIU",
        )
        .order_by(Usuari.nom.asc(), Usuari.cognoms.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    out: List[OperariImputacioOut] = []
    for u in rows:
        nom_complet = f"{u.nom or ''} {u.cognoms or ''}".strip() or (u.email or "Operari")
        cost_val: Optional[float] = (
            None
            if amagar_cost_intern
            else (float(u.cost_hora_eur) if u.cost_hora_eur is not None else None)
        )
        out.append(
            OperariImputacioOut(
                id=str(u.id),
                nom=u.nom or "",
                cognoms=u.cognoms or "",
                nom_complet=nom_complet,
                rol=u.rol or "OPERARI",
                especialitat=u.especialitat,
                cost_hora_eur=cost_val,
            )
        )
    return out


@router.get("", response_model=List[PressupostResponse])
async def llistar_pressupostos(
    request: Request,
    client_id: Optional[uuid.UUID] = Query(None),
    estat: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Llista els pressupostos de l'empresa amb detall complet i estat d'enviament."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)
    amagar_imports = False

    stmt = select(Pressupost).where(Pressupost.empresa_id == empresa_id)
    if client_id:
        stmt = stmt.where(Pressupost.client_id == client_id)
    if estat:
        stmt = stmt.where(Pressupost.estat == estat.upper())
    stmt = stmt.order_by(Pressupost.created_at.desc())

    rows = list((await db.execute(stmt)).scalars().all())
    cli_ids = list({p.client_id for p in rows})
    cli_map: Dict[uuid.UUID, Client] = {}
    if cli_ids:
        cli_rows = (
            await db.execute(
                select(Client).where(Client.empresa_id == empresa_id, Client.id.in_(cli_ids))
            )
        ).scalars().all()
        cli_map = {c.id: c for c in cli_rows}

    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    origin = _resolve_origin(request)
    return [
        _serialitzar_pressupost(
            p,
            cli_map.get(p.client_id),
            detalls_map.get(str(p.id), {}),
            origin,
            amagar_imports=amagar_imports,
        )
        for p in rows
    ]


async def _autocompletar_linies_i_tarifes_ot(
    *,
    db: AsyncSession,
    empresa_id: uuid.UUID,
    linies_dicts: List[Dict[str, Any]],
    eff_vehicle_id: Optional[uuid.UUID],
    vehicle_nom: Optional[str],
    eff_desp_km: Optional[float],
    eff_desp_pkm: Optional[float],
    eff_desp_fix: Optional[float],
    vehicles_slots: List[Dict[str, Any]],
    eines_resum: List[Dict[str, Any]],
) -> tuple[
    List[Dict[str, Any]],
    Optional[float],
    Optional[float],
    List[Dict[str, Any]],
]:
    """Completa tarifes comercials (barema, PVP/marge article, vehicle km/tarifa diària i eines) quan es crea un pressupost des d'una OT."""
    barema = await obtenir_barema_empresa(db, empresa_id)
    preu_hora_std = float((barema or {}).get("preu_hora_standard_eur") or 0.0)
    suplement_desp = float((barema or {}).get("suplement_desplacament_eur") or 0.0)
    marge_mat_barema = float((barema or {}).get("marge_materials_defecte_pct") or 0.0)

    # Carregar articles i vehicles implicats en bloc
    art_ids: List[uuid.UUID] = []
    veh_ids: List[uuid.UUID] = []
    if eff_vehicle_id:
        veh_ids.append(eff_vehicle_id)
    for lin in linies_dicts:
        aid = _parse_uuid_safe(lin.get("article_id"))
        if aid and aid not in art_ids:
            art_ids.append(aid)
        vid = _parse_uuid_safe(lin.get("vehicle_id"))
        if vid and vid not in veh_ids:
            veh_ids.append(vid)

    arts_by_id: Dict[uuid.UUID, Article] = {}
    if art_ids:
        art_rows = (
            await db.execute(
                select(Article).where(Article.empresa_id == empresa_id, Article.id.in_(art_ids))
            )
        ).scalars().all()
        arts_by_id = {a.id: a for a in art_rows}

    vehs_by_id: Dict[uuid.UUID, Vehicle] = {}
    if veh_ids:
        veh_rows = (
            await db.execute(
                select(Vehicle).where(Vehicle.empresa_id == empresa_id, Vehicle.id.in_(veh_ids))
            )
        ).scalars().all()
        vehs_by_id = {v.id: v for v in veh_rows}

    def _pvp_article(art: Article) -> float:
        pvp = float(art.preu_venda or 0.0)
        if pvp > 0.0:
            return round(pvp, 2)
        cost = float(
            getattr(art, "pmp_actual", None)
            or getattr(art, "preu_cost_mitja", None)
            or art.preu_cost
            or 0.0
        )
        if cost > 0.0:
            marge = float(getattr(art, "marge_guanys", 0.0) or 0.0)
            marge_eff = marge if marge > 0.0 else marge_mat_barema
            return round(cost * (1.0 + marge_eff / 100.0), 2)
        return 0.0

    def _preu_km_vehicle(veh: Optional[Vehicle]) -> float:
        if eff_desp_pkm is not None and float(eff_desp_pkm) > 0.0:
            return round(float(eff_desp_pkm), 2)
        if veh is not None:
            p_exces = float(getattr(veh, "preu_km_exces_eur", 0.0) or 0.0)
            if p_exces > 0.0:
                return round(p_exces, 2)
        return 0.45

    has_desp_km_line = False
    has_desp_or_maq_line = False
    existing_eina_ids: set[str] = set()
    existing_eina_noms: set[str] = set()

    for lin in linies_dicts:
        tipus = str(lin.get("tipus_linia") or "").strip().upper()
        preu_u = float(lin.get("preu_unitari") or 0.0)

        if tipus == "MA_OBRA" and preu_u <= 0.0 and preu_hora_std > 0.0:
            lin["preu_unitari"] = preu_hora_std

        elif tipus == "MATERIAL":
            aid = _parse_uuid_safe(lin.get("article_id"))
            if aid and aid in arts_by_id and preu_u <= 0.0:
                pvp_res = _pvp_article(arts_by_id[aid])
                if pvp_res > 0.0:
                    lin["preu_unitari"] = pvp_res

        elif tipus in ("DESPLACAMENT", "MAQUINARIA"):
            has_desp_or_maq_line = True
            concepte_l = str(lin.get("concepte") or "").lower()
            vid = _parse_uuid_safe(lin.get("vehicle_id")) or eff_vehicle_id
            veh_lin = vehs_by_id.get(vid) if vid else None
            if tipus == "DESPLACAMENT" and (eff_desp_km or 0.0) > 0.0 and "suplement" not in concepte_l:
                has_desp_km_line = True
                if preu_u <= 0.0:
                    p_km = _preu_km_vehicle(veh_lin)
                    lin["preu_unitari"] = p_km
                    if eff_desp_pkm is None or float(eff_desp_pkm) <= 0.0:
                        eff_desp_pkm = p_km
            elif preu_u <= 0.0:
                tarifa_dia = float(getattr(veh_lin, "tarifa_diaria_eur", 0.0) or 0.0) if veh_lin else 0.0
                if tarifa_dia > 0.0:
                    lin["preu_unitari"] = round(tarifa_dia, 2)
                elif suplement_desp > 0.0:
                    lin["preu_unitari"] = round(suplement_desp, 2)

        elif tipus == "EINA":
            eid = str(lin.get("eina_id") or "").strip()
            if eid:
                existing_eina_ids.add(eid)
            c_nom = str(lin.get("concepte") or "").strip().lower()
            if c_nom:
                existing_eina_noms.add(c_nom)

    veh_main = vehs_by_id.get(eff_vehicle_id) if eff_vehicle_id else None
    km_val = float(eff_desp_km or 0.0)
    if km_val > 0.0 and not has_desp_km_line:
        p_km_eff = _preu_km_vehicle(veh_main)
        eff_desp_pkm = p_km_eff
        linies_dicts.append(
            {
                "vehicle_id": eff_vehicle_id,
                "seccio": "Desplaçament i vehicle",
                "tipus_linia": "DESPLACAMENT",
                "concepte": f"Desplaçament ({vehicle_nom})" if vehicle_nom else "Desplaçament i transport",
                "detall": f"{km_val:g} km a {p_km_eff:.2f} €/km",
                "quantitat": km_val,
                "preu_unitari": p_km_eff,
                "descompte_pct": 0.0,
                "tipus_iva": 21.0,
            }
        )
        has_desp_or_maq_line = True
        if eff_desp_fix is not None and float(eff_desp_fix) > 0.0:
            linies_dicts.append(
                {
                    "vehicle_id": eff_vehicle_id,
                    "seccio": "Desplaçament i vehicle",
                    "tipus_linia": "DESPLACAMENT",
                    "concepte": (
                        f"Suplement desplaçament ({vehicle_nom})"
                        if vehicle_nom
                        else "Suplement de desplaçament"
                    ),
                    "quantitat": 1.0,
                    "preu_unitari": round(float(eff_desp_fix), 2),
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                }
            )
    elif km_val <= 0.0 and not has_desp_or_maq_line and (eff_vehicle_id is not None or suplement_desp > 0.0):
        tarifa_dia = float(getattr(veh_main, "tarifa_diaria_eur", 0.0) or 0.0) if veh_main else 0.0
        imp_veh = (
            round(float(eff_desp_fix), 2)
            if (eff_desp_fix is not None and float(eff_desp_fix) > 0.0)
            else (round(tarifa_dia, 2) if tarifa_dia > 0.0 else round(suplement_desp, 2))
        )
        if imp_veh > 0.0:
            eff_desp_fix = imp_veh
            tipus_veh_lin = (
                "MAQUINARIA"
                if veh_main is not None and str(getattr(veh_main, "tipus", "") or "").upper() == "MAQUINARIA"
                else "DESPLACAMENT"
            )
            linies_dicts.append(
                {
                    "vehicle_id": eff_vehicle_id,
                    "seccio": "Desplaçament i vehicle",
                    "tipus_linia": tipus_veh_lin,
                    "concepte": (
                        f"Ús de vehicle / maquinària ({vehicle_nom})"
                        if vehicle_nom
                        else "Desplaçament tècnic"
                    ),
                    "quantitat": 1.0,
                    "preu_unitari": imp_veh,
                    "descompte_pct": 0.0,
                    "tipus_iva": 21.0,
                }
            )

    for e_item in eines_resum:
        e_id_str = str(e_item.get("id") or "").strip()
        e_nom = str(e_item.get("nom") or "").strip()
        if not e_nom:
            continue
        if e_id_str and e_id_str in existing_eina_ids:
            continue
        if any(e_nom.lower() in n for n in existing_eina_noms):
            continue
        e_uid = _parse_uuid_safe(e_id_str)
        e_qt = max(0.01, float(e_item.get("quantitat") or 1.0))
        e_cost = max(0.0, float(e_item.get("cost_eur") or 0.0))
        det_parts = [
            e_item.get("model"),
            f"S/N {e_item['numero_serie']}" if e_item.get("numero_serie") else None,
            f"Unitat: {e_item.get('unitat') or 'ut'}",
        ]
        linies_dicts.append(
            {
                "eina_id": e_uid,
                "seccio": "Eines i maquinària",
                "tipus_linia": "EINA",
                "concepte": f"Ús d'eina / maquinària: {e_nom}",
                "detall": " · ".join(str(p) for p in det_parts if p),
                "quantitat": e_qt,
                "preu_unitari": e_cost,
                "descompte_pct": 0.0,
                "tipus_iva": 21.0,
            }
        )

    if vehicles_slots:
        if eff_desp_pkm is not None and vehicles_slots[0].get("preu_km") is None and (vehicles_slots[0].get("km") or 0) > 0:
            vehicles_slots[0]["preu_km"] = eff_desp_pkm
        if eff_desp_fix is not None and vehicles_slots[0].get("import_fix") is None:
            vehicles_slots[0]["import_fix"] = eff_desp_fix
    elif eff_vehicle_id is not None or km_val > 0.0 or (eff_desp_fix is not None and float(eff_desp_fix) > 0.0):
        vehicles_slots = [
            {
                "vehicle_id": str(eff_vehicle_id) if eff_vehicle_id else None,
                "vehicle_nom": vehicle_nom,
                "km": km_val if km_val > 0.0 else None,
                "preu_km": eff_desp_pkm if km_val > 0.0 else None,
                "import_fix": eff_desp_fix,
                "hores": None,
                "preu_hora": None,
            }
        ]

    return linies_dicts, eff_desp_pkm, eff_desp_fix, vehicles_slots


@router.post("", response_model=PressupostResponse, status_code=status.HTTP_201_CREATED)
async def crear_pressupost(
    request: Request,
    dades: PressupostCreate,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Crea un nou pressupost en estat PENDENT amb tots els camps de la plantilla i recursos, sincronitzat al disc."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    stmt_c = select(Client).where(Client.id == dades.client_id, Client.empresa_id == empresa_id)
    client = (await db.execute(stmt_c)).scalars().first()
    if not client:
        raise HTTPException(
            status_code=404,
            detail="El client especificat no existeix o no pertany a la teva empresa.",
        )

    dup_num = (
        await db.execute(
            select(Pressupost.id).where(
                Pressupost.empresa_id == empresa_id,
                Pressupost.numero == dades.numero.strip(),
            )
        )
    ).first()
    if dup_num:
        raise HTTPException(
            status_code=400,
            detail=f"Ja existeix un pressupost amb el número '{dades.numero.strip()}'.",
        )

    elaborat_per = (dades.elaborat_per or "").strip() or await _resoldre_nom_elaborador(
        db, empresa_id, claims
    )
    vehicles_slots = await _resoldre_vehicles_desplacaments(
        db, empresa_id, dades.vehicles_desplacaments
    )
    first_slot = vehicles_slots[0] if vehicles_slots else None
    eff_vehicle_id = dades.vehicle_id or (
        uuid.UUID(first_slot["vehicle_id"])
        if first_slot and first_slot.get("vehicle_id")
        else None
    )
    vehicle_nom = await _resoldre_vehicle_nom(
        db,
        empresa_id,
        eff_vehicle_id,
        dades.vehicle_nom or (first_slot.get("vehicle_nom") if first_slot else None),
    )
    eff_desp_km = (
        dades.desplacament_km
        if dades.desplacament_km is not None
        else (first_slot.get("km") if first_slot else None)
    )
    eff_desp_pkm = (
        dades.desplacament_preu_km
        if dades.desplacament_preu_km is not None
        else (first_slot.get("preu_km") if first_slot else None)
    )
    eff_desp_fix = (
        dades.desplacament_import_fix
        if dades.desplacament_import_fix is not None
        else (first_slot.get("import_fix") if first_slot else None)
    )
    eff_desp_hores = (
        dades.desplacament_hores
        if dades.desplacament_hores is not None
        else (first_slot.get("hores") if first_slot else None)
    )
    eff_desp_phora = (
        dades.desplacament_preu_hora
        if dades.desplacament_preu_hora is not None
        else (first_slot.get("preu_hora") if first_slot else None)
    )
    eines_ids_str, eines_resum = await _resoldre_eines_resum(
        db, empresa_id, dades.eines_ids, dades.eines_assignades
    )

    linies_norm: List[Dict[str, Any]] = []
    subtotal_brut = float(dades.total)
    dto_global_pct = float(dades.descompte_global_pct or 0.0)
    dto_global_imp = 0.0
    base_imp = float(dades.total)
    quota_iva = 0.0
    total_final = float(dades.total)

    linies_entrada: List[Dict[str, Any]] = (
        [lin.model_dump() for lin in dades.linies] if dades.linies else []
    )
    if dades.autocompletar_tarifes_ot:
        linies_entrada, eff_desp_pkm, eff_desp_fix, vehicles_slots = (
            await _autocompletar_linies_i_tarifes_ot(
                db=db,
                empresa_id=empresa_id,
                linies_dicts=linies_entrada,
                eff_vehicle_id=eff_vehicle_id,
                vehicle_nom=vehicle_nom,
                eff_desp_km=eff_desp_km,
                eff_desp_pkm=eff_desp_pkm,
                eff_desp_fix=eff_desp_fix,
                vehicles_slots=vehicles_slots,
                eines_resum=eines_resum,
            )
        )

    if linies_entrada:
        calc = calcular_totals_pressupost_complet(
            linies_entrada,
            descompte_global_pct=dto_global_pct,
        )
        linies_norm = calc["linies"]
        subtotal_brut = calc["subtotal_brut"]
        dto_global_pct = calc["descompte_global_pct"]
        dto_global_imp = calc["descompte_global_import"]
        base_imp = calc["base_imposable"]
        quota_iva = calc["quota_iva"]
        total_final = calc["total"]

    nou_pressupost = Pressupost(
        id=uuid.uuid4(),
        empresa_id=empresa_id,
        client_id=dades.client_id,
        numero=dades.numero.strip(),
        total=total_final,
        estat="PENDENT",
    )
    db.add(nou_pressupost)
    await db.commit()

    client_snap = _construir_snapshot_client(client, dades)
    ref_cli = (
        dades.referencia_client.strip()
        if dades.referencia_client and dades.referencia_client.strip()
        else client_snap.get("client_codi")
    )
    detalls: Dict[str, Any] = {
        **client_snap,
        "titol": dades.titol.strip() if dades.titol else f"Pressupost {dades.numero.strip()}",
        "descripcio": dades.descripcio.strip() if dades.descripcio else None,
        "data_pressupost": (dades.data_pressupost or date.today()).isoformat(),
        "validesa_dies": dades.validesa_dies,
        "referencia_client": ref_cli,
        "elaborat_per": elaborat_per,
        "finca_id": str(dades.finca_id) if dades.finca_id else None,
        "adreca_obra": dades.adreca_obra.strip() if dades.adreca_obra else None,
        "vehicle_id": str(eff_vehicle_id) if eff_vehicle_id else None,
        "vehicle_nom": vehicle_nom,
        "eines_ids": eines_ids_str,
        "eines_resum": eines_resum,
        "desplacament_km": eff_desp_km,
        "desplacament_preu_km": eff_desp_pkm,
        "desplacament_import_fix": eff_desp_fix,
        "desplacament_hores": eff_desp_hores,
        "desplacament_preu_hora": eff_desp_phora,
        "vehicles_desplacaments": vehicles_slots,
        "linies": linies_norm,
        "subtotal_brut": subtotal_brut,
        "descompte_global_pct": dto_global_pct,
        "descompte_global_import": dto_global_imp,
        "base_imposable": base_imp,
        "quota_iva": quota_iva,
        "forma_pagament": dades.forma_pagament.strip() if dades.forma_pagament else None,
        "percentatge_acompte": float(dades.percentatge_acompte or 0.0),
        "termini_execucio": dades.termini_execucio.strip() if dades.termini_execucio else None,
        "notes_exclusions": dades.notes_exclusions.strip() if dades.notes_exclusions else None,
        "mencio_legal": dades.mencio_legal.strip() if dades.mencio_legal else None,
        "nom_signant_client": dades.nom_signant_client.strip() if dades.nom_signant_client else None,
    }
    await desar_detalls_pressupost_disc(db, empresa_id, nou_pressupost, detalls)
    return _serialitzar_pressupost(nou_pressupost, client, detalls, _resolve_origin(request))


@router.get("/{pressupost_id}", response_model=PressupostResponse)
async def obtenir_pressupost(
    request: Request,
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Obté el detall complet d'un pressupost per ID."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    return _serialitzar_pressupost(
        pressupost,
        client,
        detalls_map.get(str(pressupost.id), {}),
        _resolve_origin(request),
        amagar_imports=False,
    )


@router.put("/{pressupost_id}", response_model=PressupostResponse)
async def editar_pressupost(
    request: Request,
    pressupost_id: uuid.UUID,
    dades: PressupostUpdate,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Edita qualsevol camp d'un pressupost abans que estigui APROVAT (reobre a PENDENT si havia estat REBUTJAT)."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    if pressupost.estat == "APROVAT":
        raise HTTPException(
            status_code=400,
            detail="No es pot editar un pressupost ja APROVAT pel client.",
        )

    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = dict(detalls_map.get(str(pressupost.id), {}))
    fields_set = dades.model_fields_set

    if "numero" in fields_set and dades.numero and dades.numero.strip() != pressupost.numero:
        if detalls.get("canal_enviament"):
            raise HTTPException(
                status_code=400,
                detail="No es pot canviar el número d'un pressupost que ja s'ha enviat al client.",
            )
        nou_num = dades.numero.strip()
        dup = (
            await db.execute(
                select(Pressupost.id).where(
                    Pressupost.empresa_id == empresa_id,
                    Pressupost.numero == nou_num,
                    Pressupost.id != pressupost.id,
                )
            )
        ).first()
        if dup:
            raise HTTPException(status_code=400, detail=f"El número '{nou_num}' ja existeix.")
        pressupost.numero = nou_num

    client_canviat = False
    if "client_id" in fields_set and dades.client_id and dades.client_id != pressupost.client_id:
        cli_nou = (
            await db.execute(
                select(Client).where(Client.id == dades.client_id, Client.empresa_id == empresa_id)
            )
        ).scalars().first()
        if not cli_nou:
            raise HTTPException(status_code=404, detail="Client destí no trobat.")
        pressupost.client_id = dades.client_id
        client = cli_nou
        client_canviat = True

    # Snapshot de client: si canvia client i no s'envien overrides, refresquem des del nou client
    client_snap = _construir_snapshot_client(
        client, dades, existing=None if client_canviat else detalls
    )
    detalls.update(client_snap)

    for str_field in (
        "titol",
        "descripcio",
        "referencia_client",
        "elaborat_per",
        "adreca_obra",
        "forma_pagament",
        "termini_execucio",
        "notes_exclusions",
        "mencio_legal",
        "nom_signant_client",
    ):
        if str_field in fields_set:
            val = getattr(dades, str_field)
            detalls[str_field] = val.strip() if isinstance(val, str) and val.strip() else None

    if "data_pressupost" in fields_set and dades.data_pressupost is not None:
        detalls["data_pressupost"] = dades.data_pressupost.isoformat()
    if "validesa_dies" in fields_set and dades.validesa_dies is not None:
        detalls["validesa_dies"] = dades.validesa_dies
    if "finca_id" in fields_set:
        detalls["finca_id"] = str(dades.finca_id) if dades.finca_id else None
    if "vehicles_desplacaments" in fields_set:
        resolved_slots = await _resoldre_vehicles_desplacaments(
            db, empresa_id, dades.vehicles_desplacaments
        )
        detalls["vehicles_desplacaments"] = resolved_slots
        if resolved_slots:
            sl0 = resolved_slots[0]
            if "vehicle_id" not in fields_set:
                detalls["vehicle_id"] = sl0.get("vehicle_id")
            if "vehicle_nom" not in fields_set:
                detalls["vehicle_nom"] = sl0.get("vehicle_nom")
            if "desplacament_km" not in fields_set:
                detalls["desplacament_km"] = sl0.get("km")
            if "desplacament_preu_km" not in fields_set:
                detalls["desplacament_preu_km"] = sl0.get("preu_km")
            if "desplacament_import_fix" not in fields_set:
                detalls["desplacament_import_fix"] = sl0.get("import_fix")
            if "desplacament_hores" not in fields_set:
                detalls["desplacament_hores"] = sl0.get("hores")
            if "desplacament_preu_hora" not in fields_set:
                detalls["desplacament_preu_hora"] = sl0.get("preu_hora")
    if "vehicle_id" in fields_set or "vehicle_nom" in fields_set:
        v_id = dades.vehicle_id if "vehicle_id" in fields_set else (
            uuid.UUID(detalls["vehicle_id"]) if detalls.get("vehicle_id") else None
        )
        v_nom_in = dades.vehicle_nom if "vehicle_nom" in fields_set else None
        detalls["vehicle_id"] = str(v_id) if v_id else None
        detalls["vehicle_nom"] = await _resoldre_vehicle_nom(db, empresa_id, v_id, v_nom_in)
    if "eines_ids" in fields_set or "eines_assignades" in fields_set:
        e_ids = dades.eines_ids if "eines_ids" in fields_set and dades.eines_ids is not None else []
        e_ids_str, e_resum = await _resoldre_eines_resum(
            db, empresa_id, e_ids, dades.eines_assignades if "eines_assignades" in fields_set else None
        )
        detalls["eines_ids"] = e_ids_str
        detalls["eines_resum"] = e_resum

    for num_field in (
        "desplacament_km",
        "desplacament_preu_km",
        "desplacament_import_fix",
        "desplacament_hores",
        "desplacament_preu_hora",
        "percentatge_acompte",
    ):
        if num_field in fields_set:
            detalls[num_field] = getattr(dades, num_field)

    dto_global_pct = (
        float(dades.descompte_global_pct or 0.0)
        if "descompte_global_pct" in fields_set
        else float(detalls.get("descompte_global_pct") or 0.0)
    )

    if dades.linies is not None:
        calc = calcular_totals_pressupost_complet(
            [lin.model_dump() for lin in dades.linies],
            descompte_global_pct=dto_global_pct,
        )
        detalls["linies"] = calc["linies"]
        detalls["subtotal_brut"] = calc["subtotal_brut"]
        detalls["descompte_global_pct"] = calc["descompte_global_pct"]
        detalls["descompte_global_import"] = calc["descompte_global_import"]
        detalls["base_imposable"] = calc["base_imposable"]
        detalls["quota_iva"] = calc["quota_iva"]
        pressupost.total = calc["total"]
    elif "descompte_global_pct" in fields_set and detalls.get("linies"):
        calc = calcular_totals_pressupost_complet(
            detalls["linies"],
            descompte_global_pct=dto_global_pct,
        )
        detalls["linies"] = calc["linies"]
        detalls["subtotal_brut"] = calc["subtotal_brut"]
        detalls["descompte_global_pct"] = calc["descompte_global_pct"]
        detalls["descompte_global_import"] = calc["descompte_global_import"]
        detalls["base_imposable"] = calc["base_imposable"]
        detalls["quota_iva"] = calc["quota_iva"]
        pressupost.total = calc["total"]
    elif dades.total is not None:
        pressupost.total = float(dades.total)
        detalls["subtotal_brut"] = float(dades.total)
        detalls["base_imposable"] = float(dades.total)
        detalls["quota_iva"] = 0.0

    # Si el client havia demanat canvis (REBUTJAT), en editar-lo el reobrim a PENDENT per poder re-enviar
    if pressupost.estat == "REBUTJAT":
        pressupost.estat = "PENDENT"

    pressupost.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)
    return _serialitzar_pressupost(pressupost, client, detalls, _resolve_origin(request))


@router.delete("/{pressupost_id}", status_code=status.HTTP_200_OK)
async def eliminar_pressupost(
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Elimina un pressupost en estat PENDENT o REBUTJAT."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, _ = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    if pressupost.estat == "APROVAT":
        raise HTTPException(
            status_code=400, detail="No es pot eliminar un pressupost ja aprovat pel client."
        )
    await db.delete(pressupost)
    await db.commit()
    return {"status": "eliminat", "id": str(pressupost_id)}


@router.get("/{pressupost_id}/html", response_class=HTMLResponse)
async def previsualitzar_pressupost_html(
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
) -> HTMLResponse:
    """Retorna l'HTML renderitzat amb la plantilla oficial per revisar el pressupost abans d'enviar-lo."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    empresa = (await db.execute(select(Empresa).where(Empresa.id == empresa_id))).scalar_one_or_none()
    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = detalls_map.get(str(pressupost.id), {})
    logo_bytes, logo_mime = await _carregar_logotip_empresa_safe(db, empresa)

    html_str = renderitzar_html_pressupost(
        empresa=empresa,
        client=client,
        pressupost=pressupost,
        detalls=detalls,
        logotip_bytes=logo_bytes,
        logotip_mime=logo_mime,
    )
    return HTMLResponse(content=html_str)


@router.get("/{pressupost_id}/pdf")
async def descarregar_pressupost_pdf(
    request: Request,
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
) -> Response:
    """Genera i retorna el PDF oficial del pressupost renderitzat des de la plantilla HTML amb WeasyPrint."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    empresa = (await db.execute(select(Empresa).where(Empresa.id == empresa_id))).scalar_one_or_none()
    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = detalls_map.get(str(pressupost.id), {})
    logo_bytes, logo_mime = await _carregar_logotip_empresa_safe(db, empresa)

    token = generar_token_acceptacio_pressupost(empresa_id, pressupost.id)
    acceptacio_url = construir_acceptacio_url(_resolve_origin(request), token)
    pdf_bytes = generar_pdf_pressupost_bytes(
        empresa=empresa,
        client=client,
        pressupost=pressupost,
        detalls=detalls,
        acceptacio_url=acceptacio_url,
        logotip_bytes=logo_bytes,
        logotip_mime=logo_mime,
    )
    safe_num = re.sub(r"[^A-Za-z0-9._-]+", "_", pressupost.numero)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="PRESSUPOST_{safe_num}.pdf"'
        },
    )


@router.post("/{pressupost_id}/enviar-telegram")
async def enviar_pressupost_via_telegram(
    request: Request,
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Envia el pressupost amb Inline Keyboard al client via Telegram (Spec 009 RF-09)."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, _ = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = dict(detalls_map.get(str(pressupost.id), {}))
    token = generar_token_acceptacio_pressupost(empresa_id, pressupost.id)
    acceptacio_url = construir_acceptacio_url(_resolve_origin(request), token)

    resultat = await telegram_service.enviar_pressupost_telegram(
        db,
        pressupost.id,
        titol=detalls.get("titol"),
        acceptacio_url=acceptacio_url,
    )
    if not resultat.get("ok"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=resultat.get("detail", "No s'ha pogut enviar el missatge per Telegram."),
        )

    detalls["canal_enviament"] = "TELEGRAM"
    detalls["data_enviament"] = datetime.now(timezone.utc).isoformat()
    await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)

    return {
        "status": "enviat",
        "pressupost_id": str(pressupost.id),
        "numero": pressupost.numero,
        "chat_id": resultat.get("chat_id"),
        "acceptacio_url": acceptacio_url,
    }


@router.post("/{pressupost_id}/enviar-email")
async def enviar_pressupost_via_email(
    request: Request,
    pressupost_id: uuid.UUID,
    payload: Optional[PressupostEnviarEmailRequest] = None,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Envia el pressupost en PDF amb enllaç d'acceptació al correu electrònic del client."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = dict(detalls_map.get(str(pressupost.id), {}))

    dest_email = (
        payload.email_destinatari.strip()
        if payload and payload.email_destinatari
        else (detalls.get("client_email") or (client.email if client else "") or "").strip()
    )
    if not dest_email or "@" not in dest_email:
        raise HTTPException(
            status_code=400,
            detail="El client no té un correu electrònic vàlid configurat. Introdueix-lo manualment.",
        )

    empresa = (await db.execute(select(Empresa).where(Empresa.id == empresa_id))).scalar_one_or_none()
    logo_bytes, logo_mime = await _carregar_logotip_empresa_safe(db, empresa)

    token = generar_token_acceptacio_pressupost(empresa_id, pressupost.id)
    acceptacio_url = construir_acceptacio_url(_resolve_origin(request), token)
    pdf_bytes = generar_pdf_pressupost_bytes(
        empresa=empresa,
        client=client,
        pressupost=pressupost,
        detalls=detalls,
        acceptacio_url=acceptacio_url,
        logotip_bytes=logo_bytes,
        logotip_mime=logo_mime,
    )

    empresa_nom = empresa.nom if empresa else "Sevalor Suite"
    titol = detalls.get("titol") or f"Pressupost {pressupost.numero}"
    assumpte = (
        payload.assumpte.strip()
        if payload and payload.assumpte
        else f"Pressupost {pressupost.numero} — {titol} ({empresa_nom})"
    )
    cli_nom = detalls.get("client_rao_social") or (client.rao_social if client else "")
    cos_defecte = (
        f"Bon dia{' ' + cli_nom if cli_nom else ''},\n\n"
        f"Us fem arribar el pressupost {pressupost.numero} ({titol}) per un import total de "
        f"{float(pressupost.total or 0.0):.2f} €.\n\n"
        f"Podeu consultar-lo i acceptar-lo directament en línia amb 1 clic aquí:\n{acceptacio_url}\n\n"
        f"Atentament,\n{empresa_nom}"
    )
    cos = payload.missatge.strip() if payload and payload.missatge else cos_defecte

    smtp_ok, smtp_err = enviar_pressupost_email_smtp(
        empresa_nom=empresa_nom,
        destinatari_email=dest_email,
        assumpte=assumpte,
        cos_missatge=cos,
        numero_pressupost=pressupost.numero,
        pdf_bytes=pdf_bytes,
    )

    mailto_url = construir_mailto_url(dest_email, assumpte, cos)
    if smtp_ok:
        detalls["canal_enviament"] = "EMAIL"
        detalls["email_destinatari"] = dest_email
        detalls["data_enviament"] = datetime.now(timezone.utc).isoformat()
        await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)
        return {
            "status": "enviat",
            "smtp_enviat": True,
            "email_destinatari": dest_email,
            "acceptacio_url": acceptacio_url,
            "mailto_url": mailto_url,
            "missatge": f"Pressupost enviat per correu SMTP a {dest_email}.",
        }

    return {
        "status": "pendent_client_correu",
        "smtp_enviat": False,
        "email_destinatari": dest_email,
        "acceptacio_url": acceptacio_url,
        "mailto_url": mailto_url,
        "missatge": smtp_err
        or "El servidor SMTP no està actiu; utilitza l'opció d'obrir al client de correu o copia l'enllaç.",
    }


@router.post("/{pressupost_id}/registrar-enviament", response_model=PressupostResponse)
async def registrar_enviament_manual(
    request: Request,
    pressupost_id: uuid.UUID,
    payload: PressupostRegistrarEnviamentRequest,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Registra l'enviament del pressupost per un canal extern (WhatsApp, Enllaç, Correu manual)."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = dict(detalls_map.get(str(pressupost.id), {}))
    detalls["canal_enviament"] = payload.canal.strip().upper()[:30]
    if payload.destinatari:
        detalls["email_destinatari"] = payload.destinatari.strip()[:200]
    detalls["data_enviament"] = datetime.now(timezone.utc).isoformat()
    await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)
    return _serialitzar_pressupost(pressupost, client, detalls, _resolve_origin(request))


@router.post("/{pressupost_id}/aprovar", response_model=PressupostResponse)
async def aprovar_pressupost(
    request: Request,
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Aprova un pressupost, canviant el seu estat a APROVAT."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    if pressupost.estat != "PENDENT":
        raise HTTPException(
            status_code=400, detail="Només es poden aprovar pressupostos en estat PENDENT."
        )

    pressupost.estat = "APROVAT"
    if not pressupost.token_signatura:
        pressupost.token_signatura = f"GESTIO-APROV-{pressupost.id}"
    await db.commit()

    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = dict(detalls_map.get(str(pressupost.id), {}))
    detalls["data_resposta_client"] = datetime.now(timezone.utc).isoformat()
    await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)
    return _serialitzar_pressupost(pressupost, client, detalls, _resolve_origin(request))


@router.post("/{pressupost_id}/rebutjar", response_model=PressupostResponse)
async def rebutjar_pressupost(
    request: Request,
    pressupost_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Rebutja un pressupost, canviant el seu estat a REBUTJAT."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    if pressupost.estat != "PENDENT":
        raise HTTPException(
            status_code=400, detail="Només es poden rebutjar pressupostos en estat PENDENT."
        )

    pressupost.estat = "REBUTJAT"
    await db.commit()

    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = detalls_map.get(str(pressupost.id), {})
    await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)
    return _serialitzar_pressupost(pressupost, client, detalls, _resolve_origin(request))


_TZ_LOCAL_OBRA = ZoneInfo("Europe/Madrid")
_SECCIONS_MA_OBRA_KEYWORDS = (
    "mà d'obra",
    "ma d'obra",
    "mà dobra",
    "ma dobra",
    "mano de obra",
    "treballs tècnics",
    "treballs tecnics",
    "muntatge",
    "instal·lació",
    "instal.lacio",
    "instal·lacio",
    "hores",
)
_SECCIONS_MATERIAL_KEYWORDS = (
    "material",
    "subministr",
    "suministr",
    "recanvi",
    "peces",
)
_RE_REF_CONCEPTE = re.compile(r"^\s*\[([^\]]{1,50})\]")


def _parse_uuid_safe(raw: Any) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def _es_linia_ma_obra(lin: Dict[str, Any]) -> bool:
    tipus = str(lin.get("tipus_linia") or "").strip().upper()
    if tipus == "MA_OBRA":
        return True
    if lin.get("operari_id"):
        return True
    if tipus in ("MATERIAL", "EINA", "DESPLACAMENT", "MAQUINARIA"):
        return False
    if lin.get("article_id") or lin.get("eina_id") or lin.get("vehicle_id"):
        return False
    seccio_l = str(lin.get("seccio") or "").strip().lower()
    return any(kw in seccio_l for kw in _SECCIONS_MA_OBRA_KEYWORDS)


def _es_linia_material(lin: Dict[str, Any]) -> bool:
    if lin.get("article_id"):
        return True
    tipus = str(lin.get("tipus_linia") or "").strip().upper()
    if tipus == "MATERIAL":
        return True
    if tipus in ("MA_OBRA", "EINA", "DESPLACAMENT", "MAQUINARIA"):
        return False
    if lin.get("eina_id") or lin.get("vehicle_id") or lin.get("operari_id"):
        return False
    seccio_l = str(lin.get("seccio") or "").strip().lower()
    return any(kw in seccio_l for kw in _SECCIONS_MATERIAL_KEYWORDS)


def _calcular_subtotal_linia_dec(lin: Dict[str, Any]) -> Decimal:
    if lin.get("subtotal") is not None:
        return Decimal(str(lin["subtotal"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    qt = Decimal(str(lin.get("quantitat") or 0))
    preu = Decimal(str(lin.get("preu_unitari") or 0))
    dto = Decimal(str(lin.get("descompte_pct") or 0))
    factor = Decimal("1.00") - (dto / Decimal("100.00"))
    return (qt * preu * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@router.post("/{pressupost_id}/convertir-ot", status_code=status.HTTP_201_CREATED)
async def convertir_pressupost_a_ordre_treball(
    pressupost_id: uuid.UUID,
    payload: Optional[PressupostConvertirOTRequest] = None,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
):
    """Converteix un pressupost aprovat en una Ordre de Treball amb traspàs complet de materials (picking + reserva), eines, hores previstes, operaris, vehicle, km i georeferenciació."""
    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)

    pressupost, client = await _carregar_pressupost_i_client(db, empresa_id, pressupost_id)
    forcar = bool(payload and payload.forcar_si_pendent)
    if pressupost.estat != "APROVAT" and not (forcar and pressupost.estat == "PENDENT"):
        raise HTTPException(
            status_code=400,
            detail="El pressupost ha d'estar en estat APROVAT abans de convertir-lo a Ordre de Treball.",
        )

    detalls_map = await carregar_detalls_pressupostos_map(db, empresa_id)
    detalls = dict(detalls_map.get(str(pressupost.id), {}))
    if detalls.get("ordre_treball_id"):
        raise HTTPException(
            status_code=400,
            detail="Aquest pressupost ja té una Ordre de Treball associada.",
        )

    if pressupost.estat == "PENDENT" and forcar:
        pressupost.estat = "APROVAT"
        pressupost.token_signatura = f"GESTIO-APROV-{pressupost.id}"

    avisos_importacio: List[str] = []
    linies: List[Dict[str, Any]] = [
        lin for lin in (detalls.get("linies") or []) if isinstance(lin, dict)
    ]

    fields_set = payload.model_fields_set if payload is not None else set()

    codi_ot = (
        payload.codi.strip()[:20]
        if payload and payload.codi and payload.codi.strip()
        else f"OT-{str(uuid.uuid4())[:6].upper()}"
    )
    dup_codi = (
        await db.execute(
            select(OrdreTreball.id).where(
                OrdreTreball.empresa_id == empresa_id,
                OrdreTreball.codi == codi_ot,
            )
        )
    ).first()
    if dup_codi:
        raise HTTPException(status_code=400, detail="El codi de feina ja es troba registrat.")

    titol_ot = (
        payload.titol.strip()
        if payload and payload.titol and payload.titol.strip()
        else str(detalls.get("titol") or f"Execució {pressupost.numero}")[:200]
    )
    adreca_ot = (
        payload.adreca.strip()
        if payload and payload.adreca and payload.adreca.strip()
        else (
            detalls.get("adreca_obra")
            or detalls.get("client_adreca")
            or (client.adreca_fiscal if client and client.adreca_fiscal else "Adreça pendent de confirmar")
        )
    )
    data_plan = (
        payload.data_planificacio
        if payload and payload.data_planificacio
        else date.today()
    )

    # 1. Finca, plànol i georeferenciació (prioritza coordenades explícites/finca, fallback geocoder)
    finca_uuid = (
        payload.finca_id
        if payload and "finca_id" in fields_set
        else _parse_uuid_safe(detalls.get("finca_id"))
    )
    planol_uuid = payload.planol_id if payload and "planol_id" in fields_set else None
    lat: Optional[float] = payload.latitud if payload and payload.latitud is not None else None
    lng: Optional[float] = payload.longitud if payload and payload.longitud is not None else None
    if finca_uuid:
        finca_db = (
            await db.execute(
                select(Finca).where(Finca.id == finca_uuid, Finca.empresa_id == empresa_id)
            )
        ).scalars().first()
        if not finca_db:
            finca_uuid = None
        elif (lat is None or lng is None) and finca_db.latitud is not None and finca_db.longitud is not None:
            lat = float(finca_db.latitud)
            lng = float(finca_db.longitud)
    if lat is None or lng is None:
        lat, lng = geocodificar_adreca(str(adreca_ot))

    # 2. Vehicle principal, km previstos i cost de flota real
    raw_slots = [
        sl for sl in (detalls.get("vehicles_desplacaments") or []) if isinstance(sl, dict)
    ]
    if payload and "vehicle_id" in fields_set:
        vehicle_uuid = payload.vehicle_id
    else:
        vehicle_uuid = _parse_uuid_safe(detalls.get("vehicle_id"))
        if vehicle_uuid is None:
            for sl in raw_slots:
                cand = _parse_uuid_safe(sl.get("vehicle_id"))
                if cand:
                    vehicle_uuid = cand
                    break
        if vehicle_uuid is None:
            for lin in linies:
                cand = _parse_uuid_safe(lin.get("vehicle_id"))
                if cand:
                    vehicle_uuid = cand
                    break

    veh_obj: Optional[Vehicle] = None
    if vehicle_uuid:
        veh_obj = (
            await db.execute(
                select(Vehicle).where(Vehicle.id == vehicle_uuid, Vehicle.empresa_id == empresa_id)
            )
        ).scalars().first()
        if not veh_obj:
            vehicle_uuid = None

    km_total = Decimal("0.00")
    hores_maquinaria_slots = Decimal("0.00")
    if raw_slots:
        for sl in raw_slots:
            if sl.get("km") is not None:
                km_total += max(Decimal("0"), Decimal(str(sl["km"])))
            if sl.get("hores") is not None:
                hores_maquinaria_slots += max(Decimal("0"), Decimal(str(sl["hores"])))
    else:
        if detalls.get("desplacament_km") is not None:
            km_total = max(Decimal("0"), Decimal(str(detalls["desplacament_km"])))
        if detalls.get("desplacament_hores") is not None:
            hores_maquinaria_slots = max(Decimal("0"), Decimal(str(detalls["desplacament_hores"])))

    if payload and "km_imputats" in fields_set and payload.km_imputats is not None:
        km_previstos_int = int(payload.km_imputats)
    else:
        km_previstos_int = int(km_total.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    cost_km_ref = Decimal("0.32")
    if veh_obj is not None:
        c_km_raw = getattr(veh_obj, "cost_per_km_eur", None)
        if c_km_raw is not None:
            c_veh = Decimal(str(c_km_raw))
            if c_veh > Decimal("0"):
                cost_km_ref = c_veh
    cost_flota_inicial = (
        float((Decimal(km_previstos_int) * cost_km_ref).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if km_previstos_int > 0
        else 0.0
    )

    # 3. Hores de treball previstes, tarifa horària i operaris/quadrilla
    hores_ma_obra = Decimal("0.00")
    hores_ma_obra_amb_preu = Decimal("0.00")
    import_ma_obra_amb_preu = Decimal("0.00")
    hores_maquinaria_linies = Decimal("0.00")
    candidate_operari_uuids: List[uuid.UUID] = []
    seen_op_ids: set[uuid.UUID] = set()

    for lin in linies:
        tipus_lin = str(lin.get("tipus_linia") or "").strip().upper()
        op_uid = _parse_uuid_safe(lin.get("operari_id"))
        if op_uid and op_uid not in seen_op_ids:
            seen_op_ids.add(op_uid)
            candidate_operari_uuids.append(op_uid)

        qt_lin = max(Decimal("0"), Decimal(str(lin.get("quantitat") or 0)))
        if _es_linia_ma_obra(lin):
            hores_ma_obra += qt_lin
            preu_u = Decimal(str(lin.get("preu_unitari") or 0))
            if qt_lin > 0 and preu_u > 0:
                hores_ma_obra_amb_preu += qt_lin
                import_ma_obra_amb_preu += _calcular_subtotal_linia_dec(lin)
        elif tipus_lin == "MAQUINARIA":
            hores_maquinaria_linies += qt_lin

    hores_maquinaria = (
        hores_maquinaria_linies if hores_maquinaria_linies > 0 else hores_maquinaria_slots
    )
    hores_previstes_total = (
        hores_ma_obra if hores_ma_obra > 0 else hores_maquinaria
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if payload and payload.hores_previstes is not None:
        hores_previstes_total = Decimal(str(payload.hores_previstes)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    hora_inici_prevista: Optional[datetime] = None
    hora_fi_prevista: Optional[datetime] = None
    if (
        payload
        and payload.hora_inici_prevista is not None
        and payload.hora_fi_prevista is not None
        and payload.hora_fi_prevista > payload.hora_inici_prevista
    ):
        hora_inici_prevista = payload.hora_inici_prevista
        hora_fi_prevista = payload.hora_fi_prevista
        diff_s = (hora_fi_prevista - hora_inici_prevista).total_seconds()
        hores_previstes_total = Decimal(str(diff_s / 3600.0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    elif hores_previstes_total > Decimal("0.00"):
        if payload and payload.hora_inici_prevista is not None:
            hora_inici_prevista = payload.hora_inici_prevista
        else:
            slot_jornada = (
                await db.execute(
                    select(SlotJornada)
                    .where(SlotJornada.empresa_id == empresa_id)
                    .order_by(SlotJornada.created_at.asc())
                )
            ).scalars().first()
            hora_base = (
                slot_jornada.hora_entrada_teorica
                if slot_jornada and slot_jornada.hora_entrada_teorica
                else dt_time(8, 0)
            )
            hora_inici_prevista = datetime.combine(data_plan, hora_base, tzinfo=_TZ_LOCAL_OBRA)
        hora_fi_prevista = hora_inici_prevista + timedelta(
            seconds=int(round(float(hores_previstes_total) * 3600.0))
        )

    if payload and payload.preu_venda_hora_aplicat is not None:
        preu_hora_final = float(
            Decimal(str(payload.preu_venda_hora_aplicat)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
    elif hores_ma_obra_amb_preu > 0 and import_ma_obra_amb_preu > 0:
        preu_hora_final = float(
            (import_ma_obra_amb_preu / hores_ma_obra_amb_preu).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
    else:
        preu_hora_final = 0.0
        barema_empresa = await obtenir_barema_empresa(db, empresa_id)
        if barema_empresa is not None and barema_empresa.get("preu_hora_standard_eur") is not None:
            preu_hora_final = float(barema_empresa["preu_hora_standard_eur"])

    # Resoldre operaris actius del tenant per a la quadrilla de l'OT
    # (Prioritza la selecció explícita de la Fulla 360°; el pressupost habitualment només porta hores)
    explicit_ops_mode = bool(
        payload and ("cap_de_colla_id" in fields_set or "operaris_ids" in fields_set)
    )
    if explicit_ops_mode and payload is not None:
        candidate_operari_uuids = []
        seen_op_ids = set()
        if payload.cap_de_colla_id:
            seen_op_ids.add(payload.cap_de_colla_id)
            candidate_operari_uuids.append(payload.cap_de_colla_id)
        for op_u_id in payload.operaris_ids or []:
            if op_u_id not in seen_op_ids:
                seen_op_ids.add(op_u_id)
                candidate_operari_uuids.append(op_u_id)

    operaris_valids: List[Usuari] = []
    if candidate_operari_uuids:
        ops_rows = (
            await db.execute(
                select(Usuari).where(
                    Usuari.empresa_id == empresa_id,
                    Usuari.id.in_(candidate_operari_uuids),
                    Usuari.estat == "ACTIU",
                )
            )
        ).scalars().all()
        ops_by_id = {u.id: u for u in ops_rows}
        operaris_valids = [ops_by_id[uid] for uid in candidate_operari_uuids if uid in ops_by_id]

    cap_de_colla_uuid: Optional[uuid.UUID] = None
    if explicit_ops_mode and payload is not None:
        if payload.cap_de_colla_id and any(u.id == payload.cap_de_colla_id for u in operaris_valids):
            cap_de_colla_uuid = payload.cap_de_colla_id
        elif operaris_valids:
            cap_de_colla_uuid = operaris_valids[0].id
        # Validació estricta FR-012 del permís de conduir quan s'assigna explícitament des de la Fulla 360°
        if cap_de_colla_uuid and veh_obj:
            cap_obj = next((u for u in operaris_valids if u.id == cap_de_colla_uuid), None)
            if cap_obj:
                validar_permis_conduir(veh_obj, cap_obj)
    elif operaris_valids:
        carnet_req = (
            str(veh_obj.carnet_necessari or "B").strip().upper() if veh_obj else None
        )

        def _pot_conduir(u: Usuari) -> bool:
            if not carnet_req or carnet_req == "N/A":
                return True
            perm_u = str(u.carnet_conduir or "B").strip().upper()
            return perm_u in JERARQUIA_CARNETS.get(carnet_req, {carnet_req})

        candidats_cap = [u for u in operaris_valids if str(u.rol or "").upper() == "CAP_DE_COLLA"]
        pool_prioritari = [u for u in candidats_cap if _pot_conduir(u)]
        if not pool_prioritari:
            pool_prioritari = [u for u in operaris_valids if _pot_conduir(u)]
        if not pool_prioritari:
            pool_prioritari = candidats_cap or operaris_valids
            if veh_obj:
                avisos_importacio.append(
                    f"Cap dels operaris importats té el permís {carnet_req} requerit pel vehicle {veh_obj.matricula}."
                )
        cap_de_colla_uuid = pool_prioritari[0].id

    # 4. Materials -> Fulla de Picking estructurada (article_id, [REF], o coincidència exacta per nom)
    materials_qty_by_article: Dict[uuid.UUID, Decimal] = {}
    materials_mag_by_article: Dict[uuid.UUID, Optional[uuid.UUID]] = {}
    pvp_materials_pressupost = Decimal("0.00")
    default_mag_id = payload.magatzem_id if payload else None

    if payload and "linies_picking" in fields_set and payload.linies_picking is not None:
        for lp_in in payload.linies_picking:
            q_d = max(Decimal("0.001"), Decimal(str(lp_in.quantitat_prevista)))
            materials_qty_by_article[lp_in.article_id] = (
                materials_qty_by_article.get(lp_in.article_id, Decimal("0.000")) + q_d
            )
            if lp_in.magatzem_id is not None:
                materials_mag_by_article[lp_in.article_id] = lp_in.magatzem_id
    else:
        refs_sense_id: List[str] = []
        noms_sense_id: List[str] = []
        for lin in linies:
            if not lin.get("article_id") and _es_linia_material(lin):
                raw_c = str(lin.get("concepte") or "").strip()
                m_ref = _RE_REF_CONCEPTE.match(raw_c)
                if m_ref:
                    refs_sense_id.append(m_ref.group(1).strip())
                    nom_clean = raw_c[m_ref.end() :].strip().lower()
                    if nom_clean:
                        noms_sense_id.append(nom_clean)
                elif raw_c:
                    noms_sense_id.append(raw_c.lower())

        articles_by_ref: Dict[str, Article] = {}
        articles_by_nom: Dict[str, Article] = {}
        if refs_sense_id or noms_sense_id:
            all_arts = (
                await db.execute(select(Article).where(Article.empresa_id == empresa_id))
            ).scalars().all()
            for a in all_arts:
                if a.referencia_inventari:
                    articles_by_ref[str(a.referencia_inventari).strip().lower()] = a
                if a.nom:
                    articles_by_nom[str(a.nom).strip().lower()] = a

        for lin in linies:
            if not _es_linia_material(lin):
                continue
            qt_mat = max(Decimal("0.001"), Decimal(str(lin.get("quantitat") or 1)))
            pvp_materials_pressupost += _calcular_subtotal_linia_dec(lin)
            art_uid = _parse_uuid_safe(lin.get("article_id"))
            if art_uid is None:
                raw_c = str(lin.get("concepte") or "").strip()
                m_ref = _RE_REF_CONCEPTE.match(raw_c)
                if m_ref:
                    ref_key = m_ref.group(1).strip().lower()
                    if ref_key in articles_by_ref:
                        art_uid = articles_by_ref[ref_key].id
                    else:
                        nom_key = raw_c[m_ref.end() :].strip().lower()
                        if nom_key in articles_by_nom:
                            art_uid = articles_by_nom[nom_key].id
                elif raw_c.lower() in articles_by_nom:
                    art_uid = articles_by_nom[raw_c.lower()].id
            if art_uid is not None:
                materials_qty_by_article[art_uid] = (
                    materials_qty_by_article.get(art_uid, Decimal("0.000")) + qt_mat
                )
            else:
                concepte_m = str(lin.get("concepte") or "").strip()
                if concepte_m:
                    avisos_importacio.append(
                        f"Material '{concepte_m}' sense article de catàleg vinculat: assigna'l al picking si cal reservar estoc."
                    )

    valid_articles_map: Dict[uuid.UUID, Article] = {}
    if materials_qty_by_article:
        art_rows = (
            await db.execute(
                select(Article).where(
                    Article.empresa_id == empresa_id,
                    Article.id.in_(list(materials_qty_by_article.keys())),
                )
            )
        ).scalars().all()
        valid_articles_map = {a.id: a for a in art_rows}

    # Calcular PVP i Cost PMP reals dels materials del picking per a l'avaluació econòmica real
    cost_materials_pmp_total = Decimal("0.00")
    pvp_materials_catalog_total = Decimal("0.00")
    for art_id, q_dec in materials_qty_by_article.items():
        art_obj = valid_articles_map.get(art_id)
        if not art_obj:
            continue
        pmp_u = _resoldre_pmp_article(art_obj)
        pvp_u = Decimal(str(art_obj.preu_venda or 0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        cost_materials_pmp_total += (q_dec * pmp_u).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        pvp_materials_catalog_total += (q_dec * pvp_u).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    pvp_materials_final = (
        pvp_materials_pressupost
        if pvp_materials_pressupost > Decimal("0.00")
        else pvp_materials_catalog_total
    )

    # 5. Eines en custòdia -> vincular directament a EinaCustodia (UUID, núm. sèrie o nom exacte)
    eines_resum = [
        e for e in (detalls.get("eines_resum") or []) if isinstance(e, dict)
    ]
    candidate_eina_uuids: List[uuid.UUID] = []
    seen_eina_ids: set[uuid.UUID] = set()

    if payload and "eina_ids" in fields_set and payload.eina_ids is not None:
        for explicit_eid in payload.eina_ids:
            if explicit_eid not in seen_eina_ids:
                seen_eina_ids.add(explicit_eid)
                candidate_eina_uuids.append(explicit_eid)
    else:
        unmatched_eina_refs: List[tuple[Optional[str], str]] = []
        for raw_eid in detalls.get("eines_ids") or []:
            parsed_eid = _parse_uuid_safe(raw_eid)
            if parsed_eid and parsed_eid not in seen_eina_ids:
                seen_eina_ids.add(parsed_eid)
                candidate_eina_uuids.append(parsed_eid)
        for e_item in eines_resum:
            parsed_eid = _parse_uuid_safe(e_item.get("id"))
            if parsed_eid and parsed_eid not in seen_eina_ids:
                seen_eina_ids.add(parsed_eid)
                candidate_eina_uuids.append(parsed_eid)
            elif not parsed_eid and str(e_item.get("nom") or "").strip():
                unmatched_eina_refs.append(
                    (
                        str(e_item.get("numero_serie") or "").strip() or None,
                        str(e_item.get("nom") or "").strip(),
                    )
                )
        for lin in linies:
            parsed_eid = _parse_uuid_safe(lin.get("eina_id"))
            if parsed_eid and parsed_eid not in seen_eina_ids:
                seen_eina_ids.add(parsed_eid)
                candidate_eina_uuids.append(parsed_eid)

        if unmatched_eina_refs:
            all_eines_tenant = (
                await db.execute(
                    select(EinaCustodia).where(EinaCustodia.empresa_id == empresa_id)
                )
            ).scalars().all()
            by_sn = {
                str(e.numero_serie).strip().lower(): e.id
                for e in all_eines_tenant
                if e.numero_serie
            }
            by_nom = {
                str(e.nom).strip().lower(): e.id
                for e in all_eines_tenant
                if e.nom
            }
            for sn_ref, nom_ref in unmatched_eina_refs:
                matched_id = (
                    by_sn.get(sn_ref.lower()) if sn_ref else None
                ) or by_nom.get(nom_ref.lower())
                if matched_id and matched_id not in seen_eina_ids:
                    seen_eina_ids.add(matched_id)
                    candidate_eina_uuids.append(matched_id)
                elif not matched_id:
                    avisos_importacio.append(
                        f"Eina '{nom_ref}' no registrada a l'inventari d'eines en custòdia."
                    )

    eines_db_map: Dict[uuid.UUID, EinaCustodia] = {}
    if candidate_eina_uuids:
        e_rows = (
            await db.execute(
                select(EinaCustodia).where(
                    EinaCustodia.empresa_id == empresa_id,
                    EinaCustodia.id.in_(candidate_eina_uuids),
                )
            )
        ).scalars().all()
        eines_db_map = {e.id: e for e in e_rows}

    # 6. Descripció tècnica neta (MAI bolcar eines, materials, hores ni vehicles com a text pla)
    if payload and "descripcio" in fields_set:
        descripcio_ot = payload.descripcio.strip() if payload.descripcio else None
    else:
        desc_parts = [p.strip() for p in [detalls.get("descripcio")] if p and str(p).strip()]
        if detalls.get("termini_execucio"):
            desc_parts.append(
                f"Termini d'execució acordat: {str(detalls['termini_execucio']).strip()}"
            )
        if detalls.get("notes_exclusions"):
            desc_parts.append(f"Notes i exclusions: {str(detalls['notes_exclusions']).strip()}")
        descripcio_ot = "\n\n".join(desc_parts) if desc_parts else None

    total_brut = float(pressupost.total) if pressupost.total is not None else 0.0
    raw_base = detalls.get("base_imposable")
    base_net = float(raw_base) if raw_base is not None else total_brut

    nova_ot = OrdreTreball(
        id=uuid.uuid4(),
        empresa_id=empresa_id,
        codi=codi_ot,
        client_id=pressupost.client_id,
        finca_id=finca_uuid,
        planol_id=planol_uuid,
        vehicle_id=vehicle_uuid,
        cap_de_colla_id=cap_de_colla_uuid,
        titol=titol_ot,
        adreca=str(adreca_ot)[:255],
        descripcio=descripcio_ot,
        estat="ASSIGNADA" if operaris_valids else "PENDENT",
        data_planificacio=data_plan,
        hora_inici_prevista=hora_inici_prevista,
        hora_fi_prevista=hora_fi_prevista,
        latitud=lat,
        longitud=lng,
        km_imputats=km_previstos_int,
        cost_flota_real=cost_flota_inicial,
        import_pressupostat=float(pressupost.total or 0.0),
        import_pressupostat_net=base_net,
        preu_venda_hora_aplicat=preu_hora_final,
        pvp_materials_aplicat=float(
            pvp_materials_final.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ),
        cost_materials_picking_pmp=float(
            cost_materials_pmp_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ),
        cost_materials_pmp=float(
            cost_materials_pmp_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ),
    )

    materials_importats = 0
    eines_importades = 0
    operaris_importats = 0

    try:
        db.add(nova_ot)
        await db.flush()

        # 7. Sincronitzar estat del vehicle a ASSIGNAT (coherent amb alta_feina)
        if veh_obj and veh_obj.estat == "OPERATIU":
            veh_obj.estat = "ASSIGNAT"

        # 8. Assignar quadrilla d'operaris (OrdreTreballOperari)
        for op_u in operaris_valids:
            db.add(
                OrdreTreballOperari(
                    empresa_id=empresa_id,
                    ordre_treball_id=nova_ot.id,
                    operari_id=op_u.id,
                    es_cap_de_colla=(op_u.id == cap_de_colla_uuid),
                )
            )
            operaris_importats += 1

        # 9. Vincular eines en custòdia a l'OT
        for uid_e in candidate_eina_uuids:
            eina_obj = eines_db_map.get(uid_e)
            if not eina_obj:
                continue
            if eina_obj.ordre_treball_id and eina_obj.ordre_treball_id != nova_ot.id:
                avisos_importacio.append(
                    f"L'eina '{eina_obj.nom}' estava vinculada a una altra OT i s'ha assignat a {codi_ot}."
                )
            eina_obj.estat = "CUSTODIADA"
            eina_obj.ordre_treball_id = nova_ot.id
            if cap_de_colla_uuid:
                eina_obj.custodiat_per_operari_id = cap_de_colla_uuid
            eines_importades += 1

        # 10. Crear Fulla de Picking + LiniaPicking i reservar estoc disponible atòmicament (FOR UPDATE)
        ordered_valid_materials = [
            (art_id, q_dec)
            for art_id, q_dec in materials_qty_by_article.items()
            if art_id in valid_articles_map
        ]
        if ordered_valid_materials:
            fulla_pk = FullaPicking(
                empresa_id=empresa_id,
                ordre_treball_id=nova_ot.id,
                vehicle_id=vehicle_uuid,
                estat_picking="PENDENT",
            )
            db.add(fulla_pk)
            await db.flush()

            for art_id, q_dec in ordered_valid_materials:
                q_req = float(q_dec.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
                art_obj = valid_articles_map[art_id]
                target_mag_id = materials_mag_by_article.get(art_id) or default_mag_id
                stmt_estoc = select(EstocMagatzem).where(
                    EstocMagatzem.article_id == art_id,
                    EstocMagatzem.empresa_id == empresa_id,
                )
                if target_mag_id is not None:
                    stmt_estoc = stmt_estoc.where(EstocMagatzem.magatzem_id == target_mag_id)
                stmt_estoc = stmt_estoc.order_by(EstocMagatzem.quantitat_fisica.desc()).with_for_update()
                estocs = list((await db.execute(stmt_estoc)).scalars().all())

                remaining = q_req
                resolved_mag_id: Optional[uuid.UUID] = (
                    estocs[0].magatzem_id if estocs else target_mag_id
                )
                for estoc in estocs:
                    if remaining <= 0:
                        break
                    disp = max(
                        0.0,
                        float(estoc.quantitat_fisica or 0.0)
                        - float(estoc.quantitat_virtual_reservada or 0.0),
                    )
                    if disp <= 0:
                        continue
                    take = min(disp, remaining)
                    estoc.quantitat_virtual_reservada = (
                        float(estoc.quantitat_virtual_reservada or 0.0) + take
                    )
                    if resolved_mag_id is None:
                        resolved_mag_id = estoc.magatzem_id
                    remaining -= take

                if remaining > 0.0005:
                    reservat = max(0.0, round(q_req - remaining, 3))
                    avisos_importacio.append(
                        f"Estoc insuficient per a '{art_obj.nom}': importat al picking ({q_req:g}), reservat {reservat:g} de {q_req:g}."
                    )

                db.add(
                    LiniaPicking(
                        empresa_id=empresa_id,
                        picking_id=fulla_pk.id,
                        article_id=art_id,
                        magatzem_id=resolved_mag_id,
                        quantitat_prevista=q_req,
                        quantitat_carregada_pick_in=0.0,
                        quantitat_retornada_pick_out=0.0,
                        quantitat_mermada=0.0,
                    )
                )
                materials_importats += 1

        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # Sincronitzar OT i picking al disc sobirà (coherent amb alta_feina, restaurant context RLS post-commit)
    from app.api.v1.gestio.feines import _sincronitzar_feina_disc, build_feina_response
    from app.core.db import set_tenant_context

    try:
        await set_tenant_context(
            db,
            str(empresa_id),
            is_superadmin=False,
            role=str(claims.get("rol") or "BOSS"),
        )
        f_resp = await build_feina_response(nova_ot, db, empresa_id)
        await _sincronitzar_feina_disc(db, empresa_id, f_resp, nova_ot.estat)
    except Exception as exc:
        logger.warning("No s'ha pogut sincronitzar la nova OT %s al disc sobirà: %s", nova_ot.id, exc)

    detalls["ordre_treball_id"] = str(nova_ot.id)
    await desar_detalls_pressupost_disc(db, empresa_id, pressupost, detalls)

    return {
        "status": "convertit",
        "pressupost_id": str(pressupost.id),
        "ordre_treball_id": str(nova_ot.id),
        "codi_ot": nova_ot.codi,
        "materials_importats": materials_importats,
        "eines_importades": eines_importades,
        "operaris_importats": operaris_importats,
        "hores_previstes": float(hores_previstes_total),
        "preu_venda_hora_aplicat": float(preu_hora_final),
        "km_previstos": km_previstos_int,
        "avisos": avisos_importacio,
    }


@router.post("/generar-ia")
async def generar_pressupost_ia(
    prompt: Optional[str] = Query(None, description="Descripció del pressupost per a la IA"),
    client_id: Optional[uuid.UUID] = Query(None, description="Client opcional"),
    body: Optional[GenerarPressupostIABody] = Body(default=None),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(get_current_user_claims),
) -> Dict[str, Any]:
    """Genera un esborrany HITL complet de pressupost via Copilot IA local + Autoaprenentatge sobirà."""
    titol_eff = (body.titol if body and body.titol else "").strip()
    desc_eff = (body.descripcio if body and body.descripcio else "").strip()
    prompt_eff = ((body.prompt if body and body.prompt else prompt) or "").strip()
    client_id_eff = body.client_id if (body and body.client_id) else client_id
    if not (prompt_eff or titol_eff or desc_eff):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cal indicar una descripció o títol de la feina per generar la proposta amb el Copilot IA.",
        )

    empresa_id_str = claims.get("empresa_id")
    if not empresa_id_str:
        raise HTTPException(status_code=400, detail="Falta el tenant al token.")
    empresa_id = uuid.UUID(empresa_id_str)
    rol = str(claims.get("rol") or "").upper()

    res_emp = await db.execute(select(Empresa).where(Empresa.id == empresa_id))
    empresa = res_emp.scalar_one_or_none()
    await SovereignStorageGateway.autocurar_config_tunel_empresa(db, empresa, commit=True)
    if (
        not empresa
        or not getattr(empresa, "feature_copilot_ia", False)
        or not getattr(empresa, "node_ia_actiu", False)
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "COPILOT_DESACTIVAT",
                "message": "El Copilot IA local està desactivat per a aquesta empresa. Zero fallback a Hetzner.",
            },
        )

    from app.services.copilot.quote_learning_service import (
        generar_proposta_pressupost_autoaprenentatge,
    )

    return await generar_proposta_pressupost_autoaprenentatge(
        db=db,
        empresa=empresa,
        rol=rol,
        titol=titol_eff or None,
        descripcio=desc_eff or None,
        prompt=prompt_eff or None,
        client_id=client_id_eff,
        finca_id=body.finca_id if body else None,
        adreca_obra=body.adreca_obra if body else None,
        data_prevista=body.data_prevista if body else None,
    )
