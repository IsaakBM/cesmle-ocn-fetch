#!/usr/bin/env python3
# ==============================================================================
#  Plan paper products and rehearse held single-node arrays offline
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No execution or publication interface.
#
#  python3 -IB scripts/ocean_pipeline.py plan --node-table "$PAPER_NODE_TABLE" \
#      --variable thetao --model IPSL-CM6A-LR --scenario ssp245 \
#      --window 2050-2060 --resolution 0p05 --periods whole,DJF,07
#  Replace plan with simulate for a synthetic continuation trace on stdout.
#  Use replay to reopen private synthetic checkpoints after each transition.
#  Use graph for file selection and workflow for a persistent delivery rehearsal.
#  Use delivery for the reviewed source list in docs/phase5_delivery.md.
#  The netcdf and derivatives commands each write a new private directory.
#  Catalogue keeps a private, restartable copy of a complete selection.
#  Replay and workflow write disposable simulation records.
#  See docs/ocean_pipeline.md for cross-process examples.
# ==============================================================================

"""Inventory-based planning with synthetic evidence only. See docs/ocean_pipeline.md."""

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import sys
from types import ModuleType, SimpleNamespace


# Isolated Python omits the script directory. Expose the existing public
# selection names to callers that import ocean_pipeline directly.
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
try:
    from paper_selection import PERIODS, plan, require
    import paper_delivery
    import paper_workflow
finally:
    sys.path.pop(0)


ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENTS = ROOT.parent / "scientific-computing-environments"
RELEASE = "rc3-2fccb7e96f99"
RECEIPT = "79f9081019fd57d2aa69f5afda8d560ad044a84d5ebe8d17b813a69ca410fafe"
FREEZE = "9a25a0af41381b85a0d202a4447db0f0fa28a48a192804c214450a7ab36f651c"
AUDIT = "f39c0969caa9883f000514e77b67af57d0d74e583ce3dfd74bd56d41c8fb1212"
INVENTORY = "0cbeb327b2dfc38f3d2a5f3998b2dfa65313778e6ea196a8666118121bc7a6a4"
CATALOGUE = "a033b157d6dc4e3ae00061b559cba4a52f5af382108d52507e289570176b8eca"
WORKERS = "e6b428b28416bbf08381849bd90d52d1af7b498d71917f7bedb318082936545f"
OBSERVER = "4e691a3ca73a08d1e2528169b7343152dd656bebac5b116149bb46a1fce03b13"
COVERAGE = "e579ad0ec7e81f89d40d9fe492c22f54a0ed51ab80e2f5254c5ec864fb338128"
EXCLUDED = {"hpc-09", "hpc-11", "hpc-17"}


# ==============================================================================
#  1. Bind the historical release, local workers and existing pure checks
# ==============================================================================

def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(value):
    return sha(json.dumps(value, sort_keys=True, allow_nan=False).encode())


def checked(path, pin):
    require(path.is_file() and not path.is_symlink(), f"Expected local file {path.name}")
    raw = path.read_bytes()
    require(sha(raw) == pin, f"Changed evidence or source {path.name}")
    return raw


def library(path, pin):
    # Execute the verified bytes in a private module. Neither CLI runs.
    module = ModuleType(path.stem)
    module.__file__ = str(path)
    exec(compile(checked(path, pin), str(path), "exec"), vars(module))
    return module


def worker_digest():
    paths = sorted((ROOT / "scripts/core").glob("*.sh"))
    paths += [ROOT / "scripts/tools" / (name + ".sh") for name in (
        "remap_hindcast_baseline_to_0p05_glorys_coast", "derive_current_speed_products",
        "build_ocean_downscaling_ensemble_products")]
    paths += [ROOT / "scripts/runners" / name for name in (
        "ipcc_esgf/run_delta_from_climatologies.sh",
        "ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh",
        "downscaling/run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh",
        "products/run_derive_current_speed_products.sh")]
    require(all(p.is_file() and not p.is_symlink() for p in paths), "Missing or linked worker")
    return sha("".join(f"{sha(p.read_bytes())}  {p.relative_to(ROOT)}\n" for p in paths).encode())


