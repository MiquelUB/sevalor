"""Endpoint per a l'Acreditació Digital i Targeta CAE de l'Operari (/operari/identificacio).

Zero Mock Data:
- Totes les validacions documentals provenen exclusivament de dades reals en base de dades
  (`usuaris`, `documents_cae_rc`) i de la documentació real de l'operari al disc sobirà
  (`documents_operaris`).
- Si un document o certificat no existeix, NO s'inventa ni s'anomena.
"""

import uuid
from datetime import date
from typing import Any, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_with_tenant_context
from app.core.operari_access import PWA_MODE_FULL, OperariPwaAccess, require_operari_pwa_fitxatge
from app.core.security import get_current_user_id
from app.models.models import DocumentCAERC, Empresa, Usuari
from app.services.sovereign_storage import SovereignStorageGateway

router = APIRouter(
    prefix="/operari",
    tags=["Operari Identificació & CAE"],
    dependencies=[Depends(require_operari_pwa_fitxatge)],
)

_ETIQ_TIPUS_DOC: dict[str, str] = {
    "ALTA_SS": "Alta Seguretat Social",
    "SEGURETAT_SOCIAL": "Alta Seguretat Social",
    "ITA": "Informe Treballadors en Alta (ITA)",
    "RNT": "Relació Nominal de Treballadors (RNT)",
    "CERTIFICAT_MEDIC": "Certificat Mèdic d'Aptitud",
    "APTITUD_MEDICA": "Certificat Mèdic d'Aptitud",
    "RECONOCIMIENTO_MEDICO": "Certificat Mèdic d'Aptitud",
    "PRL": "Certificat de Formació PRL",
    "CERTIFICAT_PRL": "Certificat de Formació PRL",
    "EPI": "Lliurament d'EPIs Homologats",
    "EPIS": "Lliurament d'EPIs Homologats",
    "RC": "Assegurança RC Empresarial",
    "ASSEGURANCA_RC": "Assegurança RC Empresarial",
    "POLISSA_RC": "Assegurança RC Empresarial",
    "CARNET_CONDUIR": "Carnet de Conduir",
    "CAP": "Certificat d'Aptitud Professional (CAP)",
    "DNI": "Document Nacional d'Identitat (DNI/NIE)",
    "NIE": "Document Nacional d'Identitat (DNI/NIE)",
    "CONTRACTE": "Contracte Laboral",
}


class ValidacioDocumentalItem(BaseModel):
    titol: str
    estat: str
    vigent: bool
    descripcio: Optional[str] = None
    data_caducitat: Optional[str] = None


class EmpresaCaeResponse(BaseModel):
    id: uuid.UUID
    nom: str
    nif: Optional[str] = None
    adreca: Optional[str] = None


class IdentificacioOperariResponse(BaseModel):
    operari_id: uuid.UUID
    nom: str
    cognoms: Optional[str] = ""
    nom_complet: str
    nif: str
    rol: str
    pwa_mode: str = PWA_MODE_FULL
    effective_role: str = "CAP_DE_COLLA"
    has_assigned_ot: bool = False
    is_solo_on_ot: bool = False
    estat: str
    alta_seguretat_social: bool
    empresa: EmpresaCaeResponse
    public_url: str
    validacions: List[ValidacioDocumentalItem]


def _format_tipus_document(raw: str) -> str:
    norm = raw.strip().upper().replace(" ", "_").replace("-", "_")
    if norm in _ETIQ_TIPUS_DOC:
        return _ETIQ_TIPUS_DOC[norm]
    for clau, etiqueta in _ETIQ_TIPUS_DOC.items():
        if clau in norm:
            return etiqueta
    return raw.strip().replace("_", " ").title()


