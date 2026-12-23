from __future__ import annotations

import argparse
import http.client
import json
import logging
import logging.handlers
import math
import signal
import socket
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from fm_matcher import FMMatcher, safe_float
from fuel_estimator import FuelEstimator

_INVALID_JSON_BYTES = b'{"valid": false}'
_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}

_STATUS_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>WTRTI Telemetry Proxy</title>
<style>
  body { font-family: system-ui, -apple-system, sans-serif; background: #14171c; color: #e6edf3; margin: 24px auto; max-width: 860px; padding: 0 16px; }
  h1 { font-size: 20px; margin: 0 0 16px; }
  .card { background: #1c2128; border: 1px solid #30363d; border-radius: 8px; padding: 14px 16px; margin-bottom: 14px; }
  .row { display: flex; gap: 16px; flex-wrap: wrap; align-items: center; }
  .badge { padding: 4px 10px; border-radius: 999px; font-weight: 600; font-size: 13px; }
  .PASSTHROUGH { background: #1f6f3e; color: #d2fedb; }
  .FALLBACK_SYNTH { background: #9e6a03; color: #fff8c5; }
  .HANGAR { background: #30363d; color: #c9d1d9; }
  .OFFLINE { background: #8e1519; color: #ffdcd7; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #30363d; }
  button { background: #2d333b; color: #e6edf3; border: 1px solid #444c56; border-radius: 6px; padding: 4px 10px; cursor: pointer; }
  button:hover { background: #373e47; }
  input { background: #0d1117; color: #e6edf3; border: 1px solid #444c56; border-radius: 6px; padding: 6px 10px; width: 260px; }
  .muted { color: #8b949e; font-size: 12px; }
  .events { font-family: ui-monospace, Consolas, monospace; font-size: 12px; max-height: 220px; overflow: auto; }
  .err { color: #ff7b72; font-size: 12px; margin-top: 6px; }
</style>
</head>
<body>
  <h1>WTRTI Telemetry Stability Proxy</h1>
  <div class="card">
    <div class="row">
      <span id="mode" class="badge HANGAR">LOADING</span>
      <span>Active: <strong id="activeType">-</strong> <span id="activeSrc" class="muted"></span></span>
      <span>Override: <strong id="override">none</strong> <button id="clearBtn">Clear</button></span>
      <span>Compass: <strong id="compass">-</strong></span>
    </div>
    <div class="row muted" style="margin-top:10px">
      <span>Upstream: <code id="upstream">-</code></span>
      <span>Uptime: <span id="uptime">0</span>s</span>
      <span>Requests: <span id="reqs">0</span></span>
      <span>Synthesized: <span id="synths">0</span></span>
      <span>Errors: <span id="errs">0</span></span>
    </div>
  </div>

  <div class="card">
    <div class="row">
      <strong>Manual Aircraft Override</strong>
      <input id="search" placeholder="Search FM or aircraft name (e.g. f_15ex, Su-30)">
    </div>
    <div id="searchErr" class="err"></div>
    <table id="searchTable" style="margin-top:8px; display:none">
      <thead><tr><th>FM Name</th><th>English</th><th>Fuel (kg)</th><th>Engines</th><th></th></tr></thead>
      <tbody></tbody>
    </table>
  </div>

  <div class="card">
    <strong>Auto-Matched FM Candidates</strong>
    <table style="margin-top:8px">
      <thead><tr><th>FM Name</th><th>English</th><th>Fuel (kg)</th><th>Diff</th><th>Score</th><th></th></tr></thead>
      <tbody id="candBody"><tr><td colspan="6" class="muted">No candidates yet</td></tr></tbody>
    </table>
  </div>

  <div class="card">
    <strong>Recent Events</strong>
    <div id="events" class="events" style="margin-top:8px"></div>
  </div>

<script>
async function setOverride(name) {
  const err = document.getElementById('searchErr');
  err.textContent = '';
  const r = await fetch('/_api/override', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({type: name})
  });
  const data = await r.json();
  if (!r.ok) {
    err.textContent = data.error || ('HTTP ' + r.status);
    return;
  }
  renderStatus(data);
}

function renderStatus(s) {
  const m = document.getElementById('mode');
  m.textContent = s.mode;
  m.className = 'badge ' + s.mode;
  document.getElementById('activeType').textContent = s.active_type || '-';
  document.getElementById('activeSrc').textContent = s.active_type_source ? '(' + s.active_type_source + ')' : '';
  document.getElementById('override').textContent = s.manual_override || 'none';
  document.getElementById('compass').textContent = s.last_compass !== null && s.last_compass !== undefined ? s.last_compass.toFixed(1) + '°' : '-';
  document.getElementById('upstream').textContent = s.upstream;
  document.getElementById('uptime').textContent = s.uptime_s.toFixed(0);
  document.getElementById('reqs').textContent = s.request_count;
  document.getElementById('synths').textContent = s.synth_count;
  document.getElementById('errs').textContent = s.upstream_errors;

  const cb = document.getElementById('candBody');
  cb.textContent = '';
  if (!s.candidates || s.candidates.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 6; td.className = 'muted'; td.textContent = 'No candidates';
    tr.appendChild(td); cb.appendChild(tr);
  } else {
    for (const c of s.candidates) {
      const tr = document.createElement('tr');
      for (const txt of [c.name, c.english, c.max_fuel_mass, c.fuel_abs_diff + ' kg', c.score]) {
        const td = document.createElement('td'); td.textContent = txt; tr.appendChild(td);
      }
      const td = document.createElement('td');
      const b = document.createElement('button'); b.textContent = 'Select';
      b.onclick = () => setOverride(c.name);
      td.appendChild(b); tr.appendChild(td);
      cb.appendChild(tr);
    }
  }

  const ev = document.getElementById('events');
  ev.textContent = '';
  for (const e of (s.events || []).slice().reverse()) {
    const d = document.createElement('div');
    d.textContent = `${e.ts} [${e.event}] ${e.prev_mode ? e.prev_mode + ' -> ' : ''}${e.mode}${e.detail ? ' | ' + e.detail : ''}`;
    ev.appendChild(d);
  }
}

async function refresh() {
  try {
    const r = await fetch('/_api/status');
    if (r.ok) renderStatus(await r.json());
  } catch (e) {}
}

let searchTimer = null;
document.getElementById('search').addEventListener('input', (ev) => {
  clearTimeout(searchTimer);
  const q = ev.target.value.trim();
  const tbl = document.getElementById('searchTable');
  if (!q) { tbl.style.display = 'none'; return; }
  searchTimer = setTimeout(async () => {
    const r = await fetch('/_api/aircraft?q=' + encodeURIComponent(q));
    if (!r.ok) return;
    const rows = await r.json();
    const tb = tbl.querySelector('tbody');
    tb.textContent = '';
    for (const row of rows) {
      const tr = document.createElement('tr');
      for (const txt of [row.name, row.english, row.max_fuel_mass, row.num_engines]) {
        const td = document.createElement('td'); td.textContent = txt; tr.appendChild(td);
      }
      const td = document.createElement('td');
      const b = document.createElement('button'); b.textContent = 'Override';
      b.onclick = () => setOverride(row.name);
      td.appendChild(b); tr.appendChild(td);
      tb.appendChild(tr);
    }
    tbl.style.display = rows.length ? 'table' : 'none';
  }, 150);
});

document.getElementById('clearBtn').addEventListener('click', () => setOverride(null));
refresh();
setInterval(refresh, 2000);
</script>
</body>
</html>
"""


def _parse_host_port(value: str) -> tuple[str, int]:
    host, sep, port_str = value.rpartition(":")
    if not sep or not host:
        raise ValueError(f"Expected host:port, got {value!r}")
    return host.strip("[]"), int(port_str)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UpstreamClient:
    """Stateless-per-request HTTP client with host-level offline backoff.

    War Thunder sends HTTP/1.1 responses without Connection: close and then
    aborts the socket immediately (WinError 10053). Sending Connection: close
    avoids futile retries while read timeouts stay isolated from offline backoff.
    """

    def __init__(self, host: str, port: int, timeout: float = 0.5, offline_backoff: float = 1.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.offline_backoff = offline_backoff
        self._lock = threading.Lock()
        self._offline_until = 0.0

    def get(self, path: str) -> tuple[int | None, str, bytes, str | None]:
        now = time.monotonic()
        with self._lock:
            if now < self._offline_until:
                return (None, "application/json", b"", "offline_backoff")

        conn: http.client.HTTPConnection | None = None
        try:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            try:
                conn.connect()
            except (ConnectionRefusedError, ConnectionResetError, TimeoutError, socket.timeout, OSError) as exc:
                with self._lock:
                    self._offline_until = time.monotonic() + self.offline_backoff
                return (None, "application/json", b"", f"connect_error:{type(exc).__name__}")

            conn.request("GET", path, headers={"Connection": "close"})
            resp = conn.getresponse()
            body = resp.read()
            content_type = resp.getheader("Content-Type") or "application/octet-stream"
            return (resp.status, content_type, body, None)
        except (TimeoutError, socket.timeout, http.client.HTTPException, OSError) as exc:
            return (None, "application/json", b"", f"read_error:{type(exc).__name__}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def _is_connect_error(error: str | None) -> bool:
    return error == "offline_backoff" or (error is not None and error.startswith("connect_error:"))


def _build_logger(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "diagnostics.jsonl"
    logger = logging.getLogger(f"wtrti_proxy.{id(log_path)}.{time.monotonic_ns()}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=1_048_576,
        backupCount=2,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    return logger


class ProxyCore:
    def __init__(
        self,
        upstream: UpstreamClient,
        matcher: FMMatcher,
        log_dir: Path,
        state_ttl: float = 2.0,
        cache_invalidate_after: float = 10.0,
    ) -> None:
        self.upstream = upstream
        self.matcher = matcher
        self.fuel_estimator = FuelEstimator()
        self.log_dir = log_dir
        self.state_ttl = state_ttl
        self.cache_invalidate_after = cache_invalidate_after
        self._logger = _build_logger(log_dir)
        self._lock = threading.Lock()

        self.started_at_monotonic = time.monotonic()
        self.mode = "OFFLINE"
        self.last_state: dict[str, Any] | None = None
        self.last_state_ts = 0.0
        self.last_valid_type: str | None = None
        self.last_valid_mfuel0: float | None = None
        self.last_valid_engines = 0
        self.inactive_since_ts: float | None = None
        self.manual_override: str | None = None
        self.active_type: str | None = None
        self.active_type_source: str | None = None
        self.last_candidates: list[dict[str, Any]] = []
        self.last_compass: float | None = None
        self.last_compass_ts = 0.0
        self.request_count = 0
        self.synth_count = 0
        self.upstream_errors = 0
        self.fuel_injected = False
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=50)

        self._record_event("startup", self.mode, None, f"upstream={upstream.host}:{upstream.port} fm_count={matcher.count}")

    def close(self) -> None:
        with self._lock:
            self._record_event("shutdown", self.mode, None, "proxy stopping")
        for h in list(self._logger.handlers):
            h.close()
            self._logger.removeHandler(h)

    def _record_event(self, event: str, mode: str, prev_mode: str | None, detail: str = "") -> None:
        entry = {
            "ts": _utc_iso(),
            "event": event,
            "mode": mode,
            "prev_mode": prev_mode,
            "detail": detail,
        }
        self.recent_events.append(entry)
        try:
            self._logger.info(json.dumps(entry, ensure_ascii=False))
        except Exception:
            pass

    def _set_mode_locked(self, new_mode: str, detail: str = "") -> None:
        if new_mode != self.mode:
            prev = self.mode
            self.mode = new_mode
            self._record_event("mode_change", new_mode, prev, detail)

    def _mark_inactive_locked(self, now: float) -> None:
        if self.inactive_since_ts is None:
            self.inactive_since_ts = now
        elif (now - self.inactive_since_ts) > self.cache_invalidate_after and self.last_valid_type is not None:
            self.last_valid_type = None
            self.last_valid_mfuel0 = None
            self.last_valid_engines = 0
            self._record_event("cache_clear", self.mode, None, "session cache expired")

    def _update_compass_from_map_obj(self, body: bytes) -> None:
        compass: float | None = None
        if body:
            try:
                items = json.loads(body)
                if isinstance(items, list):
                    for obj in items:
                        if isinstance(obj, dict) and obj.get("icon") == "Player":
                            dx = safe_float(obj.get("dx"), 0.0)
                            dy = safe_float(obj.get("dy"), 0.0)
                            if not (dx == 0.0 and dy == 0.0):
                                compass = math.degrees(math.atan2(dx, -dy)) % 360.0
                            break
            except (ValueError, TypeError):
                compass = None

        with self._lock:
            self.last_compass = compass
            self.last_compass_ts = time.monotonic() if compass is not None else 0.0

    def handle_state(self, path: str) -> tuple[int, str, bytes]:
        with self._lock:
            self.request_count += 1

        status, content_type, body, error = self.upstream.get(path)
        now = time.monotonic()

        if _is_connect_error(error):
            with self._lock:
                self.upstream_errors += 1
                self.last_state = None
                self.last_state_ts = 0.0
                self.fuel_injected = False
                self._set_mode_locked("OFFLINE", error or "unreachable")
                self._mark_inactive_locked(now)
            self.fuel_estimator.reset()
            return (200, "application/json", _INVALID_JSON_BYTES)

        if error is not None or status != 200:
            with self._lock:
                self.upstream_errors += 1
            return (200, "application/json", _INVALID_JSON_BYTES)

        try:
            data = json.loads(body)
            if isinstance(data, dict) and data.get("valid") is True:
                with self._lock:
                    self.last_state = data
                    self.last_state_ts = now
                    active_type = self.active_type
                self.fuel_estimator.update(data, now, active_type)
        except (ValueError, TypeError):
            pass

        return (200, content_type, body)

    def handle_map_obj(self, path: str) -> tuple[int, str, bytes]:
        with self._lock:
            self.request_count += 1

        status, content_type, body, error = self.upstream.get(path)
        if error is not None or status != 200:
            with self._lock:
                self.upstream_errors += 1
                self.last_compass = None
                self.last_compass_ts = 0.0
            return (502, "application/json", b"{}")

        self._update_compass_from_map_obj(body)
        return (status, content_type, body)

    def _synthesize_indicators(self, state: dict[str, Any], now: float) -> bytes:
        candidates = self.matcher.match_aircraft(state)
        sig = self.matcher.extract_state_signature(state)
        mfuel0 = float(sig["mfuel0"])
        num_engines = int(sig["num_engines"])

        with self._lock:
            self.last_candidates = candidates
            if self.manual_override:
                active_type = self.manual_override
                source = "override"
            elif (
                self.last_valid_type
                and self.last_valid_mfuel0
                and self.last_valid_mfuel0 > 0
                and mfuel0 > 0
                and num_engines == self.last_valid_engines
                and abs(mfuel0 - self.last_valid_mfuel0) / self.last_valid_mfuel0 <= 0.03
            ):
                active_type = self.last_valid_type
                source = "session_cache"
            elif candidates:
                active_type = candidates[0]["name"]
                source = "fm_match"
            else:
                active_type = "unknown_air"
                source = "unknown_air"

            self.active_type = active_type
            self.active_type_source = source
            self.inactive_since_ts = None
            self.synth_count += 1
            self._set_mode_locked("FALLBACK_SYNTH", f"type={active_type} source={source}")

            compass: float | None = None
            if self.last_compass is not None and (now - self.last_compass_ts) <= 2.0:
                compass = round(self.last_compass, 2)
            self.fuel_injected = True

        est_fuel = self.fuel_estimator.update(state, now, active_type)
        fuel_val = round(est_fuel, 4) if est_fuel is not None else safe_float(state.get("Mfuel, kg"), 0.0)

        payload: dict[str, Any] = {
            "valid": True,
            "army": "air",
            "type": active_type,
            "fuel": fuel_val,
            "flaps": safe_float(state.get("flaps, %"), 0.0) / 100.0,
            "gears": safe_float(state.get("gear, %"), 0.0) / 100.0,
            "throttle": safe_float(state.get("throttle 1, %"), 0.0) / 100.0,
        }
        if compass is not None:
            payload["compass"] = compass
        return json.dumps(payload).encode("utf-8")

    def handle_indicators(self, path: str) -> tuple[int, str, bytes]:
        with self._lock:
            self.request_count += 1

        status, content_type, body, error = self.upstream.get(path)
        now = time.monotonic()

        if error is None and status == 200:
            try:
                data = json.loads(body)
            except (ValueError, TypeError):
                data = None
            if isinstance(data, dict) and data.get("valid") is True:
                ind_type = data.get("type")
                fresh_state: dict[str, Any] | None = None
                with self._lock:
                    self.inactive_since_ts = None
                    self._set_mode_locked("PASSTHROUGH", f"type={ind_type}")
                    if isinstance(ind_type, str) and ind_type:
                        self.last_valid_type = ind_type
                        self.active_type = ind_type
                        self.active_type_source = "upstream"
                    if self.last_state is not None and (now - self.last_state_ts) <= self.state_ttl:
                        fresh_state = self.last_state
                        sig = self.matcher.extract_state_signature(self.last_state)
                        self.last_valid_mfuel0 = float(sig["mfuel0"])
                        self.last_valid_engines = int(sig["num_engines"])
                has_upstream_fuel = data.get("fuel") is not None
                if not has_upstream_fuel and fresh_state is not None:
                    est_fuel = self.fuel_estimator.update(
                        fresh_state,
                        now,
                        ind_type if isinstance(ind_type, str) else None,
                    )
                    if est_fuel is not None:
                        data["fuel"] = round(est_fuel, 4)
                        with self._lock:
                            self.fuel_injected = True
                        return (200, "application/json", json.dumps(data).encode("utf-8"))
                with self._lock:
                    self.fuel_injected = False
                return (200, content_type, body)

        if _is_connect_error(error):
            with self._lock:
                self.upstream_errors += 1
                self.last_state = None
                self.last_state_ts = 0.0
                self.active_type = None
                self.active_type_source = None
                self.fuel_injected = False
                self._set_mode_locked("OFFLINE", error or "unreachable")
                self._mark_inactive_locked(now)
            self.fuel_estimator.reset()
            return (200, "application/json", _INVALID_JSON_BYTES)

        if error is not None:
            with self._lock:
                self.upstream_errors += 1

        state: dict[str, Any] | None = None
        with self._lock:
            if self.last_state is not None and (now - self.last_state_ts) <= self.state_ttl:
                state = self.last_state

        if state is None:
            s_status, _s_ct, s_body, s_err = self.upstream.get("/state")
            if s_err is None and s_status == 200:
                try:
                    parsed = json.loads(s_body)
                    if isinstance(parsed, dict) and parsed.get("valid") is True:
                        state = parsed
                        with self._lock:
                            self.last_state = parsed
                            self.last_state_ts = time.monotonic()
                except (ValueError, TypeError):
                    pass
            elif _is_connect_error(s_err):
                with self._lock:
                    self.upstream_errors += 1
                    self.last_state = None
                    self.last_state_ts = 0.0
                    self.active_type = None
                    self.active_type_source = None
                    self._set_mode_locked("OFFLINE", s_err or "unreachable")
                    self._mark_inactive_locked(time.monotonic())
                return (200, "application/json", _INVALID_JSON_BYTES)

        if state is not None:
            synth = self._synthesize_indicators(state, time.monotonic())
            return (200, "application/json", synth)

        with self._lock:
            self.active_type = None
            self.active_type_source = None
            self.last_candidates = []
            self.fuel_injected = False
            self._set_mode_locked("HANGAR", "indicators and state invalid")
            self._mark_inactive_locked(time.monotonic())
        self.fuel_estimator.reset()
        return (200, "application/json", _INVALID_JSON_BYTES)

    def handle_passthrough(self, path: str) -> tuple[int, str, bytes]:
        with self._lock:
            self.request_count += 1
        status, content_type, body, error = self.upstream.get(path)
        if error is not None or status is None:
            with self._lock:
                self.upstream_errors += 1
            if urlparse(path).path.endswith(".json"):
                return (502, "application/json", b"{}")
            return (502, "text/plain", b"")
        return (status, content_type, body)

    def status_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            events = list(self.recent_events)[-20:]
            return {
                "service": "wtrti_proxy",
                "mode": self.mode,
                "upstream": f"{self.upstream.host}:{self.upstream.port}",
                "uptime_s": round(now - self.started_at_monotonic, 1),
                "active_type": self.active_type,
                "active_type_source": self.active_type_source,
                "manual_override": self.manual_override,
                "last_valid_type": self.last_valid_type,
                "last_compass": round(self.last_compass, 2) if self.last_compass is not None else None,
                "request_count": self.request_count,
                "synth_count": self.synth_count,
                "upstream_errors": self.upstream_errors,
                "fuel_injected": self.fuel_injected,
                "fuel_estimator": self.fuel_estimator.snapshot(),
                "candidates": list(self.last_candidates),
                "events": events,
            }

    def set_override(self, raw_name: Any) -> tuple[int, dict[str, Any]]:
        if raw_name is None or raw_name == "":
            with self._lock:
                self.manual_override = None
                if self.active_type_source == "override":
                    self.active_type_source = None
                self._record_event("override", self.mode, None, "cleared")
            return (200, self.status_snapshot())

        if not isinstance(raw_name, str):
            return (400, {"error": "invalid_type_value"})

        name = raw_name.strip()
        if not name:
            with self._lock:
                self.manual_override = None
                self._record_event("override", self.mode, None, "cleared")
            return (200, self.status_snapshot())

        if not self.matcher.has_fm(name):
            return (400, {"error": "unknown_fm_name"})

        with self._lock:
            self.manual_override = name
            if self.mode == "FALLBACK_SYNTH":
                self.active_type = name
                self.active_type_source = "override"
            self._record_event("override", self.mode, None, f"set={name}")
        return (200, self.status_snapshot())


def make_handler(core: ProxyCore) -> type[BaseHTTPRequestHandler]:
    class ProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            self._send(status, "application/json", json.dumps(payload).encode("utf-8"))

        def _host_allowed(self) -> bool:
            raw = self.headers.get("Host", "")
            host = raw.rsplit(":", 1)[0].strip().strip("[]").lower()
            return host in _ALLOWED_HOSTS

        def _origin_allowed(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            parsed = urlparse(origin)
            return (parsed.hostname or "").lower() in _ALLOWED_HOSTS

        def do_GET(self) -> None:
            if not self._host_allowed():
                self._send_json(403, {"error": "forbidden_host"})
                return

            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/_status":
                self._send(200, "text/html; charset=utf-8", _STATUS_HTML.encode("utf-8"))
                return
            if path == "/_api/status":
                self._send_json(200, core.status_snapshot())
                return
            if path == "/_api/aircraft":
                q = parse_qs(parsed.query).get("q", [""])[0]
                self._send_json(200, core.matcher.search_aircraft(q, limit=30))
                return
            if path.startswith("/_"):
                self._send_json(404, {"error": "not_found"})
                return

            if path == "/indicators":
                st, ct, body = core.handle_indicators(self.path)
            elif path == "/state":
                st, ct, body = core.handle_state(self.path)
            elif path == "/map_obj.json":
                st, ct, body = core.handle_map_obj(self.path)
            else:
                st, ct, body = core.handle_passthrough(self.path)

            self._send(st, ct, body)

        def do_POST(self) -> None:
            if not self._host_allowed() or not self._origin_allowed():
                self._send_json(403, {"error": "forbidden_origin"})
                return

            parsed = urlparse(self.path)
            if parsed.path != "/_api/override":
                self._send_json(404, {"error": "not_found"})
                return

            ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ct != "application/json":
                self._send_json(400, {"error": "expected_json"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 8192:
                    raise ValueError("invalid length")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict) or "type" not in data:
                    raise ValueError("missing type")
            except (ValueError, TypeError):
                self._send_json(400, {"error": "invalid_json"})
                return

            status, payload = core.set_override(data.get("type"))
            self._send_json(status, payload)

    return ProxyHandler


def create_server(
    listen_host: str,
    listen_port: int,
    upstream_host: str,
    upstream_port: int,
    fm_dir: str | Path,
    log_dir: str | Path,
    timeout: float = 0.5,
    offline_backoff: float = 1.0,
    state_ttl: float = 2.0,
    cache_invalidate_after: float = 10.0,
) -> tuple[ThreadingHTTPServer, ProxyCore]:
    matcher = FMMatcher(fm_dir)
    upstream = UpstreamClient(upstream_host, upstream_port, timeout=timeout, offline_backoff=offline_backoff)
    core = ProxyCore(
        upstream=upstream,
        matcher=matcher,
        log_dir=Path(log_dir),
        state_ttl=state_ttl,
        cache_invalidate_after=cache_invalidate_after,
    )
    server = ThreadingHTTPServer((listen_host, listen_port), make_handler(core))
    server.daemon_threads = True
    return server, core


def main() -> int:
    parser = argparse.ArgumentParser(description="WTRTI Telemetry Stability Proxy")
    parser.add_argument("--listen", default="127.0.0.1:8112")
    parser.add_argument("--upstream", default="127.0.0.1:8111")
    parser.add_argument("--fm-dir", default=r"d:\wtrti2\FM")
    parser.add_argument("--log-dir", default=r"d:\WTRTI_antigravity\logs")
    parser.add_argument("--timeout", type=float, default=0.5)
    parser.add_argument("--offline-backoff", type=float, default=1.0)
    parser.add_argument("--state-ttl", type=float, default=2.0)
    parser.add_argument("--cache-invalidate-after", type=float, default=10.0)
    args = parser.parse_args()

    l_host, l_port = _parse_host_port(args.listen)
    u_host, u_port = _parse_host_port(args.upstream)

    server, core = create_server(
        listen_host=l_host,
        listen_port=l_port,
        upstream_host=u_host,
        upstream_port=u_port,
        fm_dir=args.fm_dir,
        log_dir=args.log_dir,
        timeout=args.timeout,
        offline_backoff=args.offline_backoff,
        state_ttl=args.state_ttl,
        cache_invalidate_after=args.cache_invalidate_after,
    )

    def _stop(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _stop)

    if sys.stdout is not None:
        print(f"WTRTI proxy listening on http://{l_host}:{l_port} -> http://{u_host}:{u_port} (status: http://{l_host}:{l_port}/_status)")
        sys.stdout.flush()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        core.close()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
