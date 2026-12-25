"""Wind Barb (Synoptické značení větru) Service."""
import math
from typing import Dict, Any


def calculate_wind_barb(wind_speed_knots: float, wind_direction_deg: float) -> Dict[str, Any]:
    """Calculate WMO synoptic wind barb components rounded half-up to nearest 5 knots."""
    try:
        speed = float(wind_speed_knots)
        direction = float(wind_direction_deg)
    except (TypeError, ValueError):
        speed, direction = 0.0, 0.0
    if not math.isfinite(speed) or speed < 0.0:
        speed = 0.0
    if not math.isfinite(direction):
        direction = 0.0
    direction = direction % 360.0

    # Standard WMO calm threshold < 2.5 knots; half-up rounding to nearest 5 knots
    if speed < 2.5:
        return {
            "speed_knots": speed,
            "rounded_speed_knots": 0,
            "direction_deg": direction,
            "cardinal": get_cardinal_direction(direction),
            "is_calm": True,
            "pennants": 0,
            "full_barbs": 0,
            "half_barbs": 0,
            "text_description": "Bezvětří (staniční kroužek bez šipky)",
            "notation_code": "CALM",
            "symbol": "○",
        }

    rounded_speed = int(math.floor(speed / 5.0 + 0.5)) * 5
    rem = rounded_speed
    pennants = rem // 50
    rem %= 50
    full_barbs = rem // 10
    rem %= 10
    half_barbs = rem // 5

    parts = []
    if pennants > 0:
        parts.append(f"{pennants}× vlaječka (50 kn)")
    if full_barbs > 0:
        parts.append(f"{full_barbs}× celá čárka (10 kn)")
    if half_barbs > 0:
        parts.append(f"{half_barbs}× půl čárky (5 kn)")

    desc_str = ", ".join(parts)
    cardinal = get_cardinal_direction(direction)
    # Clean cross-platform symbols instead of Tai Xuan Jing Unicode block
    barb_symbols = "▲" * pennants + "|" * full_barbs + "/" * half_barbs

    return {
        "speed_knots": speed,
        "rounded_speed_knots": rounded_speed,
        "direction_deg": direction,
        "cardinal": cardinal,
        "is_calm": False,
        "pennants": pennants,
        "full_barbs": full_barbs,
        "half_barbs": half_barbs,
        "text_description": f"Vítr z {cardinal} ({direction:.0f}°), synoptické značení: {desc_str}",
        "notation_code": f"{pennants}F_{full_barbs}B_{half_barbs}H",
        "symbol": barb_symbols,
    }


def get_cardinal_direction(degrees: float) -> str:
    cardinals = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    ix = int(((degrees % 360.0) + 11.25) / 22.5)
    return cardinals[ix % 16]