async def construir_validacions_reals_operari(
    db: AsyncSession,
    empresa_id: uuid.UUID,
    operari: Usuari,
) -> Tuple[List[ValidacioDocumentalItem], bool]:
    """Construeix exclusivament les validacions acreditades per documentació real existent."""
    avui = date.today()
    validacions: List[ValidacioDocumentalItem] = []
    vistos: set[str] = set()
    te_alta_ss = False

    def _afegir(item: ValidacioDocumentalItem) -> None:
        clau = item.titol.strip().lower()
        if clau in vistos:
            return
        vistos.add(clau)
        validacions.append(item)

    # 1. Certificat PRL real registrat a la fitxa de l'operari
    if operari.prl_certificat_vigencia is not None:
        vigent_prl = operari.prl_certificat_vigencia >= avui
        _afegir(
            ValidacioDocumentalItem(
                titol="Certificat de Formació PRL",
                estat="VIGENT" if vigent_prl else "CADUCAT",
                vigent=vigent_prl,
                data_caducitat=operari.prl_certificat_vigencia.isoformat(),
                descripcio=f"Vigència acreditada fins al {operari.prl_certificat_vigencia.strftime('%d/%m/%Y')}",
            )
        )

    # 2. Carnet de conduir real amb caducitat acreditada
    if operari.carnet_caducitat is not None:
        vigent_carnet = operari.carnet_caducitat >= avui
        cat = (operari.carnet_conduir or "B").strip()
        _afegir(
            ValidacioDocumentalItem(
                titol=f"Carnet de Conduir ({cat})",
                estat="VIGENT" if vigent_carnet else "CADUCAT",
                vigent=vigent_carnet,
                data_caducitat=operari.carnet_caducitat.isoformat(),
                descripcio=f"Permís {cat} vigent fins al {operari.carnet_caducitat.strftime('%d/%m/%Y')}",
            )
        )

    # 3. Documents CAE / RC reals validats a PostgreSQL (`documents_cae_rc`)
    stmt_cae = (
        select(DocumentCAERC)
        .where(
            DocumentCAERC.empresa_id == empresa_id,
            DocumentCAERC.estat == "VALIDAT",
        )
        .order_by(DocumentCAERC.data_caducitat.desc())
    )
    docs_cae = (await db.execute(stmt_cae)).scalars().all()
    for doc in docs_cae:
        tipus_raw = (doc.tipus_document or "").strip()
        if not tipus_raw:
            continue
        vigent_doc = doc.data_caducitat >= avui if doc.data_caducitat else True
        titol = _format_tipus_document(tipus_raw)
        if any(k in tipus_raw.upper() for k in ("ALTA_SS", "SEGURETAT_SOCIAL", "ITA", "RNT")):
            te_alta_ss = te_alta_ss or vigent_doc
        _afegir(
            ValidacioDocumentalItem(
                titol=titol,
                estat="VIGENT" if vigent_doc else "CADUCAT",
                vigent=vigent_doc,
                data_caducitat=doc.data_caducitat.isoformat() if doc.data_caducitat else None,
                descripcio=(
                    f"Documentació acreditada fins al {doc.data_caducitat.strftime('%d/%m/%Y')}"
                    if doc.data_caducitat
                    else "Documentació validada"
                ),
            )
        )

    # 4. Documents reals pujats de l'operari al disc dur sobirà (`documents_operaris`)
    try:
        docs_disc: List[dict[str, Any]] = await SovereignStorageGateway.llegir_entitats_json(
            db, empresa_id, "documents_operaris", timeout=4.0
        )
    except Exception:
        docs_disc = []

    op_id_str = str(operari.id)
    op_nif_norm = (operari.nif or "").strip().upper()

    for d in docs_disc:
        if not isinstance(d, dict):
            continue
        match_id = str(d.get("operari_id") or "") == op_id_str
        match_nif = bool(op_nif_norm) and str(d.get("nif_detectat") or "").strip().upper() == op_nif_norm
        if not (match_id or match_nif):
            continue

        tipus_d = str(d.get("tipus_document") or "").strip()
        if tipus_d:
            titol_d = _format_tipus_document(tipus_d)
            if any(k in tipus_d.upper() for k in ("ALTA_SS", "SEGURETAT_SOCIAL", "ITA", "RNT")):
                te_alta_ss = True
            nom_orig = str(d.get("nom_fitxer_original") or "").strip()
            _afegir(
                ValidacioDocumentalItem(
                    titol=titol_d,
                    estat="ACREDITAT",
                    vigent=True,
                    descripcio=f"Document registrat: {nom_orig}" if nom_orig else "Document registrat",
                )
            )

        if d.get("te_cap_vigent"):
            _afegir(
                ValidacioDocumentalItem(
                    titol="Certificat d'Aptitud Professional (CAP)",
                    estat="VIGENT",
                    vigent=True,
                    descripcio="Certificat CAP acreditat a l'expedient documental",
                )
            )

        certs_prl = d.get("certificats_prl")
        if isinstance(certs_prl, list):
            for cert in certs_prl:
                cert_str = str(cert or "").strip()
                if cert_str:
                    _afegir(
                        ValidacioDocumentalItem(
                            titol=f"Formació PRL: {cert_str}",
                            estat="ACREDITADA",
                            vigent=True,
                            descripcio="Certificat acreditat a la documentació de l'operari",
                        )
                    )

    return validacions, te_alta_ss


