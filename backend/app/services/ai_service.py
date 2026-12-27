"""Centralized LLM & Gemini Audio service for Logbook."""
import base64
import logging
from typing import Optional
import httpx
from app.config import settings
from app.services.units import (
    format_vessel_speed,
    format_wind_speed,
    format_distance,
    format_depth,
    format_temperature,
    format_pressure,
    format_coords,
)

logger = logging.getLogger(__name__)


def _extract_gemini_text(data: dict) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini response contained no candidates")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    for part in parts:
        if not part.get("thought") and part.get("text"):
            return str(part["text"]).strip()
    raise RuntimeError("Gemini response contained no text content")


def is_agy_configured() -> bool:
    return bool(settings.AI_ENABLED and (settings.AGY_BRIDGE_SOCKET or settings.AGY_BRIDGE_URL))


def is_voice_ai_configured() -> bool:
    return bool(settings.AI_ENABLED and (is_agy_configured() or settings.GOOGLE_API_KEY))


def _agy_model_for_tier(tier: str) -> str:
    return settings.AGY_MODEL_COMPLEX if tier == "complex" else settings.AGY_MODEL_DEFAULT


def _agy_async_client(timeout: float) -> httpx.AsyncClient:
    if settings.AGY_BRIDGE_SOCKET:
        transport = httpx.AsyncHTTPTransport(uds=settings.AGY_BRIDGE_SOCKET)
        return httpx.AsyncClient(transport=transport, base_url="http://agy-bridge", timeout=timeout)
    return httpx.AsyncClient(base_url=(settings.AGY_BRIDGE_URL or "").rstrip("/"), timeout=timeout)


def _agy_sync_client(timeout: float) -> httpx.Client:
    if settings.AGY_BRIDGE_SOCKET:
        transport = httpx.HTTPTransport(uds=settings.AGY_BRIDGE_SOCKET)
        return httpx.Client(transport=transport, base_url="http://agy-bridge", timeout=timeout)
    return httpx.Client(base_url=(settings.AGY_BRIDGE_URL or "").rstrip("/"), timeout=timeout)


async def call_agy_generate(
    prompt: str,
    *,
    tier: str = "default",
    json_schema: Optional[dict] = None,
) -> dict:
    if not is_agy_configured():
        raise RuntimeError("agy bridge is not configured")
    model = _agy_model_for_tier(tier)
    timeout_s = int(min(max(settings.AGY_TIMEOUT_SECONDS, 15.0), 120.0))
    payload = {
        "prompt": prompt,
        "tier": tier,
        "model": model,
        "json_schema": json_schema,
        "timeout_s": timeout_s,
    }
    async with _agy_async_client(timeout=timeout_s + 20.0) as client:
        res = await client.post("/v1/generate", json=payload)
        if res.status_code != 200:
            raise RuntimeError(f"agy bridge returned HTTP {res.status_code}")
        data = res.json()
        if not isinstance(data, dict):
            raise RuntimeError("agy bridge returned invalid payload")
        return data


def call_agy_generate_sync(
    prompt: str,
    *,
    tier: str = "default",
    json_schema: Optional[dict] = None,
) -> dict:
    if not is_agy_configured():
        raise RuntimeError("agy bridge is not configured")
    model = _agy_model_for_tier(tier)
    timeout_s = int(min(max(settings.AGY_TIMEOUT_SECONDS, 15.0), 120.0))
    payload = {
        "prompt": prompt,
        "tier": tier,
        "model": model,
        "json_schema": json_schema,
        "timeout_s": timeout_s,
    }
    with _agy_sync_client(timeout=timeout_s + 20.0) as client:
        res = client.post("/v1/generate", json=payload)
        if res.status_code != 200:
            raise RuntimeError(f"agy bridge returned HTTP {res.status_code}")
        data = res.json()
        if not isinstance(data, dict):
            raise RuntimeError("agy bridge returned invalid payload")
        return data


