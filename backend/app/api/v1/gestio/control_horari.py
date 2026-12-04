"""API de Control Horari per a /gestio:
- Fitxatge diari d'oficina (sense GPS) per a TOTS els rols de /gestio (BOSS, SECRETARIA, ENGINYER, COMPTABILITAT).
- Registre global mensual de tots els treballadors de l'empresa, calendari i exportació PDF (NOMÉS BOSS i SECRETARIA).
"""

from __future__ import annotations

import calendar
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context
from app.core.security import get_current_user_id, require_roles
from app.models.models import Empresa, RegistreJornadaLaboral, Usuari
from app.services.control_horari_service import (
    calcular_hores_jornada,
    generar_pdf_control_horari_mensual,
    resoldre_hores_reals_registre,
)
from app.services.sovereign_storage import SovereignStorageGateway

router = APIRouter(
    prefix="/gestio/control-horari",
    tags=["Gestió Control Horari"],
)

_GESTIO_OFFICE_ROLES = ["BOSS", "SECRETARIA", "ENGINYER", "COMPTABILITAT"]
_CONTROL_HORARI_ADMIN_ROLES = ["BOSS", "SECRETARIA"]


class MeuFitxatgeEstatResponse(BaseModel):
    jornada_activa: bool
    jornada_id: Optional[uuid.UUID] = None
    data_jornada: Optional[date] = None
    hora_inici: Optional[datetime] = None
    hora_fi: Optional[datetime] = None
    estat: Optional[str] = None
    hores_ordinaries: float = 0.0
    hores_extraordinaries: float = 0.0


class TreballadorControlHorariItem(BaseModel):
    id: uuid.UUID
    nom_complet: str
    rol: str
    estat: str


class RegistreControlHorariItem(BaseModel):
    id: uuid.UUID
    usuari_id: uuid.UUID
    usuari_nom: str
    usuari_rol: str
    data_jornada: date
    hora_inici: Optional[datetime] = None
    hora_fi: Optional[datetime] = None
    estat: str
    origen: str  # "OFICINA" | "GPS_CAMP"
    geolocalitzacio_inici: Optional[str] = None
    geolocalitzacio_fi: Optional[str] = None
    hores_ordinaries: float = 0.0
    hores_extraordinaries: float = 0.0
    hores_totals: float = 0.0
    tancament_automatic: bool = False
    motiu_incidencia: Optional[str] = None
    version_id: int = 1


class DiaCalendariControlHorari(BaseModel):
    data: str
    total_registres: int
    total_hores: float
    en_curs: int
    treballadors: List[str]


class ResumControlHorariMensual(BaseModel):
    total_treballadors: int
    total_registres: int
    total_hores_ordinaries: float
    total_hores_extraordinaries: float
    total_hores: float


class ControlHorariMensualResponse(BaseModel):
    mes: str
    rols_disponibles: List[str]
    treballadors: List[TreballadorControlHorariItem]
    registres: List[RegistreControlHorariItem]
    calendari: List[DiaCalendariControlHorari]
    resum: ResumControlHorariMensual


def _parse_mes_range(mes: Optional[str]) -> tuple[str, date, date]:
    if not mes or not mes.strip():
        avui = date.today()
        any_val, mes_val = avui.year, avui.month
    else:
        try:
            parts = mes.strip().split("-")
            any_val = int(parts[0])
            mes_val = int(parts[1])
            if not (1 <= mes_val <= 12 and 2000 <= any_val <= 2100):
                raise ValueError("Rang invàlid")
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Format de mes invàlid. Usa YYYY-MM (ex: 2026-12).",
            ) from exc

    ultim_dia = calendar.monthrange(any_val, mes_val)[1]
    return f"{any_val:04d}-{mes_val:02d}", date(any_val, mes_val, 1), date(any_val, mes_val, ultim_dia)


def _get_emp_uuid(request: Request, claims: Dict[str, Any]) -> uuid.UUID:
    raw = getattr(request.state, "empresa_id", None) or claims.get("empresa_id")
    if not raw or str(raw) == "undefined":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Empresa no identificada")
    return uuid.UUID(str(raw))


# ==============================================================================
# 1. FITXATGE PERSONAL D'OFICINA (SENSE GPS) — TOTS ELS ROLS DE /gestio
# ==============================================================================


