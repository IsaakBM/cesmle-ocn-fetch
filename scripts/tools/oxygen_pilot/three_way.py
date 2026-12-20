"""Run the three treatments locally, preserving all input files and prior reports."""
import csv
from pathlib import Path
import shutil
import sys

import compare
import validate_history
import validate_observations


def check_control(path, original):
    """Existing comparison fields must survive the replay on identical samples."""
    with path.open() as new, original.open() as old:
        previous = [r for r in csv.DictReader(old) if r.get("method") != "negative_only"]
        current = [r for r in csv.DictReader(new) if r.get("method") != "negative_only"]
    if len(previous) != len(current):
        raise ValueError(f"Coverage changed for {path}")
    for i, (a, b) in enumerate(zip(previous, current)):
        if any(a[k] != b[k] for k in a):
            raise ValueError(f"Earlier results changed at row {i} of {path}")


def boundaries(rows):
    """Adjacent 1° samples of one model and depth with different correction flags."""
    points = {(r["slice"], r["model"], r["lat"], r["depth_m"], int(r["lon"])): r
              for r in rows if r["status"] == "ok"}
    for (period, model, lat, depth, lon), left in points.items():
        right = points.get((period, model, lat, depth, lon+1))
        if right is None or left["below_zero"] == right["below_zero"]:
            continue
        row = dict(period=period, model=model, lat=lat, depth=depth, west=lon, east=lon+1)
        for field in ("raw", "floored", "limited", "negative_only"):
            a, b = float(left[field]), float(right[field])
            row[field+"_west"] = a
            row[field+"_east"] = b
            row[field+"_change"] = b-a
            if field != "raw":
                row[field+"_reversed"] = int(row["raw_change"]*(b-a) < 0)
        yield row


def main(cache):
    out = cache / "oxygen_three_way"
    for folder, input_file, run, controls in [
        ("oxygen_pilot", "samples.csv", compare.main, ["members", "ensembles", "by_slice", "by_model"]),
        ("oxygen_history", "months.npz", validate_history.main, ["ensemble", "members", "diagnostics"]),
        ("oxygen_observations", "profiles.csv", validate_observations.main, ["matched", "scores"]),
    ]:
        dest = out / folder
        dest.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(cache/folder/input_file, dest/input_file)
        run(dest/input_file if folder == "oxygen_pilot" else dest)
        for name in controls:
            check_control(dest/(name+".csv"), cache/folder/(name+".csv"))
        print(f"{folder} controls verified")
    with (out/"oxygen_pilot/members.csv").open() as stream:
        compare.write(out/"boundaries.csv", list(boundaries(csv.DictReader(stream))))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
