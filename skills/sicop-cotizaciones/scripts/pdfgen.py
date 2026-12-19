"""PDF generation (reportlab): one report per opportunity + daily / weekly summary reports."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

import db
from common import (CONFIG, PDF_DIR, PRE_PRESENTACION, REPORT_DIR, fmt_dt, fmt_money, now_cr, now_iso,
                    parse_dt, slug)

# ---------------------------------------------------------------- fonts & styles
FONT, FONT_B = "Helvetica", "Helvetica-Bold"
for regular, bold in (("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
                      ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
    if Path(regular).exists() and Path(bold).exists():
        pdfmetrics.registerFont(TTFont("Body", regular))
        pdfmetrics.registerFont(TTFont("Body-Bold", bold))
        FONT, FONT_B = "Body", "Body-Bold"
        break

NAVY = colors.HexColor("#14304F")
TEAL = colors.HexColor("#0F7B83")
INK = colors.HexColor("#1F2933")
MUTED = colors.HexColor("#5B6770")
LINE = colors.HexColor("#D5DCE2")
SOFT = colors.HexColor("#F2F5F8")
AMBER_BG = colors.HexColor("#FFF4DB")
AMBER = colors.HexColor("#8A5A00")
GREEN = colors.HexColor("#1E7B45")
RED = colors.HexColor("#A3302A")

S = {
    "title": ParagraphStyle("title", fontName=FONT_B, fontSize=16, leading=20, textColor=NAVY, spaceAfter=4),
    "subtitle": ParagraphStyle("subtitle", fontName=FONT, fontSize=9.5, leading=12, textColor=MUTED, spaceAfter=8),
    "h2": ParagraphStyle("h2", fontName=FONT_B, fontSize=11.5, leading=14, textColor=NAVY, spaceBefore=10, spaceAfter=4),
    "body": ParagraphStyle("body", fontName=FONT, fontSize=9.2, leading=12.4, textColor=INK, alignment=TA_LEFT),
    "small": ParagraphStyle("small", fontName=FONT, fontSize=8, leading=10, textColor=MUTED),
    "cell": ParagraphStyle("cell", fontName=FONT, fontSize=8.4, leading=10.4, textColor=INK),
    "cellb": ParagraphStyle("cellb", fontName=FONT_B, fontSize=8.4, leading=10.4, textColor=INK),
    "th": ParagraphStyle("th", fontName=FONT_B, fontSize=8.4, leading=10.4, textColor=colors.white),
    "label": ParagraphStyle("label", fontName=FONT_B, fontSize=8.4, leading=10.4, textColor=MUTED),
    "bullet": ParagraphStyle("bullet", fontName=FONT, fontSize=9.2, leading=12.2, textColor=INK, leftIndent=10, bulletIndent=0),
    "kpi_n": ParagraphStyle("kpi_n", fontName=FONT_B, fontSize=18, leading=21, textColor=NAVY),
    "kpi_l": ParagraphStyle("kpi_l", fontName=FONT, fontSize=8, leading=10, textColor=MUTED),
    "warn": ParagraphStyle("warn", fontName=FONT, fontSize=8.6, leading=11, textColor=AMBER),
}

EMPRESA = CONFIG.get("empresa", {}).get("nombre", "")
PANEL_URL = f"http://{CONFIG['panel']['host']}:{CONFIG['panel']['port']}"


def P(text, style="body"):
    return Paragraph(escape(str(text if text not in (None, "") else "—")).replace("\n", "<br/>"), S[style])


def RP(markup, style="body"):
    """Paragraph from trusted markup built in this module."""
    return Paragraph(markup, S[style])


def bullets(items, empty="No especificado en la información publicada en SICOP."):
    items = [i for i in (items or []) if str(i).strip()]
    if not items:
        return [P(empty, "small")]
    return [Paragraph(escape(str(i)), S["bullet"], bulletText="•") for i in items]


def kv_table(rows, col1=42 * mm, total=180 * mm):
    data = [[P(k, "label"), v if not isinstance(v, str) else P(v, "cell")] for k, v in rows]
    t = Table(data, colWidths=[col1, total - col1])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("BACKGROUND", (0, 0), (0, -1), SOFT),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return t


def grid(header, rows, widths, zebra=True):
    data = [[P(h, "th") for h in header]] + [[c if not isinstance(c, (str, int, float, type(None))) else P(c, "cell") for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for c in range(len(header)):
        style.append(("TEXTCOLOR", (c, 0), (c, 0), colors.white))
    if zebra:
        for i in range(1, len(data)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), SOFT))
    t.setStyle(TableStyle(style))
    return t


def badge_color(value: str):
    v = (value or "").lower()
    if v in ("conveniente", "alta", "adjudicada"):
        return GREEN
    if v in ("no conveniente", "no relacionada", "rechazada", "no adjudicada", "vencida", "cancelada"):
        return RED
    if v in ("revisar", "media", "baja", "pendiente de verificación", "requiere subsanación"):
        return AMBER
    return TEAL


def badges(pairs):
    cells = []
    for label, value in pairs:
        col = badge_color(value)
        cells.append(Paragraph(f'<font size="7" color="#5B6770">{escape(label.upper())}</font><br/>'
                               f'<font color="{col.hexval()}"><b>{escape(value or "—")}</b></font>', S["cell"]))
    t = Table([cells], colWidths=[180 * mm / len(cells)] * len(cells))
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.5, LINE),
                           ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                           ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


def _decorate(title):
    def on_page(canvas, doc):
        canvas.saveState()
        w, h = letter
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 16 * mm, w, 16 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont(FONT_B, 10.5)
        canvas.drawString(18 * mm, h - 10 * mm, title)
        canvas.setFont(FONT, 8.5)
        canvas.drawRightString(w - 18 * mm, h - 10 * mm, EMPRESA if "PENDIENTE" not in EMPRESA else "Uso interno")
        canvas.setFillColor(MUTED)
        canvas.setFont(FONT, 7.5)
        canvas.drawString(18 * mm, 10 * mm, f"Generado {fmt_dt(now_iso())} (hora de Costa Rica) · Uso interno · Verifique siempre la información en SICOP antes de ofertar.")
        canvas.drawRightString(w - 18 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()
    return on_page


def _doc(path: Path, title: str):
    return SimpleDocTemplate(str(path), pagesize=letter, leftMargin=18 * mm, rightMargin=18 * mm,
                             topMargin=24 * mm, bottomMargin=18 * mm, title=title, author=EMPRESA or "SICOP Monitor")


# ---------------------------------------------------------------- opportunity PDF
def price_rows(opp: dict) -> list:
    moneda = opp.get("moneda") or "CRC"
    oficial = fmt_money(opp.get("presupuesto_oficial"), moneda) if opp.get("presupuesto_oficial") is not None else "No publicado en SICOP"
    fuente = opp.get("presupuesto_fuente") or "Monto total estimado publicado por la institución en SICOP"
    estado = opp.get("precio_estado") or "Pendiente de cotización"
    monto = opp.get("precio_monto")
    calc = fmt_money(monto, moneda) if monto is not None else "No calculado"
    origen = opp.get("precio_origen") or ("Sin tarifas de la empresa: no se calcula precio para no inventar montos." if monto is None else "—")
    return [
        ("Precio oficial (SICOP)", P(f"{oficial}\nOrigen: {fuente}", "cell")),
        ("Precio calculado / propuesto", P(f"{calc}\nOrigen: {origen}", "cell")),
        ("Estado del precio", RP(f'<font color="{AMBER.hexval()}"><b>{escape(estado)}</b></font>', "cell")),
    ]


def opportunity_pdf(opp_id: str) -> Path:
    conn = db.connect()
    try:
        opp = db.get_opp(conn, opp_id)
        if not opp:
            raise KeyError(opp_id)
        hist = db.history(conn, opp_id)
        evs = db.events(conn, opp_id)
    finally:
        conn.close()
    a = opp.get("analisis") or {}
    sic = opp.get("sicop") or {}
    out = PDF_DIR / f"{opp_id}_{slug(opp.get('numero_procedimiento') or '', 30)}.pdf"
    doc = _doc(out, f"Oportunidad {opp.get('numero_procedimiento')}")
    st = []
    st.append(P(opp.get("nombre"), "title"))
    st.append(P(f"{opp.get('institucion')} · Procedimiento {opp.get('numero_procedimiento')} · N.º SICOP {opp_id}", "subtitle"))
    st.append(badges([("Estado", opp.get("estado")), ("Tipo de servicio", opp.get("tipo_servicio")),
                      ("Relevancia", opp.get("relevancia")), ("Conveniencia", opp.get("conveniencia"))]))
    st.append(Spacer(1, 6))

    st.append(P("Datos del concurso", "h2"))
    link = opp.get("enlace") or ""
    st.append(kv_table([
        ("1. Institución contratante", opp.get("institucion")),
        ("2. Número de procedimiento", f"{opp.get('numero_procedimiento')}  (N.º SICOP {opp_id})"),
        ("3. Nombre del concurso", opp.get("nombre")),
        ("4. Ubicación del trabajo", opp.get("ubicacion") or "No especificada en SICOP"),
        ("5. Fecha límite de participación", RP(f'<b><font color="{RED.hexval()}">{escape(fmt_dt(opp.get("fecha_limite")))}</font></b>'
                                                f'  ·  Apertura: {escape(fmt_dt(opp.get("fecha_apertura")))}', "cell")),
        ("6. Tipo de servicio", f"{opp.get('tipo_servicio') or '—'}  ·  {opp.get('tipo_procedimiento') or ''}"),
        ("Estado en SICOP", opp.get("estado_sicop")),
        ("Cantidad de equipos", opp.get("cantidad_equipos") or "No especificada"),
    ]))

    st.append(P("7. Descripción del trabajo solicitado", "h2"))
    st.append(P(a.get("resumen") or "Sin resumen."))
    if a.get("que_necesita"):
        st.append(Spacer(1, 3)); st.append(RP("<b>Qué necesita la institución:</b> " + escape(a["que_necesita"])))
    if a.get("trabajo_a_realizar"):
        st.append(Spacer(1, 3)); st.append(RP("<b>Trabajo a realizar:</b> " + escape(a["trabajo_a_realizar"])))

    st.append(P("8. Qué incluye el servicio", "h2"))
    st += bullets(a.get("incluye"))

    st.append(P("9. Materiales y equipos necesarios", "h2"))
    st += bullets(a.get("materiales_equipos"), "No especificados en la información publicada; revisar el pliego adjunto.")
    lineas = sic.get("lineas") or []
    if lineas:
        st.append(Spacer(1, 4))
        rows = [[str(l.get("partida") or ""), str(l.get("linea") or ""), l.get("desc"), str(l.get("cant") or ""), l.get("unidad") or "",
                 fmt_money(l.get("precio_ref_unit"), l.get("moneda"))] for l in lineas[:40]]
        st.append(grid(["Part.", "Lín.", "Descripción (según SICOP)", "Cant.", "Unid.", "Precio ref. unit. (SICOP)"], rows,
                       [11 * mm, 10 * mm, 98 * mm, 13 * mm, 14 * mm, 34 * mm]))
        st.append(P("El 'precio de referencia' es el monto que la institución registró en SICOP para cada línea; no es un precio de nuestra empresa.", "small"))

    st.append(P("10. Precio estimado o propuesto", "h2"))
    st.append(kv_table(price_rows(opp)))
    st.append(Spacer(1, 3))
    st.append(P("IMPORTANTE: ningún monto de este informe es un precio confirmado. El precio oficial es el presupuesto publicado por la institución; "
                "cualquier precio calculado o propuesto queda pendiente de revisión y aprobación.", "warn"))
    if a.get("datos_faltantes"):
        st.append(Spacer(1, 3)); st.append(RP("<b>Datos necesarios para cotizar:</b>"))
        st += bullets(a.get("datos_faltantes"))

    st.append(P("11. Requisitos importantes", "h2"))
    st.append(RP("<b>Requisitos de la empresa / admisibilidad</b>"))
    st += bullets(a.get("requisitos_empresa"))
    if a.get("requisitos_tecnicos"):
        st.append(RP("<b>Requisitos técnicos</b>")); st += bullets(a.get("requisitos_tecnicos"))
    st.append(RP("<b>Documentación a presentar</b>"))
    st += bullets(a.get("documentacion"))
    g = sic.get("garantias") or {}
    c = sic.get("contrato") or {}
    st.append(Spacer(1, 4))
    st.append(kv_table([
        ("Garantía de participación", (g.get("participacion") or "").strip() or "—"),
        ("Garantía de cumplimiento", (g.get("cumplimiento") or "").strip() or "—"),
        ("Vigencia del contrato", c.get("vigencia") or "—"),
        ("Prórrogas", c.get("prorroga") or "—"),
        ("Entrega", c.get("modalidad_entrega") or c.get("detalle_entrega") or "—"),
        ("Vigencia de la oferta", c.get("vigencia_oferta") or "—"),
        ("Multas / cláusula penal", (sic.get("multas") or sic.get("clausula_penal") or "—")[:600]),
    ]))

    st.append(P("12. Análisis de conveniencia", "h2"))
    st.append(RP(f'<b><font color="{badge_color(opp.get("conveniencia")).hexval()}">{escape(opp.get("conveniencia") or "Sin evaluar")}</font></b>: '
                 + escape(opp.get("conveniencia_motivo") or "")))
    if a.get("riesgos"):
        st.append(Spacer(1, 3)); st.append(RP("<b>Riesgos o costos adicionales</b>")); st += bullets(a.get("riesgos"))
    fechas = a.get("fechas_importantes") or []
    if fechas:
        st.append(Spacer(1, 4)); st.append(RP("<b>Fechas importantes</b>"))
        st.append(grid(["Evento", "Fecha"], [[f.get("evento"), fmt_dt(f.get("fecha"))] for f in fechas], [120 * mm, 60 * mm]))

    st.append(P("13. Enlace al concurso original", "h2"))
    if link:
        st.append(RP(f'<link href="{escape(link)}" color="#0F7B83"><u>{escape(link)}</u></link>', "cell"))
        st.append(P("El enlace abre el listado de SICOP filtrado por este número de procedimiento; un clic en la descripción abre el pliego.", "small"))
    archivos = sic.get("archivos") or []
    if archivos:
        st.append(Spacer(1, 4))
        st.append(grid(["Documento del pliego", "Archivo", "Tamaño"],
                       [[f.get("nombre"), f.get("archivo"), f"{f.get('mb') or '?'} MB"] for f in archivos[:25]],
                       [55 * mm, 105 * mm, 20 * mm]))
        st.append(P("Los archivos adjuntos se consultan en SICOP; el análisis se basa en la información publicada en el pliego electrónico.", "small"))
    avisos = sic.get("avisos") or []
    if avisos or evs:
        st.append(P("Avisos, modificaciones y eventos", "h2"))
        rows = [[fmt_dt(x.get("fecha")), x.get("tipo"), f"{x.get('titulo') or ''} {x.get('texto') or ''}".strip()] for x in avisos[:15]]
        rows += [[fmt_dt(e.get("fecha_evento") or e.get("at")), e.get("tipo"), f"{e.get('titulo')}: {e.get('detalle') or ''}"] for e in evs[-10:]
                 if e.get("tipo") != "aviso"]
        st.append(grid(["Fecha", "Tipo", "Detalle"], rows, [30 * mm, 40 * mm, 110 * mm]))
    if hist:
        st.append(P("Historial de estados", "h2"))
        st.append(grid(["Fecha", "De", "A", "Detalle"], [[fmt_dt(h["at"]), h.get("estado_anterior") or "", h["estado_nuevo"],
                                                          (h.get("detalle") or "") + (f" · Evidencia: {h['evidencia']}" if h.get("evidencia") else "")]
                                                         for h in hist], [28 * mm, 36 * mm, 36 * mm, 80 * mm]))

    doc.build(st, onFirstPage=_decorate("Informe de oportunidad · SICOP"), onLaterPages=_decorate("Informe de oportunidad · SICOP"))
    with db.tx() as conn:
        conn.execute("UPDATE opportunities SET pdf_path=?, pdf_at=? WHERE id=?", (str(out), now_iso(), opp_id))
    return out


# ---------------------------------------------------------------- summary reports
def _days_left(fecha):
    d = parse_dt(fecha)
    if not d:
        return None
    return (d - now_cr()).total_seconds() / 86400


# ---------------------------------------------------------------- summary (daily / weekly) report
ABREV = {
    "CAJA COSTARRICENSE DE SEGURO SOCIAL": "CCSS",
    "INSTITUTO COSTARRICENSE DE ELECTRICIDAD": "ICE",
    "COMPAÑÍA NACIONAL DE FUERZA Y LUZ SOCIEDAD ANÓNIMA": "CNFL",
    "REFINADORA COSTARRICENSE DE PETRÓLEO SOCIEDAD ANÓNIMA": "RECOPE",
    "CORTE SUPREMA DE JUSTICIA-PODER JUDICIAL": "Poder Judicial",
    "UNIVERSIDAD NACIONAL": "UNA",
    "UNIVERSIDAD DE COSTA RICA": "UCR",
    "INSTITUTO TECNOLÓGICO DE COSTA RICA": "TEC",
    "MINISTERIO DE TRABAJO Y SEGURIDAD SOCIAL": "MTSS",
    "MINISTERIO DE EDUCACIÓN PÚBLICA": "MEP",
    "JUNTA ADMINISTRATIVA DEL REGISTRO NACIONAL": "Registro Nacional",
    "BANCO HIPOTECARIO DE LA VIVIENDA": "BANHVI",
    "INSTITUTO NACIONAL DE SEGUROS": "INS",
    "BANCO NACIONAL DE COSTA RICA": "BNCR",
}
_MINOR = {"de", "del", "la", "las", "los", "el", "y", "e", "en", "para", "por", "a", "con"}


def _mostly_upper(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) / len(letters) > 0.8


def short_inst(name: str) -> str:
    n = " ".join((name or "").split())
    if n.upper() in ABREV:
        return ABREV[n.upper()]
    if _mostly_upper(n):
        words = n.lower().split(" ")
        n = " ".join(w if (i and w in _MINOR) else w[:1].upper() + w[1:] for i, w in enumerate(words))
    return n.replace("Municipalidad Del Cantón Central De ", "Municipalidad de ").replace("Municipalidad del Cantón Central de ", "Municipalidad de ")


def short_text(text: str, limit: int, drop_cierre: bool = False) -> str:
    t = " ".join((text or "").split())
    if drop_cierre:  # the "Cierre" column already shows the date
        import re
        t = re.sub(r"\s*Cierra (?:el|hoy)[^.]*\.", "", t).strip()
    if _mostly_upper(t):
        t = t[:1].upper() + t[1:].lower()
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0].rstrip(",;:.(")
    return cut + "…"


def _cierre_cell(fecha) -> Paragraph:
    d = parse_dt(fecha)
    if not d:
        return P("Sin fecha", "cell")
    left = _days_left(fecha)
    when = d.strftime("%d/%m %H:%M")
    if left is None or left < 0:
        return RP(f'{when}<br/><font color="{RED.hexval()}">cerrado</font>', "cell")
    dias = (d.date() - now_cr().date()).days  # calendar days, same as the panel
    if dias == 0:
        return RP(f'<font color="{RED.hexval()}"><b>HOY {d.strftime("%H:%M")}</b></font>', "cell")
    col = RED if dias <= 2 else (AMBER if dias <= 5 else MUTED)
    label = "mañana" if dias == 1 else f"en {dias} días"
    return RP(f'{when}<br/><font color="{col.hexval()}">{label}</font>', "cell")


def summary_report(kind: str = "diario") -> Path:
    """Short decision report: what needs approval (grouped by recommendation), what is being tracked,
    what changed. The full detail of each tender lives in its own PDF."""
    days = 1 if kind == "diario" else 7
    since = (now_cr() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    since_date = (now_cr() - timedelta(days=days - 1)).strftime("%Y-%m-%d") if kind == "diario" else since[:10]
    soon_days = CONFIG.get("reportes", {}).get("dias_proximos_a_vencer", 5)
    tracked_states = ("Aprobada", "Pendiente de autorización de presentación", "Presentación pendiente", "Oferta presentada",
                      "En evaluación", "Requiere subsanación", "Pendiente de verificación")
    conn = db.connect()
    try:
        new_ids = {r[0] for r in conn.execute(
            "SELECT id FROM opportunities WHERE substr(first_seen,1,10) >= ? AND COALESCE(relevancia,'') <> 'No relacionada'", (since_date,))}
        new_unrel = [dict(r) for r in conn.execute(
            "SELECT id, numero_procedimiento, institucion, nombre, conveniencia_motivo FROM opportunities "
            "WHERE substr(first_seen,1,10) >= ? AND relevancia = 'No relacionada' ORDER BY id", (since_date,))]
        pending = [db.row_to_dict(r) for r in conn.execute(
            "SELECT * FROM opportunities WHERE estado = 'Pendiente de aprobación' ORDER BY fecha_limite")]
        ph = ",".join("?" * len(tracked_states))
        tracked = [db.row_to_dict(r) for r in conn.execute(
            f"SELECT * FROM opportunities WHERE estado IN ({ph}) ORDER BY fecha_limite", tracked_states)]
        changes = [dict(r) for r in conn.execute(
            "SELECT h.*, o.numero_procedimiento, o.institucion FROM status_history h JOIN opportunities o ON o.id=h.opp_id "
            "WHERE h.at >= ? AND h.estado_nuevo NOT IN ('Nueva','En análisis') "
            "AND NOT (h.estado_nuevo = 'Pendiente de aprobación' AND COALESCE(h.estado_anterior,'') = 'En análisis') "
            "ORDER BY h.at", (since,))]
        evs = [dict(r) for r in conn.execute(
            "SELECT e.*, o.numero_procedimiento, o.institucion FROM sicop_events e JOIN opportunities o ON o.id=e.opp_id "
            "WHERE e.at >= ? AND e.tipo <> 'aviso_inicial' AND substr(o.first_seen,1,10) < ? ORDER BY e.at", (since, since_date))]
        dash = db.dashboard(conn)
    finally:
        conn.close()

    active = pending + tracked
    soon = [o for o in active if (_days_left(o.get("fecha_limite")) is not None and 0 <= _days_left(o.get("fecha_limite")) <= soon_days)]

    stamp = now_cr().strftime("%Y-%m-%d")
    title = ("Informe diario" if kind == "diario" else "Informe semanal") + " de oportunidades SICOP"
    out = REPORT_DIR / f"informe_{kind}_{stamp}.pdf"
    doc = _doc(out, title)
    st = [P(title, "title"),
          P(f"{'Día' if kind == 'diario' else 'Semana al'} {now_cr().strftime('%d/%m/%Y')} · Aires acondicionados y climatización · "
            f"Cobertura: {CONFIG['empresa'].get('cobertura', 'Todo Costa Rica')}", "subtitle")]

    kpis = [(len(new_ids), "Nuevas" + (" hoy" if kind == "diario" else " en la semana")), (len(pending), "Esperan su aprobación"),
            (len(soon), f"Cierran en ≤ {soon_days} días"), (len(tracked), "En seguimiento"),
            (dash["presentadas"], "Ofertas presentadas (total)")]
    t = Table([[Paragraph(f"{n}", S["kpi_n"]) for n, _ in kpis], [P(l, "kpi_l") for _, l in kpis]], colWidths=[36 * mm] * 5)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.5, LINE),
                           ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("TOPPADDING", (0, 0), (-1, -1), 5)]))
    st += [t, Spacer(1, 4),
           RP(f'Apruebe o rechace en el panel privado <b>{escape(PANEL_URL)}</b>. Solo las aprobadas pasan a seguimiento; '
              f'ninguna oferta se presenta sin su autorización expresa. El detalle completo de cada concurso '
              f'(requisitos, líneas, fechas, documentos y precio) está en su informe individual.', "small")]

    # -- 1. decisions
    st.append(P(f"Esperan su aprobación ({len(pending)})", "h2"))
    if pending:
        groups = [("Conveniente", "Recomendadas", GREEN), ("Revisar", "Revisar antes de decidir", AMBER),
                  ("No conveniente", "No recomendadas", RED)]
        seen = set()
        for key, label, col in groups + [(None, "Sin clasificar", MUTED)]:
            items = [o for o in pending if (o.get("conveniencia") == key if key else o.get("conveniencia") not in CONVENIENCIAS_SET)]
            if not items:
                continue
            seen.update(o["id"] for o in items)
            st.append(RP(f'<font color="{col.hexval()}"><b>{escape(label)} ({len(items)})</b></font>', "body"))
            rows = []
            for o in items:
                nueva = f' <font color="{TEAL.hexval()}" size="7"><b>NUEVA</b></font>' if o["id"] in new_ids else ""
                concurso = RP(f'<b>{escape(short_inst(o.get("institucion")))}</b>{nueva}<br/>'
                              f'{escape(short_text(o.get("nombre"), 95))}<br/>'
                              f'<font size="7" color="{MUTED.hexval()}">{escape(o.get("numero_procedimiento") or "")}</font>', "cell")
                monto = (fmt_money(o.get("presupuesto_oficial"), o.get("moneda"))
                         if o.get("presupuesto_oficial") is not None else "No publicado")
                tipo = RP(f'{escape(o.get("tipo_servicio") or "—")}<br/><font color="{MUTED.hexval()}">{escape(monto)}</font>', "cell")
                rows.append([_cierre_cell(o.get("fecha_limite")), concurso, tipo,
                             P(short_text(o.get("conveniencia_motivo"), 220, drop_cierre=True), "cell")])
            st.append(grid(["Cierre", "Concurso", "Tipo · presupuesto SICOP", "Por qué"], rows,
                           [20 * mm, 62 * mm, 30 * mm, 68 * mm]))
            st.append(Spacer(1, 6))
    else:
        st.append(P("No hay oportunidades esperando aprobación.", "small"))

    # -- 2. tracking
    st.append(P(f"En seguimiento ({len(tracked)})", "h2"))
    if tracked:
        rows = [[_cierre_cell(o.get("fecha_limite")),
                 RP(f'<b>{escape(short_inst(o.get("institucion")))}</b><br/>{escape(short_text(o.get("nombre"), 80))}', "cell"),
                 P(o.get("estado"), "cell"), P(o.get("precio_estado") or "Pendiente de cotización", "cell")] for o in tracked]
        st.append(grid(["Cierre", "Concurso", "Estado", "Precio"], rows, [20 * mm, 82 * mm, 42 * mm, 36 * mm]))
    else:
        st.append(P("Todavía no hay oportunidades aprobadas en seguimiento.", "small"))

    # -- 3. changes
    if changes or evs:
        st.append(P(f"Cambios y novedades ({len(changes) + len(evs)})", "h2"))
        rows = [[fmt_dt(c["at"]), RP(f'<b>{escape(short_inst(c["institucion"]))}</b><br/>'
                                     f'<font size="7">{escape(c["numero_procedimiento"] or "")}</font>', "cell"),
                 P(f"{c.get('estado_anterior') or ''} → {c['estado_nuevo']}", "cell"), P(short_text(c.get("detalle"), 120), "cell")]
                for c in changes]
        rows += [[fmt_dt(e["at"]), RP(f'<b>{escape(short_inst(e["institucion"]))}</b><br/>'
                                      f'<font size="7">{escape(e["numero_procedimiento"] or "")}</font>', "cell"),
                  P("Aviso en SICOP" if e["tipo"] == "aviso" else e["tipo"], "cell"),
                  P(short_text(f"{e.get('titulo') or ''}. {e.get('detalle') or ''}", 120), "cell")] for e in evs]
        st.append(grid(["Fecha", "Concurso", "Cambio", "Detalle"], rows, [24 * mm, 40 * mm, 46 * mm, 70 * mm]))

    # -- 4. discarded
    if new_unrel:
        st.append(P(f"Descartadas por no ser de aire acondicionado ({len(new_unrel)})", "h2"))
        st.append(grid(["N.º procedimiento", "Institución", "Motivo"],
                       [[RP(f'<font size="7.5">{escape(u["numero_procedimiento"] or "")}</font>', "cell"), short_inst(u["institucion"]),
                         short_text(u.get("conveniencia_motivo"), 140)] for u in new_unrel], [44 * mm, 40 * mm, 96 * mm]))

    doc.build(st, onFirstPage=_decorate(title), onLaterPages=_decorate(title))
    resumen = json.dumps({"nuevas": len(new_ids), "pendientes": len(pending), "por_vencer": len(soon), "seguimiento": len(tracked),
                          "cambios": len(changes), "no_relacionadas": len(new_unrel)}, ensure_ascii=False)
    with db.tx() as conn:
        conn.execute("DELETE FROM reports WHERE path=?", (str(out),))
        conn.execute("INSERT INTO reports(tipo, periodo, path, resumen, created_at) VALUES (?,?,?,?,?)",
                     (kind, stamp, str(out), resumen, now_iso()))
    return out


CONVENIENCIAS_SET = {"Conveniente", "Revisar", "No conveniente"}
