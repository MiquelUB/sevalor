import logging
import os
import traceback
from contextlib import asynccontextmanager
from typing import AsyncGenerator

if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s:     [%(name)s] %(message)s",
    )

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from app.api.v1.auth import router as auth_router
from app.api.v1.docs_serve import router as docs_serve_router
from app.api.v1.gestio.cerca import router as cerca_router
from app.api.v1.gestio.cerca import spotlight_router
from app.api.v1.gestio.clients import router as clients_router
from app.api.v1.gestio.comptabilitat import router as comptabilitat_router
from app.api.v1.gestio.configuracio import obtenir_dades_empresa, obtenir_marca_camaleonica
from app.api.v1.gestio.configuracio import router as configuracio_router
from app.api.v1.gestio.contractes import router as contractes_router
from app.api.v1.gestio.control_horari import router as control_horari_router
from app.api.v1.gestio.copilot import router as copilot_router
from app.api.v1.gestio.dashboard import router as dashboard_router
from app.api.v1.gestio.economia import router as economia_router
from app.api.v1.gestio.feines import intervencions_router
from app.api.v1.gestio.feines import router as feines_router
from app.api.v1.gestio.flota import router as flota_router
from app.api.v1.gestio.ia import router as ia_router
from app.api.v1.gestio.magatzem import router as magatzem_router
from app.api.v1.gestio.notificacions import router as notificacions_router
from app.api.v1.gestio.operaris import router as operaris_router
from app.api.v1.gestio.operativa_financera import router as operativa_financera_router
from app.api.v1.gestio.planols import router as planols_router
from app.api.v1.gestio.pressupostos import router as pressupostos_router
from app.api.v1.gestio.proveidors import router as proveidors_router
from app.api.v1.gestio.ws import router as ws_router
from app.api.v1.health import router as health_router
from app.api.v1.operari_auth import enrolament_router as operari_enrolament_router
from app.api.v1.operari_auth import router as operari_auth_router
from app.api.v1.operari_pwa.copilot import router as operari_copilot_router
from app.api.v1.operari_pwa.feines import llistar_les_meves_feines
from app.api.v1.operari_pwa.feines import router as feines_pwa_router
from app.api.v1.operari_pwa.identificacio import router as identificacio_router
from app.api.v1.operari_pwa.incidencies import router as incidencies_router
from app.api.v1.operari_pwa.jornada import router as jornada_router
from app.api.v1.operari_pwa.picking import materials_operari_router
from app.api.v1.operari_pwa.picking import router as picking_router
from app.api.v1.operari_pwa.planols import planols_operari_router
from app.api.v1.operari_pwa.planols import router as operari_planols_router
from app.api.v1.operari_pwa.sync import router as sync_router
from app.api.v1.operari_pwa.tiquets import router as tiquets_router
from app.api.v1.operari_pwa.vehicles import llistar_estoc_furgonetes
from app.api.v1.operari_pwa.vehicles import router as vehicles_pwa_router
from app.api.v1.public_docs import router as public_docs_router
from app.api.v1.public_pressupostos import router as public_pressupostos_router
from app.api.v1.public_tenant import compat_public_router
from app.api.v1.public_tenant import router as public_tenant_router
from app.api.v1.superadmin.crm_facturacio import router as crm_facturacio_router
from app.api.v1.superadmin.crm_prospeccio import router as crm_prospeccio_router
from app.api.v1.superadmin.empreses import router as empreses_router
from app.api.v1.superadmin.tenants import router as tenants_router
from app.api.v1.telemetria import router as telemetria_router
from app.api.v1.vault_tunnel import router as vault_tunnel_router
from app.api.v1.webhooks.telegram import router as telegram_webhook_router
from app.api.v1.workers import router as workers_router
from app.core.config import settings
from app.middleware.tenant import TenantMiddleware

"""Punt d'entrada principal de l'API de Sevalor Suite."""


redis_url = os.getenv("REDIS_URL", "redis://:sevalor_redis_pass@127.0.0.1:6380/0")
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["100/minute"],
    storage_uri=redis_url if os.getenv("TESTING") != "1" else "memory://",
    swallow_errors=True,
)


