# WTRTI Telemetry Stability Proxy & Diagnostics

## Problem Statement

War Thunder exposes a local HTTP/1.1 telemetry server on `127.0.0.1:8111`. **WTRTI** (War Thunder Real-Time Information, v2.3.4, `d:\wtrti2\WTRTI.exe`) is a closed-source overlay binary that polls this server every 50 ms (20 Hz) and reads `/indicators` to decide whether the player is in a match or in the hangar.

Live inspection of a session where `/indicators` failed during active flight confirmed that port `8111` is not blocked by Windows Firewall or another process:

- `GET http://127.0.0.1:8111/state` returned HTTP 200 with `{"valid": true, ...}` and live flight metrics (`IAS`, `TAS`, `H, m`, `M`, `AoA`, `Vy`, `Mfuel, kg` current fuel, `Mfuel0, kg` initial/max fuel, `throttle N, %`, `RPM N`).
- `GET http://127.0.0.1:8111/mission.json` returned `"status": "running"`.
- `GET http://127.0.0.1:8111/map_info.json` returned `"valid": true`.
- `GET http://127.0.0.1:8111/indicators` returned `{ "valid": false }`.
- `GET http://127.0.0.1:8111/map_obj.json` returned 0 bytes.

Because WTRTI v2.3.4 treats `"valid": false` from `/indicators` as the hangar state (`В ангаре`, "In hangar"), it remains in the hangar state for the entire match until War Thunder is restarted.

A live keep-alive probe against `127.0.0.1:8111` also established that War Thunder sends HTTP/1.1 responses without a `Connection: close` header, then immediately aborts the TCP socket after sending the first response (`WinError 10053`). Attempting HTTP keep-alive reuse against War Thunder causes a failed retry on every second request.

## Goals and Non-Goals

### Goals

- Keep WTRTI v2.3.4 displaying live flight metrics when War Thunder's `/indicators` returns `{"valid": false}` (or times out) while `/state` returns `{"valid": true, ...}`.
- Preserve the existing WTRTI v2.3.4 UI, profiles, alerts, Lua custom indicator (`d:\wtrti2\Indicators\Топливо\update.lua` — "Fuel"), and Flight Model (**FM**) database (`d:\wtrti2\FM\fm_data_db.csv`, `d:\wtrti2\FM\fm_names_db.csv`).
- Avoid futile keep-alive retries against `127.0.0.1:8111` by sending `Connection: close` explicitly and using a short host-level offline backoff (1.0 s) on connection-refused errors so closed/starting game states do not generate repeated failed socket attempts.
- Provide a local status web page (`http://127.0.0.1:8112/_status`) showing telemetry mode, auto-detected aircraft candidates, and manual aircraft override with live search.
- Record mode transitions and override changes to a bounded rotating log (`logs/diagnostics.jsonl`).
- Require only the Python 3.13 standard library.

### Non-Goals

- No reading of War Thunder process memory, DLL injection, or modification of game files.
- No replacement of the WTRTI overlay UI.
- No reconstruction of fields that War Thunder omits from every polled HTTP endpoint (such as radio altitude `RALT` on `f_15ex`).
- No modification of `WTRTI.exe` or FM CSV files.
- No support for non-aircraft vehicles (`"army": "air"` is used for aircraft fallback synthesis).

## Alternatives Considered

1. **Lua custom indicator workaround (`d:\wtrti2\Indicators\...\update.lua`)**: Rejected. WTRTI stops executing and displaying match indicators when `/indicators` reports `{"valid": false}`, so Lua scripts cannot pull WTRTI out of the hangar state.
2. **Patching `WTRTI.exe`**: Rejected. Closed-source binary; patching is fragile, violates maintainability, and risks breaking anti-tamper/system policies.
3. **Standalone custom overlay from scratch**: Rejected. Reimplementing OSD rendering, profiles, sound alerts, Lua support, and FM flutter calculations duplicates features WTRTI already provides.
4. **Local HTTP proxy (`127.0.0.1:8112 -> 127.0.0.1:8111`) — Chosen**: Isolates War Thunder's broken `/indicators` response with zero game/binary modifications, low overhead (< 5 ms proxy overhead excluding upstream RTT), and preserves all existing WTRTI configuration.

## Proposed Architecture

