"""Registre unificat dels 8 mòduls de handlers sobirans i les 38 eines de negoci (Copilot v4.0)."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.copilot.disk_cache import SovereignDomainHandler
from app.services.copilot.handlers.auditoria_marge import SubagentAuditoriaMarge
from app.services.copilot.handlers.client_telegram import SubagentClientTelegram
from app.services.copilot.handlers.flota import SubagentFlotaDespatx
from app.services.copilot.handlers.general_rag import SubagentGeneralRag
from app.services.copilot.handlers.logistica import SubagentLogisticaEstoc
from app.services.copilot.handlers.ocr_vision import SubagentOcrVision
from app.services.copilot.handlers.peritatge import SubagentPeritatgeCamp
from app.services.copilot.handlers.planificacio import SubagentPlanificacioEquip
from app.services.copilot.tools_registry import (
    SUBAGENT_ID_TO_SKILL_ID,
    TOOL_REGISTRY,
    validate_tool_args,
)


class DomainHandlerRegistry:
    """Contenidor dels 8 mòduls de handlers de domini (Zero SQL, 100% disc sobirà via WSS)."""

    def __init__(self) -> None:
        self.auditoria_marge = SubagentAuditoriaMarge()
        self.planificacio_equip = SubagentPlanificacioEquip()
        self.logistica_estoc = SubagentLogisticaEstoc()
        self.flota_despatx = SubagentFlotaDespatx()
        self.peritatge_camp = SubagentPeritatgeCamp()
        self.ocr_vision = SubagentOcrVision()
        self.client_telegram = SubagentClientTelegram()
        self.general_rag = SubagentGeneralRag()

        self.all_handlers: List[SovereignDomainHandler] = [
            self.auditoria_marge,
            self.planificacio_equip,
            self.logistica_estoc,
            self.flota_despatx,
            self.peritatge_camp,
            self.ocr_vision,
            self.client_telegram,
            self.general_rag,
        ]
        self.by_subagent_id: Dict[str, SovereignDomainHandler] = {
            h.id: h for h in self.all_handlers
        }
        self.by_skill_id: Dict[str, SovereignDomainHandler] = {
            SUBAGENT_ID_TO_SKILL_ID.get(h.id, h.id): h for h in self.all_handlers
        }
        self.tool_to_handler: Dict[str, SovereignDomainHandler] = {}
        for tool_name, spec in TOOL_REGISTRY.items():
            handler = self.by_subagent_id.get(spec.subagent_id)
            if handler is not None:
                self.tool_to_handler[tool_name] = handler

    def get_handler_for_tool(self, tool_name: str) -> Optional[SovereignDomainHandler]:
        return self.tool_to_handler.get(tool_name)

    def get_handler_for_skill(self, skill_id: str) -> Optional[SovereignDomainHandler]:
        clean = (skill_id or "").strip()
        if clean in self.by_skill_id:
            return self.by_skill_id[clean]
        return self.by_subagent_id.get(clean)

    async def execute_tool(
        self,
        tool_name: str,
        raw_args: Optional[Dict[str, Any]],
        *,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        caller_role: Optional[str] = None,
        caller_user_id: Optional[uuid.UUID] = None,
    ) -> Dict[str, Any]:
        """Executa una eina validada aplicant la 2a barrera RBAC del `codi_master`."""
        spec = TOOL_REGISTRY.get(tool_name)
        if spec is None:
            raise ValueError(f"Eina no registrada al catàleg tancat: {tool_name!r}")

        role_up = (caller_role or "").strip().upper()
        if role_up and role_up != "SUPERADMIN" and role_up not in spec.allowed_roles:
            return {
                "trobat": False,
                "error": True,
                "missatge": "Aquesta informació és restringida a la Direcció de l'empresa.",
            }

        handler = self.tool_to_handler.get(tool_name)
        if handler is None:
            raise ValueError(f"Cap handler de domini registrat per a l'eina {tool_name!r}")

        clean_args = validate_tool_args(tool_name, raw_args)
        return await handler.execute_tool(
            tool_name,
            clean_args,
            db,
            empresa_id,
            caller_role=caller_role,
            caller_user_id=caller_user_id,
        )


handler_registry = DomainHandlerRegistry()

__all__ = [
    "DomainHandlerRegistry",
    "handler_registry",
    "SubagentAuditoriaMarge",
    "SubagentClientTelegram",
    "SubagentFlotaDespatx",
    "SubagentGeneralRag",
    "SubagentLogisticaEstoc",
    "SubagentOcrVision",
    "SubagentPeritatgeCamp",
    "SubagentPlanificacioEquip",
]
