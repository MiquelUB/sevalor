"""Control d'accés dinàmic i RBAC per a la PWA de camp (/operari).

Regles de negoci (Sevalor Suite):
- Ningú té un rol superior a CAP_DE_COLLA dins la PWA de camp.
- CAP_DE_COLLA: sempre té accés complet (`FULL`) a tots els mòduls de camp.
- OPERARI: sempre pot entrar a la PWA per fitxar (`FITXATGE_ONLY`).
  - Si té alguna Ordre de Treball (OT) activa assignada en solitari (sense Cap de Colla
    assignat a aquella OT), obté automàticament accés complet (`FULL`, equivalent a CAP_DE_COLLA).
  - Si està assignat amb un Cap de Colla (o sense OT en solitari), només pot fer fitxatge
    d'inici/fi de jornada i consultar la seva identificació (`FITXATGE_ONLY`).
- BOSS / ENGINYER: només poden entrar a `/operari` si tenen almenys una OT activa assignada;
  en aquest cas operen amb permisos equivalents a CAP_DE_COLLA (`FULL`). Sense OT activa -> 403.
- SECRETARIA / COMPTABILITAT / altres: accés denegat (`DENIED`) a `/operari`.
- SUPERADMIN: només amb sessió d'impersonació activa (`is_impersonation=True`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context
from app.core.security import get_current_user_claims
from app.models.models import OrdreTreball, OrdreTreballOperari, Usuari

ACTIVE_OT_ESTATS: tuple[str, ...] = (
    "PENDENT",
    "ASSIGNADA",
    "PROGRAMADA",
    "EN_CURS",
    "EN_OBRA",
    "EN_RUTA",
    "PAUSADA",
)

PWA_MODE_FULL = "FULL"
PWA_MODE_FITXATGE_ONLY = "FITXATGE_ONLY"
PWA_MODE_DENIED = "DENIED"


@dataclass(frozen=True)
class OperariPwaAccess:
    """Resultat de la resolució dinàmica de permisos dins la PWA de camp."""

    can_access_pwa: bool
    pwa_mode: str  # "FULL" | "FITXATGE_ONLY" | "DENIED"
    effective_role: Optional[str]  # "CAP_DE_COLLA" | "OPERARI_FITXATGE" | None
    has_assigned_ot: bool = False
    is_solo_on_ot: bool = False
    reason: Optional[str] = None


async def resolve_operari_pwa_access(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    user_id: uuid.UUID,
    rol: str,
    is_impersonation: bool = False,
) -> OperariPwaAccess:
    """Resol el nivell d'accés efectiu d'un usuari a la PWA de camp `/operari`."""
    rol_norm = (rol or "").strip().upper()

    if rol_norm == "SUPERADMIN":
        if is_impersonation:
            return OperariPwaAccess(
                can_access_pwa=True,
                pwa_mode=PWA_MODE_FULL,
                effective_role="CAP_DE_COLLA",
                has_assigned_ot=True,
                is_solo_on_ot=True,
            )
        return OperariPwaAccess(
            can_access_pwa=False,
            pwa_mode=PWA_MODE_DENIED,
            effective_role=None,
            reason="El SUPERADMIN no pot accedir a la PWA de camp sense sessió d'impersonació.",
        )

    if rol_norm == "CAP_DE_COLLA":
        return OperariPwaAccess(
            can_access_pwa=True,
            pwa_mode=PWA_MODE_FULL,
            effective_role="CAP_DE_COLLA",
            has_assigned_ot=True,
            is_solo_on_ot=False,
        )

    if rol_norm not in ("OPERARI", "BOSS", "ENGINYER"):
        return OperariPwaAccess(
            can_access_pwa=False,
            pwa_mode=PWA_MODE_DENIED,
            effective_role=None,
            reason=f"El rol '{rol_norm}' no té accés a la PWA de camp (/operari).",
        )

    # Buscar OTs actives on participa aquest usuari (com a cap_de_colla_id o a la taula pivot)
    subq_pivot = select(OrdreTreballOperari.ordre_treball_id).where(
        OrdreTreballOperari.empresa_id == empresa_id,
        OrdreTreballOperari.operari_id == user_id,
    )
    stmt_ots = select(OrdreTreball).where(
        OrdreTreball.empresa_id == empresa_id,
        OrdreTreball.estat.in_(ACTIVE_OT_ESTATS),
        or_(
            OrdreTreball.cap_de_colla_id == user_id,
            OrdreTreball.id.in_(subq_pivot),
        ),
    )
    res_ots = await db.execute(stmt_ots)
    ots_actives = list(res_ots.scalars().all())
    has_assigned_ot = len(ots_actives) > 0

    if rol_norm in ("BOSS", "ENGINYER"):
        if has_assigned_ot:
            return OperariPwaAccess(
                can_access_pwa=True,
                pwa_mode=PWA_MODE_FULL,
                effective_role="CAP_DE_COLLA",
                has_assigned_ot=True,
                is_solo_on_ot=False,
            )
        return OperariPwaAccess(
            can_access_pwa=False,
            pwa_mode=PWA_MODE_DENIED,
            effective_role=None,
            has_assigned_ot=False,
            reason="No tens cap Ordre de Treball activa assignada per accedir a la PWA de camp.",
        )

    # Rol OPERARI: sempre pot fitxar.
    # - Si està assignat amb un Cap de Colla (en una OT activa amb Cap de Colla o amb cap_de_grup_id
    #   assignat a RRHH) i NO té cap OT activa en solitari -> FITXATGE_ONLY.
    # - Si té una OT activa assignada en solitari o no està sota cap Cap de Colla -> FULL (Cap de Colla).
    usr_cap_grup = (
        await db.execute(
            select(Usuari.cap_de_grup_id).where(
                Usuari.id == user_id,
                Usuari.empresa_id == empresa_id,
            )
        )
    ).scalar_one_or_none()

    is_solo_on_ot = False
    is_under_cap_on_ot = False
    if ots_actives:
        ot_ids = [ot.id for ot in ots_actives]
        pivot_rows = (
            await db.execute(
                select(OrdreTreballOperari, Usuari.rol)
                .join(Usuari, Usuari.id == OrdreTreballOperari.operari_id)
                .where(
                    OrdreTreballOperari.empresa_id == empresa_id,
                    OrdreTreballOperari.ordre_treball_id.in_(ot_ids),
                )
            )
        ).all()

        members_by_ot: Dict[uuid.UUID, list[tuple[uuid.UUID, str, bool]]] = {}
        for link, member_rol in pivot_rows:
            members_by_ot.setdefault(link.ordre_treball_id, []).append(
                (link.operari_id, (member_rol or "").upper(), bool(link.es_cap_de_colla))
            )

        for ot in ots_actives:
            members = members_by_ot.get(ot.id, [])
            te_altre_cap = (ot.cap_de_colla_id is not None and ot.cap_de_colla_id != user_id) or any(
                m_uid != user_id and (m_rol == "CAP_DE_COLLA" or m_es_cap)
                for m_uid, m_rol, m_es_cap in members
            )
            if te_altre_cap:
                is_under_cap_on_ot = True
            else:
                is_solo_on_ot = True

    esta_sota_cap = is_under_cap_on_ot or (usr_cap_grup is not None)
    if esta_sota_cap and not is_solo_on_ot:
        return OperariPwaAccess(
            can_access_pwa=True,
            pwa_mode=PWA_MODE_FITXATGE_ONLY,
            effective_role="OPERARI_FITXATGE",
            has_assigned_ot=has_assigned_ot,
            is_solo_on_ot=False,
            reason=(
                "Assignat sota supervisió de Cap de Colla: només tens accés a fitxatge d'inici "
                "i fi de jornada."
            ),
        )

    return OperariPwaAccess(
        can_access_pwa=True,
        pwa_mode=PWA_MODE_FULL,
        effective_role="CAP_DE_COLLA",
        has_assigned_ot=has_assigned_ot,
        is_solo_on_ot=is_solo_on_ot,
    )


async def _resolve_access_from_request(
    request: Request,
    db: AsyncSession,
    claims: Dict[str, Any],
) -> OperariPwaAccess:
    """Helper intern que extreu empresa_id, user_id i rol de la petició i resol l'accés."""
    empresa_id_raw = getattr(request.state, "empresa_id", None) or claims.get("empresa_id")
    user_id_raw = claims.get("sub")
    rol = str(claims.get("rol", "")).upper()
    is_impersonation = bool(claims.get("is_impersonation", False))

    if not empresa_id_raw or not user_id_raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Context d'usuari o empresa no vàlid.",
        )

    try:
        emp_uuid = uuid.UUID(str(empresa_id_raw))
        usr_uuid = uuid.UUID(str(user_id_raw))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Identificador d'usuari o empresa invàlid.",
        ) from exc

    access = await resolve_operari_pwa_access(
        db=db,
        empresa_id=emp_uuid,
        user_id=usr_uuid,
        rol=rol,
        is_impersonation=is_impersonation,
    )
    request.state.operari_pwa_access = access
    return access


async def require_operari_pwa_fitxatge(
    request: Request,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Dependència FastAPI per a endpoints de fitxatge/identificació a `/operari`.

    Permet `FULL` i `FITXATGE_ONLY`; rebutja `DENIED` amb HTTP 403.
    """
    access = await _resolve_access_from_request(request, db, claims)
    if not access.can_access_pwa:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=access.reason or "Accés denegat a la PWA de camp (/operari).",
        )
    return claims


async def require_operari_pwa_full(
    request: Request,
    claims: Dict[str, Any] = Depends(get_current_user_claims),
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> Dict[str, Any]:
    """Dependència FastAPI per a mòduls operatius de camp (feines, picking, vehicles, plànols, tiquets, incidències, copilot).

    Només permet usuaris amb `pwa_mode == "FULL"` (CAP_DE_COLLA, OPERARI en solitari,
    o BOSS/ENGINYER amb OT activa assignada). Un OPERARI sota Cap de Colla rep HTTP 403.
    """
    access = await _resolve_access_from_request(request, db, claims)
    if access.pwa_mode != PWA_MODE_FULL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=access.reason
            or "Accés restringit: només el Cap de Colla o operari assignat en solitari pot accedir a aquest mòdul.",
        )
    return claims
