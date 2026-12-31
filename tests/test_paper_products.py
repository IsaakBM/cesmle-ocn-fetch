#!/usr/bin/env python3
# ==============================================================================
#  Review the ocean data paper inventory against local source evidence
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. This check cannot authorize a data release.
#
#  python3 -IB tests/test_paper_products.py -v
#  Inputs are the two local manifests, main scripts, local Git objects and
#  optional CMIP6 tables and frozen environment sources. Prints test results.
#  No file writes, worker imports, NetCDF processing or scheduler calls.
# ==============================================================================

"""One row per intended field. Pipe-separated lists describe scope, not observed products.

main_runner identifies the current route, including the uncorrected main oxygen
route. pilot_dependency names a specific dependency at the pilot revision.
The period list applies to preparation and change, or to the existing whole
window for derived speed. Non-whole ensembles and depth delivery are pilot
capabilities. No combination is evidence of publication. Source units describe
the CMIP6 tables. Actual units, timestamps and wet masks require data review.

OpenAI Codex assisted with this inventory and its static checks.
"""

import ast
from collections import Counter, defaultdict
import csv
import hashlib
from itertools import product
import os
from pathlib import Path
import re
import subprocess
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile


# ==============================================================================
#  1. Fix the paper selection independently of discovery and runner defaults
# ==============================================================================

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "data/manifests/paper_products.csv"
CATALOGUE = "data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv"
CATALOGUE_SHA = "a033b157d6dc4e3ae00061b559cba4a52f5af382108d52507e289570176b8eca"
MAIN = "2ac961f3e7ad305e317fc2f835d67a413b49428f"
PILOT = "6fe074fe0e421b5c2d90e1610f48c5e0710f7a9b"
RUN = "scripts/runners/"
TOOLS = "scripts/tools/"
OPS = TOOLS + "oxygen_pilot/operations/"
ADD = RUN + "ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh"
DELTA = RUN + "ipcc_esgf/run_delta_from_climatologies.sh"
SPEED = RUN + "products/run_derive_current_speed_products.sh"
ENSEMBLE = TOOLS + "build_ocean_downscaling_ensemble_products.sh"
GLORYS = {"thetao", "so", "uo", "vo", "zos", "mlotst", "siconc"}
BGC = {"ph", "chl", "o2"}
SURFACE = {"zos", "mlotst", "siconc"}
RAW = GLORYS | BGC | {"zooc"}
DELIVERY = GLORYS | BGC | {"current_speed"}
MEMBERS = {
    "CNRM-ESM2-1": "r1i1p1f2",
    "IPSL-CM6A-LR": "r1i1p1f1",
    "MPI-ESM1-2-HR": "r1i1p1f1",
    "MPI-ESM1-2-LR": "r1i1p1f1",
    "UKESM1-0-LL": "r1i1p1f2",
}
SSPS = ("ssp126", "ssp245", "ssp585")
WINDOWS = ("2006-2014", "2030-2040", "2050-2060", "2090-2100")
UNITS = {
    "thetao": "degC", "so": "0.001", "uo": "m s-1", "vo": "m s-1",
    "zos": "m", "mlotst": "m", "siconc": "%", "ph": "1", "chl": "kg m-3",
    "o2": "mol m-3", "zooc": "mol m-3", "current_speed": "m s-1",
}
OUTPUT_UNITS = {**UNITS, "o2": "mmol m-3", "chl": "mg m-3", "siconc": "1"}
FIELDS = (
    "variable field scope method_status source_manifest source_table input_fields model_members catalogue_files "
    "source_units output_units baseline baseline_dataset vertical reference_window ssp_windows "
    "scenarios periods djf_decembers delta_grid method unit_rule output_grids outputs main_runner "
    "pilot_dependency pilot_delivery checks known_gap"
).split()


def source(path):
    return (ROOT / path).read_text(encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args, binary=False):
    """Read local objects only, even in a partial clone."""
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
    raw = subprocess.check_output(
        ["git", "--no-replace-objects", *args], cwd=ROOT, env=env, timeout=10
    )
    return raw if binary else raw.decode("utf-8").strip()


def pilot(path):
    return git("cat-file", "blob", PILOT + ":" + path)


def literal(text, name):
    """Read a literal configuration value without importing its module."""
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name:
            value = node.value
            if isinstance(value, ast.Call) and getattr(value.func, "id", None) == "split_env":
                value = value.args[1]
            return ast.literal_eval(value)
    raise ValueError("Missing setting " + name)


