import secrets
import string
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import bcrypt
import filetype
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.operari_pwa.jornada import (
    JornadaInici,
    actualitzar_posicio_usuari,
    broadcast_operari_gps,
    es_coord_gps_valida,
)
from app.core.db import get_db_with_tenant_context
from app.core.security import require_roles, veto_enginyer_finances
from app.models.models import (
    AuditoriaRegistreJornada,
    EinaCustodia,
    Empresa,
    Incidencia,
    OrdreTreball,
    OrdreTreballOperari,
    OrdreTreballTramTemps,
    RegistreJornadaLaboral,
    TiquetCombustible,
    Usuari,
    Vehicle,
)
from app.services.control_horari_service import (
    calcular_hores_jornada,
    resoldre_hores_reals_registre,
)
from app.services.flota_service import (
    sincronitzar_assignacio_des_de_operari,
    sincronitzar_operari_al_disc_empresa,
)
from app.services.ocr_service import (
    consolidar_i_validar_ocr_operari,
    processar_ocr_document_operari,
)
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.telegram_service import send_telegram_direct_message

router = APIRouter(
    prefix="/gestio/operaris",
    tags=["Gestió Operaris"],
    dependencies=[Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"]))],
)

EXTENSIONS_PERMESES_OCR_OPERARI = (
    ".md",
    ".markdown",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".txt",
    ".doc",
    ".docx",
)
MAX_FILE_SIZE_OPERARI_BYTES = 10 * 1024 * 1024  # 10 MB màxim


def _validar_fitxer_ocr_operari(file_bytes: bytes, filename: Optional[str]) -> str:
    """Valida que l'arxiu sigui .md, .pdf, .jpg, .png, .txt, .doc o .docx i compleixi límits de seguretat."""
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Fitxer buit")
    if len(file_bytes) > MAX_FILE_SIZE_OPERARI_BYTES:
        raise HTTPException(
            status_code=400,
            detail="El fitxer supera el límit màxim de 10 MB permès.",
        )

    fname = (filename or "document.pdf").strip()
    fname_lower = fname.lower()
    ext = "." + fname_lower.rsplit(".", 1)[-1] if "." in fname_lower else ""

    kind = filetype.guess(file_bytes)
    is_pdf = file_bytes.startswith(b"%PDF") or ext == ".pdf"
    is_docx = file_bytes.startswith(b"PK\x03\x04") or ext == ".docx"
    is_doc = file_bytes.startswith(b"\xd0\xcf\x11\xe0") or ext == ".doc"
    is_image = (
        (kind is not None and kind.mime in ("image/jpeg", "image/png", "image/webp"))
        or file_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG"))
        or ext in (".jpg", ".jpeg", ".png")
    )
    is_text = ext in (".md", ".markdown", ".txt", ".doc")
    if not is_text:
        try:
            file_bytes.decode("utf-8")
            is_text = True
        except Exception:
            is_text = False

    if not (is_pdf or is_docx or is_doc or is_image or is_text):
        raise HTTPException(
            status_code=400,
            detail="Format d'arxiu no suportat. Formats admesos: .md, .pdf, .jpg, .png, .txt, .doc, .docx",
        )
    return ext or ".pdf"


class OperariCreate(BaseModel):
    nif: str = Field(..., max_length=20)
    nom: str = Field(..., max_length=100)
    cognoms: str = Field("", max_length=100)
    telefon: str = Field(..., max_length=20)
    email: Optional[str] = Field(None, max_length=150)
    rol: str = Field("OPERARI", max_length=30)
    especialitat: str = Field("SISTEMES_REG", max_length=50)
    cost_hora_eur: float = Field(22.50)
    salari_mensual_brut: Optional[float] = Field(default=None, ge=0.0)
    cost_ss_mensual: Optional[float] = Field(default=None, ge=0.0)
    carnet_conduir: str = Field("B", max_length=20)
    carnet_caducitat: Optional[date] = None
    prl_certificat_vigencia: Optional[date] = None
    te_cap_vigent: bool = False
    certificats_prl: List[str] = Field(default_factory=list)
    documents_processats: Optional[List[Dict[str, Any]]] = None
    vehicle_assignat_id: Optional[uuid.UUID] = None
    telegram_chat_id: Optional[int] = None


class OperariUpdate(BaseModel):
    nom: Optional[str] = Field(None, max_length=100)
    cognoms: Optional[str] = Field(None, max_length=100)
    nif: Optional[str] = Field(None, max_length=20)
    telefon: Optional[str] = Field(None, max_length=20)
    email: Optional[str] = Field(None, max_length=150)
    rol: Optional[str] = Field(None, max_length=30)
    especialitat: Optional[str] = Field(None, max_length=50)
    estat_operatiu: Optional[str] = Field(None, max_length=30)
    estat: Optional[str] = Field(None, max_length=20)
    cost_hora_eur: Optional[float] = None
    salari_mensual_brut: Optional[float] = Field(default=None, ge=0.0)
    cost_ss_mensual: Optional[float] = Field(default=None, ge=0.0)
    carnet_conduir: Optional[str] = Field(None, max_length=20)
    carnet_caducitat: Optional[date] = None
    prl_certificat_vigencia: Optional[date] = None
    te_cap_vigent: Optional[bool] = None
    certificats_prl: Optional[List[str]] = None
    cap_de_grup_id: Optional[uuid.UUID] = None
    vehicle_assignat_id: Optional[uuid.UUID] = None
    telegram_chat_id: Optional[int] = None


class PosicioGpsPunt(BaseModel):
    latitud: float
    longitud: float
    timestamp: Optional[datetime] = None
    origen: str
    etiqueta: str
    feina_codi: Optional[str] = None


class OperariResponse(BaseModel):
    id: uuid.UUID
    nif: str
    nom: str
    cognoms: str = ""
    email: Optional[str] = None
    telefon: Optional[str] = None
    rol: str = "OPERARI"
    especialitat: Optional[str] = "SISTEMES_REG"
    estat_operatiu: Optional[str] = "DISPONIBLE"
    estat: str = "ACTIU"
    cost_hora_eur: Optional[float] = 22.50
    salari_mensual_brut: Optional[float] = None
    cost_ss_mensual: Optional[float] = None
    carnet_conduir: str = "B"
    carnet_caducitat: Optional[date] = None
    prl_certificat_vigencia: Optional[date] = None
    te_cap_vigent: bool = False
    certificats_prl: List[str] = Field(default_factory=list)
    alertes_copilot: List[Dict[str, Any]] = Field(default_factory=list)
    documents_pendents: List[str] = Field(default_factory=list)
    pin_bloquejat: bool = False
    intents_pin_fallits: int = 0
    cap_de_grup_id: Optional[uuid.UUID] = None
    vehicle_assignat_id: Optional[uuid.UUID] = None
    vehicle_habitual: Optional[Dict[str, Any]] = None
    total_eines_assignades: int = 0
    latitud: Optional[float] = None
    longitud: Optional[float] = None
    posicio_actualitzada_at: Optional[datetime] = None
    posicio_origen: Optional[str] = None
    posicio_precisio_m: Optional[float] = None
    posicio_sortida: Optional[PosicioGpsPunt] = None
    posicio_arribada: Optional[PosicioGpsPunt] = None
    jornada_activa: bool = False
    jornada_inici_at: Optional[datetime] = None
    pin_generat: Optional[str] = None
    login_url: Optional[str] = None
    telegram_chat_id: Optional[int] = None
    dispositiu_referencia: Optional[str] = None
    requereix_rexifrat_idb: bool = False

    model_config = ConfigDict(from_attributes=True)


class MetricsOperarisResponse(BaseModel):
    total_operaris: int
    compliment_horari_avui_percent: float
    valoracio_mitjana_clients: float
    km_conduits_mes: int
    total_eines_assignades: int


class ShiftResponse(BaseModel):
    id: uuid.UUID
    data_jornada: date
    hora_inici: Optional[datetime] = None
    hora_fi: Optional[datetime] = None
    estat: str
    tancament_automatic: bool = False
    motiu_incidencia: Optional[str] = None
    hores_ordinaries: float = 0.0
    hores_extraordinaries: float = 0.0
    version_id: int = 1

    model_config = ConfigDict(from_attributes=True)


class RegularitzarShiftRequest(BaseModel):
    shift_id: uuid.UUID
    hora_inici: datetime
    hora_fi: datetime
    motiu_justificatiu: str
    version_id: int


class EinaCustodiaResponse(BaseModel):
    id: uuid.UUID
    nom: str
    model: Optional[str] = None
    numero_serie: str
    referencia_fabricant: Optional[str] = None
    estat: str

    model_config = ConfigDict(from_attributes=True)


class IncidenciaResponse(BaseModel):
    id: uuid.UUID
    ambit: str
    estat: str
    text_observacions: Optional[str] = None
    audio_path: Optional[str] = None
    foto_path: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class FeinaResponse(BaseModel):
    id: uuid.UUID
    codi: str
    titol: str
    adreca: str
    descripcio: Optional[str] = None
    estat: str
    data_planificacio: date
    hora_inici_prevista: Optional[datetime] = None
    hora_fi_prevista: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


def generar_pin() -> str:
    """Genera un PIN numèric segur de 4 dígits."""
    return "".join(secrets.choice(string.digits) for _ in range(4))


def hash_pin(pin: str) -> str:
    """Hashea el PIN utilitzant bcrypt directament."""
    return bcrypt.hashpw(pin.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


async def verificar_permisos_boss(request: Request) -> str:
    """Comprova que l'usuari té rol BOSS o SECRETARIA."""
    if not request.state.empresa_id:
        raise HTTPException(status_code=401, detail="No identificat")
    return str(request.state.empresa_id)


def _calcular_alertes_copilot_operari(
    op: Usuari, avui: Optional[date] = None
) -> tuple[List[Dict[str, Any]], List[str]]:
    """Calcula les alertes del Copilot per a un operari:
    - Caducitat de carnet o PRL (caducat o a <= 30 dies / 1 mes de caducar).
    - Manca de documents/dates de RRHH (sempre NO bloquejant per a l'alta).
    """
    avui = avui or date.today()
    alertes: List[Dict[str, Any]] = []
    documents_pendents: List[str] = []

    if op.carnet_caducitat:
        dies_c = (op.carnet_caducitat - avui).days
        if dies_c < 0:
            alertes.append(
                {
                    "codi": "CARNET_CADUCAT",
                    "severitat": "CRITICAL",
                    "estat": "CADUCAT",
                    "concepte": "Carnet de Conduir",
                    "data_caducitat": op.carnet_caducitat.isoformat(),
                    "dies_restants": dies_c,
                    "bloquejant_alta": False,
                    "missatge": (
                        f"Alerta Copilot: El carnet de conduir ({op.carnet_conduir or 'B'}) de {op.nom} "
                        f"està CADUCAT des del {op.carnet_caducitat.isoformat()} ({abs(dies_c)} dies vençut)."
                    ),
                }
            )
        elif dies_c <= 30:
            alertes.append(
                {
                    "codi": "CARNET_PROPER_CADUCAR",
                    "severitat": "WARNING",
                    "estat": "PROPER_A_CADUCAR",
                    "concepte": "Carnet de Conduir",
                    "data_caducitat": op.carnet_caducitat.isoformat(),
                    "dies_restants": dies_c,
                    "bloquejant_alta": False,
                    "missatge": (
                        f"Alerta Copilot: El carnet de conduir ({op.carnet_conduir or 'B'}) de {op.nom} "
                        f"caduca en menys d'un mes ({dies_c} dies restants, el {op.carnet_caducitat.isoformat()})."
                    ),
                }
            )
    else:
        documents_pendents.append("CARNET_CONDUIR")

    if op.prl_certificat_vigencia:
        dies_prl = (op.prl_certificat_vigencia - avui).days
        if dies_prl < 0:
            alertes.append(
                {
                    "codi": "PRL_CADUCAT",
                    "severitat": "CRITICAL",
                    "estat": "CADUCAT",
                    "concepte": "Certificat PRL",
                    "data_caducitat": op.prl_certificat_vigencia.isoformat(),
                    "dies_restants": dies_prl,
                    "bloquejant_alta": False,
                    "missatge": (
                        f"Alerta Copilot: El Certificat PRL de {op.nom} està CADUCAT des del "
                        f"{op.prl_certificat_vigencia.isoformat()} ({abs(dies_prl)} dies vençut)."
                    ),
                }
            )
        elif dies_prl <= 30:
            alertes.append(
                {
                    "codi": "PRL_PROPER_CADUCAR",
                    "severitat": "WARNING",
                    "estat": "PROPER_A_CADUCAR",
                    "concepte": "Certificat PRL",
                    "data_caducitat": op.prl_certificat_vigencia.isoformat(),
                    "dies_restants": dies_prl,
                    "bloquejant_alta": False,
                    "missatge": (
                        f"Alerta Copilot: El Certificat PRL de {op.nom} caduca en menys d'un mes "
                        f"({dies_prl} dies restants, el {op.prl_certificat_vigencia.isoformat()})."
                    ),
                }
            )
    else:
        documents_pendents.append("CERTIFICAT_PRL")

    if documents_pendents:
        noms_map = {
            "CARNET_CONDUIR": "Carnet de Conduir",
            "CERTIFICAT_PRL": "Certificat PRL",
        }
        llista_txt = ", ".join(noms_map.get(c, c) for c in documents_pendents)
        alertes.append(
            {
                "codi": "MANCA_DOCUMENTACIO_RRHH",
                "severitat": "INFO",
                "estat": "DOCUMENTACIO_INCOMPLETA_NO_BLOQUEJANT",
                "concepte": "Expedient Documental RRHH",
                "documents_pendents": documents_pendents,
                "bloquejant_alta": False,
                "missatge": f"Avís Copilot (No bloquejant): Manca acreditar vigència de {llista_txt}.",
            }
        )

    return alertes, documents_pendents


async def _persistir_alertes_operari_disc(
    db: AsyncSession,
    emp_uuid: uuid.UUID,
    op: Usuari,
    alertes: List[Dict[str, Any]],
) -> None:
    """Desa al disc dur del client totes les alertes de caducitat i manca de documents de l'operari."""
    for al in alertes:
        codi_al = str(al.get("codi", "ALERTA")).lower()
        alerta_id = f"alerta_operari_{op.id}_{codi_al}"
        try:
            await SovereignStorageGateway.desar_entitat_json(
                db=db,
                empresa_id=emp_uuid,
                categoria="alertes_operaris",
                item_id=alerta_id,
                dades={
                    "id": alerta_id,
                    "operari_id": str(op.id),
                    "nom_operari": f"{op.nom or ''} {op.cognoms or ''}".strip(),
                    "nif": op.nif,
                    **al,
                },
            )
        except Exception:
            pass


async def _build_operari_response(
    db: AsyncSession, emp_uuid: uuid.UUID, op: Usuari, idx: int = 0, rol: str = "BOSS"
) -> OperariResponse:
    """Construeix el DTO complet d'Operari amb eines reals, vehicle 1:1, geolocalització i alertes Copilot."""
    op_resp = OperariResponse.model_validate(op)
    rol_norm = (rol or "").strip().upper()
    if rol_norm == "ENGINYER":
        op_resp.cost_hora_eur = None
        op_resp.salari_mensual_brut = None
        op_resp.cost_ss_mensual = None
    elif rol_norm == "SECRETARIA" and bool(getattr(op, "es_alta_direccio", False)):
        op_resp.salari_mensual_brut = None
        op_resp.cost_ss_mensual = None
    op_resp.te_cap_vigent = bool(getattr(op, "te_cap", False))
    op_resp.certificats_prl = list(getattr(op, "_certificats_prl", []))
    alertes, docs_pendents = _calcular_alertes_copilot_operari(op)
    op_resp.alertes_copilot = alertes
    op_resp.documents_pendents = docs_pendents

    # 1. Total eines assignades reals
    stmt_eines = select(func.count(EinaCustodia.id)).where(
        EinaCustodia.empresa_id == emp_uuid,
        EinaCustodia.custodiat_per_operari_id == op.id,
    )
    total_eines = (await db.execute(stmt_eines)).scalar() or 0
    op_resp.total_eines_assignades = int(total_eines)

    # 2. Vehicle habitual real (cerca bidireccional: vehicle_assignat_id o conductor_habitual_id)
    stmt_v = select(Vehicle).where(
        Vehicle.empresa_id == emp_uuid,
        or_(
            Vehicle.id == op.vehicle_assignat_id,
            Vehicle.conductor_habitual_id == op.id,
        ),
    )
    v_res = await db.execute(stmt_v)
    veh = v_res.scalars().first()
    if veh:
        op_resp.vehicle_habitual = {
            "id": str(veh.id),
            "matricula": veh.matricula,
            "model": f"{veh.marca} {veh.model}".strip(),
        }
        if not op_resp.vehicle_assignat_id:
            op_resp.vehicle_assignat_id = veh.id

    # 3. Posició GPS REAL de l'operari (actual, sortida i arribada — Zero Mock Data)
    # Prioritza els registres GPS vàlids més recents entre:
    #   a) Telemetria en directe / última ubicació real a `usuaris` (tracking PWA)
    #   b) Sortides de trajecte i arribades/finalitzacions d'obra (`ordres_treball` + `ordres_treball_trams_temps`)
    #   c) Fitxatges de control horari amb GPS real (`registres_jornada_laboral`: entrada = sortida, sortida = retorn/arribada)
    def _parse_geo_str(raw: Optional[str]) -> Optional[tuple[float, float]]:
        if not raw or "," not in raw:
            return None
        try:
            parts = [float(p.strip()) for p in raw.split(",")]
            if len(parts) >= 2 and es_coord_gps_valida(parts[0], parts[1]):
                return (round(parts[0], 6), round(parts[1], 6))
        except (ValueError, TypeError):
            return None
        return None

    def _norm_ts(dt: Optional[datetime]) -> datetime:
        if dt is None:
            return epoch_min
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    candidats_gps: List[tuple[datetime, float, float, str]] = []
    candidats_sortida: List[tuple[datetime, PosicioGpsPunt]] = []
    candidats_arribada: List[tuple[datetime, PosicioGpsPunt]] = []
    epoch_min = datetime(1970, 1, 1, tzinfo=timezone.utc)

    # 3a) Última posició GPS en directe desada a `usuaris` (tracking PWA)
    prec_raw = getattr(op, "ultima_posicio_precisio_m", None)
    op_resp.posicio_precisio_m = round(float(prec_raw), 2) if prec_raw is not None else None
    if es_coord_gps_valida(
        getattr(op, "ultima_latitud", None), getattr(op, "ultima_longitud", None)
    ):
        ts_usr = _norm_ts(getattr(op, "ultima_posicio_at", None) or op.updated_at)
        candidats_gps.append(
            (
                ts_usr,
                round(float(op.ultima_latitud), 6),  # type: ignore[arg-type]
                round(float(op.ultima_longitud), 6),  # type: ignore[arg-type]
                "GPS_TEMPS_REAL",
            )
        )

    # 3b) Ordres de treball de l'operari amb GPS de sortida de trajecte o arribada/fi d'obra
    stmt_ots_gps = (
        select(OrdreTreball)
        .where(
            OrdreTreball.empresa_id == emp_uuid,
            or_(
                OrdreTreball.cap_de_colla_id == op.id,
                OrdreTreball.id.in_(
                    select(OrdreTreballOperari.ordre_treball_id).where(
                        OrdreTreballOperari.empresa_id == emp_uuid,
                        OrdreTreballOperari.operari_id == op.id,
                    )
                ),
            ),
            or_(
                OrdreTreball.gps_sortida_lat.is_not(None),
                OrdreTreball.gps_inici_lat.is_not(None),
                OrdreTreball.gps_fi_lat.is_not(None),
            ),
        )
        .order_by(OrdreTreball.updated_at.desc())
        .limit(5)
    )
    ots_gps = list((await db.execute(stmt_ots_gps)).scalars().all())
    ot_codi_map: Dict[uuid.UUID, str] = {ot.id: ot.codi for ot in ots_gps}
    for ot in ots_gps:
        if es_coord_gps_valida(getattr(ot, "gps_sortida_lat", None), getattr(ot, "gps_sortida_lng", None)):
            ts_sort = _norm_ts(getattr(ot, "hora_sortida_trajecte", None) or ot.updated_at)
            lat_s = round(float(ot.gps_sortida_lat), 6)  # type: ignore[arg-type]
            lng_s = round(float(ot.gps_sortida_lng), 6)  # type: ignore[arg-type]
            candidats_gps.append((ts_sort, lat_s, lng_s, "SORTIDA_TRAJECTE"))
            candidats_sortida.append(
                (
                    ts_sort,
                    PosicioGpsPunt(
                        latitud=lat_s,
                        longitud=lng_s,
                        timestamp=ts_sort if ts_sort != epoch_min else None,
                        origen="SORTIDA_TRAJECTE",
                        etiqueta=f"Sortida cap a {ot.codi}",
                        feina_codi=ot.codi,
                    ),
                )
            )
        if es_coord_gps_valida(ot.gps_fi_lat, ot.gps_fi_lng):
            ts_fi = _norm_ts(ot.hora_fi_real or ot.updated_at)
            lat_f = round(float(ot.gps_fi_lat), 6)  # type: ignore[arg-type]
            lng_f = round(float(ot.gps_fi_lng), 6)  # type: ignore[arg-type]
            candidats_arribada.append(
                (
                    ts_fi,
                    PosicioGpsPunt(
                        latitud=lat_f,
                        longitud=lng_f,
                        timestamp=ts_fi if ts_fi != epoch_min else None,
                        origen="FI_FEINA",
                        etiqueta=f"Finalització obra {ot.codi}",
                        feina_codi=ot.codi,
                    ),
                )
            )
        elif es_coord_gps_valida(ot.gps_inici_lat, ot.gps_inici_lng):
            ts_ini = _norm_ts(ot.hora_inici_real or ot.updated_at)
            lat_i = round(float(ot.gps_inici_lat), 6)  # type: ignore[arg-type]
            lng_i = round(float(ot.gps_inici_lng), 6)  # type: ignore[arg-type]
            candidats_arribada.append(
                (
                    ts_ini,
                    PosicioGpsPunt(
                        latitud=lat_i,
                        longitud=lng_i,
                        timestamp=ts_ini if ts_ini != epoch_min else None,
                        origen="ARRIBADA_OBRA",
                        etiqueta=f"Arribada a obra {ot.codi}",
                        feina_codi=ot.codi,
                    ),
                )
            )

    # 3c) Últim tram de feina amb coordenades GPS reals
    stmt_tram = (
        select(OrdreTreballTramTemps)
        .where(
            OrdreTreballTramTemps.empresa_id == emp_uuid,
            OrdreTreballTramTemps.operari_id == op.id,
        )
        .order_by(OrdreTreballTramTemps.hora_inici.desc())
        .limit(5)
    )
    for tr in (await db.execute(stmt_tram)).scalars().all():
        codi_tr = ot_codi_map.get(tr.ordre_treball_id)
        if es_coord_gps_valida(tr.gps_fi_lat, tr.gps_fi_lng):
            ts_tr = _norm_ts(tr.hora_fi or tr.hora_inici)
            lat_f = round(float(tr.gps_fi_lat), 6)  # type: ignore[arg-type]
            lng_f = round(float(tr.gps_fi_lng), 6)  # type: ignore[arg-type]
            candidats_gps.append((ts_tr, lat_f, lng_f, "TRAM_FEINA"))
            candidats_arribada.append(
                (
                    ts_tr,
                    PosicioGpsPunt(
                        latitud=lat_f,
                        longitud=lng_f,
                        timestamp=ts_tr if ts_tr != epoch_min else None,
                        origen="FI_FEINA",
                        etiqueta=f"Finalització obra {codi_tr}" if codi_tr else "Finalització d'obra",
                        feina_codi=codi_tr,
                    ),
                )
            )
            break
        if es_coord_gps_valida(tr.gps_inici_lat, tr.gps_inici_lng):
            ts_tr = _norm_ts(tr.hora_inici)
            lat_i = round(float(tr.gps_inici_lat), 6)  # type: ignore[arg-type]
            lng_i = round(float(tr.gps_inici_lng), 6)  # type: ignore[arg-type]
            candidats_gps.append((ts_tr, lat_i, lng_i, "TRAM_FEINA"))
            candidats_arribada.append(
                (
                    ts_tr,
                    PosicioGpsPunt(
                        latitud=lat_i,
                        longitud=lng_i,
                        timestamp=ts_tr if ts_tr != epoch_min else None,
                        origen="ARRIBADA_OBRA",
                        etiqueta=f"Arribada a obra {codi_tr}" if codi_tr else "Arribada a obra",
                        feina_codi=codi_tr,
                    ),
                )
            )
            break

    # 3d) Últim fitxatge de jornada laboral amb coordenades GPS reals (sortida = entrada torn, arribada = fi torn)
    stmt_jor = (
        select(RegistreJornadaLaboral)
        .where(
            RegistreJornadaLaboral.empresa_id == emp_uuid,
            RegistreJornadaLaboral.usuari_id == op.id,
        )
        .order_by(RegistreJornadaLaboral.hora_inici.desc())
        .limit(5)
    )
    jornades_recents = list((await db.execute(stmt_jor)).scalars().all())
    jornada_oberta = next((j for j in jornades_recents if j.estat == "EN_CURS"), None)
    op_resp.jornada_activa = jornada_oberta is not None
    op_resp.jornada_inici_at = jornada_oberta.hora_inici if jornada_oberta else None

    for jor in jornades_recents:
        coords_fi = _parse_geo_str(jor.geolocalitzacio_fi)
        coords_ini = _parse_geo_str(jor.geolocalitzacio_inici)
        if coords_fi is not None:
            ts_j_fi = _norm_ts(jor.hora_fi or jor.hora_inici)
            candidats_gps.append((ts_j_fi, coords_fi[0], coords_fi[1], "FITXATGE_JORNADA"))
            candidats_arribada.append(
                (
                    ts_j_fi,
                    PosicioGpsPunt(
                        latitud=coords_fi[0],
                        longitud=coords_fi[1],
                        timestamp=ts_j_fi if ts_j_fi != epoch_min else None,
                        origen="FITXATGE_SORTIDA",
                        etiqueta="Retorn / Fi de jornada",
                    ),
                )
            )
        if coords_ini is not None:
            ts_j_ini = _norm_ts(jor.hora_inici)
            candidats_gps.append((ts_j_ini, coords_ini[0], coords_ini[1], "FITXATGE_JORNADA"))
            candidats_sortida.append(
                (
                    ts_j_ini,
                    PosicioGpsPunt(
                        latitud=coords_ini[0],
                        longitud=coords_ini[1],
                        timestamp=ts_j_ini if ts_j_ini != epoch_min else None,
                        origen="FITXATGE_ENTRADA",
                        etiqueta="Inici de jornada",
                    ),
                )
            )
        if coords_fi is not None or coords_ini is not None:
            break

    if candidats_gps:
        candidats_gps.sort(key=lambda item: item[0], reverse=True)
        ts_best, lat_best, lng_best, origen_best = candidats_gps[0]
        op_resp.latitud = lat_best
        op_resp.longitud = lng_best
        op_resp.posicio_actualitzada_at = ts_best if ts_best != epoch_min else None
        op_resp.posicio_origen = origen_best
    else:
        op_resp.latitud = None
        op_resp.longitud = None
        op_resp.posicio_actualitzada_at = None
        op_resp.posicio_origen = None

    if candidats_sortida:
        candidats_sortida.sort(key=lambda item: item[0], reverse=True)
        op_resp.posicio_sortida = candidats_sortida[0][1]
    else:
        op_resp.posicio_sortida = None

    if candidats_arribada:
        candidats_arribada.sort(key=lambda item: item[0], reverse=True)
        op_resp.posicio_arribada = candidats_arribada[0][1]
    else:
        op_resp.posicio_arribada = None

    return op_resp


@router.get("", response_model=List[OperariResponse])
async def llistar_operaris(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
) -> List[OperariResponse]:
    rol = str(claims.get("rol", "BOSS")).upper()
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = (
        select(Usuari)
        .where(
            Usuari.empresa_id == emp_uuid,
            Usuari.rol.in_(["OPERARI", "CAP_DE_COLLA"]),
        )
        .order_by(Usuari.nom.asc())
    )
    result = await db.execute(stmt)
    operaris = result.scalars().all()

    response_list = []
    for idx, op in enumerate(operaris):
        op_resp = await _build_operari_response(db, emp_uuid, op, idx, rol=rol)
        response_list.append(op_resp)

    return response_list


@router.get("/metrics", response_model=MetricsOperarisResponse)
async def obtenir_metrics_operaris(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> MetricsOperarisResponse:
    """Mètriques consolidades de capçalera calculades en temps real (Zero Mock Data)."""
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    # 1. Total plantilla d'operaris actius
    count_operaris_stmt = select(func.count(Usuari.id)).where(
        Usuari.empresa_id == emp_uuid,
        Usuari.rol.in_(["OPERARI", "CAP_DE_COLLA"]),
        Usuari.estat == "ACTIU",
    )
    total_operaris = int((await db.execute(count_operaris_stmt)).scalar() or 0)

    # 2. Compliment d'horari avui (% jornades sense incidències ni auto-tancament)
    avui = date.today()
    jornades_avui_stmt = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.empresa_id == emp_uuid,
        RegistreJornadaLaboral.data_jornada == avui,
    )
    res_jornades = await db.execute(jornades_avui_stmt)
    jornades_avui = res_jornades.scalars().all()
    if not jornades_avui:
        compliment_percent = 0.0
    else:
        sense_incidencia = sum(
            1 for j in jornades_avui if j.estat != "INCIDENCIA" and not j.tancament_automatic
        )
        compliment_percent = round((sense_incidencia / len(jornades_avui)) * 100.0, 1)

    # 3. Valoració mitjana de clients (Zero Mock: 0.0 si no n'hi ha)
    valoracio_mitjana = 0.0

    # 4. Km conduïts aquest mes (Zero Mock: km imputats en OT del mes corrent o diferencial d'odòmetre en tiquets del mes)
    inici_mes = datetime(avui.year, avui.month, 1, tzinfo=timezone.utc)
    km_ot_stmt = select(func.coalesce(func.sum(OrdreTreball.km_imputats), 0)).where(
        OrdreTreball.empresa_id == emp_uuid,
        OrdreTreball.updated_at >= inici_mes,
        OrdreTreball.km_imputats > 0,
    )
    km_conduits = int((await db.execute(km_ot_stmt)).scalar() or 0)
    if km_conduits == 0:
        tiquets_stmt = (
            select(
                TiquetCombustible.vehicle_id,
                func.max(TiquetCombustible.odometre_registrat)
                - func.min(TiquetCombustible.odometre_registrat),
            )
            .where(
                TiquetCombustible.empresa_id == emp_uuid,
                TiquetCombustible.data_tiquet >= inici_mes,
            )
            .group_by(TiquetCombustible.vehicle_id)
        )
        tiquets_rows = (await db.execute(tiquets_stmt)).all()
        km_conduits = int(sum(max(0, int(diff or 0)) for _, diff in tiquets_rows))

    # 5. Total eines en custòdia assignades a operaris
    eines_stmt = select(func.count(EinaCustodia.id)).where(
        EinaCustodia.empresa_id == emp_uuid,
        EinaCustodia.custodiat_per_operari_id.isnot(None),
    )
    total_eines = int((await db.execute(eines_stmt)).scalar() or 0)

    return MetricsOperarisResponse(
        total_operaris=total_operaris,
        compliment_horari_avui_percent=compliment_percent,
        valoracio_mitjana_clients=valoracio_mitjana,
        km_conduits_mes=km_conduits,
        total_eines_assignades=total_eines,
    )


@router.post("", response_model=OperariResponse, status_code=status.HTTP_201_CREATED)
async def alta_operari(
    request: Request,
    operari: OperariCreate,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> OperariResponse:
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    emp_res = await db.execute(select(Empresa).where(Empresa.id == emp_uuid))
    emp = emp_res.scalars().first()
    if emp and getattr(emp, "quota_operaris", None) is not None:
        count_res = await db.execute(
            select(func.count(Usuari.id)).where(
                Usuari.empresa_id == emp_uuid,
                Usuari.rol == "OPERARI",
                Usuari.estat == "ACTIU",
            )
        )
        operaris_actius = count_res.scalar() or 0
        if operaris_actius >= int(emp.quota_operaris):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"S'ha assolit el límit d'operaris de la vostra llicència ({operaris_actius}/{emp.quota_operaris}). "
                    "Contacteu amb l'administració SaaS per ampliar la quota."
                ),
            )

    nif_clean = operari.nif.strip().upper()
    stmt = select(Usuari).where(
        Usuari.empresa_id == emp_uuid, func.upper(Usuari.nif) == nif_clean
    )
    result = await db.execute(stmt)
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Ja existeix un operari amb aquest NIF")

    nou_pin = generar_pin()
    hashed_pin = hash_pin(nou_pin)
    rol_norm = operari.rol.strip().upper() if operari.rol else "OPERARI"
    if rol_norm not in ("OPERARI", "CAP_DE_COLLA"):
        rol_norm = "OPERARI"

    nou_usuari = Usuari(
        id=uuid.uuid4(),
        empresa_id=uuid.UUID(empresa_id),
        nif=nif_clean,
        nom=operari.nom.strip(),
        cognoms=(operari.cognoms or "").strip(),
        email=operari.email.strip().lower() if operari.email else None,
        telefon=operari.telefon.strip(),
        especialitat=operari.especialitat,
        cost_hora_eur=operari.cost_hora_eur,
        salari_mensual_brut=float(operari.salari_mensual_brut) if operari.salari_mensual_brut is not None else 0.0,
        cost_ss_mensual=float(operari.cost_ss_mensual) if operari.cost_ss_mensual is not None else 0.0,
        carnet_conduir=operari.carnet_conduir or "B",
        carnet_caducitat=operari.carnet_caducitat,
        prl_certificat_vigencia=operari.prl_certificat_vigencia,
        rol=rol_norm,
        estat="ACTIU",
        pin_hash=hashed_pin,
        telegram_chat_id=operari.telegram_chat_id,
    )
    nou_usuari.te_cap = bool(operari.te_cap_vigent)
    setattr(nou_usuari, "_certificats_prl", list(operari.certificats_prl or []))
    db.add(nou_usuari)
    await db.flush()

    if operari.vehicle_assignat_id:
        await sincronitzar_assignacio_des_de_operari(
            db, emp_uuid, nou_usuari, operari.vehicle_assignat_id
        )

    rol_caller = str(claims.get("rol", "BOSS")).upper()
    resp_obj = await _build_operari_response(db, emp_uuid, nou_usuari, rol=rol_caller)
    extra_disc = resp_obj.model_dump(mode="json", exclude={"pin_generat"})
    if operari.documents_processats:
        extra_disc["documents_processats"] = operari.documents_processats
    await sincronitzar_operari_al_disc_empresa(db, emp_uuid, nou_usuari, extra_disc)
    await _persistir_alertes_operari_disc(db, emp_uuid, nou_usuari, resp_obj.alertes_copilot)
    resp_obj.pin_generat = nou_pin
    resp_obj.login_url = "/operari/login"
    await db.commit()

    if nou_usuari.telegram_chat_id:
        await send_telegram_direct_message(
            emp_uuid,
            nou_usuari.telegram_chat_id,
            (
                f"👋 Hola {nou_usuari.nom}, ja tens compte actiu a Sevalor Suite.\n"
                f"El teu PIN temporal d'accés és: <code>{nou_pin}</code>\n"
                f"Enrola el terminal a /operari/login amb aquest compte de Telegram."
            ),
        )
    return resp_obj


@router.get("/{operari_id}", response_model=OperariResponse)
async def obtenir_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA", "ENGINYER"])),
) -> OperariResponse:
    """Retorna el detall complet d'un operari amb el seu vehicle habitual (Zero Mock)."""
    rol = str(claims.get("rol", "BOSS")).upper()
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(Usuari).where(
        Usuari.id == operari_id,
        Usuari.empresa_id == emp_uuid,
        Usuari.rol.in_(["OPERARI", "CAP_DE_COLLA"]),
    )
    result = await db.execute(stmt)
    usuari = result.scalars().first()
    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    return await _build_operari_response(db, emp_uuid, usuari, rol=rol)