async def call_llm(prompt: str, *, tier: str = "default") -> str:
    """Call agy bridge first, falling back to Google Gemini API and OpenRouter API."""
    if not settings.AI_ENABLED:
        raise RuntimeError("AI is disabled")

    if is_agy_configured():
        try:
            data = await call_agy_generate(prompt, tier=tier)
            text = str(data.get("text") or "").strip()
            if text:
                return text
            logger.warning("agy bridge returned empty text (tier=%s)", tier)
        except Exception as e:
            logger.warning("agy bridge call failed (tier=%s): %s", tier, e)

    if settings.GOOGLE_API_KEY:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent"
            headers = {"x-goog-api-key": settings.GOOGLE_API_KEY}
            payload = {"contents": [{"parts": [{"text": prompt}]}]}
            async with httpx.AsyncClient() as client:
                res = await client.post(url, headers=headers, json=payload, timeout=20.0)
                if res.status_code == 200:
                    return _extract_gemini_text(res.json())
                logger.warning("Gemini API returned HTTP %s", res.status_code)
        except Exception as e:
            logger.warning("Gemini API call failed: %s", e)

    if settings.OPENROUTER_API_KEY:
        try:
            url = "https://openrouter.ai/api/v1/chat/completions"
            headers = {
                "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
                "HTTP-Referer": settings.APP_PUBLIC_URL,
                "X-Title": "Logbook",
            }
            payload = {
                "model": settings.OPENROUTER_MODEL,
                "messages": [{"role": "user", "content": prompt}],
            }
            async with httpx.AsyncClient() as client:
                res = await client.post(url, json=payload, headers=headers, timeout=20.0)
                if res.status_code == 200:
                    data = res.json()
                    return data["choices"][0]["message"]["content"].strip()
                logger.warning("OpenRouter API returned HTTP %s", res.status_code)
        except Exception as e:
            logger.warning("OpenRouter API call failed: %s", e)

    raise RuntimeError("No LLM API keys configured or call failed.")


async def generate_hourly_log_entry(
    vessel_name: str,
    current_time_str: str,
    lat: float,
    lng: float,
    location_info: dict,
    avg_speed: float,
    weather: dict,
    last_entries: list = None,
) -> str:
    """Generate professional captain's log for the hourly automatic entry."""
    memory_context = ""
    if last_entries:
        memory_context = "\n=== PAMĚŤ: PŘEDCHOZÍ ZÁPISY DENÍKU ===\n"
        for entry in reversed(last_entries):
            entry_time = (
                entry.timestamp.strftime("%d. %m. %Y %H:%M")
                if hasattr(entry, "timestamp") and hasattr(entry.timestamp, "strftime")
                else (entry.get("timestamp") if isinstance(entry, dict) else entry)
            )
            entry_notes = (
                entry.notes
                if hasattr(entry, "notes")
                else (entry.get("notes") if isinstance(entry, dict) else entry)
            )
            memory_context += f"- [{entry_time}] {entry_notes}\n"
        memory_context += "=======================================\n"

    coords_fmt = format_coords(lat, lng, decimals=5)
    speed_fmt = format_vessel_speed(avg_speed)
    wind_fmt = format_wind_speed(weather.get("wind_speed"))
    temp_fmt = format_temperature(weather.get("temperature"))
    press_fmt = format_pressure(weather.get("pressure"))

    prompt = f"""
Jsi Njoror, AI asistent lodního deníku na lodi {vessel_name}.
Sestav profesionální námořní zápis do lodního deníku pro aktuální hodinu plavby v češtině.
{memory_context}
Telemetrická data a kontext pro tento zápis:
- Aktuální čas: {current_time_str}
- Pozice: {coords_fmt}
- Lokalita (reverzní geokódování): {location_info.get('display_name', 'otevřené moře')}
- Typ místa: {location_info.get('place_type', 'open_sea')} {f'({location_info.get("place_name")})' if location_info.get("place_name") else ''}
- Průměrná rychlost: {speed_fmt}
- Aktuální vítr: {wind_fmt}, směr {weather.get('wind_direction', 'N/A')}
- Synoptické značení větru (Wind barb): {weather.get('wind_barb', {}).get('text_description', 'N/A')}
- Tlak vzduchu: {press_fmt}
- Teplota vzduchu: {temp_fmt}
- Stav moře (Douglasova stupnice): {weather.get('sea_state', 'N/A')}
- Oblačnost: {weather.get('clouds', 'N/A')}%
- Výška vln / Swell: {(weather.get('marine') or {}).get('wave_height', 'N/A')} m / {(weather.get('marine') or {}).get('swell_wave_height', 'N/A')} m
- 3h tendence tlaku: {(weather.get('pressure_trend') or {}).get('delta_3h_hpa', 'N/A')} hPa ({(weather.get('pressure_trend') or {}).get('label', 'N/A')})
- Comfort Index: {(weather.get('comfort_index') or {}).get('score', 'N/A')}/100

STRIKTNÍ PRAVIDLA JEDNOTEK:
- Rychlost lodi: {speed_fmt}
- Vzdálenost: {format_distance(5.4)}
- Hloubka/ponor: {format_depth(6.0)}
- Vítr: {wind_fmt}
- Teplota: {temp_fmt}
- Tlak: {press_fmt}

Pokyny pro styl a kontinuitu:
- Zápis musí znít jako od zkušeného, stručného a věcného kapitána.
- Navazuj plynule na předchozí zápisy.
- Nepoužívej žádný úvodní ani závěrečný doprovodný text. Začni ihned textem zápisu (2 až 4 věty).
"""
    try:
        return await call_llm(prompt, tier="default")
    except Exception as e:
        logger.warning("Hourly LLM generation failed, using deterministic fallback: %s", e)
        parts = [f"Automatický zápis: Pozice {coords_fmt}.", f"Rychlost {speed_fmt}."]
        if weather.get("wind_speed") is not None:
            parts.append(f"Vítr {wind_fmt} {weather.get('wind_direction', '')}.".strip())
        if weather.get("pressure") is not None:
            parts.append(f"Tlak {press_fmt}.")
        return " ".join(parts)