def shell_array(path, key="VARS_DEFAULT"):
    match = re.search(r"^" + key + r"=\((.*?)^\)", source(path), re.M | re.S)
    if not match:
        raise ValueError(f"Missing {key} in {path}")
    return set(match[1].split())


def inventory(rows):
    """Reject unrecognized routes before using any path supplied by the CSV."""
    if Counter(row["variable"] for row in rows) != Counter(DELIVERY | RAW):
        raise ValueError("Missing, duplicate or unexpected paper variable")
    for row in rows:
        v = row["variable"]
        if set(row) != set(FIELDS) or any(not x or x.strip() != x for x in row.values()):
            raise ValueError(f"Incomplete record for {v}")
        speed, diagnostic = v == "current_speed", v == "zooc"
        family = "unbinned_surface" if v in SURFACE else "depths_to_600m"
        expected = dict(
            scope="diagnostic_only" if diagnostic else "delivery",
            method_status={"current_speed": "whole_only", "zooc": "delta_only",
                           "o2": "pilot_correction_only", "chl": "main_pending_audit"}.get(v, "main"),
            source_manifest="via_components" if speed else CATALOGUE,
            source_table="derived" if speed else "SImon" if v == "siconc" else "Omon",
            input_fields="uo|vo" if speed else v,
            model_members="|".join(f"{model}/{member}" for model, member in MEMBERS.items()),
            source_units=UNITS[v], output_units=OUTPUT_UNITS[v],
            baseline="none" if diagnostic else "GLORYS12v1_components" if speed else
                     "BGC_hindcast_GLORYS_coast" if v in BGC else "GLORYS12v1",
            baseline_dataset="none" if diagnostic else "cmems_mod_glo_bgc_my_0.25deg_P1M-m"
                             if v in BGC else "cmems_mod_glo_phy_my_0.083deg_P1D-m",
            vertical="surface" if v in SURFACE else "paired_depths" if speed else "GLORYS_depths",
            reference_window=WINDOWS[0], ssp_windows="|".join(WINDOWS[1:]), scenarios="|".join(SSPS),
            periods="whole" if speed else "whole|monthly|seasonal",
            djf_decembers="none" if speed else "|".join(f"{int(w[:4])-1}-12" for w in WINDOWS),
            delta_grid="none" if speed else "1deg" if diagnostic else "0p25" if v in BGC else "0p05",
            method={"chl": "log_ratio", "o2": "limited_fractional_decline",
                    "current_speed": "vector_magnitude"}.get(v, "additive"),
            output_grids="1deg" if diagnostic else "0p05|0p25" if v in BGC else "0p05",
            outputs="delta_NetCDF" if diagnostic else "NetCDF|model_mean|model_sd|model_count",
            main_runner=DELTA if diagnostic else SPEED if speed else ADD,
            pilot_dependency={"zooc": "none", "o2": "scripts/core/oxygen_transfer.py",
                              "chl": OPS + "chlorophyll.py"}.get(v, ENSEMBLE),
            pilot_delivery="none" if diagnostic else "NetCDF|GeoTIFF|Parquet|COG_whole_0p05_no_counts|" + family,
        )
        for key, value in expected.items():
            if row[key] != value:
                raise ValueError(f"{v} {key} must be {value}")
    return {row["variable"]: row for row in rows}


# ==============================================================================
#  2. Check catalogue months, member identity and source units without data access
# ==============================================================================

def month(text):
    year, number = int(text[:4]), int(text[4:])
    if not 1 <= number <= 12:
        raise ValueError("Invalid catalogue month " + text)
    return year * 12 + number


def require_window(ranges, window):
    """Count every month once, including December preceding the first DJF."""
    first, last = map(int, window.split("-"))
    start, end = first * 12, last * 12 + 12
    covered = Counter()
    for low, high in ranges:
        covered.update(range(max(low, start), min(high, end) + 1))
    if covered != Counter(range(start, end + 1)):
        raise ValueError(f"Missing or overlapping months for {window}")