@router.put("/{operari_id}", response_model=OperariResponse)
async def actualitzar_operari(
    request: Request,
    operari_id: uuid.UUID,
    payload: OperariUpdate,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> OperariResponse:
    """Actualitza les dades d'un operari (només BOSS i SECRETARIA; Veto d'Enginyer HTTP 403)."""
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(Usuari).where(
        Usuari.id == operari_id,
        Usuari.empresa_id == emp_uuid,
        Usuari.rol.in_(["OPERARI", "CAP_DE_COLLA"]),
    )
    result = await db.execute(stmt)
    usuari = result.scalars().first()
    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    if payload.nif is not None:
        nif_clean = payload.nif.strip().upper()
        if nif_clean != usuari.nif:
            res_nif = await db.execute(
                select(Usuari).where(
                    Usuari.empresa_id == emp_uuid,
                    func.upper(Usuari.nif) == nif_clean,
                    Usuari.id != operari_id,
                )
            )
            if res_nif.scalars().first():
                raise HTTPException(
                    status_code=400, detail="Ja existeix un altre usuari amb aquest NIF"
                )
            usuari.nif = nif_clean

    if payload.nom is not None and payload.nom.strip():
        usuari.nom = payload.nom.strip()
    if payload.cognoms is not None:
        usuari.cognoms = payload.cognoms.strip()
    if payload.telefon is not None and payload.telefon.strip():
        usuari.telefon = payload.telefon.strip()
    if payload.email is not None:
        usuari.email = payload.email.strip().lower() if payload.email.strip() else None
    if payload.rol is not None:
        rol_norm = payload.rol.strip().upper()
        if rol_norm in ("OPERARI", "CAP_DE_COLLA"):
            usuari.rol = rol_norm
    if payload.especialitat is not None and payload.especialitat.strip():
        usuari.especialitat = payload.especialitat.strip()
    if payload.estat_operatiu is not None and payload.estat_operatiu.strip():
        usuari.estat_operatiu = payload.estat_operatiu.strip().upper()
    if payload.estat is not None and payload.estat.strip():
        usuari.estat = payload.estat.strip().upper()
    if payload.cost_hora_eur is not None:
        usuari.cost_hora_eur = float(payload.cost_hora_eur)
    rol_caller = str(claims.get("rol", "BOSS")).upper()
    if payload.salari_mensual_brut is not None or payload.cost_ss_mensual is not None:
        if rol_caller == "SECRETARIA" and bool(getattr(usuari, "es_alta_direccio", False)):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tens permisos per modificar el salari d'Alta Direcció.",
            )
        if payload.salari_mensual_brut is not None:
            usuari.salari_mensual_brut = float(payload.salari_mensual_brut)
        if payload.cost_ss_mensual is not None:
            usuari.cost_ss_mensual = float(payload.cost_ss_mensual)
    if payload.carnet_conduir is not None and payload.carnet_conduir.strip():
        usuari.carnet_conduir = payload.carnet_conduir.strip()
    if payload.carnet_caducitat is not None or "carnet_caducitat" in payload.model_fields_set:
        usuari.carnet_caducitat = payload.carnet_caducitat
    if payload.prl_certificat_vigencia is not None or "prl_certificat_vigencia" in payload.model_fields_set:
        usuari.prl_certificat_vigencia = payload.prl_certificat_vigencia
    if payload.te_cap_vigent is not None:
        usuari.te_cap = bool(payload.te_cap_vigent)
    if payload.certificats_prl is not None:
        setattr(usuari, "_certificats_prl", list(payload.certificats_prl))
    if "cap_de_grup_id" in payload.model_fields_set:
        usuari.cap_de_grup_id = payload.cap_de_grup_id
    if "telegram_chat_id" in payload.model_fields_set:
        usuari.telegram_chat_id = payload.telegram_chat_id

    # Sincronització atòmica 1:1 i validació de carnet de conduir si es modifica el vehicle o permís
    if "vehicle_assignat_id" in payload.model_fields_set:
        await sincronitzar_assignacio_des_de_operari(
            db, emp_uuid, usuari, payload.vehicle_assignat_id
        )
    elif usuari.vehicle_assignat_id:
        await sincronitzar_assignacio_des_de_operari(
            db, emp_uuid, usuari, usuari.vehicle_assignat_id
        )

    usuari.updated_at = datetime.now(timezone.utc)
    await db.flush()
    resp_obj = await _build_operari_response(db, emp_uuid, usuari, rol=rol_caller)
    await sincronitzar_operari_al_disc_empresa(
        db, emp_uuid, usuari, resp_obj.model_dump(mode="json", exclude={"pin_generat"})
    )
    await _persistir_alertes_operari_disc(db, emp_uuid, usuari, resp_obj.alertes_copilot)
    await db.commit()
    return resp_obj


