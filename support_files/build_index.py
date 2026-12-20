#!/usr/bin/env python3
"""
Build index_<revision>.json for one revision of the RNO-G detector database.

Expected layout (one directory per validity window, named by its start date):

    <version>/
      station_<N>/
        <YYYY-MM-DD>/
          station_<N>_<YYYYMMDD>_calibrated.json.xz
          station_<N>_<YYYYMMDD>_uncalibrated.json.xz
          station_<N>_<YYYYMMDD>_uncertainties/
            station_<N>_<YYYYMMDD>.json.xz -> ../station_<N>_<YYYYMMDD>_calibrated.json.xz
            station_<N>_<YYYYMMDD>_var_<NN>__1_up.json.xz
            station_<N>_<YYYYMMDD>_var_<NN>__1_dn.json.xz

The _uncertainties directory is laid out for NuRadioReco's UncertaintyAwareDetector,
constructed as UncertaintyAwareDetector(uncertainties_dir, prefix="station_<N>_<YYYYMMDD>").
That class reads the nominal description from <prefix>.json.xz in the same
folder, so that file is a relative symlink to the calibrated file.

The validity window of each directory is read from the files themselves, from
periods[<N>]["modification_timestamps"], which is what NuRadioReco's RNO-G
Detector uses to decide whether a loaded file is valid at a given time.
Times are UTC, and windows are half-open: [valid_from, valid_until).
Each variation file is a 1-sigma shift (the "__1") of one parameter, up or down.

The index stores only each window's validity range and directory; file names
inside a window follow from the layout above (see window_files()).

Usage:
    python build_index.py v0.0            # reads the calibrated file per window
    python build_index.py v0.0 --verify   # also checks every file in each window
"""
import argparse, bisect, glob, json, lzma, os, re, sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone

WINDOW_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def window_files(window_dir, station):
    """Paths of the files in one window directory, following the naming convention."""
    pre = f"station_{station}_{os.path.basename(os.path.normpath(window_dir)).replace('-', '')}"
    return {
        "prefix": pre,
        "calibrated": os.path.join(window_dir, f"{pre}_calibrated.json.xz"),
        "uncalibrated": os.path.join(window_dir, f"{pre}_uncalibrated.json.xz"),
        "unc_dir": os.path.join(window_dir, f"{pre}_uncertainties"),
        # Nominal file for UncertaintyAwareDetector; a symlink to "calibrated".
        "unc_nominal": os.path.join(window_dir, f"{pre}_uncertainties", f"{pre}.json.xz"),
    }


def variation_file(window_dir, station, var_id, direction):
    if direction not in ("up", "dn"):
        raise ValueError("direction must be 'up' or 'dn'")
    w = window_files(window_dir, station)
    return os.path.join(w["unc_dir"], f"{w['prefix']}_var_{var_id:02d}__1_{direction}.json.xz")


def _read_json(path):
    opener = lzma.open if path.endswith(".xz") else open
    with opener(path, "rt") as f:
        return json.load(f)


def _file_period(args):
    """Return (path, station ids in data, modification_timestamps for station)."""
    path, station = args
    d = _read_json(path)
    if d.get("version") != 1:
        raise ValueError(f"{path}: unexpected file-format version {d.get('version')!r}")
    try:
        ts = d["periods"][str(station)]["modification_timestamps"]
    except KeyError:
        raise ValueError(f"{path}: no periods entry for station {station}")
    return path, sorted(d["data"].keys()), ts