def eligible(table):
    rows = list(csv.DictReader(io.StringIO(table.decode()), strict=True))
    require(len({r["node"] for r in rows}) == len(rows), "Duplicate node")
    candidates = []
    for row in rows:
        require(row["release"] == RELEASE, "Incompatible release")
        if row["result"] != "passed" or row["node"] in EXCLUDED:
            continue
        require(row["job_id"].isdigit() and row["missing_v2_flags"] == ""
                and row["core_cdo_nco"] == row["delivery_cdo_nco"] == "19"
                and row["core_python"] == row["delivery_python"] == row["gdal_netcdf"] == "pass",
                "Incomplete historical CPU or environment checks")
        candidates.append(row["node"])
    require(candidates, "No compatible node in the historical summary")
    return sorted(candidates)


def evidence(node_table, companion=ENVIRONMENTS):
    require(not any(k.startswith(("SLURM_", "SBATCH_", "OXYGEN_", "O2_")) for k in os.environ),
            "Use a clean offline session")
    manifest = checked(companion / "docs/releases/ocean-downscaling-v1.0.0.sha256", FREEZE)
    pins = {name: pin for pin, name in (line.split("  ") for line in manifest.decode().splitlines())}
    for name in ("environments/ocean-downscaling/pixi.toml", "environments/ocean-downscaling/pixi.lock"):
        checked(companion / name, pins[name])
    name = "docs/releases/ocean-downscaling-v1.0.0.md"
    release_record = checked(companion / name, pins[name]).decode()
    require(RECEIPT in release_record and RELEASE in release_record, "Wrong release record")
    observer = library(ROOT / "scripts/tools/oxygen_admission.py", OBSERVER)
    # Only observe() receives mock scheduler rows. Replay also reuses the
    # byte and file helpers in a private fixture. Never call the controller or tick().
    observer.JOB = "paper-simulation"
    pair = companion / "scripts/slurm_v3"
    checked(pair / "submit_slurm.py", observer.LAUNCHERS["submit_slurm.py"])
    runner = library(pair / "run_slurm.py", observer.LAUNCHERS["run_slurm.py"])
    require(runner.LAUNCHER_INTERFACE == 3 and runner.ENVIRONMENTS == ("ocean-core", "ocean-delivery"),
            "Unexpected interface")
    require(worker_digest() == WORKERS, "Changed main worker or runner")
    rows = checked(ROOT / "data/manifests/paper_products.csv", INVENTORY)
    products = {r["variable"]: r for r in csv.DictReader(io.StringIO(rows.decode()), strict=True)}
    checked(ROOT / products["thetao"]["source_manifest"], CATALOGUE)
    binding = dict(release=RELEASE, freeze=FREEZE, lock=pins["environments/ocean-downscaling/pixi.lock"],
                   expected_receipt=RECEIPT, interface=3, launcher_pins=observer.LAUNCHERS,
                   node_summary=AUDIT, historical_candidates=eligible(checked(node_table, AUDIT)),
                   inventory=INVENTORY, catalogue=CATALOGUE, workers=WORKERS, observer=OBSERVER)
    return SimpleNamespace(products=products, binding=binding, runner=runner, observer=observer,
                           node_table=node_table, companion=companion, exclusions=sorted(EXCLUDED))


# ==============================================================================
#  2. Reconcile a synthetic held array with the original scheduler observer
# ==============================================================================

FLAGS = "sse sse2 pni ssse3 sse4_1 sse4_2 popcnt cx16 lahf_lm"