@router.post("/{operari_id}/baixa")
async def tramitar_baixa_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, str]:
    """Tramita la baixa laboral d'un operari (només BOSS i SECRETARIA)."""
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(Usuari).where(
        Usuari.id == operari_id,
        Usuari.empresa_id == emp_uuid,
    )
    result = await db.execute(stmt)
    usuari = result.scalars().first()
    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    if usuari.vehicle_assignat_id:
        await sincronitzar_assignacio_des_de_operari(db, emp_uuid, usuari, None)

    usuari.estat = "BAIXA"
    usuari.estat_operatiu = "BAIXA"
    usuari.updated_at = datetime.now(timezone.utc)
    await sincronitzar_operari_al_disc_empresa(db, emp_uuid, usuari, {"vehicle_habitual": None})
    await db.commit()

    return {"status": "OK", "missatge": "Baixa laboral tramitada correctament", "id": str(operari_id)}


@router.post("/{operari_id}/reset-pin")
async def reset_pin_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, Any]:
    empresa_id = await verificar_permisos_boss(request)

    stmt = select(Usuari).where(Usuari.id == operari_id, Usuari.empresa_id == uuid.UUID(empresa_id))
    result = await db.execute(stmt)
    usuari = result.scalars().first()

    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    nou_pin = generar_pin()
    usuari.pin_hash = hash_pin(nou_pin)
    usuari.pin_bloquejat = False
    usuari.intents_pin_fallits = 0
    usuari.requereix_rexifrat_idb = True
    usuari.updated_at = datetime.now(timezone.utc)

    nom_complet = f"{usuari.nom or ''} {usuari.cognoms or ''}".strip()
    nif_str = usuari.nif
    telefon_str = usuari.telefon
    rol_str = usuari.rol
    chat_id = usuari.telegram_chat_id

    incidencia_seg = Incidencia(
        id=uuid.uuid4(),
        empresa_id=uuid.UUID(empresa_id),
        operari_id=usuari.id,
        ambit="SEGURETAT",
        tipus="SEGURETAT_RESTABLIMENT_PIN",
        gravetat="ALTA",
        estat="OBERTA",
        text_observacions=(
            f"Restabliment administratiu de PIN per a {nom_complet} ({telefon_str or nif_str}). "
            "S'ha activat requereix_rexifrat_idb=True."
        ),
    )
    db.add(incidencia_seg)
    await db.commit()

    enviat_telegram = False
    if chat_id:
        enviat_telegram = await send_telegram_direct_message(
            uuid.UUID(empresa_id),
            chat_id,
            (
                f"🔐 <b>Sevalor Suite — Restabliment de PIN</b>\n"
                f"PIN temporal generat per Gestió: <code>{nou_pin}</code>\n"
                f"Es re-xifrarà la memòria segura offline al proper accés."
            ),
        )

    return {
        "missatge": (
            "Nou PIN generat i enviat per Telegram"
            if enviat_telegram
            else "Nou PIN generat (Telegram no vinculat a l'operari)"
        ),
        "canal": "TELEGRAM" if enviat_telegram else "PENDENT_TELEGRAM",
        "id": str(operari_id),
        "nom_complet": nom_complet,
        "nif": nif_str,
        "telefon": telefon_str,
        "rol": rol_str,
        "pin_generat": nou_pin,
        "login_url": "/operari/login",
        "pin_bloquejat": False,
        "intents_pin_fallits": 0,
        "requereix_rexifrat_idb": True,
        "incidencia_seguretat_id": str(incidencia_seg.id),
    }


