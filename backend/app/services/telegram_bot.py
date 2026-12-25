"""Telegram Bot Service for Logbook (safe direct logging, no CLI subprocess execution)."""
import asyncio
import base64
import json
import logging
import math
import os
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models import Vessel, Logbook, LogEntry, GpsPoint, Media
from app.services.units import format_coords

logger = logging.getLogger(__name__)
_PRAGUE_TZ = ZoneInfo("Europe/Prague")

_CARDINAL_TO_DEG = {
    "N": 0.0, "S": 0.0,
    "NNE": 22.5, "SSV": 22.5,
    "NE": 45.0, "SV": 45.0,
    "ENE": 67.5, "VSV": 67.5,
    "E": 90.0, "V": 90.0,
    "ESE": 112.5, "VJV": 112.5,
    "SE": 135.0, "JV": 135.0,
    "SSE": 157.5, "JJV": 157.5,
    "J": 180.0,
    "SSW": 202.5, "JJZ": 202.5,
    "SW": 225.0, "JZ": 225.0,
    "WSW": 247.5, "ZJZ": 247.5,
    "W": 270.0, "Z": 270.0,
    "WNW": 292.5, "ZSZ": 292.5,
    "NW": 315.0, "SZ": 315.0,
    "NNW": 337.5, "SSZ": 337.5,
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _valid_coords(lat: float, lng: float) -> bool:
    return math.isfinite(lat) and math.isfinite(lng) and -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0


def _parse_wind_dir(val):
    if val is None:
        return None
    s = str(val).strip().upper()
    if s in _CARDINAL_TO_DEG:
        return _CARDINAL_TO_DEG[s]
    try:
        num = float(s.replace("°", ""))
        return num % 360.0 if math.isfinite(num) else None
    except ValueError:
        return None


def _safe_float(val):
    if val is None:
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


async def run_telegram_bot():
    """Background task running the Telegram Bot long-polling loop."""
    token = settings.TELEGRAM_BOT_TOKEN
    chat_id = settings.TELEGRAM_CHAT_ID
    if not token or not chat_id:
        logger.warning("Telegram Bot: Configuration missing (token or chat_id not set).")
        return

    async with httpx.AsyncClient(timeout=40.0) as client:
        try:
            res = await client.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10.0)
            if res.status_code != 200:
                logger.error("Telegram Bot: Token verification failed with HTTP %s", res.status_code)
                return
            bot_info = res.json().get("result", {})
            logger.info("Telegram Bot connected as @%s", bot_info.get("username"))
            await send_telegram_reply(
                token,
                chat_id,
                "Njoror (Lodní deník) je aktivní. Napiš /help pro seznam příkazů.",
                client=client,
            )
        except Exception as e:
            logger.error("Telegram Bot verification error: %s", e)
            return

        offset = 0
        while True:
            try:
                url = f"https://api.telegram.org/bot{token}/getUpdates?offset={offset}&timeout=30"
                res = await client.get(url, timeout=35.0)
                if res.status_code != 200:
                    await asyncio.sleep(5)
                    continue
                for update in res.json().get("result", []):
                    offset = update.get("update_id", 0) + 1
                    is_edit = "edited_message" in update
                    message = update.get("message") or update.get("edited_message")
                    if not message:
                        continue
                    if message.get("chat", {}).get("id") != chat_id:
                        continue
                    await process_telegram_message(message, token, chat_id, is_edit=is_edit, client=client)
            except asyncio.CancelledError:
                logger.info("Telegram Bot listener cancelled.")
                break
            except Exception as e:
                logger.warning("Telegram Bot loop error: %s", e)
                await asyncio.sleep(5)