class Simulation:
    """In-memory state only. No scheduler transport, retries or recovery writes."""

    def __init__(self, local, request):
        original = plan(local, request["product"]["variable"], request["model"], request["scenario"],
                        request["window"], request["resolution"], list(request["groups"].values()))
        require(fingerprint(request) == fingerprint(original), "Plan differs from inventory")
        self.initialize(local, request)

    def initialize(self, local, request):
        require(not request["blocked"], "Scientific route blocked")
        self.local = local
        self.plan = request
        self.pin = fingerprint(request)
        self.attempt = secrets.token_hex(16)
        self.state = dict(array="700", groups=list(request["groups"]), current=None,
                          done={}, phase="synthetic", cluster="fixture", partition="fixture")
        self.outputs = {}
        self.checkpoints = {}
        self.trace = []
        self.stopped = False

    def save(self, phase, **values):
        self.state.update(values)

    def snapshot(self, array):
        return self.queue, self.accounting

    def payload(self, index, start):
        return self.plan["environment"], json.dumps(start, sort_keys=True).encode()

    def record(self, index):
        """Build the expected independent evidence for one simulated execution."""
        node = self.plan["evidence"]["historical_candidates"][0]
        start = dict(plan=self.pin, attempt=self.attempt, array=self.state["array"],
                     index=index, job=str(800 + int(index)), node=node, restarts=0)
        environment, output = self.payload(index, start)
        preflight = dict(start=fingerprint(start), status="passed", environment=environment,
                         receipt=RECEIPT, cpus=[0], cpuinfo="processor: 0\nflags: " + FLAGS)
        claim = dict(preflight=fingerprint(preflight), job=start["job"], index=index)
        receipt = dict(claim=fingerprint(claim), qc="passed", output=sha(output))
        guard = dict(receipt=fingerprint(receipt), returned=True, active_claim=False)
        return dict(start=start, preflight=preflight, claim=claim, receipt=receipt, guard=guard), output

    def verify(self, index):
        record = self.checkpoints[index]
        expected, _ = self.record(index)
        preflight = record["preflight"]
        cpu = self.local.runner.cpu_features(set(preflight["cpus"]), preflight["cpuinfo"])
        require(not cpu["missing_v2_flags"], "Incompatible assigned CPU")
        require(fingerprint(record) == fingerprint(expected)
                and sha(self.outputs[index]) == record["receipt"]["output"], "Changed checkpoint or output")

    def advance(self, queue, accounting, *, separate_confirmation=False):
        """Consume one snapshot. Any invalid evidence permanently stops this rehearsal."""
        require(not self.stopped, "Stopped simulation")
        self.stopped = True
        state = self.state
        require(fingerprint(self.plan) == self.pin, "Changed plan")
        issued = list(state["done"]) + ([state["current"]] if state["current"] is not None else [])
        require(state["groups"] == list(self.plan["groups"]) and self.trace == issued
                and issued == state["groups"][:len(issued)], "Changed release history")
        require(set(state["done"]) == set(self.checkpoints) - {state["current"]}
                and set(self.outputs) == set(self.checkpoints), "Incomplete checkpoint history")
        for index in state["done"]:
            self.verify(index)
            start = self.checkpoints[index]["start"]
            require(state["done"][index] == dict(job=start["job"], node=start["node"]),
                    "Prior job and checkpoint disagree")
        index = state["current"]
        # The supervisor binds every accounting row to the admitted allocation,
        # including PENDING. A guarded return gives the simulator that same identity.
        state["entry"] = None
        if index in self.checkpoints:
            self.verify(index)
            state["entry"] = self.checkpoints[index]["start"]
        self.queue, self.accounting = queue, accounting
        live, terminal = self.local.observer.observe(self, self)
        if index is not None:
            expected = self.record(index)[0]["start"]
            if terminal and terminal[0] == "PENDING":
                # Before startup a pending allocation may lack a node or raw ID.
                # A concrete conflicting identity must never be silently forgotten.
                require(terminal[1] in ("", expected["job"]) and terminal[2] in ("", expected["node"]),
                        "Conflicting pending allocation")
            elif terminal:
                require(terminal[1:] == (expected["job"], expected["node"]), "Wrong allocation")
            if live and live[2]:
                require(live[2] == expected["node"], "Wrong queued node")
            if live or not terminal or terminal[0] != "COMPLETED":
                self.stopped = False
                return "withheld"
            require(index in self.checkpoints, "Terminal job without guarded evidence")
            start = self.checkpoints[index]["start"]
            state["done"][index] = dict(job=start["job"], node=start["node"])
            state["current"] = None
            state["entry"] = None
        remaining = [i for i in state["groups"] if i not in state["done"]]
        # Recheck the source files before each release and final completion.
        fresh = evidence(self.local.node_table, self.local.companion)
        require(fresh.binding == self.plan["evidence"], "Changed execution environment")
        if "tasks" in self.plan:
            require(workflow_scripts() == self.plan["scripts"], "Changed workflow source")
        if separate_confirmation and index is not None:
            # The disk monitor must commit this success before considering a successor.
            return "verified"
        if not remaining:
            return "complete"
        state["current"] = remaining[0]
        self.trace.append(remaining[0])
        self.stopped = False
        return "simulated release"

    def sample(self):
        """Synthetic success fixture. Tests also supply failures and incomplete histories."""
        queue, history = [], []
        for i in self.state["groups"]:
            if i in self.checkpoints:
                start = self.checkpoints[i]["start"]
                history.append(f'700_{i}|{start["job"]}|COMPLETED|0:0|fixture|{start["node"]}|0|paper-simulation|fixture')
            elif i != self.state["current"]:
                queue.append(f"700|{i}|PENDING|JobHeldUser||paper-simulation|fixture")
        return "\n".join(queue), "\n".join(history)