@router.get("/meu-estat", response_model=MeuFitxatgeEstatResponse)
async def obtenir_meu_estat_fitxatge(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(_GESTIO_OFFICE_ROLES)),
    usuari_id: str = Depends(get_current_user_id),
) -> MeuFitxatgeEstatResponse:
    """Retorna l'estat de fitxatge del dia actual per a l'usuari autenticat de /gestio."""
    emp_uuid = _get_emp_uuid(request, claims)
    usr_uuid = uuid.UUID(usuari_id)

    # Prioritat 1: jornada activa EN_CURS
    stmt_activa = (
        select(RegistreJornadaLaboral)
        .where(
            RegistreJornadaLaboral.empresa_id == emp_uuid,
            RegistreJornadaLaboral.usuari_id == usr_uuid,
            RegistreJornadaLaboral.estat == "EN_CURS",
        )
        .order_by(RegistreJornadaLaboral.hora_inici.desc())
        .limit(1)
    )
    activa = (await db.execute(stmt_activa)).scalars().first()
    if activa:
        return MeuFitxatgeEstatResponse(
            jornada_activa=True,
            jornada_id=activa.id,
            data_jornada=activa.data_jornada,
            hora_inici=activa.hora_inici,
            hora_fi=activa.hora_fi,
            estat=activa.estat,
            hores_ordinaries=float(activa.hores_ordinaries or 0.0),
            hores_extraordinaries=float(activa.hores_extraordinaries or 0.0),
        )

    # Prioritat 2: darrera jornada completada d'avui
    avui = date.today()
    stmt_avui = (
        select(RegistreJornadaLaboral)
        .where(
            RegistreJornadaLaboral.empresa_id == emp_uuid,
            RegistreJornadaLaboral.usuari_id == usr_uuid,
            RegistreJornadaLaboral.data_jornada == avui,
        )
        .order_by(RegistreJornadaLaboral.hora_inici.desc())
        .limit(1)
    )
    darrera = (await db.execute(stmt_avui)).scalars().first()
    if darrera:
        h_ord, h_ext = resoldre_hores_reals_registre(
            darrera.hora_inici,
            darrera.hora_fi,
            float(darrera.hores_ordinaries or 0.0),
            float(darrera.hores_extraordinaries or 0.0),
        )
        return MeuFitxatgeEstatResponse(
            jornada_activa=False,
            jornada_id=darrera.id,
            data_jornada=darrera.data_jornada,
            hora_inici=darrera.hora_inici,
            hora_fi=darrera.hora_fi,
            estat=darrera.estat,
            hores_ordinaries=h_ord,
            hores_extraordinaries=h_ext,
        )

    return MeuFitxatgeEstatResponse(jornada_activa=False)


@router.post("/meu-inici", response_model=MeuFitxatgeEstatResponse, status_code=status.HTTP_201_CREATED)
async def iniciar_meva_jornada_oficina(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(_GESTIO_OFFICE_ROLES)),
    usuari_id: str = Depends(get_current_user_id),
) -> MeuFitxatgeEstatResponse:
    """Inicia la jornada laboral d'oficina (sense coordenades GPS) per a l'usuari de /gestio."""
    emp_uuid = _get_emp_uuid(request, claims)
    usr_uuid = uuid.UUID(usuari_id)

    stmt_check = select(RegistreJornadaLaboral).where(
        RegistreJornadaLaboral.empresa_id == emp_uuid,
        RegistreJornadaLaboral.usuari_id == usr_uuid,
        RegistreJornadaLaboral.estat == "EN_CURS",
    )
    if (await db.execute(stmt_check)).scalars().first():
        raise HTTPException(status_code=400, detail="Ja tens una jornada en curs.")

    ara = datetime.now(timezone.utc)
    nova = RegistreJornadaLaboral(
        empresa_id=emp_uuid,
        usuari_id=usr_uuid,
        data_jornada=date.today(),
        hora_inici=ara,
        geolocalitzacio_inici=None,
        geolocalitzacio_fi=None,
        estat="EN_CURS",
    )
    db.add(nova)
    await db.flush()
    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=emp_uuid,
        categoria="jornades",
        item_id=str(nova.id),
        dades={
            "id": str(nova.id),
            "usuari_id": str(usr_uuid),
            "estat": nova.estat,
            "origen": "OFICINA",
            "hora_inici": ara.isoformat(),
            "geolocalitzacio_inici": None,
        },
    )
    await db.commit()
    await db.refresh(nova)

    return MeuFitxatgeEstatResponse(
        jornada_activa=True,
        jornada_id=nova.id,
        data_jornada=nova.data_jornada,
        hora_inici=nova.hora_inici,
        estat=nova.estat,
    )


