"""Export routes."""
import csv
import io
import unicodedata
from uuid import UUID
from xml.sax.saxutils import escape as xml_escape
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session
from sqlalchemy import select
from fpdf import FPDF
from fpdf.fonts import FontFace

from app.database import get_db
from app.models import Logbook, LogEntry
from app.api.v1.auth import get_current_user
from app.access import require_logbook

router = APIRouter()


def format_coordinate(val, is_lat):
    if val is None:
        return "N/A"
    direction = "N" if is_lat else "E"
    if is_lat and val < 0:
        direction = "S"
    elif not is_lat and val < 0:
        direction = "W"
    abs_val = abs(val)
    degrees = int(abs_val)
    minutes = (abs_val - degrees) * 60
    return f"{degrees:02d}\xb0{minutes:05.2f}' {direction}"


def _csv_safe(value) -> str:
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


@router.get("/pdf/{logbook_id}")
def export_pdf(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export logbook as PDF."""
    logbook = require_logbook(db, logbook_id, current_user)
    entries = db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == str(logbook_id))
        .order_by(LogEntry.timestamp, LogEntry.created_at, LogEntry.id)
    ).scalars().all()

    pdf_content = _generate_pdf_content(logbook, entries)
    return Response(
        content=pdf_content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=logbook_{logbook_id}.pdf"},
    )


@router.get("/gpx/{logbook_id}")
def export_gpx(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export logbook track as GPX."""
    require_logbook(db, logbook_id, current_user)
    entries = db.execute(
        select(LogEntry)
        .where(
            LogEntry.logbook_id == str(logbook_id),
            LogEntry.latitude.isnot(None),
            LogEntry.longitude.isnot(None),
        )
        .order_by(LogEntry.timestamp, LogEntry.created_at, LogEntry.id)
    ).scalars().all()

    gpx = _generate_gpx(entries)
    return Response(
        content=gpx,
        media_type="application/gpx+xml",
        headers={"Content-Disposition": f"attachment; filename=track_{logbook_id}.gpx"},
    )


@router.get("/csv/{logbook_id}")
def export_csv(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export logbook as CSV."""
    require_logbook(db, logbook_id, current_user)
    entries = db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == str(logbook_id))
        .order_by(LogEntry.timestamp, LogEntry.created_at, LogEntry.id)
    ).scalars().all()

    csv_content = _generate_csv(entries)
    return Response(
        content=csv_content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=logbook_{logbook_id}.csv"},
    )


def clean_pdf_text(text: str) -> str:
    """Normalize text for built-in Helvetica (Latin-1), preserving the degree sign °."""
    if not text:
        return ""
    replacements = {
        "\u2013": "-",
        "\u2014": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2026": "...",
        "\u2192": "->",
        "\u2794": "->",
        "đ": "d",
        "Đ": "D",
        "ł": "l",
        "Ł": "L",
    }
    for bad, good in replacements.items():
        text = text.replace(bad, good)
    out = []
    for ch in text:
        if ch == "\xb0":
            out.append(ch)
        elif ord(ch) < 128:
            out.append(ch)
        else:
            norm = unicodedata.normalize("NFKD", ch)
            ascii_part = norm.encode("ascii", errors="ignore").decode("ascii")
            if ascii_part:
                out.append(ascii_part)
    return "".join(out)


def _generate_pdf_content(logbook, entries):
    vessel = logbook.vessel

    class LogbookPDF(FPDF):
        def header(self):
            self.set_font("helvetica", "B", 10)
            self.set_text_color(44, 62, 80)
            self.cell(0, 5, "OFFICIAL MARITIME LOGBOOK - IMO STANDARD COMPLIANT", align="L")
            self.ln()
            self.set_draw_color(44, 62, 80)
            self.set_line_width(0.5)
            self.line(15, 21, 282, 21)
            self.ln(5)

        def footer(self):
            self.set_draw_color(189, 195, 199)
            self.set_line_width(0.2)
            self.line(15, 198, 282, 198)
            self.set_y(-12)
            self.set_font("helvetica", "I", 8)
            self.set_text_color(127, 140, 141)
            self.cell(0, 5, f"Page {self.page_no()}/{{nb}}", align="R")
            self.set_x(15)
            status_text = f"Status: {(logbook.status or 'unknown').upper()}"
            if logbook.signed_hash:
                status_text += f" | Digitally Signed: {logbook.signed_hash[:24]}..."
            self.cell(0, 5, status_text, align="L")

    pdf = LogbookPDF(orientation="landscape", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_margins(15, 15, 15)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("helvetica", "B", 16)
    pdf.set_text_color(44, 62, 80)
    pdf.cell(0, 10, clean_pdf_text(f"LOGBOOK: {logbook.title}"))
    pdf.ln()
    pdf.ln(2)

    pdf.set_font("helvetica", "", 10)
    pdf.set_text_color(50, 50, 50)

    v_name = clean_pdf_text(vessel.name if vessel else (logbook.vessel_name or "N/A"))
    v_imo = clean_pdf_text(f"IMO {vessel.imo}") if (vessel and vessel.imo) else "N/A"
    v_mmsi = clean_pdf_text(vessel.mmsi) if (vessel and vessel.mmsi) else "N/A"
    v_call = clean_pdf_text(vessel.call_sign) if (vessel and vessel.call_sign) else "N/A"
    v_type = clean_pdf_text(vessel.vessel_type) if (vessel and vessel.vessel_type) else "N/A"

    voy_from = clean_pdf_text(logbook.voyage_from or "N/A")
    voy_to = clean_pdf_text(logbook.voyage_to or "N/A")
    started = logbook.started_at.strftime("%Y-%m-%d %H:%M UTC") if logbook.started_at else "N/A"
    closed = logbook.closed_at.strftime("%Y-%m-%d %H:%M UTC") if logbook.closed_at else "N/A"

    pdf.set_font("helvetica", "B", 10)
    pdf.cell(30, 6, "Vessel Name:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, v_name)
    pdf.set_font("helvetica", "B", 10)
    pdf.cell(35, 6, "Port of Departure:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, voy_from)
    pdf.ln()

    pdf.set_font("helvetica", "B", 10)
    pdf.cell(30, 6, "IMO Number:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, v_imo)
    pdf.set_font("helvetica", "B", 10)
    pdf.cell(35, 6, "Port of Destination:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, voy_to)
    pdf.ln()

    pdf.set_font("helvetica", "B", 10)
    pdf.cell(30, 6, "MMSI / Call Sign:")
    pdf.set_font("helvetica", "", 10)
    mmsi_call = f"{v_mmsi} / {v_call}" if (v_mmsi != "N/A" or v_call != "N/A") else "N/A"
    pdf.cell(100, 6, mmsi_call)
    pdf.set_font("helvetica", "B", 10)
    pdf.cell(35, 6, "Voyage Started:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, started)
    pdf.ln()

    pdf.set_font("helvetica", "B", 10)
    pdf.cell(30, 6, "Vessel Type:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, v_type)
    pdf.set_font("helvetica", "B", 10)
    pdf.cell(35, 6, "Voyage Closed:")
    pdf.set_font("helvetica", "", 10)
    pdf.cell(100, 6, closed)
    pdf.ln()
    pdf.ln(5)

    pdf.set_font("helvetica", "B", 12)
    pdf.set_text_color(44, 62, 80)
    pdf.cell(0, 8, f"Logbook Entries ({len(entries)})")
    pdf.ln()
    pdf.ln(1)

    pdf.set_font("helvetica", "", 9)
    pdf.set_text_color(0, 0, 0)

    with pdf.table(
        col_widths=(35, 45, 25, 45, 117),
        headings_style=FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(44, 62, 80)),
        line_height=5,
        padding=2,
        repeat_headings=True,
    ) as table:
        row = table.row()
        row.cell("Date / Time")
        row.cell("Position")
        row.cell("Course / Speed")
        row.cell("Environment")
        row.cell("Notes & Comments")

        if not entries:
            row = table.row()
            row.cell("No entries recorded during this voyage.", colspan=5)
        else:
            for entry in entries:
                row = table.row()
                dt_str = entry.timestamp.strftime("%Y-%m-%d\n%H:%M UTC")
                row.cell(clean_pdf_text(dt_str))

                lat_str = format_coordinate(entry.latitude, is_lat=True)
                lon_str = format_coordinate(entry.longitude, is_lat=False)
                row.cell(clean_pdf_text(f"Lat: {lat_str}\nLon: {lon_str}"))

                c_val = f"{entry.course:.0f} deg" if entry.course is not None else "N/A"
                s_val = f"{entry.speed:.1f} kn" if entry.speed is not None else "N/A"
                row.cell(clean_pdf_text(f"Co: {c_val}\nSp: {s_val}"))

                w_dir = f"{entry.wind_direction:.0f} deg" if entry.wind_direction is not None else "N/A"
                w_spd = f"{entry.wind_speed:.1f} kn" if entry.wind_speed is not None else "N/A"
                press_val = f"{entry.pressure:.0f} hPa" if entry.pressure is not None else "N/A"
                sea_val = clean_pdf_text(entry.sea_state) if entry.sea_state else "N/A"
                row.cell(clean_pdf_text(f"Wind: {w_dir} / {w_spd}\nPress: {press_val}\nSea: {sea_val}"))

                note_parts = []
                if entry.category:
                    note_parts.append(f"[{clean_pdf_text(entry.category)}]")
                if entry.notes:
                    note_parts.append(clean_pdf_text(entry.notes))
                if entry.ai_comment:
                    note_parts.append(f"\nAI Comment: {clean_pdf_text(entry.ai_comment)}")
                row.cell(clean_pdf_text(" ".join(note_parts) if note_parts else "No records."))

    if logbook.signed_hash:
        pdf.ln(8)
        pdf.set_font("helvetica", "B", 9)
        pdf.set_text_color(44, 62, 80)
        pdf.cell(0, 5, clean_pdf_text("KRYPTOGRAFICKY PODPIS VELITELE PLAVIDLA (DIGITAL SIGNATURE VERIFICATION)"))
        pdf.ln()
        pdf.set_font("helvetica", "", 8)
        pdf.set_text_color(50, 50, 50)
        if vessel and vessel.owner:
            captain_name = clean_pdf_text(vessel.owner.full_name or vessel.owner.username or "N/A")
        else:
            captain_name = "N/A"
        pdf.cell(0, 4, clean_pdf_text(f"Odpovedny kapitan: {captain_name}"))
        pdf.ln()
        pdf.cell(0, 4, clean_pdf_text(f"HMAC-SHA256 Signature: {logbook.signed_hash}"))
        pdf.ln()
        closed_str = logbook.closed_at.strftime("%Y-%m-%d %H:%M UTC") if logbook.closed_at else "N/A"
        pdf.cell(0, 4, clean_pdf_text(f"Datum a cas uzavreni deniku: {closed_str}"))
        pdf.ln()
        pdf.cell(0, 4, clean_pdf_text("Tento dokument byl uzamcen a digitalne podepsan v souladu se zakonem o namorni plavbe c. 61/2000 Sb."))
        pdf.ln()

    return bytes(pdf.output())


def _generate_gpx(entries):
    """Generate GPX XML preserving valid 0.0 coordinates and speeds."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="Logbook">',
        "<trk><name>Track</name><trkseg>",
    ]
    for entry in entries:
        if entry.latitude is not None and entry.longitude is not None:
            parts = [
                f'  <trkpt lat="{entry.latitude}" lon="{entry.longitude}">',
                f"<time>{xml_escape(entry.timestamp.isoformat())}</time>",
            ]
            if entry.speed is not None:
                parts.append(f"<speed>{entry.speed}</speed>")
            parts.append("</trkpt>")
            lines.append("".join(parts))
    lines.append("</trkseg></trk></gpx>")
    return "\n".join(lines)


def _generate_csv(entries):
    """Generate CSV using csv.writer, preserving 0.0 values and blocking formula injection."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "timestamp",
        "latitude",
        "longitude",
        "course",
        "speed",
        "wind_direction",
        "wind_speed",
        "pressure",
        "temperature",
        "sea_state",
        "category",
        "notes",
        "ai_comment",
    ])
    for entry in entries:
        writer.writerow([
            entry.timestamp.isoformat() if entry.timestamp is not None else "",
            entry.latitude if entry.latitude is not None else "",
            entry.longitude if entry.longitude is not None else "",
            entry.course if entry.course is not None else "",
            entry.speed if entry.speed is not None else "",
            entry.wind_direction if entry.wind_direction is not None else "",
            entry.wind_speed if entry.wind_speed is not None else "",
            entry.pressure if entry.pressure is not None else "",
            entry.temperature if entry.temperature is not None else "",
            _csv_safe(entry.sea_state),
            _csv_safe(entry.category),
            _csv_safe(entry.notes),
            _csv_safe(entry.ai_comment),
        ])
    return buf.getvalue()
