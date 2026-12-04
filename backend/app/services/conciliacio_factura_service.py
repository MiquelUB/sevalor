"""Servei de conciliació automàtica Factura de Proveïdor <-> Albarans vinculats.

Compara línia a línia (referència, quantitat, preu tarifa, descompte % i import net),
proveïdor i dates entre la factura entrada per OCR i els albarans registrats a BD,
retornant totes les discordàncies detallades per remarcar-les a la UI.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import AlbaraProveidor, Article, MovimentEstoc, Proveidor
from app.services.ocr_service import _normalitzar_nif_cmp


def _norm_ref(ref: Optional[str]) -> str:
    return (ref or "").strip().upper()


async def _extreure_linies_albara(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    albara: AlbaraProveidor,
) -> List[Dict[str, Any]]:
    """Retorna les línies d'un albarà des del disc sobirà (si disponible) o reconstruïdes des de MovimentEstoc."""
    try:
        from app.services.sovereign_storage import SovereignStorageGateway

        items = await SovereignStorageGateway.llegir_entitats_json(
            db, empresa_id, "albarans", timeout=2.0
        )
        for item in items:
            if isinstance(item, dict) and str(item.get("id")) == str(albara.id):
                linies_json = item.get("linies")
                if isinstance(linies_json, list) and len(linies_json) > 0:
                    out: List[Dict[str, Any]] = []
                    for ln in linies_json:
                        if not isinstance(ln, dict):
                            continue
                        ref = str(ln.get("referencia") or "").strip()
                        if not ref:
                            continue
                        qtat = float(ln.get("quantitat") or 0.0)
                        preu = float(ln.get("preu") or 0.0)
                        dte = float(ln.get("descompte_percent") or 0.0)
                        out.append(
                            {
                                "referencia": ref,
                                "nom": str(ln.get("nom") or ref),
                                "quantitat": qtat,
                                "preu": preu,
                                "descompte_percent": dte,
                                "tipus": str(ln.get("tipus") or "MATERIAL"),
                                "import_net": round(qtat * preu * (1.0 - dte / 100.0), 2),
                            }
                        )
                    if out:
                        return out
    except Exception:
        pass

    # Fallback determinista: reconstruir línies des de MovimentEstoc + Article
    stmt_mov = (
        select(MovimentEstoc, Article)
        .join(Article, Article.id == MovimentEstoc.article_id)
        .where(
            MovimentEstoc.empresa_id == empresa_id,
            MovimentEstoc.referencia_document == albara.numero_albara,
            MovimentEstoc.tipus == "ENTRADA_ALBARA",
        )
    )
    rows = (await db.execute(stmt_mov)).all()
    out_mov: List[Dict[str, Any]] = []
    for mov, art in rows:
        qtat = float(mov.quantitat or 0.0)
        dte = float(getattr(art, "descompte_proveidor", 0.0) or 0.0)
        cost_net = float(mov.preu_cost_unitari or art.preu_cost or 0.0)
        preu_tarifa = (
            round(cost_net / (1.0 - dte / 100.0), 4) if 0.0 < dte < 100.0 else cost_net
        )
        out_mov.append(
            {
                "referencia": art.referencia_inventari,
                "nom": art.nom,
                "quantitat": qtat,
                "preu": round(preu_tarifa, 2),
                "descompte_percent": round(dte, 2),
                "tipus": "MATERIAL",
                "import_net": round(qtat * cost_net, 2),
            }
        )
    return out_mov