def simulate(local, request):
    rehearsal = Simulation(local, request)
    result = rehearsal.advance(*rehearsal.sample())
    while result == "simulated release":
        index = rehearsal.state["current"]
        # A missing startup and absent accounting must withhold the successor.
        require(rehearsal.advance(*rehearsal.sample()) == "withheld", "Unsafe continuation")
        rehearsal.checkpoints[index], rehearsal.outputs[index] = rehearsal.record(index)
        result = rehearsal.advance(*rehearsal.sample())
    require(result == "complete", "Unresolved rehearsal")
    return dict(result=result, simulated_order=rehearsal.trace, plan_sha256=rehearsal.pin)


# ==============================================================================
#  3. Verify workflow dependencies and bind every synthetic output to its inputs
# ==============================================================================

def workflow_scripts():
    """Detect drift on resume. These additional hashes do not certify a release."""
    files = ["ocean_pipeline.py", "paper_monitor.py", "lib/paper_selection.py",
             "lib/paper_workflow.py", "lib/paper_delivery.py",
             "lib/delivery/preview.sh", "tools/audit_climatology_source_coverage.py"]
    for name in ("organize_ocean_downscaling_products", "split_ocean_downscaling_products_by_depth",
                 "export_ocean_downscaling_products_to_geotiff", "export_ocean_downscaling_products_to_parquet",
                 "stage_ocean_downscaling_sample_products", "create_cog_sample_products"):
        files.append(f"tools/{name}.sh")
    for name in ("build_ocean_downscaling_ensemble_products", "split_ocean_downscaling_products_by_depth",
                 "export_ocean_downscaling_products_depths_to_parquet", "stage_ocean_downscaling_sample_products",
                 "create_cog_sample_products"):
        files.append(f"runners/products/run_{name}.sh")
    hashes = {}
    for name in files:
        path = ROOT / "scripts" / name
        require(path.is_file() and path.resolve(strict=True) == path, "Missing or linked workflow source")
        hashes[name] = sha(path.read_bytes())
    require(hashes["tools/audit_climatology_source_coverage.py"] == COVERAGE, "Changed coverage audit")
    return hashes


