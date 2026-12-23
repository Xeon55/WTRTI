from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import re
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO = "gszabi99/War-Thunder-Datamine"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/master"
FM_TREE_API = f"https://api.github.com/repos/{REPO}/git/trees"
FM_RAW_BASE = f"{RAW_BASE}/aces.vromfs.bin_u/gamedata/flightmodels/fm"
UNITS_CSV_URL = f"{RAW_BASE}/lang.vromfs.bin_u/lang/units.csv"


def _default_fm_dir() -> str:
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve().parent / "FM")
    candidate = Path(__file__).resolve().parent.parent / "FM"
    if candidate.is_dir():
        return str(candidate)
    return r"d:\wtrti2\FM"


def _list_remote_fm_names() -> list[str]:
    """Walk Git Trees API to avoid the 1,000-item /contents/ truncation limit."""
    sha = "master"
    for part in ("aces.vromfs.bin_u", "gamedata", "flightmodels", "fm"):
        tree = _fetch_json(f"{FM_TREE_API}/{sha}", timeout=25.0)
        entries = tree.get("tree", [])
        match = next((e["sha"] for e in entries if e.get("path") == part), None)
        if not match:
            raise RuntimeError(f"Path segment not found in datamine tree: {part}")
        sha = match
    fm_tree = _fetch_json(f"{FM_TREE_API}/{sha}", timeout=25.0)
    return [
        e["path"][:-5]
        for e in fm_tree.get("tree", [])
        if str(e.get("path", "")).endswith(".blkx")
    ]

CSV_COLUMNS = [
    "Name", "Length", "WingSpan", "WingArea", "EmptyMass", "MaxFuelMass",
    "CritAirSpd", "CritAirSpdMach", "CritGearSpd", "CombatFlaps", "TakeoffFlaps",
    "CritFlapsSpd", "CritWingOverload", "NumEngines", "RPM", "MaxNitro",
    "NitroConsum", "CritAoA",
]

_ENGINE_KEY_RE = re.compile(r"^Engine\d+$")
_SWEEP_KEY_RE = re.compile(r"^WingPlaneSweep(\d+)$")
_FLAPS_DESTR_RE = re.compile(r"^FlapsDestructionIndSpeedP(\d+)$")


def _fmt_num(val: float) -> str:
    if abs(val) >= 1e5:
        return f"{val:g}"
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{round(val, 4):g}"


