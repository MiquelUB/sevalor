import os
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context
from app.core.operari_access import require_operari_pwa_full
from app.models.models import CapaAnotacio, CapaVectorial, Empresa, OrdreTreball, PlanolBase
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import (
    VaultTunnelError,
    empresa_target_key,
    vault_tunnel_broker,
)

router = APIRouter(
    prefix="/operari/planols",
    tags=["Operari PWA Planols"],
    dependencies=[Depends(require_operari_pwa_full)],
)


class CapaVectorialCreate(BaseModel):
    nom: str
    disciplina: str = "OBRA_CIVIL"
    color_hex: str = "#0284c7"
    gruix_linia: int = 3
    es_tancada: bool = False
    visible: bool = True
    ordre_treball_id: Optional[uuid.UUID] = None
    dades_geojson: Dict[str, Any] | None = None
    geometries_geojson: Dict[str, Any] | None = None


class CapaVectorialResponse(BaseModel):
    id: uuid.UUID
    nom: str
    disciplina: str
    color_hex: str
    gruix_linia: int
    es_tancada: bool
    visible: bool
    ordre_treball_id: Optional[uuid.UUID] = None
    dades_geojson: Dict[str, Any]


@router.get("/disponibles")
async def llistar_planols_disponibles_operari(
    request: Request,
    ordre_treball_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """Llista els plànols base disponibles per a l'operari (acotats a l'OT si es passa ordre_treball_id)."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")
    emp_uuid = uuid.UUID(empresa_id)

    stmt = select(PlanolBase).where(PlanolBase.empresa_id == emp_uuid)
    if ordre_treball_id is not None:
        ot_planol_id = (
            await db.execute(
                select(OrdreTreball.planol_id).where(
                    OrdreTreball.id == ordre_treball_id,
                    OrdreTreball.empresa_id == emp_uuid,
                )
            )
        ).scalar_one_or_none()
        if ot_planol_id is not None:
            stmt = stmt.where(PlanolBase.id == ot_planol_id)
        else:
            return []

    result = await db.execute(stmt)
    planols = result.scalars().all()
    return [
        {
            "id": str(p.id),
            "titol": p.titol,
            "codi_referencia": p.codi_referencia,
            "tipus_fitxer": p.tipus_fitxer,
            "es_georeferenciat": p.es_georeferenciat,
            "projeccio": getattr(p, "projeccio", None),
        }
        for p in planols
    ]


@router.post(
    "/{planol_id}/capes", response_model=CapaVectorialResponse, status_code=status.HTTP_201_CREATED
)
async def crear_capa_operari(
    planol_id: uuid.UUID,
    payload: CapaVectorialCreate,
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> CapaVectorialResponse:
    """Operari crea una capa sobre un plànol (Spec 017 RF-13.1)."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    emp_uuid = uuid.UUID(empresa_id)
    planol_res = await db.execute(
        select(PlanolBase).where(
            PlanolBase.id == planol_id, PlanolBase.empresa_id == emp_uuid
        )
    )
    if not planol_res.scalars().first():
        raise HTTPException(status_code=404, detail="Plànol no trobat")

    ot_uuid: Optional[uuid.UUID] = None
    if payload.ordre_treball_id is not None:
        ot_check = (
            await db.execute(
                select(OrdreTreball.id).where(
                    OrdreTreball.id == payload.ordre_treball_id,
                    OrdreTreball.empresa_id == emp_uuid,
                )
            )
        ).scalar_one_or_none()
        if ot_check is None:
            raise HTTPException(status_code=404, detail="Ordre de treball no trobada")
        ot_uuid = payload.ordre_treball_id

    geojson = (
        payload.geometries_geojson
        or payload.dades_geojson
        or {"type": "FeatureCollection", "features": []}
    )

    nova_capa = CapaVectorial(
        empresa_id=emp_uuid,
        planol_base_id=planol_id,
        ordre_treball_id=ot_uuid,
        nom=payload.nom,
        disciplina=payload.disciplina or "OBRA_CIVIL",
        es_immutable=payload.es_tancada,
        color_hex=payload.color_hex or "#0284c7",
        gruix_linia=payload.gruix_linia or 3,
        opacitat_percent=100,
        visible=payload.visible,
        geometries_geojson=geojson,
        version_id=1,
    )
    db.add(nova_capa)
    await db.commit()

    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=empresa_id,
        categoria="planols_capes",
        item_id=str(nova_capa.id),
        dades={
            "id": str(nova_capa.id),
            "planol_base_id": str(nova_capa.planol_base_id),
            "ordre_treball_id": str(nova_capa.ordre_treball_id)
            if nova_capa.ordre_treball_id
            else None,
            "nom": nova_capa.nom,
            "disciplina": nova_capa.disciplina,
            "color_hex": nova_capa.color_hex,
            "gruix_linia": nova_capa.gruix_linia,
            "es_immutable": nova_capa.es_immutable,
            "visible": nova_capa.visible,
            "version_id": nova_capa.version_id,
            "geometries_geojson": nova_capa.geometries_geojson,
        },
    )

    return CapaVectorialResponse(
        id=nova_capa.id,
        nom=nova_capa.nom,
        disciplina=nova_capa.disciplina,
        color_hex=nova_capa.color_hex,
        gruix_linia=nova_capa.gruix_linia,
        es_tancada=nova_capa.es_immutable,
        visible=nova_capa.visible,
        ordre_treball_id=nova_capa.ordre_treball_id,
        dades_geojson=nova_capa.geometries_geojson,
    )