def _scan_window(version_dir, station, win_dir, verify):
    """Validate one window directory and return its index entry."""
    errors = []
    rel = os.path.relpath(win_dir, version_dir)
    name = os.path.basename(win_dir)
    if not WINDOW_RE.match(name):
        return None, [f"{rel}: window directory name is not YYYY-MM-DD"]
    w = window_files(win_dir, station)
    pre, cal, uncal, unc_dir = w["prefix"], w["calibrated"], w["uncalibrated"], w["unc_dir"]
    for p in (cal, uncal):
        if not os.path.isfile(p):
            errors.append(f"{rel}: missing {os.path.basename(p)}")
    expected = {os.path.basename(cal), os.path.basename(uncal), os.path.basename(unc_dir)}
    for f in os.listdir(win_dir):
        if f not in expected and not f.startswith("."):
            errors.append(f"{rel}: unexpected entry {f}")

    # Variations: every id must have both up and dn.
    var_re = re.compile(rf"^{re.escape(pre)}_var_(\d{{2,}})__1_(up|dn)\.json\.xz$")
    variations = {}
    if os.path.isdir(unc_dir):
        for f in os.listdir(unc_dir):
            if f.startswith(".") or f == os.path.basename(w["unc_nominal"]):
                continue
            m = var_re.match(f)
            if not m:
                errors.append(f"{rel}/{os.path.basename(unc_dir)}: unexpected file {f}")
                continue
            if m[1] != f"{int(m[1]):02d}":
                errors.append(f"{rel}: variation number in {f} is not zero-padded to 2 digits")
            variations.setdefault(int(m[1]), set()).add(m[2])
        for v, dirs in sorted(variations.items()):
            if dirs != {"up", "dn"}:
                errors.append(f"{rel}: variation {v} has only {sorted(dirs)}")
        nom = w["unc_nominal"]
        nom_rel = os.path.relpath(nom, version_dir)
        if not os.path.islink(nom):
            errors.append(f"{nom_rel}: missing, or not a symlink to the calibrated file")
        elif os.path.isabs(os.readlink(nom)):
            errors.append(f"{nom_rel}: symlink must be relative, not {os.readlink(nom)}")
        elif os.path.realpath(nom) != os.path.realpath(cal):
            errors.append(f"{nom_rel}: points to {os.readlink(nom)}, not the calibrated file")
    else:
        errors.append(f"{rel}: missing {os.path.basename(unc_dir)}/")
    if errors:
        return None, errors

    to_check = [cal]
    if verify:
        to_check += [uncal] + sorted(p for p in glob.glob(os.path.join(unc_dir, "*.json.xz"))
                                     if p != w["unc_nominal"])
    with ProcessPoolExecutor() as ex:
        results = list(ex.map(_file_period, [(p, station) for p in to_check]))

    ref = results[0][2]
    for path, data_ids, ts in results:
        r = os.path.relpath(path, version_dir)
        if data_ids != [str(station)]:
            errors.append(f"{r}: data holds stations {data_ids}, expected [{station}]")
        if ts != ref:
            errors.append(f"{r}: modification_timestamps {ts} differ from calibrated file {ref}")
    if len(ref) != 2:
        errors.append(f"{rel}: expected 2 modification_timestamps, got {ref}")
    elif not ref[0].startswith(name):
        errors.append(f"{rel}: directory name does not match valid_from {ref[0]}")
    if errors:
        return None, errors

    return {"valid_from": ref[0], "valid_until": ref[1], "path": rel}, []