async def generate_narrative_from_gps(
    start_time_str: str,
    end_time_str: str,
    start_lat: float,
    start_lng: float,
    end_lat: float,
    end_lng: float,
    avg_speed: float,
    max_speed: float,
    gps_points_count: int,
    language: str = "cs",
) -> str:
    """Generate narrative summary from GPS points array/metrics."""
    start_coords = format_coords(start_lat, start_lng, decimals=4)
    end_coords = format_coords(end_lat, end_lng, decimals=4)
    prompt = f"""
Jsi zkušený kapitán námořní jachty a píšeš lodní deník.
Na základě následujících telemetrických dat sestav souvislý námořní zápis.

Telemetrická data:
- Počáteční čas: {start_time_str}
- Konečný čas: {end_time_str}
- Počáteční pozice: {start_coords}
- Konečná pozice: {end_coords}
- Průměrná rychlost: {format_vessel_speed(avg_speed)}
- Maximální rychlost: {format_vessel_speed(max_speed)}
- Počet GPS bodů: {gps_points_count}

Piš přímo výsledek bez úvodu.
Odpovídej v jazyce: {language}
"""
    try:
        return await call_llm(prompt, tier="default")
    except Exception as e:
        logger.warning("Narrative LLM generation failed, using deterministic fallback: %s", e)
        if language == "cs":
            return (
                f"Automatický zápis deníku\n"
                f"Počáteční pozice: {start_coords}\n"
                f"Konečná pozice: {end_coords}\n"
                f"Průměrná rychlost: {format_vessel_speed(avg_speed)}\n"
                f"Maximální rychlost: {format_vessel_speed(max_speed)}\n"
                f"Počet GPS bodů: {gps_points_count}"
            )
        return (
            f"Auto Log Entry\n"
            f"Start position: {start_coords}\n"
            f"End position: {end_coords}\n"
            f"Average speed: {format_vessel_speed(avg_speed)}\n"
            f"Max speed: {format_vessel_speed(max_speed)}\n"
            f"GPS points: {gps_points_count}"
        )


async def transcribe_voice_note(audio_bytes: bytes, mime_type: str) -> str:
    """Transcribe and format an audio recording using agy bridge or Google Gemini API."""
    if not settings.AI_ENABLED:
        raise RuntimeError("AI is disabled")

    base64_audio = base64.b64encode(audio_bytes).decode("utf-8")
    prompt = (
        "Jsi Njoror, AI asistent lodního deníku.\n"
        "Tato nahrávka obsahuje hlasový záznam kapitána z paluby.\n"
        "Přepiš ji do spisovné češtiny a zformuj stručný, věcný zápis (1 až 3 věty).\n"
        "Odpověz přímo textem zápisu bez úvodu a uvozovek."
    )

    if is_agy_configured():
        timeout_s = int(min(max(settings.AGY_TIMEOUT_SECONDS, 15.0), 120.0))
        payload = {
            "audio_base64": base64_audio,
            "mime_type": mime_type,
            "prompt": prompt,
            "model": settings.AGY_MODEL_DEFAULT,
            "timeout_s": timeout_s,
        }
        try:
            async with _agy_async_client(timeout=timeout_s + 30.0) as client:
                res = await client.post("/v1/transcribe", json=payload)
            if res.status_code == 200:
                text = str((res.json() or {}).get("text") or "").strip()
                if text:
                    return text
                logger.warning("agy bridge returned empty transcription")
            elif res.status_code == 400:
                detail = (res.json() or {}).get("error") if res.headers.get("content-type", "").startswith("application/json") else "Invalid audio file"
                raise ValueError(detail or "Invalid audio file")
            else:
                logger.warning("agy bridge transcription returned HTTP %s", res.status_code)
        except ValueError:
            raise
        except Exception as exc:
            logger.warning("agy bridge transcription failed: %s", exc)
        if not settings.GOOGLE_API_KEY:
            raise RuntimeError("agy bridge transcription failed")

    google_key = settings.GOOGLE_API_KEY
    if not google_key:
        raise ValueError("AI voice provider is not configured.")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent"
    headers = {"x-goog-api-key": google_key}
    payload = {
        "contents": [{
            "parts": [
                {"inlineData": {"mimeType": mime_type, "data": base64_audio}},
                {"text": prompt},
            ]
        }]
    }

    async with httpx.AsyncClient() as client:
        res = await client.post(url, headers=headers, json=payload, timeout=30.0)
        if res.status_code == 200:
            return _extract_gemini_text(res.json())
        raise RuntimeError(f"Gemini API returned HTTP {res.status_code}")