@router.post("/meu-fi", response_model=MeuFitxatgeEstatResponse)
async def finalitzar_meva_jornada_oficina(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(_GESTIO_OFFICE_ROLES)),
    usuari_id: str = Depends(get_current_user_id),
) -> MeuFitxatgeEstatResponse:
    """Finalitza la jornada laboral d'oficina (sense GPS) i calcula les hores reals treballades."""
    emp_uuid = _get_emp_uuid(request, claims)
    usr_uuid = uuid.UUID(usuari_id)

    stmt = (
        select(RegistreJornadaLaboral)
        .where(
            RegistreJornadaLaboral.empresa_id == emp_uuid,
            RegistreJornadaLaboral.usuari_id == usr_uuid,
            RegistreJornadaLaboral.estat == "EN_CURS",
        )
        .order_by(RegistreJornadaLaboral.hora_inici.desc())
        .limit(1)
    )
    jornada = (await db.execute(stmt)).scalars().first()
    if not jornada:
        raise HTTPException(status_code=404, detail="No tens cap jornada en curs per finalitzar.")

    ara = datetime.now(timezone.utc)
    jornada.hora_fi = ara
    jornada.geolocalitzacio_fi = None
    jornada.estat = "COMPLERT"
    h_ord, h_ext = calcular_hores_jornada(jornada.hora_inici, ara)
    jornada.hores_ordinaries = h_ord
    jornada.hores_extraordinaries = h_ext

    await db.flush()
    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=emp_uuid,
        categoria="jornades",
        item_id=str(jornada.id),
        dades={
            "id": str(jornada.id),
            "usuari_id": str(usr_uuid),
            "estat": jornada.estat,
            "origen": "OFICINA",
            "hora_inici": jornada.hora_inici.isoformat() if jornada.hora_inici else None,
            "hora_fi": ara.isoformat(),
            "hores_ordinaries": h_ord,
            "hores_extraordinaries": h_ext,
        },
    )
    await db.commit()
    await db.refresh(jornada)

    return MeuFitxatgeEstatResponse(
        jornada_activa=False,
        jornada_id=jornada.id,
        data_jornada=jornada.data_jornada,
        hora_inici=jornada.hora_inici,
        hora_fi=jornada.hora_fi,
        estat=jornada.estat,
        hores_ordinaries=h_ord,
        hores_extraordinaries=h_ext,
    )


# ==============================================================================
# 2. REGISTRE GLOBAL DE CONTROL HORARI + CALENDARI + PDF — NOMÉS BOSS I SECRETARIA
# ==============================================================================