async def _executar_ocr_operari_i_desar_al_disc(
    db: AsyncSession,
    empresa_id: str,
    all_files: List[UploadFile],
    operari_id: Optional[uuid.UUID] = None,
) -> Dict[str, Any]:
    """Processa 1 o més arxius (.md, .pdf, .jpg, .png, .txt, .doc, .docx) per a alta/edició d'operari,
    extreu i consolida les dades i guarda SEMPRE els fitxers i metadates al disc dur del client.
    """
    emp_uuid = uuid.UUID(str(empresa_id))
    node_ia_url: Optional[str] = None
    vault_token: Optional[str] = None
    try:
        emp_obj = await db.get(Empresa, emp_uuid)
        if emp_obj:
            node_ia_url = getattr(emp_obj, "node_ia_url", None)
            vault_token = getattr(emp_obj, "vault_token", None)
    except Exception:
        pass

    docs_extrets: List[Dict[str, Any]] = []
    for upload in all_files:
        file_bytes = await upload.read()
        if not file_bytes:
            continue
        ext = _validar_fitxer_ocr_operari(file_bytes, upload.filename)
        res = await processar_ocr_document_operari(
            file_bytes,
            node_ia_url=node_ia_url,
            filename=upload.filename,
            vault_token=vault_token,
        )
        doc_uuid = uuid.uuid4()
        safe_filename = f"rrhh_{operari_id or 'draft'}_{doc_uuid.hex[:10]}{ext}"
        content_type = upload.content_type or "application/octet-stream"

        # Guardar SEMPRE l'arxiu físic al disc dur del client
        ruta_disc = await SovereignStorageGateway.pujar_fitxer_binari(
            db=db,
            empresa_id=emp_uuid,
            categoria="documents_operaris",
            nom_fitxer=safe_filename,
            content=file_bytes,
            content_type=content_type,
        )

        res["id_document"] = str(doc_uuid)
        res["nom_fitxer"] = upload.filename or safe_filename
        res["nom_arxiu_disc"] = safe_filename
        res["ruta_arxiu"] = ruta_disc
        docs_extrets.append(res)

        # Guardar metadades individuals del document al disc dur del client
        await SovereignStorageGateway.desar_entitat_json(
            db=db,
            empresa_id=emp_uuid,
            categoria="documents_operaris",
            item_id=f"doc_{doc_uuid}",
            dades={
                "id": str(doc_uuid),
                "operari_id": str(operari_id) if operari_id else None,
                "nif_detectat": res.get("nif"),
                "nom_detectat": res.get("nom"),
                "cognoms_detectats": res.get("cognoms"),
                "tipus_document": res.get("tipus_document"),
                "nom_fitxer_original": upload.filename or safe_filename,
                "nom_arxiu_disc": safe_filename,
                "ruta_arxiu": ruta_disc,
                "hash_sha256": res.get("hash_sha256"),
                "carnet_conduir": res.get("carnet_conduir"),
                "carnet_caducitat": res.get("carnet_caducitat"),
                "prl_certificat_vigencia": res.get("prl_certificat_vigencia"),
                "te_cap_vigent": res.get("te_cap_vigent", False),
                "certificats_prl": res.get("certificats_prl", []),
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )

    if not docs_extrets:
        raise HTTPException(
            status_code=400,
            detail="Cal adjuntar com a mínim un document vàlid (.md, .pdf, .jpg, .png, .txt, .doc, .docx).",
        )

    consolidat = consolidar_i_validar_ocr_operari(docs_extrets)
    # Enriquir documents_processats amb ruta_arxiu i id_document del disc dur del client
    for idx_d, d_proc in enumerate(consolidat.get("documents_processats", [])):
        if idx_d < len(docs_extrets):
            d_proc["id_document"] = docs_extrets[idx_d].get("id_document")
            d_proc["nom_arxiu_disc"] = docs_extrets[idx_d].get("nom_arxiu_disc")
            d_proc["ruta_arxiu"] = docs_extrets[idx_d].get("ruta_arxiu")

    # Guardar esborrany consolidat i alertes del Copilot al disc dur del client
    draft_id = f"ocr_draft_{operari_id or (consolidat.get('nif') or uuid.uuid4().hex[:8])}"
    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=emp_uuid,
        categoria="operaris",
        item_id=draft_id,
        dades=consolidat,
    )
    for al in consolidat.get("alertes_copilot", []):
        codi_al = str(al.get("codi", "ALERTA")).lower()
        alerta_id = f"alerta_ocr_{operari_id or (consolidat.get('nif') or 'draft')}_{codi_al}"
        await SovereignStorageGateway.desar_entitat_json(
            db=db,
            empresa_id=emp_uuid,
            categoria="alertes_operaris",
            item_id=alerta_id,
            dades={
                "id": alerta_id,
                "operari_id": str(operari_id) if operari_id else None,
                "nif": consolidat.get("nif"),
                "nom_operari": f"{consolidat.get('nom') or ''} {consolidat.get('cognoms') or ''}".strip(),
                **al,
            },
        )

    return consolidat


