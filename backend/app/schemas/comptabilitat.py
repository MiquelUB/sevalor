import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


# --- DTOs SANITITZATS PER A ENGINYERIA (RESOLUCIÓ C-05 ZERO-TRUST) ---
class ClientRiscSanititzatDTO(BaseModel):
    """Retorna únicament l'estat operatiu i el cost hora teòric, sense revelar € de deute ni IBAN."""

    client_id: uuid.UUID
    estat_risc_operatiu: str
    pot_obrir_ot_i_picking: bool
    missatge_operatiu: str


class FacturaLiniaComercialDTO(BaseModel):
    """Línia comercial d'una pre-factura o factura del client (sense costos interns PMP ni comptes PGC)."""

    id: uuid.UUID
    concepte: str
    descripcio_detall: Optional[str] = None
    quantitat: float
    preu_venda_unitari: float
    tipus_iva: float = 21.0
    tipus_recarrec_equivalencia: float = 0.0
    quota_recarrec_linia: float = 0.0
    descompte_aplicat_pct: float = 0.0
    subtotal: float
    obra_id: Optional[uuid.UUID] = None


class FacturaConsultaTecnicaDTO(BaseModel):
    """DTO comercial d'una pre-factura o factura vinculada a tasques d'un client (tots 3 rols).

    Inclou totes les dades comercials del document del client (línies, base, IVA, total, OTs)
    sense costos interns PMP, sense marges ni comptes PGC.
    """

    id: uuid.UUID
    client_id: Optional[uuid.UUID] = None
    client_nom: Optional[str] = None
    client_nif: Optional[str] = None
    exercici: Optional[int] = None
    numero_factura: int
    serie: str
    num_serie_verifactu: Optional[str] = None
    tipus_factura: str = "F1"
    tipus_rectificacio: Optional[str] = None
    data_emissio: datetime
    data_operacio: Optional[date] = None
    data_venciment: Optional[date] = None
    estat_document: str
    estat_cobrament: str = "PENDENT"
    estat_anulacio: str = "ACTIVA"
    base_imposable: float = 0.0
    quota_iva: float = 0.0
    quota_recarrec_equivalencia: float = 0.0
    import_total_verifactu: float = 0.0
    import_suplits: float = 0.0
    import_retencio: float = 0.0
    import_retencio_garantia_4308: float = 0.0
    liquid_exigible: float = 0.0
    es_inversio_subjecte_passiu: bool = False
    ordres_treball_codis: List[str] = []
    descripcions_linies: List[str] = []
    linies: List[FacturaLiniaComercialDTO] = []


FacturaConsultaClientDTO = FacturaConsultaTecnicaDTO


# --- DTOs D'EMISSIÓ DE FACTURA VERI*FACTU ---
class FacturaLiniaCreateDTO(BaseModel):
    obra_id: Optional[uuid.UUID] = None
    centre_de_cost_id: str = "CC-GENERAL"
    article_id: Optional[uuid.UUID] = None
    concepte: str
    descripcio_detall: Optional[str] = None
    compte_pgc: str = "700000"
    quantitat: Decimal = Field(gt=Decimal("0"))
    quantitat_merma: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    preu_venda_unitari: Decimal = Field(default=Decimal("0.00"))
    descompte_aplicat_pct: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("100")
    )
    tipus_iva_pct: Decimal = Field(default=Decimal("21.00"))
    tipus_recarrec_equivalencia_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))


class FacturaEmissioCreateDTO(BaseModel):
    client_id: uuid.UUID
    serie: str = "F"
    tipus_factura: str = "F1"
    tipus_rectificacio: Optional[str] = None
    data_emissio: date
    data_operacio: Optional[date] = None
    data_venciment: date
    metode_pagament: str = "TRANSFERENCIA"
    referencia_client: Optional[str] = None
    es_inversio_subjecte_passiu: bool = False
    causa_exempcio: Optional[str] = None
    mencio_legal: Optional[str] = None
    notes_factura: Optional[str] = None
    retencio_irpf_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    retencio_garantia_pct: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("20")
    )
    justificant_suplerts_pdf_path: Optional[str] = None
    factura_rectificada_id: Optional[uuid.UUID] = None
    motiu_rectificacio: Optional[str] = None
    linies: List[FacturaLiniaCreateDTO]


