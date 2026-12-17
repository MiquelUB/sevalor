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
    """Construeix les 8 skills operatives + 3 skills de context pur base per al disc sobirà."""
    v_key = (vertical or "SEVALOR").strip().upper()

    def _tools_of(sub_id: str) -> List[str]:
        return [s.name for s in get_specs_for_subagent(sub_id)]

    operative_defs: List[Tuple[str, List[str], str, str, str]] = [
        (
            "subagent_planificacio_equip",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Feines i OT d'avui, en curs o d'altres dies, detall d'OT, qui treballa avui, hores fitxades i incidències obertes.",
            "Estoc de magatzem, eines d'inventari («eines actives»), vehicles, marges financers o garanties.",
            (
                "# Planificació i equip\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Quan preguntin per feines o OT «actives», «en curs» o «avui», valida coincidència exacta amb la data d'avui; mai barregis OTs `FACTURADA`/`TANCADA` ni d'altres dates com si estiguessin actives avui.\n"
                "- Si avui hi ha 0 OTs actives però consten OTs obertes d'altres dates, indica primer que avui no n'hi ha cap en curs i resumeix en 1 línia el pendent d'altres dies.\n"
                "- De cada OT indica codi, títol, estat, data, tècnic i client només si consten a les dades.\n"
                "- Per a operaris de camp, mostra exclusivament les seves pròpies OTs, fitxatges i incidències.\n\n"
                "## Errors a evitar\n"
                "- No confonguis hores previstes amb hores reals fitxades.\n"
                "- No suposis l'estat d'una OT ni el tècnic assignat fora de les dades.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_logistica_estoc",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Estoc de material i d'eines, eines actives en curs avui, alertes de mínims, moviments, comandes, fitxes de proveïdors, CAE/pòlissa RC, proveïdors pendents de revisar d'OCR, albarans i devolucions.",
            "Agenda d'ordres de treball («feines actives»), vehicles, marges financers, garanties o OCR d'imatges.",
            (
                "# Logística i estoc\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Distingeix material consumible d'eines/maquinària en custòdia.\n"
                "- Per a «eines actives» o «eines en curs», mostra només les vinculades a una OT activa amb data d'avui (`activa_avui: true`); si avui n'hi ha 0, indica-ho clarament.\n"
                "- Indica sempre quantitat disponible amb la seva unitat i alerta si cau sota l'estoc mínim.\n"
                "- Quan contrastis estoc amb material necessari d'una OT, exposa el dèficit exacte.\n"
                "- Tota comanda de compra o replanificació és una proposta pendent de confirmació humana (HITL).\n\n"
                "## Errors a evitar\n"
                "- No confonguis «eines» (maquinària) amb «feines» (ordres de treball).\n"
                "- Mai afirmis que una comanda s'ha enviat al proveïdor sense confirmació humana.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_flota_despatx",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Vehicles, matrícules, vehicles lliures/en ruta, ITV, assegurances, taller, consum de combustible i proximitat GPS.",
            "Estoc de magatzem, eines manuals, pressupostos o marges econòmics.",
            (
                "# Flota i despatx\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Identifica cada vehicle per matrícula exacta, model i disponibilitat real.\n"
                "- Destaca com a alerta prioritària qualsevol ITV o assegurança caducada o pròxima a vèncer.\n"
                "- Verifica el permís de conduir requerit (C, C+E) abans de recomanar vehicles pesants.\n\n"
                "## Errors a evitar\n"
                "- No inventis matrícules, quilometratges ni coordenades GPS.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_auditoria_marge",
            ["BOSS", "ADMIN"],
            "Factures pendents de cobrar, prefactures, factures de proveïdors pendents, despesa mensual/anual/total de proveïdors, devolucions/abonaments, treballs no facturats i desviacions de marge.",
            "RESTRINGIT A DIRECCIÓ (BOSS/ADMIN). Mai activar per operaris ni enginyers.",
            (
                "# Auditoria financera i marge\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Desglossa clarament factures emeses pendents de cobrament, prefactures en esborrany, factures de proveïdor pendents de pagament i OTs tancades sense facturar.\n"
                "- En reconciliació post-obra, quantifica pressupost aprovat, cost real i desviació exacta.\n\n"
                "## Errors a evitar\n"
                "- Mai arrodoneixis imports legals ni barregis factures cobrades amb pendents.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_peritatge_camp",
            ["BOSS", "ADMIN", "ENGINYER", "OPERARI", "CAP_DE_COLLA"],
            "Auditoria de garanties d'equips o finques i redacció de memoràndums tècnics pericials (Extra Facturable vs Cost Intern).",
            "Consultes generals d'estoc, agenda o flota.",
            (
                "# Peritatge tècnic de camp\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Distingeix garantia oficial de fabricant i garantia de mà d'obra segons data d'instal·lació.\n"
                "- Presenta tot memoràndum pericial com a esborrany HITL pendent de validació tècnica.\n\n"
                "## Errors a evitar\n"
                "- No donis per coberta una garantia sense comprovar dates i antecedents reals.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_general_rag",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
            "Fitxes i historial de clients, finques, pressupostos pendents, custòdia d'eines, manuals tècnics i guies «com es fa».",
            "No usar com a primera opció quan la consulta sigui específica d'OTs d'avui, estoc, flota o facturació.",
            (
                "# Coneixement intern, clients i finques\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Separa consultes procedimentals («com es fa») de la consulta de fitxes reals de client o finca.\n"
                "- Si un client o instal·lació no té antecedents, indica-ho com a primera intervenció.\n\n"
                "## Errors a evitar\n"
                "- No barregis dades de clients amb noms similars.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_ocr_vision",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
            "Digitalització OCR d'albarans, tiquets de combustible, fitxes tècniques de vehicles i importació CSV de clients.",
            "Consultes de xat sense document ni CSV adjunt.",
            (
                "# OCR i digitalització documental\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Extreu únicament camps llegibles del document i deixa nuls els camps absents.\n"
                "- Presenta tota extracció com a esborrany HITL per a confirmació humana.\n"
                "<!-- /sevalor:base -->\n"
            ),
        ),
        (
            "subagent_client_telegram",
            ["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
            "Comunicació amb client final per Telegram: avís d'arribada de tècnic, enviament de pressupost i recepció multimèdia.",
            "Consultes internes d'oficina, magatzem o flota.",
            (
                "# Comunicació amb client (Telegram)\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Mantén un to cortès i clar sense exposar costos interns ni notes privades.\n"
                "- Demana sempre confirmació humana abans d'enviar qualsevol avís o pressupost.\n"
                "<!-- /sevalor:base -->\n"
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

    # 3 skills de context pur (`tools: []`), combinables sense eines addicionals
    bundle.append(
        (
            SkillFrontmatter(
                id="glossari_i_criteris",
                tipus="context",
                allowed_roles=["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
                trigger="Sigles internes, zones geogràfiques, horaris de guàrdia o nivells d'urgència SLA de l'empresa.",
                anti_trigger="Salutacions simples.",
                tools=[],
                assets=[],
                enabled=True,
            ),
            (
                "# Glossari intern i criteris operatius\n\n"
                "<!-- sevalor:base v1 -->\n"
                "- Defineix al bloc d'empresa les sigles, zones de ruta, horaris i nivells SLA propis.\n"
                "<!-- /sevalor:base -->\n"
            ),
        )
    )
    bundle.append(
        (
            SkillFrontmatter(
                id="seguretat_i_normativa",
                tipus="context",
                allowed_roles=["BOSS", "ADMIN", "ENGINYER", "SECRETARIA", "OPERARI", "CAP_DE_COLLA", "CAP_DE_MAGATZEM"],
                trigger="Intervencions amb risc elèctric, alçada, gasos, espais confinats o normativa sectorial (REBT, RITE, RSIF, PRL).",
                anti_trigger="Consultes purament administratives.",
                tools=[],
                assets=[],
                enabled=True,
            ),
            _VERTICAL_SAFETY_SKILL.get(
                v_key,
                (
                    "# Normativa i seguretat operativa\n\n"
                    "<!-- sevalor:base v1 -->\n"
                    "- Verifica EPIs obligatoris i consignació segura abans d'iniciar qualsevol intervenció.\n"
                    "- Documenta anomalies amb fotografia de camp abans de tancar l'OT.\n"
                    "<!-- /sevalor:base -->\n"
                ),
            ),
        )
    )
    bundle.append(
        (
            SkillFrontmatter(
                id="pressupostos_ia",
                tipus="context",
                allowed_roles=["BOSS", "ADMIN", "ENGINYER", "SECRETARIA"],
                trigger="Generació i autocompletat d'esborranys de pressupost tècnic amb autoaprenentatge d'històric, materials, eines, vehicle lliure, operari per especialitat i hores.",
                anti_trigger="Consultes generals d'agenda, estoc o factures ja emeses.",
                tools=[],
                assets=[],
                enabled=True,
            ),
            (
                "# Generació intel·ligent de pressupostos (Autoaprenentatge HITL)\n\n"
                "<!-- sevalor:base v1 -->\n"
                "## Com treballar\n"
                "- Analitza el títol i la descripció de la feina i compara'ls amb pressupostos aprovats i OTs tancades similars del disc de l'empresa.\n"
                "- Proposa només materials, eines disponibles, vehicle lliure i operari amb especialitat adequada que existeixin realment al catàleg de l'empresa.\n"
                "- Calcula les hores de mà d'obra ponderant les hores pressupostades en feines semblants i les hores reals executades en OTs tancades.\n"
                "- Redacta una justificació tècnica breu (màxim 4 línies) clara per al client i deixa sempre la proposta en revisió humana (Man-in-the-Loop).\n\n"
                "## Errors a evitar\n"
                "- Mai inventis articles, preus, eines, matrícules ni operaris inexistents.\n"
                "- No donis mai el pressupost per aprovat ni enviat sense validació humana explícita.\n"
                "<!-- /sevalor:base -->\n"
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