STATE_LABELS_CS = {
    "UNKNOWN": "Neznámý",
    "MOORED": "Vyvázána v přístavu",
    "ANCHORED": "Na kotvě",
    "UNDERWAY_SAIL": "Plavba pod plachtami",
    "UNDERWAY_MOTOR": "Plavba na motor",
    "ASHORE": "Výlet posádky na břehu",
}


def is_ai_configured() -> bool:
    return bool(settings.AI_ENABLED and (is_agy_configured() or settings.GOOGLE_API_KEY or settings.OPENROUTER_API_KEY))


def infer_voice_category(text: str) -> str:
    low = (text or "").lower()
    if any(k in low for k in ("kotv", "řetěz", "anchor")):
        return "anchor"
    if any(k in low for k in ("motor", "mth", "paliv", "naft", "bateri", "olej", "engine")):
        return "engine"
    if any(k in low for k in ("bouř", "mayday", "alarm", "nehod", "varov", "poruch", "bezpeč")):
        return "safety"
    if any(k in low for k in ("vítr", "vitr", "tlak", "vln", "déšť", "dest", "počas", "bouře", "squall")):
        return "weather"
    if any(k in low for k in ("přístav", "pristav", "marin", "molo", "vyváz", "vyvaz")):
        return "port"
    return "navigation"


def _weather_summary_line(weather: dict) -> str:
    if not weather:
        return "počasí nedostupné"
    parts = []
    if weather.get("wind_speed") is not None:
        parts.append(f"vítr {format_wind_speed(weather['wind_speed'])} {weather.get('wind_direction') or ''}".strip())
    if weather.get("pressure") is not None:
        parts.append(f"tlak {format_pressure(weather['pressure'])}")
    marine = weather.get("marine") or {}
    if marine.get("wave_height") is not None:
        parts.append(f"vlny {marine['wave_height']} m")
    ci = weather.get("comfort_index") or {}
    if ci.get("score") is not None:
        parts.append(f"Comfort Index {ci['score']}/100")
    return ", ".join(parts) if parts else "počasí nedostupné"


async def generate_state_transition_entry(
    vessel_name: str,
    old_state: str,
    new_state: str,
    time_str: str,
    lat: float,
    lng: float,
    location_info: dict,
    speed_kn: float,
    course_deg,
    weather_snapshot: dict,
) -> tuple[str, bool]:
    """Generate a concise event-driven entry for vessel state transitions."""
    old_lbl = STATE_LABELS_CS.get(old_state, old_state)
    new_lbl = STATE_LABELS_CS.get(new_state, new_state)
    coords = format_coords(lat, lng, 5)
    loc_name = (location_info or {}).get("place_name") or (location_info or {}).get("display_name") or "otevřené moře"
    w_line = _weather_summary_line(weather_snapshot)
    course_txt = f"{round(course_deg)}°" if course_deg is not None else "N/A"

    if new_state == "ASHORE" or old_state == "ASHORE":
        action_desc = "vylodění / výlet posádky na pevnině" if new_state == "ASHORE" else "návrat posádky na palubu"
        temp_val = (weather_snapshot or {}).get("temperature")
        temp_txt = f", teplota {temp_val} °C" if temp_val is not None else ""
        prompt = (
            f"Jsi Njoror, kronikář posádky jachty {vessel_name}.\n"
            f"Napiš stručný věcný zápis (1 až 2 věty, česky, bez úvodu) pro {action_desc} — NEPIŠ o stavu moře ani vlnách:\n"
            f"- Čas: {time_str}\n"
            f"- Přechod: {old_lbl} → {new_lbl}\n"
            f"- Místo: {loc_name} ({coords}){temp_txt}\n"
        )
        fallback = f"[{new_lbl}] {vessel_name}: {old_lbl} → {new_lbl} u místa {loc_name} ({coords}){temp_txt}."
    else:
        prompt = (
            f"Jsi Njoror, AI asistent lodního deníku na jachtě {vessel_name}.\n"
            f"Napiš stručný věcný námořní zápis (1 až 2 věty, česky, bez úvodu) o změně stavu lodi:\n"
            f"- Čas: {time_str}\n"
            f"- Přechod: {old_lbl} → {new_lbl}\n"
            f"- Pozice: {coords} ({loc_name})\n"
            f"- Rychlost: {format_vessel_speed(speed_kn)}, kurz: {course_txt}\n"
            f"- Podmínky: {w_line}\n"
        )
        fallback = (
            f"[{new_lbl}] Změna stavu plavidla {vessel_name} ({old_lbl} → {new_lbl}) na pozici {coords} ({loc_name}). "
            f"Rychlost {format_vessel_speed(speed_kn)}, kurz {course_txt}, {w_line}."
        )
    if is_ai_configured():
        try:
            return await call_llm(prompt, tier="default"), True
        except Exception as exc:
            logger.warning("State transition LLM failed: %s", exc)
    return fallback, False


