"""Zero-dependency asyncio TCP server for Teltonika Codec 8 / 8 Extended trackers
+ lightweight HTTP /health endpoint for Podman HealthCmd.
"""
import asyncio
import json
import logging
import os
from pathlib import Path
import struct
import sys
import urllib.error
import urllib.request

from codec8 import decode_avl_packet, is_valid_imei

logging.basicConfig(level=logging.INFO, format="%(asctime)s [iot-gateway] %(levelname)s %(message)s")
log = logging.getLogger("iot-gateway")

TCP_PORT = int(os.environ.get("IOT_TCP_PORT", "5027"))
HEALTH_PORT = int(os.environ.get("IOT_HEALTH_PORT", "8082"))
BACKEND_INGEST_URL = os.environ.get("BACKEND_INGEST_URL", "http://logbook-backend:8000/api/v1/iot/ingest")
MAX_PACKET_BYTES = 65536
IDLE_TIMEOUT_S = 30.0


def load_gateway_key() -> str:
    key_file = os.environ.get("IOT_GATEWAY_KEY_FILE")
    if key_file:
        val = Path(key_file).read_text(encoding="utf-8").strip()
        if val:
            return val
    return os.environ.get("IOT_GATEWAY_KEY", "").strip()


GATEWAY_KEY = load_gateway_key()


def _post_records(imei: str, protocol: str, records: list) -> dict:
    body = json.dumps({"imei": imei, "protocol": protocol, "records": records}).encode("utf-8")
    req = urllib.request.Request(
        BACKEND_INGEST_URL,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-IoT-Gateway-Key": GATEWAY_KEY,
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


async def handle_tracker(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    try:
        # 1. IMEI handshake: 2-byte big-endian length + ASCII IMEI
        len_hdr = await asyncio.wait_for(reader.readexactly(2), timeout=IDLE_TIMEOUT_S)
        imei_len = struct.unpack(">H", len_hdr)[0]
        if imei_len != 15:
            writer.write(b"\x00")
            await writer.drain()
            return
        imei_bytes = await asyncio.wait_for(reader.readexactly(imei_len), timeout=IDLE_TIMEOUT_S)
        imei = imei_bytes.decode("ascii", errors="strict")
        if not is_valid_imei(imei):
            writer.write(b"\x00")
            await writer.drain()
            return
        writer.write(b"\x01")
        await writer.drain()
        log.info("Accepted handshake from IMEI %s (%s)", imei, peer)

        # 2. Loop over AVL packets until client disconnects or idles out
        while True:
            try:
                hdr = await asyncio.wait_for(reader.readexactly(8), timeout=IDLE_TIMEOUT_S)
            except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                break
            preamble, data_len = struct.unpack(">II", hdr)
            if preamble != 0 or data_len < 3 or data_len + 12 > MAX_PACKET_BYTES:
                log.warning("Invalid frame header from %s", imei)
                break
            rest = await asyncio.wait_for(reader.readexactly(data_len + 4), timeout=IDLE_TIMEOUT_S)
            packet = hdr + rest
            try:
                protocol, records = decode_avl_packet(packet)
            except ValueError as exc:
                log.warning("Decode failed for %s: %s", imei, exc)
                break

            ack_count = len(records)
            if records:
                res = await asyncio.to_thread(_post_records, imei, protocol, records)
                log.info("Forwarded %d records for %s (%s) -> %s", len(records), imei, protocol, res.get("status"))
            writer.write(struct.pack(">I", ack_count))
            await writer.drain()
    except Exception as exc:
        log.warning("Session error (%s): %s", peer, exc)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def handle_health(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        await asyncio.wait_for(reader.read(512), timeout=3.0)
        body = b'{"status":"healthy","service":"logbook-iot-gateway"}'
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode("ascii")
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def main() -> None:
    if not GATEWAY_KEY:
        log.error("IOT_GATEWAY_KEY / IOT_GATEWAY_KEY_FILE is missing!")
        sys.exit(1)
    tcp_srv = await asyncio.start_server(handle_tracker, "0.0.0.0", TCP_PORT)
    health_srv = await asyncio.start_server(handle_health, "127.0.0.1", HEALTH_PORT)
    log.info("Listening TCP :%d (Teltonika Codec 8/8E), health :%d", TCP_PORT, HEALTH_PORT)
    async with tcp_srv, health_srv:
        await asyncio.gather(tcp_srv.serve_forever(), health_srv.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