class PaperProducts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with INVENTORY.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if reader.fieldnames != FIELDS:
                raise ValueError("Unexpected paper inventory header")
            cls.rows = list(reader)
        cls.products = inventory(cls.rows)

    def test_source_catalogue(self):
        path = ROOT / CATALOGUE
        self.assertEqual(digest(path), CATALOGUE_SHA)
        spans, versions = defaultdict(list), defaultdict(set)
        counts = Counter()
        with path.open(encoding="utf-8", newline="") as stream:
            for record in csv.DictReader(stream):
                model = record["source_id"]
                if model not in MEMBERS:
                    continue
                v, experiment = record["variable_id"], record["experiment_id"]
                key = model, v, experiment
                self.assertIn(v, RAW)
                self.assertEqual(record["member_id"], MEMBERS[model])
                self.assertEqual(record["table_id"], self.products[v]["source_table"])
                self.assertEqual(record["grid_label"], "gn")
                self.assertEqual(record["checksum_type"], "SHA256")
                self.assertRegex(record["checksum"], r"^[a-fA-F0-9]{64}$")
                filename = record["filename"]
                prefix = "_".join((v, record["table_id"], model, experiment, MEMBERS[model], "gn"))
                match = re.fullmatch(re.escape(prefix) + r"_(\d{6})-(\d{6})\.nc", filename)
                self.assertIsNotNone(match, filename)
                low, high = map(month, match.groups())
                self.assertLessEqual(low, high)
                spans[key].append((low, high))
                _, version, name = record["url"].rsplit("/", 2)
                self.assertEqual(name, filename)
                self.assertRegex(version, r"^v\d+$")
                versions[key].add(version)
                counts[v] += 1

        self.assertEqual(set(spans), set(product(MEMBERS, RAW, ("historical", *SSPS))))
        for key, ranges in spans.items():
            with self.subTest(series=key):
                self.assertEqual(len(versions[key]), 1)
                for window in WINDOWS[:1] if key[2] == "historical" else WINDOWS[1:]:
                    require_window(ranges, window)
        for v, row in self.products.items():
            self.assertEqual(str(counts[v]), row["catalogue_files"], v)

    def test_local_cmip6_unit_reference(self):
        path = ROOT / "docs/CMIP6_MIP_tables.xlsx"
        if not path.exists():
            self.skipTest("Local CMIP6 workbook absent. Unit labels checked against inventory rules only.")
        self.assertEqual(digest(path), "a0d461cd4d2cf8a4b5412f04d4d4f70bcdc805abb8a71b2290bd8793062fe373")
        # In this workbook columns F and C hold the variable name and unit.
        with ZipFile(path) as book:
            shared = ["".join(s.itertext()) for s in ET.fromstring(book.read("xl/sharedStrings.xml"))]
            sheets = ET.fromstring(book.read("xl/workbook.xml")).findall(".//{*}sheet")
            observed = {}
            for index, sheet in enumerate(sheets, 1):
                table = sheet.get("name")
                if table not in {"Omon", "SImon"}:
                    continue
                xml = ET.fromstring(book.read(f"xl/worksheets/sheet{index}.xml"))
                for row in xml.findall(".//{*}row"):
                    cells = {c.get("r")[0]: shared[int(c.findtext("{*}v"))]
                             for c in row if c.get("t") == "s"}
                    if cells.get("F") in RAW:
                        observed[cells["F"]] = table, cells["C"]
        self.assertEqual(observed, {v: (self.products[v]["source_table"], UNITS[v]) for v in RAW})


