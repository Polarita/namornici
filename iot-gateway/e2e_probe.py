"""Live TCP E2E probe for Polarita IoT Gateway (Teltonika Codec 8E, H02 ASCII, GT06).
Uses non-existent test IMEI 999000111222333 so production DB stays clean.
"""
import argparse
import socket
import struct
import sys

from protocols.gt06 import crc16_itu
from protocols.teltonika import crc16_ibm

TEST_IMEI = "999000111222333"
TEST_H02_ID = "9990001112"


def probe_teltonika(host: str, port: int, timeout: float) -> None:
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        s.sendall(struct.pack(">H", len(TEST_IMEI)) + TEST_IMEI.encode("ascii"))
        resp = s.recv(1)
        assert resp == b"\x01", f"Expected 0x01 IMEI ACK, got {resp!r}"
        # Minimal Codec 8E record
        avl = struct.pack(">QBiiHHBH", 1784109600000, 0, int(20.713410 * 1e7), int(38.829512 * 1e7), 5, 180, 12, 11)
        io = struct.pack(">HH", 239, 1) + struct.pack(">HHB", 1, 239, 1) + struct.pack(">HHHH", 0, 0, 0, 0)
        data = bytes([0x8E, 1]) + avl + io + bytes([1])
        pkt = struct.pack(">II", 0, len(data)) + data + struct.pack(">I", crc16_ibm(data))
        s.sendall(pkt)
        ack = struct.unpack(">I", s.recv(4))[0]
        assert ack == 1, f"Expected ACK=1, got {ack}"
    print(f"PASS teltonika-codec8e ({host}:{port})")


def probe_h02(host: str, port: int, timeout: float) -> None:
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        msg = f"*HQ,{TEST_H02_ID},V1,100512,A,3849.7707,N,02042.8046,E,6.50,180,150726,FBFFFBFF#".encode("ascii")
        s.sendall(msg)
        ack = s.recv(128)
        assert ack == f"*HQ,{TEST_H02_ID},V4,V1,100512#".encode("ascii"), f"Unexpected H02 ACK: {ack!r}"
    print(f"PASS h02-ascii ({host}:{port})")


def _gt06_frame(proto: int, payload: bytes, serial: int) -> bytes:
    body = bytes([1 + len(payload) + 4, proto]) + payload + struct.pack(">H", serial)
    return b"\x78\x78" + body + struct.pack(">H", crc16_itu(body)) + b"\x0d\x0a"


def probe_gt06(host: str, port: int, timeout: float) -> None:
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        imei_bcd = bytes.fromhex("0" + TEST_IMEI)
        s.sendall(_gt06_frame(0x01, imei_bcd, 1))
        ack1 = s.recv(10)
        assert len(ack1) == 10 and ack1[:4] == b"\x78\x78\x05\x01", f"Unexpected GT06 login ACK: {ack1.hex()}"
        # Location 0x22
        loc = struct.pack(">BBBBBBBIIBH", 26, 7, 15, 10, 5, 12, 0xCA, int(38.829512 * 1800000), int(20.713410 * 1800000), 11, 0x14B4) + bytes(8) + bytes([1])
        s.sendall(_gt06_frame(0x22, loc, 2))
        # Heartbeat 0x13
        s.sendall(_gt06_frame(0x13, bytes([0x02, 5, 4, 0, 0]), 3))
        ack3 = s.recv(10)
        assert len(ack3) == 10 and ack3[:4] == b"\x78\x78\x05\x13", f"Unexpected GT06 heartbeat ACK: {ack3.hex()}"
    print(f"PASS gt06 ({host}:{port})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5027)
    ap.add_argument("--timeout", type=float, default=5.0)
    args = ap.parse_args()
    try:
        probe_teltonika(args.host, args.port, args.timeout)
        probe_h02(args.host, args.port, args.timeout)
        probe_gt06(args.host, args.port, args.timeout)
    except Exception as exc:
        print(f"FAIL ({args.host}:{args.port}): {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