def _fetch_json(url: str, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "wtrti-fm-updater/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_text(url: str, timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "wtrti-fm-updater/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _wing_area(wp: dict[str, Any]) -> float:
    areas = wp.get("Areas")
    if not isinstance(areas, dict):
        return 0.0
    total = 0.0
    for k in ("LeftIn", "LeftMid", "LeftOut", "RightIn", "RightMid", "RightOut"):
        v = areas.get(k)
        if isinstance(v, (int, float)):
            total += float(v)
    return total


def _extract_wing_planes(aero: dict[str, Any]) -> list[tuple[float | None, dict[str, Any]]]:
    sweep_keys = sorted(
        ((int(m.group(1)), k) for k in aero if (m := _SWEEP_KEY_RE.match(k))),
        key=lambda t: t[0],
    )
    if sweep_keys:
        out: list[tuple[float | None, dict[str, Any]]] = []
        n = len(sweep_keys)
        for idx, (_num, key) in enumerate(sweep_keys):
            wp = aero.get(key)
            if isinstance(wp, dict):
                frac = idx / (n - 1) if n > 1 else 0.0
                out.append((frac, wp))
        if out:
            return out
    wp = aero.get("WingPlane")
    if isinstance(wp, dict):
        return [(None, wp)]
    return []


def _format_sweep_scalar(planes: list[tuple[float | None, dict[str, Any]]], getter) -> str:
    if len(planes) == 1 and planes[0][0] is None:
        return _fmt_num(float(getter(planes[0][1])))
    parts: list[str] = []
    for frac, wp in planes:
        parts.append(_fmt_num(frac or 0.0))
        parts.append(_fmt_num(float(getter(wp))))
    return ",".join(parts)


def _extract_row(name: str, data: dict[str, Any]) -> dict[str, str] | None:
    if not isinstance(data, dict):
        return None
    mass = data.get("Mass") if isinstance(data.get("Mass"), dict) else {}
    aero = data.get("Aerodynamics") if isinstance(data.get("Aerodynamics"), dict) else {}
    empty_mass = float(mass.get("EmptyMass") or 0.0)
    planes = _extract_wing_planes(aero)
    if empty_mass <= 0.0 or not planes:
        return None

    def get_vne(wp: dict[str, Any]) -> float:
        st = wp.get("Strength") if isinstance(wp.get("Strength"), dict) else {}
        return float(st.get("VNE") or 0.0)

    def get_mne(wp: dict[str, Any]) -> float:
        st = wp.get("Strength") if isinstance(wp.get("Strength"), dict) else {}
        return float(st.get("MNE") or 0.0)

    if max(get_vne(wp) for _, wp in planes) <= 0.0:
        return None

    length = float(data.get("Length") or 0.0)
    wing_span = _format_sweep_scalar(planes, lambda wp: float(wp.get("Span") or 0.0))
    wing_area = _format_sweep_scalar(planes, _wing_area)
    max_fuel = float(mass.get("MaxFuelMass0") or 0.0)
    crit_air_spd = _format_sweep_scalar(planes, get_vne)
    crit_air_mach = _format_sweep_scalar(planes, get_mne)

    gear_spd = float(mass.get("GearDestructionIndSpeed") or 0.0)
    if gear_spd < 0.0:
        gear_spd = 0.0

    flaps_axis = aero.get("FlapsAxis") if isinstance(aero.get("FlapsAxis"), dict) else {}
    combat = flaps_axis.get("Combat") if isinstance(flaps_axis.get("Combat"), dict) else {}
    takeoff = flaps_axis.get("Takeoff") if isinstance(flaps_axis.get("Takeoff"), dict) else {}
    combat_flaps = float(combat.get("Flaps") or 0.0) * 100.0 if combat.get("Presents") else 0.0
    takeoff_flaps = float(takeoff.get("Flaps") or 0.0) * 100.0 if takeoff.get("Presents") else 0.0

    flaps_destr_keys = sorted(
        ((int(m.group(1)), k) for k in mass if (m := _FLAPS_DESTR_RE.match(k))),
        key=lambda t: t[0],
    )
    flaps_pairs: list[str] = []
    for _idx, key in flaps_destr_keys:
        val = mass.get(key)
        if isinstance(val, list) and len(val) >= 2:
            flaps_pairs.append(_fmt_num(float(val[0])))
            flaps_pairs.append(_fmt_num(float(val[1])))
    crit_flaps_spd = ",".join(flaps_pairs) if flaps_pairs else "0"

    if len(planes) == 1 and planes[0][0] is None:
        st = planes[0][1].get("Strength") if isinstance(planes[0][1].get("Strength"), dict) else {}
        ov = st.get("CritOverload")
        if isinstance(ov, list) and len(ov) >= 2:
            crit_overload = f"{_fmt_num(float(ov[0]))},{_fmt_num(float(ov[1]))}"
        else:
            crit_overload = "0,0"
    else:
        ov_parts: list[str] = []
        for frac, wp in planes:
            st = wp.get("Strength") if isinstance(wp.get("Strength"), dict) else {}
            ov = st.get("CritOverload")
            ov_parts.append(_fmt_num(frac or 0.0))
            if isinstance(ov, list) and len(ov) >= 2:
                ov_parts.append(_fmt_num(float(ov[0])))
                ov_parts.append(_fmt_num(float(ov[1])))
            else:
                ov_parts.extend(["0", "0"])
        crit_overload = ",".join(ov_parts)

    num_engines = sum(1 for k in data if _ENGINE_KEY_RE.match(k))
    et0 = data.get("EngineType0") if isinstance(data.get("EngineType0"), dict) else {}
    et0_main = et0.get("Main") if isinstance(et0.get("Main"), dict) else {}
    rpm_vals = [
        _fmt_num(float(et0_main.get("RPMMin") or 0.0)),
        _fmt_num(float(et0_main.get("RPMMax") or 0.0)),
        _fmt_num(float(et0_main.get("RPMMaxAllowed") or 0.0)),
    ]
    rpm_str = ",".join(rpm_vals)

    max_nitro = float(mass.get("MaxNitro") or 0.0)
    nitro_consum = float(mass.get("NitroConsumption") or 0.0)

    def _aoa_pair(polar: Any) -> tuple[float, float]:
        if not isinstance(polar, dict):
            return (0.0, 0.0)
        return (float(polar.get("alphaCritHigh") or 0.0), float(polar.get("alphaCritLow") or 0.0))

    if len(planes) == 1 and planes[0][0] is None:
        wp = planes[0][1]
        p0_hi, p0_lo = _aoa_pair(wp.get("FlapsPolar0"))
        p1_hi, p1_lo = _aoa_pair(wp.get("FlapsPolar1"))
        crit_aoa = ",".join(_fmt_num(x) for x in (p0_hi, p0_lo, p1_hi, p1_lo))
    else:
        aoa_parts: list[str] = []
        for frac, wp in planes:
            p0_hi, p0_lo = _aoa_pair(wp.get("FlapsPolar0"))
            p1_hi, p1_lo = _aoa_pair(wp.get("FlapsPolar1"))
            aoa_parts.extend([_fmt_num(frac or 0.0), _fmt_num(p0_hi), _fmt_num(p0_lo), _fmt_num(p1_hi), _fmt_num(p1_lo)])
        crit_aoa = ",".join(aoa_parts)

    return {
        "Name": name,
        "Length": _fmt_num(length),
        "WingSpan": wing_span,
        "WingArea": wing_area,
        "EmptyMass": _fmt_num(empty_mass),
        "MaxFuelMass": _fmt_num(max_fuel),
        "CritAirSpd": crit_air_spd,
        "CritAirSpdMach": crit_air_mach,
        "CritGearSpd": _fmt_num(gear_spd),
        "CombatFlaps": _fmt_num(combat_flaps),
        "TakeoffFlaps": _fmt_num(takeoff_flaps),
        "CritFlapsSpd": crit_flaps_spd,
        "CritWingOverload": crit_overload,
        "NumEngines": str(num_engines),
        "RPM": rpm_str,
        "MaxNitro": _fmt_num(max_nitro),
        "NitroConsum": _fmt_num(nitro_consum),
        "CritAoA": crit_aoa,
    }


def _pretty_name(fm_name: str) -> str:
    parts = fm_name.replace("_", " ").split()
    out = []
    for p in parts:
        if any(ch.isdigit() for ch in p) or len(p) <= 2:
            out.append(p.upper())
        else:
            out.append(p.capitalize())
    return " ".join(out)


def _guess_type(fm_name: str) -> str:
    low = fm_name.lower()
    if low.startswith(("su_", "mig_", "f_", "f-", "j_", "j-", "ef_", "rafale", "mirage", "gripen", "jas")):
        return "fighter"
    return "fighter"


def _load_existing_names(csv_path: Path) -> set[str]:
    if not csv_path.exists():
        return set()
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        return {(row.get("Name") or "").strip() for row in csv.DictReader(f, delimiter=";") if row.get("Name")}


def _backup_once(path: Path) -> None:
    bak = path.with_suffix(path.suffix + ".bak")
    if path.exists() and not bak.exists():
        shutil.copy2(path, bak)


def _load_unit_english_names() -> dict[str, str]:
    mapping: dict[str, str] = {}
    try:
        text = _fetch_text(UNITS_CSV_URL, timeout=25.0)
    except Exception:
        return mapping
    reader = csv.reader(text.splitlines(), delimiter=";")
    for row in reader:
        if len(row) < 2:
            continue
        key = row[0].strip().strip('"')
        if key.endswith("_shop"):
            unit_id = key[:-5]
            eng = row[1].strip().strip('"')
            if eng:
                mapping[unit_id] = eng
    return mapping


def _download_and_parse(name: str) -> tuple[str, dict[str, str] | None]:
    url = f"{FM_RAW_BASE}/{name}.blkx"
    try:
        data = _fetch_json(url, timeout=15.0)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
        return (name, None)
    return (name, _extract_row(name, data))


def main() -> int:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Update WTRTI FM CSV database from War-Thunder-Datamine")
    parser.add_argument("--fm-dir", default=_default_fm_dir())
    parser.add_argument("--only", default="", help="Comma-separated FM names to add (default: all missing)")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--no-pause", action="store_true", help="Do not wait for Enter before exiting")
    args = parser.parse_args()

    rc = 0
    try:
        rc = _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}")
        rc = 1
    finally:
        if getattr(sys, "frozen", False) and not args.no_pause:
            try:
                input("\nНатисніть Enter для виходу...")
            except EOFError:
                pass
    return rc