# ==============================================================================
#  3. Check current callers, branch boundaries and external software identities
# ==============================================================================

    def test_main_sources_and_routes(self):
        self.assertIn(CATALOGUE, source(RUN + "ipcc_esgf/run_fetch_cmip6_manifest.slurm.sh"))
        audit = source(TOOLS + "audit_climatology_source_coverage.py")
        self.assertEqual(literal(audit, "MODELS"), tuple(MEMBERS))
        self.assertEqual(literal(audit, "SCENARIOS"), ("historical", *SSPS))
        self.assertEqual(set(literal(audit, "IPCC_VARS")), GLORYS | BGC)
        self.assertEqual(literal(audit, "VARS_2D"), SURFACE)
        windows = literal(audit, "WINDOWS")
        self.assertEqual(windows["historical"] + windows["future"], tuple(
            (w, f"{int(w[:4])-1}-12", w[-4:] + "-12") for w in WINDOWS
        ))

        for family, variables, download in (
            ("glorys", GLORYS, "download_GLORYS_parallel.sh"),
            ("global_ocean_biogeochemistry_hindcast", BGC, "bgc_monthly_download.slurm.sh"),
        ):
            for v in variables:
                self.assertIn(self.products[v]["baseline_dataset"], source("scripts/bash/" + download))
            for stage in ("temporal_aggregate_regrid", "climatology_window"):
                self.assertTrue(variables <= shell_array(f"{RUN}{family}/run_{stage}.sh"))
        for stage in ("temporal_aggregate_regrid", "climatology_window", "delta_from_climatologies"):
            self.assertEqual(shell_array(f"{RUN}ipcc_esgf/run_{stage}.sh"), RAW)
        vertical = RUN + "ipcc_esgf/run_vertical_interpolate_to_reference.sh"
        self.assertEqual(shell_array(vertical), RAW - SURFACE)
        self.assertEqual(shell_array(vertical, "VARS_2D"), SURFACE)
        self.assertIn("/thetao/parts/", source(vertical))
        for path in (DELTA, ADD):
            for family, variables in (("GLORYS", GLORYS), ("HINDCAST", BGC)):
                default = re.search(family + r"_BASELINE_VARS:-([^}]+)", source(path))
                self.assertEqual(set(default[1].split()), variables)

    def test_main_worker_dependencies(self):
        self.assertEqual(git("rev-parse", MAIN + ":scripts"), "3dd1461e4878ebf94776dc78fbfc849b449584c3")
        paths = {row["main_runner"] for row in self.products.values()}
        paths.update((
            "scripts/R/discover_ipcc_esgf_nci_cmip6.R", "scripts/R/fetch_ipcc_esgf_cmip6_manifest.R",
            RUN + "ipcc_esgf/run_fetch_cmip6_manifest.slurm.sh", TOOLS + "audit_climatology_source_coverage.py",
            RUN + "products/run_build_ocean_downscaling_ensemble_products.sh",
            "scripts/bash/download_GLORYS_parallel.sh", "scripts/bash/bgc_monthly_download.slurm.sh",
            "scripts/lib/ipcc_esgf_discovery.sh", "scripts/bash/process_esgf_wget_scripts.sh",
            RUN + "downscaling/run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh",
            RUN + "products/run_remap_hindcast_baseline_to_0p05_glorys_coast.sh",
            TOOLS + "remap_hindcast_baseline_to_0p05_glorys_coast.sh",
            TOOLS + "derive_current_speed_products.sh", TOOLS + "organize_ocean_downscaling_products.sh",
            TOOLS + "audit_units_and_depths.sh", TOOLS + "audit_ocean_downscaling_product_integrity.sh",
            TOOLS + "audit_ocean_downscaling_product_values.sh", ENSEMBLE,
        ))
        for family in ("glorys", "global_ocean_biogeochemistry_hindcast", "ipcc_esgf"):
            for stage in ("temporal_aggregate_regrid", "climatology_window", "vertical_interpolate_to_reference"):
                if family != "glorys" or stage != "vertical_interpolate_to_reference":
                    paths.add(f"{RUN}{family}/run_{stage}.sh")
        for worker in ("temporal_aggregate_regrid", "vertical_interpolate_to_reference",
                       "climatology_window_from_timeseries", "climatology_window_from_monthly_files",
                       "delta_from_climatologies", "add_anomaly_to_baseline_with_coastal_fill"):
            paths.add(f"scripts/core/{worker}.slurm.sh")
        for path in sorted(paths):
            with self.subTest(dependency=path):
                self.assertTrue((ROOT / path).is_file() and not (ROOT / path).is_symlink())
                self.assertTrue((ROOT / path).read_bytes() == git("cat-file", "blob", MAIN + ":" + path, binary=True),
                                f"Review changes to {path} against the paper baseline")

    def test_method_boundaries(self):
        addition = source(RUN + "downscaling/run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh")
        self.assertIn("siconc:0.01", addition)
        self.assertIn("mlotst:0: siconc:0:1 so:0:", addition)
        self.assertIn("ANOMALY_MODE_SPEC:-chl=log_ratio", source(ADD))
        for setting in ("DELTA_MODE_SPEC:-chl=log_ratio", "FLOOR_SPEC:-chl=1e-12",
                        "INVALID_POLICY_SPEC:-chl=no_change", "MIN_FACTOR_SPEC:-chl=0.01",
                        "MAX_FACTOR_SPEC:-chl=100"):
            self.assertIn(setting, source(DELTA))
        self.assertIn("sqrt(uo*uo+vo*vo)", source(TOOLS + "derive_current_speed_products.sh"))
        for v, terms in {
            "siconc": ("0.01", "[0,1]"), "chl": ("1e6", "1e-12", "[0.01,100]", "UKESM"),
            "o2": ("x1000", "B*(H+D)/H", "o2_fractional_applied", "publication"),
            "current_speed": ("sqrt(uo^2+vo^2)", "monthly timestep", "before aggregation"),
        }.items():
            for term in terms:
                self.assertIn(term, " ".join(self.products[v].values()), v)

    def test_pilot_scope_and_delivery(self):
        self.assertEqual(git("rev-parse", PILOT + ":scripts"), "c05bb756e4f171d7f8dc2349a17f18a426ddb5b5")
        common = pilot(OPS + "common.py")
        variables = re.search(r'^VARIABLES = "([^"]+)"\.split\(\)', common, re.M)
        self.assertEqual(set(variables[1].split()), DELIVERY)
        # Generic runner defaults currently include the diagnostic and omit
        # derived speed. Do not infer the release selection from these defaults.
        runner = RUN + "products/run_build_ocean_downscaling_ensemble_products.sh"
        for text in (source(runner), pilot(runner)):
            defaults = re.search(r'VARS:-([^}]+)', text)[1].split()
            self.assertEqual(set(defaults) - DELIVERY, {"zooc"})
            self.assertEqual(DELIVERY - set(defaults), {"current_speed"})
        plan = pilot(TOOLS + "oxygen_pilot/rebuild_products.py")
        self.assertEqual(literal(plan, "MODELS"), tuple(MEMBERS))
        self.assertEqual(literal(plan, "SCENARIOS"), SSPS)
        self.assertEqual(literal(plan, "WINDOWS"), WINDOWS[1:])
        self.assertEqual(set(literal(plan, "STATS")), {"model_mean", "model_sd", "model_count"})
        products = pilot(TOOLS + "delivery/products.py")
        self.assertEqual(literal(products, "SURFACE"), SURFACE)
        self.assertIn('viewer=grid == "0p05" and not token and field != "model_count"', products)
        self.assertIn("z <= 600", products)
        self.assertIn("--published-o2", pilot(TOOLS + "delivery/delivery.py"))
        for script in literal(pilot(OPS + "exports.py"), "WORKERS").values():
            self.assertTrue(pilot(TOOLS + script))
        self.assertTrue(pilot(OPS + "time_audit.py"))
        self.assertIn("CLIMATOLOGY_MODE", pilot(ENSEMBLE))
        self.assertIn('METHOD = "limited_fractional_decline"', pilot(self.products["o2"]["pilot_dependency"]))
        self.assertIn('"kgm-3": 1e6', pilot(self.products["chl"]["pilot_dependency"]))

    def test_local_frozen_environment(self):
        # Companion sources are external to the paper. No activation or installation.
        companion = ROOT.parent / "scientific-computing-environments"
        if not companion.exists():
            self.skipTest("Companion checkout absent. Frozen software pins unverified.")
        pins = {
            "environments/ocean-downscaling/pixi.lock":
                "2fccb7e96f99ba3fd1e63c19c9204fbfa38c18c1073b2c8832d6291421734b5b",
            "environments/ocean-downscaling/pixi.toml":
                "5a1c7cd7ad2661f9fd4a761508d399fd4e63a404ec663da683a6d2cfb622b013",
            "scripts/slurm_v3/submit_slurm.py":
                "2fb6964d9a47e52e4cb46bd628b0c2d0ac61ad9f0fc5a1fa4524631fee395a83",
            "scripts/slurm_v3/run_slurm.py":
                "dc612201fc72c5b435a36c02fc35e0cff9a27dfef00ad9d544c96e8f5b0681b8",
        }
        for path, pin in pins.items():
            self.assertEqual(digest(companion / path), pin, path)


