"""AI Voyage Document Analyzer and Information Extractor.

Processes uploaded local files/folders to populate vessel specs, route details,
crew lists, and cashbox items inside a single atomic transaction.
Remote URL fetching is intentionally disabled here (requires a secured fetcher).
"""
import csv
import html as html_lib
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models import VoyageDocument, Logbook, Vessel, CrewMember, LogEntry, CashboxExpense
from app.services.ai_service import call_agy_generate_sync, is_agy_configured
from app.services.schedule_generator import auto_generate_schedules

DOCUMENT_EXTRACTION_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "vessel_name": {"type": ["string", "null"]},
        "vessel_type": {"type": ["string", "null"]},
        "length": {"type": ["number", "string", "null"]},
        "beam": {"type": ["number", "string", "null"]},
        "draft": {"type": ["number", "string", "null"]},
        "year_built": {"type": ["integer", "string", "null"]},
        "port": {"type": ["string", "null"]},
        "flag_state": {"type": ["string", "null"]},
        "mmsi": {"type": ["string", "null"]},
        "call_sign": {"type": ["string", "null"]},
        "deposit": {"type": ["number", "string", "null"]},
        "service_fee": {"type": ["number", "string", "null"]},
        "voyage_from": {"type": ["string", "null"]},
        "voyage_to": {"type": ["string", "null"]},
        "voyage_start_date": {"type": ["string", "null"]},
        "voyage_end_date": {"type": ["string", "null"]},
        "skipper_name": {"type": ["string", "null"]},
        "crew_members": {"type": "array", "items": {"type": "object"}},
        "log_entry_notes": {"type": ["string", "null"]},
    },
    "required": [
        "vessel_name", "vessel_type", "length", "beam", "draft", "year_built",
        "port", "flag_state", "mmsi", "call_sign", "deposit", "service_fee",
        "voyage_from", "voyage_to", "voyage_start_date", "voyage_end_date",
        "skipper_name", "crew_members", "log_entry_notes",
    ],
}

logger = logging.getLogger(__name__)

_BINARY_EXTS = {
    ".pdf", ".xls", ".xlsx", ".doc", ".docx", ".zip", ".rar", ".7z", ".gz",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".mp3", ".wav", ".ogg", ".mp4",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    # Strip unit suffixes and handle thousands separators
    m = re.search(r"-?\d[\d\s.,]*", s)
    if not m:
        return None
    num_s = m.group(0).replace(" ", "")
    if "," in num_s and "." in num_s:
        if num_s.rfind(",") > num_s.rfind("."):
            num_s = num_s.replace(".", "").replace(",", ".")
        else:
            num_s = num_s.replace(",", "")
    elif "," in num_s:
        parts = num_s.split(",")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) >= 1:
            num_s = "".join(parts)
        else:
            num_s = num_s.replace(",", ".")
    elif "." in num_s:
        parts = num_s.split(".")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) >= 1:
            num_s = "".join(parts)
    try:
        return float(num_s)
    except ValueError:
        return None


def _safe_int(val: Any) -> Optional[int]:
    f = _safe_float(val)
    return int(round(f)) if f is not None else None


def parse_dob(val: Any) -> Optional[datetime]:
    if not val:
        return None
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc).replace(tzinfo=None) if val.tzinfo else val
    val_str = str(val).strip()
    if not val_str:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(val_str, fmt)
        except ValueError:
            pass
    return None


