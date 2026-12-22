"""One validated oxygen period at a time. Call with the period lock held."""
import os
from pathlib import Path
import shutil
import stat
import uuid

from phase5_checkpoint import fingerprint, signature, save, load, require


def safe(path):
    require(path.is_absolute() and path.resolve() == path, f"Unexpected link or alias: {path}")


def stamp(path):
    """Hard links can change ctime. Check identity, size, mtime and content."""
    safe(path)
    try:
        path.lstat()
    except FileNotFoundError:
        # Do not mistake a transient lookup failure for a missing product.
        parent = path
        while parent != parent.parent:
            try:
                entries = os.listdir(parent.parent)
            except FileNotFoundError:
                parent = parent.parent
                continue
            require(parent.name not in entries, f"Unstable directory lookup: {parent}")
            return None
        raise
    info, sha = fingerprint(path)
    return [info[:4], sha]


def snapshot(targets):
    require(len(set(targets.values())) == len(targets), "Duplicate target")
    return {k: stamp(path) for k, path in targets.items()}


def sidecars(dest, token):
    prefix = f".{dest.name}.{token}"
    return dest.with_name(prefix+".stage"), dest.with_name(prefix+".previous")


def cleanup(targets, state, txn):
    for path in targets.values():
        for side in sidecars(path, txn["token"]):
            if os.path.lexists(side):
                signature(side)
                side.unlink()
    (state/"publishing.json").unlink()


def recover(targets, state, context):
    """Roll back an interrupted switch, or finish cleanup after a durable receipt."""
    journal = state/"publishing.json"
    done = state/"published.json"
    current = {k: str(path) for k, path in targets.items()}
    txn = load(journal) if journal.exists() else None
    if txn:
        require(txn["context"] == context and txn["targets"] == current, "Different unfinished release")
    if done.exists():
        receipt = load(done)
        require(receipt["context"] == context and receipt["targets"] == current, "Stale release")
        require(snapshot(targets) == receipt["published"], "Published product changed")
        if txn:
            cleanup(targets, state, txn)
        return True
    if not txn:
        return False
    if txn["phase"] == "switch":
        for k, path in reversed(list(targets.items())):
            before = txn["before"][k]
            now = stamp(path)
            if now == before:
                continue
            require(now == txn["after"][k], f"External change during recovery: {path}")
            _, backup = sidecars(path, txn["token"])
            if before is None:
                path.unlink()
            else:
                require(stamp(backup) == before, f"Rollback copy unavailable: {backup}")
                os.replace(backup, path)
        require(snapshot(targets) == txn["before"], "Incomplete rollback")
    else:
        require(txn["phase"] == "stage", "Unknown journal phase")
    cleanup(targets, state, txn)
    return False


def publish(targets, sources, expected, before, state, context, check_inputs, report):
    """Stage on the destination filesystem, retain old inodes until every copy passes."""
    require(set(targets) == set(sources) == set(expected) == set(before), "Incomplete output set")
    journal = state/"publishing.json"
    require(not journal.exists() and not (state/"published.json").exists(), "Recover before publishing")
    check_inputs()
    require(snapshot(targets) == before, "Destination changed since preflight")
    txn = dict(context=context, token=uuid.uuid4().hex, phase="stage", before=before,
               targets={k: str(v) for k, v in targets.items()}, after={})
    save(journal, txn)
    try:
        for k, path in targets.items():
            safe(path)
            # Only newly created product directories need shared read/traverse access.
            previous = os.umask(0o022)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            finally:
                os.umask(previous)
            safe(path.parent)
            stage, backup = sidecars(path, txn["token"])
            if before[k] is not None:
                os.link(path, backup, follow_symlinks=False)
                require(os.path.samefile(path, backup), f"Invalid backup: {path}")
            mode = stat.S_IMODE(path.stat().st_mode) & 0o777 if before[k] else 0o644
            with sources[k].open("rb") as src, stage.open("xb") as dest:
                shutil.copyfileobj(src, dest, 4 * 1024**2)
                dest.flush()
                os.fchmod(dest.fileno(), mode)
                os.fsync(dest.fileno())
            staged = stamp(stage)
            require(staged[1] == expected[k], f"Staging checksum mismatch: {k}")
            txn["after"][k] = staged
        check_inputs()
        require(snapshot(targets) == before, "Destination changed during staging")
        txn["phase"] = "switch"
        save(journal, txn)
        for k, path in targets.items():
            stage, _ = sidecars(path, txn["token"])
            if before[k] is None:
                # A new path must never overwrite a file created by another writer.
                os.link(stage, path, follow_symlinks=False)
            else:
                require(signature(path)[:4] == before[k][0], f"Destination replaced: {path}")
                os.replace(stage, path)
        require(snapshot(targets) == txn["after"], "Final checksum mismatch")
        check_inputs()
        save(state/"published.json", dict(context=context, targets=txn["targets"],
                                           published=txn["after"], report=report))
    except BaseException:
        recover(targets, state, context)
        raise
    cleanup(targets, state, txn)
