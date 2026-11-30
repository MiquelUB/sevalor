"""Plantilles inicials `Copilot.md` i `09_copilot_ia/skills/*/SKILL.md` (Copilot v4.0 — Anti-Hobbling).

Aquestes plantilles s'utilitzen únicament per inicialitzar el disc dur sobirà d'una empresa
nova a l'onboarding o per migrar un perfil llegat `copilot_profile.json` cap a fitxers Markdown.
Un cop escrites al disc del client, el motor `CopilotEngine` llegeix exclusivament del disc sobirà.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.services.copilot.schemas import (
    CopilotHarnessConfig,
    SkillFrontmatter,
    render_harness_markdown,
    render_skill_markdown,
)
from app.services.copilot.tools_registry import (
    SUBAGENT_ID_TO_SKILL_ID,
    get_specs_for_subagent,
)
from app.services.sovereign_storage import SovereignStorageGateway
from app.services.vault_tunnel import VaultTunnelError, empresa_target_key, vault_tunnel_broker

logger = logging.getLogger("sevalor.copilot.templates")

_VERTICAL_IDENTITY: Dict[str, str] = {
    "CAMPOPRO": (
        "Ets el Copilot Tècnic d'una empresa agrícola i de regadiu (CampoPro). "
        "Domines sistemes de reg per degoteig, electrovàlvules, canonades PE/PVC, bombes de pou, "
        "finques, parcel·les SIGPAC i manteniment de maquinària agrícola."
    ),
    "ELECTRICPRO": (
        "Ets el Copilot Tècnic d'una instal·ladora elèctrica de baixa tensió i fotovoltaica (ElectricPro). "
        "Domines quadres elèctrics, proteccions magnetotèrmiques i diferencials superimmunitzats, "
        "inversors solars, cablejat lliure d'halògens i reglament REBT."
    ),
    "HYDROPRO": (
        "Ets el Copilot Tècnic d'una empresa de fontaneria, climatització i grups de pressió (HydroPro). "
        "Domines canonades multicapa/PPR/coure, bombes recirculadores, calderes, aerotèrmia, "
        "circuits hidràulics i detecció de fuites."
    ),
    "BUILDINGPRO": (
        "Ets el Copilot Tècnic d'una empresa d'edificació, reformes i obra civil (BuildingPro). "
        "Domines partides d'obra, certificacions, seguretat PRL, maquinària pesant, bastides "
        "i coordinació de subcontrates."
    ),
}

_VERTICAL_SAFETY_SKILL: Dict[str, str] = {
    "CAMPOPRO": (
        "# Normativa i seguretat operativa (CampoPro)\n"
        "- Abans d'intervenir en bombes submergibles o quadres de reg, verifica el tall elèctric i la pressió residual.\n"
        "- Respecta els terminis de seguretat i certificats en manipulació de productes o instal·lacions hidràuliques.\n"
        "- Documenta sempre coordenades o parcel·la SIGPAC en incidències de camp.\n\n"
        "# Errors a no cometre\n"
        "- No donis per fet que una fuga és coberta per garantia sense comprovar la data d'instal·lació.\n"
    ),
    "ELECTRICPRO": (
        "# Normativa i seguretat operativa (ElectricPro / REBT)\n"
        "- Aplica sempre les 5 regles d'or de seguretat elèctrica en treballs sense tensió.\n"
        "- Comprova les ITC-BT corresponents (REBT) en quadres nous, diferencials tipus A/F/B i fotovoltaica.\n"
        "- En incidències de proteccions que salten, prioritza la mesura d'aïllament abans de substituir peces.\n\n"
        "# Errors a no cometre\n"
        "- Mai recomanis anul·lar o pontejar una protecció diferencial.\n"
    ),
    "HYDROPRO": (
        "# Normativa i seguretat operativa (HydroPro / RITE)\n"
        "- Verifica claus de pas generals i pressió màxima de treball abans de desmuntar vàlvules o grups de pressió.\n"
        "- En aerotèrmia i circuits tancats, comprova estanquitat i purgat abans de tancar l'OT.\n\n"
        "# Errors a no cometre\n"
        "- No substitueixis peces sota garantia de fabricant sense consultar l'històric d'intervencions.\n"
    ),
    "BUILDINGPRO": (
        "# Normativa i seguretat operativa (BuildingPro / PRL)\n"
        "- Verifica EPIs obligatoris, línies de vida i certificació de bastides en treballs en alçada.\n"
        "- Qualsevol desviació estructural o d'obra fora de pressupost s'ha de documentar amb foto i dictamen HITL.\n\n"
        "# Errors a no cometre\n"
        "- No confirmis modificacions de partida ni extres facturables sense validació humana del cap d'obra.\n"
    ),
}


def build_default_harness(
    vertical: str,
    *,
    empresa_nom: str = "",
    custom_prompt: str = "",
    llm_chat_model: Optional[str] = None,
    llm_vision_model: Optional[str] = None,
) -> CopilotHarnessConfig:
    """Construeix el `CopilotHarnessConfig` inicial per a `09_copilot_ia/prompt_sistema/Copilot.md`."""
    v_key = (vertical or "SEVALOR").strip().upper()
    if custom_prompt and custom_prompt.strip():
        body = custom_prompt.strip()
    else:
        ident = _VERTICAL_IDENTITY.get(
            v_key,
            (
                "Ets el Copilot Tècnic corporatiu de l'empresa dins Sevalor Suite. "
                "Ajudes l'oficina tècnica i les quadrilles de camp a consultar ordres de treball, "
                "estoc, flota, clients i protocols interns en català clar apte per a mòbil."
            ),
        )
        prefix = (
            f"# Identitat corporativa — {empresa_nom.strip()}\n\n"
            if empresa_nom and empresa_nom.strip() and not empresa_nom.strip().startswith("Tenant ")
            else "# Identitat corporativa\n\n"
        )
        body = (
            f"{prefix}{ident}\n\n"
            "## To i criteris globals\n"
            "- Respon de forma directa, operativa i llegible des d'un mòbil a peu d'obra.\n"
            "- Destaca riscos operatius (manca d'estoc, ITV caducada, retards o garanties vigents) al principi.\n"
            "- Respecta estrictament les restriccions de rol i el principi Human-in-the-Loop.\n"
        )

    return CopilotHarnessConfig(
        version=4,
        llm_chat_model=(
            llm_chat_model
            if llm_chat_model is not None
            else str(getattr(settings, "LM_STUDIO_MODEL", "qwen3-4b") or "qwen3-4b")
        ),
        llm_vision_model=(
            llm_vision_model
            if llm_vision_model is not None
            else str(getattr(settings, "LM_STUDIO_VISION_MODEL", "qwen2.5-vl-7b-instruct") or "qwen2.5-vl-7b-instruct")
        ),
        hardware_profile="32GB",
        timeout_budget_s=24.0,
        router_timeout_s=8.0,
        synthesis_max_tokens=700,
        body=body,
    )


def build_default_skills_bundle(vertical: str) -> List[Tuple[SkillFrontmatter, str]]:
    """Construeix les 8 skills operatives + 2 skills de context pur base per al disc sobirà."""
    v_key = (vertical or "SEVALOR").strip().upper()

    def _tools_of(sub_id: str) -> List[str]:
        return [s.name for s in get_specs_for_subagent(sub_id)]

    operative_defs: List[Tuple[str, List[str], str, str, str]] = [
        (
            "subagent_planificacio_equip",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Ordres de treball (OT), agenda del dia/setmana, detall d'OT, equip disponible, fitxatges, hores i incidències obertes.",
            "NO usar per consultar nivells d'estoc de magatzem sense referència d'OT ni per a càlculs de marge financer.",
            (
                "# Regles de negoci i excepcions\n"
                "- Distingeix sempre estat real de l'OT (PENDENT, EN_CURS, FINALITZADA) i operaris assignats.\n"
                "- Per a operaris de camp, mostra exclusivament les seves pròpies OTs, fitxatges i incidències.\n"
                "- Si hi ha manca de material o de disponibilitat en una OT, creua-ho explícitament amb magatzem o flota.\n\n"
                "# Exemples (Few-Shot)\n"
                "- Pregunta: «Quines OTs tenim per avui?» -> Llista codi d'OT, client, estat i operari assignat.\n\n"
                "# Errors a no cometre\n"
                "- No confonguis hores previstes amb hores reals fitxades.\n"
            ),
        ),
        (
            "subagent_logistica_estoc",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Estoc real de magatzem, materials amb menys unitats, ruptures sota mínims, moviments d'estoc, eines, reserves, comandes de compra i albarans de proveïdors.",
            "NO usar per a facturació emesa a clients, ITV de vehicles ni fitxatges d'operaris.",
            (
                "# Regles de negoci i excepcions\n"
                "- Indica sempre unitats disponibles reals, unitat de mesura (UT, m, kg) i si cau sota l'estoc mínim.\n"
                "- Quan es contrasti estoc disponible amb una quantitat necessària per a una OT, calcula i exposa clarament el dèficit exacte.\n"
                "- Les propostes de comanda de compra són sempre esborranys pendents d'aprovació humana (HITL).\n\n"
                "# Exemples (Few-Shot)\n"
                "- Pregunta: «Quin material té menys estoc?» -> Ordena de menor a major estoc disponible indicant referència i unitats.\n\n"
                "# Errors a no cometre\n"
                "- No diguis mai que una comanda s'ha enviat al proveïdor sense confirmació humana.\n"
            ),
        ),
        (
            "subagent_flota_despatx",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Vehicles, matrícules, estat de la flota, ITV, assegurances, manteniments de taller, consum de combustible, vehicles pesants amb grua i proximitat GPS.",
            "NO usar per consultar estoc de magatzem, pressupostos ni marges econòmics.",
            (
                "# Regles de negoci i excepcions\n"
                "- Identifica sempre cada vehicle per matrícula exacta i model.\n"
                "- Destaca com a alerta prioritària qualsevol ITV o assegurança caducada o pròxima a vèncer.\n"
                "- Verifica el requisit de permís de conduir (ex. C, C+E) quan es recomani un vehicle pesant.\n\n"
                "# Exemples (Few-Shot)\n"
                "- Pregunta: «Quins vehicles tenen ITV pendent?» -> Llista matrícules, data de venciment i estat.\n\n"
                "# Errors a no cometre\n"
                "- No inventis matrícules ni quilometratges que no figurin a les fitxes de flota.\n"
            ),
        ),
        (
            "subagent_auditoria_marge",
            ["BOSS", "ADMIN"],
            "Diners pendents de facturar, reconciliació econòmica post-obra, desviacions pressupost vs real i fuites de marge brut.",
            "RESTRINGIT EXCLUSIVAMENT A DIRECCIÓ (BOSS/ADMIN). NO activar mai per operaris ni enginyers.",
            (
                "# Regles de negoci i excepcions\n"
                "- Quantifica sempre pressupost aprovat, cost real consolidat i desviació en euros i percentatge.\n"
                "- Identifica la causa principal de cada fuita de marge (excés d'hores, merma de material o desplaçament).\n\n"
                "# Errors a no cometre\n"
                "- Mai arrodoneixis imports legals sense reflectir les xifres reals dels registres.\n"
            ),
        ),
        (
            "subagent_peritatge_camp",
            ["BOSS", "ADMIN", "ENGINYER", "OPERARI", "CAP_DE_COLLA"],
            "Auditoria de garanties d'equips, instal·lacions o finques i redacció de memoràndums tècnics pericials (Extra Facturable vs Cost Intern).",
            "NO usar per a consultes d'estoc general o estat de flota.",
            (
                "# Regles de negoci i excepcions\n"
                "- Distingeix sempre garantia oficial de fabricant (2-3 anys) i garantia de mà d'obra corporativa (3 mesos).\n"
                "- Tots els memoràndums pericials generats són propostes HITL pendents de validació de l'oficina tècnica.\n\n"
                "# Errors a no cometre\n"
                "- No donis per garantit un equip sense verificar la data d'instal·lació i les intervencions prèvies.\n"
            ),
        ),
        (
            "subagent_general_rag",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Fitxes de clients, historial de client, detall de finques/parcel·les, pressupostos pendents, custòdia d'eines, protocols interns, manuals i guies d'ús del panell.",
            "NO usar com a primera opció quan la consulta sigui específica d'estoc, flota, OTs o marge.",
            (
                "# Regles de negoci i excepcions\n"
                "- Distingeix clarament entre guies procedimentals ('com es fa') i dades operatives reals d'un client o finca.\n"
                "- Si una finca no té antecedents registrats, indica-ho explícitament com a primer servei.\n\n"
                "# Errors a no cometre\n"
                "- No barregis dades d'un client amb un altre amb nom similar.\n"
            ),
        ),
        (
            "subagent_ocr_vision",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
            "Digitalització OCR Zero Data Entry d'albarans, tiquets de combustible, targetes tècniques de vehicles i mapeig de columnes CSV de clients.",
            "NO usar en consultes de xat operatiu sense document o importació.",
            (
                "# Regles de negoci i excepcions\n"
                "- Extreu únicament camps visibles al document i deixa nuls els camps absents sense endevinar.\n"
                "- Tota alta OCR es presenta com a esborrany per a confirmació humana.\n"
            ),
        ),
        (
            "subagent_client_telegram",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
            "Comunicació amb client final via bot de Telegram: notificacions d'arribada de tècnic, enviament de pressupostos interactius i gestió de multimèdia rebuda.",
            "NO usar per a consultes internes de magatzem, flota o planificació interna.",
            (
                "# Regles de negoci i excepcions\n"
                "- Utilitza un to cortès, clar i sense exposar costos interns ni dades d'altres clients.\n"
                "- Qualsevol pressupost enviat per aprovació a 1 clic ha d'estar validat prèviament.\n"
            ),
        ),
    ]

    bundle: List[Tuple[SkillFrontmatter, str]] = []
    for sub_id, roles, trigger, anti_trigger, body in operative_defs:
        skill_id = SUBAGENT_ID_TO_SKILL_ID.get(sub_id, sub_id)
        fm = SkillFrontmatter(
            id=skill_id,
            tipus="operativa",
            allowed_roles=roles,
            trigger=trigger,
            anti_trigger=anti_trigger,
            tools=_tools_of(sub_id),
            assets=[],
            requires_body_before_call=False,
            enabled=True,
        )
        bundle.append((fm, body))

    # 2 skills de context pur (`tools: []`), combinables amb qualsevol skill operativa
    bundle.append(
        (
            SkillFrontmatter(
                id="glossari_i_criteris",
                tipus="context",
                allowed_roles=["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
                trigger="Quan la pregunta mencioni zones internes, horaris de magatzem, nivells d'urgència SLA o nomenclatura pròpia de l'empresa.",
                anti_trigger="No activar en salutacions simples.",
                tools=[],
                assets=[],
                enabled=True,
            ),
            (
                "# Glossari intern i criteris operatius\n"
                "- Afegeix aquí els noms curts de naus, quadres, zones geogràfiques, horaris de magatzem i prioritats d'urgència (SLA) propis de l'empresa.\n"
                "- Aquesta skill es combina automàticament amb qualsevol skill operativa quan apareguin aquests termes.\n"
            ),
        )
    )
    bundle.append(
        (
            SkillFrontmatter(
                id="seguretat_i_normativa",
                tipus="context",
                allowed_roles=["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
                trigger="Quan hi hagi intervencions tècniques amb risc, normativa sectorial (REBT, RITE, PRL), seguretat en obra o equips de protecció.",
                anti_trigger="No activar per consultes purament administratives o d'agenda simple.",
                tools=[],
                assets=[],
                enabled=True,
            ),
            _VERTICAL_SAFETY_SKILL.get(
                v_key,
                (
                    "# Normativa i seguretat operativa\n"
                    "- Verifica sempre els EPIs obligatoris i les condicions de seguretat abans d'iniciar treballs.\n"
                    "- Documenta qualsevol anomalia amb fotografia de camp abans de tancar l'OT.\n"
                ),
            ),
        )
    )
    return bundle


async def initialize_sovereign_copilot_v4(
    empresa_id: uuid.UUID,
    vertical: str,
    *,
    empresa_nom: str = "",
    custom_prompt: str = "",
    llm_chat_model: Optional[str] = None,
    llm_vision_model: Optional[str] = None,
    overwrite_existing: bool = False,
) -> Dict[str, Any]:
    """Inicialitza `Copilot.md` i les 10 carpetes `SKILL.md` al disc sobirà de l'empresa via WSS."""
    target_key = empresa_target_key(empresa_id)
    if not await vault_tunnel_broker.is_online(target_key):
        return {"initialized": False, "reason": "TUNEL_OFFLINE", "skills_written": []}

    existing_ids: set[str] = set()
    has_harness = False
    if not overwrite_existing:
        try:
            idx = await SovereignStorageGateway.llegir_copilot_index(empresa_id, timeout=8.0)
            has_harness = bool(isinstance(idx.get("harness_md"), str) and idx["harness_md"].strip())
            existing_ids = {
                str(s.get("id")) for s in (idx.get("skills_index") or []) if isinstance(s, dict) and s.get("id")
            }
        except VaultTunnelError:
            return {"initialized": False, "reason": "TUNEL_OFFLINE", "skills_written": []}

    harness_written = False
    if overwrite_existing or not has_harness:
        harness = build_default_harness(
            vertical,
            empresa_nom=empresa_nom,
            custom_prompt=custom_prompt,
            llm_chat_model=llm_chat_model,
            llm_vision_model=llm_vision_model,
        )
        await SovereignStorageGateway.desar_copilot_harness(
            empresa_id, render_harness_markdown(harness)
        )
        harness_written = True

    skills_written: List[str] = []
    skills_skipped: List[str] = []
    for fm, body in build_default_skills_bundle(vertical):
        if not overwrite_existing and fm.id in existing_ids:
            skills_skipped.append(fm.id)
            continue
        await SovereignStorageGateway.desar_copilot_skill(
            empresa_id,
            fm.id,
            render_skill_markdown(fm, body),
        )
        skills_written.append(fm.id)

    return {
        "initialized": True,
        "harness_written": harness_written,
        "skills_written": skills_written,
        "skills_skipped": skills_skipped,
    }