@router.post("/ocr-draft")
async def ocr_operari_draft(
    request: Request,
    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, Any]:
    """Alta Màgica OCR Multi-Document d'Operari (Spec 008).
    Llegeix .md, .pdf, .jpg, .png, .txt, .doc, .docx, guarda sempre al disc dur del client,
    retorna les alertes del Copilot (caducitats o <= 30 dies) i avisa de manca de documents sense bloquejar l'alta.
    """
    empresa_id = await verificar_permisos_boss(request)
    all_files: List[UploadFile] = []
    if files:
        all_files.extend([f for f in files if f and f.filename])
    if file and file.filename and file not in all_files:
        all_files.append(file)
    if not all_files and file:
        all_files.append(file)

    if not all_files:
        raise HTTPException(
            status_code=400,
            detail="Cal adjuntar com a mínim un document d'operari (.md, .pdf, .jpg, .png, .txt, .doc, .docx).",
        )

    return await _executar_ocr_operari_i_desar_al_disc(db, empresa_id, all_files)


@router.post("/alta-dni-ocr")
async def alta_dni_ocr(
    request: Request,
    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, Any]:
    """Endpoint d'extracció OCR de DNI / documentació d'operari (compatible amb `file` i `files`)."""
    empresa_id = await verificar_permisos_boss(request)
    all_files: List[UploadFile] = []
    if files:
        all_files.extend([f for f in files if f and f.filename])
    if file and file not in all_files:
        all_files.append(file)

    if not all_files:
        raise HTTPException(status_code=400, detail="Cal adjuntar un fitxer per a l'OCR.")

    return await _executar_ocr_operari_i_desar_al_disc(db, empresa_id, all_files)