`proxy.py` runs locally on `127.0.0.1:8112` between WTRTI v2.3.4 and War Thunder's server on `127.0.0.1:8111`:

```text
WTRTI.exe (wt_server=127.0.0.1:8112)
        |
        v
proxy.py (127.0.0.1:8112)  --->  /_status, /_api/* (status UI & manual override)
        |                   --->  logs/diagnostics.jsonl (rotating, max 1 MB x 3)
        | (Connection: close, per-endpoint isolation, 1.0 s host offline backoff)
        v
War Thunder (127.0.0.1:8111)
```

### Operating Modes

The proxy tracks a four-state machine:

1. **`OFFLINE`**: Connection to `127.0.0.1:8111` is refused or fails at the TCP connect layer. Host-level backoff short-circuits upstream requests for 1.0 s (`offline_backoff`). Cached `/state` is cleared immediately, and both `/indicators` and `/state` return HTTP 200 `{"valid": false}`.
2. **`HANGAR`**: Upstream responds, and both `/indicators` and `/state` report `"valid": false`. Both pass through unchanged.
3. **`PASSTHROUGH`**: Upstream `/indicators` returns HTTP 200 with `"valid": true`. The payload is forwarded verbatim; `last_valid_type`, `last_valid_mfuel0`, and `last_valid_engines` are cached.
4. **`FALLBACK_SYNTH`**: Upstream `/indicators` returns `"valid": false` or times out on read while valid `/state` (`"valid": true`) is available. Read timeouts on `/indicators` do **not** trigger host-level `offline_backoff` and do **not** block `/state`. The proxy synthesizes a valid `/indicators` JSON payload from `/state`, the FM aircraft matcher, and any passively captured `/map_obj.json` Player entry.

### Aircraft Type Resolution

To look up wing, flap, and gear flutter limits from `fm_data_db.csv`, WTRTI requires `indicators.type` to match an FM name. In `FALLBACK_SYNTH` mode, `type` is selected in strict priority order:

1. **Manual Override**: Validated FM name set via `POST /_api/override`.
2. **Session Cache**: `last_valid_type` cached during `PASSTHROUGH` when `last_valid_mfuel0 > 0`, current `Mfuel0, kg > 0`, engine count matches `last_valid_engines`, and `abs(mfuel0 - last_valid_mfuel0) / last_valid_mfuel0 <= 0.03`. Cleared after remaining in `HANGAR` or `OFFLINE` for more than 10.0 s.
3. **FM CSV Heuristic**: Best eligible match from `fm_data_db.csv` based on `Mfuel0, kg`, engine count, and `RPM 1`. Observed live values differ from CSV values by up to ~3% or 150 kg (for example, `f_15ex`: CSV `MaxFuelMass=16080`, live `Mfuel0, kg: 16050` — 0.19% diff).
4. **Fallback Placeholder**: `"unknown_air"` when no candidate meets eligibility or `Mfuel0 <= 0`.

### Performance Targets

- Proxy CPU overhead: < 5 ms p99 per request excluding upstream RTT (pure in-memory operations; no external subprocess calls on the request path).
- Upstream timeout: 0.5 s per request.

### Risks and Mitigations

- **Permanent `WTRTI.cfg` pointing to `127.0.0.1:8112`**: Launching `WTRTI.exe` directly without `start_wtrti.bat` (or `proxy.py`) leaves WTRTI unable to reach telemetry. Mitigation: keep a one-time backup at `d:\wtrti2\Profiles\WTRTI.cfg.bak` and launch via `start_wtrti.bat`. Restoring the backup reverts to direct `127.0.0.1:8111`.
- **Unauthenticated local control plane (`/_status`, `/_api/override`)**: Cross-origin requests from a browser tab could alter the manual override or read status via DNS rebinding. Mitigation: reject requests whose `Host` header is not `127.0.0.1:<port>` or `localhost:<port>`, and on `POST /_api/override` reject non-JSON `Content-Type` or foreign `Origin` headers (HTTP 403).
- **Unbounded log growth**: Continuous flapping could fill disk. Mitigation: `logging.handlers.RotatingFileHandler` capped at 1 MiB with 2 backups (`diagnostics.jsonl`, `.1`, `.2`).
- **Missing fields in fallback mode**: When `/map_obj.json` is empty (0 bytes) or malformed, `compass` is omitted. `radio_altitude` (`RALT`) is absent from `/state` and omitted. External drop tanks can shift `Mfuel0, kg` outside tolerance; mitigated via manual override in `/_status`.
- **Unknown aircraft placeholder (`"unknown_air"`)**: Does not exist in `fm_data_db.csv`, so WTRTI leaves flutter limit indicators unavailable until a real aircraft type is resolved or manually selected.
- **`TIME_WAIT` sockets**: Because War Thunder aborts HTTP/1.1 sockets after one response, `Connection: close` is required on `127.0.0.1:8111`; this does not eliminate `TIME_WAIT` sockets on the host, only eliminates futile retry failures and stalls.