@router.get("/{planol_id}/capes")
async def llistar_capes_operari_per_planol(
    planol_id: uuid.UUID,
    request: Request,
    ordre_treball_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """Llista les capes vectorials d'un plànol per a la PWA operari."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    stmt = select(CapaVectorial).where(
        CapaVectorial.planol_base_id == planol_id,
        CapaVectorial.empresa_id == uuid.UUID(empresa_id),
    )
    if ordre_treball_id is not None:
        stmt = stmt.where(CapaVectorial.ordre_treball_id == ordre_treball_id)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.put("/{planol_id}/capes/{capa_id}")
async def editar_capa_operari_per_planol(
    planol_id: uuid.UUID,
    capa_id: uuid.UUID,
    request: Request,
    payload: Dict[str, Any],
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """Edita una capa vectorial d'un plànol des de la PWA operari."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    stmt = select(CapaVectorial).where(
        CapaVectorial.id == capa_id,
        CapaVectorial.planol_base_id == planol_id,
        CapaVectorial.empresa_id == uuid.UUID(empresa_id),
    )
    capa = (await db.execute(stmt)).scalars().first()
    if not capa:
        raise HTTPException(status_code=404, detail="Capa no trobada")
    if capa.es_immutable:
        raise HTTPException(status_code=403, detail="La capa és immutable")

    if "nom" in payload:
        capa.nom = str(payload["nom"])
    if "geometries_geojson" in payload:
        capa.geometries_geojson = payload["geometries_geojson"]
    elif "dades_geojson" in payload:
        capa.geometries_geojson = payload["dades_geojson"]
    if "visible" in payload:
        capa.visible = bool(payload["visible"])

    capa.version_id += 1
    await db.commit()

    await SovereignStorageGateway.desar_entitat_json(
        db=db,
        empresa_id=empresa_id,
        categoria="planols_capes",
        item_id=str(capa.id),
        dades={
            "id": str(capa.id),
            "planol_base_id": str(capa.planol_base_id),
            "nom": capa.nom,
            "disciplina": capa.disciplina,
            "color_hex": capa.color_hex,
            "gruix_linia": capa.gruix_linia,
            "es_immutable": capa.es_immutable,
            "visible": capa.visible,
            "version_id": capa.version_id,
            "geometries_geojson": capa.geometries_geojson,
        },
    )

    return capa


class CapaAnotacioOperariResponse(BaseModel):
    id: uuid.UUID
    nom: str
    es_tancada: bool = False
    visible: bool = True
    pins: List[Dict[str, Any]] = []