async def _consultar_dades_control_horari(
    db: AsyncSession,
    emp_uuid: uuid.UUID,
    mes_str: str,
    data_inici: date,
    data_fi: date,
    rol: Optional[str],
    usuari_id: Optional[uuid.UUID],
) -> tuple[
    List[str],
    List[TreballadorControlHorariItem],
    List[RegistreControlHorariItem],
    List[Dict[str, Any]],
    List[DiaCalendariControlHorari],
    ResumControlHorariMensual,
    Optional[str],
]:
    # 1. Tots els treballadors de l'empresa (tots els rols, sense excloure ningú)
    stmt_users = (
        select(Usuari)
        .where(
            Usuari.empresa_id == emp_uuid,
            Usuari.rol != "SUPERADMIN",
        )
        .order_by(Usuari.rol.asc(), Usuari.nom.asc(), Usuari.cognoms.asc())
    )
    tots_usuaris = list((await db.execute(stmt_users)).scalars().all())
    usuaris_map: Dict[uuid.UUID, Usuari] = {u.id: u for u in tots_usuaris}

    rols_set = sorted({(u.rol or "").upper() for u in tots_usuaris if u.rol})
    treballadors_list = [
        TreballadorControlHorariItem(
            id=u.id,
            nom_complet=f"{u.nom or ''} {u.cognoms or ''}".strip() or u.email or str(u.id),
            rol=(u.rol or "").upper(),
            estat=u.estat or "ACTIU",
        )
        for u in tots_usuaris
    ]

    # 2. Registres del mes filtrats
    conds = [
        RegistreJornadaLaboral.empresa_id == emp_uuid,
        RegistreJornadaLaboral.data_jornada >= data_inici,
        RegistreJornadaLaboral.data_jornada <= data_fi,
    ]
    if usuari_id is not None:
        conds.append(RegistreJornadaLaboral.usuari_id == usuari_id)

    stmt_reg = (
        select(RegistreJornadaLaboral)
        .where(and_(*conds))
        .order_by(
            RegistreJornadaLaboral.data_jornada.desc(),
            RegistreJornadaLaboral.hora_inici.desc(),
        )
    )
    registres_db = list((await db.execute(stmt_reg)).scalars().all())

    rol_filter_norm = rol.strip().upper() if rol and rol.strip() and rol.strip().upper() != "TOTS" else None
    filtre_usuari_nom: Optional[str] = None
    if usuari_id and usuari_id in usuaris_map:
        u_sel = usuaris_map[usuari_id]
        filtre_usuari_nom = f"{u_sel.nom or ''} {u_sel.cognoms or ''}".strip()

    registres_items: List[RegistreControlHorariItem] = []
    registres_pdf_rows: List[Dict[str, Any]] = []
    cal_map: Dict[str, Dict[str, Any]] = {}
    treballadors_amb_reg: set[uuid.UUID] = set()
    sum_ord = 0.0
    sum_ext = 0.0

    for reg in registres_db:
        u = usuaris_map.get(reg.usuari_id)
        u_rol = (u.rol or "OPERARI").upper() if u else "DESCONEGUT"
        if rol_filter_norm and u_rol != rol_filter_norm:
            continue

        u_nom = (
            f"{u.nom or ''} {u.cognoms or ''}".strip() if u else f"Usuari {str(reg.usuari_id)[:8]}"
        )
        h_ord, h_ext = resoldre_hores_reals_registre(
            reg.hora_inici,
            reg.hora_fi,
            float(reg.hores_ordinaries or 0.0),
            float(reg.hores_extraordinaries or 0.0),
        )
        h_tot = round(h_ord + h_ext, 2)
        origen = "GPS_CAMP" if reg.geolocalitzacio_inici else "OFICINA"

        registres_items.append(
            RegistreControlHorariItem(
                id=reg.id,
                usuari_id=reg.usuari_id,
                usuari_nom=u_nom,
                usuari_rol=u_rol,
                data_jornada=reg.data_jornada,
                hora_inici=reg.hora_inici,
                hora_fi=reg.hora_fi,
                estat=reg.estat,
                origen=origen,
                geolocalitzacio_inici=reg.geolocalitzacio_inici,
                geolocalitzacio_fi=reg.geolocalitzacio_fi,
                hores_ordinaries=h_ord,
                hores_extraordinaries=h_ext,
                hores_totals=h_tot,
                tancament_automatic=bool(reg.tancament_automatic),
                motiu_incidencia=reg.motiu_incidencia,
                version_id=int(reg.version_id or 1),
            )
        )
        registres_pdf_rows.append(
            {
                "data_jornada": reg.data_jornada.isoformat(),
                "usuari_nom": u_nom,
                "usuari_rol": u_rol,
                "hora_inici_dt": reg.hora_inici,
                "hora_fi_dt": reg.hora_fi,
                "hores_ordinaries": h_ord,
                "hores_extraordinaries": h_ext,
                "geolocalitzacio_inici": reg.geolocalitzacio_inici,
                "estat": reg.estat,
            }
        )

        treballadors_amb_reg.add(reg.usuari_id)
        sum_ord += h_ord
        sum_ext += h_ext

        d_key = reg.data_jornada.isoformat()
        bucket = cal_map.setdefault(
            d_key,
            {"total_registres": 0, "total_hores": 0.0, "en_curs": 0, "treballadors": []},
        )
        bucket["total_registres"] += 1
        bucket["total_hores"] = round(bucket["total_hores"] + h_tot, 2)
        if reg.estat == "EN_CURS":
            bucket["en_curs"] += 1
        if u_nom not in bucket["treballadors"]:
            bucket["treballadors"].append(u_nom)

    calendari_items = [
        DiaCalendariControlHorari(
            data=d_key,
            total_registres=vals["total_registres"],
            total_hores=vals["total_hores"],
            en_curs=vals["en_curs"],
            treballadors=vals["treballadors"],
        )
        for d_key, vals in sorted(cal_map.items())
    ]

    resum = ResumControlHorariMensual(
        total_treballadors=len(treballadors_amb_reg),
        total_registres=len(registres_items),
        total_hores_ordinaries=round(sum_ord, 2),
        total_hores_extraordinaries=round(sum_ext, 2),
        total_hores=round(sum_ord + sum_ext, 2),
    )

    return (
        rols_set,
        treballadors_list,
        registres_items,
        registres_pdf_rows,
        calendari_items,
        resum,
        filtre_usuari_nom,
    )


