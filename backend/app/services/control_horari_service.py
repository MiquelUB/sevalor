"""Servei de Control Horari (RDL 8/2019): càlcul d'hores reals i exportació PDF mensual."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

TZ_LOCAL = ZoneInfo("Europe/Madrid")
JORNADA_ORDINARIA_MAX_HORES = 8.0


def calcular_hores_jornada(
    hora_inici: Optional[datetime],
    hora_fi: Optional[datetime],
) -> Tuple[float, float]:
    """Calcula hores ordinàries (fins a 8h) i extraordinàries (>8h) a partir d'inici i fi reals."""
    if not hora_inici or not hora_fi:
        return 0.0, 0.0

    inici_utc = (
        hora_inici.replace(tzinfo=timezone.utc)
        if hora_inici.tzinfo is None
        else hora_inici.astimezone(timezone.utc)
    )
    fi_utc = (
        hora_fi.replace(tzinfo=timezone.utc)
        if hora_fi.tzinfo is None
        else hora_fi.astimezone(timezone.utc)
    )
    segons = max(0.0, (fi_utc - inici_utc).total_seconds())
    total_hores = round(segons / 3600.0, 2)
    ordinaries = round(min(total_hores, JORNADA_ORDINARIA_MAX_HORES), 2)
    extraordinaries = round(max(0.0, total_hores - JORNADA_ORDINARIA_MAX_HORES), 2)
    return ordinaries, extraordinaries


def resoldre_hores_reals_registre(
    hora_inici: Optional[datetime],
    hora_fi: Optional[datetime],
    hores_ordinaries_db: Optional[float],
    hores_extraordinaries_db: Optional[float],
) -> Tuple[float, float]:
    """Retorna hores reals: si la BD té 0/0 però hi ha inici i fi, les calcula al vol."""
    ord_db = float(hores_ordinaries_db or 0.0)
    ext_db = float(hores_extraordinaries_db or 0.0)
    if (ord_db > 0.0 or ext_db > 0.0) or not hora_inici or not hora_fi:
        return round(ord_db, 2), round(ext_db, 2)
    return calcular_hores_jornada(hora_inici, hora_fi)


def _format_hora_local(dt: Optional[datetime]) -> str:
    if not dt:
        return "--:--"
    dt_tz = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    return dt_tz.astimezone(TZ_LOCAL).strftime("%H:%M")


def generar_pdf_control_horari_mensual(
    *,
    empresa_nom: str,
    empresa_nif: str,
    mes: str,
    filtre_rol: Optional[str],
    filtre_usuari_nom: Optional[str],
    registres: List[Dict[str, Any]],
    resum: Dict[str, Any],
) -> bytes:
    """Genera el PDF oficial mensual de Control Horari (RDL 8/2019) amb ReportLab."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"Control Horari {mes} - {empresa_nom}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TitleCH",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=15,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    sub_style = ParagraphStyle(
        "SubCH",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        textColor=colors.HexColor("#475569"),
        spaceAfter=2,
    )
    cell_style = ParagraphStyle(
        "CellCH",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        textColor=colors.HexColor("#0f172a"),
        leading=10,
    )

    elements: List[Any] = []
    elements.append(Paragraph(f"Registre Oficial de Control Horari — {mes}", title_style))
    elements.append(
        Paragraph(
            f"<b>Empresa:</b> {empresa_nom} &nbsp;|&nbsp; <b>NIF:</b> {empresa_nif or 'No indicat'} "
            f"&nbsp;|&nbsp; <b>Filtre Rol:</b> {filtre_rol or 'Tots'} "
            f"&nbsp;|&nbsp; <b>Treballador:</b> {filtre_usuari_nom or 'Tots'}",
            sub_style,
        )
    )
    elements.append(
        Paragraph(
            f"Document generat el {datetime.now(TZ_LOCAL).strftime('%d/%m/%Y %H:%M')} "
            "en compliment del RDL 8/2019 de registre diari de jornada laboral.",
            sub_style,
        )
    )
    elements.append(Spacer(1, 4 * mm))

    # Taula resum KPI
    resum_data = [
        [
            "Treballadors amb registre",
            "Total fitxatges",
            "Hores ordinàries",
            "Hores extraordinàries",
            "Total hores del mes",
        ],
        [
            str(resum.get("total_treballadors", 0)),
            str(resum.get("total_registres", 0)),
            f"{float(resum.get('total_hores_ordinaries', 0.0)):.2f} h",
            f"{float(resum.get('total_hores_extraordinaries', 0.0)):.2f} h",
            f"{float(resum.get('total_hores', 0.0)):.2f} h",
        ],
    ]
    resum_table = Table(resum_data, colWidths=[52 * mm, 45 * mm, 55 * mm, 55 * mm, 60 * mm])
    resum_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 8.5),
                ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#f8fafc")),
                ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 1), (-1, 1), 10),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(resum_table)
    elements.append(Spacer(1, 5 * mm))

    # Taula detallada de registres
    headers = [
        "Data",
        "Treballador",
        "Rol",
        "Entrada",
        "Sortida",
        "H. Ord.",
        "H. Ext.",
        "Total",
        "Origen",
        "Estat",
    ]
    rows: List[List[Any]] = [headers]

    if not registres:
        rows.append(
            [
                "—",
                Paragraph("Sense registres de jornada per als filtres seleccionats.", cell_style),
                "—",
                "—",
                "—",
                "0.00",
                "0.00",
                "0.00",
                "—",
                "—",
            ]
        )
    else:
        for r in registres:
            h_inici = r.get("hora_inici_dt")
            h_fi = r.get("hora_fi_dt")
            h_ord = float(r.get("hores_ordinaries", 0.0))
            h_ext = float(r.get("hores_extraordinaries", 0.0))
            h_tot = round(h_ord + h_ext, 2)
            origen = "GPS Camp" if r.get("geolocalitzacio_inici") else "Oficina"
            rows.append(
                [
                    str(r.get("data_jornada", "")),
                    Paragraph(str(r.get("usuari_nom", "")), cell_style),
                    str(r.get("usuari_rol", "")),
                    _format_hora_local(h_inici),
                    _format_hora_local(h_fi) if h_fi else "En curs",
                    f"{h_ord:.2f}h",
                    f"{h_ext:.2f}h",
                    f"{h_tot:.2f}h",
                    origen,
                    str(r.get("estat", "")),
                ]
            )

    detail_table = Table(
        rows,
        colWidths=[
            24 * mm,
            62 * mm,
            30 * mm,
            20 * mm,
            20 * mm,
            20 * mm,
            20 * mm,
            21 * mm,
            24 * mm,
            26 * mm,
        ],
        repeatRows=1,
    )
    detail_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 8),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("ALIGN", (0, 0), (0, -1), "CENTER"),
                ("ALIGN", (3, 0), (9, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    elements.append(detail_table)

    doc.build(elements)
    return buffer.getvalue()
