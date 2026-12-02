import html
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.operari_pwa.identificacio import construir_validacions_reals_operari
from app.core.db import get_db
from app.models.models import Empresa, Usuari

router = APIRouter(prefix="/public", tags=["Validació Pública (CAE / Inspectoria)"])


@router.get("/identificacio/{operari_id}")
async def get_identificacio_operari(
    operari_id: uuid.UUID,
    request: Request,
    format: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Endpoint PÚBLIC per validar l'acreditació real de l'operari i l'empresa (Zero Mock Data)."""
    res_role = await db.execute(text("SELECT current_user;"))
    current_role = res_role.scalar()

    await db.execute(text("RESET ROLE;"))
    try:
        stmt = select(Usuari).where(Usuari.id == operari_id)
        operari = (await db.execute(stmt)).scalars().first()
        if not operari:
            raise HTTPException(status_code=404, detail="Operari no trobat o no acreditat")

        stmt_emp = select(Empresa).where(Empresa.id == operari.empresa_id)
        empresa = (await db.execute(stmt_emp)).scalars().first()
        if not empresa:
            raise HTTPException(status_code=404, detail="Empresa no trobada")

        validacions, te_alta_ss = await construir_validacions_reals_operari(
            db, empresa.id, operari
        )
    finally:
        if current_role:
            await db.execute(text(f'SET ROLE "{current_role}";'))

    nom_operari = f"{operari.nom or ''} {operari.cognoms or ''}".strip()
    nif_operari = operari.nif or ""

    accept_header = request.headers.get("accept", "")
    if format == "json" or "application/json" in accept_header:
        return JSONResponse(
            content={
                "operari_id": str(operari.id),
                "nom": operari.nom,
                "cognoms": operari.cognoms or "",
                "nom_complet": nom_operari,
                "nif": nif_operari,
                "rol": operari.rol,
                "estat": operari.estat or "ACTIU",
                "empresa": {
                    "id": str(empresa.id),
                    "nom": empresa.nom,
                    "nif": empresa.nif,
                    "adreca": empresa.adreca,
                },
                "alta_seguretat_social": te_alta_ss,
                "validacions": [v.model_dump() for v in validacions],
            }
        )

    nom_esc = html.escape(nom_operari)
    nif_esc = html.escape(nif_operari)
    rol_esc = html.escape(operari.rol or "")
    emp_nom_esc = html.escape(empresa.nom or "")
    emp_nif_html = (
        f'<div class="value-sub">CIF: <strong>{html.escape(empresa.nif)}</strong></div>'
        if empresa.nif
        else ""
    )
    emp_adreca_html = (
        f'<div class="value-sub">{html.escape(empresa.adreca)}</div>' if empresa.adreca else ""
    )
    nif_line = f"DNI/NIF: <strong>{nif_esc}</strong> &nbsp;·&nbsp; " if nif_esc else ""

    if validacions:
        items_html = "".join(
            (
                "<li>"
                f"<span>{html.escape(v.titol)}</span>"
                f'<span class="check-status {"expired" if not v.vigent else ""}">{html.escape(v.estat)}</span>'
                "</li>"
            )
            for v in validacions
        )
        validacions_section = f"""
            <div class="section">
                <div class="label">Documentació Acreditada</div>
                <ul class="check-list">{items_html}</ul>
            </div>
        """
    else:
        validacions_section = """
            <div class="section">
                <div class="label">Documentació Acreditada</div>
                <div class="empty-box">Sense documentació CAE acreditada registrada encara.</div>
            </div>
        """

    badge_text = (
        "Acreditació CAE Verificada" if validacions else "Identificació d'Operari Actiu"
    )

    html_content = f"""
    <!DOCTYPE html>
    <html lang="ca">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Acreditació Professional CAE · {nom_esc}</title>
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background-color: #0f172a; color: #1e293b; padding: 16px; display: flex; justify-content: center; align-items: center; min-height: 100vh; margin: 0; box-sizing: border-box; }}
            .card {{ width: 100%; max-width: 420px; background: #ffffff; border-radius: 24px; padding: 28px 22px; box-shadow: 0 25px 50px -12px rgba(0,0,0,0.35); border-top: 8px solid #10b981; }}
            .header {{ text-align: center; margin-bottom: 22px; }}
            .badge-top {{ display: inline-flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: 9999px; font-size: 0.75rem; font-weight: 800; background-color: #ecfdf5; color: #047857; text-transform: uppercase; letter-spacing: 0.05em; border: 1px solid #a7f3d0; margin-bottom: 12px; }}
            .dot {{ width: 8px; height: 8px; background-color: #10b981; border-radius: 50%; }}
            h1 {{ color: #0f172a; font-size: 1.3rem; font-weight: 800; margin: 0; }}
            .subtitle {{ font-size: 0.8rem; color: #64748b; margin-top: 4px; }}
            .section {{ margin-bottom: 18px; border-bottom: 1px solid #f1f5f9; padding-bottom: 16px; }}
            .section:last-child {{ border-bottom: none; padding-bottom: 0; margin-bottom: 0; }}
            .label {{ font-size: 0.7rem; color: #64748b; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 4px; }}
            .value {{ font-size: 1.15rem; font-weight: 700; color: #0f172a; }}
            .value-sub {{ font-size: 0.85rem; color: #475569; font-weight: 500; margin-top: 3px; }}
            .check-list {{ list-style-type: none; padding: 0; margin: 8px 0 0 0; }}
            .check-list li {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 0.85rem; color: #1e293b; margin-bottom: 8px; font-weight: 500; padding: 8px 12px; background: #f8fafc; border-radius: 10px; border: 1px solid #e2e8f0; }}
            .check-status {{ font-size: 0.72rem; font-weight: 700; color: #059669; background: #ecfdf5; padding: 2px 8px; border-radius: 6px; white-space: nowrap; }}
            .check-status.expired {{ color: #dc2626; background: #fef2f2; }}
            .empty-box {{ font-size: 0.82rem; color: #64748b; background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 10px; padding: 12px; text-align: center; margin-top: 8px; }}
            .footer {{ text-align: center; font-size: 0.7rem; color: #94a3b8; margin-top: 22px; text-transform: uppercase; letter-spacing: 0.05em; }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="header">
                <div class="badge-top">
                    <span class="dot"></span>
                    {badge_text}
                </div>
                <h1>Identificació Professional</h1>
                <p class="subtitle">Validació Oficial de Coordinació d'Activitats Empresarials</p>
            </div>

            <div class="section">
                <div class="label">Treballador</div>
                <div class="value">{nom_esc}</div>
                <div class="value-sub">{nif_line}Rol: {rol_esc}</div>
            </div>

            <div class="section">
                <div class="label">Empresa</div>
                <div class="value">{emp_nom_esc}</div>
                {emp_nif_html}
                {emp_adreca_html}
            </div>

            {validacions_section}

            <div class="footer">
                Certificat per<br/>
                <strong style="color: #475569; font-size: 0.8rem; margin-top: 4px; display: inline-block;">Sevalor Suite · UE</strong>
            </div>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)