async def generate_shore_excursion_entry(
    vessel_name: str,
    time_str: str,
    lat: float,
    lng: float,
    location_info: dict,
    distance_km: float,
    altitude_m: Optional[float],
    weather_snapshot: dict,
) -> tuple[str, bool]:
    """Generate a concise shore excursion entry when the tracker is ashore."""
    coords = format_coords(lat, lng, 5)
    loc_name = (
        (location_info or {}).get("place_name")
        or (location_info or {}).get("locality")
        or (location_info or {}).get("display_name")
        or "pevnina"
    )
    alt_txt = f", nadmořská výška {round(altitude_m)} m" if altitude_m is not None else ""
    temp_val = (weather_snapshot or {}).get("temperature")
    temp_txt = f", teplota {temp_val} °C" if temp_val is not None else ""
    prompt = (
        f"Jsi Njoror, kronikář posádky jachty {vessel_name}.\n"
        f"Napiš krátký cestovatelský zápis z výletu na pevnině (1 až 2 věty, česky, bez úvodu). "
        f"NEPOUŽÍVEJ námořní termíny jako stav moře nebo námořní míle:\n"
        f"- Čas: {time_str}\n"
        f"- Místo: {loc_name} ({coords})\n"
        f"- Ujito/ujeto v posledním úseku: {distance_km:.2f} km{alt_txt}{temp_txt}\n"
    )
    if is_ai_configured():
        try:
            return await call_llm(prompt, tier="default"), True
        except Exception as exc:
            logger.warning("Shore excursion LLM failed: %s", exc)
    text = f"[Výlet na břehu] Posádka {vessel_name} u místa {loc_name} ({coords}), úsek {distance_km:.2f} km{alt_txt}{temp_txt}."
    return text, False


async def generate_evening_chronicle(
    vessel_name: str,
    date_str: str,
    stats: dict,
    entries_summary: str,
    weather_snapshot: dict,
    language: str = "cs",
) -> tuple[str, bool]:
    """Generate evening voyage chronicle summarizing the day."""
    w_line = _weather_summary_line(weather_snapshot)
    dist = float(stats.get("distance_nm") or 0.0)
    ashore_km = float(stats.get("ashore_distance_km") or 0.0)
    avg_s = float(stats.get("avg_speed_kn") or 0.0)
    max_s = float(stats.get("max_speed_kn") or 0.0)
    entries_count = int(stats.get("entries_count") or 0)
    gps_count = int(stats.get("gps_points_count") or 0)
    ashore_line = f"\n- Výlety po břehu: {ashore_km:.2f} km" if ashore_km > 0 else ""
    ashore_txt = f" a {ashore_km:.2f} km na výletech po břehu" if ashore_km > 0 else ""

    prompt = (
        f"Jsi Njoror, lodní kronikář jachty {vessel_name}.\n"
        f"Napiš elegantní, čtivou, ale věcnou večerní kroniku dne {date_str} v jazyce {language} (3 až 5 vět, bez úvodu):\n"
        f"- Uplutá vzdálenost na moři: {dist:.1f} NM{ashore_line}\n"
        f"- Rychlost na moři průměr / max: {avg_s:.1f} kn / {max_s:.1f} kn\n"
        f"- Počet GPS bodů: {gps_count}, počet zápisů: {entries_count}\n"
        f"- Podmínky: {w_line}\n"
        f"- Přehled událostí dne:\n{entries_summary or '(žádné ruční poznámky)'}\n"
    )
    if is_ai_configured():
        try:
            return await call_llm(prompt, tier="complex"), True
        except Exception as exc:
            logger.warning("Evening chronicle LLM failed: %s", exc)

    text = (
        f"Večerní kronika ({date_str}) — {vessel_name}: Upluto {dist:.1f} NM{ashore_txt} "
        f"(průměrná rychlost {avg_s:.1f} kn, maximum {max_s:.1f} kn, {gps_count} GPS bodů, {entries_count} záznamů). "
        f"Aktuální podmínky: {w_line}."
    )
    if entries_summary:
        first_line = entries_summary.splitlines()[0][:200]
        text += f" Klíčový záznam: {first_line}"
    return text, False


