from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fm_matcher import FMMatcher
from fuel_estimator import FuelEstimator
from proxy import create_server

FM_DIR = Path(r"d:\wtrti2\FM")

SAMPLE_F15EX_STATE: dict[str, Any] = {
    "valid": True,
    "flaps, %": 25,
    "gear, %": 100,
    "throttle 1, %": 110,
    "throttle 2, %": 110,
    "RPM 1": 15125,
    "RPM 2": 15125,
    "Mfuel, kg": 6966,
    "Mfuel0, kg": 16050,
    "IAS, km/h": 1119,
    "TAS, km/h": 1581,
    "H, m": 6661,
}


class MockWT:
    def __init__(self) -> None:
        self.indicators: dict[str, Any] = {"valid": False}
        self.state: dict[str, Any] = {"valid": False}
        self.map_obj: bytes = b""
        self.indicators_delay = 0.0
        self.mission: dict[str, Any] = {"status": "running"}

        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _reply(self, status: int, ct: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/indicators":
                    if mock.indicators_delay > 0:
                        time.sleep(mock.indicators_delay)
                    self._reply(200, "application/json", json.dumps(mock.indicators).encode("utf-8"))
                elif path == "/state":
                    self._reply(200, "application/json", json.dumps(mock.state).encode("utf-8"))
                elif path == "/map_obj.json":
                    self._reply(200, "application/json", mock.map_obj)
                elif path == "/mission.json":
                    self._reply(200, "application/json", json.dumps(mock.mission).encode("utf-8"))
                else:
                    self._reply(200, "text/plain", b"ok")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class FMMatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.matcher = FMMatcher(FM_DIR)

    def test_fm_matcher_su35s_added(self) -> None:
        self.assertTrue(self.matcher.has_fm("su_35s"))
        su35 = self.matcher.get_fm("su_35s")
        assert su35 is not None
        self.assertEqual(su35.max_fuel_mass, 11500.0)
        self.assertEqual(su35.num_engines, 2)

    def test_fm_matcher_f15ex(self) -> None:
        hits = self.matcher.match_aircraft(SAMPLE_F15EX_STATE)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "f_15ex")
        self.assertEqual(hits[0]["num_engines"], 2)

    def test_fm_matcher_join_and_search(self) -> None:
        self.assertTrue(self.matcher.has_fm("f_15ex"))
        self.assertFalse(self.matcher.has_fm("nonexistent_plane_xyz"))
        hits = self.matcher.search_aircraft("f_15ex")
        self.assertTrue(any(h["name"] == "f_15ex" for h in hits))
        # FmName alias lookup: a_10a_early -> a-10a_early
        alias_hits = self.matcher.search_aircraft("a-10a_early")
        self.assertTrue(any(h["name"] == "a-10a_early" for h in alias_hits))
        empty_hits = self.matcher.search_aircraft("", limit=5)
        self.assertEqual(len(empty_hits), 5)

    def test_fm_matcher_unknown_and_engine_fallback(self) -> None:
        self.assertEqual(self.matcher.match_aircraft({"Mfuel0, kg": 0}), [])
        self.assertEqual(self.matcher.match_aircraft({"Mfuel0, kg": 999999, "throttle 1, %": 100}), [])
        # Unmatched engine count (e.g. 99) falls back to full pool and still finds f_15ex
        weird = dict(SAMPLE_F15EX_STATE)
        for i in range(1, 25):
            weird[f"throttle {i}, %"] = 100
        hits = self.matcher.match_aircraft(weird)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "f_15ex")


class ProxyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.mock = MockWT()
        self.server, self.core = create_server(
            listen_host="127.0.0.1",
            listen_port=0,
            upstream_host="127.0.0.1",
            upstream_port=self.mock.port,
            fm_dir=FM_DIR,
            log_dir=Path(self.tmp.name),
            timeout=0.25,
            offline_backoff=0.4,
            state_ttl=2.0,
            cache_invalidate_after=0.5,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.core.close()
        self.server.server_close()
        self.mock.close()
        self.tmp.cleanup()

    def _get(self, path: str, headers: dict[str, str] | None = None) -> tuple[int, str, bytes]:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2.0)
        try:
            c.request("GET", path, headers=headers or {})
            r = c.getresponse()
            return (r.status, r.getheader("Content-Type") or "", r.read())
        finally:
            c.close()

    def _post_json(self, path: str, payload: Any, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2.0)
        try:
            hdrs = {"Content-Type": "application/json"}
            if headers:
                hdrs.update(headers)
            c.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers=hdrs)
            r = c.getresponse()
            return (r.status, json.loads(r.read()))
        finally:
            c.close()

    def test_passthrough_and_session_cache(self) -> None:
        self.mock.state = dict(SAMPLE_F15EX_STATE)
        self.mock.indicators = {"valid": True, "army": "air", "type": "f_15ia", "fuel": 6900.0}
        st, _ct, body = self._get("/state")
        self.assertEqual(st, 200)
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["type"], "f_15ia")
        self.assertEqual(self.core.status_snapshot()["mode"], "PASSTHROUGH")

        # Indicators breaks, fuel/engines still match session cache -> stays f_15ia
        self.mock.indicators = {"valid": False}
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertTrue(data["valid"])
        self.assertEqual(data["type"], "f_15ia")
        self.assertEqual(self.core.status_snapshot()["active_type_source"], "session_cache")

        # Fuel shifts > 3% -> switches away from session cache
        shifted = dict(SAMPLE_F15EX_STATE)
        shifted["Mfuel0, kg"] = 9400
        self.mock.state = shifted
        self._get("/state")
        st, _ct, body = self._get("/indicators")
        data = json.loads(body)
        self.assertNotEqual(self.core.status_snapshot()["active_type_source"], "session_cache")
        self.assertEqual(data["valid"], True)

    def test_fallback_synthesis_with_compass(self) -> None:
        self.mock.indicators = {"valid": False}
        self.mock.state = dict(SAMPLE_F15EX_STATE)
        self.mock.map_obj = json.dumps([
            {"type": "aircraft", "icon": "Player", "dx": -1.0, "dy": 0.0}
        ]).encode("utf-8")

        self._get("/map_obj.json")
        self._get("/state")
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertTrue(data["valid"])
        self.assertEqual(data["army"], "air")
        self.assertEqual(data["type"], "f_15ex")
        self.assertAlmostEqual(data["flaps"], 0.25)
        self.assertAlmostEqual(data["gears"], 1.0)
        self.assertAlmostEqual(data["throttle"], 1.1)
        self.assertAlmostEqual(data["fuel"], 6966.0, delta=0.5)
        self.assertAlmostEqual(data["compass"], 270.0, delta=0.1)

    def test_empty_map_obj_omits_compass(self) -> None:
        self.mock.indicators = {"valid": False}
        self.mock.state = dict(SAMPLE_F15EX_STATE)
        self.mock.map_obj = b""
        self._get("/map_obj.json")
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertTrue(data["valid"])
        self.assertNotIn("compass", data)

    def test_hangar_mode(self) -> None:
        self.mock.indicators = {"valid": False}
        self.mock.state = {"valid": False}
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(body)["valid"])
        self.assertEqual(self.core.status_snapshot()["mode"], "HANGAR")

    def test_indicators_timeout_does_not_blind_state(self) -> None:
        self.mock.state = dict(SAMPLE_F15EX_STATE)
        self.mock.indicators = {"valid": True, "type": "f_15ex"}
        self.mock.indicators_delay = 0.4  # > client timeout 0.25
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["valid"])
        self.assertEqual(self.core.status_snapshot()["mode"], "FALLBACK_SYNTH")
        st, _ct, sbody = self._get("/state")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(sbody)["valid"])

    def test_manual_override_validation_and_clear(self) -> None:
        self.mock.indicators = {"valid": False}
        self.mock.state = dict(SAMPLE_F15EX_STATE)

        st, _ = self._post_json("/_api/override", {"type": "not_a_real_fm"})
        self.assertEqual(st, 400)

        st, _ = self._post_json("/_api/override", {"type": "su_27"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 403)

        st, payload = self._post_json("/_api/override", {"type": "su_27"})
        self.assertEqual(st, 200)
        self.assertEqual(payload["manual_override"], "su_27")

        _, _, body = self._get("/indicators")
        self.assertEqual(json.loads(body)["type"], "su_27")

        st, payload = self._post_json("/_api/override", {"type": None})
        self.assertEqual(st, 200)
        self.assertIsNone(payload["manual_override"])
        _, _, body = self._get("/indicators")
        self.assertEqual(json.loads(body)["type"], "f_15ex")

    def test_offline_upstream_and_502_passthrough(self) -> None:
        self.mock.close()
        st, ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        self.assertIn("application/json", ct)
        self.assertFalse(json.loads(body)["valid"])
        self.assertEqual(self.core.status_snapshot()["mode"], "OFFLINE")

        st, _ct, sbody = self._get("/state")
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(sbody)["valid"])

        st, ct, mbody = self._get("/mission.json")
        self.assertEqual(st, 502)
        self.assertIn("application/json", ct)
        self.assertEqual(mbody, b"{}")

        st, _ct, pbody = self._get("/hudmsg?lastEvt=0")
        self.assertEqual(st, 502)
        self.assertEqual(pbody, b"")

    def test_status_ui_and_diagnostics_jsonl(self) -> None:
        st, ct, html = self._get("/_status")
        self.assertEqual(st, 200)
        self.assertIn("text/html", ct)
        self.assertIn(b"WTRTI Telemetry Stability Proxy", html)

        self.mock.indicators = {"valid": False}
        self.mock.state = dict(SAMPLE_F15EX_STATE)
        self._get("/indicators")

        log_path = Path(self.tmp.name) / "diagnostics.jsonl"
        self.assertTrue(log_path.exists())
        lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(e["event"] == "mode_change" and e["mode"] == "FALLBACK_SYNTH" for e in lines))

    def test_passthrough_injects_fuel_when_missing(self) -> None:
        # MiG-35-like state & indicators without 'fuel'
        self.mock.state = {
            "valid": True,
            "throttle 1, %": 100,
            "throttle 2, %": 100,
            "thrust 1, kgs": 5000,
            "thrust 2, kgs": 5000,
            "Mfuel, kg": 5000,
            "Mfuel0, kg": 10835,
        }
        self.mock.indicators = {"valid": True, "army": "air", "type": "mig_35"}
        self._get("/state")
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertIn("fuel", data)
        self.assertAlmostEqual(data["fuel"], 5000.0, delta=1.0)
        self.assertTrue(self.core.status_snapshot()["fuel_injected"])

        # F-15EX-like indicators WITH native fractional 'fuel' -> passed through verbatim
        self.mock.indicators = {"valid": True, "army": "air", "type": "f_15ex", "fuel": 6971.578125}
        st, _ct, body = self._get("/indicators")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertAlmostEqual(data["fuel"], 6971.578125, places=6)
        self.assertFalse(self.core.status_snapshot()["fuel_injected"])


