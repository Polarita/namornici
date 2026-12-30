#!/usr/bin/env python3
"""Lightweight zero-dependency OTLP/HTTP JSON agent for Polarita Monitoring 2027.
Exports metrics (/v1/metrics), redacted journald logs (/v1/logs), and synthetic traces (/v1/traces)
for Incus container polarita/namornici to VictoriaStack via OTel Collector.
"""
import argparse
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

logging.basicConfig(level=logging.INFO, format="%(asctime)s [namornici-otel] %(levelname)s %(message)s")
log = logging.getLogger("namornici-otel")

OTLP_ENDPOINT = os.environ.get("OTLP_ENDPOINT", "http://100.115.98.11:4318").rstrip("/")
METRICS_INTERVAL = int(os.environ.get("OTLP_METRICS_INTERVAL", "30"))
TRACES_INTERVAL = int(os.environ.get("OTLP_TRACES_INTERVAL", "60"))
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", "/srv/backups/daily"))
CURSOR_FILE = Path(os.environ.get("CURSOR_FILE", "/var/lib/namornici-otel/cursor"))
BRIDGE_SOCKET = Path(os.environ.get("BRIDGE_SOCKET", "/run/logbook-agy-bridge/bridge.sock"))

UNITS = [
    ("www-db.service", "tier-0", "www"),
    ("namornici-backup.timer", "tier-0", "ops"),
    ("www-proxy.service", "tier-1", "www"),
    ("www-frontend.service", "tier-1", "www"),
    ("www-backend.service", "tier-1", "www"),
    ("logbook-proxy.service", "tier-1", "logbook"),
    ("logbook-frontend.service", "tier-1", "logbook"),
    ("logbook-backend.service", "tier-1", "logbook"),
    ("logbook-worker.service", "tier-1", "logbook"),
    ("logbook-iot-gateway.service", "tier-1", "logbook"),
    ("logbook-searouter.service", "tier-2", "logbook"),
    ("logbook-weather-router.service", "tier-2", "logbook"),
    ("logbook-agy-bridge.service", "tier-2", "ops"),
]

HTTP_PROBES = [
    ("www_health", "http://127.0.0.1:3030/api/health", lambda b: '"db":"ok"' in b.replace(" ", "")),
    ("logbook_healthz", "http://127.0.0.1:3031/healthz", lambda b: '"status":"healthy"' in b.replace(" ", "")),
    ("logbook_public_widget", "http://127.0.0.1:3031/api/v1/tracking/public/widget", lambda b: '"voyages"' in b),
]

_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._~+/=-]+|"
    r"(?:api[_-]?key|token|password|secret|authorization|x-iot-gateway-key)\s*[:=]\s*[^\s,;\"']+)"
)


def redact(text: str) -> str:
    return _SECRET_RE.sub("[REDACTED]", text or "")


def _resource_attrs():
    return [
        {"key": "service.name", "value": {"stringValue": "namornici"}},
        {"key": "host.name", "value": {"stringValue": "namornici"}},
        {"key": "deployment.environment", "value": {"stringValue": "production"}},
        {"key": "polarita.node", "value": {"stringValue": "namornici"}},
        {"key": "polarita.tier", "value": {"stringValue": "tier-1"}},
    ]


def _otlp_attrs(d: dict):
    out = []
    for k, v in d.items():
        if isinstance(v, bool):
            out.append({"key": k, "value": {"boolValue": v}})
        elif isinstance(v, int):
            out.append({"key": k, "value": {"intValue": str(v)}})
        elif isinstance(v, float):
            out.append({"key": k, "value": {"doubleValue": v}})
        else:
            out.append({"key": k, "value": {"stringValue": str(v)}})
    return out


def _post_otlp(path: str, payload: dict) -> int:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OTLP_ENDPOINT}{path}",
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()
        return resp.status


def _is_unit_active(unit: str) -> bool:
    try:
        r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def _http_probe(url: str, checker):
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = resp.read(8192).decode("utf-8", errors="ignore")
            ok = (200 <= resp.status < 300) and checker(body)
    except Exception:
        ok = False
    ms = (time.monotonic() - t0) * 1000.0
    return ok, round(ms, 2)


def _tcp_probe(host: str, port: int):
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=3):
            ok = True
    except Exception:
        ok = False
    ms = (time.monotonic() - t0) * 1000.0
    return ok, round(ms, 2)


def _read_backup_stats():
    try:
        files = [p for p in BACKUP_DIR.iterdir() if p.is_file()]
        if not files:
            return -1.0, 0
        latest = max(files, key=lambda p: p.stat().st_mtime)
        st = latest.stat()
        age_h = max(0.0, (time.time() - st.st_mtime) / 3600.0)
        return round(age_h, 2), int(st.st_size)
    except Exception:
        return -1.0, 0