@router.get("/registres", response_model=ControlHorariMensualResponse)
async def llistar_control_horari_mensual(
    request: Request,
    mes: Optional[str] = Query(None, description="Mes en format YYYY-MM"),
    rol: Optional[str] = Query(None, description="Filtre per rol (o TOTS)"),
    usuari_id: Optional[uuid.UUID] = Query(None, description="Filtre per ID de treballador"),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(_CONTROL_HORARI_ADMIN_ROLES)),
) -> ControlHorariMensualResponse:
    """Registre complet de control horari de TOTS els treballadors (només BOSS i SECRETARIA)."""
    emp_uuid = _get_emp_uuid(request, claims)
    mes_str, data_inici, data_fi = _parse_mes_range(mes)

    (
        rols_set,
        treballadors_list,
        registres_items,
        _,
        calendari_items,
        resum,
        _,
    ) = await _consultar_dades_control_horari(
        db, emp_uuid, mes_str, data_inici, data_fi, rol, usuari_id
    )

    return ControlHorariMensualResponse(
        mes=mes_str,
        rols_disponibles=rols_set,
        treballadors=treballadors_list,
        registres=registres_items,
        calendari=calendari_items,
        resum=resum,
    )


@router.get("/export-pdf")
async def exportar_pdf_control_horari_mensual(
    request: Request,
    mes: Optional[str] = Query(None, description="Mes en format YYYY-MM"),
    rol: Optional[str] = Query(None, description="Filtre per rol (o TOTS)"),
    usuari_id: Optional[uuid.UUID] = Query(None, description="Filtre per ID de treballador"),
    db: AsyncSession = Depends(get_db_with_tenant_context),
    claims: Dict[str, Any] = Depends(require_roles(_CONTROL_HORARI_ADMIN_ROLES)),
) -> Response:
    """Exporta el registre mensual oficial de control horari en PDF (només BOSS i SECRETARIA)."""
    emp_uuid = _get_emp_uuid(request, claims)
    mes_str, data_inici, data_fi = _parse_mes_range(mes)

    empresa = (await db.execute(select(Empresa).where(Empresa.id == emp_uuid))).scalars().first()
    empresa_nom = empresa.nom if empresa else "Empresa Sevalor"
    empresa_nif = empresa.nif or "" if empresa else ""

    (
        _,
        _,
        _,
        registres_pdf_rows,
        _,
        resum,
        filtre_usuari_nom,
    ) = await _consultar_dades_control_horari(
        db, emp_uuid, mes_str, data_inici, data_fi, rol, usuari_id
    )

    pdf_bytes = generar_pdf_control_horari_mensual(
        empresa_nom=empresa_nom,
        empresa_nif=empresa_nif,
        mes=mes_str,
        filtre_rol=rol if rol and rol.upper() != "TOTS" else None,
        filtre_usuari_nom=filtre_usuari_nom,
        registres=registres_pdf_rows,
        resum=resum.model_dump(),
    )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="control_horari_{mes_str}.pdf"',
            "Cache-Control": "no-store",
        },
    )
