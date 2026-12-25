"""Maritime collision avoidance service implementing CPA and TCPA vector mathematics."""
import math
from typing import Optional


def calculate_cpa_tcpa(
    lat1: float, lng1: float, speed1: float, course1: float,
    lat2: float, lng2: float, speed2: float, course2: float,
) -> tuple[float, Optional[float]]:
    """Calculate CPA (NM) and TCPA (minutes). Returns tcpa=None when stationary or parallel."""
    lat_avg = math.radians((lat1 + lat2) / 2.0)
    # Wrap longitude delta across the antimeridian (-180..+180)
    dlng = ((lng2 - lng1 + 180.0) % 360.0) - 180.0

    r0_x = dlng * 60.0 * math.cos(lat_avg)
    r0_y = (lat2 - lat1) * 60.0
    current_dist = math.hypot(r0_x, r0_y)

    s1 = max(0.0, float(speed1)) if speed1 is not None else 0.0
    s2 = max(0.0, float(speed2)) if speed2 is not None else 0.0

    if s1 < 0.1 and s2 < 0.1:
        return round(current_dist, 3), None

    c1 = math.radians(course1) if course1 is not None else 0.0
    c2 = math.radians(course2) if course2 is not None else 0.0

    v1_x = s1 * math.sin(c1)
    v1_y = s1 * math.cos(c1)
    v2_x = s2 * math.sin(c2)
    v2_y = s2 * math.cos(c2)

    v_rel_x = v2_x - v1_x
    v_rel_y = v2_y - v1_y
    v_rel_sq = v_rel_x ** 2 + v_rel_y ** 2

    if v_rel_sq < 0.0001:
        return round(current_dist, 3), None

    t_cpa_hours = -(r0_x * v_rel_x + r0_y * v_rel_y) / v_rel_sq
    if t_cpa_hours < 0:
        return round(current_dist, 3), round(t_cpa_hours * 60.0, 1)

    cpa_x = r0_x + v_rel_x * t_cpa_hours
    cpa_y = r0_y + v_rel_y * t_cpa_hours
    cpa_dist = math.hypot(cpa_x, cpa_y)

    return round(cpa_dist, 3), round(t_cpa_hours * 60.0, 1)