async def process_telegram_message(
    message: dict,
    token: str,
    chat_id: int,
    is_edit: bool = False,
    client: httpx.AsyncClient | None = None,
):
    text = (message.get("text") or "").strip()
    photo = message.get("photo")
    voice = message.get("voice")
    location = message.get("location")
    caption = (message.get("caption") or "").strip()

    db: Session = SessionLocal()
    try:
        active_logbook = db.execute(
            select(Logbook).where(Logbook.status == "active").order_by(Logbook.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        vessel = None
        if active_logbook and active_logbook.vessel_id:
            vessel = db.execute(select(Vessel).where(Vessel.id == active_logbook.vessel_id)).scalar_one_or_none()
        if not vessel:
            vessel = db.execute(select(Vessel).order_by(Vessel.created_at.asc()).limit(1)).scalar_one_or_none()
        if not vessel:
            await send_telegram_reply(token, chat_id, "V databázi nebyla nalezena žádná loď.", client=client)
            return

        logbook = active_logbook if (active_logbook and active_logbook.vessel_id == vessel.id) else None

        if text.startswith("/start") or text.startswith("/help"):
            help_msg = (
                "Příkazy lodního deníku Njoror:\n"
                "• /status — stav aktivní plavby\n"
                "• /vessel — informace o lodi\n"
                "• /gps [lat] [lng] — uložení GPS souřadnic\n"
                "• /mob — nouzový záznam MUŽ PŘES PALUBU\n"
                "• Sdílená poloha / Live Location — automatické ukládání GPS\n"
                "• Textová zpráva — zápis přímo do aktivního deníku\n"
                "• Fotka / hlasová zpráva — uložení do deníku"
            )
            await send_telegram_reply(token, chat_id, help_msg, client=client)
            return

        if text.startswith("/vessel"):
            await send_telegram_reply(
                token,
                chat_id,
                f"Loď: {vessel.name}\nTyp: {vessel.vessel_type or 'Neuvedeno'}\n"
                f"MMSI: {vessel.mmsi or 'Neuvedeno'}\nDélka: {vessel.length or 'Neuvedeno'} m\n"
                f"Přístav: {vessel.port or 'Neuvedeno'}",
                client=client,
            )
            return

        if text.startswith("/gps"):
            parts = text.split()
            if len(parts) < 3:
                await send_telegram_reply(token, chat_id, "Formát: /gps [latitude] [longitude]", client=client)
                return
            try:
                lat, lng = float(parts[1]), float(parts[2])
            except ValueError:
                await send_telegram_reply(token, chat_id, "Neplatné souřadnice.", client=client)
                return
            if not _valid_coords(lat, lng):
                await send_telegram_reply(token, chat_id, "Souřadnice musí být v rozsahu -90..90 a -180..180.", client=client)
                return
            db.add(GpsPoint(vessel_id=vessel.id, timestamp=_utcnow(), latitude=lat, longitude=lng, source="telegram"))
            db.commit()
            await send_telegram_reply(token, chat_id, f"GPS uloženo: {format_coords(lat, lng, 5)}", client=client)
            return

        if location:
            lat = _safe_float(location.get("latitude"))
            lng = _safe_float(location.get("longitude"))
            if lat is None or lng is None or not _valid_coords(lat, lng):
                if not is_edit:
                    await send_telegram_reply(token, chat_id, "Neplatná sdílená poloha.", client=client)
                return
            db.add(GpsPoint(vessel_id=vessel.id, timestamp=_utcnow(), latitude=lat, longitude=lng, source="telegram"))
            db.commit()
            if not is_edit:
                await send_telegram_reply(token, chat_id, f"Poloha uložena: {format_coords(lat, lng, 5)}", client=client)
            return

        if is_edit:
            return

        latest_gps = db.execute(
            select(GpsPoint).where(GpsPoint.vessel_id == vessel.id).order_by(GpsPoint.timestamp.desc()).limit(1)
        ).scalar_one_or_none()
        lat = latest_gps.latitude if latest_gps else None
        lng = latest_gps.longitude if latest_gps else None

        if text.startswith("/mob"):
            now_utc = _utcnow()
            local_time_str = now_utc.replace(tzinfo=timezone.utc).astimezone(_PRAGUE_TZ).strftime("%H:%M:%S %Z")
            pos_str = format_coords(lat, lng, 5) if (lat is not None and lng is not None) else "neznámá (žádná GPS data)"

            weather = {"temp": None, "wind": None, "pressure": None}
            if lat is not None and lng is not None:
                try:
                    w_url = (
                        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lng}"
                        f"&current=temperature_2m,surface_pressure,wind_speed_10m"
                    )
                    if client is not None:
                        w_res = await client.get(w_url, timeout=5.0)
                    else:
                        async with httpx.AsyncClient() as tmp:
                            w_res = await tmp.get(w_url, timeout=5.0)
                    if w_res.status_code == 200:
                        w_data = w_res.json().get("current") or {}
                        weather["temp"] = _safe_float(w_data.get("temperature_2m"))
                        w_kmh = _safe_float(w_data.get("wind_speed_10m"))
                        weather["wind"] = round(w_kmh / 1.852, 1) if w_kmh is not None else None
                        weather["pressure"] = _safe_float(w_data.get("surface_pressure"))
                except Exception:
                    pass

            entry_id_str = "N/A"
            if logbook:
                entry = LogEntry(
                    id=str(uuid.uuid4()),
                    logbook_id=logbook.id,
                    timestamp=now_utc,
                    latitude=lat,
                    longitude=lng,
                    temperature=weather["temp"],
                    wind_speed=weather["wind"],
                    pressure=weather["pressure"],
                    notes=f"EMERGENCY: MAN OVERBOARD! Muž přes palubu. Pozice: {pos_str}",
                    category="safety",
                )
                db.add(entry)
                db.commit()
                entry_id_str = entry.id

            await send_telegram_reply(
                token,
                chat_id,
                f"MAN OVERBOARD! MUŽ PŘES PALUBU!\nPozice: {pos_str}\nČas: {local_time_str}\nZáznam ID: {entry_id_str}",
                client=client,
            )
            return

        if text.startswith("/status"):
            if not logbook:
                await send_telegram_reply(token, chat_id, "Nemáte žádný aktivní lodní deník.", client=client)
                return
            latest_entry = db.execute(
                select(LogEntry).where(LogEntry.logbook_id == logbook.id).order_by(LogEntry.timestamp.desc()).limit(1)
            ).scalar_one_or_none()
            msg = (
                f"Aktivní plavba: {logbook.title}\n"
                f"Trasa: {logbook.voyage_from or '—'} -> {logbook.voyage_to or '—'}\n"
            )
            if latest_entry:
                msg += (
                    f"Poslední záznam ({latest_entry.timestamp.strftime('%Y-%m-%d %H:%M UTC')}):\n"
                    f"Pozice: {format_coords(latest_entry.latitude, latest_entry.longitude, 4)}\n"
                    f"Poznámka: {latest_entry.notes or 'Bez textu'}"
                )
            else:
                msg += "Zatím bez zápisů."
            await send_telegram_reply(token, chat_id, msg, client=client)
            return

        if not logbook:
            await send_telegram_reply(token, chat_id, "Nemáte otevřený aktivní lodní deník.", client=client)
            return

        # Plain text message -> safely create a LogEntry (NO subprocess / CLI execution!)
        if text:
            entry = LogEntry(
                logbook_id=logbook.id,
                timestamp=_utcnow(),
                latitude=lat,
                longitude=lng,
                notes=text,
                category="navigation",
            )
            db.add(entry)
            db.commit()
            await send_telegram_reply(
                token,
                chat_id,
                f"Zápis uložen do deníku '{logbook.title}' ({format_coords(lat, lng, 4)}).",
                client=client,
            )
            return

        if photo:
            file_id = photo[-1].get("file_id")
            if not file_id:
                await send_telegram_reply(token, chat_id, "Chybí ID fotografie.", client=client)
                return
            http_client = client or httpx.AsyncClient(timeout=20.0)
            try:
                file_res = await http_client.get(f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}", timeout=15.0)
                if file_res.status_code == 200:
                    file_path = file_res.json().get("result", {}).get("file_path")
                    if file_path:
                        img_res = await http_client.get(f"https://api.telegram.org/file/bot{token}/{file_path}", timeout=20.0)
                        if img_res.status_code == 200:
                            media_dir = os.path.join(settings.STORAGE_PATH, "media")
                            os.makedirs(media_dir, exist_ok=True)
                            filename = f"tg_{uuid.uuid4().hex}.jpg"
                            with open(os.path.join(media_dir, filename), "wb") as f:
                                f.write(img_res.content)
                            log_entry = LogEntry(
                                logbook_id=logbook.id,
                                timestamp=_utcnow(),
                                latitude=lat,
                                longitude=lng,
                                notes=caption or "Fotka z Telegramu",
                                category="media",
                            )
                            db.add(log_entry)
                            db.flush()
                            db.add(Media(
                                entry_id=log_entry.id,
                                type="photo",
                                url=f"/api/v1/media/{filename}",
                                file_size=len(img_res.content),
                                gps_latitude=lat,
                                gps_longitude=lng,
                            ))
                            db.commit()
                            await send_telegram_reply(token, chat_id, "Fotografie uložena k deníku.", client=client)
                            return
            finally:
                if client is None:
                    await http_client.aclose()
            await send_telegram_reply(token, chat_id, "Nepodařilo se stáhnout fotografii.", client=client)
            return

        if voice:
            if not settings.AI_ENABLED or not settings.GOOGLE_API_KEY:
                await send_telegram_reply(token, chat_id, "AI přepis hlasových zpráv je vypnutý nebo chybí API klíč.", client=client)
                return
            file_id = voice.get("file_id")
            http_client = client or httpx.AsyncClient(timeout=30.0)
            try:
                file_res = await http_client.get(f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}", timeout=15.0)
                if file_res.status_code != 200:
                    await send_telegram_reply(token, chat_id, "Nepodařilo se získat hlasovou nahrávku.", client=client)
                    return
                file_path = file_res.json().get("result", {}).get("file_path")
                voice_res = await http_client.get(f"https://api.telegram.org/file/bot{token}/{file_path}", timeout=20.0)
                if voice_res.status_code != 200:
                    await send_telegram_reply(token, chat_id, "Nepodařilo se stáhnout hlasovou nahrávku.", client=client)
                    return
                base64_audio = base64.b64encode(voice_res.content).decode("utf-8")
                gemini_url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent"
                payload = {
                    "contents": [{
                        "parts": [
                            {"inlineData": {"mimeType": "audio/ogg", "data": base64_audio}},
                            {"text": (
                                "Analyzuj hlasovou zprávu kapitána a vrať POUZE platný JSON: "
                                '{"notes":"přepis","course":null,"speed":null,"wind_direction":null,'
                                '"wind_speed":null,"pressure":null,"temperature":null,"category":"navigation"}'
                            )},
                        ]
                    }],
                    "generationConfig": {"responseMimeType": "application/json"},
                }
                g_res = await http_client.post(
                    gemini_url,
                    headers={"x-goog-api-key": settings.GOOGLE_API_KEY},
                    json=payload,
                    timeout=30.0,
                )
                if g_res.status_code != 200:
                    await send_telegram_reply(token, chat_id, f"Chyba Gemini API (HTTP {g_res.status_code}).", client=client)
                    return
                candidates = g_res.json().get("candidates") or []
                parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
                text_resp = next((p.get("text") for p in parts if not p.get("thought") and p.get("text")), "")
                structured = json.loads(text_resp.strip())
                entry = LogEntry(
                    logbook_id=logbook.id,
                    timestamp=_utcnow(),
                    latitude=lat,
                    longitude=lng,
                    course=_safe_float(structured.get("course")),
                    speed=_safe_float(structured.get("speed")),
                    wind_direction=_parse_wind_dir(structured.get("wind_direction")),
                    wind_speed=_safe_float(structured.get("wind_speed")),
                    pressure=_safe_float(structured.get("pressure")),
                    temperature=_safe_float(structured.get("temperature")),
                    notes=structured.get("notes") or "Hlasový zápis",
                    category=structured.get("category") or "navigation",
                )
                db.add(entry)
                db.commit()
                await send_telegram_reply(token, chat_id, f"Hlasový zápis uložen: {entry.notes}", client=client)
            finally:
                if client is None:
                    await http_client.aclose()
    except Exception as e:
        logger.exception("Telegram Bot processing error: %s", e)
        db.rollback()
        await send_telegram_reply(token, chat_id, "Chyba při ukládání záznamu.", client=client)
    finally:
        db.close()


async def send_telegram_reply(
    token: str,
    chat_id: int,
    text: str,
    client: httpx.AsyncClient | None = None,
):
    """Send plain-text reply (safe against Markdown injection/parse errors)."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text[:4000]}
    try:
        if client is not None:
            await client.post(url, json=payload, timeout=10.0)
        else:
            async with httpx.AsyncClient() as tmp:
                await tmp.post(url, json=payload, timeout=10.0)
    except Exception as e:
        logger.warning("Failed to send Telegram reply: %s", e)
