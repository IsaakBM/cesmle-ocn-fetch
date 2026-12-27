#!/usr/bin/env python3
# ==============================================================================
#  Verify archived Slurm evidence and cross-node oxygen checkpoints
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Preserve scientific checks when node device numbers change
#    - Admit the verified Phase 5 archive only for a missing historical row
# ==============================================================================

"""Cross-node recovery for the oxygen rebuild only."""

import os
from pathlib import Path

import phase5 as p
import phase5_checkpoint as cp
from phase5_checkpoint import require

# ==============================================================================
# Pre-maintenance evidence. Only the completed oxygen pilot is eligible.
# ==============================================================================
ARCHIVE = "phase5-1366751.txt"
ARCHIVE_SHA = "edd9e9065a7b45ce63d092354b4e0a300153d12b22a7e062708679603f6b4fcb"
PILOT_SUMMARY = "98f55675843c3e4b0d54eb0b14c9f522f3eb51240d5ac3b44572092f0d91968d"
PILOT_RECEIPTS = "0a361e7cbade7d3a3d6fa91e0dee6ba54557c83ee6b5af80b5c33d760e97d6b3"
PILOT_PREFLIGHT = "1c49ab94b8d8c4d85521c99aff2f24d275b08e2c49177c6e8c818ed5bd926b6b"


def accounting(job):
    """An error is fatal. Ask for duplicates before allowing an empty history."""
    return p.command(
        "sacct",
        "-nPX",
        "-D",
        "-S",
        "2026-12-18",
        "-j",
        job,
        "-o",
        "JobID,State,ExitCode",
    )


def check_accounting(job, pin, raw, summary, receipts):
    """Reject ambiguous rows and confirm live accounting before consulting the archive."""
    require(isinstance(raw, str), "Missing accounting query result")
    if raw:
        require(
            raw.splitlines() == [f"{job}|COMPLETED|0:0"],
            "Phase 5 Slurm success unverified",
        )
        return "live"
    require(
        job == "1366751" and pin == PILOT_PREFLIGHT, "No authorized historical pilot"
    )
    # An independent post-maintenance record distinguishes a history gap
    # from an unavailable accounting service. Never substitute this job for the pilot.
    require(
        accounting("1371608") == "1371608|COMPLETED|0:0", "Live accounting unavailable"
    )
    require(
        job
        not in p.command(
            "squeue", "-rh", "-u", p.command("id", "-un"), "-o", "%i"
        ).splitlines(),
        "Pilot still in the queue",
    )
    archive = Path(__file__).with_name(ARCHIVE)
    require(p.sha(archive) == ARCHIVE_SHA, "Archived accounting changed")
    lines = archive.read_text().splitlines()
    require(
        lines[0] == "Accounting 1366751|COMPLETED|0:0|12:52:47"
        and p.sha(summary) == PILOT_SUMMARY
        and cp.digest(receipts) == PILOT_RECEIPTS
        and len(receipts) == 6,
        "Archived Phase 5 evidence mismatch",
    )
    for i, receipt in enumerate(receipts):
        require(
            receipt["job"] == job
            and lines[i + 1]
            == f"PASS {i} percent saved {receipt['row']['percent_saved']}",
            f"Archived comparison {i} differs",
        )
    print(
        "[INFO ] Phase 5 verified from archived accounting, live control and six pinned cases"
    )
    return "archived"


# ==============================================================================
# Group 8 is the only workspace prepared by the previous production bundle.
# ==============================================================================
REFERENCE_PIN = "9a7f8d093eaf885b082ade3ba32d5d6ab152feb0045a17671053f9b9151a94b0"
OLD_PHASE5 = "7d6c174ee2e8cc79e5376615f45b1eb4395bf933e476787091b89875985a0606"
ORIGINAL = {
    "intent.json": "f5290ba72a847b2b300e8ec650e1695c280509b60d5b707afc0c360b43d028df",
    "workspace.json": "dff6a650283344b2d22aa74b9ec85ba4a7653ce96250b227ac805a5515930d8a",
    "validated.json": "c356c82c9eeefb8f6575fbb87d5011a1204b920ec03c77b6081be6ea2c6e38a9",
}