class FacturaLiniaDetailDTO(BaseModel):
    id: uuid.UUID
    obra_id: Optional[uuid.UUID] = None
    centre_de_cost_id: str = "CC-GENERAL"
    article_id: Optional[uuid.UUID] = None
    concepte: str
    descripcio_detall: Optional[str] = None
    compte_pgc: str = "700000"
    quantitat: float
    quantitat_merma: float = 0.0
    preu_venda_unitari: float
    descompte_aplicat_pct: float = 0.0
    tipus_iva: float = 21.0
    tipus_recarrec_equivalencia: float = 0.0
    quota_recarrec_linia: float = 0.0
    subtotal: float


class PrefacturaUpdateDTO(BaseModel):
    data_emissio: Optional[date] = None
    data_operacio: Optional[date] = None
    data_venciment: Optional[date] = None
    tipus_factura: str = "F1"
    metode_pagament: str = "TRANSFERENCIA"
    referencia_client: Optional[str] = None
    es_inversio_subjecte_passiu: bool = False
    causa_exempcio: Optional[str] = None
    mencio_legal: Optional[str] = None
    notes_factura: Optional[str] = None
    retencio_irpf_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("30"))
    retencio_garantia_pct: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("0"), le=Decimal("20")
    )
    justificant_suplerts_pdf_path: Optional[str] = None
    linies: List[FacturaLiniaCreateDTO] = Field(..., min_length=1)


class PrefacturaEmetreDTO(BaseModel):
    serie: str = Field(default="F", min_length=1, max_length=20)
    tipus_factura: Optional[str] = None
    data_emissio: Optional[date] = None
    data_operacio: Optional[date] = None
    data_venciment: Optional[date] = None
    confirmacio_humana_hitl: bool = True


class FacturaAnulacioRequestDTO(BaseModel):
    motiu: str = Field(..., min_length=3, max_length=300)
    confirmacio_humana_hitl: bool = True


class FacturaCobramentRequestDTO(BaseModel):
    estat_cobrament: str = Field(..., pattern="^(PENDENT|PARCIAL|COBRADA|IMPAGADA)$")
    import_cobrat: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"))
    data_cobrament_real: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=500)


class FacturaProveidorPagamentRequestDTO(BaseModel):
    estat_pagament: str = Field(..., pattern="^(PAGADA|PARCIAL|PENDENT)$")
    import_pagat: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"))
    data_pagament_real: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=500)


class FacturaProveidorLiniaDTO(BaseModel):
    referencia: Optional[str] = None
    nom: str
    tipus: str = "MATERIAL"
    quantitat: Decimal = Decimal("0.00")
    preu_unitari: Decimal = Decimal("0.00")
    descompte_percent: Decimal = Decimal("0.00")
    import_net: Decimal = Decimal("0.00")


class FacturaProveidorResponseDTO(BaseModel):
    id: uuid.UUID
    proveidor_id: uuid.UUID
    proveidor_codi: Optional[str] = None
    proveidor_nom: str
    proveidor_nif: Optional[str] = None
    numero_factura: str
    data_factura: date
    data_venciment: Optional[date] = None
    data_pagament_real: Optional[date] = None
    base_imposable: Decimal
    quota_iva: Decimal
    total: Decimal
    import_pagat: Decimal
    import_pendent: Decimal
    pagada: bool
    estat: str
    estat_pagament: str
    estat_conciliacio: str
    es_recc_passiu_4729: bool = False
    albara_numero: Optional[str] = None
    albarans_vinculats: List[str] = Field(default_factory=list)
    te_pdf: bool = False
    vencuda: bool = False
    linies: List[FacturaProveidorLiniaDTO] = Field(default_factory=list)


# --- DTOs DE LES 6 MILLORES I SUITE ECONÒMICA ---
class WIPItemDTO(BaseModel):
    ordre_treball_id: uuid.UUID
    codi_ot: str
    titol_ot: Optional[str] = None
    client_id: uuid.UUID
    client_nom: Optional[str] = None
    estat_ot: Optional[str] = None
    hores_imputades: Decimal = Decimal("0.00")
    preu_hora_aplicat: Decimal = Decimal("0.00")
    pvp_materials: Decimal = Decimal("0.00")
    dies_en_wip: int
    valor_wip_pvp: Decimal
    cost_wip_avancat: Decimal
    es_wip_envellit_alerta: bool


class WIPControlResponseDTO(BaseModel):
    total_wip_valorat_pvp: Decimal
    total_cost_wip_avancat: Decimal
    nombre_ots_en_wip: int
    nombre_ots_envellides_critiques: int
    items: List[WIPItemDTO]