async def generate_morning_weather_briefing(
    vessel_name: str,
    time_str: str,
    lat: float,
    lng: float,
    weather_snapshot: dict,
    language: str = "cs",
) -> tuple[str, bool]:
    """Generate concise captain's morning weather briefing with Comfort Index & pressure tendency."""
    coords = format_coords(lat, lng, 4)
    w_line = _weather_summary_line(weather_snapshot)
    pt = (weather_snapshot or {}).get("pressure_trend") or {}
    ci = (weather_snapshot or {}).get("comfort_index") or {}
    marine = (weather_snapshot or {}).get("marine") or {}

    prompt = (
        f"Jsi Njoror, námořní meteorolog a AI důstojník na jachtě {vessel_name}.\n"
        f"Připrav stručný ranní Weather Briefing ({time_str}) pro pozici {coords} v jazyce {language} (3 až 5 vět, bez úvodu):\n"
        f"- Aktuální souhrn: {w_line}\n"
        f"- Nárazy větru: {(weather_snapshot or {}).get('wind_gusts', 'N/A')} kn\n"
        f"- Moře: perioda {marine.get('wave_period', 'N/A')} s, swell {marine.get('swell_wave_height', 'N/A')} m, proud {marine.get('current_speed_kn', 'N/A')} kn, SST {marine.get('sea_surface_temp', 'N/A')} °C\n"
        f"- 3h tendence tlaku: {pt.get('delta_3h_hpa', 0)} hPa ({pt.get('label', 'N/A')})\n"
        f"- Comfort Index: {ci.get('score', 'N/A')}/100 ({ci.get('label', '')}) — {ci.get('advice', '')}\n"
        f"Zahrň konkrétní doporučení k plachtám, odjezdu a bezpečnosti."
    )
    if is_ai_configured():
        try:
            return await call_llm(prompt, tier="complex"), True
        except Exception as exc:
            logger.warning("Morning briefing LLM failed: %s", exc)

    gusts = (weather_snapshot or {}).get("wind_gusts")
    gusts_txt = f" (nárazy až {gusts} kn)" if gusts is not None else ""
    advice = ci.get("advice") or "Sledujte vývoj tlaku a lokální poryvy."
    warn = " POZOR: prudký pokles tlaku!" if pt.get("is_storm_warning") else ""
    text = (
        f"Ranní briefing ({time_str}) pro {vessel_name} ({coords}): {w_line}{gusts_txt}. "
        f"3h tendence tlaku: {pt.get('delta_3h_hpa', 0):+.1f} hPa ({pt.get('label', 'stabilní')}). "
        f"Comfort Index: {ci.get('score', '—')}/100 — {ci.get('label', '')}. {advice}{warn}"
    ).strip()
    return text, False


async def process_video_via_bridge(video_bytes: bytes, filename: str) -> dict:
    """Probe video metadata (GPS, duration, camera, creation_time) and extract JPEG thumb via host bridge."""
    if not is_agy_configured():
        raise RuntimeError("agy bridge is not configured")
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Filename": (filename or "video.mp4")[:120],
    }
    async with _agy_async_client(timeout=60.0) as client:
        res = await client.post("/v1/process-video", content=video_bytes, headers=headers)
    if res.status_code == 400:
        detail = (res.json() or {}).get("error") if res.headers.get("content-type", "").startswith("application/json") else "Invalid video"
        raise ValueError(detail or "Invalid video file")
    if res.status_code != 200:
        raise RuntimeError(f"Video processor returned HTTP {res.status_code}")
    data = res.json()
    if not isinstance(data, dict):
        raise RuntimeError("Video processor returned invalid payload")
    return data


async def describe_image_with_ai(
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    *,
    language: str = "cs",
    context: str = "",
) -> Optional[str]:
    """Generate a concise Njoror AI caption for a photo or video frame."""
    if not settings.AI_ENABLED or not is_agy_configured():
        return None
    base64_img = base64.b64encode(image_bytes).decode("ascii")
    timeout_s = int(min(max(settings.AGY_TIMEOUT_SECONDS, 15.0), 90.0))
    payload = {
        "image_base64": base64_img,
        "mime_type": mime_type,
        "language": language,
        "context": context[:400],
        "model": settings.AGY_MODEL_DEFAULT,
        "timeout_s": timeout_s,
    }
    try:
        async with _agy_async_client(timeout=timeout_s + 25.0) as client:
            res = await client.post("/v1/describe-image", json=payload)
        if res.status_code == 200:
            cap = str((res.json() or {}).get("caption") or "").strip()
            return cap[:255] if cap else None
        logger.warning("agy bridge describe-image returned HTTP %s", res.status_code)
    except Exception as exc:
        logger.warning("agy bridge describe-image failed: %s", exc)
    return None


