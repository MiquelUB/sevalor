"""Caché d'abast de petició (`RequestDiskCache`) i classe base sobirana per als 38 handlers de domini (Copilot v4.0)."""

from __future__ import annotations

import asyncio
import re
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.sovereign_storage import SovereignStorageGateway
from app.services.sovereign_sync_service import reparar_categoria_buida_si_cal


async def _load_sovereign_category_with_repair(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    categoria: str,
) -> List[Dict[str, Any]]:
    """Llegeix del disc sobirà; si la carpeta és buida i el PC és online, auto-repara i rellegeix."""
    items = await SovereignStorageGateway.llegir_entitats_json(db, empresa_id, categoria)
    if items:
        return items
    repaired = await reparar_categoria_buida_si_cal(db, empresa_id, categoria)
    if repaired:
        return await SovereignStorageGateway.llegir_entitats_json(db, empresa_id, categoria)
    return items


class RequestDiskCache:
    """Caché estrictament d'abast de petició per evitar lectures WSS duplicades i coalescent crides paral·leles."""

    def __init__(self) -> None:
        self._data: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        self._inflight: Dict[Tuple[str, str], asyncio.Task[List[Dict[str, Any]]]] = {}
        self.hits: int = 0
        self.misses: int = 0

    async def get_or_load(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        categoria: str,
    ) -> List[Dict[str, Any]]:
        key = (str(empresa_id), str(categoria))
        if key in self._data:
            self.hits += 1
            return list(self._data[key])

        existing = self._inflight.get(key)
        if existing is not None:
            self.hits += 1
            return list(await existing)

        self.misses += 1
        task: asyncio.Task[List[Dict[str, Any]]] = asyncio.create_task(
            _load_sovereign_category_with_repair(db, empresa_id, categoria)
        )
        self._inflight[key] = task
        try:
            result = await task
            self._data[key] = list(result)
            return list(result)
        finally:
            self._inflight.pop(key, None)

    def invalidate(self, empresa_id: uuid.UUID, categoria: str) -> None:
        key = (str(empresa_id), str(categoria))
        self._data.pop(key, None)


_ACTIVE_DISK_CACHE: ContextVar[Optional[RequestDiskCache]] = ContextVar(
    "sevalor_copilot_v4_disk_cache", default=None
)


@contextmanager
def request_disk_cache_scope() -> Iterator[RequestDiskCache]:
    """Activa una `RequestDiskCache` aïllada per a la durada d'una sola consulta del Copilot."""
    cache = RequestDiskCache()
    token = _ACTIVE_DISK_CACHE.set(cache)
    try:
        yield cache
    finally:
        _ACTIVE_DISK_CACHE.reset(token)


def get_active_disk_cache() -> Optional[RequestDiskCache]:
    """Retorna la `RequestDiskCache` activa en la petició actual (si existeix)."""
    return _ACTIVE_DISK_CACHE.get()


class SovereignDomainHandler(ABC):
    """Classe base per als mòduls de handlers de negoci (lectura exclusiva al disc sobirà via WSS)."""

    id: str
    nom: str
    descripcio: str
    allowed_roles: List[str]
    system_prompt: str
    tools_schema: List[Dict[str, Any]]

    async def read_sovereign_category(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        categoria: str,
    ) -> List[Dict[str, Any]]:
        """Llegeix totes les fitxes verificades (HMAC + tenant) d'una categoria al disc de l'empresa."""
        cache = _ACTIVE_DISK_CACHE.get()
        if cache is not None:
            return await cache.get_or_load(db, empresa_id, categoria)
        return await _load_sovereign_category_with_repair(db, empresa_id, categoria)

    async def save_sovereign_entity(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        categoria: str,
        item_id: str | uuid.UUID,
        dades: Dict[str, Any],
    ) -> str:
        """Desa una fitxa JSON signada amb HMAC al disc dur dedicat de l'empresa."""
        res = await SovereignStorageGateway.desar_entitat_json(
            db, empresa_id, categoria, item_id, dades
        )
        cache = _ACTIVE_DISK_CACHE.get()
        if cache is not None:
            cache.invalidate(empresa_id, categoria)
        return res

    async def read_sovereign_text(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        categoria: str,
        nom_fitxer: str,
    ) -> Optional[str]:
        """Llegeix un fitxer de text directament del disc sobirà de l'empresa."""
        return await SovereignStorageGateway.llegir_text_fitxer(
            db, empresa_id, categoria, nom_fitxer
        )

    async def search_sovereign_categories(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        categories: Sequence[str],
        query_text: str,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Cerca textual multi-carpeta en paral·lel sobre fitxes verificades del disc dur del tenant."""
        q_norm = (query_text or "").strip().lower()
        tokens = [t for t in re.split(r"[\s,;:\-_]+", q_norm) if len(t) >= 2]
        batches = await asyncio.gather(
            *(self.read_sovereign_category(db, empresa_id, cat) for cat in categories)
        )
        resultats: List[Dict[str, Any]] = []
        for cat, registres in zip(categories, batches):
            for item in registres:
                haystack = " ".join(
                    str(v)
                    for k, v in item.items()
                    if k != "_sovereign_meta" and v is not None
                ).lower()
                if not q_norm or q_norm in haystack or any(tok in haystack for tok in tokens):
                    resultats.append({**item, "_categoria": cat})
                    if len(resultats) >= limit:
                        return resultats
        return resultats

    @staticmethod
    def match_query_record(
        record: Dict[str, Any],
        query_text: str,
        fields: Optional[Sequence[str]] = None,
    ) -> bool:
        """Comprova coincidència segura (exacta o per tokens significatius) en una fitxa JSON."""
        q_norm = (query_text or "").strip().lower()
        if not q_norm:
            return True
        keys = fields if fields is not None else [k for k in record.keys() if k != "_sovereign_meta"]
        haystack = " ".join(str(record.get(k, "")) for k in keys if record.get(k) is not None).lower()
        if q_norm in haystack:
            return True
        tokens = [t for t in re.split(r"[\s,;:/\-_]+", q_norm) if len(t) >= 3]
        return bool(tokens and any(tok in haystack for tok in tokens))

    @abstractmethod
    def can_handle(self, query: str, rol: str) -> bool:
        """Determina si aquest handler té la competència per atendre la consulta."""
        pass

    @abstractmethod
    async def execute_tool(
        self,
        tool_name: str,
        args: dict,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        caller_role: Optional[str] = None,
        caller_user_id: Optional[uuid.UUID] = None,
        **kwargs: Any,
    ) -> dict:
        """Executa l'eina indicada contra el disc dur dedicat de l'empresa."""
        pass

    @abstractmethod
    async def run_sovereign(
        self,
        pregunta: str,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        caller_role: Optional[str] = None,
        caller_user_id: Optional[uuid.UUID] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[str], Optional[dict], Optional[dict], List[dict]]:
        """Execució determinista directa sobre el disc sobirà com a suport o fallback."""
        pass


# Àlies de compatibilitat durant la transició a Copilot v4.0
BaseSubagent = SovereignDomainHandler