@router.post("/{operari_id}/documents")
async def pujar_documents_operari(
    request: Request,
    operari_id: uuid.UUID,
    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),
    tipus_document: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, Any]:
    """Puja i processa documents de RRHH (.md, .pdf, .jpg, .png, .txt, .doc, .docx) d'un operari existent,
    guardant-los sempre al disc dur del client i actualitzant les dates de carnet/PRL i alertes Copilot.
    """
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(Usuari).where(Usuari.id == operari_id, Usuari.empresa_id == emp_uuid)
    usuari = (await db.execute(stmt)).scalars().first()
    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    all_files: List[UploadFile] = []
    if files:
        all_files.extend([f for f in files if f and f.filename])
    if file and file not in all_files:
        all_files.append(file)

    if not all_files:
        raise HTTPException(status_code=400, detail="Cal adjuntar com a mínim un fitxer.")

    consolidat = await _executar_ocr_operari_i_desar_al_disc(
        db, empresa_id, all_files, operari_id=operari_id
    )

    # Actualitzar camps de l'operari si l'OCR ha detectat noves dates o permisos
    if consolidat.get("carnet_conduir"):
        usuari.carnet_conduir = consolidat["carnet_conduir"]
    if consolidat.get("carnet_caducitat"):
        try:
            usuari.carnet_caducitat = date.fromisoformat(str(consolidat["carnet_caducitat"])[:10])
        except Exception:
            pass
    if consolidat.get("prl_certificat_vigencia"):
        try:
            usuari.prl_certificat_vigencia = date.fromisoformat(str(consolidat["prl_certificat_vigencia"])[:10])
        except Exception:
            pass
    if consolidat.get("te_cap_vigent"):
        usuari.te_cap = True
    if consolidat.get("certificats_prl"):
        setattr(usuari, "_certificats_prl", list(consolidat["certificats_prl"]))

    usuari.updated_at = datetime.now(timezone.utc)
    await db.flush()
    resp_obj = await _build_operari_response(db, emp_uuid, usuari)
    await sincronitzar_operari_al_disc_empresa(
        db,
        emp_uuid,
        usuari,
        {
            **resp_obj.model_dump(mode="json", exclude={"pin_generat"}),
            "ultim_ocr_consolidat": consolidat,
        },
    )
    await _persistir_alertes_operari_disc(db, emp_uuid, usuari, resp_obj.alertes_copilot)
    await db.commit()

    return {
        "missatge": "Documents guardats al disc dur del client i processats per OCR",
        "operari_id": str(operari_id),
        "ocr_resultat": consolidat,
        "alertes_copilot": resp_obj.alertes_copilot,
        "documents_pendents": resp_obj.documents_pendents,
    }