@router.get("/identificacio", response_model=IdentificacioOperariResponse)
async def get_meva_identificacio(
    request: Request,
    db: AsyncSession = Depends(get_db_with_tenant_context),
) -> IdentificacioOperariResponse:
    """Retorna les dades reals d'identificació professional i CAE de l'operari autenticat."""
    empresa_id_str = getattr(request.state, "empresa_id", None)
    if not empresa_id_str or empresa_id_str == "undefined":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No autenticat")

    empresa_id = uuid.UUID(empresa_id_str)
    usuari_id_str = get_current_user_id(request)
    usuari_id = uuid.UUID(usuari_id_str)

    stmt_u = select(Usuari).where(
        Usuari.id == usuari_id,
        Usuari.empresa_id == empresa_id,
    )
    operari = (await db.execute(stmt_u)).scalars().first()
    if not operari:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Operari no trobat o no associat a aquesta empresa",
        )

    stmt_e = select(Empresa).where(Empresa.id == empresa_id)
    empresa = (await db.execute(stmt_e)).scalars().first()
    if not empresa:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Empresa no trobada",
        )

    validacions, te_alta_ss = await construir_validacions_reals_operari(db, empresa_id, operari)

    proto = request.headers.get("x-forwarded-proto", "https" if request.url.is_secure else "http")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "localhost:3000"
    public_url = f"{proto}://{host}/api/v1/public/identificacio/{operari.id}"

    nom_complet = f"{operari.nom or ''} {operari.cognoms or ''}".strip()
    nif_operari = operari.nif or ""

    access: Optional[OperariPwaAccess] = getattr(request.state, "operari_pwa_access", None)

    return IdentificacioOperariResponse(
        operari_id=operari.id,
        nom=operari.nom,
        cognoms=operari.cognoms or "",
        nom_complet=nom_complet,
        nif=nif_operari,
        rol=operari.rol,
        pwa_mode=access.pwa_mode if access else PWA_MODE_FULL,
        effective_role=(access.effective_role or "OPERARI_FITXATGE") if access else "CAP_DE_COLLA",
        has_assigned_ot=access.has_assigned_ot if access else False,
        is_solo_on_ot=access.is_solo_on_ot if access else False,
        estat=operari.estat or "ACTIU",
        alta_seguretat_social=te_alta_ss,
        empresa=EmpresaCaeResponse(
            id=empresa.id,
            nom=empresa.nom,
            nif=empresa.nif,
            adreca=empresa.adreca,
        ),
        public_url=public_url,
        validacions=validacions,
    )
