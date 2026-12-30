"""Shared helpers for zero-dependency Polarita IoT Gateway protocol decoders."""
import re

KNOTS_PER_KMH = 1.0 / 1.852


def is_valid_imei(raw: str) -> bool:
    return bool(re.fullmatch(r"\d{15}", raw or ""))


def is_valid_device_id(raw: str) -> bool:
    return bool(re.fullmatch(r"\d{10,15}", raw or ""))