async def _ensure_schema_columns() -> None:
    """Comprova de forma no bloquejant si falten columnes crítiques abans d'executar cap DDL."""
    try:
        from sqlalchemy import text

        from app.core.db import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            await session.execute(text("SET LOCAL lock_timeout = '2s'"))
            await session.execute(text("SET LOCAL statement_timeout = '5s'"))

            res_emp = await session.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'empreses' AND column_name = 'disc_dur_url'"
                )
            )
            if not res_emp.scalar():
                await session.execute(
                    text("ALTER TABLE empreses ADD COLUMN IF NOT EXISTS disc_dur_url VARCHAR(255);")
                )

            res_ot = await session.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'ordres_treball' AND column_name = 'desviacio_geovalla'"
                )
            )
            if not res_ot.scalar():
                await session.execute(
                    text(
                        """
                        ALTER TABLE ordres_treball
                            ADD COLUMN IF NOT EXISTS hora_inici_real TIMESTAMPTZ,
                            ADD COLUMN IF NOT EXISTS hora_fi_real TIMESTAMPTZ,
                            ADD COLUMN IF NOT EXISTS gps_inici_lat NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS gps_inici_lng NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS gps_fi_lat NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS gps_fi_lng NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS desviacio_geovalla BOOLEAN NOT NULL DEFAULT false,
                            ADD COLUMN IF NOT EXISTS justificacio_geovalla TEXT,
                            ADD COLUMN IF NOT EXISTS foto_evidencia_desviacio VARCHAR(500);
                        """
                    )
                )

            res_trams = await session.execute(
                text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'ordres_treball_trams_temps'"
                )
            )
            if not res_trams.scalar():
                await session.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS ordres_treball_trams_temps (
                            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                            empresa_id UUID NOT NULL REFERENCES empreses(id) ON DELETE CASCADE,
                            ordre_treball_id UUID NOT NULL REFERENCES ordres_treball(id) ON DELETE CASCADE,
                            operari_id UUID REFERENCES usuaris(id) ON DELETE SET NULL,
                            hora_inici TIMESTAMPTZ NOT NULL DEFAULT now(),
                            hora_fi TIMESTAMPTZ,
                            gps_inici_lat NUMERIC(9, 6),
                            gps_inici_lng NUMERIC(9, 6),
                            gps_fi_lat NUMERIC(9, 6),
                            gps_fi_lng NUMERIC(9, 6),
                            durada_segons INTEGER NOT NULL DEFAULT 0,
                            desviacio_geovalla BOOLEAN NOT NULL DEFAULT FALSE,
                            justificacio_gps TEXT,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                        );
                        """
                    )
                )
                await session.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_ordres_treball_trams_temps_empresa_id ON ordres_treball_trams_temps(empresa_id);"
                    )
                )
                await session.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_ordres_treball_trams_temps_ordre_id ON ordres_treball_trams_temps(ordre_treball_id);"
                    )
                )
                await session.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_ordres_treball_trams_temps_operari_id ON ordres_treball_trams_temps(operari_id);"
                    )
                )
                await session.execute(
                    text("ALTER TABLE ordres_treball_trams_temps ENABLE ROW LEVEL SECURITY;")
                )
                await session.execute(
                    text("ALTER TABLE ordres_treball_trams_temps FORCE ROW LEVEL SECURITY;")
                )
                await session.execute(
                    text(
                        "DROP POLICY IF EXISTS tenant_isolation_ordres_treball_trams_temps ON ordres_treball_trams_temps;"
                    )
                )
                await session.execute(
                    text(
                        """
                        CREATE POLICY tenant_isolation_ordres_treball_trams_temps ON ordres_treball_trams_temps
                            USING (empresa_id = NULLIF(current_setting('app.current_empresa_id', true), '')::uuid)
                            WITH CHECK (empresa_id = NULLIF(current_setting('app.current_empresa_id', true), '')::uuid);
                        """
                    )
                )
                await session.execute(
                    text(
                        """
                        DO $$
                        BEGIN
                            IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'sevalor_app') THEN
                                GRANT SELECT, INSERT, UPDATE, DELETE ON ordres_treball_trams_temps TO sevalor_app;
                            END IF;
                        END
                        $$;
                        """
                    )
                )

            res_pol = await session.execute(
                text(
                    "SELECT 1 FROM pg_policies "
                    "WHERE tablename = 'factures_capcalera' "
                    "AND policyname = 'economics_boss_only_factures_capcalera' "
                    "AND qual LIKE '%SECRETARIA%'"
                )
            )
            if not res_pol.scalar():
                for tbl in (
                    "factures_capcalera",
                    "factures_linies",
                    "factures_proveidor",
                    "factures_proveidor_linies",
                    "outbox_enviaments_aeat",
                    "registre_esdeveniments_sif",
                ):
                    await session.execute(
                        text(
                            f"""
                            DROP POLICY IF EXISTS economics_boss_only_{tbl} ON public.{tbl};
                            CREATE POLICY economics_boss_only_{tbl} ON public.{tbl}
                                AS RESTRICTIVE
                                FOR ALL
                                USING (
                                    NULLIF(current_setting('app.current_user_role', true), '')
                                    IN ('BOSS', 'SUPERADMIN', 'SECRETARIA', 'COMPTABILITAT')
                                )
                                WITH CHECK (
                                    NULLIF(current_setting('app.current_user_role', true), '')
                                    IN ('BOSS', 'SUPERADMIN', 'SECRETARIA', 'COMPTABILITAT')
                                );
                            """
                        )
                    )
            res_cli = await session.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'clients' AND column_name = 'web'"
                )
            )
            if not res_cli.scalar():
                await session.execute(
                    text(
                        """
                        ALTER TABLE public.clients
                            ADD COLUMN IF NOT EXISTS web VARCHAR(255),
                            ADD COLUMN IF NOT EXISTS persona_contacte VARCHAR(150),
                            ADD COLUMN IF NOT EXISTS dades_contacte TEXT;
                        """
                    )
                )

            res_usr_gps = await session.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'usuaris' AND column_name = 'ultima_posicio_precisio_m'"
                )
            )
            if not res_usr_gps.scalar():
                await session.execute(
                    text(
                        """
                        ALTER TABLE public.usuaris
                            ADD COLUMN IF NOT EXISTS ultima_latitud NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS ultima_longitud NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS ultima_posicio_at TIMESTAMPTZ,
                            ADD COLUMN IF NOT EXISTS ultima_posicio_precisio_m NUMERIC(8, 2);
                        """
                    )
                )

            res_ot_gps = await session.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'ordres_treball' AND column_name = 'gps_sortida_lat'"
                )
            )
            if not res_ot_gps.scalar():
                await session.execute(
                    text(
                        """
                        ALTER TABLE public.ordres_treball
                            ADD COLUMN IF NOT EXISTS gps_sortida_lat NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS gps_sortida_lng NUMERIC(9, 6),
                            ADD COLUMN IF NOT EXISTS hora_sortida_trajecte TIMESTAMPTZ;
                        """
                    )
                )

            await session.commit()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    if os.getenv("TESTING") != "1":
        import asyncio

        asyncio.create_task(_ensure_schema_columns())
    yield


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="API Core Multi-Tenant per a la plataforma Sevalor Suite",
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]

app.add_middleware(TenantMiddleware)
app.add_middleware(SlowAPIMiddleware)


@app.middleware("http")
async def normalitzar_prefix_api_v1(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Normalitza peticions amb prefix redundant /api/v1/api/v1 procedents de clients de test o proxys."""
    path = request.scope.get("path", "")
    if path.startswith("/api/v1/api/v1"):
        request.scope["path"] = path[len("/api/v1") :]
    return await call_next(request)



