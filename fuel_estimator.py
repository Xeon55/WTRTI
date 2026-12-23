from __future__ import annotations

import re
import threading
from typing import Any

from fm_matcher import safe_float

_THROTTLE_RE = re.compile(r"^throttle \d+, %$")
_THRUST_RE = re.compile(r"^thrust \d+, kgs$")
_POWER_RE = re.compile(r"^power \d+, hp$")

_WEP_DRY_RATIO = 2.2
_MIN_SFC = 1e-7
_MAX_SFC = 1.0


def _seed_sfc(mode: str) -> tuple[float, float]:
    if mode == "thrust":
        return (2.5e-5, 5.5e-5)
    if mode == "power":
        return (7.5e-5, 1.05e-4)
    return (0.02, 0.05)


class FuelEstimator:
    """Physics-coupled fractional fuel estimator for jets omitting indicators.fuel.

    War Thunder sends integer ``Mfuel, kg`` in ``/state`` for newer aircraft such
    as MiG-35 while omitting fractional ``fuel`` from ``/indicators``. This class
    integrates burn rate proportional to live thrust (or power/throttle) and
    continuously calibrates dry and WEP specific fuel consumption (SFC) from
    every observed integer kilogram drop in ``Mfuel, kg``.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._reset_locked()

    def _reset_locked(self) -> None:
        self._aircraft_type: str | None = None
        self._effort_mode: str = "throttle"
        self._mfuel0: float = 0.0
        self._last_int_mfuel: float | None = None
        self._last_ts: float | None = None
        self._estimated_fuel: float | None = None
        self._burn_rate: float = 0.0
        self._regime: str = "dry"

        self._sfc_dry: float = 2.5e-5
        self._sfc_wep: float = 5.5e-5
        self._calibrated_dry: bool = False
        self._calibrated_wep: bool = False

        self._int_effort_dry: float = 0.0
        self._int_effort_wep: float = 0.0
        self._int_time_dry: float = 0.0
        self._int_time_wep: float = 0.0
        self._drop_elapsed: float = 0.0

    def _extract_metrics(self, state: dict[str, Any]) -> tuple[float, float, float, str, str]:
        mfuel = safe_float(state.get("Mfuel, kg"), -1.0)
        mfuel0 = safe_float(state.get("Mfuel0, kg"), 0.0)
        total_thrust = sum(max(0.0, safe_float(v, 0.0)) for k, v in state.items() if _THRUST_RE.match(k))
        total_power = sum(max(0.0, safe_float(v, 0.0)) for k, v in state.items() if _POWER_RE.match(k))
        max_throttle = max((safe_float(v, 0.0) for k, v in state.items() if _THROTTLE_RE.match(k)), default=0.0)

        if total_thrust > 1.0:
            effort = total_thrust
            effort_mode = "thrust"
        elif total_power > 1.0:
            effort = total_power
            effort_mode = "power"
        else:
            effort = max(max_throttle, 0.0)
            effort_mode = "throttle"

        regime = "wep" if max_throttle > 100.5 else "dry"
        return mfuel, mfuel0, effort, effort_mode, regime

    def update(self, state: dict[str, Any], now: float, aircraft_type: str | None = None) -> float | None:
        mfuel, mfuel0, effort, effort_mode, regime = self._extract_metrics(state)
        if mfuel < 0.0:
            return None

        with self._lock:
            needs_reset = (
                self._last_ts is None
                or self._last_int_mfuel is None
                or self._estimated_fuel is None
                or (aircraft_type and self._aircraft_type and aircraft_type != self._aircraft_type)
                or (mfuel0 > 0.0 and self._mfuel0 > 0.0 and abs(mfuel0 - self._mfuel0) > 50.0)
                or (mfuel - self._last_int_mfuel) > 2.0
                or (now - self._last_ts) > 5.0
                or effort_mode != self._effort_mode
            )
            if needs_reset:
                self._reset_locked()
                self._aircraft_type = aircraft_type
                self._effort_mode = effort_mode
                self._sfc_dry, self._sfc_wep = _seed_sfc(effort_mode)
                self._mfuel0 = mfuel0
                self._last_int_mfuel = mfuel
                self._estimated_fuel = mfuel
                self._last_ts = now
                self._regime = regime
                self._burn_rate = (self._sfc_wep if regime == "wep" else self._sfc_dry) * effort if effort > 0.0 else 0.0
                return self._estimated_fuel

            assert self._last_ts is not None
            assert self._last_int_mfuel is not None
            assert self._estimated_fuel is not None

            if aircraft_type and not self._aircraft_type:
                self._aircraft_type = aircraft_type
            if mfuel0 > 0.0:
                self._mfuel0 = mfuel0

            dt = max(0.0, now - self._last_ts)
            self._last_ts = now
            self._regime = regime

            if dt > 0.0:
                if regime == "wep":
                    self._int_effort_wep += effort * dt
                    self._int_time_wep += dt
                else:
                    self._int_effort_dry += effort * dt
                    self._int_time_dry += dt
                self._drop_elapsed += dt

            # Calibrate SFC whenever integer Mfuel drops by a plausible amount
            if mfuel < self._last_int_mfuel:
                delta_kg = self._last_int_mfuel - mfuel
                total_t = self._int_time_dry + self._int_time_wep
                if 0.0 < delta_kg <= 50.0 and total_t >= 0.05:
                    if (self._int_time_wep / total_t) >= 0.85 and self._int_effort_wep > 0.0:
                        measured = max(_MIN_SFC, min(_MAX_SFC, delta_kg / self._int_effort_wep))
                        if not self._calibrated_wep:
                            self._sfc_wep = measured
                            self._calibrated_wep = True
                            if not self._calibrated_dry:
                                self._sfc_dry = max(_MIN_SFC, measured / _WEP_DRY_RATIO)
                        else:
                            self._sfc_wep += 0.35 * (measured - self._sfc_wep)
                    elif (self._int_time_dry / total_t) >= 0.85 and self._int_effort_dry > 0.0:
                        measured = max(_MIN_SFC, min(_MAX_SFC, delta_kg / self._int_effort_dry))
                        if not self._calibrated_dry:
                            self._sfc_dry = measured
                            self._calibrated_dry = True
                            if not self._calibrated_wep:
                                self._sfc_wep = min(_MAX_SFC, measured * _WEP_DRY_RATIO)
                        else:
                            self._sfc_dry += 0.35 * (measured - self._sfc_dry)

                self._last_int_mfuel = mfuel
                self._int_effort_dry = 0.0
                self._int_effort_wep = 0.0
                self._int_time_dry = 0.0
                self._int_time_wep = 0.0
                self._drop_elapsed = 0.0
                self._estimated_fuel = min(self._estimated_fuel, mfuel + 0.05)
                self._estimated_fuel = max(self._estimated_fuel, max(0.0, mfuel - 0.95))
            elif mfuel > self._last_int_mfuel:
                # Minor upward tick (<= 2 kg)
                self._last_int_mfuel = mfuel

            sfc = self._sfc_wep if regime == "wep" else self._sfc_dry
            rate = sfc * effort if effort > 0.0 else 0.0
            self._burn_rate = rate

            if dt > 0.0 and rate > 0.0:
                self._estimated_fuel -= rate * dt

            low = max(0.0, self._last_int_mfuel - 0.99)
            high = self._last_int_mfuel + 0.05
            if self._estimated_fuel < low:
                self._estimated_fuel = low
            elif self._estimated_fuel > high:
                self._estimated_fuel = high

            return self._estimated_fuel

    def get_estimated_fuel(self) -> float | None:
        with self._lock:
            return self._estimated_fuel

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "estimated_fuel": round(self._estimated_fuel, 3) if self._estimated_fuel is not None else None,
                "burn_rate_kg_s": round(self._burn_rate, 3),
                "regime": self._regime,
                "effort_mode": self._effort_mode,
                "calibrated_dry": self._calibrated_dry,
                "calibrated_wep": self._calibrated_wep,
            }