def _read_host_stats():
    mem_total = 0
    mem_avail = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                mem_total = int(line.split()[1]) * 1024
            elif line.startswith("MemAvailable:"):
                mem_avail = int(line.split()[1]) * 1024
    except Exception:
        pass
    mem_ratio = ((mem_total - mem_avail) / mem_total) if mem_total > 0 else 0.0
    try:
        load1 = float(Path("/proc/loadavg").read_text().split()[0])
    except Exception:
        load1 = 0.0
    try:
        du = shutil.disk_usage("/")
        disk_ratio = du.used / du.total if du.total > 0 else 0.0
    except Exception:
        disk_ratio = 0.0
    return round(mem_ratio, 4), int(mem_avail), round(load1, 2), round(disk_ratio, 4)


def _gauge_metric(name: str, points: list):
    return {"name": name, "gauge": {"dataPoints": points}}


def _dp(ts_ns: str, val, attrs: dict = None):
    d = {"timeUnixNano": ts_ns}
    if isinstance(val, int) and not isinstance(val, bool):
        d["asInt"] = str(val)
    else:
        d["asDouble"] = float(val)
    if attrs:
        d["attributes"] = _otlp_attrs(attrs)
    return d


def collect_and_send_metrics():
    ts_ns = str(time.time_ns())
    unit_pts = []
    active_count = 0
    for unit, tier, stack in UNITS:
        up = 1 if _is_unit_active(unit) else 0
        active_count += up
        unit_pts.append(_dp(ts_ns, up, {"unit": unit, "tier": tier, "stack": stack}))

    http_up_pts = []
    http_lat_pts = []
    http_results = []
    for name, url, checker in HTTP_PROBES:
        ok, ms = _http_probe(url, checker)
        http_results.append((name, ok, ms))
        http_up_pts.append(_dp(ts_ns, 1 if ok else 0, {"target": name}))
        http_lat_pts.append(_dp(ts_ns, ms, {"target": name}))

    tcp_ok, tcp_ms = _tcp_probe("127.0.0.1", 5027)
    bridge_up = 1 if BRIDGE_SOCKET.exists() else 0
    backup_age_h, backup_bytes = _read_backup_stats()
    mem_ratio, mem_avail, load1, disk_ratio = _read_host_stats()

    metrics = [
        _gauge_metric("namornici_unit_active", unit_pts),
        _gauge_metric("namornici_units_active_total", [_dp(ts_ns, active_count)]),
        _gauge_metric("namornici_units_expected_total", [_dp(ts_ns, len(UNITS))]),
        _gauge_metric("namornici_http_probe_up", http_up_pts),
        _gauge_metric("namornici_http_probe_latency_ms", http_lat_pts),
        _gauge_metric("namornici_tcp_probe_up", [_dp(ts_ns, 1 if tcp_ok else 0, {"target": "iot_gateway_5027"})]),
        _gauge_metric("namornici_agy_bridge_socket_up", [_dp(ts_ns, bridge_up)]),
        _gauge_metric("namornici_backup_latest_bytes", [_dp(ts_ns, backup_bytes)]),
        _gauge_metric("namornici_host_mem_used_ratio", [_dp(ts_ns, mem_ratio)]),
        _gauge_metric("namornici_host_mem_available_bytes", [_dp(ts_ns, mem_avail)]),
        _gauge_metric("namornici_host_load1", [_dp(ts_ns, load1)]),
        _gauge_metric("namornici_host_disk_used_ratio", [_dp(ts_ns, disk_ratio)]),
    ]
    if backup_age_h >= 0:
        metrics.append(_gauge_metric("namornici_backup_age_hours", [_dp(ts_ns, backup_age_h)]))

    payload = {
        "resourceMetrics": [{
            "resource": {"attributes": _resource_attrs()},
            "scopeMetrics": [{
                "scope": {"name": "namornici-otel-agent", "version": "1.0.0"},
                "metrics": metrics,
            }],
        }]
    }
    status = _post_otlp("/v1/metrics", payload)
    return status, active_count, backup_age_h, http_results, (tcp_ok, tcp_ms)