# ==============================================================================
#  4. Demonstrate that an incomplete or retired selection fails offline
# ==============================================================================

    def test_reject_invalid_inventory(self):
        for rows in (self.rows[:-1], self.rows + self.rows[:1]):
            with self.assertRaises(ValueError):
                inventory(rows)
        for v, key, value in (
            ("zooc", "scope", "delivery"), ("zooc", "baseline", "GLORYS12v1"),
            ("current_speed", "input_fields", "uo"), ("current_speed", "periods", "monthly"),
            ("thetao", "model_members", "CESM/001"),
            ("o2", "method", "additive"), ("chl", "output_units", "kg m-3"),
            ("thetao", "output_grids", "0p25"), ("so", "pilot_delivery", "layers|pelagic"),
            ("siconc", "vertical", "GLORYS_depths"), ("ph", "ssp_windows", "2015-2025"),
            ("zos", "scenarios", "rcp85"), ("uo", "djf_decembers", "none"),
        ):
            changed = [dict(row) for row in self.rows]
            next(row for row in changed if row["variable"] == v)[key] = value
            with self.subTest(variable=v, field=key), self.assertRaisesRegex(ValueError, v + " " + key):
                inventory(changed)

    def test_reject_djf_gap_and_duplicate_month(self):
        complete = (month("202912"), month("204012"))
        require_window([complete], "2030-2040")
        for spans in ([(month("203001"), complete[1])], [complete, (complete[0], complete[0])]):
            with self.assertRaises(ValueError):
                require_window(spans, "2030-2040")


if __name__ == "__main__":
    unittest.main()