class RetencioGarantiaDTO(BaseModel):
    id: uuid.UUID
    tipus: str
    factura_client_id: Optional[uuid.UUID] = None
    import_retingut: Decimal
    data_retencio: date
    data_venciment_garantia: date
    dies_fins_venciment: int
    estat: str
    alerta_venciment_proper: bool


class OverrideRiscRequestDTO(BaseModel):
    motiu: str = Field(min_length=5, max_length=500)


class Art80ReclamacioRequestDTO(BaseModel):
    justificant_notarial_path: str = Field(min_length=3, max_length=500)


class Art80ItemDTO(BaseModel):
    factura_id: uuid.UUID
    numero_factura: int
    serie: str
    client_id: uuid.UUID
    data_emissio: date
    data_limit_art80: date
    base_imposable: Decimal
    quota_iva: Decimal
    dies_impagada: int
    estat_art80: str


class TiquetAuditoriaRequestDTO(BaseModel):
    accio: str  # APROVAT, REBUTJAT
    custodia_paper_confirmada: Optional[bool] = None
    ordre_treball_id: Optional[uuid.UUID] = None
    desblocatge_targeta_vehicle: bool = True
    nif_emissor: Optional[str] = None
    nif_comprador: Optional[str] = None
    import_total: Optional[Decimal] = None
    desglose_carburant_eur: Optional[Decimal] = None
    desglose_adblue_eur: Optional[Decimal] = None


class TiquetDespesaResponseDTO(BaseModel):
    id: uuid.UUID
    categoria: str
    usuari_id: uuid.UUID
    vehicle_id: Optional[uuid.UUID] = None
    ordre_treball_id: Optional[uuid.UUID] = None
    data_tiquet: date
    nif_emissor: Optional[str] = None
    nif_comprador: Optional[str] = None
    rao_social: Optional[str] = None
    base_imposable: Decimal
    iva_pct: Decimal
    quota_iva: Decimal
    import_total: Decimal
    subcompte_pgc: str = "629000"
    estat_aprovacio: str
    estat_fiscal: str
    requereix_aprovacio_boss: bool
    custodia_paper_confirmada: bool
    nom_fitxer_visible: Optional[str] = None


class OTDesglossamentCostosDTO(BaseModel):
    materials_picking_pmp_eur: float
    mermes_imputades_eur: float
    tiquets_camp_ocr_eur: float
    ma_obra_real_eur: float
    flota_real_eur: float


class OTCostMargeDTO(BaseModel):
    ordre_treball_id: str
    codi: Optional[str] = None
    titol: Optional[str] = None
    ingressos_nets_eur: float
    desglossament_costos: OTDesglossamentCostosDTO
    cost_total_real_eur: float
    marge_brut_eur: float
    marge_brut_pct: float
    alerta_desviacio_marge: bool


class DespesaFixaCreateDTO(BaseModel):
    concepte: str = Field(..., min_length=2, max_length=255)
    categoria: str = Field(
        ...,
        pattern="^(LLOGUER|SUBMINISTRAMENTS|ASSEGURANCES|GESTORIA|SOFTWARE|ALTRES)$",
    )
    import_base: Decimal = Field(..., gt=Decimal("0.00"))
    quota_iva: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    periodicitat: str = Field(default="MENSUAL", pattern="^(MENSUAL|TRIMESTRAL|ANUAL)$")
    dia_carrec: int = Field(default=5, ge=1, le=28)
    actiu: bool = True


class DespesaFixaUpdateDTO(BaseModel):
    concepte: Optional[str] = Field(default=None, min_length=2, max_length=255)
    categoria: Optional[str] = Field(
        default=None,
        pattern="^(LLOGUER|SUBMINISTRAMENTS|ASSEGURANCES|GESTORIA|SOFTWARE|ALTRES)$",
    )
    import_base: Optional[Decimal] = Field(default=None, gt=Decimal("0.00"))
    quota_iva: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"))
    periodicitat: Optional[str] = Field(default=None, pattern="^(MENSUAL|TRIMESTRAL|ANUAL)$")
    dia_carrec: Optional[int] = Field(default=None, ge=1, le=28)
    actiu: Optional[bool] = None


class DespesaFixaResponseDTO(BaseModel):
    id: uuid.UUID
    concepte: str
    categoria: str
    import_base: Decimal
    quota_iva: Decimal
    periodicitat: str
    import_mensual_normalitzat: Decimal
    iva_mensual_normalitzat: Decimal
    dia_carrec: int
    actiu: bool
    created_at: datetime