def graph(local, selection):
    calendar = library(ROOT / "scripts/tools/audit_climatology_source_coverage.py", COVERAGE)
    raw = checked(ROOT / local.products["thetao"]["source_manifest"], CATALOGUE)
    return paper_workflow.build(local, selection, raw, calendar, workflow_scripts())


class WorkflowSimulation(Simulation):
    """Use the same observer and checkpoint protocol for a locally built graph."""

    def __init__(self, local, workflow, pin):
        require(fingerprint(workflow) == pin, "Changed workflow")
        self.initialize(local, workflow)

    def payload(self, index, start):
        task = self.plan["tasks"][index]
        inputs = {}
        for parent in task["needs"]:
            require(parent in self.state["done"], "Dependency is unverified")
            digest = sha(self.outputs[parent])
            require(digest == self.checkpoints[parent]["receipt"]["output"], "Changed dependency")
            inputs[parent] = digest
        record = dict(synthetic=True, start=start, task=task, inputs=inputs)
        if task["stage"] == "prepare":
            record["sources"] = self.plan["catalogue"][task["model"]]
        if task["stage"] == "review_manifest":
            row = self.plan["product"]
            products = []
            for key, digest in inputs.items():
                output = self.plan["tasks"][key]
                entry = dict(format=output["stage"], receipt_output_sha256=digest,
                             groups=output.get("groups", list(self.plan["period_groups"])))
                if output["stage"] == "COG":
                    entry["include_counts"] = output["include_counts"]
                products.append(entry)
            record["manifest"] = dict(
                synthetic=True, published=False, scientific_qc="pending",
                variable=row["variable"], units=row["output_units"], checks=row["checks"],
                known_gap=row["known_gap"], members=self.plan["members"],
                scenario=self.plan["scenario"], window=self.plan["window"],
                resolution=self.plan["resolution"], method=row["method"],
                ensemble_groups=[t["group"] for t in self.plan["tasks"].values() if t["stage"] == "ensemble"],
                products=products,
            )
        return task["environment"], self.local.observer.encode(record)


def workflow_replay(local, selection, monitor, pause=None, resume=None):
    # Only a fresh, inventory-derived graph is admissible. Never read a plan
    # or a successful QC decision from caller-provided JSON.
    workflow = graph(local, selection)
    require(not workflow["blocked"], "Scientific route blocked. See graph for the inventory decision")
    pin = fingerprint(workflow)
    report = monitor.replay(lambda: WorkflowSimulation(local, workflow, pin), pause, resume)
    return dict(scope=workflow["scope"], production_enabled=False, selection=selection,
                period_groups=workflow["period_groups"], deferred=workflow["deferred"],
                simulation=report)


# ==============================================================================
#  4. Select a read-only plan, memory simulation or disposable replay
# ==============================================================================