def build_index(version_dir, verify=False):
    """Check one revision folder and, only if nothing looks wrong, write its index.

    This is also the validation step for the database: it walks every folder and
    reports anything that doesn't match the layout and naming in the module
    docstring, instead of skipping it. For example:
      - a file or folder in the revision folder that isn't a station_<N>/ folder
        (say a window folder or a .json.xz dropped one level too high)
      - a file directly in station_<N>/, or a folder there not named YYYY-MM-DD
      - a missing or extra file in a window folder, or in its _uncertainties/ folder
      - a variation without both its up and dn file
      - a nominal file in _uncertainties/ that isn't a relative symlink to the calibrated file
    It also reads the files themselves (only the calibrated one, or all of them with
    verify=True) and reports, for example:
      - an unexpected file-format version
      - a file holding a station other than the one its folder is named for
      - files in one window whose modification_timestamps differ
      - a window folder whose name doesn't match its valid_from date
      - windows of one station that overlap
    Hidden files (names starting with ".") are ignored. Every problem found is
    printed, and the index is not written if there are any.
    """
    version_dir = os.path.normpath(version_dir)
    stations, errors = {}, []
    st_re = re.compile(r"^station_(\d+)$")
    index_name = f"index_{os.path.basename(version_dir)}.json"
    for name in sorted(os.listdir(version_dir)):
        # Skip hidden files and the index this script writes; anything else must be a station_<N>/ folder.
        if name.startswith(".") or name == index_name:
            continue
        st_dir = os.path.join(version_dir, name)
        m = st_re.match(name)
        if not m or not os.path.isdir(st_dir):
            errors.append(f"unexpected entry {name}")
            continue
        station = int(m[1])
        entries = []
        for win_name in sorted(os.listdir(st_dir)):
            # Skip hidden files; anything else must be a window folder (its name is checked in _scan_window).
            if win_name.startswith("."):
                continue
            win_dir = os.path.join(st_dir, win_name)
            if not os.path.isdir(win_dir):
                errors.append(f"{name}: unexpected entry {win_name}")
                continue
            entry, errs = _scan_window(version_dir, station, win_dir, verify)
            errors += errs
            if entry:
                entries.append(entry)
        entries.sort(key=lambda e: e["valid_from"])
        for a, b in zip(entries, entries[1:]):
            if a["valid_until"] > b["valid_from"]:
                errors.append(f"station {station}: {a['path']} overlaps {b['path']}")
            elif a["valid_until"] < b["valid_from"]:
                print(f"note: station {station} has no calibration from "
                      f"{a['valid_until']} to {b['valid_from']}")
        if entries:
            stations[str(station)] = entries

    if errors:
        print("Index NOT written. Problems found:", file=sys.stderr)
        for e in errors:
            print("  " + e, file=sys.stderr)
        sys.exit(1)

    # Times are UTC; a window includes valid_from but not valid_until.
    revision = os.path.basename(version_dir)
    index = {
        "revision": revision,
        "stations": dict(sorted(stations.items(), key=lambda kv: int(kv[0]))),
    }
    out = os.path.join(version_dir, f"index_{revision}.json")
    with open(out, "w") as f:
        json.dump(index, f, indent=2)
        f.write("\n")
    n = sum(len(v) for v in stations.values())
    print(f"wrote {out}: {len(stations)} station(s), {n} window(s)")


# ---------------------------------------------------------------------------
# Lookup


def _to_utc(t):
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, tz=timezone.utc)
    if isinstance(t, str):
        t = datetime.fromisoformat(t.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t


class CalibrationIndex:
    """Map (station, time) to calibration files using a revision's index file."""

    def __init__(self, index_path):
        with open(index_path) as f:
            self.index = json.load(f)
        self._dir = os.path.dirname(os.path.abspath(index_path))
        self._tables = {
            int(st): ([_to_utc(e["valid_from"]) for e in entries], entries)
            for st, entries in self.index["stations"].items()
        }

    def entry(self, station, t):
        """Index entry valid for station at time t (unix time, ISO string or datetime)."""
        t = _to_utc(t)
        if station not in self._tables:
            raise KeyError(f"station {station} not in {self._dir}")
        starts, entries = self._tables[station]
        i = bisect.bisect_right(starts, t) - 1
        if i < 0 or t >= _to_utc(entries[i]["valid_until"]):
            raise KeyError(f"station {station}: no calibration valid at {t.isoformat()}")
        return entries[i]

    def window_dir(self, station, t):
        return os.path.join(self._dir, self.entry(station, t)["path"])

    def calibrated(self, station, t):
        return window_files(self.window_dir(station, t), station)["calibrated"]

    def uncalibrated(self, station, t):
        return window_files(self.window_dir(station, t), station)["uncalibrated"]

    def variation(self, station, t, var_id, direction):
        path = variation_file(self.window_dir(station, t), station, var_id, direction)
        if not os.path.isfile(path):
            raise KeyError(f"station {station}: no variation {var_id} {direction} at {path}")
        return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("version_dir", help="e.g. v0.0")
    ap.add_argument("--verify", action="store_true",
                    help="read every file in each window, not just the calibrated one")
    args = ap.parse_args()
    build_index(args.version_dir, verify=args.verify)
