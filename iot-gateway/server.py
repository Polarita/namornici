"""Zero-dependency multi-protocol asyncio TCP IoT Gateway on :5027:
- Teltonika Codec 8 / 8 Extended (0x00 0x0F preamble)
- GT06 / Concox / Jimi LL301 / MiCODUS (0x78 0x78 / 0x79 0x79)
- H02 / SinoTrack ST-901L/905L/915L (ASCII '*' or binary '$')
+ lightweight HTTP /health endpoint for Podman HealthCmd.
"""
import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import urllib.request

from protocols.gt06 import handle_gt06_session
from protocols.h02 import handle_h02_session
from protocols.teltonika import handle_teltonika_session

logging.basicConfig(level=logging.INFO, format="%(asctime)s [iot-gateway] %(levelname)s %(message)s")
log = logging.getLogger("iot-gateway")

TCP_PORT = int(os.environ.get("IOT_TCP_PORT", "5027"))
HEALTH_PORT = int(os.environ.get("IOT_HEALTH_PORT", "8082"))
BACKEND_INGEST_URL = os.environ.get("BACKEND_INGEST_URL", "http://logbook-backend:8000/api/v1/iot/ingest")
IDLE_TIMEOUT_S = 30.0
SUPPORTED_PROTOCOLS = ["codec8", "codec8e", "h02", "gt06"]


def load_gateway_key() -> str:
    key_file = os.environ.get("IOT_GATEWAY_KEY_FILE")
    if key_file:
        val = Path(key_file).read_text(encoding="utf-8").strip()
        if val:
            return val
    return os.environ.get("IOT_GATEWAY_KEY", "").strip()


GATEWAY_KEY = load_gateway_key()


def _post_records_sync(imei: str, protocol: str, records: list) -> dict:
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


async def post_records(imei: str, protocol: str, records: list) -> dict:
    return await asyncio.to_thread(_post_records_sync, imei, protocol, records)


async def handle_tracker(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    try:
        first2 = await asyncio.wait_for(reader.readexactly(2), timeout=IDLE_TIMEOUT_S)
        if first2 == b"\x00\x0f":
            await handle_teltonika_session(first2, reader, writer, post_records, IDLE_TIMEOUT_S)
        elif first2 in (b"\x78\x78", b"\x79\x79"):
            await handle_gt06_session(first2, reader, writer, post_records, IDLE_TIMEOUT_S)
        elif first2[:1] in (b"*", b"$"):
            await handle_h02_session(first2, reader, writer, post_records, IDLE_TIMEOUT_S)
        else:
            log.warning("Unknown protocol magic %s from %s", first2.hex(), peer)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError):
        pass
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
        body = json.dumps({
            "status": "healthy",
            "service": "logbook-iot-gateway",
            "protocols": SUPPORTED_PROTOCOLS,
        }).encode("utf-8")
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
    log.info("Listening TCP :%d (%s), health :%d", TCP_PORT, ", ".join(SUPPORTED_PROTOCOLS), HEALTH_PORT)
    async with tcp_srv, health_srv:
        await asyncio.gather(tcp_srv.serve_forever(), health_srv.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
