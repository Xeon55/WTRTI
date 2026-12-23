from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_THROTTLE_KEY_RE = re.compile(r"^throttle \d+, %$")


def safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_rpm_range(raw: str | None) -> tuple[float, float]:
    if not raw:
        return 0.0, 0.0
    values: list[float] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            v = float(part)
            if v > 0:
                values.append(v)
        except ValueError:
            continue
    if not values:
        return 0.0, 0.0
    return min(values), max(values)


@dataclass(frozen=True)
class AircraftFM:
    name: str
    english: str
    type: str
    max_fuel_mass: float
    num_engines: int
    rpm_min: float
    rpm_max: float


@dataclass(frozen=True)
class _SearchEntry:
    fm_name: str
    alias_name: str
    english: str
    type: str
    max_fuel_mass: float
    num_engines: int


class FMMatcher:
    """Loads War Thunder FM CSV tables and matches /state signatures to FM names."""

    def __init__(self, fm_dir: str | Path) -> None:
        self.fm_dir = Path(fm_dir)
        self._by_name: dict[str, AircraftFM] = {}
        self._records: list[AircraftFM] = []
        self._search_entries: list[_SearchEntry] = []
        self._load()

    def _load(self) -> None:
        data_path = self.fm_dir / "fm_data_db.csv"
        names_path = self.fm_dir / "fm_names_db.csv"

        names_by_fm: dict[str, tuple[str, str, str]] = {}
        raw_name_rows: list[tuple[str, str, str, str]] = []
        if names_path.exists():
            with names_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f, delimiter=";")
                for row in reader:
                    alias = (row.get("Name") or "").strip()
                    fm_name = (row.get("FmName") or "").strip()
                    a_type = (row.get("Type") or "").strip()
                    english = (row.get("English") or "").strip()
                    if not fm_name:
                        continue
                    raw_name_rows.append((alias, fm_name, a_type, english))
                    existing = names_by_fm.get(fm_name)
                    if existing is None:
                        names_by_fm[fm_name] = (alias, a_type, english or fm_name)
                    elif alias == fm_name and existing[0] != fm_name:
                        names_by_fm[fm_name] = (alias, a_type, english or fm_name)

        if data_path.exists():
            with data_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f, delimiter=";")
                for row in reader:
                    name = (row.get("Name") or "").strip()
                    if not name:
                        continue
                    info = names_by_fm.get(name)
                    english = info[2] if info else name
                    a_type = info[1] if info else ""
                    max_fuel = safe_float(row.get("MaxFuelMass"), 0.0)
                    num_engines = int(round(safe_float(row.get("NumEngines"), 0.0)))
                    rpm_min, rpm_max = _parse_rpm_range(row.get("RPM"))
                    rec = AircraftFM(
                        name=name,
                        english=english,
                        type=a_type,
                        max_fuel_mass=max_fuel,
                        num_engines=num_engines,
                        rpm_min=rpm_min,
                        rpm_max=rpm_max,
                    )
                    self._by_name[name] = rec
                    self._records.append(rec)

        seen_search: set[tuple[str, str]] = set()
        for alias, fm_name, a_type, english in raw_name_rows:
            rec = self._by_name.get(fm_name)
            if rec is None:
                continue
            disp = english or rec.english
            key = (fm_name, disp)
            if key in seen_search:
                continue
            seen_search.add(key)
            self._search_entries.append(
                _SearchEntry(
                    fm_name=fm_name,
                    alias_name=alias,
                    english=disp,
                    type=a_type or rec.type,
                    max_fuel_mass=rec.max_fuel_mass,
                    num_engines=rec.num_engines,
                )
            )
        # Ensure FM records with no entry in fm_names_db.csv are still searchable
        known_search_fms = {e.fm_name for e in self._search_entries}
        for rec in self._records:
            if rec.name not in known_search_fms:
                self._search_entries.append(
                    _SearchEntry(
                        fm_name=rec.name,
                        alias_name=rec.name,
                        english=rec.english,
                        type=rec.type,
                        max_fuel_mass=rec.max_fuel_mass,
                        num_engines=rec.num_engines,
                    )
                )

    def has_fm(self, name: str) -> bool:
        return name in self._by_name

    def get_fm(self, name: str) -> AircraftFM | None:
        return self._by_name.get(name)

    @property
    def count(self) -> int:
        return len(self._records)

    @staticmethod
    def extract_state_signature(state: dict[str, Any]) -> dict[str, float | int]:
        mfuel0 = safe_float(state.get("Mfuel0, kg"), 0.0)
        num_engines = sum(1 for k in state if _THROTTLE_KEY_RE.match(k))
        rpm = safe_float(state.get("RPM 1"), 0.0)
        return {"mfuel0": mfuel0, "num_engines": num_engines, "rpm": rpm}

    def match_aircraft(self, state: dict[str, Any], limit: int = 10) -> list[dict[str, Any]]:
        sig = self.extract_state_signature(state)
        mfuel0 = float(sig["mfuel0"])
        num_engines = int(sig["num_engines"])
        rpm = float(sig["rpm"])
        if mfuel0 <= 0:
            return []

        if num_engines > 0:
            pool = [r for r in self._records if r.num_engines == num_engines]
            if not pool:
                pool = self._records
        else:
            pool = self._records

        ranked: list[tuple[float, float, str, dict[str, Any]]] = []
        for rec in pool:
            if rec.max_fuel_mass <= 0:
                continue
            fuel_abs_diff = abs(mfuel0 - rec.max_fuel_mass)
            fuel_rel_diff = fuel_abs_diff / max(rec.max_fuel_mass, 1.0)
            if not (fuel_rel_diff <= 0.03 or fuel_abs_diff <= 150.0):
                continue

            if rpm <= 0 or rec.rpm_max <= 0:
                rpm_penalty = 0.0
            elif rec.rpm_min <= rpm <= rec.rpm_max * 1.05:
                rpm_penalty = 0.0
            else:
                rpm_penalty = 0.01 + min(
                    abs(rpm - rec.rpm_max) / max(rec.rpm_max, 1.0),
                    0.25,
                )

            score = fuel_rel_diff + rpm_penalty
            item = {
                "name": rec.name,
                "english": rec.english,
                "type": rec.type,
                "max_fuel_mass": rec.max_fuel_mass,
                "num_engines": rec.num_engines,
                "rpm_min": rec.rpm_min,
                "rpm_max": rec.rpm_max,
                "fuel_abs_diff": round(fuel_abs_diff, 1),
                "fuel_rel_diff": round(fuel_rel_diff, 5),
                "score": round(score, 5),
            }
            ranked.append((score, fuel_abs_diff, rec.name, item))

        ranked.sort(key=lambda t: (t[0], t[1], t[2]))
        return [t[3] for t in ranked[:limit]]

    def search_aircraft(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        q = (query or "").strip().lower()
        if not q:
            ordered = sorted(self._records, key=lambda r: r.name)[:limit]
            return [
                {
                    "name": r.name,
                    "english": r.english,
                    "type": r.type,
                    "max_fuel_mass": r.max_fuel_mass,
                    "num_engines": r.num_engines,
                }
                for r in ordered
            ]

        hits: list[dict[str, Any]] = []
        for entry in self._search_entries:
            if (
                q in entry.fm_name.lower()
                or q in entry.alias_name.lower()
                or q in entry.english.lower()
            ):
                hits.append(
                    {
                        "name": entry.fm_name,
                        "english": entry.english,
                        "type": entry.type,
                        "max_fuel_mass": entry.max_fuel_mass,
                        "num_engines": entry.num_engines,
                    }
                )
                if len(hits) >= limit:
                    break
        return hits