@app.middleware("http")
async def metrics_middleware(request, call_next):  # type: ignore[no-untyped-def]
    """Mesura durada i codi d'estat reals de cada petició (només metadades, cap dada de negoci)."""
    import time as _time

    from app.core import metrics as _metrics

    inici = _time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        _metrics.record((_time.perf_counter() - inici) * 1000.0, status_code)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_origin_regex=r"^https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(health_router, prefix=settings.API_V1_STR)
app.include_router(vault_tunnel_router, prefix=settings.API_V1_STR)

app.include_router(tenants_router, prefix=settings.API_V1_STR)
app.include_router(empreses_router, prefix=settings.API_V1_STR)
app.include_router(crm_facturacio_router, prefix=settings.API_V1_STR)
app.include_router(crm_prospeccio_router, prefix=settings.API_V1_STR)
app.include_router(operaris_router, prefix=settings.API_V1_STR)
app.include_router(control_horari_router, prefix=settings.API_V1_STR)
app.include_router(clients_router, prefix=settings.API_V1_STR)
app.include_router(proveidors_router, prefix=settings.API_V1_STR)
app.include_router(flota_router, prefix=settings.API_V1_STR)


app.include_router(public_docs_router, prefix=settings.API_V1_STR)
app.include_router(public_pressupostos_router, prefix=settings.API_V1_STR)
app.include_router(public_tenant_router, prefix=settings.API_V1_STR)
app.include_router(compat_public_router, prefix=settings.API_V1_STR)
app.include_router(docs_serve_router)
app.include_router(docs_serve_router, prefix=settings.API_V1_STR)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    err = traceback.format_exc()
    return JSONResponse(
        status_code=400,
        content={"detail": f"GLOBAL 500 CAUGHT: {str(exc)}", "traceback": err},
    )