def fix_mojibake(text: str) -> str:
    """Fix common UTF-8 vs CP1250 double-encoding artifacts in Czech text."""
    if not text:
        return ""
    replacements = {
        "Ã¡": "á", "Ã©": "é", "Ã­": "í", "Ã³": "ó", "Ãº": "ú", "Ã¹": "ů", "Ã½": "ý",
        "Ä": "č", "Ä": "Č", "Å¡": "š", "Å ": "Š", "Å¾": "ž", "Å½": "Ž",
        "Å": "ř", "Å": "Ř", "Å¥": "ť", "Å¤": "Ť", "Ä": "ď", "Ä": "Ď",
        "Å": "ň", "Å": "Ň", "Ä": "ě", "Ä": "Ě",
        "ÄŤ": "č", "ÄŚ": "Č", "Ĺˇ": "š", "Ĺ ": "Š", "Ĺľ": "ž", "ĹŽ": "Ž",
        "Ĺ™": "ř", "ĹŘ": "Ř", "ĹĄ": "ť", "ĹŤ": "Ť", "ÄŹ": "ď", "ÄĎ": "Ď",
        "Ĺˆ": "ň", "ĹŇ": "Ň", "Ä›": "ě", "ÄŞ": "Ě",
    }
    for bad, good in replacements.items():
        text = text.replace(bad, good)
    return text.strip()


def decode_bytes_to_str(content: bytes) -> str:
    """Decode bytes using UTF-8-SIG, UTF-8, CP1250, ISO-8859-2 and repair mojibake."""
    if not content:
        return ""
    for enc in ("utf-8-sig", "utf-8", "cp1250", "iso-8859-2"):
        try:
            decoded = content.decode(enc)
            if enc in ("utf-8-sig", "utf-8"):
                return fix_mojibake(decoded)
            return decoded
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def strip_html_and_svg(html_str: str) -> str:
    if not html_str:
        return ""
    clean = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", "", html_str, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r"<(br|p|tr|li|div|h[1-6])[^>]*>", "\n", clean, flags=re.IGNORECASE)
    clean = re.sub(r"<[^>]+>", " ", clean)
    text = html_lib.unescape(clean)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join([line for line in lines if line])


