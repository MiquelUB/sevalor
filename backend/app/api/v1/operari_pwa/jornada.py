import math
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

import filetype
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context
from app.core.operari_access import require_operari_pwa_fitxatge
from app.core.security import get_current_user_id
from app.models.models import (
    EinaCustodia,
    FullaPicking,
    LiniaPicking,
    OrdreTreball,
    OrdreTreballOperari,
    RegistreJornadaLaboral,
    TiquetDespesa,
    Usuari,
    Vehicle,
)

router = APIRouter(
    prefix="/operari",
    tags=["Operari Jornada"],
    dependencies=[Depends(require_operari_pwa_fitxatge)],
)


def es_coord_gps_valida(lat: Optional[float], lng: Optional[float]) -> bool:
    """Valida que les coordenades GPS siguin reals (finites, dins WGS84 i diferents de 0,0)."""
    if lat is None or lng is None:
        return False
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat_f) and math.isfinite(lng_f)):
        return False
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0):
        return False
    if abs(lat_f) < 1e-6 and abs(lng_f) < 1e-6:
        return False
    return True


def _normalitzar_precisio_m(precisio_m: Optional[float]) -> Optional[float]:
    if precisio_m is None:
        return None
    try:
        val = float(precisio_m)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0 or val > 50000.0:
        return None
    return round(val, 2)


async def actualitzar_posicio_usuari(
    db: AsyncSession,
    emp_uuid: uuid.UUID,
    usuari_id: uuid.UUID,
    lat: Optional[float],
    lng: Optional[float],
    when: Optional[datetime] = None,
    precisio_m: Optional[float] = None,
) -> Optional[datetime]:
    """Persisteix l'última posició GPS real d'un operari a `usuaris` si les coordenades són vàlides."""
    if not es_coord_gps_valida(lat, lng):
        return None
    u_res = await db.execute(
        select(Usuari).where(Usuari.id == usuari_id, Usuari.empresa_id == emp_uuid)
    )
    usuari = u_res.scalars().first()
    if not usuari:
        return None
    ts = when or datetime.now(timezone.utc)
    usuari.ultima_latitud = round(float(lat), 6)  # type: ignore[arg-type]
    usuari.ultima_longitud = round(float(lng), 6)  # type: ignore[arg-type]
    usuari.ultima_posicio_at = ts
    prec_norm = _normalitzar_precisio_m(precisio_m)
    if prec_norm is not None:
        usuari.ultima_posicio_precisio_m = prec_norm
    return ts


async def broadcast_operari_gps(
    empresa_id: str | uuid.UUID,
    operari_id: str | uuid.UUID,
    lat: Optional[float],
    lng: Optional[float],
    ts: Optional[datetime] = None,
    origen: str = "GPS_TEMPS_REAL",
    precisio_m: Optional[float] = None,
    posicio_sortida: Optional[dict[str, Any]] = None,
    posicio_arribada: Optional[dict[str, Any]] = None,
) -> None:
    """Difon una actualització GPS real d'un operari al mapa de Gestió via WebSocket."""
    if not es_coord_gps_valida(lat, lng):
        return
    try:
        from app.api.v1.gestio.ws import manager as ws_manager

        ts_eff = ts or datetime.now(timezone.utc)
        msg: dict[str, Any] = {
            "type": "OPERARI_GPS",
            "operari_id": str(operari_id),
            "latitud": round(float(lat), 6),  # type: ignore[arg-type]
            "longitud": round(float(lng), 6),  # type: ignore[arg-type]
            "posicio_actualitzada_at": ts_eff.isoformat(),
            "posicio_origen": origen,
        }
        prec_norm = _normalitzar_precisio_m(precisio_m)
        if prec_norm is not None:
            msg["posicio_precisio_m"] = prec_norm
        if posicio_sortida is not None:
            msg["posicio_sortida"] = posicio_sortida
        if posicio_arribada is not None:
            msg["posicio_arribada"] = posicio_arribada

        await ws_manager.broadcast(str(empresa_id), msg)
    except Exception:
        pass