app.include_router(magatzem_router, prefix=settings.API_V1_STR)
app.include_router(telegram_webhook_router, prefix=settings.API_V1_STR)
app.include_router(dashboard_router, prefix=settings.API_V1_STR)
app.include_router(ws_router, prefix=settings.API_V1_STR)
app.include_router(feines_router, prefix=settings.API_V1_STR)
app.include_router(planols_router, prefix=settings.API_V1_STR)
app.include_router(pressupostos_router, prefix=settings.API_V1_STR)
app.include_router(comptabilitat_router, prefix=settings.API_V1_STR)
app.include_router(operativa_financera_router, prefix=settings.API_V1_STR)
app.include_router(economia_router, prefix=settings.API_V1_STR)
app.include_router(contractes_router, prefix=settings.API_V1_STR)
app.include_router(notificacions_router, prefix=settings.API_V1_STR)
app.include_router(operari_auth_router, prefix=settings.API_V1_STR)
app.include_router(operari_enrolament_router, prefix=settings.API_V1_STR)
app.include_router(auth_router, prefix=settings.API_V1_STR + "/auth", tags=["Autenticació Oficina"])
app.include_router(jornada_router, prefix=settings.API_V1_STR)
app.include_router(feines_pwa_router, prefix=settings.API_V1_STR)
app.include_router(picking_router, prefix=settings.API_V1_STR)
app.include_router(incidencies_router, prefix=settings.API_V1_STR)
app.include_router(tiquets_router, prefix=settings.API_V1_STR)
app.include_router(vehicles_pwa_router, prefix=settings.API_V1_STR)
app.include_router(sync_router, prefix=settings.API_V1_STR + "/operari_pwa")
app.include_router(sync_router, prefix=settings.API_V1_STR)
app.include_router(operari_planols_router, prefix=settings.API_V1_STR)
app.include_router(materials_operari_router, prefix=settings.API_V1_STR)
app.include_router(planols_operari_router, prefix=settings.API_V1_STR)
app.include_router(operari_copilot_router, prefix=settings.API_V1_STR)
app.include_router(identificacio_router, prefix=settings.API_V1_STR)

compat_pwa_router = APIRouter(prefix="/operari_pwa", tags=["Operari PWA Compat"])
compat_pwa_router.add_api_route("/feines", llistar_les_meves_feines, methods=["GET"])
compat_pwa_router.add_api_route("/vehicles/stock", llistar_estoc_furgonetes, methods=["GET"])
app.include_router(compat_pwa_router, prefix=settings.API_V1_STR)

app.include_router(intervencions_router, prefix=settings.API_V1_STR)
app.include_router(cerca_router, prefix=settings.API_V1_STR)
app.include_router(spotlight_router, prefix=settings.API_V1_STR)
app.include_router(configuracio_router, prefix=settings.API_V1_STR)

# Compatibilitat de rutes per a crides directes a /configuracio/empresa


compat_config_router = APIRouter(prefix="/configuracio", tags=["Configuració Compat"])
compat_config_router.add_api_route("/empresa", obtenir_dades_empresa, methods=["GET"])
compat_config_router.add_api_route("/empresa/marca", obtenir_marca_camaleonica, methods=["GET"])
app.include_router(compat_config_router, prefix=settings.API_V1_STR)
app.include_router(copilot_router, prefix=settings.API_V1_STR)
app.include_router(ia_router, prefix=settings.API_V1_STR)
app.include_router(telemetria_router, prefix=settings.API_V1_STR)
app.include_router(workers_router, prefix=settings.API_V1_STR + "/workers", tags=["Workers Celery"])


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "operational",
    }