def _extract_docx_stdlib(file_path: str) -> str:
    with zipfile.ZipFile(file_path) as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        root = ET.fromstring(zf.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs = []
    for p in root.findall(".//w:p", ns):
        texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
        if texts:
            paragraphs.append("".join(texts).strip())
    return "\n".join(paragraphs)


def _extract_xlsx_stdlib(file_path: str) -> str:
    chunks = []
    with zipfile.ZipFile(file_path) as zf:
        names = set(zf.namelist())
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root:
                texts = [el.text for el in si.iter() if el.tag.endswith("}t") and el.text]
                shared_strings.append("".join(texts))
        sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        for sheet_name in sheets:
            root = ET.fromstring(zf.read(sheet_name))
            rows = []
            for row in root.iter():
                if not row.tag.endswith("}row"):
                    continue
                vals = []
                for c in row:
                    if not c.tag.endswith("}c"):
                        continue
                    cell_type = c.attrib.get("t", "")
                    v_el = next((ch for ch in c if ch.tag.endswith("}v")), None)
                    if v_el is None or v_el.text is None:
                        continue
                    if cell_type == "s":
                        idx = int(v_el.text)
                        vals.append(shared_strings[idx] if 0 <= idx < len(shared_strings) else "")
                    else:
                        vals.append(v_el.text)
                if vals:
                    rows.append(" | ".join(vals))
            if rows:
                chunks.append(f"--- {os.path.basename(sheet_name)} ---\n" + "\n".join(rows))
    return "\n".join(chunks)


def extract_text_from_file(file_path: str) -> str:
    """Extract plain text content safely without decoding binary files as raw garbage."""
    if not os.path.exists(file_path) or os.path.isdir(file_path):
        return ""
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext in (".txt", ".md", ".json", ".csv", ".tsv", ".log", ".ini"):
            with open(file_path, "rb") as fp:
                return decode_bytes_to_str(fp.read())
        if ext in (".html", ".htm", ".xml"):
            with open(file_path, "rb") as fp:
                return strip_html_and_svg(decode_bytes_to_str(fp.read()))
        if ext == ".docx":
            return _extract_docx_stdlib(file_path)
        if ext == ".xlsx":
            return _extract_xlsx_stdlib(file_path)
        if ext == ".pdf":
            try:
                import pypdf
            except ImportError:
                logger.warning("pypdf not installed; cannot extract PDF text from %s", file_path)
                return ""
            reader = pypdf.PdfReader(file_path)
            return "\n".join(
                f"--- PDF Strana {i + 1} ---\n{p.extract_text()}"
                for i, p in enumerate(reader.pages)
                if p.extract_text()
            )
    except Exception as e:
        logger.warning("Error extracting text from %s: %s", file_path, e)
        return ""

    if ext in _BINARY_EXTS:
        return ""
    try:
        with open(file_path, "rb") as fp:
            return decode_bytes_to_str(fp.read())
    except Exception:
        return ""


def sanitize_vessel_name(raw_name: Optional[str], default_title: str) -> str:
    clean = str(raw_name).strip() if raw_name and str(raw_name).strip() else ""
    if any(bad in clean for bad in ("\\", "/")):
        clean = os.path.basename(clean.replace("\\", "/").rstrip("/"))
    if ":" in clean:
        clean = clean.split(":")[-1].strip()

    bad_keywords = (
        "m12", "2c8", "5.13", "9c0", ":before", "<", ">", "{", "}",
        "generate html", "http", "adobe", "xmp", "core", "mapa_den", "logo", "triko", "checklist",
    )
    bad_exts = (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".txt", ".json", ".md", ".gif", ".url", ".msg", ".xlsx", ".docx", ".py")

    if any(bad in clean.lower() for bad in bad_keywords) or any(clean.lower().endswith(ext) for ext in bad_exts):
        clean = ""

    if not clean and default_title and str(default_title).strip():
        def_clean = os.path.basename(str(default_title).replace("\\", "/").rstrip("/"))
        if ":" in def_clean:
            def_clean = def_clean.split(":")[-1].strip()
        def_clean = re.sub(r"^\d{4}[\-_]\d{2}[\-_]?", "", def_clean).strip()
        for ext in bad_exts:
            if def_clean.lower().endswith(ext):
                def_clean = def_clean[:-len(ext)].strip()
        if not any(bad in def_clean.lower() for bad in bad_keywords) and len(def_clean) > 2:
            clean = def_clean

    clean = re.sub(r"^\d{4}[\-_]\d{2}[\-_]?", "", clean).strip()
    if not clean or clean.lower() in ("file", "folder", "general", "undefined", "null", "none"):
        return "Mořská Plachetnice"
    return clean


def smart_parse_text_fallback(text: str) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    if not text:
        return result
    for line in fix_mojibake(text).splitlines():
        l = line.strip()
        ll = l.lower()
        if any(kw in ll for kw in ("plavidlo:", "loď:", "lod:", "jachta:", "vessel:", "boat:", "název lodi:")):
            parts = l.split(":", 1)
            if len(parts) == 2 and len(parts[1].strip()) > 2:
                result["vessel_name"] = parts[1].strip()
        elif any(kw in ll for kw in ("typ:", "druh:")):
            parts = l.split(":", 1)
            if len(parts) == 2 and parts[1].strip():
                result["vessel_type"] = parts[1].strip()
        elif any(kw in ll for kw in ("délka:", "delka:", "length:")):
            v = _safe_float(l.split(":", 1)[-1])
            if v:
                result["length"] = v
        elif any(kw in ll for kw in ("šířka:", "sirka:", "beam:")):
            v = _safe_float(l.split(":", 1)[-1])
            if v:
                result["beam"] = v
        elif any(kw in ll for kw in ("ponor:", "draft:")):
            v = _safe_float(l.split(":", 1)[-1])
            if v:
                result["draft"] = v
        elif any(kw in ll for kw in ("rok výroby:", "rok:", "year:")):
            m = re.search(r"(20\d{2}|19\d{2})", l)
            if m:
                result["year_built"] = int(m.group(1))
        elif any(kw in ll for kw in ("domovský přístav:", "přístav:", "marina:", "port:")):
            parts = l.split(":", 1)
            if len(parts) == 2 and len(parts[1].strip()) > 2:
                result["port"] = parts[1].strip()
        elif any(kw in ll for kw in ("kauce:", "deposit:")):
            v = _safe_float(l.split(":", 1)[-1])
            if v:
                result["deposit"] = v
        elif any(kw in ll for kw in ("transit log:", "service pack:", "service fee:")):
            v = _safe_float(l.split(":", 1)[-1])
            if v:
                result["service_fee"] = v
    return result


def read_all_files_recursively(folder_path: str):
    all_texts = []
    summary_files = []
    priority_files = []
    other_files = []
    for root, _, files in os.walk(folder_path):
        for f in files:
            full_p = os.path.join(root, f)
            rel_p = os.path.relpath(full_p, folder_path)
            if any(kw in f.lower() for kw in ("crew", "posad", "list", "manifest", "pasazer", "passenger", "charter", "voucher", "contract")):
                priority_files.append((full_p, rel_p))
            else:
                other_files.append((full_p, rel_p))
    for full_p, rel_p in (priority_files + other_files)[:60]:
        t = extract_text_from_file(full_p)
        if t.strip():
            all_texts.append(f"\n==================== SOUBOR: {rel_p} ====================\n{t}\n")
            summary_files.append(rel_p)
    return "\n".join(all_texts), summary_files


def analyze_document_with_gemini(combined_text: str) -> Dict[str, Any]:
    if not settings.AI_ENABLED or not combined_text:
        return {}
    if not is_agy_configured() and not settings.GOOGLE_API_KEY:
        return {}

    prompt = f"""
Jsi Njořðr, AI asistent lodního deníku. Prozkoumej dodané podklady k plavbě a extrahuj strukturovaná data.
Odpověz POUZE platným JSON objektem bez markdown značek:
{{
  "vessel_name": null,
  "vessel_type": null,
  "length": null,
  "beam": null,
  "draft": null,
  "year_built": null,
  "port": null,
  "flag_state": null,
  "mmsi": null,
  "call_sign": null,
  "deposit": null,
  "service_fee": null,
  "voyage_from": null,
  "voyage_to": null,
  "voyage_start_date": null,
  "voyage_end_date": null,
  "skipper_name": null,
  "crew_members": [],
  "log_entry_notes": null
}}

PODKLADY:
{combined_text[:32000]}
"""
    if is_agy_configured():
        try:
            agy_res = call_agy_generate_sync(
                prompt,
                tier="complex",
                json_schema=DOCUMENT_EXTRACTION_SCHEMA,
            )
            structured = agy_res.get("structured_output")
            if isinstance(structured, dict):
                return structured
            resp_text = str(agy_res.get("text") or "").strip()
            resp_text = re.sub(r"^```(?:json)?\s*", "", resp_text, flags=re.MULTILINE)
            resp_text = re.sub(r"\s*```$", "", resp_text, flags=re.MULTILINE)
            if resp_text:
                parsed = json.loads(resp_text)
                if isinstance(parsed, dict):
                    return parsed
        except Exception as e:
            logger.warning("agy bridge document analysis failed: %s", e)

    if not settings.GOOGLE_API_KEY:
        return {}

    models_to_try = [settings.GEMINI_MODEL]
    for fallback in ("gemini-2.5-flash", "gemini-2.0-flash"):
        if fallback not in models_to_try:
            models_to_try.append(fallback)

    headers = {"x-goog-api-key": settings.GOOGLE_API_KEY}
    payload = {"contents": [{"parts": [{"text": prompt}]}]}

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        try:
            with httpx.Client(timeout=45.0) as client:
                res = client.post(url, headers=headers, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
                    resp_text = next((p.get("text", "") for p in parts if not p.get("thought") and p.get("text")), "")
                    resp_text = re.sub(r"^```(?:json)?\s*", "", resp_text.strip(), flags=re.MULTILINE)
                    resp_text = re.sub(r"\s*```$", "", resp_text, flags=re.MULTILINE)
                    if resp_text:
                        return json.loads(resp_text)
                else:
                    logger.warning("Gemini %s document analysis HTTP %s", model_name, res.status_code)
        except Exception as e:
            logger.warning("Gemini %s document analysis failed: %s", model_name, e)
    return {}


def parse_crew_from_csv_file(file_path: str) -> List[Dict[str, Any]]:
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in (".csv", ".tsv"):
        return []
    raw_text = extract_text_from_file(file_path)
    if not raw_text:
        return []
    delimiter = "\t" if ext == ".tsv" else (";" if ";" in raw_text.splitlines()[0] else ",")
    rows = list(csv.reader(raw_text.splitlines(), delimiter=delimiter))
    if not rows:
        return []
    header = [c.strip().lower() for c in rows[0]]
    col_map = {}
    for idx, cell in enumerate(header):
        if "přezdívka" in cell or "prezdivka" in cell or "nick" in cell:
            col_map["nickname"] = idx
        elif "příjmení" in cell or "prijmeni" in cell or "last" in cell or "surname" in cell:
            col_map["last_name"] = idx
        elif "jméno" in cell or "jmeno" in cell or "first" in cell or "name" in cell:
            col_map["first_name"] = idx
        elif "role" in cell or "funkce" in cell or "pozice" in cell:
            col_map["role"] = idx
        elif "pas" in cell or "op" in cell or "passport" in cell or "doklad" in cell:
            col_map["passport_number"] = idx
        elif "narozen" in cell or "birth" in cell or "dob" in cell:
            col_map["date_of_birth"] = idx
    if "first_name" not in col_map:
        return []
    crew = []
    for row in rows[1:]:
        if not row or not any(c.strip() for c in row):
            continue
        fn = row[col_map["first_name"]].strip() if col_map["first_name"] < len(row) else ""
        ln = row[col_map["last_name"]].strip() if "last_name" in col_map and col_map["last_name"] < len(row) else ""
        if not fn:
            continue
        crew.append({
            "first_name": fn,
            "last_name": ln,
            "nickname": row[col_map["nickname"]].strip() if "nickname" in col_map and col_map["nickname"] < len(row) else None,
            "role": row[col_map["role"]].strip() if "role" in col_map and col_map["role"] < len(row) else "Posádka",
            "passport_number": row[col_map["passport_number"]].strip() if "passport_number" in col_map and col_map["passport_number"] < len(row) else None,
            "date_of_birth": row[col_map["date_of_birth"]].strip() if "date_of_birth" in col_map and col_map["date_of_birth"] < len(row) else None,
        })
    return crew


def process_voyage_document_ai(db: Session, doc_id: str) -> Dict[str, Any]:
    """Analyze a local voyage document inside a single DB transaction."""
    if not settings.AI_ENABLED:
        return {"status": "disabled"}

    doc = db.query(VoyageDocument).filter(VoyageDocument.id == str(doc_id)).first()
    if not doc:
        return {"status": "error", "message": "Document not found"}

    if doc.doc_type == "url" or doc.url:
        doc.ai_status = "error"
        doc.ai_summary = "Vzdálená analýza URL vyžaduje samostatný zabezpečený fetcher."
        db.flush()
        return {"status": "error", "message": doc.ai_summary}

    doc.ai_status = "processing"
    db.flush()

    raw_text = ""
    extracted_crew: List[Dict[str, Any]] = []

    try:
        if doc.doc_type == "folder" and doc.file_path and os.path.isdir(doc.file_path):
            raw_text, _ = read_all_files_recursively(doc.file_path)
            for root, _, files in os.walk(doc.file_path):
                for f in files:
                    if f.lower().endswith((".csv", ".tsv")):
                        extracted_crew.extend(parse_crew_from_csv_file(os.path.join(root, f)))
        elif doc.file_path and os.path.isfile(doc.file_path):
            raw_text = extract_text_from_file(doc.file_path)
            if doc.file_path.lower().endswith((".csv", ".tsv")):
                extracted_crew.extend(parse_crew_from_csv_file(doc.file_path))

        combined_text = f"NÁZEV: {doc.title}\n\n{raw_text}"
        gemini_data = analyze_document_with_gemini(combined_text) or {}
        fallback_data = smart_parse_text_fallback(combined_text)
        for k, v in fallback_data.items():
            if not gemini_data.get(k) and v:
                gemini_data[k] = v

        if isinstance(gemini_data.get("crew_members"), list):
            extracted_crew = gemini_data["crew_members"] + extracted_crew

        vessel_id = doc.vessel_id
        logbook_id = doc.logbook_id
        if not vessel_id and logbook_id:
            lb = db.query(Logbook).filter(Logbook.id == logbook_id).first()
            vessel_id = lb.vessel_id if lb else None

        vessel = db.query(Vessel).filter(Vessel.id == vessel_id).first() if vessel_id else None
        logbook = db.query(Logbook).filter(Logbook.id == logbook_id).first() if logbook_id else None

        if not vessel:
            raise ValueError("Document must be linked to an authorized vessel before analysis")

        def sanitize_field(val: Optional[str], max_len: int = 60) -> Optional[str]:
            if not val:
                return None
            clean = re.sub(r"<[^>]+>", " ", str(val))
            clean = re.sub(r"\s+", " ", clean).strip()
            if not clean or any(b in clean for b in ("<", ">", "{", "}")) or len(clean) > max_len:
                return None
            return clean

        summary_sections = [f"Analýza zdroje: {doc.title}"]
        updated_specs = []

        if gemini_data.get("vessel_name"):
            v_name = sanitize_vessel_name(gemini_data.get("vessel_name"), doc.title)
            if v_name and v_name != vessel.name:
                vessel.name = v_name
                updated_specs.append(f"název={v_name}")
        for field, conv in (
            ("length", _safe_float),
            ("beam", _safe_float),
            ("draft", _safe_float),
            ("year_built", _safe_int),
        ):
            val = conv(gemini_data.get(field))
            if val is not None and val > 0 and getattr(vessel, field) != val:
                setattr(vessel, field, val)
                updated_specs.append(f"{field}={val}")
        for field, max_len in (("vessel_type", 50), ("port", 100), ("flag_state", 5), ("mmsi", 20), ("call_sign", 20)):
            val = sanitize_field(gemini_data.get(field), max_len)
            if val and getattr(vessel, field) != val:
                setattr(vessel, field, val)
                updated_specs.append(f"{field}={val}")

        # Avoid duplicating deposit/service fee expenses on repeated runs
        for key, desc in (
            ("deposit", "Vratná kauce za plavidlo (Charter Deposit)"),
            ("service_fee", "Povinné poplatky plavidla (Transit log / Service pack)"),
        ):
            amt = _safe_float(gemini_data.get(key))
            if amt and amt > 0:
                exists = db.query(CashboxExpense.id).filter_by(vessel_id=vessel.id, description=desc).first()
                if not exists:
                    db.add(CashboxExpense(
                        vessel_id=vessel.id,
                        payer_name="AI Auto-Import",
                        category="pristav" if key == "deposit" else "ostatni",
                        amount=amt,
                        currency="EUR",
                        description=desc,
                    ))
                    updated_specs.append(f"{key}=EUR {amt}")

        if updated_specs:
            summary_sections.append(f"Parametry lodi aktualizovány: {', '.join(updated_specs)}")

        updated_route = []
        voy_from = sanitize_field(gemini_data.get("voyage_from"), 255)
        voy_to = sanitize_field(gemini_data.get("voyage_to"), 255)
        if logbook:
            if voy_from and voy_from != logbook.voyage_from:
                logbook.voyage_from = voy_from
                updated_route.append(f"start={voy_from}")
            if voy_to and voy_to != logbook.voyage_to:
                logbook.voyage_to = voy_to
                updated_route.append(f"cíl={voy_to}")
            if gemini_data.get("log_entry_notes") and logbook.status != "closed":
                db.add(LogEntry(
                    logbook_id=str(logbook.id),
                    timestamp=_utcnow(),
                    notes=f"[AI] {gemini_data['log_entry_notes']}",
                    category="navigation",
                ))
        if updated_route:
            summary_sections.append(f"Trasa plavby: {', '.join(updated_route)}")

        added_crew_count = 0
        existing_names = {
            f"{c.first_name or ''} {c.last_name or ''}".strip().lower()
            for c in db.query(CrewMember).filter(CrewMember.vessel_id == str(vessel.id)).all()
        }
        skipper_name = (gemini_data.get("skipper_name") or "").strip().lower()
        for c_data in extracted_crew:
            if not isinstance(c_data, dict):
                continue
            fn = fix_mojibake(str(c_data.get("first_name") or ""))
            ln = fix_mojibake(str(c_data.get("last_name") or ""))
            nick = fix_mojibake(str(c_data.get("nickname") or "")) or None
            if not fn and not ln and c_data.get("name"):
                parts = str(c_data["name"]).strip().split(None, 1)
                fn = parts[0]
                ln = parts[1] if len(parts) > 1 else ""
            full_name = f"{fn} {ln}".strip()
            if not full_name:
                continue
            key = full_name.lower()
            if key in existing_names:
                continue
            role = str(c_data.get("role") or "Posádka").strip()[:50]
            if skipper_name and (skipper_name in key or key in skipper_name):
                role = "Skipper (Kapitán)"
            nat = sanitize_field(c_data.get("nationality"), 5)
            db.add(CrewMember(
                vessel_id=str(vessel.id),
                first_name=fn[:100] or None,
                last_name=ln[:100] or None,
                nickname=nick[:100] if nick else None,
                name=full_name[:255],
                role=role,
                passport_number=sanitize_field(c_data.get("passport_number"), 50),
                date_of_birth=parse_dob(c_data.get("date_of_birth")),
                nationality=nat,
                include_in_watches=(role != "Skipper (Kapitán)"),
                include_in_galley=True,
            ))
            existing_names.add(key)
            added_crew_count += 1

        if added_crew_count:
            summary_sections.append(f"Přidáno {added_crew_count} nových členů posádky.")

        # Save summary strictly inside document's own directory (never outside tenant scope)
        if doc.file_path:
            target_dir = Path(doc.file_path) if os.path.isdir(doc.file_path) else Path(doc.file_path).parent
            if target_dir.is_dir():
                summary_file = target_dir / "ai_voyage_summary.md"
                summary_file.write_text("# AI Souhrn podkladu\n\n" + "\n".join(summary_sections) + "\n", encoding="utf-8")

        doc.ai_status = "completed"
        doc.ai_summary = "\n".join(summary_sections)
        doc.extracted_data = {
            "summary": doc.ai_summary,
            "crew_found": len(extracted_crew),
            "added_crew_count": added_crew_count,
            "updated_specs": updated_specs,
            "updated_route": updated_route,
        }
        db.flush()
        return {
            "status": "success",
            "doc_id": str(doc.id),
            "ai_status": doc.ai_status,
            "summary": doc.ai_summary,
            "added_crew_count": added_crew_count,
        }
    except Exception as err:
        db.rollback()
        doc_row = db.query(VoyageDocument).filter(VoyageDocument.id == str(doc_id)).first()
        if doc_row:
            doc_row.ai_status = "error"
            doc_row.ai_summary = f"Chyba při analýze: {err}"
            db.flush()
        logger.warning("Document AI analysis failed for %s: %s", doc_id, err)
        return {"status": "error", "message": str(err)}