## Detailed Implementation Plan

### Target Scope and File Boundary

- `d:\WTRTI_antigravity\fm_matcher.py` — **Create**
- `d:\WTRTI_antigravity\proxy.py` — **Create**
- `d:\WTRTI_antigravity\start_wtrti.bat` — **Create**
- `d:\WTRTI_antigravity\tests\test_proxy.py` — **Create**
- `d:\WTRTI_antigravity\logs\diagnostics.jsonl` — **Runtime output (created automatically)**
- `d:\WTRTI_antigravity\logs\proxy.pid` — **Runtime output (created/deleted by `start_wtrti.bat`)**
- `d:\wtrti2\Profiles\WTRTI.cfg.bak` — **Create** (one-time copy if absent)
- `d:\wtrti2\Profiles\WTRTI.cfg` — **Modify** (line 29: `wt_server=127.0.0.1:8111` -> `wt_server=127.0.0.1:8112`)

### Phasing and Checkpoints

1. **Phase 1 — Core modules (`fm_matcher.py`, `proxy.py`)**: Implement FM database loader/matcher, upstream HTTP client, proxy routing, `/_status` dashboard, and rotating JSONL logger.
2. **Phase 2 — Tests (`tests/test_proxy.py`)**: Run `python -m unittest discover -s d:\WTRTI_antigravity\tests -v`; checkpoint: all tests pass with exit code 0.
3. **Phase 3 — Launcher & Config (`start_wtrti.bat`, `WTRTI.cfg`)**: Create launcher, back up and update `WTRTI.cfg`, smoke-test `proxy.py` on `127.0.0.1:8112` against live `127.0.0.1:8111`, then shut down the test instance cleanly.

### 1. `fm_matcher.py`

Class `FMMatcher(fm_dir: str | Path)`:

- Reads `fm_data_db.csv` (`Name;...;MaxFuelMass;...;NumEngines;RPM;...`) and `fm_names_db.csv` (`Name;FmName;Type;English`) using `csv.DictReader` with `encoding="utf-8-sig"` and `delimiter=";"`.
- **Join key**: Joins `fm_data_db.csv.Name` to `fm_names_db.csv.FmName`.
- **Collision tie-breaker**: When multiple `fm_names_db.csv` rows share the same `FmName`, prefers the row where `Name == FmName`; otherwise keeps the first row encountered. If an FM entry has no row in `fm_names_db.csv`, `english` falls back to `name` and `type` defaults to `""`.
- **Search corpus**: Builds `search_entries` from all `fm_names_db.csv` rows whose `FmName` exists in `fm_data_db.csv` (deduplicated by `(fm_name, english)`), so aliases like `Baz` or `CF-188A` resolve to their canonical `fm_name` for override.
- **Data structure (`AircraftFM`)**: `name`, `english`, `type` (`Type` column), `max_fuel_mass`, `num_engines`, `rpm_min`, `rpm_max`.
- **Methods**:
  - `has_fm(name: str) -> bool`: Returns `True` if `name` is a known `fm_data_db.csv` `Name`.
  - `extract_state_signature(state: dict) -> dict`: Safely coerces `mfuel0` (`Mfuel0, kg`), `num_engines` (count of keys matching `^throttle \d+, %$`), and `rpm` (`RPM 1`).
  - `match_aircraft(state: dict, limit: int = 10) -> list[dict]`:
    - Returns `[]` if `mfuel0 <= 0`.
    - Filters to `num_engines == sig["num_engines"]` when `sig["num_engines"] > 0` (falls back to all aircraft if zero candidates match that engine count).
    - **Strict eligibility**: Keeps only candidates with `max_fuel_mass > 0` and (`fuel_rel_diff <= 0.03` or `fuel_abs_diff <= 150.0`). Non-eligible candidates are discarded so `[]` triggers `"unknown_air"`.
    - `rpm_penalty`: `0.0` if `rpm <= 0` or `rpm_min <= rpm <= rpm_max * 1.05`; else `0.01 + min(abs(rpm - rpm_max) / max(rpm_max, 1.0), 0.25)`.
    - `score = fuel_rel_diff + rpm_penalty`. Sorts by `(score, fuel_abs_diff, name)` and returns top `limit` dicts (`name`, `english`, `type`, `max_fuel_mass`, `num_engines`, `rpm_min`, `rpm_max`, `fuel_abs_diff`, `fuel_rel_diff`, `score`).
  - `search_aircraft(query: str, limit: int = 30) -> list[dict]`:
    - Empty/whitespace `query` returns the first `limit` canonical aircraft sorted by `name`.
    - Non-empty `query` matches case-insensitive substring against `fm_name`, `alias_name`, and `english`, returning dicts (`name` = canonical `fm_name`, `english`, `type`, `max_fuel_mass`, `num_engines`).