async def get_ai_status(*, refresh: bool = False) -> dict:
    """Return runtime status of AI provider, agy bridge health, models, and guardrails."""
    bridge_configured = is_agy_configured()
    if not settings.AI_ENABLED:
        provider = "none"
    elif bridge_configured:
        provider = "agy_bridge"
    elif settings.GOOGLE_API_KEY:
        provider = "gemini"
    elif settings.OPENROUTER_API_KEY:
        provider = "openrouter"
    else:
        provider = "none"

    bridge_ok: Optional[bool] = None
    logged_in: Optional[bool] = None
    ffmpeg: Optional[bool] = None
    bridge_error: Optional[str] = None

    if bridge_configured:
        path = "/health?refresh=1" if refresh else "/health"
        try:
            async with _agy_async_client(timeout=10.0) as client:
                res = await client.get(path)
            if res.status_code in (200, 503):
                data = res.json() if res.headers.get("content-type", "").startswith("application/json") else {}
                logged_in = bool(data.get("logged_in"))
                ffmpeg = bool(data.get("ffmpeg"))
                bridge_ok = bool(res.status_code == 200 and data.get("ok"))
                if not bridge_ok:
                    bridge_error = "not_logged_in" if not logged_in else f"http_{res.status_code}"
            else:
                bridge_ok = False
                bridge_error = f"http_{res.status_code}"
        except Exception as exc:
            bridge_ok = False
            bridge_error = type(exc).__name__

    return {
        "ai_enabled": bool(settings.AI_ENABLED),
        "provider": provider,
        "configured": is_ai_configured(),
        "voice_configured": is_voice_ai_configured(),
        "bridge_configured": bridge_configured,
        "bridge_ok": bridge_ok,
        "logged_in": logged_in,
        "ffmpeg": ffmpeg,
        "bridge_error": bridge_error,
        "models": {
            "default": settings.AGY_MODEL_DEFAULT,
            "complex": settings.AGY_MODEL_COMPLEX,
        },
        "rate_limits": {
            "general_per_hour": settings.AI_RATE_LIMIT_PER_HOUR,
            "voice_per_hour": settings.AI_VOICE_RATE_LIMIT_PER_HOUR,
        },
        "public_registration_enabled": bool(settings.ALLOW_PUBLIC_REGISTRATION),
    }


def _parse_social_json_or_fallback(raw: str, fallback_title: str, fallback_tags: list[str]) -> dict:
    import json as _json

    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = _json.loads(cleaned)
        if isinstance(parsed, dict) and parsed.get("body"):
            tags = parsed.get("hashtags")
            if isinstance(tags, list):
                norm_tags = [str(t).strip() for t in tags if str(t).strip()]
            else:
                norm_tags = fallback_tags
            return {
                "title": str(parsed.get("title") or fallback_title).strip()[:255],
                "body": str(parsed.get("body")).strip(),
                "hashtags": norm_tags[:20],
            }
    except Exception:
        pass
    return {"title": fallback_title[:255], "body": cleaned, "hashtags": fallback_tags}