def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import paper_monitor

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     epilog="Use delivery, netcdf, derivatives or catalogue --help for offline delivery.")
    if sys.argv[1:2] in (["derivatives"], ["catalogue"]):
        catalogue = sys.argv[1] == "catalogue"
        parser.prog += " " + sys.argv[1]
        for key in ("node-table", "source-list", "netcdf-root", "destination"):
            parser.add_argument("--" + key, type=Path, required=True)
        parser.add_argument("--source-sha256", required=True)
        parser.add_argument("--review-sha256", required=True)
        if catalogue:
            parser.add_argument("--select", action="append", metavar="ORIGINAL",
                                help="Limit changed sources to these exact curated paths. Repeat as needed.")
            parser.add_argument("--approve-retry", metavar="ATTEMPT",
                                help="Acknowledge one closed, incomplete local source attempt")
        args = vars(parser.parse_args(sys.argv[2:]))
        try:
            local = evidence(args.pop("node_table"))
            if catalogue:
                from lib.paper_catalogue import refresh
            else:
                from lib.paper_derivatives import export as refresh

            print(json.dumps(refresh(local, **args), indent=2))
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, OverflowError) as error:
            parser.error(str(error))
        return

    if sys.argv[1:2] in (["delivery"], ["netcdf"]):
        extract = sys.argv[1] == "netcdf"
        parser.prog += " " + sys.argv[1]
        parser.add_argument("--node-table", required=True, type=Path)
        parser.add_argument("--source-root", required=True, type=Path)
        parser.add_argument("--source-list", required=True, type=Path)
        parser.add_argument("--source-sha256", required=True)
        parser.add_argument("--layout", choices=("curated", "downscaled"), default="curated")
        if extract:
            parser.add_argument("--destination", type=Path, required=True,
                                help="New review directory under a private parent")
            parser.add_argument("--mask-root", type=Path, help="Directory of hash-named wet masks")
        else:
            parser.add_argument("--expect-rows", type=int, action="append", default=[])
            preview = parser.add_mutually_exclusive_group()
            preview.add_argument("--stage", type=Path, help="Inspect an isolated GeoTIFF input tree")
            preview.add_argument("--cog", type=Path, help="Inspect an isolated staged viewer tree")
        args = parser.parse_args(sys.argv[2:])
        try:
            local = evidence(args.node_table)
            if extract:
                from lib import paper_netcdf

                report = paper_netcdf.organise(local, args.source_root, args.source_list,
                                               args.source_sha256, args.destination,
                                               args.layout, args.mask_root)
                print(json.dumps(report, indent=2))
                return
            request = paper_delivery.build(local, args.source_root, args.source_list, args.source_sha256,
                                           stage=args.stage, cog=args.cog, layout=args.layout)
            require(all(n == request["depths_rows"] for n in args.expect_rows),
                    "Expected row counts disagree with reviewed viewer paths")
            if args.stage is not None or args.cog is not None:
                request = {k: request[k] for k in ("scope", "generation", "source_list_sha256",
                                                   "viewer_paths", "depths_rows", "combined_rows")}
            print(json.dumps(request, indent=2))
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, OverflowError) as error:
            parser.error(str(error))
        return

    parser.add_argument("action", choices=("plan", "simulate", "replay", "graph", "workflow"),
                        help="Use graph for file selection or workflow for a durable synthetic rehearsal")
    parser.add_argument("--verify-source-dir", type=Path, help="Graph only. Verify local CMIP6 file bytes")
    replay_options = parser.add_mutually_exclusive_group()
    replay_options.add_argument("--pause-after", choices=paper_monitor.PHASES)
    replay_options.add_argument("--resume", metavar="SYNTHETIC_TOKEN")
    parser.add_argument("--node-table", type=Path, required=True)
    parser.add_argument("--environments", type=Path, default=ENVIRONMENTS)
    parser.add_argument("--model", required=True, help="Inventory model, or all for graph and workflow")
    for name in ("variable", "scenario", "window", "resolution", "periods"):
        parser.add_argument("--" + name, required=True)
    options = vars(parser.parse_args())
    action = options.pop("action")
    pause = options.pop("pause_after")
    resume = options.pop("resume")
    directory = options.pop("verify_source_dir")
    if directory is not None and action != "graph":
        parser.error("Only graph accepts --verify-source-dir")
    if action not in ("replay", "workflow") and (pause is not None or resume is not None):
        parser.error("Only replay and workflow accept interruption options")
    try:
        local = evidence(options.pop("node_table"), options.pop("environments"))
        options["periods"] = options["periods"].split(",")
        if action == "graph":
            request = graph(local, options)
            if directory is not None:
                request["verified_source_bytes"] = paper_workflow.verify_downloads(
                    request["catalogue"], directory, local.observer)
        elif action == "workflow":
            request = workflow_replay(local, options, paper_monitor, pause, resume)
        else:
            request = plan(local, **options)
        if action == "simulate":
            request["simulation"] = simulate(local, request)
        elif action == "replay":
            request["simulation"] = paper_monitor.replay(lambda: Simulation(local, request), pause, resume)
        print(json.dumps(request, indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
