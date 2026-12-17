"""Subagent Auditor Financer, Post-Obra i Protecció de Marge (BOSS Only — Disc Sobirà de l'Empresa)."""

import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.copilot.disk_cache import SovereignDomainHandler as BaseSubagent
from app.services.copilot.handlers._openai_schemas import SCHEMAS_AUDITORIA_MARGE


def _extract_month(val: Any) -> Optional[int]:
    if not isinstance(val, str) or not val.strip():
        return None
    try:
        return datetime.fromisoformat(val.strip().replace("Z", "+00:00")).month
    except ValueError:
        m = re.match(r"^\d{4}-(\d{2})-\d{2}", val.strip())
        return int(m.group(1)) if m else None


class SubagentAuditoriaMarge(BaseSubagent):
    id = "subagent_auditoria_marge"
    nom = "Subagent Auditor Financer i de Rendibilitat"
    descripcio = (
        "Especialista en conciliació econòmica post-obra, diners pendents de facturar i fuites de marge."
    )
    allowed_roles = ["BOSS", "ADMIN"]  # VETO estricte a ENGINYER, SECRETARIA i OPERARI (RF-20.1)
    tools_schema = SCHEMAS_AUDITORIA_MARGE
    system_prompt = (
        "Ets l'auditor financer sobirà de Direcció de SEVALOR (Rol: BOSS). "
        "Analitza desviacions entre costos d'execució i facturació al disc dur de l'empresa, "
        "calcula imports pendents de facturar i protegeix el marge comercial sense cap dada simulada."
    )

    def can_handle(self, query: str, rol: str) -> bool:
        if rol not in ("BOSS", "ADMIN"):
            return False
        q = query.lower()
        paraules_clau = [
            "unbilled",
            "no facturat",
            "falta facturar",
            "factura",
            "factures",
            "prefactura",
            "pendent de cobrar",
            "pendents de cobrar",
            "impagada",
            "impagades",
            "marge",
            "rendibilitat",
            "desviació",
            "desviacio",
            "reconciliació",
            "reconciliacio",
            "post-obra",
            "leak",
            "merma",
            "cost real",
            "diners",
            "facturacio",
            "facturació",
            "gasto",
            "despesa",
            "compres",
            "proveïdor",
            "proveidor",
            "proveïdors",
            "proveidors",
            "abonament",
            "devolució",
            "devolucio",
        ]
        return any(k in q for k in paraules_clau)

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
        if caller_role and caller_role.upper() not in ("BOSS", "ADMIN"):
            return {
                "trobat": False,
                "denegat_per_rol": True,
                "missatge": "Accés denegat: només Direcció (BOSS) pot accedir a auditories financeres.",
            }
        if tool_name == "get_unbilled_money":
            return await self.tool_get_unbilled_money(
                db, empresa_id, mes=args.get("mes"), any=args.get("any")
            )
        if tool_name == "reconcile_post_obra":
            return await self.tool_reconcile_post_obra(
                db, empresa_id, args.get("codi_ot") or args.get("ordre_treball_id") or ""
            )
        if tool_name == "detect_margin_leak":
            return await self.tool_detect_margin_leak(
                db, empresa_id, args.get("codi_ot") or args.get("ordre_treball_id")
            )
        if tool_name == "get_supplier_spending":
            return await self.tool_get_supplier_spending(
                db,
                empresa_id,
                proveidor_nom=args.get("proveidor_nom"),
                limit=int(args.get("limit", 15)),
            )
        return {"error": f"Eina no suportada pel subagent financer: {tool_name}"}

    async def _load_ots(self, db: AsyncSession, empresa_id: uuid.UUID) -> List[Dict[str, Any]]:
        act = await self.read_sovereign_category(db, empresa_id, "ots_actives")
        hist = await self.read_sovereign_category(db, empresa_id, "ots_historic")
        vistes: set[str] = set()
        res: List[Dict[str, Any]] = []
        for o in [*act, *hist]:
            oid = str(o.get("id") or o.get("codi") or "")
            if oid and oid in vistes:
                continue
            if oid:
                vistes.add(oid)
            res.append(o)
        return res

    @staticmethod
    def _deduplicar_factures(factures_raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Deduplica fitxes legacy (`FACTURA_A_00001.json`) i canòniques (`<uuid>.json`) del disc."""
        by_key: Dict[str, Dict[str, Any]] = {}
        for f in factures_raw:
            if not isinstance(f, dict):
                continue
            serie = str(f.get("serie") or "").strip().upper()
            num = f.get("numero_factura")
            fid = str(f.get("id") or "").strip()
            if serie and num is not None:
                key = f"{serie}:{num}"
            elif fid:
                key = f"id:{fid}"
            else:
                key = f"anon:{len(by_key)}"
            prev = by_key.get(key)
            if prev is None:
                by_key[key] = f
                continue
            # Preferir la fitxa més rica (amb `id`, `estat_cobrament`, `client_nom`) i, en empat, la més recent
            score_prev = (1 if prev.get("id") else 0) + (1 if prev.get("estat_cobrament") else 0) + (1 if prev.get("client_nom") else 0)
            score_new = (1 if f.get("id") else 0) + (1 if f.get("estat_cobrament") else 0) + (1 if f.get("client_nom") else 0)
            if score_new > score_prev or (
                score_new == score_prev
                and str(f.get("synced_at") or "") >= str(prev.get("synced_at") or "")
            ):
                by_key[key] = f
        return list(by_key.values())

    async def tool_get_unbilled_money(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        mes: Optional[int] = None,
        any: Optional[int] = None,
    ) -> dict:
        ots = await self._load_ots(db, empresa_id)

        def _matches_period(val: Any) -> bool:
            if mes is not None and _extract_month(val) != mes:
                return False
            if any is not None:
                if not isinstance(val, str) or len(val.strip()) < 4:
                    return False
                if val.strip()[:4] != str(any):
                    return False
            return True

        ots_tancades = [
            o
            for o in ots
            if str(o.get("estat") or "").upper() in ("TANCADA", "FINALITZADA")
            and _matches_period(o.get("data_planificacio") or o.get("created_at"))
        ]
        ots_tancades_ids = {str(o.get("id")) for o in ots_tancades if o.get("id")}
        ots_tancades_codis = {str(o.get("codi")) for o in ots_tancades if o.get("codi")}

        articles = await self.read_sovereign_category(db, empresa_id, "magatzem_articles")
        pvp_by_art = {
            str(a.get("id")): float(a.get("preu_venda") or 0.0)
            for a in articles
            if a.get("id")
        }

        pickings = await self.read_sovereign_category(db, empresa_id, "picking")
        cost_materials_esperat = 0.0
        for p in pickings:
            ot_id = str(p.get("ordre_treball_id") or "")
            ot_codi = str(p.get("ordre_treball_codi") or "")
            if ot_id in ots_tancades_ids or ot_codi in ots_tancades_codis:
                qty = float(
                    p.get("quantitat_carregada_pick_in")
                    or p.get("quantitat_retirada")
                    or p.get("quantitat")
                    or 0.0
                )
                raw_pvp = p.get("preu_venda_unitari")
                unit_pvp = (
                    float(raw_pvp)
                    if raw_pvp is not None
                    else pvp_by_art.get(str(p.get("article_id") or ""), 0.0)
                )
                cost_materials_esperat += qty * unit_pvp

        clients = await self.read_sovereign_category(db, empresa_id, "clients")
        clients_map = {
            str(c.get("id")): str(c.get("rao_social") or c.get("nom") or "")
            for c in clients
            if c.get("id")
        }

        factures_raw = await self.read_sovereign_category(db, empresa_id, "factures_pdf")
        factures = self._deduplicar_factures(factures_raw)

        facturat_real = 0.0
        factures_pendents_cobrament: List[Dict[str, Any]] = []
        prefactures_pendents_emetre: List[Dict[str, Any]] = []

        for f in factures:
            linies = f.get("linies")
            if isinstance(linies, list) and linies:
                for lin in linies:
                    if not isinstance(lin, dict):
                        continue
                    obra_id = str(lin.get("obra_id") or lin.get("ordre_treball_id") or f.get("ordre_treball_id") or "")
                    if obra_id in ots_tancades_ids:
                        facturat_real += float(lin.get("preu_venda_unitari") or 0.0) * float(
                            lin.get("quantitat") or 0.0
                        )
            elif str(f.get("ordre_treball_id") or "") in ots_tancades_ids:
                facturat_real += float(f.get("base_imposable") or f.get("total") or 0.0)

            data_ref = f.get("data_emissio") or f.get("created_at")
            if (mes is not None or any is not None) and not _matches_period(data_ref):
                continue

            estat_doc = str(f.get("estat_document") or "EMESA").upper()
            serie = str(f.get("serie") or "").upper()
            estat_cob = str(f.get("estat_cobrament") or "PENDENT").upper()
            total_f = float(f.get("liquid_exigible") or f.get("total") or f.get("base_imposable") or 0.0)
            cobrat_f = float(f.get("import_cobrat") or 0.0)
            raw_pend = f.get("import_pendent_cobrament")
            pendent_f = (
                float(raw_pend)
                if raw_pend is not None
                else round(max(0.0, total_f - cobrat_f), 2)
            )
            client_nom = (
                str(f.get("client_nom") or "").strip()
                or clients_map.get(str(f.get("client_id") or ""), "")
                or "Client sense nom"
            )
            num_label = (
                str(f.get("num_serie_verifactu") or "").strip()
                or (f"{serie}-{f.get('numero_factura')}" if f.get("numero_factura") is not None else str(f.get("id") or "N/D"))
            )

            if estat_doc == "ANULADA":
                continue
            if estat_doc == "ESBORRANY_PREFACTURA" or serie == "PRE":
                prefactures_pendents_emetre.append(
                    {
                        "numero": num_label,
                        "client": client_nom,
                        "data_emissio": data_ref,
                        "total": round(total_f, 2),
                        "estat": estat_doc,
                    }
                )
            elif estat_cob in ("PENDENT", "IMPAGADA", "PARCIAL") and pendent_f > 0:
                factures_pendents_cobrament.append(
                    {
                        "numero": num_label,
                        "client": client_nom,
                        "data_emissio": data_ref,
                        "data_venciment": f.get("data_venciment"),
                        "total": round(total_f, 2),
                        "pendent": round(pendent_f, 2),
                        "estat_cobrament": estat_cob,
                    }
                )

        factures_pendents_cobrament.sort(key=lambda x: x["pendent"], reverse=True)
        prefactures_pendents_emetre.sort(key=lambda x: x["total"], reverse=True)

        # Factures de proveïdors pendents de pagament (04_factures/factures_proveidors)
        factures_prov_raw = await self.read_sovereign_category(db, empresa_id, "factures_proveidors")
        factures_proveidors_pendents: List[Dict[str, Any]] = []
        for fp in factures_prov_raw:
            if not isinstance(fp, dict):
                continue
            data_fp = fp.get("data_factura") or fp.get("created_at")
            if (mes is not None or any is not None) and not _matches_period(data_fp):
                continue
            pagada = bool(fp.get("pagada", False))
            est_pag = str(fp.get("estat_pagament") or fp.get("estat") or "PENDENT").upper()
            if pagada or est_pag == "PAGADA":
                continue
            tot_fp = float(fp.get("total") or fp.get("base_imposable") or 0.0)
            factures_proveidors_pendents.append(
                {
                    "numero": fp.get("numero_factura") or fp.get("numero") or "N/D",
                    "proveidor": fp.get("proveidor_nom") or fp.get("proveidor") or "Proveïdor",
                    "data_factura": data_fp,
                    "data_venciment": fp.get("data_venciment"),
                    "total": round(tot_fp, 2),
                    "estat_pagament": est_pag,
                }
            )
        factures_proveidors_pendents.sort(key=lambda x: x["total"], reverse=True)

        total_pendent_cobrament = round(sum(x["pendent"] for x in factures_pendents_cobrament), 2)
        total_prefactures_pendents = round(sum(x["total"] for x in prefactures_pendents_emetre), 2)
        total_proveidors_pendent = round(sum(x["total"] for x in factures_proveidors_pendents), 2)
        diferencia = round(cost_materials_esperat - facturat_real, 2)

        parts_msg: List[str] = []
        if factures_pendents_cobrament:
            parts_msg.append(
                f"{len(factures_pendents_cobrament)} factura(es) emesa(es) pendent(s) de cobrament "
                f"per {total_pendent_cobrament:.2f}€"
            )
        if prefactures_pendents_emetre:
            parts_msg.append(
                f"{len(prefactures_pendents_emetre)} prefactura(es) en esborrany pendent(s) d'emetre "
                f"per {total_prefactures_pendents:.2f}€"
            )
        if factures_proveidors_pendents:
            parts_msg.append(
                f"{len(factures_proveidors_pendents)} factura(es) de proveïdors pendent(s) de pagament "
                f"per {total_proveidors_pendent:.2f}€"
            )
        if cost_materials_esperat > 0 or facturat_real > 0:
            parts_msg.append(
                f"material consumit en OTs tancades a PVP de {cost_materials_esperat:.2f}€, "
                f"facturat vinculat {facturat_real:.2f}€ (diferència: {diferencia:.2f}€)"
            )

        if parts_msg:
            missatge = "Resum financer del disc sobirà: " + "; ".join(parts_msg) + "."
        else:
            missatge = (
                f"No hi ha cap factura pendent de cobrar, cap prefactura pendent d'emetre, "
                f"cap factura de proveïdor pendent de pagar ni material pendent de facturar en OTs tancades "
                f"(factures emeses llegides al disc: {len(factures)}, proveïdors: {len(factures_prov_raw)})."
            )

        return {
            "trobat": True,
            "total_factures_llegides": len(factures),
            "factures_pendents_cobrament": factures_pendents_cobrament[:20],
            "total_pendent_cobrament": total_pendent_cobrament,
            "prefactures_pendents_emetre": prefactures_pendents_emetre[:20],
            "total_prefactures_pendents": total_prefactures_pendents,
            "factures_proveidors_pendents_pagament": factures_proveidors_pendents[:20],
            "total_proveidors_pendent_pagament": total_proveidors_pendent,
            "cost_materials_consumit_pvp": round(cost_materials_esperat, 2),
            "facturat_real": round(facturat_real, 2),
            "diner_no_facturat": diferencia,
            "missatge": missatge,
        }

    async def tool_get_supplier_spending(
        self,
        db: AsyncSession,
        empresa_id: uuid.UUID,
        proveidor_nom: Optional[str] = None,
        limit: int = 15,
    ) -> dict:
        """Audita la despesa mensual, anual, total, pagaments pendents i devolucions de proveïdors (BOSS Only)."""
        terme = (proveidor_nom or "").strip().lower()
        raw_provs = await self.read_sovereign_category(db, empresa_id, "proveidors")

        files: List[Dict[str, Any]] = []
        tot_mes = 0.0
        tot_any = 0.0
        tot_hist = 0.0
        tot_pendent = 0.0
        tot_dev = 0.0
        tot_dev_pend = 0.0

        for p in raw_provs:
            if not isinstance(p, dict):
                continue
            if str(p.get("id") or "").startswith("bec_pend_"):
                continue
            if terme:
                haystack = " ".join(
                    str(p.get(k) or "") for k in ("codi", "rao_social", "nom_comercial", "nif")
                ).lower()
                if terme not in haystack:
                    continue

            ec_raw = p.get("resum_economic")
            ec: Dict[str, Any] = ec_raw if isinstance(ec_raw, dict) else {}
            g_mes = round(float(ec.get("gasto_mensual_eur") or 0.0), 2)
            g_any = round(float(ec.get("gasto_anual_eur") or 0.0), 2)
            g_tot = round(float(ec.get("gasto_total_eur") or 0.0), 2)
            pend = round(float(ec.get("pendent_pagament_eur") or 0.0), 2)
            dev_tot = round(float(ec.get("total_devolucions_eur") or 0.0), 2)
            dev_pend = round(float(ec.get("devolucions_pendents_eur") or 0.0), 2)

            tot_mes += g_mes
            tot_any += g_any
            tot_hist += g_tot
            tot_pendent += pend
            tot_dev += dev_tot
            tot_dev_pend += dev_pend

            entry: Dict[str, Any] = {
                "codi": p.get("codi"),
                "rao_social": p.get("rao_social"),
                "nif": p.get("nif"),
                "especialitat": p.get("especialitat"),
                "gasto_mensual_eur": g_mes,
                "gasto_anual_eur": g_any,
                "gasto_total_eur": g_tot,
                "pendent_pagament_eur": pend,
                "albarans_pendents_facturar_eur": round(
                    float(ec.get("albarans_pendents_facturar_eur") or 0.0), 2
                ),
                "total_devolucions_eur": dev_tot,
                "devolucions_pendents_eur": dev_pend,
                "ultim_albara": p.get("ultim_albara"),
                "num_albarans": int(ec.get("num_albarans") or len(p.get("albarans") or [])),
                "num_factures": int(ec.get("num_factures") or 0),
                "condicions_pagament": p.get("condicions_pagament"),
                "estat_cae": p.get("estat_cae"),
            }
            if terme and isinstance(ec.get("evolucio_mensual"), list):
                entry["evolucio_mensual"] = ec["evolucio_mensual"]
            files.append(entry)

        files.sort(key=lambda x: x["gasto_total_eur"], reverse=True)
        files = files[:limit]

        if not files:
            return {
                "trobat": False,
                "proveidors": [],
                "missatge": "No s'han trobat dades de despesa de proveïdors per al criteri indicat.",
            }

        missatge = (
            f"Comptabilitat de proveïdors ({len(files)} registre(s)): "
            f"despesa mensual {tot_mes:.2f}€, anual {tot_any:.2f}€, total acumulat {tot_hist:.2f}€, "
            f"pendent de pagament {tot_pendent:.2f}€ i devolucions {tot_dev:.2f}€ "
            f"(pendents d'abonament: {tot_dev_pend:.2f}€)."
        )
        return {
            "trobat": True,
            "total_proveidors": len(files),
            "gasto_mensual_total_eur": round(tot_mes, 2),
            "gasto_anual_total_eur": round(tot_any, 2),
            "gasto_total_eur": round(tot_hist, 2),
            "pendent_pagament_total_eur": round(tot_pendent, 2),
            "devolucions_total_eur": round(tot_dev, 2),
            "devolucions_pendents_eur": round(tot_dev_pend, 2),
            "proveidors": files,
            "missatge": missatge,
        }

    async def tool_reconcile_post_obra(
        self, db: AsyncSession, empresa_id: uuid.UUID, codi_ot: str
    ) -> dict:
        ots = await self._load_ots(db, empresa_id)
        codi_norm = (codi_ot or "").strip().lower()
        ot = next((o for o in ots if str(o.get("codi") or "").lower() == codi_norm), None)
        if not ot:
            return {"trobat": False, "missatge": f"No s'ha trobat l'ordre de treball '{codi_ot}'."}

        ot_id = str(ot.get("id") or "")
        informes = await self.read_sovereign_category(db, empresa_id, "ots_informes")
        mermes = await self.read_sovereign_category(db, empresa_id, "copilot_mermes_preus")
        aud = next(
            (
                doc
                for doc in [*informes, *mermes]
                if str(doc.get("ordre_treball_id") or "") == ot_id
                or str(doc.get("codi_ot") or "").lower() == codi_norm
            ),
            None,
        )
        if not aud:
            return {
                "trobat": True,
                "codi_ot": codi_ot,
                "reconciliat": False,
                "missatge": f"L'ordre {codi_ot} no té auditoria post-obra liquidada al disc dur.",
            }

        desv_h = float(aud.get("desviacio_hores") or 0.0)
        desv_km = float(aud.get("desviacio_km") or 0.0)
        m_prev = float(aud.get("marge_previst_percentatge") or aud.get("marge_previst") or 0.0)
        m_real = float(aud.get("marge_real_liquidat_percentatge") or aud.get("marge_real") or 0.0)
        alerta_merma = bool(aud.get("alerta_merma_operativa") or aud.get("alerta_merma"))

        return {
            "trobat": True,
            "codi_ot": codi_ot,
            "reconciliat": True,
            "desviacio_hores": desv_h,
            "desviacio_km": desv_km,
            "marge_previst": m_prev,
            "marge_real": m_real,
            "alerta_merma": alerta_merma,
            "missatge": (
                f"Auditoria de {codi_ot}: Desviació hores: {desv_h}h, km: {desv_km}km. "
                f"Marge real liquidat: {m_real}%."
            ),
        }

    async def tool_detect_margin_leak(
        self, db: AsyncSession, empresa_id: uuid.UUID, codi_ot: Optional[str] = None
    ) -> dict:
        if codi_ot and codi_ot.strip():
            rec = await self.tool_reconcile_post_obra(db, empresa_id, codi_ot.strip())
            if not rec.get("trobat") or not rec.get("reconciliat"):
                return {
                    "trobat": False,
                    "alerta_merma": False,
                    "codi_ot": codi_ot.strip(),
                    "missatge": f"No hi ha dades per detectar merma a l'ordre {codi_ot.strip()}.",
                }

            alerta = bool(rec.get("alerta_merma", False)) or float(rec.get("marge_real") or 100.0) < 25.0
            return {
                "trobat": True,
                "alerta_merma": alerta,
                "codi_ot": codi_ot.strip(),
                "marge_real": rec.get("marge_real"),
                "missatge": (
                    f"ALERTA: S'ha detectat fuga de marge o consum excessiu a {codi_ot.strip()} "
                    f"(marge real: {rec.get('marge_real')}%)."
                    if alerta
                    else f"Consums i marge dintre dels llindars permesos a {codi_ot.strip()}."
                ),
            }

        # Sense codi_ot concret: auditem totes les auditories post-obra registrades al disc
        informes = await self.read_sovereign_category(db, empresa_id, "ots_informes")
        mermes = await self.read_sovereign_category(db, empresa_id, "copilot_mermes_preus")
        alertes: List[Dict[str, Any]] = []
        for doc in [*informes, *mermes]:
            m_real = float(doc.get("marge_real_liquidat_percentatge") or doc.get("marge_real") or 100.0)
            flag = bool(doc.get("alerta_merma_operativa") or doc.get("alerta_merma"))
            if flag or m_real < 25.0:
                alertes.append(
                    {
                        "codi_ot": doc.get("codi_ot") or doc.get("ordre_treball_id") or "N/D",
                        "marge_real": m_real,
                        "alerta_merma": flag,
                    }
                )
        return {
            "trobat": len(alertes) > 0,
            "total_alertes": len(alertes),
            "alerta_merma": len(alertes) > 0,
            "alertes": alertes[:15],
            "missatge": (
                f"S'han detectat {len(alertes)} obres amb fuga de marge (<25%) o alerta de merma operativa."
                if alertes
                else "No s'ha detectat cap fuga de marge ni alerta de merma a les auditories del disc dur."
            ),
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
        enllacos: List[dict] = [{"titol": "Control Financer i Marge", "url": "/gestio/economica"}]
        if caller_role and caller_role.upper() not in ("BOSS", "ADMIN"):
            return (
                "Accés denegat: només Direcció (BOSS) pot consultar dades de marge o facturació.",
                None,
                None,
                {"denegat_per_rol": True},
                enllacos,
            )

        ot_match = re.search(r"\bOT[-\d\w]+\b", pregunta, re.IGNORECASE)
        if ot_match and any(k in pregunta.lower() for k in ("marge", "merma", "post-obra", "reconcili", "desviaci")):
            codi_ot = ot_match.group(0).upper()
            tool_name = "reconcile_post_obra"
            tool_args: dict[str, Any] = {"codi_ot": codi_ot}
            tool_res = await self.tool_reconcile_post_obra(db, empresa_id, codi_ot)
            return tool_res.get("missatge", ""), tool_name, tool_args, tool_res, enllacos

        mes_match = re.search(r"\b(?:mes|de)\s*(\d{1,2})\b", pregunta, re.IGNORECASE)
        mes = int(mes_match.group(1)) if mes_match and 1 <= int(mes_match.group(1)) <= 12 else None

        tool_name = "get_unbilled_money"
        tool_args = {"mes": mes}
        tool_res = await self.tool_get_unbilled_money(db, empresa_id, mes)
        resposta = tool_res.get("missatge", "Anàlisi financera executada.")
        return resposta, tool_name, tool_args, tool_res, enllacos