@router.get("/{operari_id}/documents")
async def llistar_documents_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Llista tots els documents de RRHH guardats al disc dur del client per a un operari."""
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(Usuari).where(Usuari.id == operari_id, Usuari.empresa_id == emp_uuid)
    usuari = (await db.execute(stmt)).scalars().first()
    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    tots_docs = await SovereignStorageGateway.llegir_entitats_json(
        db=db, empresa_id=emp_uuid, categoria="documents_operaris"
    )
    docs_operari = [
        {
            **d,
            "url_fitxer": f"/api/v1/gestio/operaris/{operari_id}/documents/{d.get('id')}/fitxer",
        }
        for d in tots_docs
        if str(d.get("operari_id") or "") == str(operari_id)
        or (usuari.nif and str(d.get("nif_detectat") or "").upper() == usuari.nif.upper())
    ]

    alertes, docs_pendents = _calcular_alertes_copilot_operari(usuari)
    return {
        "operari_id": str(operari_id),
        "documents": docs_operari,
        "documents_pendents": docs_pendents,
        "alertes_copilot": alertes,
        "bloqueja_alta": False,
    }


@router.get("/{operari_id}/documents/{doc_id}/fitxer")
async def descarregar_document_operari(
    request: Request,
    operari_id: uuid.UUID,
    doc_id: str,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Response:
    """Serveix un document de RRHH de l'operari directament des del disc dur del client."""
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    tots_docs = await SovereignStorageGateway.llegir_entitats_json(
        db=db, empresa_id=emp_uuid, categoria="documents_operaris"
    )
    doc = next((d for d in tots_docs if str(d.get("id")) == str(doc_id)), None)
    if not doc or not doc.get("ruta_arxiu"):
        raise HTTPException(status_code=404, detail="Document d'operari no trobat al disc del client")

    ext = str(doc.get("nom_arxiu_disc") or doc.get("nom_fitxer_original") or "").lower().rsplit(".", 1)[-1]
    media_map = {
        "pdf": "application/pdf",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "md": "text/markdown; charset=utf-8",
        "txt": "text/plain; charset=utf-8",
        "doc": "application/msword",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    return await SovereignStorageGateway.servir_fitxer(
        db=db,
        empresa_id=emp_uuid,
        fitxer_path=str(doc["ruta_arxiu"]),
        media_type=media_map.get(ext, "application/octet-stream"),
        disposition="inline",
    )


@router.post("/{operari_id}/fitxar")
async def fitxar_operari_gestio(
    request: Request,
    operari_id: uuid.UUID,
    payload: JornadaInici,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, Any]:
    empresa_id = await verificar_permisos_boss(request)

    stmt = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.empresa_id == uuid.UUID(empresa_id),
        RegistreJornadaLaboral.usuari_id == operari_id,
        RegistreJornadaLaboral.estat == "EN_CURS",
    )
    result = await db.execute(stmt)
    jornada = result.scalars().first()

    if jornada:
        jornada.hora_fi = datetime.now(timezone.utc)
        jornada.geolocalitzacio_fi = f"{payload.latitud},{payload.longitud}"
        jornada.estat = "COMPLERT"
        h_ord, h_ext = calcular_hores_jornada(jornada.hora_inici, jornada.hora_fi)
        jornada.hores_ordinaries = h_ord
        jornada.hores_extraordinaries = h_ext
        await actualitzar_posicio_usuari(
            db, uuid.UUID(empresa_id), operari_id, payload.latitud, payload.longitud, jornada.hora_fi
        )
        await db.flush()
        await SovereignStorageGateway.desar_entitat_json(
            db=db,
            empresa_id=empresa_id,
            categoria="jornades",
            item_id=str(jornada.id),
            dades={
                "id": str(jornada.id),
                "usuari_id": str(jornada.usuari_id),
                "estat": jornada.estat,
                "hora_inici": jornada.hora_inici.isoformat() if jornada.hora_inici else None,
                "hora_fi": jornada.hora_fi.isoformat() if jornada.hora_fi else None,
                "geolocalitzacio_inici": jornada.geolocalitzacio_inici,
                "geolocalitzacio_fi": jornada.geolocalitzacio_fi,
            },
        )
        jornada_id_val = jornada.id
        hora_fi_val = jornada.hora_fi
        await db.commit()
        if es_coord_gps_valida(payload.latitud, payload.longitud):
            lat_r = round(float(payload.latitud), 6)  # type: ignore[arg-type]
            lng_r = round(float(payload.longitud), 6)  # type: ignore[arg-type]
            await broadcast_operari_gps(
                empresa_id=empresa_id,
                operari_id=operari_id,
                lat=lat_r,
                lng=lng_r,
                ts=hora_fi_val,
                origen="FITXATGE_JORNADA",
                posicio_arribada={
                    "latitud": lat_r,
                    "longitud": lng_r,
                    "timestamp": hora_fi_val.isoformat(),
                    "origen": "FITXATGE_SORTIDA",
                    "etiqueta": "Retorn / Fi de jornada",
                },
            )
        return {"estat": "COMPLERT", "jornada_id": jornada_id_val}
    else:
        nova_jornada = RegistreJornadaLaboral(
            empresa_id=uuid.UUID(empresa_id),
            usuari_id=operari_id,
            geolocalitzacio_inici=f"{payload.latitud},{payload.longitud}",
            estat="EN_CURS",
        )
        db.add(nova_jornada)
        await actualitzar_posicio_usuari(
            db, uuid.UUID(empresa_id), operari_id, payload.latitud, payload.longitud
        )
        await db.flush()
        nova_jornada_id = nova_jornada.id
        hora_inici_val = nova_jornada.hora_inici or datetime.now(timezone.utc)
        await SovereignStorageGateway.desar_entitat_json(
            db=db,
            empresa_id=empresa_id,
            categoria="jornades",
            item_id=str(nova_jornada.id),
            dades={
                "id": str(nova_jornada.id),
                "usuari_id": str(nova_jornada.usuari_id),
                "estat": nova_jornada.estat,
                "hora_inici": nova_jornada.hora_inici.isoformat() if nova_jornada.hora_inici else None,
                "geolocalitzacio_inici": nova_jornada.geolocalitzacio_inici,
            },
        )
        await db.commit()
        if es_coord_gps_valida(payload.latitud, payload.longitud):
            lat_r = round(float(payload.latitud), 6)  # type: ignore[arg-type]
            lng_r = round(float(payload.longitud), 6)  # type: ignore[arg-type]
            await broadcast_operari_gps(
                empresa_id=empresa_id,
                operari_id=operari_id,
                lat=lat_r,
                lng=lng_r,
                ts=hora_inici_val,
                origen="FITXATGE_JORNADA",
                posicio_sortida={
                    "latitud": lat_r,
                    "longitud": lng_r,
                    "timestamp": hora_inici_val.isoformat(),
                    "origen": "FITXATGE_ENTRADA",
                    "etiqueta": "Inici de jornada",
                },
            )
        return {"estat": "EN_CURS", "jornada_id": nova_jornada_id}