def _run(args: argparse.Namespace) -> int:
    fm_dir = Path(args.fm_dir)
    data_csv = fm_dir / "fm_data_db.csv"
    names_csv = fm_dir / "fm_names_db.csv"

    existing = _load_existing_names(data_csv)
    if args.only.strip():
        targets = [x.strip() for x in args.only.split(",") if x.strip() and x.strip() not in existing]
    else:
        print("Fetching complete FM directory tree from GitHub...")
        try:
            remote_names = _list_remote_fm_names()
        except Exception as exc:
            print(f"GitHub directory listing failed: {exc}")
            return 1
        targets = [n for n in remote_names if n not in existing]

    if not targets:
        print("No missing FM entries to add.")
        return 0

    print(f"Downloading & parsing {len(targets)} missing FM files...")
    added_rows: list[dict[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for name, row in pool.map(_download_and_parse, targets):
            if row is not None:
                added_rows.append(row)

    if not added_rows:
        print("No valid aircraft FM rows extracted.")
        return 0

    added_rows.sort(key=lambda r: r["Name"])
    unit_names = _load_unit_english_names()

    _backup_once(data_csv)
    _backup_once(names_csv)

    with data_csv.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, delimiter=";", lineterminator="\n")
        for row in added_rows:
            writer.writerow(row)

    existing_fm_names = set()
    if names_csv.exists():
        with names_csv.open("r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                if r.get("FmName"):
                    existing_fm_names.add(r["FmName"].strip())

    with names_csv.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=";", lineterminator="\n")
        for row in added_rows:
            n = row["Name"]
            if n in existing_fm_names:
                continue
            eng = unit_names.get(n) or _pretty_name(n)
            writer.writerow([n, n, _guess_type(n), eng])

    print(f"Added {len(added_rows)} aircraft FM rows:")
    for r in added_rows:
        print(f"  + {r['Name']} (VNE={r['CritAirSpd']}, MNE={r['CritAirSpdMach']}, Fuel={r['MaxFuelMass']}, Ov={r['CritWingOverload']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