class PosicioOperariRequest(BaseModel):
    latitud: Optional[float] = None
    longitud: Optional[float] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    lon: Optional[float] = None
    precisio_m: Optional[float] = None
    accuracy: Optional[float] = None

    def model_post_init(self, __context: Any) -> None:
        if self.latitud is None and self.lat is not None:
            self.latitud = self.lat
        if self.longitud is None and self.lng is not None:
            self.longitud = self.lng
        if self.longitud is None and self.lon is not None:
            self.longitud = self.lon
        if self.precisio_m is None and self.accuracy is not None:
            self.precisio_m = self.accuracy


@router.post("/posicio")
@router.post("/jornada/posicio")
async def actualitzar_posicio_gps(
    request: Request,
    payload: PosicioOperariRequest,
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """Rep la posició GPS real en temps real de l'operari i la difon al mapa de Gestió."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="No identificat")
    if not es_coord_gps_valida(payload.latitud, payload.longitud):
        raise HTTPException(
            status_code=422,
            detail="Coordenades GPS invàlides o nules (cal ubicació real WGS84).",
        )

    emp_uuid = uuid.UUID(str(empresa_id))
    usuari_uuid = uuid.UUID(str(get_current_user_id(request)))
    prec_norm = _normalitzar_precisio_m(payload.precisio_m)
    ts = await actualitzar_posicio_usuari(
        db, emp_uuid, usuari_uuid, payload.latitud, payload.longitud, precisio_m=prec_norm
    )
    if ts is None:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    await db.commit()

    lat_r = round(float(payload.latitud), 6)  # type: ignore[arg-type]
    lng_r = round(float(payload.longitud), 6)  # type: ignore[arg-type]
    await broadcast_operari_gps(
        empresa_id=emp_uuid,
        operari_id=usuari_uuid,
        lat=lat_r,
        lng=lng_r,
        ts=ts,
        origen="GPS_TEMPS_REAL",
        precisio_m=prec_norm,
    )

    return {
        "status": "OK",
        "operari_id": str(usuari_uuid),
        "latitud": lat_r,
        "longitud": lng_r,
        "precisio_m": prec_norm,
        "posicio_actualitzada_at": ts.isoformat(),
    }


class JornadaInici(BaseModel):
    latitud: Optional[float] = None
    longitud: Optional[float] = None
    lat: Optional[float] = None
    lon: Optional[float] = None

    def model_post_init(self, __context: Any) -> None:
        if self.latitud is None and self.lat is not None:
            self.latitud = self.lat
        if self.longitud is None and self.lon is not None:
            self.longitud = self.lon
        if self.latitud is None:
            self.latitud = 0.0
        if self.longitud is None:
            self.longitud = 0.0


class JornadaResponse(BaseModel):
    id: uuid.UUID
    estat: str
    geolocalitzacio_inici: Optional[str]
    hora_inici: Optional[datetime] = None
    vehicle_id: Optional[uuid.UUID] = None


class EstatTancamentJornadaResponse(BaseModel):
    jornada_activa_id: Optional[uuid.UUID] = None
    te_vehicle_assignat: bool = False
    vehicle_id: Optional[uuid.UUID] = None
    vehicle_matricula: Optional[str] = None
    vehicle_marca_model: Optional[str] = None
    te_material_pendent_retorn: bool = False
    materials_pendents_count: int = 0
    te_tiquets_pendents_custodia: bool = False
    tiquets_pendents_custodia_count: int = 0
    te_picking_pendent: bool = False
    picking_pendent_count: int = 0


@router.post("/inici", response_model=JornadaResponse, status_code=status.HTTP_201_CREATED)
@router.post("/jornada/inici", response_model=JornadaResponse, status_code=status.HTTP_201_CREATED)
async def iniciar_jornada(
    request: Request, payload: JornadaInici, db: AsyncSession = Depends(get_db_with_tenant_context)
):
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="No identificat")

    usuari_id = get_current_user_id(request)

    # Validar si ja té una jornada en curs
    stmt = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.empresa_id == uuid.UUID(empresa_id),
        RegistreJornadaLaboral.usuari_id == uuid.UUID(usuari_id),
        RegistreJornadaLaboral.estat == "EN_CURS",
    )
    result = await db.execute(stmt)
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Ja hi ha una jornada en curs")

    jornada = RegistreJornadaLaboral(
        empresa_id=uuid.UUID(empresa_id),
        usuari_id=uuid.UUID(usuari_id),
        geolocalitzacio_inici=f"{payload.latitud},{payload.longitud}",
        estat="EN_CURS",
    )

    db.add(jornada)
    ts_pos = await actualitzar_posicio_usuari(
        db, uuid.UUID(empresa_id), uuid.UUID(usuari_id), payload.latitud, payload.longitud
    )
    await db.flush()

    hora_inici_val = jornada.hora_inici or datetime.now(timezone.utc)
    from app.services.sovereign_storage import SovereignStorageGateway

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
            "geolocalitzacio_inici": jornada.geolocalitzacio_inici,
        },
    )
    await db.commit()

    if es_coord_gps_valida(payload.latitud, payload.longitud):
        lat_r = round(float(payload.latitud), 6)  # type: ignore[arg-type]
        lng_r = round(float(payload.longitud), 6)  # type: ignore[arg-type]
        await broadcast_operari_gps(
            empresa_id=empresa_id,
            operari_id=usuari_id,
            lat=lat_r,
            lng=lng_r,
            ts=ts_pos or hora_inici_val,
            origen="FITXATGE_JORNADA",
            posicio_sortida={
                "latitud": lat_r,
                "longitud": lng_r,
                "timestamp": hora_inici_val.isoformat(),
                "origen": "FITXATGE_ENTRADA",
                "etiqueta": "Inici de jornada",
            },
        )

    return jornada


@router.get("/activa", response_model=JornadaResponse)
@router.get("/jornada/activa", response_model=JornadaResponse)
async def get_jornada_activa(
    request: Request, db: AsyncSession = Depends(get_db_with_tenant_context)
):
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401)

    usuari_id = get_current_user_id(request)

    stmt = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.empresa_id == uuid.UUID(empresa_id),
        RegistreJornadaLaboral.usuari_id == uuid.UUID(usuari_id),
        RegistreJornadaLaboral.estat == "EN_CURS",
    )
    result = await db.execute(stmt)
    jornada = result.scalars().first()

    if not jornada:
        raise HTTPException(status_code=404, detail="No hi ha jornada activa")

    u_res = await db.execute(
        select(Usuari.vehicle_assignat_id).where(
            Usuari.id == uuid.UUID(usuari_id),
            Usuari.empresa_id == uuid.UUID(empresa_id),
        )
    )
    veh_id = u_res.scalar_one_or_none()
    return JornadaResponse(
        id=jornada.id,
        estat=jornada.estat,
        geolocalitzacio_inici=jornada.geolocalitzacio_inici,
        hora_inici=jornada.hora_inici,
        vehicle_id=veh_id,
    )


@router.get("/estat-tancament", response_model=EstatTancamentJornadaResponse)
@router.get("/jornada/estat-tancament", response_model=EstatTancamentJornadaResponse)
async def get_estat_tancament_jornada(
    request: Request, db: AsyncSession = Depends(get_db_with_tenant_context)
) -> EstatTancamentJornadaResponse:
    """Comprova en temps real (BD) si l'operari té vehicle, material pendent de retorn, picking o tiquets pendents de custòdia."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401)

    emp_uuid = uuid.UUID(str(empresa_id))
    usuari_uuid = uuid.UUID(str(get_current_user_id(request)))

    # 1. Jornada activa
    j_res = await db.execute(
        select(RegistreJornadaLaboral).where(
            RegistreJornadaLaboral.empresa_id == emp_uuid,
            RegistreJornadaLaboral.usuari_id == usuari_uuid,
            RegistreJornadaLaboral.estat == "EN_CURS",
        )
    )
    jornada = j_res.scalars().first()

    # 2. Vehicle assignat real de l'operari (si va de copilot/a peu serà None)
    u_res = await db.execute(
        select(Usuari).where(Usuari.id == usuari_uuid, Usuari.empresa_id == emp_uuid)
    )
    usuari = u_res.scalars().first()
    veh_id: Optional[uuid.UUID] = usuari.vehicle_assignat_id if usuari else None
    veh_matricula: Optional[str] = None
    veh_marca_model: Optional[str] = None
    if veh_id is not None:
        v_res = await db.execute(
            select(Vehicle).where(Vehicle.id == veh_id, Vehicle.empresa_id == emp_uuid)
        )
        veh = v_res.scalars().first()
        if veh:
            veh_matricula = veh.matricula
            veh_marca_model = f"{veh.marca} {veh.model}".strip()
        else:
            veh_id = None

    # 3. Materials de picking pendents de retorn (Pick-Out) i pendents de càrrega (Pick-In)
    ot_ids_stmt = select(OrdreTreball.id).where(
        OrdreTreball.empresa_id == emp_uuid,
        OrdreTreball.estat.in_(
            ["PENDENT", "ASSIGNADA", "PROGRAMADA", "EN_RUTA", "EN_CURS", "EN_OBRA", "PAUSADA"]
        ),
        or_(
            OrdreTreball.cap_de_colla_id == usuari_uuid,
            OrdreTreball.id.in_(
                select(OrdreTreballOperari.ordre_treball_id).where(
                    OrdreTreballOperari.empresa_id == emp_uuid,
                    OrdreTreballOperari.operari_id == usuari_uuid,
                )
            ),
        ),
    )
    ot_ids = list((await db.execute(ot_ids_stmt)).scalars().all())

    materials_pendents_retorn = 0
    picking_pendent_carrega = 0
    if ot_ids:
        linies_stmt = (
            select(LiniaPicking, FullaPicking)
            .join(FullaPicking, LiniaPicking.picking_id == FullaPicking.id)
            .where(
                FullaPicking.empresa_id == emp_uuid,
                FullaPicking.ordre_treball_id.in_(ot_ids),
            )
        )
        for lin, fulla in (await db.execute(linies_stmt)).all():
            prevista = float(lin.quantitat_prevista or 0.0)
            carregada = float(lin.quantitat_carregada_pick_in or 0.0)
            retornada = float(lin.quantitat_retornada_pick_out or 0.0)
            mermada = float(lin.quantitat_mermada or 0.0)
            estat_p = (fulla.estat_picking or "").upper()
            if prevista > carregada + 1e-6 and estat_p != "COMPLETAT":
                picking_pendent_carrega += 1
            if (
                carregada > 0.0
                and retornada == 0.0
                and mermada == 0.0
                and estat_p not in ("COMPLETAT", "PICK_OUT_FET", "RETORNAT")
            ):
                materials_pendents_retorn += 1

    # Eines assignades en custòdia activa a l'operari
    eines_custodia_res = await db.execute(
        select(EinaCustodia.id).where(
            EinaCustodia.empresa_id == emp_uuid,
            EinaCustodia.custodiat_per_operari_id == usuari_uuid,
            EinaCustodia.estat == "ASSIGNADA",
        )
    )
    eines_pendents = len(eines_custodia_res.scalars().all())
    total_material_pendent = materials_pendents_retorn + eines_pendents

    # 4. Tiquets de despesa d'avui pendents de confirmar custòdia en paper
    tiq_res = await db.execute(
        select(TiquetDespesa.id).where(
            TiquetDespesa.empresa_id == emp_uuid,
            TiquetDespesa.usuari_id == usuari_uuid,
            TiquetDespesa.data_tiquet == date.today(),
            TiquetDespesa.custodia_paper_confirmada.is_(False),
        )
    )
    tiquets_pendents = len(tiq_res.scalars().all())

    return EstatTancamentJornadaResponse(
        jornada_activa_id=jornada.id if jornada else None,
        te_vehicle_assignat=veh_id is not None,
        vehicle_id=veh_id,
        vehicle_matricula=veh_matricula,
        vehicle_marca_model=veh_marca_model,
        te_material_pendent_retorn=total_material_pendent > 0,
        materials_pendents_count=total_material_pendent,
        te_tiquets_pendents_custodia=tiquets_pendents > 0,
        tiquets_pendents_custodia_count=tiquets_pendents,
        te_picking_pendent=picking_pendent_carrega > 0,
        picking_pendent_count=picking_pendent_carrega,
    )


@router.post("/{jornada_id}/fi", response_model=JornadaResponse)
@router.post("/jornada/{jornada_id}/fi", response_model=JornadaResponse)
async def finalitzar_jornada(
    jornada_id: uuid.UUID,
    request: Request,
    payload: JornadaInici,
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401)

    usuari_actual_id = uuid.UUID(str(get_current_user_id(request)))

    stmt = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.id == jornada_id,
        RegistreJornadaLaboral.empresa_id == uuid.UUID(empresa_id),
        RegistreJornadaLaboral.usuari_id == usuari_actual_id,
    )
    result = await db.execute(stmt)
    jornada = result.scalars().first()

    if not jornada:
        raise HTTPException(status_code=404, detail="Jornada no trobada")

    if jornada.estat == "COMPLERT":
        raise HTTPException(status_code=400, detail="La jornada ja està tancada")

    from app.services.control_horari_service import calcular_hores_jornada

    jornada.hora_fi = datetime.now(timezone.utc)
    jornada.geolocalitzacio_fi = f"{payload.latitud},{payload.longitud}"
    jornada.estat = "COMPLERT"
    h_ord, h_ext = calcular_hores_jornada(jornada.hora_inici, jornada.hora_fi)
    jornada.hores_ordinaries = h_ord
    jornada.hores_extraordinaries = h_ext
    usuari_id_jornada = jornada.usuari_id
    hora_fi_val = jornada.hora_fi
    await actualitzar_posicio_usuari(
        db, uuid.UUID(empresa_id), usuari_id_jornada, payload.latitud, payload.longitud, hora_fi_val
    )
    await db.flush()

    from app.services.sovereign_storage import SovereignStorageGateway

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
    await db.commit()

    if es_coord_gps_valida(payload.latitud, payload.longitud):
        lat_r = round(float(payload.latitud), 6)  # type: ignore[arg-type]
        lng_r = round(float(payload.longitud), 6)  # type: ignore[arg-type]
        await broadcast_operari_gps(
            empresa_id=empresa_id,
            operari_id=usuari_id_jornada,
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

    return jornada


class AssignarVehicleRequest(BaseModel):
    vehicle_id: Optional[uuid.UUID] = None
    km_actuals: Optional[int] = None
    km_inicials: Optional[int] = None
    fotos_check_in: Optional[list[str]] = None
    odometre_foto_path: Optional[str] = None

    def model_post_init(self, __context: Any) -> None:
        if self.km_actuals is None and self.km_inicials is not None:
            self.km_actuals = self.km_inicials


@router.post("/{jornada_id}/vehicle")
@router.post("/jornada/{jornada_id}/vehicle")
async def assignar_vehicle_a_jornada(
    jornada_id: uuid.UUID,
    payload: AssignarVehicleRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """Assigna un vehicle (o el desvincula si va de copilot/a peu) per a la jornada actual."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401)

    emp_uuid = uuid.UUID(empresa_id)
    usuari_id = get_current_user_id(request)

    u_res = await db.execute(
        select(Usuari).where(Usuari.id == uuid.UUID(usuari_id), Usuari.empresa_id == emp_uuid)
    )
    usuari = u_res.scalars().first()
    if not usuari:
        raise HTTPException(status_code=404, detail="Operari no trobat")

    # Cas explícit: operari copilot / a peu (sense vehicle assignat en aquesta jornada)
    if payload.vehicle_id is None:
        usuari.vehicle_assignat_id = None
        await db.commit()
        return {
            "status": "OK",
            "vehicle_assignat_id": None,
            "km_actuals": None,
            "odometre_foto_path": None,
        }

    # Obtenir vehicle
    v_res = await db.execute(
        select(Vehicle).where(Vehicle.id == payload.vehicle_id, Vehicle.empresa_id == emp_uuid)
    )
    vehicle = v_res.scalars().first()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Vehicle no trobat")

    # Guarda de carnet, CAP i aptitud del vehicle a la PWA (Fase 4 / FR-012)
    from app.services.flota_service import validar_permis_conduir

    validar_permis_conduir(vehicle, usuari)

    km_reportat = payload.km_actuals
    if km_reportat is not None:
        if vehicle.odometre_acumulat and km_reportat < vehicle.odometre_acumulat:
            raise HTTPException(
                status_code=422, detail="Els km reportats són inferiors als últims registrats"
            )
        vehicle.odometre_acumulat = km_reportat
    elif not payload.odometre_foto_path and not payload.fotos_check_in:
        raise HTTPException(
            status_code=422,
            detail="Cal capturar la fotografia de l'odòmetre o indicar el quilometratge.",
        )

    usuari.vehicle_assignat_id = vehicle.id
    if not vehicle.conductor_habitual_id:
        vehicle.conductor_habitual_id = usuari.id

    await db.flush()

    from app.services.sovereign_storage import SovereignStorageGateway

    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=empresa_id,
        categoria="vehicles",
        item_id=str(vehicle.id),
        dades={
            "id": str(vehicle.id),
            "matricula": vehicle.matricula,
            "marca": vehicle.marca,
            "model": vehicle.model,
            "odometre_acumulat": vehicle.odometre_acumulat,
            "odometre_foto_path": payload.odometre_foto_path,
            "conductor_habitual_id": (
                str(vehicle.conductor_habitual_id) if vehicle.conductor_habitual_id else None
            ),
            "ultim_operari_id": str(usuari_id),
            "jornada_id": str(jornada_id),
        },
    )
    await db.commit()

    return {
        "status": "OK",
        "vehicle_assignat_id": str(vehicle.id),
        "km_actuals": vehicle.odometre_acumulat,
        "odometre_foto_path": payload.odometre_foto_path,
    }


@router.post("/{jornada_id}/odometre-foto", status_code=status.HTTP_201_CREATED)
@router.post("/jornada/{jornada_id}/odometre-foto", status_code=status.HTTP_201_CREATED)
async def pujar_foto_odometre_jornada(
    jornada_id: uuid.UUID,
    request: Request,
    foto_odometre: UploadFile = File(...),
    vehicle_id: Optional[str] = Form(None),
    moment: str = Form("INICI"),
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """(Spec 015/020) Captura fotogràfica obligatòria d'odòmetre en inici o tancament de jornada."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Tenant context missing")

    emp_uuid = uuid.UUID(str(empresa_id))
    usuari_id = get_current_user_id(request)
    raw = await foto_odometre.read()
    if not raw:
        raise HTTPException(status_code=422, detail="La foto de l'odòmetre és obligatòria.")
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="La foto supera el límit de 10 MB.")

    kind = filetype.guess(raw)
    mimes_map = {"image/webp": "webp", "image/jpeg": "jpg", "image/png": "png"}
    if kind is None or kind.mime not in mimes_map:
        raise HTTPException(
            status_code=422, detail="Format d'imatge no vàlid. Admesos: WebP, JPEG, PNG."
        )

    from app.services.sovereign_storage import SovereignStorageGateway

    ext = mimes_map[kind.mime]
    path = await SovereignStorageGateway.pujar_fitxer_binari(
        db=db,
        empresa_id=str(emp_uuid),
        categoria="odometres",
        nom_fitxer=f"{uuid.uuid4().hex}.{ext}",
        content=raw,
        content_type=kind.mime,
    )

    moment_norm = moment.strip().upper() or "INICI"
    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=str(emp_uuid),
        categoria="odometres",
        item_id=f"odo_{jornada_id}_{moment_norm.lower()}_{uuid.uuid4().hex[:8]}",
        dades={
            "jornada_id": str(jornada_id),
            "operari_id": str(usuari_id),
            "vehicle_id": vehicle_id,
            "moment": moment_norm,
            "foto_path": path,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    await db.commit()
    return {
        "status": "OK",
        "jornada_id": str(jornada_id),
        "moment": moment_norm,
        "foto_odometre_path": path,
    }