@router.get("", response_model=List[CapaAnotacioOperariResponse])
async def llistar_capes_operari(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[CapaAnotacioOperariResponse]:
    """Llista les capes d'anotació vectorials de l'empresa per a la PWA operari."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    stmt = select(CapaAnotacio).where(CapaAnotacio.empresa_id == uuid.UUID(empresa_id))
    res = await db.execute(stmt)
    capes = res.scalars().all()

    return [
        CapaAnotacioOperariResponse(
            id=c.id,
            nom=c.nom_capa,
            es_tancada=(c.estat_capa == "TANCADA"),
            visible=True,
            pins=[],
        )
        for c in capes
    ]


@router.get("/{planol_id}/fitxer")
async def descarregar_fitxer_planol_operari(
    planol_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
):
    """Serveix el fitxer del plànol des del disc dur del client per a la PWA d'operari."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    stmt = select(PlanolBase).where(
        PlanolBase.id == planol_id, PlanolBase.empresa_id == uuid.UUID(empresa_id)
    )
    planol = (await db.execute(stmt)).scalars().first()
    if not planol or not planol.fitxer_path:
        raise HTTPException(status_code=404, detail="Fitxer de plànol no trobat")

    filename = os.path.basename(planol.fitxer_path)
    ext = os.path.splitext(filename)[1].lower()
    media_types = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".dxf": "application/dxf",
        ".dwg": "application/acad",
        ".geojson": "application/geo+json",
        ".json": "application/json",
        ".kml": "application/vnd.google-earth.kml+xml",
    }
    media_type = media_types.get(ext, "application/octet-stream")
    content_disposition_type = (
        "inline" if ext in [".pdf", ".png", ".jpg", ".jpeg", ".svg"] else "attachment"
    )
    return await SovereignStorageGateway.servir_fitxer(
        db=db,
        empresa_id=empresa_id,
        fitxer_path=planol.fitxer_path,
        media_type=media_type,
        disposition=content_disposition_type,
    )


@router.api_route("/{planol_id}/render", methods=["GET", "HEAD"])
async def renderitzar_planol_operari(
    planol_id: uuid.UUID,
    request: Request,
    pagina: int = 0,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Response:
    """Renderitza el plànol base en format imatge (PNG) en memòria per a visualització mòbil PWA."""
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    stmt = select(PlanolBase).where(
        PlanolBase.id == planol_id, PlanolBase.empresa_id == uuid.UUID(empresa_id)
    )
    planol = (await db.execute(stmt)).scalars().first()
    if not planol or not planol.fitxer_path:
        raise HTTPException(status_code=404, detail="Fitxer de plànol no trobat")

    raw_bytes, filename = await SovereignStorageGateway.obtenir_bytes_fitxer(
        db, empresa_id, planol.fitxer_path
    )
    ext = os.path.splitext(filename)[1].lower()
    if not ext and planol.tipus_fitxer:
        ext = f".{planol.tipus_fitxer.lower()}"

    if ext == ".pdf":
        import pymupdf

        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")  # type: ignore[no-untyped-call]
        if len(doc) == 0:
            raise HTTPException(status_code=400, detail="El document PDF no conté pàgines")
        idx = min(max(0, pagina), len(doc) - 1)
        page = doc[idx]
        if request.method == "HEAD":
            return Response(
                content=b"",
                media_type="image/png",
                headers={"X-Total-Pages": str(len(doc))},
            )
        pix = page.get_pixmap(dpi=150)
        return Response(
            content=pix.tobytes("png"),  # type: ignore[no-untyped-call]
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'inline; filename="{filename}.png"',
                "X-Total-Pages": str(len(doc)),
                "X-Page-Width": str(pix.width),
                "X-Page-Height": str(pix.height),
            },
        )

    if ext in [".tif", ".tiff"]:
        import pymupdf

        doc = pymupdf.open(stream=raw_bytes, filetype="tiff")  # type: ignore[no-untyped-call]
        if len(doc) == 0:
            raise HTTPException(status_code=400, detail="El fitxer TIFF no conté imatges")
        page = doc[0]
        if request.method == "HEAD":
            return Response(content=b"", media_type="image/png", headers={"X-Total-Pages": "1"})
        pix = page.get_pixmap(dpi=150)
        return Response(
            content=pix.tobytes("png"),  # type: ignore[no-untyped-call]
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'inline; filename="{filename}.png"',
                "X-Total-Pages": "1",
            },
        )

    media_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }
    return Response(
        content=b"" if request.method == "HEAD" else raw_bytes,
        media_type=media_types.get(ext, "image/png"),
        headers={"Cache-Control": "no-store", "X-Total-Pages": "1"},
    )


