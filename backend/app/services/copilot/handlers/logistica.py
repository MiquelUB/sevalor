"""Subagent de Magatzem, Logística i Proveïment (Lectura Exclusiva al Disc Sobirà de l'Empresa)."""

import re
import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.copilot.disk_cache import SovereignDomainHandler as BaseSubagent
from app.services.copilot.handlers._openai_schemas import SCHEMAS_LOGISTICA_ESTOC

_CLOSED_OT_ESTATS = frozenset({"TANCADA", "FINALITZADA", "FACTURADA", "CANCELADA", "ANULADA"})


def _avui_local() -> date:
    return datetime.now(ZoneInfo("Europe/Madrid")).date()


def _parse_iso_date(val: Any) -> Optional[date]:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    if not isinstance(val, str) or not val.strip():
        return None
    try:
        return date.fromisoformat(val.strip()[:10])
    except ValueError:
        return None


class SubagentLogisticaEstoc(BaseSubagent):
    id = "subagent_logistica_estoc"
    nom = "Subagent de Magatzem i Proveïment"
    descripcio = (
        "Especialista en inventari físic, disponibilitat d'articles, alertes de ruptura, moviments i replanificació de material."
    )
    allowed_roles = [
        "CAP_DE_MAGATZEM",
        "ENGINYER",
        "SECRETARIA",
        "BOSS",
        "OPERARI",
        "CAP_DE_COLLA",
        "ADMIN",
    ]
    tools_schema = SCHEMAS_LOGISTICA_ESTOC
    system_prompt = (
        "Ets l'assistent expert en Logística i Magatzem de SEVALOR. "
        "La teva funció és verificar l'estoc real de materials consumibles i equips al disc dur dedicat de l'empresa, "
        "alertar de ruptures d'inventari, auditar moviments i documents de proveïdors, i consultar "
        "l'estat i custòdia d'eines i maquinària. "
        "Respon sempre en català de forma concisa, professional i basant-te estrictament en les dades del disc."
    )

    def can_handle(self, query: str, rol: str) -> bool:
        q = query.lower()
        if any(
            ocr_k in q
            for ocr_k in [
                "ocr",
                "tiquet",
                "digitalitzar",
                "escanejar",
                "llegir ocr",
                "extreu",
                "extreure",
                "extracció",
                "extraccio",
                "línies",
                "linies",
            ]
        ):
            return False
        if any(f_k in q for f_k in ["vehicle", "furgoneta", "itv", "quota", "fitxatge", "hores"]):
            return False
        paraules_clau = [
            "estoc",
            "stock",
            "cable",
            "tub",
            "tubs",
            "panell",
            "inversor",
            "bateria",
            "electrovalvula",
            "material",
            "materials",
            "inventari",
            "magatzem",
            "proveïdor",
            "proveidor",
            "proveïdors",
            "proveidors",
            "cae",
            "pòlissa rc",
            "polissa rc",
            "devolució",
            "devolucio",
            "devolucions",
            "revisar",
            "subcontracta",
            "subcontractes",
            "replanificar",
            "replanifica",
            "reprogramar",
            "moviment",
            "moviments",
            "ruptura",
            "ruptures",
            "alerta estoc",
            "mancança",
            "albarà de proveïdor",
            "albara proveidor",
            "comanda de compra",
            "trepant",
            "trepants",
            "radial",
            "radials",
            "escombra",
            "escombres",
            "maquinària",
            "maquinaria",
            "escala",
            "escales",
            "martell",
            "serra",
            "calibració",
            "calibracio",
        ]
        if re.search(r"\beines?\b", q):
            return True
        return any(k in q for k in paraules_clau)

    @staticmethod
    def _is_article_record(item: Dict[str, Any]) -> bool:
        if item.get("tipus_registre") == "MOVIMENT_ESTOC" or item.get("tipus_moviment"):
            return False
        return bool(item.get("nom") or item.get("referencia_inventari") or item.get("referencia"))

    @staticmethod
    def _calc_article_stock(art: Dict[str, Any]) -> float:
        estocs = art.get("estocs")
        if isinstance(estocs, list) and estocs:
            total = 0.0
            for e in estocs:
                if isinstance(e, dict):
                    fis = float(e.get("quantitat_fisica") or 0.0)
                    res = float(e.get("quantitat_virtual_reservada") or 0.0)
                    total += fis - res
            return total
        if art.get("quantitat_fisica") is not None:
            fis = float(art.get("quantitat_fisica") or 0.0)
            res = float(art.get("quantitat_virtual_reservada") or 0.0)
            return fis - res
        if art.get("estoc_disponible") is not None:
            return float(art.get("estoc_disponible") or 0.0)
        return float(art.get("estoc_real") or 0.0)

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
        if tool_name == "get_real_stock":
            return await self.tool_get_real_stock(
                db,
                empresa_id,
                article_ref=args.get("article_ref", ""),
                ordenar_per=args.get("ordenar_per", "rellevancia"),
                limit=int(args.get("limit", 15)),
            )
        if tool_name == "get_eines_stock":
            return await self.tool_get_eines_stock(
                db,
                empresa_id,
                args.get("terme_cerca", ""),
                nomes_actives=bool(args.get("nomes_actives", False)),
            )
        if tool_name == "replanificar_ot":
            return await self.tool_replanificar_ot(
                db, empresa_id, args.get("codi_ot", ""), args.get("nova_data", "")
            )
        if tool_name == "check_allocation_safety":
            return await self.tool_check_allocation_safety(
                db, empresa_id, args.get("article_ref", ""), float(args.get("quantitat", 0.0))
            )
        if tool_name == "propose_purchase_order":
            return await self.tool_propose_purchase_order(
                db, empresa_id, args.get("article_ref", ""), float(args.get("quantitat", 0.0))
            )
        if tool_name == "get_stock_movements":
            return await self.tool_get_stock_movements(
                db,
                empresa_id,
                article_ref=args.get("article_ref") or args.get("material_id"),
                material_id=args.get("material_id"),
                limit=int(args.get("limit", 10)),
            )
        if tool_name == "get_low_stock_alerts":
            return await self.tool_get_low_stock_alerts(
                db,
                empresa_id,
                familia=args.get("familia"),
            )
        if tool_name == "get_supplier_docs":
            return await self.tool_get_supplier_docs(
                db,
                empresa_id,
                proveidor_nom=args.get("proveidor_nom"),
                tipus=args.get("tipus"),
                limit=int(args.get("limit", 5)),
                caller_role=caller_role,
            )
        if tool_name == "get_supplier_info":
            return await self.tool_get_supplier_info(
                db,
                empresa_id,
                proveidor_nom=args.get("proveidor_nom"),
                nomes_pendents_revisio=bool(args.get("nomes_pendents_revisio", False)),
                nomes_cae_caducat=bool(args.get("nomes_cae_caducat", False)),
                especialitat=args.get("especialitat"),
                limit=int(args.get("limit", 10)),
                caller_role=caller_role,
            )
        return {"error": f"Eina no suportada pel subagent de logistica: {tool_name}"}

    async def tool_get_real_stock(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        article_ref: str = "",
        ordenar_per: str = "rellevancia",
        limit: int = 15,
    ) -> dict:
        terme = (article_ref or "").strip().lower()
        orden_norm = (ordenar_per or "rellevancia").strip().lower()
        stopwords = {
            "material",
            "materials",
            "familia",
            "família",
            "article",
            "articles",
            "d",
            "de",
            "del",
            "dels",
            "la",
            "el",
            "els",
            "les",
            "per",
            "obra",
            "tenim",
            "disposem",
            "quants",
            "queden",
            "queda",
            "al",
            "als",
            "en",
            "i",
            "un",
            "una",
            "uns",
            "unes",
            "hi",
            "ha",
            "quin",
            "quina",
            "quins",
            "quines",
            "estoc",
            "stock",
            "magatzem",
            "inventari",
            "central",
            "unitat",
            "unitats",
            "mes",
            "més",
            "menys",
            "baix",
            "baixa",
            "baixes",
            "baixos",
            "minim",
            "mínim",
            "minimes",
            "mínimes",
            "poc",
            "poques",
            "pocs",
            "amb",
        }
        words = [w for w in terme.split() if w not in stopwords and len(w) > 1]

        sinonims_map = {
            "tub": ["tub", "canonada", "pe-100", "polietil"],
            "tubs": ["tub", "canonada", "pe-100", "polietil"],
            "canonada": ["tub", "canonada", "pe-100"],
            "canonades": ["tub", "canonada", "pe-100"],
            "tuberia": ["tub", "canonada"],
            "valvula": ["valv", "bermad", "vàlvul"],
            "vàlvula": ["valv", "bermad", "vàlvul"],
            "valvules": ["valv", "bermad", "vàlvul"],
            "vàlvules": ["valv", "bermad", "vàlvul"],
            "electrovalvula": ["valv", "bermad", "electrovàlvul", "electrovalvul"],
            "electrovàlvula": ["valv", "bermad", "electrovàlvul", "electrovalvul"],
            "filtre": ["filtr", "anell"],
            "filtres": ["filtr", "anell"],
            "bomba": ["bomb", "submergibl"],
            "bombes": ["bomb", "submergibl"],
            "aspersor": ["aspers", "sectorial"],
            "aspersors": ["aspers", "sectorial"],
            "cable": ["cabl"],
            "cables": ["cabl"],
        }

        search_tokens = set(words)
        for w in words:
            if w in sinonims_map:
                search_tokens.update(sinonims_map[w])

        raw_records = await self.read_sovereign_category(db, empresa_id, "magatzem_articles")
        tots_articles = [r for r in raw_records if self._is_article_record(r)]

        articles: List[Dict[str, Any]] = []
        if search_tokens:
            for art in tots_articles:
                ref_val = str(art.get("referencia_inventari") or art.get("referencia") or "").lower()
                nom_val = str(art.get("nom") or "").lower()
                fam_val = str(art.get("familia") or "").lower()
                blob = f"{ref_val} {nom_val} {fam_val}"
                if any(tok in blob for tok in search_tokens):
                    articles.append(art)

        es_consulta_generica = (
            not words
            or orden_norm in ("menor_estoc", "major_estoc")
            or any(g in terme for g in ("tots", "general", "global", "inventari", "magatzem"))
        )
        if not articles and es_consulta_generica:
            articles = [a for a in tots_articles if a.get("actiu", True)]

        if not articles:
            families_disponibles = sorted(
                {str(a.get("familia")) for a in tots_articles if a.get("familia")}
            )
            fam_str = ", ".join(families_disponibles) if families_disponibles else "Cap família registrada"
            return {
                "trobat": False,
                "article_cercat": article_ref,
                "total_disponible": 0.0,
                "articles": [],
                "missatge": (
                    f"No s'ha trobat cap article coincident amb '{article_ref}' al disc dur de l'empresa. "
                    f"Famílies disponibles a l'inventari: {fam_str}."
                ),
            }

        articles_data: List[Dict[str, Any]] = []
        for art in articles:
            stock_val = self._calc_article_stock(art)
            articles_data.append(
                {
                    "id": str(art.get("id")),
                    "referencia": art.get("referencia_inventari") or art.get("referencia"),
                    "nom": art.get("nom"),
                    "estoc_disponible": stock_val,
                    "unitat_mesura": art.get("unitat_mesura") or "UNITAT",
                    "estoc_minim": float(art.get("estoc_minim") or 0.0),
                    "estoc_optim": float(art.get("estoc_optim") or 0.0),
                    "familia": art.get("familia"),
                }
            )

        if orden_norm == "menor_estoc":
            articles_data.sort(key=lambda x: (float(x["estoc_disponible"]), str(x.get("nom") or "")))
        elif orden_norm == "major_estoc":
            articles_data.sort(key=lambda x: (-float(x["estoc_disponible"]), str(x.get("nom") or "")))

        limit_eff = max(1, min(int(limit or 15), 50))
        articles_data = articles_data[:limit_eff]
        total_disponible_global = sum(float(a["estoc_disponible"]) for a in articles_data)

        return {
            "trobat": True,
            "article_cercat": article_ref,
            "ordenat_per": orden_norm,
            "total": len(articles_data),
            "total_disponible": total_disponible_global,
            "articles": articles_data,
        }

    async def tool_replanificar_ot(
        self, db: AsyncSession, empresa_id: uuid.UUID, codi_ot: str, nova_data: str
    ) -> dict:
        ots = await self.read_sovereign_category(db, empresa_id, "ots_actives")
        ot = next(
            (o for o in ots if str(o.get("codi", "")).upper() == codi_ot.strip().upper()),
            None,
        )
        if not ot:
            return {"trobat": False, "missatge": f"No s'ha trobat l'ordre de treball {codi_ot}."}

        return {
            "trobat": True,
            "requires_confirmation": True,
            "action": "confirm_replanificar_ot",
            "payload": {
                "ot_id": str(ot.get("id")),
                "codi_ot": codi_ot,
                "nova_data": nova_data,
                "titol": ot.get("titol"),
            },
            "missatge": (
                f"He preparat la proposta per moure l'ordre {codi_ot} ({ot.get('titol')}) al dia {nova_data}. "
                "Necessito la teva confirmació per executar l'acció."
            ),
        }

    async def tool_check_allocation_safety(
        self, db: AsyncSession, empresa_id: uuid.UUID, article_ref: str, quantitat: float
    ) -> dict:
        st = await self.tool_get_real_stock(db, empresa_id, article_ref)
        if not st.get("trobat") or not st.get("articles"):
            return {
                "segur": False,
                "missatge": f"No s'ha trobat l'article '{article_ref}' per comprovar disponibilitat.",
            }

        art_item = st["articles"][0]
        disponible = art_item["estoc_disponible"]
        minim = art_item["estoc_minim"]
        resultat_post_consum = disponible - quantitat
        es_segur = resultat_post_consum >= minim

        return {
            "trobat": True,
            "segur": es_segur,
            "article": art_item["nom"],
            "disponible_actual": disponible,
            "sollicitat": quantitat,
            "estoc_resultant": resultat_post_consum,
            "estoc_minim": minim,
            "missatge": (
                f"L'assignació és segura (saldo restant: {resultat_post_consum:.1f} >= mínim: {minim:.1f})."
                if es_segur
                else f"Alerta de trencament d'estoc: el consum deixarà {resultat_post_consum:.1f} unitats (mínim exigit: {minim:.1f})."
            ),
        }

    async def tool_propose_purchase_order(
        self, db: AsyncSession, empresa_id: uuid.UUID, article_ref: str, quantitat: float
    ) -> dict:
        st = await self.tool_get_real_stock(db, empresa_id, article_ref)
        if not st.get("trobat") or not st.get("articles"):
            return {
                "proposta_creada": False,
                "missatge": f"No es pot proposar comanda: article '{article_ref}' inexistent.",
            }

        art_data = st["articles"][0]
        proveidors = await self.read_sovereign_category(db, empresa_id, "proveidors")
        prov = next((p for p in proveidors if p.get("actiu", True)), None)
        prov_nom = str(prov.get("rao_social")) if prov and prov.get("rao_social") else "Proveïdor General"

        return {
            "proposta_creada": True,
            "article": art_data["nom"],
            "quantitat_suggerida": quantitat,
            "proveidor_habitual": prov_nom,
            "missatge": (
                f"Proposta de comanda de compra preparada: {quantitat} unitats de '{art_data['nom']}' a {prov_nom}."
            ),
        }

    async def tool_get_stock_movements(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        article_ref: Optional[str] = None,
        material_id: Optional[str] = None,
        limit: int = 10,
    ) -> dict:
        raw_mag = await self.read_sovereign_category(db, empresa_id, "magatzem_articles")
        picking_docs = await self.read_sovereign_category(db, empresa_id, "picking")

        arts_by_id = {
            str(r.get("id")): r
            for r in raw_mag
            if self._is_article_record(r) and r.get("id")
        }

        candidats: List[Dict[str, Any]] = []
        for r in raw_mag:
            if r.get("tipus_registre") == "MOVIMENT_ESTOC" or r.get("tipus_moviment"):
                art = arts_by_id.get(str(r.get("article_id")), {})
                candidats.append(
                    {
                        "id": str(r.get("id")),
                        "article_id": str(r.get("article_id") or ""),
                        "article_nom": r.get("article_nom") or art.get("nom") or "Article",
                        "referencia": r.get("referencia") or art.get("referencia_inventari") or art.get("referencia"),
                        "tipus_moviment": r.get("tipus_moviment") or "MOVIMENT",
                        "quantitat": float(r.get("quantitat") or 0.0),
                        "referencia_document": r.get("referencia_document"),
                        "notes": r.get("notes"),
                        "data": r.get("created_at") or r.get("data"),
                    }
                )
            elif isinstance(r.get("moviments"), list):
                for m in r["moviments"]:
                    if isinstance(m, dict):
                        candidats.append(
                            {
                                "id": str(m.get("id") or r.get("id")),
                                "article_id": str(r.get("id") or ""),
                                "article_nom": r.get("nom"),
                                "referencia": r.get("referencia_inventari") or r.get("referencia"),
                                "tipus_moviment": m.get("tipus_moviment") or "MOVIMENT",
                                "quantitat": float(m.get("quantitat") or 0.0),
                                "referencia_document": m.get("referencia_document"),
                                "notes": m.get("notes"),
                                "data": m.get("created_at") or m.get("data"),
                            }
                        )

        for p in picking_docs:
            art = arts_by_id.get(str(p.get("article_id")), {})
            candidats.append(
                {
                    "id": str(p.get("id")),
                    "article_id": str(p.get("article_id") or ""),
                    "article_nom": p.get("article_nom") or art.get("nom") or "Material Picking",
                    "referencia": p.get("referencia") or art.get("referencia_inventari"),
                    "tipus_moviment": p.get("tipus_moviment") or "SORTIDA_PICKING",
                    "quantitat": float(p.get("quantitat_retirada") or p.get("quantitat_solicitada") or p.get("quantitat") or 0.0),
                    "referencia_document": p.get("ordre_treball_codi") or p.get("referencia_document"),
                    "notes": p.get("notes"),
                    "data": p.get("created_at") or p.get("data"),
                }
            )

        mat_filter = (article_ref or material_id or "").strip().lower()
        filtrats: List[Dict[str, Any]] = []
        for m in candidats:
            if mat_filter:
                blob = f"{m.get('article_id', '')} {m.get('article_nom', '')} {m.get('referencia', '')}".lower()
                if mat_filter not in blob:
                    continue
            filtrats.append(
                {
                    "id": m["id"],
                    "article_nom": m["article_nom"],
                    "referencia": m["referencia"],
                    "tipus_moviment": m["tipus_moviment"],
                    "quantitat": m["quantitat"],
                    "referencia_document": m["referencia_document"],
                    "notes": m["notes"],
                    "data": m["data"],
                }
            )
            if len(filtrats) >= limit:
                break

        return {
            "trobat": len(filtrats) > 0,
            "total": len(filtrats),
            "moviments": filtrats,
            "missatge": (
                f"S'han trobat {len(filtrats)} moviments recents d'estoc."
                if filtrats
                else "No s'ha trobat cap moviment d'estoc registrat."
            ),
        }

    async def tool_get_low_stock_alerts(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        familia: Optional[str] = None,
    ) -> dict:
        raw_mag = await self.read_sovereign_category(db, empresa_id, "magatzem_articles")
        articles = [r for r in raw_mag if self._is_article_record(r) and r.get("actiu", True)]
        fam_filter = (familia or "").strip().lower()

        alertes: List[Dict[str, Any]] = []
        for art in articles:
            art_fam = str(art.get("familia") or "")
            if fam_filter and fam_filter not in art_fam.lower():
                continue
            stock_val = self._calc_article_stock(art)
            minim = float(art.get("estoc_minim") or 0.0)
            if stock_val <= minim:
                alertes.append(
                    {
                        "article_id": str(art.get("id")),
                        "referencia": art.get("referencia_inventari") or art.get("referencia"),
                        "nom": art.get("nom"),
                        "familia": art.get("familia"),
                        "estoc_disponible": stock_val,
                        "estoc_minim": minim,
                        "estoc_optim": float(art.get("estoc_optim") or 0.0),
                        "deficit": max(0.0, minim - stock_val),
                        "unitat_mesura": art.get("unitat_mesura") or "UNITAT",
                    }
                )

        return {
            "trobat": len(alertes) > 0,
            "total_alertes": len(alertes),
            "alertes": alertes,
            "missatge": (
                f"S'han detectat {len(alertes)} articles amb risc de ruptura d'estoc (saldo <= mínim)."
                if alertes
                else "Tots els articles tenen nivells d'estoc suficients per sobre del mínim."
            ),
        }

    async def tool_get_supplier_docs(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        proveidor_nom: Optional[str] = None,
        tipus: Optional[str] = None,
        limit: int = 5,
        caller_role: Optional[str] = None,
    ) -> dict:
        docs: List[Dict[str, Any]] = []
        tipus_filtre = (tipus or "").strip().lower()
        prov_filter = (proveidor_nom or "").strip().lower()
        rol_up = (caller_role or "").upper()
        can_see_finances = rol_up in ("BOSS", "ADMIN", "SECRETARIA", "COMPTABILITAT")

        proveidors_raw = await self.read_sovereign_category(db, empresa_id, "proveidors")
        proveidors = [
            p for p in proveidors_raw
            if isinstance(p, dict) and not str(p.get("id") or "").startswith("bec_pend_")
        ]
        prov_map = {str(p.get("id")): str(p.get("rao_social") or "") for p in proveidors if p.get("id")}

        if tipus_filtre in ("", "albara", "albarans", "albarà"):
            albarans = await self.read_sovereign_category(db, empresa_id, "albarans")
            for alb in albarans:
                p_nom = (
                    prov_map.get(str(alb.get("proveidor_id")))
                    or str(alb.get("proveidor_nom") or alb.get("proveidor") or "Proveïdor")
                )
                if prov_filter and prov_filter not in p_nom.lower():
                    continue
                item_doc: Dict[str, Any] = {
                    "id": str(alb.get("id")),
                    "tipus": "ALBARA",
                    "numero": alb.get("numero_albara") or alb.get("numero"),
                    "proveidor": p_nom,
                    "data": alb.get("data_albara") or alb.get("data"),
                    "estat": alb.get("estat"),
                }
                if can_see_finances and alb.get("import_total") is not None:
                    item_doc["import_total"] = float(alb.get("import_total") or 0.0)
                docs.append(item_doc)
                if len(docs) >= limit:
                    break

        if tipus_filtre in ("", "factura", "factures") and can_see_finances:
            factures_prov = await self.read_sovereign_category(db, empresa_id, "factures_proveidors")
            for fac in factures_prov:
                p_nom = (
                    prov_map.get(str(fac.get("proveidor_id")))
                    or str(fac.get("proveidor_nom") or fac.get("proveidor") or "Proveïdor")
                )
                if prov_filter and prov_filter not in p_nom.lower():
                    continue
                docs.append(
                    {
                        "id": str(fac.get("id")),
                        "tipus": "FACTURA",
                        "numero": fac.get("numero_factura") or fac.get("numero"),
                        "proveidor": p_nom,
                        "data": fac.get("data_factura") or fac.get("data"),
                        "data_venciment": fac.get("data_venciment"),
                        "estat": fac.get("estat"),
                        "estat_pagament": fac.get("estat_pagament"),
                        "pagada": bool(fac.get("pagada", False)),
                        "total": float(fac.get("total") or 0.0),
                    }
                )
                if len(docs) >= limit * 2:
                    break

        if tipus_filtre in ("", "devolucio", "devolucions", "devolució"):
            for p in proveidors:
                p_nom = str(p.get("rao_social") or "Proveïdor")
                if prov_filter and prov_filter not in p_nom.lower():
                    continue
                for dev in p.get("devolucions") or []:
                    if not isinstance(dev, dict):
                        continue
                    dev_item: Dict[str, Any] = {
                        "id": str(dev.get("id") or ""),
                        "tipus": "DEVOLUCIO",
                        "numero": dev.get("numero_devolucio"),
                        "proveidor": p_nom,
                        "data": dev.get("data_devolucio"),
                        "descripcio": dev.get("descripcio"),
                        "quantitat": dev.get("quantitat"),
                        "motiu": dev.get("motiu"),
                        "estat": dev.get("estat"),
                        "numero_abonament": dev.get("numero_abonament"),
                    }
                    if can_see_finances:
                        dev_item["import_eur"] = float(dev.get("import_eur") or 0.0)
                    docs.append(dev_item)
                    if len(docs) >= limit * 3:
                        break

        return {
            "trobat": len(docs) > 0,
            "total_documents": len(docs),
            "documents": docs,
            "missatge": (
                f"S'han trobat {len(docs)} documents de proveïdor."
                if docs
                else "No s'ha trobat cap document de proveïdor amb els criteris indicats."
            ),
        }

    async def tool_get_supplier_info(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        proveidor_nom: Optional[str] = None,
        nomes_pendents_revisio: bool = False,
        nomes_cae_caducat: bool = False,
        especialitat: Optional[str] = None,
        limit: int = 10,
        caller_role: Optional[str] = None,
    ) -> dict:
        """Consulta la fitxa 360 sobirana dels proveïdors (respectant la barrera econòmica per rol)."""
        rol_up = (caller_role or "").upper()
        can_see_finances = rol_up in ("BOSS", "ADMIN", "SECRETARIA", "COMPTABILITAT")
        terme = (proveidor_nom or "").strip().lower()
        esp_filter = (especialitat or "").strip().upper()

        raw_provs = await self.read_sovereign_category(db, empresa_id, "proveidors")
        proveidors: List[Dict[str, Any]] = []
        for p in raw_provs:
            if not isinstance(p, dict):
                continue
            if str(p.get("id") or "").startswith("bec_pend_"):
                continue
            if nomes_pendents_revisio and not bool(p.get("pendent_revisio")):
                continue
            if nomes_cae_caducat and str(p.get("estat_cae") or "").upper() not in (
                "CADUCAT",
                "CRITIC",
                "URGENT",
            ):
                continue
            if esp_filter and str(p.get("especialitat") or "").upper() != esp_filter:
                continue
            if terme:
                haystack = " ".join(
                    str(p.get(k) or "")
                    for k in ("codi", "rao_social", "nom_comercial", "nif", "poblacio", "persona_contacte")
                ).lower()
                if terme not in haystack:
                    continue

            ult_alb = p.get("ultim_albara")
            if isinstance(ult_alb, dict) and not can_see_finances:
                ult_alb = {k: v for k, v in ult_alb.items() if k != "import_total"}

            comentaris_raw = p.get("comentaris") or []
            comentaris = [
                c
                for c in comentaris_raw
                if isinstance(c, dict)
                and (can_see_finances or str(c.get("tipus") or "").upper() != "COMPTABILITAT")
            ][:10]

            devolucions_raw = p.get("devolucions") or []
            devolucions = []
            for d in devolucions_raw[:10]:
                if not isinstance(d, dict):
                    continue
                d_copy = dict(d)
                if not can_see_finances:
                    d_copy.pop("import_eur", None)
                devolucions.append(d_copy)

            item: Dict[str, Any] = {
                "id": p.get("id"),
                "codi": p.get("codi"),
                "rao_social": p.get("rao_social"),
                "nom_comercial": p.get("nom_comercial"),
                "nif": p.get("nif"),
                "especialitat": p.get("especialitat"),
                "telefon": p.get("telefon"),
                "telefon_secundari": p.get("telefon_secundari"),
                "email": p.get("email"),
                "web": p.get("web"),
                "persona_contacte": p.get("persona_contacte"),
                "adreca_fiscal": p.get("adreca_fiscal"),
                "codi_postal": p.get("codi_postal"),
                "poblacio": p.get("poblacio"),
                "provincia": p.get("provincia"),
                "pendent_revisio": bool(p.get("pendent_revisio")),
                "origen_alta": p.get("origen_alta"),
                "camps_incomplets": p.get("camps_incomplets") or [],
                "estat_cae": p.get("estat_cae") or "SENSE_DOCUMENTS",
                "dies_restants_cae": p.get("dies_restants_cae"),
                "documents_cae": p.get("documents_cae") or [],
                "ultim_albara": ult_alb,
                "num_albarans": len(p.get("albarans") or []),
                "devolucions": devolucions,
                "notes": p.get("notes"),
                "comentaris": comentaris,
                "actiu": bool(p.get("actiu", True)),
            }

            if can_see_finances:
                item["condicions_pagament"] = p.get("condicions_pagament")
                item["dies_pagament"] = p.get("dies_pagament")
                item["descompte_general_percent"] = p.get("descompte_general_percent")
                item["percentatge_retencio_garantia"] = p.get("percentatge_retencio_garantia")
                item["iban_ofuscat"] = p.get("iban_ofuscat")
                resum_ec = p.get("resum_economic")
                if isinstance(resum_ec, dict):
                    item["resum_economic"] = {
                        "gasto_mensual_eur": resum_ec.get("gasto_mensual_eur", 0.0),
                        "gasto_anual_eur": resum_ec.get("gasto_anual_eur", 0.0),
                        "gasto_total_eur": resum_ec.get("gasto_total_eur", 0.0),
                        "pendent_pagament_eur": resum_ec.get("pendent_pagament_eur", 0.0),
                        "albarans_pendents_facturar_eur": resum_ec.get(
                            "albarans_pendents_facturar_eur", 0.0
                        ),
                        "total_devolucions_eur": resum_ec.get("total_devolucions_eur", 0.0),
                        "devolucions_pendents_eur": resum_ec.get("devolucions_pendents_eur", 0.0),
                        "num_factures": resum_ec.get("num_factures", 0),
                    }

            proveidors.append(item)
            if len(proveidors) >= limit:
                break

        pendents_revisio_count = sum(1 for x in proveidors if x.get("pendent_revisio"))
        cae_alerta_count = sum(
            1 for x in proveidors if str(x.get("estat_cae") or "") in ("CADUCAT", "CRITIC", "URGENT")
        )
        missatge = (
            f"S'han trobat {len(proveidors)} proveïdor(s) al disc sobirà"
            f" ({pendents_revisio_count} pendent(s) de revisar, {cae_alerta_count} amb alerta CAE)."
            if proveidors
            else "No s'ha trobat cap proveïdor amb els criteris indicats."
        )
        return {
            "trobat": len(proveidors) > 0,
            "total_proveidors": len(proveidors),
            "pendents_revisio": pendents_revisio_count,
            "alertes_cae": cae_alerta_count,
            "proveidors": proveidors,
            "missatge": missatge,
        }

    async def tool_get_eines_stock(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        terme_cerca: Optional[str] = None,
        nomes_actives: bool = False,
    ) -> dict:
        eines_raw = await self.read_sovereign_category(db, empresa_id, "magatzem_eines")
        operaris_raw = await self.read_sovereign_category(db, empresa_id, "operaris")
        ots_raw = await self.read_sovereign_category(db, empresa_id, "ots_actives")
        avui = _avui_local()
        avui_fmt = avui.strftime("%d/%m/%Y")

        op_map = {
            str(u.get("id")): f"{u.get('nom') or ''} {u.get('cognoms') or ''}".strip()
            for u in operaris_raw
            if u.get("id")
        }
        ot_by_id: Dict[str, Dict[str, Any]] = {}
        ots_actives_avui = 0
        for o in ots_raw:
            oid = str(o.get("id") or "")
            o_estat = str(o.get("estat") or "").strip().upper()
            if o_estat in _CLOSED_OT_ESTATS:
                continue
            d_plan = _parse_iso_date(o.get("data_planificacio"))
            if oid:
                ot_by_id[oid] = o
            if d_plan == avui or o_estat == "EN_CURS":
                ots_actives_avui += 1

        stopwords_actives = {"eina", "eines", "activa", "actives", "actiu", "actius", "en", "curs", "avui", "ara"}
        raw_tokens = [
            tok
            for tok in re.split(r"[\s,;:.!?]+", (terme_cerca or "").strip().lower())
            if tok and tok not in stopwords_actives
        ]
        filtre = " ".join(raw_tokens).strip()

        llista: List[Dict[str, Any]] = []
        for e in eines_raw:
            blob = f"{e.get('nom', '')} {e.get('model', '')} {e.get('numero_serie', '')}".lower()
            if filtre and filtre not in blob and not all(t in blob for t in raw_tokens):
                continue
            custodi = (
                op_map.get(str(e.get("custodiat_per_operari_id")))
                or str(e.get("custodi") or e.get("custodiat_per") or "").strip()
                or "Cap (Disponible a nau)"
            )
            ubicacio = str(e.get("ubicacio") or e.get("magatzem_nom") or "Nau Central Base")
            es_furgoneta = bool(e.get("es_furgoneta") or e.get("magatzem_tipus") == "FURGONETA")

            ot_id = str(e.get("ordre_treball_id") or "")
            ot_link = ot_by_id.get(ot_id) if ot_id else None
            ot_data = _parse_iso_date(ot_link.get("data_planificacio")) if ot_link else None
            ot_estat = str(ot_link.get("estat") or "").upper() if ot_link else None
            e_estat = str(e.get("estat") or "DISPONIBLE").strip().upper()

            # Una eina és activa en curs avui si està vinculada a una OT d'avui (o EN_CURS)
            # o si el seu estat és EN_US/EN_CURS sense pertànyer a una OT d'un altre dia passat
            activa_avui = bool(
                (ot_link is not None and (ot_data == avui or ot_estat == "EN_CURS"))
                or (ot_link is None and e_estat in ("EN_US", "EN_CURS"))
            )
            if nomes_actives and not activa_avui:
                continue

            item_eina: Dict[str, Any] = {
                "id": str(e.get("id")),
                "nom": e.get("nom"),
                "model": e.get("model"),
                "numero_serie": e.get("numero_serie"),
                "estat": e.get("estat"),
                "activa_avui": activa_avui,
                "ubicacio": ubicacio,
                "es_furgoneta": es_furgoneta,
                "custodi": custodi,
                "propera_calibracio": e.get("data_propera_calibracio"),
            }
            if ot_link is not None:
                item_eina["ordre_treball_codi"] = ot_link.get("codi")
                item_eina["ordre_treball_data"] = str(ot_data) if ot_data else None
                item_eina["ordre_treball_estat"] = ot_estat
            llista.append(item_eina)

        if nomes_actives:
            resum = (
                f"Avui ({avui_fmt}) hi ha {len(llista)} eines actives en curs."
                if llista
                else (
                    f"Avui ({avui_fmt}) no hi ha cap eina activa en curs "
                    f"(ordres de treball actives avui: {ots_actives_avui}; "
                    f"eines registrades a l'inventari: {len(eines_raw)})."
                )
            )
        else:
            resum = (
                f"S'han trobat {len(llista)} eines/equips registrats."
                if llista
                else "No s'ha trobat cap eina o maquinària registrada amb aquest criteri."
            )

        return {
            "trobat": len(llista) > 0,
            "data_avui": str(avui),
            "filtre_nomes_actives_avui": nomes_actives,
            "ordres_actives_avui": ots_actives_avui,
            "total_inventari": len(eines_raw),
            "total": len(llista),
            "total_trobades": len(llista),
            "eines": llista,
            "resum": resum,
            "missatge": resum,
        }

    async def run_sovereign(
        self,
        pregunta: str,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        caller_role: Optional[str] = None,
        caller_user_id: Optional[uuid.UUID] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[str], Optional[dict], Optional[dict], List[dict]]:
        pregunta_lower = pregunta.lower()
        enllacos: List[dict] = [{"titol": "Inventari de Magatzem", "url": "/gestio/magatzem"}]

        if any(
            w in pregunta_lower
            for w in [
                "més baixes unitats",
                "mes baixes unitats",
                "menys unitats",
                "menor estoc",
                "estoc més baix",
                "estoc mes baix",
                "menys estoc",
                "més escàs",
                "mes escas",
                "més baix d'estoc",
                "mes baix d'estoc",
            ]
        ):
            tool_name = "get_real_stock"
            tool_args: dict[str, Any] = {
                "article_ref": "",
                "ordenar_per": "menor_estoc",
                "limit": 10,
            }
            tool_res = await self.tool_get_real_stock(
                db, empresa_id, article_ref="", ordenar_per="menor_estoc", limit=10
            )
            if tool_res.get("trobat") and tool_res.get("articles"):
                detalls = ", ".join(
                    [
                        f"{a['nom']} ({int(a['estoc_disponible']) if float(a['estoc_disponible']).is_integer() else a['estoc_disponible']} {a['unitat_mesura']})"
                        for a in tool_res["articles"][:5]
                    ]
                )
                primer = tool_res["articles"][0]
                p_est = (
                    int(primer["estoc_disponible"])
                    if float(primer["estoc_disponible"]).is_integer()
                    else primer["estoc_disponible"]
                )
                resposta = (
                    f"El material amb menys unitats al magatzem és {primer['nom']} "
                    f"({p_est} {primer['unitat_mesura']}). "
                    f"Rànquing d'articles amb estoc més baix: {detalls}."
                )
            else:
                resposta = "No hi ha cap article registrat al magatzem del disc dur de l'empresa."
            return resposta, tool_name, tool_args, tool_res, enllacos

        if any(
            w in pregunta_lower
            for w in ["ruptura", "ruptures", "alerta estoc", "falta estoc", "baix estoc", "sota minim", "sota mínim"]
        ):
            tool_name = "get_low_stock_alerts"
            tool_args = {"familia": None}
            tool_res = await self.tool_get_low_stock_alerts(db, empresa_id)
            if tool_res.get("trobat"):
                detalls = ", ".join(
                    [f"{a['nom']} (disponible: {a['estoc_disponible']}, mínim: {a['estoc_minim']})" for a in tool_res["alertes"][:5]]
                )
                resposta = f"Alerta de magatzem: {tool_res['total_alertes']} articles tenen estoc crític. Principals: {detalls}."
            else:
                resposta = "Tots els materials es troben per sobre del nivell d'estoc mínim de seguretat."
            return resposta, tool_name, tool_args, tool_res, enllacos

        if any(
            w in pregunta_lower
            for w in ["moviment", "moviments", "entrades i sortides", "entrades de material", "sortides de material"]
        ):
            tool_name = "get_stock_movements"
            tool_args = {"article_ref": None, "limit": 10}
            tool_res = await self.tool_get_stock_movements(db, empresa_id, limit=10)
            if tool_res.get("trobat"):
                detalls = ", ".join(
                    [f"{m['article_nom']} ({m['tipus_moviment']} {m['quantitat']})" for m in tool_res["moviments"][:4]]
                )
                resposta = f"Últims moviments d'estoc registrats: {detalls}."
            else:
                resposta = "No hi ha constància de moviments recents d'estoc al magatzem."
            return resposta, tool_name, tool_args, tool_res, enllacos

        if any(
            w in pregunta_lower
            for w in ["albarà de proveïdor", "albara de proveidor", "albarans de compra", "albarans de proveïdor", "documents de proveïdor"]
        ):
            tool_name = "get_supplier_docs"
            tool_args = {"proveidor_nom": None, "tipus": "albara", "limit": 5}
            tool_res = await self.tool_get_supplier_docs(
                db, empresa_id, tipus="albara", limit=5, caller_role=caller_role
            )
            return tool_res.get("missatge", "Consulta de documents de proveïdor completada."), tool_name, tool_args, tool_res, enllacos

        if any(w in pregunta_lower for w in ["replanificar", "replanifica", "moure al dia", "passar al dia"]):
            ot_match = re.search(r"\bOT[-\d\w]+\b", pregunta, re.IGNORECASE)
            data_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", pregunta)
            if ot_match and data_match:
                codi_ot = ot_match.group(0).upper()
                nova_data = data_match.group(0)
                t_args = {"codi_ot": codi_ot, "nova_data": nova_data}
                t_res = await self.tool_replanificar_ot(db, empresa_id, codi_ot, nova_data)
                return t_res.get("missatge", ""), "replanificar_ot", t_args, t_res, enllacos

        paraules_eines = [
            "trepant",
            "trepants",
            "radial",
            "radials",
            "escombra",
            "escombres",
            "maquinària",
            "maquinaria",
            "escala",
            "escales",
            "serra",
            "martell",
            "calibració",
            "calibracio",
            "qui té",
        ]
        if re.search(r"\beines?\b", pregunta_lower) or any(w in pregunta_lower for w in paraules_eines):
            tool_name = "get_eines_stock"
            terme_eina = ""
            for pe in ["trepant", "radial", "escombra", "escala", "serra", "martell"]:
                if pe in pregunta_lower:
                    terme_eina = pe
                    break
            nomes_act = any(
                k in pregunta_lower for k in ["actives", "activa", "en curs", "en ús", "en us", "avui"]
            )
            tool_args = {"terme_cerca": terme_eina or None, "nomes_actives": nomes_act}
            tool_res = await self.tool_get_eines_stock(
                db, empresa_id, terme_eina or None, nomes_actives=nomes_act
            )
            total = tool_res["total_trobades"]
            if nomes_act and total == 0:
                resposta = str(tool_res.get("resum") or "Avui no hi ha cap eina activa en curs.")
            elif total > 0:
                detalls = "; ".join(
                    [
                        f"{e['nom']} ({e['estat']}, Ubicació: {e['ubicacio']}, Custodi: {e['custodi']})"
                        for e in tool_res["eines"][:5]
                    ]
                )
                resposta = f"S'han trobat {total} eines/equips registrats. Detall: {detalls}."
            else:
                resposta = f"No s'ha trobat cap eina o equip registrat per a '{terme_eina or 'la cerca'}'."
            return resposta, tool_name, tool_args, tool_res, enllacos

        raw_mag = await self.read_sovereign_category(db, empresa_id, "magatzem_articles")
        articles_disc = [r for r in raw_mag if self._is_article_record(r)]

        target_ref = ""
        best_match_len = 0
        for art in articles_disc:
            nom_l = str(art.get("nom") or "").lower()
            ref_l = str(art.get("referencia_inventari") or art.get("referencia") or "").lower()
            if nom_l and nom_l in pregunta_lower and len(nom_l) > best_match_len:
                target_ref = str(art.get("nom"))
                best_match_len = len(nom_l)
            elif ref_l and ref_l in pregunta_lower and len(ref_l) > best_match_len:
                target_ref = str(art.get("referencia_inventari") or art.get("referencia"))
                best_match_len = len(ref_l)

        if not target_ref:
            stopwords = {
                "tenim",
                "suficient",
                "per",
                "l'obra",
                "obra",
                "quant",
                "quants",
                "queden",
                "disposem",
                "de",
                "d'",
                "ens",
                "queda",
                "el",
                "la",
                "els",
                "les",
            }
            cleaned = " ".join([w for w in pregunta_lower.split() if w not in stopwords and len(w) > 1])
            target_ref = cleaned or pregunta_lower

        tool_name = "get_real_stock"
        tool_args = {"article_ref": target_ref}
        tool_res = await self.tool_get_real_stock(db, empresa_id, target_ref)

        if tool_res.get("trobat"):
            tot = tool_res["total_disponible"]
            tot_str = f"{int(tot)}" if float(tot).is_integer() else f"{tot:.1f}"
            detalls = ", ".join(
                [
                    f"{a['nom']} ({int(a['estoc_disponible']) if float(a['estoc_disponible']).is_integer() else a['estoc_disponible']} {a['unitat_mesura']})"
                    for a in tool_res["articles"]
                ]
            )
            resposta = (
                f"Segons la consulta en temps real d'inventari al disc de l'empresa, "
                f"disposem de {tot_str} unitats disponibles en total. Detall d'estoc: {detalls}."
            )
        else:
            resposta = f"No s'ha trobat cap registre d'estoc per a '{target_ref}' al disc dur de l'empresa."

        return resposta, tool_name, tool_args, tool_res, enllacos