def original_group(state, index, group, context, shapes, sb5):
    """Identify the old immutable validation without changing its context or receipts."""
    intent = state / "intent.json"
    validation = state / "validated.json"
    if not os.path.lexists(intent):
        for name in (
            "workspace.json",
            "validated.json",
            "publishing.json",
            "published.json",
        ):
            require(
                not os.path.lexists(state / name), f"Missing intent for existing {name}"
            )
        return None
    if cp.load(intent)["context"] == context:
        if os.path.lexists(validation):
            require(
                cp.load(validation)["code"] != REFERENCE_PIN,
                "Original validation lost its intent",
            )
        return None
    require(
        index == 8
        and group == ("ssp585", "2090-2100", "")
        and sb5 == p.SB5
        and state == Path.home() / ".oxygen-rebuild/group-008",
        "Unrecognized checkpoint context",
    )
    for name, digest in ORIGINAL.items():
        if (
            name == "workspace.json"
            and (state / "published.json").exists()
            and not os.path.lexists(state / name)
        ):
            continue
        require(p.sha(state / name) == digest, f"Original {name} changed")
    saved = cp.load(intent)
    v = cp.load(state / "validated.json")
    require(
        saved["context"] == cp.digest([REFERENCE_PIN, index, group, shapes, str(sb5)])
        and v["code"] == REFERENCE_PIN
        and v["job"] == "1368228"
        and tuple(v["group"]) == group
        and len(v["outputs"]) == 38,
        "Original group or worker mismatch",
    )
    return saved, v


def prior_inventory(current):
    """The only changed Phase 5 file adds the optional stage factory."""
    return {**current, "files": {**current["files"], "phase5.py": OLD_PHASE5}}


def bind(stamp, device):
    """Project only the node-local device number in a persisted fingerprint."""
    signature, digest = stamp
    return [[device, *signature[1:]], digest]


class PortableStages(cp.Stages):
    """Retain the original receipt chain. Use strict local stamps during the run."""

    def __init__(self, root, context, validate, check_inputs, recovery):
        super().__init__(root, context, validate, check_inputs)
        self.recovery = recovery

    def step(self, name, outputs, produce):
        receipt = self.root / (name + ".json")
        if not os.path.lexists(receipt):
            require(
                not self.recovery.original, f"Missing original checkpoint {receipt}"
            )
            return super().step(name, outputs, produce)
        self.check_inputs()
        row = cp.load(receipt)
        require(
            row["context"] == self.key and set(row["outputs"]) == set(outputs),
            f"Stale checkpoint: {receipt}",
        )
        for key in outputs:
            path = p.one(self.root / key)
            filename, expected = row["outputs"][key]
            require(
                path.name == filename and path.resolve(strict=True) == path,
                f"Wrong path: {path}",
            )
            actual = cp.fingerprint(path)
            require(
                bind(actual, expected[0][0]) == expected, f"Damaged checkpoint: {path}"
            )
            self.validate(path, key)
            require(
                cp.signature(path) == actual[0], f"Changed during validation: {path}"
            )
            self.files[key] = path, actual
            self.recovery.stored[path] = expected
        require(cp.load(receipt) == row, f"Receipt changed: {receipt}")
        self.key = cp.digest(row)
        self.reused.append(name)
        print("[RESUME]", receipt, flush=True)
        return row["metrics"]


class Recovery:
    """Reconstruct digests using original stamps, never by editing checkpoint JSON."""

    def __init__(self, original=None):
        self.original = original
        self.stored = {}
        self.source_device = 0
        if original:
            devices = {x[0][0] for x in original[0]["before"].values() if x is not None}
            require(len(devices) == 1, "Ambiguous original SB5 mount")
            (self.source_device,) = devices

    def stages(self, root, context, validate, check_inputs):
        if isinstance(context, dict):
            # Stage one uses the six fully hashed SB5 inputs. Future groups use
            # zero only for the device field in this persistent digest.
            context = dict(
                context,
                inputs={
                    k: bind(stamp, self.source_device)
                    for k, stamp in context["inputs"].items()
                },
            )
            if self.original:
                context["package"] = {**context["package"], "phase5.py": OLD_PHASE5}
        return PortableStages(root, context, validate, check_inputs, self)

    def dependency(self, path, actual):
        if self.original:
            return self.stored[path]
        return bind(actual, 0)
