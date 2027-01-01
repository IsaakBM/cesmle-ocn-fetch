# ==============================================================================
#  Recover individual delivery sources and switch one private catalogue
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Offline review only.
#
#  Imported by scripts/ocean_pipeline.py catalogue. See docs/phase5_delivery.md.
#  Use a dedicated local directory. No scheduler, deployment or data approval.
# ==============================================================================

"""Serialize local Step 3 writers and keep complete, independently readable releases."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat

from . import paper_derivatives as delivery
from . import paper_netcdf as netcdf
from paper_selection import require


# ==============================================================================
#  1. One local owner and a durable record of decisions
# ==============================================================================

def token():
    return secrets.token_hex(16)


def checked_id(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value), "Bad attempt ID")
    return value


def checksum(observer, value):
    return observer.sha(observer.encode(value))


def write_record(observer, path, record):
    data = dict(record=record, sha256=checksum(observer, record))
    pending = path.parent / (".pending-" + token())
    pin = observer.create(pending, observer.encode(data))
    require(not os.path.lexists(path), "Occupied record")
    os.rename(pending, path)
    observer.sync(path.parent)
    observer.read(path, pin)
    return pin


class Journal:
    """Immutable decisions. A torn scratch file cannot authorize a transition."""

    def __init__(self, observer, root, fd):
        self.observer = observer
        self.root = root
        self.fd = fd
        self.history = root / "history"
        self.anchor = root / "head.json"
        self.tip = None
        self.state = {}
        self.sequence = 0
        for path in sorted(self.history.iterdir()):
            if re.fullmatch(r"\.pending-[0-9a-f]{32}", path.name):
                continue
            require(path == self.next_path(), "Incomplete catalogue history")
            event = observer.receipt(path)
            require(event["previous"] == self.tip, "Broken catalogue history")
            self.apply(event["changes"])
            self.tip = observer.read(path, product=True)
            self.sequence += 1
        if self.sequence:
            observer.read(self.anchor, observer.sha(self.head()))

    def apply(self, updates):
        # One small completion per source instead of copying a growing index.
        if "completed" in updates:
            task = self.state["running"]
            entry = updates["completed"]
            require(task and task["key"] not in self.state["entries"]
                    and task["fingerprint"] == entry["fingerprint"]
                    and task["attempt"] == entry["attempt"], "Mismatched source completion")
            self.state["entries"][task["key"]] = entry
        self.state.update(updates)

    def head(self):
        return self.observer.encode([self.sequence, self.tip])

    def next_path(self):
        return self.history / f"{self.sequence:08d}.json"

    def check(self):
        self.observer.private(self.root)
        info = os.fstat(self.fd)
        require(os.path.samestat(info, (self.root / "owner.lock").lstat())
                and info.st_nlink == 1, "Changed catalogue lock")
        for name in ("history", "objects", "releases"):
            self.observer.private(self.root / name)

    def save(self, phase, **changes):
        self.check()
        if self.sequence:
            self.observer.read(self.anchor, self.observer.sha(self.head()))
        changes.update(phase=phase)
        event = dict(previous=self.tip, changes=changes)
        self.tip = write_record(self.observer, self.next_path(), event)
        self.sequence += 1
        # A missing suffix must never silently undo a reservation or approval.
        pending = self.root / (".head-" + token())
        self.observer.create(pending, self.head())
        os.replace(pending, self.anchor)
        self.observer.sync(self.root)
        self.apply(changes)


@contextmanager
def ownership(observer, root, inputs):
    observer.private(root.parent)
    require(root.name not in ("", "..") and not root.is_relative_to(inputs)
            and not inputs.is_relative_to(root), "Use disjoint private trees")
    fresh = not os.path.lexists(root)
    if fresh:
        netcdf.reserve(root, inputs)
        observer.sync(root.parent)
    observer.private(root)
    path = root / "owner.lock"
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if fresh:
        flags |= os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o077 and info.st_nlink == 1
                and os.path.samestat(info, path.lstat()), "Invalid catalogue lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_id = [info.st_dev, info.st_ino]
        if fresh:
            for name in ("history", "objects", "releases"):
                (root / name).mkdir(mode=0o700)
            observer.sync(root)
        observer.private(root / "history")
        journal = Journal(observer, root, fd)
        journal.check()
        if fresh:
            journal.save("idle", lock=lock_id, home=str(root), host=os.uname().nodename,
                         active=None, running=None, ready=None, entries={})
        require(journal.state.get("lock") == lock_id and journal.state.get("home") == str(root)
                and journal.state.get("host") == os.uname().nodename, "Unknown workspace or host")
        yield journal
    finally:
        os.close(fd)


# ==============================================================================
#  2. Seal complete objects and releases, and stream every byte on reuse
# ==============================================================================

FAMILIES = (delivery.TIFF, delivery.TABLE, delivery.STAGE, delivery.COG)


def recipe(local, plan):
    scripts = delivery.code_hashes(local)
    scripts["lib/paper_catalogue.py"] = local.observer.read(Path(__file__).resolve(), product=True)
    return dict(generation=plan["generation"], layout=plan["layout"], evidence=local.binding,
                scripts=scripts, environment=plan["environment"], source_workers=1,
                exclusions=local.exclusions,
                gdal=delivery.gdal.VersionInfo("RELEASE_NAME"), netcdf4=delivery.nc.__version__,
                numpy=delivery.np.__version__, reader=plan["netcdf4_version"],
                input_numpy=plan["numpy_version"], parquet=delivery.formats.table_engine(),
                scientific_approval=False, production_enabled=False, publish=False)


def seal(local, folder, files, **fields):
    """Sync data and directories before the final completion record."""
    delivery.verify_tree(local, folder, files)
    for path in files:
        with (folder / path).open("rb") as stream:
            os.fsync(stream.fileno())
    for path, _, _ in os.walk(folder, topdown=False):
        local.observer.sync(Path(path))
    local.observer.sync(folder.parent)
    return write_record(local.observer, folder / "catalogue.json",
                        dict(files={str(k): v for k, v in files.items()}, **fields))


def verified(local, folder, pin):
    observer = local.observer
    observer.private(folder)
    record = observer.receipt(folder / "catalogue.json", pin)
    files = {Path(k): v for k, v in record["files"].items()}
    require(len(files) == len(record["files"]) and all(
        not p.is_absolute() and ".." not in p.parts and delivery.digest(v)
        for p, v in files.items()), "Invalid product ledger")
    files[Path("catalogue.json")] = pin
    delivery.verify_tree(local, folder, files)
    require(all((folder / p).stat().st_nlink == 1 for p in files), "Shared catalogue inode")
    return record


def source_object(local, root, entry, key, fingerprint):
    require(entry["fingerprint"] == fingerprint, f"Stale source {key}")
    folder = root / "objects" / checked_id(entry["attempt"])
    obj = verified(local, folder, entry["pin"])
    require(obj["key"] == key and obj["fingerprint"] == fingerprint
            and obj["attempt"] == entry["attempt"] and set(obj["tables"]) == set(FAMILIES),
            f"Object mismatch {key}")
    return folder, obj


def build_source(local, root, inputs, plan, product, task):
    folder = root / "objects" / task["attempt"]
    folder.mkdir(mode=0o700)
    tables = {family: [] for family in FAMILIES}
    files = {}
    with delivery.gdal.ExceptionMgr(), delivery.ogr.ExceptionMgr(), delivery.osr.ExceptionMgr(), \
            delivery.gdal.config_options({"GDAL_PAM_ENABLED": "NO", "PROJ_NETWORK": "OFF"}):
        delivery.produce(local, folder, inputs, plan, product, tables, files)
    seal(local, folder, files, tables=tables, **task)


def recovered(local, journal, task):
    folder = journal.root / "objects" / checked_id(task["attempt"])
    record = folder / "catalogue.json"
    if not os.path.lexists(record):
        return None
    entry = dict(attempt=task["attempt"], fingerprint=task["fingerprint"],
                 pin=local.observer.read(record, product=True))
    source_object(local, journal.root, entry, task["key"], task["fingerprint"])
    return entry


def assemble(local, journal, plan, inputs, expected):
    state = journal.state
    root = journal.root
    name = token()
    folder = root / "releases" / name
    folder.mkdir(mode=0o700)
    tables = {family: [] for family in FAMILIES}
    files = {}
    # Include the original bytes and slices. All manifest paths resolve inside
    # this generation even when the next run uses a different Step 2 directory.
    for path, pin in expected.items():
        netcdf.copy_checked(local, inputs / path, folder / path, pin)
        files[path] = pin
    for key, entry in state["entries"].items():
        base, obj = source_object(local, root, entry, key, state["request"]["sources"][key])
        for name_in_object, pin in obj["files"].items():
            path = Path(name_in_object)
            if path in files:
                require(path.parts[0] == "masks" and files[path] == pin, "Duplicate product")
                continue
            netcdf.copy_checked(local, base / path, folder / path, pin)
            files[path] = pin
        for family, rows in obj["tables"].items():
            for row in rows:
                require(row["generation"] == plan["generation"], "Mixed generations")
                tables[family].append(dict(row, source_list_sha256=plan["source_list_sha256"]))

    hashes = delivery.manifests(local, folder, plan, tables, files)
    pin = seal(local, folder, files, request=state["request"], entries=state["entries"],
               manifests=hashes, viewer_paths=plan["viewer_paths"], release=name)
    journal.save("ready", ready=dict(name=name, pin=pin))


# ==============================================================================
#  3. Reconcile both sides of a single private pointer switch
# ==============================================================================

def target(ref):
    return "releases/" + checked_id(ref["name"]) if ref else None


def pointer(root):
    path = root / "current"
    return os.readlink(path) if os.path.lexists(path) else None


def check_release(local, root, ref):
    report = verified(local, root / target(ref), ref["pin"])
    require(report["release"] == ref["name"] and len(report["manifests"]) == 6
            and all(report["files"][k] == v for k, v in report["manifests"].items()),
            "Changed release record")
    return report


def switch(journal, previous, ready):
    root = journal.root
    scratch = root / (".next-" + token())
    scratch.symlink_to(target(ready))
    journal.check()
    require(pointer(root) == target(previous), "Previous pointer changed")
    os.replace(scratch, root / "current")
    journal.observer.sync(root)


def summary(root, ref, changed):
    return dict(release=str(root / target(ref)), catalogue_sha256=ref["pin"],
                regenerated=changed, production_enabled=False, publish=False,
                scientific_approval=False)


# ==============================================================================
#  4. Resume the exact request or start a reviewed selective refresh
# ==============================================================================

def begin(local, journal, request, selected):
    """A filter limits regeneration. It never reduces the required inventory."""
    state = journal.state
    active = state["active"]
    previous = check_release(local, journal.root, active) if active else None
    allowed = {target(active)}
    if state["ready"]:
        allowed.add(target(state["ready"]))
    require(pointer(journal.root) in allowed, "Unrecognised current pointer")
    if state["phase"] != "idle":
        require(request == state["request"] and sorted(selected) == state["selected"],
                "Resume the original request and filter before changing selection")
        for key, entry in state["entries"].items():
            source_object(local, journal.root, entry, key, request["sources"][key])
        return
    entries = {}
    if previous:
        old = previous["entries"]
        orphaned = set(old) - request["sources"].keys()
        require(not orphaned, f"Orphans require review {sorted(orphaned)}")
        for key, entry in old.items():
            if entry["fingerprint"] == request["sources"][key]:
                source_object(local, journal.root, entry, key, request["sources"][key])
                entries[key] = entry
    stale = set(request["sources"]) - entries.keys() - selected
    require(not stale, f"Stale or missing unselected originals {sorted(stale)}")
    if previous and previous["request"] == request:
        require(entries == previous["entries"] and entries.keys() == request["sources"].keys(),
                "Incomplete active release")
        return
    journal.save("building", request=request, selected=sorted(selected), entries=entries)


def resume_source(local, journal, approval):
    """Only a synchronous in-process writer can own the private lock."""
    task = journal.state["running"]
    if task:
        entry = recovered(local, journal, task)
        if entry:
            require(approval is None, "Cannot retry completed work")
            journal.save("building", completed=entry, running=None)
            return
        require(approval == task["attempt"],
                f"Unsealed source {task['key']}. Review attempt {task['attempt']} before retry")
        # The same host's exclusive lock rules out another synchronous writer.
        # Record closure and consume the exact approval with the new reservation.
        replacement = dict(task, attempt=token())
        journal.save("running", running=replacement, closed=task, approved=approval)
        return
    require(approval is None, "No incomplete local attempt matches approval")


def refresh(local, netcdf_root, review_sha256, source_list, source_sha256, destination,
            select=None, approve_retry=None):
    """Build with local tools. Release and node pins are evidence, not live admission."""
    require("DRY_RUN" not in os.environ, "Use delivery for a read-only preview")
    delivery.formats.check_drivers()
    observer = local.observer
    observer.private(netcdf_root)
    require(not source_list.is_relative_to(destination), "Keep selection outside workspace")
    with ownership(observer, destination, netcdf_root) as journal:
        plan, expected = delivery.inputs(local, netcdf_root, review_sha256, source_list, source_sha256)
        settings = recipe(local, plan)
        products = {p["original"]: p for p in plan["originals"]}
        selected = set(products if select is None else select)
        require(selected and selected <= products.keys() and (select is None or len(selected) == len(select)),
                "Select unique original paths from the full plan")
        pins = {k: checksum(observer, [settings, v]) for k, v in products.items()}
        request = dict(recipe=settings, sources=pins, review_sha256=review_sha256,
                       source_list_sha256=source_sha256)
        state = journal.state
        if approve_retry is not None:
            require(state["running"], "No pending source attempt")
        begin(local, journal, request, selected)
        active = state["active"]
        changed = []
        if state["phase"] == "idle":
            journal.check()
            require(pointer(destination) == target(active), "Changed active release")
            return summary(destination, active, changed)
        resume_source(local, journal, approve_retry)
        for key, product in products.items():
            if key in state["entries"]:
                continue
            if not state["running"]:
                task = dict(key=key, attempt=token(), fingerprint=pins[key])
                journal.save("running", running=task)
            task = state["running"]
            require(key in selected and key == task["key"] and task["fingerprint"] == pins[key],
                    "Outstanding source mismatch")
            build_source(local, destination, netcdf_root, plan, product, task)
            resume_source(local, journal, None)
            changed.append(key)

        require(state["entries"].keys() == products.keys(), "Incomplete source set")
        if not state["ready"]:
            assemble(local, journal, plan, netcdf_root, expected)
        ready = state["ready"]
        report = check_release(local, destination, ready)
        require(report["request"] == request and report["entries"] == state["entries"]
                and report["viewer_paths"] == plan["viewer_paths"], "Unexpected release")
        for key, entry in state["entries"].items():
            source_object(local, destination, entry, key, pins[key])
        if active:
            check_release(local, destination, active)
        delivery.verify_tree(local, netcdf_root, expected)
        observer.read(source_list, source_sha256)
        require(recipe(local, plan) == settings, "Changed delivery code")
        journal.check()
        require(Journal(observer, destination, journal.fd).head() == journal.head(),
                "Decisions changed during assembly")
        if pointer(destination) != target(ready):
            switch(journal, active, ready)
        require(pointer(destination) == target(ready), "Unconfirmed private switch")
        observer.sync(destination)
        journal.save("idle", active=ready, ready=None)
        return summary(destination, ready, changed)
