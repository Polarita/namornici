"""Nautical & Imperial / Metric Units Formatter for Logbook."""
from typing import Optional


def celsius_to_fahrenheit(celsius: float) -> float:
    return (celsius * 9.0 / 5.0) + 32.0


def format_temperature(celsius: Optional[float]) -> str:
    if celsius is None:
        return "N/A"
    fahrenheit = celsius_to_fahrenheit(celsius)
    return f"{fahrenheit:.1f} °F ({celsius:.1f} °C)"


def meters_to_feet(meters: float) -> float:
    return meters * 3.28084


def format_length_or_depth(meters: Optional[float]) -> str:
    if meters is None:
        return "N/A"
    feet = meters_to_feet(meters)
    return f"{feet:.1f} ft ({meters:.1f} m)"


def format_depth(meters: Optional[float]) -> str:
    return format_length_or_depth(meters)


def knots_to_kmh(knots: float) -> float:
    return knots * 1.852


def format_vessel_speed(knots: Optional[float]) -> str:
    if knots is None:
        return "N/A"
    kmh = knots_to_kmh(knots)
    return f"{knots:.1f} kn ({kmh:.1f} km/h)"


def nm_to_km(nm: float) -> float:
    return nm * 1.852


def format_distance(nm: Optional[float]) -> str:
    if nm is None:
        return "N/A"
    km = nm_to_km(nm)
    return f"{nm:.1f} NM ({km:.1f} km)"


def hpa_to_inhg(hpa: float) -> float:
    return hpa * 0.02953


def format_pressure(hpa: Optional[float]) -> str:
    if hpa is None:
        return "N/A"
    inhg = hpa_to_inhg(hpa)
    return f"{inhg:.2f} inHg ({hpa:.0f} hPa)"


def knots_to_ms(knots: float) -> float:
    return knots * 0.514444


def ms_to_beaufort(ms: float) -> int:
    if ms < 0.3: return 0
    if ms < 1.6: return 1
    if ms < 3.4: return 2
    if ms < 5.5: return 3
    if ms < 8.0: return 4
    if ms < 10.8: return 5
    if ms < 13.9: return 6
    if ms < 17.2: return 7
    if ms < 20.8: return 8
    if ms < 24.5: return 9
    if ms < 28.5: return 10
    if ms < 32.7: return 11
    return 12


def format_wind_speed(knots: Optional[float]) -> str:
    if knots is None:
        return "N/A"
    ms = knots_to_ms(knots)
    bft = ms_to_beaufort(ms)
    return f"{knots:.1f} kn ({ms:.1f} m/s, {bft} Bft)"


def format_coords(lat: Optional[float], lon: Optional[float], decimals: int = 5) -> str:
    if lat is None or lon is None:
        return "N/A"
    lat_hemi = "N" if lat >= 0 else "S"
    lon_hemi = "E" if lon >= 0 else "W"
    return f"{abs(lat):.{decimals}f}°{lat_hemi}, {abs(lon):.{decimals}f}°{lon_hemi}"
