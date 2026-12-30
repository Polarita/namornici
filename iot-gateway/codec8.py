"""Backward-compatible re-export for Teltonika Codec 8 / 8E decoder."""
from protocols import KNOTS_PER_KMH, is_valid_imei
from protocols.teltonika import crc16_ibm, decode_avl_packet

__all__ = ["KNOTS_PER_KMH", "crc16_ibm", "decode_avl_packet", "is_valid_imei"]