@router.get("/{operari_id}/control-horari", response_model=None)
async def get_control_horari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(veto_enginyer_finances),
) -> Sequence[RegistreJornadaLaboral]:
    empresa_id = await verificar_permisos_boss(request)
    stmt = (
        select(RegistreJornadaLaboral)
        .where(
            RegistreJornadaLaboral.empresa_id == uuid.UUID(empresa_id),
            RegistreJornadaLaboral.usuari_id == operari_id,
        )
        .order_by(RegistreJornadaLaboral.hora_inici.desc())
    )
    result = await db.execute(stmt)
    jornades = result.scalars().all()
    return jornades


@router.get("/{operari_id}/shifts", response_model=List[ShiftResponse])
async def get_shifts_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(veto_enginyer_finances),
) -> List[ShiftResponse]:
    """Llistat oficial de jornades segons RDL 8/2019 amb hores reals (Veto d'Enginyer HTTP 403)."""
    empresa_id = await verificar_permisos_boss(request)
    stmt = (
        select(RegistreJornadaLaboral)
        .where(
            RegistreJornadaLaboral.empresa_id == uuid.UUID(empresa_id),
            RegistreJornadaLaboral.usuari_id == operari_id,
        )
        .order_by(
            RegistreJornadaLaboral.data_jornada.desc(),
            RegistreJornadaLaboral.hora_inici.desc(),
        )
    )
    result = await db.execute(stmt)
    shifts_db = result.scalars().all()
    resp: List[ShiftResponse] = []
    for s in shifts_db:
        h_ord, h_ext = resoldre_hores_reals_registre(
            s.hora_inici,
            s.hora_fi,
            float(s.hores_ordinaries or 0.0),
            float(s.hores_extraordinaries or 0.0),
        )
        resp.append(
            ShiftResponse(
                id=s.id,
                data_jornada=s.data_jornada,
                hora_inici=s.hora_inici,
                hora_fi=s.hora_fi,
                estat=s.estat,
                tancament_automatic=bool(s.tancament_automatic),
                motiu_incidencia=s.motiu_incidencia,
                hores_ordinaries=h_ord,
                hores_extraordinaries=h_ext,
                version_id=int(s.version_id or 1),
            )
        )
    return resp


@router.post("/{operari_id}/shifts/regularitzar")
async def regularitzar_shift_operari(
    request: Request,
    operari_id: uuid.UUID,
    payload: RegularitzarShiftRequest,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(["BOSS", "SECRETARIA"])),
) -> Dict[str, Any]:
    """Regularització oficial de jornada segons RDL 8/2019 amb traça d'auditoria immutable."""
    empresa_id = await verificar_permisos_boss(request)
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.id == payload.shift_id,
        RegistreJornadaLaboral.empresa_id == emp_uuid,
        RegistreJornadaLaboral.usuari_id == operari_id,
    )
    result = await db.execute(stmt)
    shift = result.scalars().first()
    if not shift:
        raise HTTPException(status_code=404, detail="Jornada no trobada")

    # Control de concurrència optimista (EDGE-09)
    if shift.version_id != payload.version_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Aquest registre ha estat modificat concurrentment per un altre usuari. Refresqueu la pàgina.",
        )

    valors_anteriors = {
        "hora_inici": shift.hora_inici.isoformat() if shift.hora_inici else None,
        "hora_fi": shift.hora_fi.isoformat() if shift.hora_fi else None,
        "estat": shift.estat,
    }

    shift.hora_inici = payload.hora_inici
    shift.hora_fi = payload.hora_fi
    shift.estat = "COMPLERT"
    h_ord, h_ext = calcular_hores_jornada(payload.hora_inici, payload.hora_fi)
    shift.hores_ordinaries = h_ord
    shift.hores_extraordinaries = h_ext
    shift.tancament_automatic = False
    shift.auditoria_motiu = payload.motiu_justificatiu
    shift.auditoria_data = datetime.now(timezone.utc)
    if claims and "sub" in claims:
        try:
            shift.auditat_per_usuari_id = uuid.UUID(claims["sub"])
        except Exception:
            pass
    shift.version_id += 1

    # Crear registre d'auditoria immutable
    auditoria = AuditoriaRegistreJornada(
        id=uuid.uuid4(),
        shift_id=shift.id,
        modificat_per_id=shift.auditat_per_usuari_id,
        valors_anteriors=valors_anteriors,
        nous_valors={
            "hora_inici": payload.hora_inici.isoformat(),
            "hora_fi": payload.hora_fi.isoformat(),
            "estat": "COMPLERT",
        },
        motiu_justificatiu=payload.motiu_justificatiu,
    )
    db.add(auditoria)
    await db.flush()
    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=emp_uuid,
        categoria="jornades",
        item_id=str(shift.id),
        dades={
            "id": str(shift.id),
            "usuari_id": str(shift.usuari_id),
            "estat": shift.estat,
            "hora_inici": shift.hora_inici.isoformat() if shift.hora_inici else None,
            "hora_fi": shift.hora_fi.isoformat() if shift.hora_fi else None,
            "motiu_justificatiu": payload.motiu_justificatiu,
            "version_id": shift.version_id,
        },
    )
    await db.commit()

    return {
        "status": "OK",
        "missatge": "Jornada regularitzada amb èxit i auditada segons RDL 8/2019",
        "version_id": shift.version_id,
    }


@router.get("/{operari_id}/eines", response_model=List[EinaCustodiaResponse])
async def get_eines_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Sequence[EinaCustodia]:
    """Eines reals en custòdia assignades a l'operari (Zero Mock Data)."""
    empresa_id = await verificar_permisos_boss(request)
    stmt = (
        select(EinaCustodia)
        .where(
            EinaCustodia.empresa_id == uuid.UUID(empresa_id),
            EinaCustodia.custodiat_per_operari_id == operari_id,
        )
        .order_by(EinaCustodia.nom.asc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{operari_id}/incidencies", response_model=List[IncidenciaResponse])
async def get_incidencies_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Sequence[Incidencia]:
    """Incidències reals reportades per l'operari des de camp (Zero Mock Data)."""
    empresa_id = await verificar_permisos_boss(request)
    stmt = (
        select(Incidencia)
        .where(
            Incidencia.empresa_id == uuid.UUID(empresa_id),
            Incidencia.operari_id == operari_id,
        )
        .order_by(Incidencia.created_at.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{operari_id}/feines", response_model=List[FeinaResponse])
async def get_feines_operari(
    request: Request,
    operari_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Sequence[OrdreTreball]:
    """Ordres de treball reals assignades a l'operari com a Cap de Colla o equip."""
    empresa_id = await verificar_permisos_boss(request)
    stmt = (
        select(OrdreTreball)
        .where(
            OrdreTreball.empresa_id == uuid.UUID(empresa_id),
            or_(
                OrdreTreball.cap_de_colla_id == operari_id,
                OrdreTreball.id.in_(
                    select(OrdreTreballOperari.ordre_treball_id).where(
                        OrdreTreballOperari.operari_id == operari_id,
                        OrdreTreballOperari.empresa_id == uuid.UUID(empresa_id),
                    )
                ),
            ),
        )
        .order_by(OrdreTreball.created_at.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()