async def generate_social_draft_content(
    channel: str,
    vessel_name: str,
    voyage_title: str,
    stats: dict,
    entries_summary: str,
    public_url: str,
    language: str = "cs",
) -> dict:
    """Generate social media / article / YouTube draft for a voyage with deterministic per-channel fallback."""
    ch = (channel or "facebook").strip().lower()
    sea_nm = float(stats.get("sea_distance_nm") or 0.0)
    ashore_km = float(stats.get("ashore_distance_km") or 0.0)
    entries_cnt = int(stats.get("entries_count") or 0)
    media_cnt = int(stats.get("media_count") or 0)
    route_from = (stats.get("voyage_from") or "").strip()
    route_to = (stats.get("voyage_to") or "").strip()
    route_str = f"{route_from} → {route_to}" if (route_from and route_to) else (route_from or route_to or vessel_name)
    highlights = (entries_summary or "").strip()
    highlights_short = highlights[:450] if highlights else "Klidná plavba a nové zážitky na trase."

    stats_parts = []
    if sea_nm > 0 or ashore_km == 0:
        stats_parts.append(f"{sea_nm:.1f} NM na moři")
    if ashore_km > 0:
        stats_parts.append(f"{ashore_km:.1f} km na souši")
    stats_parts.append(f"{entries_cnt} zápisů")
    if media_cnt > 0:
        stats_parts.append(f"{media_cnt} fotografií/videí")
    stats_line = " | ".join(stats_parts)

    base_tags = ["#namornici", "#lodnidenik", "#cestovani", "#plavba" if sea_nm > 0 or ashore_km == 0 else "#vyprava"]

    if ch == "instagram":
        fb_title = f"{voyage_title} — Instagram"
        fb_tags = base_tags + ["#jachting", "#more", "#traveldiary", "#sailinglife"]
        fb_body = (
            f"⚓ {voyage_title} ({route_str})\n"
            f"⛵ {vessel_name}\n\n"
            f"{stats_line}\n\n"
            f"{highlights_short.splitlines()[0][:220]}\n\n"
            f"Celý deník a mapa: {public_url}"
        )
    elif ch == "article":
        fb_title = f"{voyage_title}: reportáž z cesty ({route_str})"
        fb_tags = base_tags + ["#reportaz", "#expedice"]
        fb_body = (
            f"# {voyage_title}\n\n"
            f"Cesta **{route_str}** na palubě **{vessel_name}** je zaznamenána v digitálním lodním deníku.\n\n"
            f"## Trasa a statistiky\n"
            f"- Vzdálenost na moři: {sea_nm:.1f} NM\n"
            f"- Vzdálenost na souši: {ashore_km:.1f} km\n"
            f"- Počet zápisů: {entries_cnt}\n"
            f"- Počet médií: {media_cnt}\n\n"
            f"## Ze zápisníku\n"
            f"{highlights or 'Zápisky budou postupně doplněny.'}\n\n"
            f"## Interaktivní mapa a celý deník\n"
            f"Prohlédněte si trasu a detaily na {public_url}."
        )
    elif ch == "youtube":
        fb_title = f"{voyage_title} | {route_str} | {vessel_name}"
        fb_tags = base_tags + ["#youtube", "#vlog", "#sailingvlog"]
        fb_body = (
            f"{voyage_title} — záznam cesty {route_str} ({vessel_name}).\n\n"
            f"📊 Statistiky:\n"
            f"• Na moři: {sea_nm:.1f} NM\n"
            f"• Na souši: {ashore_km:.1f} km\n"
            f"• Zápisů: {entries_cnt}, médií: {media_cnt}\n\n"
            f"📝 Hlavní momenty:\n{highlights_short}\n\n"
            f"🗺️ Interaktivní mapa a lodní deník:\n{public_url}\n\n"
            f"Dejte odběr, ať vám neutečou další plavby!"
        )
    else:
        fb_title = f"{voyage_title} ({route_str})"
        fb_tags = base_tags + ["#jachting", "#denik"]
        fb_body = (
            f"Nový záznam z cesty {voyage_title} ({route_str}) na {vessel_name}!\n\n"
            f"{stats_line}\n\n"
            f"{highlights_short}\n\n"
            f"Kompletní mapa a deník: {public_url}"
        )

    channel_instructions = {
        "facebook": "poutavý příspěvek na Facebook (4–7 vět, přirozený tón, zmíní statistiky a odkaz na deník)",
        "instagram": "stručný vizuální popisek na Instagram (max 6 krátkých řádků, vhodná emoji, důraz na atmosféru)",
        "article": "článek/reportáž v Markdownu s nadpisy (## Trasa a statistiky, ## Ze zápisníku, ## Odkaz)",
        "youtube": "název videa a YouTube popis (shrnutí cesty, statistiky, výzva k odběru a odkaz na mapu)",
    }
    prompt = (
        f"Jsi Njoror, editor obsahu cestovatelského a námořního portálu denik.namornici.online.\n"
        f"Vytvoř {channel_instructions.get(ch, channel_instructions['facebook'])} v jazyce {language}.\n"
        f"Odpověz POUZE validním JSON objektem s klíči: \"title\" (string), \"body\" (string), \"hashtags\" (pole stringů začínajících #).\n\n"
        f"Data cesty:\n"
        f"- Název: {voyage_title}\n"
        f"- Plavidlo / expedice: {vessel_name}\n"
        f"- Trasa: {route_str}\n"
        f"- Statistiky: {stats_line}\n"
        f"- Veřejný odkaz: {public_url}\n"
        f"- Výběr zápisů:\n{highlights[:1200] or '(bez podrobných poznámek)'}\n"
    )
    if is_ai_configured():
        try:
            raw = await call_llm(prompt, tier="complex")
            parsed = _parse_social_json_or_fallback(raw, fb_title, fb_tags)
            return {
                "title": parsed["title"],
                "body": parsed["body"],
                "hashtags": parsed["hashtags"],
                "ai_powered": True,
            }
        except Exception as exc:
            logger.warning("Social draft LLM failed (channel=%s): %s", ch, exc)

    return {
        "title": fb_title[:255],
        "body": fb_body,
        "hashtags": fb_tags,
        "ai_powered": False,
    }


async def render_recap_video_via_bridge(payload: dict) -> dict:
    """Render an MP4 recap video from JPEG slides via the host agy bridge."""
    if not is_agy_configured():
        raise RuntimeError("agy bridge is not configured")
    async with _agy_async_client(timeout=120.0) as client:
        res = await client.post("/v1/render-recap", json=payload)
    if res.status_code == 400:
        detail = (
            (res.json() or {}).get("error")
            if res.headers.get("content-type", "").startswith("application/json")
            else "Invalid video recap payload"
        )
        raise ValueError(detail or "Invalid video recap payload")
    if res.status_code != 200:
        raise RuntimeError(f"Video recap renderer returned HTTP {res.status_code}")
    data = res.json()
    if not isinstance(data, dict):
        raise RuntimeError("Video recap renderer returned invalid payload")
    return data