async def conciliar_factura_amb_albarans(
    *,
    db: AsyncSession,
    empresa_id: uuid.UUID,
    proveidor_nif: Optional[str],
    proveidor_nom: Optional[str],
    data_document: Optional[date],
    numero_albarans_vinculats: Sequence[str],
    linies_factura: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Concilia una factura contra els albarans referenciats (o pendents del proveïdor) i detecta discordàncies."""
    nums_nets = [str(n).strip() for n in (numero_albarans_vinculats or []) if str(n).strip()]
    prov_nif_norm = _normalitzar_nif_cmp(proveidor_nif)
    prov_nom_norm = (proveidor_nom or "").strip().lower()

    # 1. Resoldre proveïdor de la factura a BD (si existeix)
    prov_factura: Optional[Proveidor] = None
    if prov_nif_norm or prov_nom_norm:
        conds = []
        if prov_nif_norm:
            conds.append(func.upper(Proveidor.nif) == prov_nif_norm)
        if prov_nom_norm:
            conds.append(func.lower(Proveidor.rao_social) == prov_nom_norm)
        prov_factura = (
            await db.execute(
                select(Proveidor).where(Proveidor.empresa_id == empresa_id, or_(*conds))
            )
        ).scalars().first()

    albarans_trobats_db: List[AlbaraProveidor] = []
    albarans_no_trobats: List[str] = []
    discordancies: List[Dict[str, Any]] = []
    referencies_amb_discordancia: set[str] = set()

    # 2. Cercar els albarans referenciats a la factura
    if nums_nets:
        for num in nums_nets:
            stmt_a = select(AlbaraProveidor).where(
                AlbaraProveidor.empresa_id == empresa_id,
                func.lower(AlbaraProveidor.numero_albara) == num.lower(),
            )
            alb = (await db.execute(stmt_a)).scalars().first()
            if alb:
                albarans_trobats_db.append(alb)
            else:
                albarans_no_trobats.append(num)
                discordancies.append(
                    {
                        "tipus": "ALBARA_NO_TROBAT",
                        "severitat": "ALTA",
                        "referencia": None,
                        "camp": "albara",
                        "valor_factura": num,
                        "valor_albara": "No trobat al sistema",
                        "missatge": f"L'albarà referenciat '{num}' no consta registrat al magatzem.",
                    }
                )
    elif prov_factura is not None:
        # Sense números d'albarà explícits: cercar albarans consolidats del mateix proveïdor
        stmt_cands = (
            select(AlbaraProveidor)
            .where(
                AlbaraProveidor.empresa_id == empresa_id,
                AlbaraProveidor.proveidor_id == prov_factura.id,
            )
            .order_by(AlbaraProveidor.data_albara.desc())
            .limit(5)
        )
        albarans_trobats_db = list((await db.execute(stmt_cands)).scalars().all())

    # 3. Calcular total net de la factura i agrupar línies de factura per referència
    fac_by_ref: Dict[str, Dict[str, Any]] = {}
    total_factura_net = 0.0
    for ln in linies_factura or []:
        ref_raw = str(ln.get("referencia") or "").strip()
        ref_k = _norm_ref(ref_raw)
        if not ref_k:
            continue
        qtat = float(ln.get("quantitat") or 0.0)
        preu = float(ln.get("preu") or 0.0)
        dte = float(ln.get("descompte_percent") or 0.0)
        imp_net = qtat * preu * (1.0 - dte / 100.0)
        total_factura_net += imp_net

        if ref_k not in fac_by_ref:
            fac_by_ref[ref_k] = {
                "referencia": ref_raw,
                "nom": str(ln.get("nom") or ref_raw),
                "quantitat": qtat,
                "preu": preu,
                "descompte_percent": dte,
                "import_net": imp_net,
            }
        else:
            prev = fac_by_ref[ref_k]
            prev["quantitat"] += qtat
            prev["import_net"] += imp_net

    total_factura_net = round(total_factura_net, 2)

    if not albarans_trobats_db:
        return {
            "estat": "SENSE_ALBARANS",
            "albarans_trobats": [],
            "albarans_no_trobats": albarans_no_trobats,
            "total_factura_net": total_factura_net,
            "total_albarans_net": 0.0,
            "diferencia_eur": total_factura_net,
            "discordancies": discordancies,
            "referencies_amb_discordancia": [],
            "resum": (
                "No s'ha trobat cap albarà registrat coincident amb aquesta factura. "
                "Revisa els números d'albarà vinculats o puja primer l'albarà corresponent."
            ),
        }

    # 4. Agregar línies de tots els albarans trobats i validar proveïdor/data
    alb_by_ref: Dict[str, Dict[str, Any]] = {}
    albarans_resum: List[Dict[str, Any]] = []
    total_albarans_net = 0.0

    for alb in albarans_trobats_db:
        prov_alb = (
            await db.execute(select(Proveidor).where(Proveidor.id == alb.proveidor_id))
        ).scalars().first()
        prov_alb_nif = _normalitzar_nif_cmp(prov_alb.nif if prov_alb else None)

        if prov_nif_norm and prov_alb_nif and prov_nif_norm != prov_alb_nif:
            discordancies.append(
                {
                    "tipus": "PROVEIDOR",
                    "severitat": "ALTA",
                    "referencia": None,
                    "camp": "proveidor_nif",
                    "valor_factura": proveidor_nif or "",
                    "valor_albara": prov_alb.nif if prov_alb else "",
                    "missatge": (
                        f"El proveïdor de l'albarà {alb.numero_albara} ({prov_alb.rao_social if prov_alb else prov_alb_nif}) "
                        f"no coincideix amb el de la factura ({proveidor_nif})."
                    ),
                }
            )

        if data_document and alb.data_albara and data_document < alb.data_albara:
            discordancies.append(
                {
                    "tipus": "DATA",
                    "severitat": "MITJANA",
                    "referencia": None,
                    "camp": "data_document",
                    "valor_factura": data_document.isoformat(),
                    "valor_albara": alb.data_albara.isoformat(),
                    "missatge": (
                        f"La data de la factura ({data_document.isoformat()}) és anterior "
                        f"a la de l'albarà {alb.numero_albara} ({alb.data_albara.isoformat()})."
                    ),
                }
            )

        linies_alb = await _extreure_linies_albara(db, empresa_id, alb)
        alb_net = 0.0
        for ln in linies_alb:
            ref_k = _norm_ref(ln.get("referencia"))
            if not ref_k:
                continue
            qtat = float(ln.get("quantitat") or 0.0)
            preu = float(ln.get("preu") or 0.0)
            dte = float(ln.get("descompte_percent") or 0.0)
            imp_net = float(ln.get("import_net") or (qtat * preu * (1.0 - dte / 100.0)))
            alb_net += imp_net

            if ref_k not in alb_by_ref:
                alb_by_ref[ref_k] = {
                    "referencia": ln.get("referencia"),
                    "nom": ln.get("nom"),
                    "quantitat": qtat,
                    "preu": preu,
                    "descompte_percent": dte,
                    "import_net": imp_net,
                    "albarans": [alb.numero_albara],
                }
            else:
                prev = alb_by_ref[ref_k]
                prev["quantitat"] += qtat
                prev["import_net"] += imp_net
                if alb.numero_albara not in prev["albarans"]:
                    prev["albarans"].append(alb.numero_albara)

        total_albarans_net += alb_net
        albarans_resum.append(
            {
                "id": str(alb.id),
                "numero_albara": alb.numero_albara,
                "data_albara": alb.data_albara.isoformat() if alb.data_albara else None,
                "estat": alb.estat,
                "proveidor_nom": prov_alb.rao_social if prov_alb else None,
                "import_net": round(alb_net, 2),
                "num_linies": len(linies_alb),
            }
        )

    total_albarans_net = round(total_albarans_net, 2)

    # 5. Comparació línia a línia (referència, quantitat, preu, descompte)
    totes_refs = sorted(set(fac_by_ref.keys()) | set(alb_by_ref.keys()))
    for ref_k in totes_refs:
        f_ln = fac_by_ref.get(ref_k)
        a_ln = alb_by_ref.get(ref_k)

        if f_ln and not a_ln:
            referencies_amb_discordancia.add(ref_k)
            discordancies.append(
                {
                    "tipus": "EXTRA_A_FACTURA",
                    "severitat": "ALTA",
                    "referencia": f_ln["referencia"],
                    "camp": "referencia",
                    "valor_factura": f"{f_ln['quantitat']} u. · {f_ln['preu']:.2f} €",
                    "valor_albara": "No consta a cap albarà",
                    "missatge": (
                        f"Article '{f_ln['referencia']}' ({f_ln['nom']}) facturat però NO present als albarans vinculats."
                    ),
                }
            )
            continue

        if a_ln and not f_ln:
            referencies_amb_discordancia.add(ref_k)
            discordancies.append(
                {
                    "tipus": "FALTA_A_FACTURA",
                    "severitat": "MITJANA",
                    "referencia": a_ln["referencia"],
                    "camp": "referencia",
                    "valor_factura": "Absent a la factura",
                    "valor_albara": f"{a_ln['quantitat']} u. · {a_ln['preu']:.2f} €",
                    "missatge": (
                        f"Article '{a_ln['referencia']}' ({a_ln['nom']}) lliurat a l'albarà però no inclòs a la factura."
                    ),
                }
            )
            continue

        assert f_ln is not None and a_ln is not None
        # Quantitat
        if abs(f_ln["quantitat"] - a_ln["quantitat"]) > 0.01:
            referencies_amb_discordancia.add(ref_k)
            discordancies.append(
                {
                    "tipus": "QUANTITAT",
                    "severitat": "ALTA",
                    "referencia": f_ln["referencia"],
                    "camp": "quantitat",
                    "valor_factura": f"{f_ln['quantitat']:g}",
                    "valor_albara": f"{a_ln['quantitat']:g}",
                    "missatge": (
                        f"Discordància de quantitat a '{f_ln['referencia']}': "
                        f"Factura {f_ln['quantitat']:g} vs Albarà {a_ln['quantitat']:g}."
                    ),
                }
            )

        # Preu unitari tarifa
        if abs(f_ln["preu"] - a_ln["preu"]) > 0.01:
            referencies_amb_discordancia.add(ref_k)
            discordancies.append(
                {
                    "tipus": "PREU",
                    "severitat": "ALTA",
                    "referencia": f_ln["referencia"],
                    "camp": "preu",
                    "valor_factura": f"{f_ln['preu']:.2f} €",
                    "valor_albara": f"{a_ln['preu']:.2f} €",
                    "missatge": (
                        f"Discordància de preu a '{f_ln['referencia']}': "
                        f"Factura {f_ln['preu']:.2f} € vs Albarà {a_ln['preu']:.2f} €."
                    ),
                }
            )

        # Descompte (%)
        if abs(f_ln["descompte_percent"] - a_ln["descompte_percent"]) > 0.01:
            referencies_amb_discordancia.add(ref_k)
            discordancies.append(
                {
                    "tipus": "DESCOMPTE",
                    "severitat": "ALTA",
                    "referencia": f_ln["referencia"],
                    "camp": "descompte_percent",
                    "valor_factura": f"{f_ln['descompte_percent']:.2f}%",
                    "valor_albara": f"{a_ln['descompte_percent']:.2f}%",
                    "missatge": (
                        f"Discordància de descompte a '{f_ln['referencia']}': "
                        f"Factura {f_ln['descompte_percent']:.2f}% vs Albarà {a_ln['descompte_percent']:.2f}%."
                    ),
                }
            )

    diferencia_eur = round(total_factura_net - total_albarans_net, 2)
    if abs(diferencia_eur) > 0.05 and not any(d["tipus"] == "IMPORT_TOTAL" for d in discordancies):
        discordancies.append(
            {
                "tipus": "IMPORT_TOTAL",
                "severitat": "ALTA",
                "referencia": None,
                "camp": "import_net",
                "valor_factura": f"{total_factura_net:.2f} €",
                "valor_albara": f"{total_albarans_net:.2f} €",
                "missatge": (
                    f"Diferència d'import net total: Factura {total_factura_net:.2f} € "
                    f"vs Albarans {total_albarans_net:.2f} € (diferència: {diferencia_eur:+.2f} €)."
                ),
            }
        )

    estat = "CONCILIADA" if len(discordancies) == 0 else "DISCORDANCIA"
    resum = (
        f"Factura conciliada al 100% amb {len(albarans_resum)} albarà(ns) "
        f"({total_factura_net:.2f} € net, 0 discordàncies)."
        if estat == "CONCILIADA"
        else f"S'han detectat {len(discordancies)} discordància(es) entre la factura i els albarans vinculats."
    )

    return {
        "estat": estat,
        "albarans_trobats": albarans_resum,
        "albarans_no_trobats": albarans_no_trobats,
        "total_factura_net": total_factura_net,
        "total_albarans_net": total_albarans_net,
        "diferencia_eur": diferencia_eur,
        "discordancies": discordancies,
        "referencies_amb_discordancia": sorted(referencies_amb_discordancia),
        "resum": resum,
    }