### 2. `proxy.py`

Pure Python 3.13 stdlib (`http.server.ThreadingHTTPServer`, `http.client`, `threading`, `logging`, `logging.handlers`, `json`, `time`, `math`, `argparse`, `pathlib`, `urllib.parse`).

#### CLI Options

- `--listen` (`127.0.0.1:8112`)
- `--upstream` (`127.0.0.1:8111`)
- `--fm-dir` (`d:\wtrti2\FM`)
- `--log-dir` (`d:\WTRTI_antigravity\logs`)
- `--timeout` (`0.5` s)
- `--offline-backoff` (`1.0` s)
- `--state-ttl` (`2.0` s)
- `--cache-invalidate-after` (`10.0` s)

#### `UpstreamClient`

- Sends a fresh `http.client.HTTPConnection` with `Connection: close` per request (no cross-endpoint lock; no failed keep-alive retry because War Thunder aborts HTTP/1.1 sockets after the first response).
- **Single return signature**: `get(path: str) -> tuple[int | None, str, bytes, str | None]` returning `(status_code, content_type, body, error)`.
- Tracks `offline_until: float` under a tiny lock:
  - While `time.monotonic() < offline_until`, immediately returns `(None, "application/json", b"", "offline_backoff")`.
  - `ConnectionRefusedError` / `ConnectionResetError` / `OSError` during connect sets `offline_until = time.monotonic() + offline_backoff` and returns `(None, "application/json", b"", str(exc))`.
  - `TimeoutError` / `socket.timeout` / `http.client.HTTPException` on read returns `(None, "application/json", b"", f"read_error:{type(exc).__name__}")` **without** setting host-wide `offline_until`, so `/indicators` timeouts never blind `/state`.

#### `ProxyState` (guarded by `threading.Lock`)

- `mode`: `"OFFLINE" | "HANGAR" | "PASSTHROUGH" | "FALLBACK_SYNTH"`
- `started_at_monotonic`, `started_at_iso`
- `last_state: dict | None`, `last_state_ts: float`
- `last_valid_type: str | None`, `last_valid_mfuel0: float | None`, `last_valid_engines: int`
- `inactive_since_ts: float | None` (tracks time continuously in `HANGAR` or `OFFLINE` to clear `last_valid_type` after `cache_invalidate_after`)
- `manual_override: str | None`
- `active_type: str | None`, `active_type_source: str | None` (`"override" | "session_cache" | "fm_match" | "unknown_air" | "upstream"`)
- `last_candidates: list[dict]`
- `last_compass: float | None`, `last_compass_ts: float`
- `request_count`, `synth_count`, `upstream_errors`
- `recent_events: deque(maxlen=50)`

#### Request Routing & Query Strings