def collect_and_send_logs(force_sample: bool = False):
    cmd = ["journalctl", "-o", "json", "--priority=0..4", "--no-pager", "-n", "100"]
    cursor = None
    if CURSOR_FILE.exists():
        cursor = CURSOR_FILE.read_text(encoding="utf-8").strip() or None
    if cursor:
        cmd.extend(["--after-cursor", cursor])
    else:
        cmd.extend(["--since", "2 minutes ago"])

    r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    records = []
    last_cursor = cursor
    sev_map = {"0": (21, "FATAL"), "1": (21, "FATAL"), "2": (21, "FATAL"), "3": (17, "ERROR"), "4": (13, "WARN")}

    for line in r.stdout.splitlines():
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if obj.get("__CURSOR"):
            last_cursor = obj["__CURSOR"]
        msg = obj.get("MESSAGE")
        if isinstance(msg, list):
            msg = bytes(msg).decode("utf-8", errors="ignore")
        msg_str = redact(str(msg or ""))[:2000]
        if not msg_str:
            continue
        prio = str(obj.get("PRIORITY", "4"))
        sev_num, sev_txt = sev_map.get(prio, (13, "WARN"))
        ts_us = obj.get("__REALTIME_TIMESTAMP")
        ts_ns = str(int(ts_us) * 1000) if ts_us and str(ts_us).isdigit() else str(time.time_ns())
        unit = str(obj.get("_SYSTEMD_UNIT") or obj.get("SYSLOG_IDENTIFIER") or "system")
        records.append({
            "timeUnixNano": ts_ns,
            "severityNumber": sev_num,
            "severityText": sev_txt,
            "body": {"stringValue": msg_str},
            "attributes": _otlp_attrs({"systemd.unit": unit}),
        })

    if not records and force_sample:
        records.append({
            "timeUnixNano": str(time.time_ns()),
            "severityNumber": 9,
            "severityText": "INFO",
            "body": {"stringValue": "namornici-otel-agent heartbeat OK (no new warn/err journal entries)"},
            "attributes": _otlp_attrs({"systemd.unit": "namornici-otel-agent.service"}),
        })

    if not records:
        return None, 0

    payload = {
        "resourceLogs": [{
            "resource": {"attributes": _resource_attrs()},
            "scopeLogs": [{
                "scope": {"name": "namornici-otel-agent", "version": "1.0.0"},
                "logRecords": records,
            }],
        }]
    }
    status = _post_otlp("/v1/logs", payload)
    if last_cursor:
        try:
            CURSOR_FILE.parent.mkdir(parents=True, exist_ok=True)
            CURSOR_FILE.write_text(last_cursor, encoding="utf-8")
        except Exception:
            pass
    return status, len(records)


def send_synthetic_trace(http_results, tcp_result):
    trace_id = secrets.token_hex(16)
    root_span_id = secrets.token_hex(8)
    start_ns = time.time_ns()
    spans = []
    offset_ns = 0
    all_ok = True

    for name, ok, ms in http_results:
        all_ok = all_ok and ok
        dur_ns = max(100_000, int(ms * 1_000_000))
        spans.append({
            "traceId": trace_id,
            "spanId": secrets.token_hex(8),
            "parentSpanId": root_span_id,
            "name": f"probe.{name}",
            "kind": 3,
            "startTimeUnixNano": str(start_ns + offset_ns),
            "endTimeUnixNano": str(start_ns + offset_ns + dur_ns),
            "attributes": _otlp_attrs({"probe.type": "http", "probe.ok": ok, "probe.latency_ms": ms}),
            "status": {"code": 1 if ok else 2},
        })
        offset_ns += dur_ns

    tcp_ok, tcp_ms = tcp_result
    all_ok = all_ok and tcp_ok
    tcp_dur_ns = max(100_000, int(tcp_ms * 1_000_000))
    spans.append({
        "traceId": trace_id,
        "spanId": secrets.token_hex(8),
        "parentSpanId": root_span_id,
        "name": "probe.iot_gateway_5027",
        "kind": 3,
        "startTimeUnixNano": str(start_ns + offset_ns),
        "endTimeUnixNano": str(start_ns + offset_ns + tcp_dur_ns),
        "attributes": _otlp_attrs({"probe.type": "tcp", "probe.ok": tcp_ok, "probe.latency_ms": tcp_ms}),
        "status": {"code": 1 if tcp_ok else 2},
    })
    offset_ns += tcp_dur_ns

    spans.insert(0, {
        "traceId": trace_id,
        "spanId": root_span_id,
        "name": "namornici.synthetic.health_probe",
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(start_ns + max(1_000_000, offset_ns)),
        "attributes": _otlp_attrs({"synthetic": True, "all_ok": all_ok}),
        "status": {"code": 1 if all_ok else 2},
    })

    payload = {
        "resourceSpans": [{
            "resource": {"attributes": _resource_attrs()},
            "scopeSpans": [{
                "scope": {"name": "namornici-otel-agent", "version": "1.0.0"},
                "spans": spans,
            }],
        }]
    }
    return _post_otlp("/v1/traces", payload), trace_id


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="Send metrics, logs, and synthetic trace once and exit.")
    args = ap.parse_args()

    last_trace = 0.0
    while True:
        try:
            m_status, active, backup_age_h, http_res, tcp_res = collect_and_send_metrics()
            l_status, l_cnt = collect_and_send_logs(force_sample=args.once)
            t_status = None
            trace_id = None
            now = time.monotonic()
            if args.once or (now - last_trace >= TRACES_INTERVAL):
                t_status, trace_id = send_synthetic_trace(http_res, tcp_res)
                last_trace = now
            log.info(
                "OTLP export OK: metrics=%s (units=%d/%d, backup_age_h=%s) logs=%s(%d) traces=%s(%s)",
                m_status, active, len(UNITS), backup_age_h, l_status, l_cnt, t_status, trace_id or "-",
            )
            if args.once:
                return 0
        except Exception as exc:
            log.warning("OTLP export error: %s", exc)
            if args.once:
                return 1
        time.sleep(METRICS_INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