class DespesaComptableDTO(BaseModel):
    id: uuid.UUID
    ordre_treball_id: Optional[uuid.UUID] = None
    tiquet_id: Optional[uuid.UUID] = None
    merma_id: Optional[uuid.UUID] = None
    concepte: str
    subcompte: str
    base_imposable: Decimal
    quota_iva: Decimal
    import_total: Decimal
    estat: str
    origen: str
    created_at: datetime


class Norma43ConciliarRequestDTO(BaseModel):
    contingut_c43: str = Field(min_length=10)
    confirmar_conciliacio_hitl: bool = False


class Norma43MovimentDTO(BaseModel):
    data_operacio: date
    concepte: str
    import_moviment: Decimal
    saldo_resultant: Decimal
    huella_sha256: str
    duplicat_rebutjat: bool = False
    factura_suggerida_id: Optional[uuid.UUID] = None


class OperariCostEfectiuDTO(BaseModel):
    usuari_id: uuid.UUID
    nom_complet: str
    cost_hora_referencia: Decimal
    salari_brut_i_ss_visible: Optional[str]  # "***" per a Secretaria si és Alta Direcció
    hores_fitxades_mes: Decimal
    hores_imputades_ot_mes: Decimal
    ratio_eficiencia_pct: Decimal
    cost_hora_efectiu_mensual: Optional[Decimal]
    alerta_improductivitat: bool


class ContracteMRRAuditoriaDTO(BaseModel):
    contracte_id: uuid.UUID
    codi_contracte: str
    client_id: uuid.UUID
    quota_mensual_mrr: Decimal
    cost_real_ots_periode: Decimal
    marge_net_contracte: Decimal
    sinistralitat_pct: Decimal
    semafor: str  # RENDIBLE, ALERTA_EROSIO, DEFICITARI_CRITIC


class AlertaErosioMargeDTO(BaseModel):
    article_id: uuid.UUID
    referencia: str
    nom: str
    preu_cost_mitja: Decimal
    preu_cost_ultim: Decimal
    preu_venda_tarifa: Decimal
    marge_actual_pct: Decimal
    llindar_minim_pct: Decimal


class DashboardEconomicResponseDTO(BaseModel):
    # Bloc A: P&L i Break-Even
    facturacio_neta: Decimal
    cost_directe_obra: Decimal
    marge_brut_eur: Decimal
    marge_brut_pct: Decimal
    despeses_fixes_estructura: Decimal
    ebitda_operatiu_eur: Decimal
    ebitda_operatiu_pct: Decimal
    break_even_facturacio_necessaria: Decimal
    break_even_assolit: bool

    # Bloc B: Marges de Producte i Estoc
    alertes_erosio_marge: List[AlertaErosioMargeDTO]
    capital_immobilitzat_90d_eur: Decimal

    # Bloc C: Tresoreria 30/60/90d i Guardacaixa IVA
    cash_flow_operatiu_real: Decimal
    burn_rate_mes_seguent: Decimal
    guardacaixa_fiscal_iva_303: Decimal
    projeccio_tresoreria_30d: Decimal
    projeccio_tresoreria_60d: Decimal
    projeccio_tresoreria_90d: Decimal
    dso_dies_mitjana_cobrament: Decimal
    aging_impagats: Dict[str, Decimal]
    total_retencions_garantia_4308_excloses_aging: Decimal

    # Bloc D & E: Flota, MRR i Risc Pareto
    cost_flota_eur_km_mitja: Decimal
    mrr_mensual_actiu: Decimal
    cobertura_estructura_mrr_pct: Decimal
    alerta_concentracio_pareto_25pct: bool
    waterfall_mensual: Dict[str, Decimal]
    evolucio_12m: List[Dict[str, object]]
    marges_per_vertical: List[Dict[str, object]]

    # Bloc F: Compres i Pagaments a Proveïdors (només factures són pagables; albarans pendents de facturar)
    compres_proveidors_facturades_eur: Decimal = Decimal("0.00")
    pagat_proveidors_eur: Decimal = Decimal("0.00")
    pendent_pagament_proveidors_eur: Decimal = Decimal("0.00")
    albarans_pendents_facturar_eur: Decimal = Decimal("0.00")
    num_factures_proveidors_pendents: int = 0