@router.get("/arxiu-extern", response_model=Dict[str, Any])
async def consultar_planol_arxiu_extern_empresa(
    request: Request,
    referencia: str | None = None,
    cerca: str | None = None,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Any:
    """Consulta un plànol o document tècnic extra al disc dur o ordinador local de l'empresa.

    El servidor central de Sevalor només emmagatzema les feines actives del dia. Si l'ordinador central
    de l'empresa (node_ia_url o disc_dur_url) està apagat o desconnectat, retorna HTTP 503 amb codi NODE_EMPRESA_OFFLINE.
    """
    ref_query = (referencia or cerca or "general").strip()
    empresa_id = request.state.empresa_id
    if not empresa_id or empresa_id == "undefined":
        raise HTTPException(status_code=401, detail="Context d'empresa no trobat")

    emp_res = await db.execute(select(Empresa).where(Empresa.id == uuid.UUID(empresa_id)))
    emp = emp_res.scalars().first()

    msg_offline = (
        "L'ordinador central de la teva empresa està apagat o desconnectat. "
        "Tens cobertura mòbil correcta, però aquest plànol extra viu al disc dur de l'oficina. "
        "Avisa a administració perquè encenguin l'equip central."
    )

    if not emp or not emp.node_ia_actiu:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "code": "NODE_EMPRESA_OFFLINE",
                "detail": {
                    "code": "NODE_EMPRESA_OFFLINE",
                    "message": msg_offline,
                },
            },
        )

    # 1. Consulta en viu via Túnel Invers Sobirà WSS (única via autoritzada en producció — ADR-001)
    target_key = empresa_target_key(emp.id)
    if await vault_tunnel_broker.is_online(target_key):
        try:
            existeix = await SovereignStorageGateway.existeix_fitxer_categoria(
                db, emp.id, "planols", ref_query
            )
            if existeix:
                return {
                    "status": "ok",
                    "fitxer": ref_query,
                    "ruta": f"vault://{emp.id}/05_planols_i_enginyeria/{ref_query}",
                    "mode": "WSS_TUNNEL",
                }
            llista = await vault_tunnel_broker.json_get_list(
                target_key,
                "05_planols_i_enginyeria",
            )
            return {
                "status": "ok",
                "items": llista[:20],
                "mode": "WSS_TUNNEL",
            }
        except VaultTunnelError:
            pass

    # 2. Suport exclusiu per a tests locals sense Docker (ruta explícita /tmp/...)
    disc_local = emp.disc_dur_url
    if (
        os.getenv("TESTING") == "1"
        and not os.path.exists("/.dockerenv")
        and disc_local
        and disc_local.startswith("/")
    ):
        import glob

        candidats = glob.glob(f"{disc_local}/**/{ref_query}*", recursive=True)
        if candidats:
            f = candidats[0]
            return {
                "status": "ok",
                "fitxer": os.path.basename(f),
                "ruta": f,
                "mode": "LOCAL_FS",
            }
        return {
            "status": "ok",
            "items": os.listdir(disc_local)[:10] if os.path.exists(disc_local) else [],
            "mode": "LOCAL_FS",
        }

    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "code": "NODE_EMPRESA_OFFLINE",
            "detail": {
                "code": "NODE_EMPRESA_OFFLINE",
                "message": msg_offline,
            },
        },
    )


planols_operari_router = APIRouter(
    prefix="/planols",
    tags=["Planols Operari Direct"],
    dependencies=[Depends(require_operari_pwa_full)],
)


@planols_operari_router.get("/operari", response_model=List[CapaAnotacioOperariResponse])
async def llistar_planols_operari_direct(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> List[CapaAnotacioOperariResponse]:
    """Endpoint directe /api/v1/planols/operari per a compatibilitat PWA."""
    return await llistar_capes_operari(request, db)