- **Host validation**: Requests whose `Host` header (stripped of port) is not in `{"127.0.0.1", "localhost"}` return HTTP `403`.
- **Safe float helper**: `_safe_float(val, default=0.0)` handles missing keys, `None`, and non-numeric strings.
- **Query strings**: Forwarded verbatim to upstream (`self.path`).
- **`GET /state`**:
  - Calls `upstream.get(self.path)`.
  - If unreachable (`offline_backoff` or connect error): clears `last_state = None`, transitions to `OFFLINE`, returns HTTP `200` `application/json` `{"valid": false}`.
  - If HTTP `200` JSON with `"valid": true`: stores `last_state`, `last_state_ts = time.monotonic()`.
  - Returns upstream body verbatim (or HTTP `200` `{"valid": false}` on read error).
- **`GET /map_obj.json`**:
  - Calls `upstream.get(self.path)`.
  - On HTTP `200`: passively parses JSON array; finds first dict with `obj.get("icon") == "Player"` and numeric `dx`, `dy` where `not (dx == 0 and dy == 0)`. Computes `compass = (math.degrees(math.atan2(dx, -dy)) % 360.0)` and stores `last_compass` + `last_compass_ts`. On empty (0-byte), malformed JSON, error, or missing Player entry, sets `last_compass = None`.
  - Returns upstream body verbatim, or HTTP `502` `application/json` `{}` when unreachable.
- **`GET /indicators`**:
  - Calls `upstream.get(self.path)`.
  - If HTTP `200` JSON with `"valid": true`:
    - Sets mode to `PASSTHROUGH`, clears `inactive_since_ts = None`.
    - Updates `last_valid_type = data.get("type")`, `active_type = last_valid_type`, `active_type_source = "upstream"`, and if `last_state` is fresh updates `last_valid_mfuel0` and `last_valid_engines`.
    - Forwards upstream body verbatim.
  - Else (upstream returned `{"valid": false}` or timed out):
    - If `error` indicates host offline (`offline_backoff` or connect error): clears `last_state = None`, sets mode to `OFFLINE`, returns HTTP `200` `application/json` `{"valid": false}`.
    - Uses cached `last_state` if `last_state is not None` and age `<= state_ttl`; otherwise calls `upstream.get("/state")` once.
    - If valid `/state` (`"valid": true`) is available:
      - Sets mode to `FALLBACK_SYNTH`, clears `inactive_since_ts = None`, increments `synth_count`.
      - Always computes `candidates = fm_matcher.match_aircraft(state)` to update `last_candidates`.
      - Selects `active_type` & `active_type_source`: `manual_override` -> `session_cache` (requires `last_valid_mfuel0 > 0`, `mfuel0 > 0`, matching `num_engines`, `abs(mfuel0 - last_valid_mfuel0) / last_valid_mfuel0 <= 0.03`) -> `candidates[0]["name"]` -> `"unknown_air"`.
      - Builds synthesized JSON:
        - `"valid": True`, `"army": "air"`, `"type": active_type`
        - `"fuel": _safe_float(state.get("Mfuel, kg"))`
        - `"flaps": _safe_float(state.get("flaps, %")) / 100.0`
        - `"gears": _safe_float(state.get("gear, %")) / 100.0`
        - `"throttle": _safe_float(state.get("throttle 1, %")) / 100.0`
        - `"compass": last_compass` (only if `last_compass is not None` and age `<= 2.0`)
      - Returns HTTP `200` `application/json`.
    - Otherwise: sets mode to `HANGAR` (updates `inactive_since_ts`, clears `last_valid_type` if elapsed `> cache_invalidate_after`), returns HTTP `200` `application/json` `{"valid": false}`.
- **Other pass-through paths** (non-`/_`):
  - Forwarded verbatim via `upstream.get(self.path)`.
  - On upstream error: HTTP `502` with `application/json` body `{}` if `urlparse(self.path).path.endswith(".json")`, else `text/plain` empty body `b""`.