class FuelEstimatorTests(unittest.TestCase):
    def test_fuel_estimator_calibrates_and_reacts_to_wep(self) -> None:
        est = FuelEstimator()
        t = 100.0
        # Dry flight: true burn rate = 2.0 kg/s at 10000 kgs total thrust (SFC = 2e-4)
        dry_state = {
            "Mfuel, kg": 5000,
            "Mfuel0, kg": 10835,
            "throttle 1, %": 100,
            "throttle 2, %": 100,
            "thrust 1, kgs": 5000,
            "thrust 2, kgs": 5000,
        }
        f0 = est.update(dry_state, t, "mig_35")
        self.assertEqual(f0, 5000.0)
        # Advance 0.5 s still at integer 5000, then integer drops to 4999
        est.update(dry_state, t + 0.5, "mig_35")
        dry_drop = dict(dry_state, **{"Mfuel, kg": 4999})
        f1 = est.update(dry_drop, t + 0.5, "mig_35")
        snap_dry = est.snapshot()
        self.assertTrue(snap_dry["calibrated_dry"])
        self.assertAlmostEqual(snap_dry["burn_rate_kg_s"], 2.0, delta=0.05)
        self.assertIsNotNone(f1)
        assert f1 is not None
        self.assertGreaterEqual(f1, 4999 - 0.99)
        self.assertLessEqual(f1, 4999 + 0.05)

        # Immediately switch to WEP with double thrust -> rate jumps immediately without waiting 10s
        wep_state = dict(dry_drop, **{
            "throttle 1, %": 108,
            "throttle 2, %": 108,
            "thrust 1, kgs": 10000,
            "thrust 2, kgs": 10000,
        })
        est.update(wep_state, t + 0.6, "mig_35")
        snap_wep = est.snapshot()
        self.assertEqual(snap_wep["regime"], "wep")
        self.assertGreater(snap_wep["burn_rate_kg_s"], snap_dry["burn_rate_kg_s"] * 2.0)

    def test_fuel_estimator_resets_on_refuel(self) -> None:
        est = FuelEstimator()
        st = {
            "Mfuel, kg": 3000,
            "Mfuel0, kg": 10835,
            "throttle 1, %": 100,
            "thrust 1, kgs": 5000,
        }
        est.update(st, 10.0, "mig_35")
        est.update(dict(st, **{"Mfuel, kg": 2999}), 11.0, "mig_35")
        self.assertTrue(est.snapshot()["calibrated_dry"])
        # Refuel jump > 2 kg resets cleanly to exact new value
        f = est.update(dict(st, **{"Mfuel, kg": 8000}), 12.0, "mig_35")
        self.assertEqual(f, 8000.0)
        self.assertFalse(est.snapshot()["calibrated_dry"])


if __name__ == "__main__":
    unittest.main()