- **Control and Diagnostics Endpoints**:
  - `GET /_status`: Single-file HTML dashboard polling `/_api/status` every 2 s. Shows mode badge, active aircraft + source, manual override search box (`/_api/aircraft?q=...`), top FM candidates with click-to-override buttons, counters, and recent events.
  - `GET /_api/status`: JSON schema:
    ```json
    {
      "service": "wtrti_proxy",
      "mode": "FALLBACK_SYNTH",
      "upstream": "127.0.0.1:8111",
      "uptime_s": 12.3,
      "active_type": "f_15ex",
      "active_type_source": "fm_match",
      "manual_override": null,
      "last_valid_type": null,
      "last_compass": 265.1,
      "request_count": 40,
      "synth_count": 20,
      "upstream_errors": 0,
      "candidates": [],
      "events": []
    }
    ```
    (`events` contains the last 20 entries from `recent_events`.)
  - `GET /_api/aircraft?q=<text>`: Returns JSON list from `fm_matcher.search_aircraft(q, limit=30)`.
  - `POST /_api/override`: Rejects foreign `Origin` header (HTTP `403`) and non-JSON content (HTTP `400`). Parses `{"type": "<fm_name>" | "" | null}`. Empty/`null` clears `manual_override`. Non-empty string must satisfy `fm_matcher.has_fm(name)`, else HTTP `400` `{"error": "unknown_fm_name"}`. Returns HTTP `200` with updated `/_api/status` payload.
  - Unknown `/_*` paths: HTTP `404` `{"error": "not_found"}`.

#### Diagnostics Logging (`logs/diagnostics.jsonl`)

- Uses `logging.handlers.RotatingFileHandler(log_dir / "diagnostics.jsonl", maxBytes=1_048_576, backupCount=2, encoding="utf-8")`.
- Each line is a JSON object: `{"ts": "<ISO-8601 UTC>", "event": "mode_change" | "override" | "startup" | "shutdown", "mode": "...", "prev_mode": "...", "detail": "..."}`.

### 3. `start_wtrti.bat`

- Sets working directory to `d:\WTRTI_antigravity`.
- Uses `powershell` `Start-Process` with `-FilePath python -ArgumentList "d:\WTRTI_antigravity\proxy.py" -WindowStyle Minimized -PassThru` and writes its PID to `logs\proxy.pid`.
- Polls `http://127.0.0.1:8112/_api/status` via PowerShell `Invoke-WebRequest` every 250 ms for up to 5 s, checking `"service":"wtrti_proxy"`. If readiness fails, prints an error, kills the started PID, and exits non-zero.
- Starts `d:\wtrti2\WTRTI.exe` with working directory `d:\wtrti2` (`start "" /wait /d "d:\wtrti2" "d:\wtrti2\WTRTI.exe"`).
- After `WTRTI.exe` exits, reads `logs\proxy.pid`, runs `taskkill /PID <pid> /T /F >nul 2>&1`, and deletes `logs\proxy.pid`.

### 4. `tests/test_proxy.py`

Standard `unittest` suite using an in-process mock War Thunder `ThreadingHTTPServer` bound to `127.0.0.1:0` and `proxy.py` bound to `127.0.0.1:0`:
1. `test_fm_matcher_f15ex` (`Mfuel0=16050`, 2 engines, `RPM 1=15125` matches `f_15ex`).
2. `test_fm_matcher_join_and_search` (verifies `FmName` alias search and `has_fm`).
3. `test_fm_matcher_unknown_and_engine_fallback` (`Mfuel0=0` returns `[]`; unmatched engine count falls back gracefully).
4. `test_passthrough_and_session_cache` (healthy `/indicators` passes verbatim; subsequent broken `/indicators` uses `session_cache` when fuel/engines match, and falls back to `fm_matcher` when fuel differs > 3%).
5. `test_fallback_synthesis_with_compass` (synthesizes `valid: true`, `army: "air"`, `type`, scaled `flaps`/`gears`/`throttle`, `fuel`, `compass` from `icon == "Player"`).
6. `test_empty_map_obj_omits_compass` (0-byte `/map_obj.json` clears `last_compass` and omits `compass` without failing `/indicators`).
7. `test_hangar_mode` (both `/indicators` and `/state` invalid -> `HANGAR`).
8. `test_indicators_timeout_does_not_blind_state` (slow `/indicators` triggers read timeout without setting host `offline_backoff` so `/state` stays valid).
9. `test_manual_override_validation_and_clear` (rejects unknown FM with 400, accepts valid FM, rejects foreign `Origin` with 403, clears with `null`).
10. `test_offline_upstream_and_502_passthrough` (`/indicators` and `/state` return HTTP 200 `{"valid": false}`, `.json` pass-through returns 502 `{}`, non-JSON returns 502 `b""`).
11. `test_status_ui_and_diagnostics_jsonl` (`/_status` returns HTML 200; `diagnostics.jsonl` contains valid JSONL transition records).
