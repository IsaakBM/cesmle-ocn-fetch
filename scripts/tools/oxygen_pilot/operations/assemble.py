#!/usr/bin/env python3
# ==============================================================================
#  Build and verify an offline oxygen operations kit
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Reproduce the pinned oxygen workers and package private audit tools
#    - Bundle unchanged export workers with a precision guard for CSV
#    - Include trial coverage and historical scores for comparisons
#
#  Usage from the oxygen pilot worktree
#    python3 scripts/tools/oxygen_pilot/operations/assemble.py <new_directory>
#
#  Packaging uses local Git history and sends no data.
# ==============================================================================

"""Assemble an operator kit without connecting to GRIT."""

import argparse
from pathlib import Path
import shutil
import tarfile
import os
import subprocess

from common import ROOT, HERE, PIN, KIT_NAME, b, cp, r, p, private_out, require
from exports import WORKERS

# ==============================================================================
# Reproducible script wrappers
# ==============================================================================


def wrapper(path, description, body):
    template = (HERE / "operations.slurm.sh").read_text()
    notice = template[template.index("#  This code") : template.index("#  Purpose:")]
    line = "# " + "=" * 78 + "\n"
    path.write_text(
        "#!/usr/bin/env bash\n"
        + line
        + "#  "
        + description
        + "\n#\n"
        + notice
        + "#  Purpose:\n#    - "
        + description
        + "\n"
        + line
        + '\nset -euo pipefail\numask 077\ncd "$(dirname "$0")"\n'
        + body
        + "\n"
    )
    subprocess.run(["bash", "-n", path], check=True)


def sums(folder, name):
    with (folder / name).open("x") as f:
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path != folder / name:
                f.write(f"{p.sha(path)}  {path.relative_to(folder)}\n")


# ==============================================================================
# Build from the worktree and require the existing production worker digest
# ==============================================================================


def prepare_workers(dest):
    for key, filename in WORKERS.items():
        body = (ROOT.parent / filename).read_text()
        if key == "csv":
            # Retain the writer's existing 1e-12 round-trip assertion for float32 inputs.
            old = "df.to_csv(candidate, index=False)"
            require(body.count(old) == 1, "Review CSV serialization")
            body = body.replace(old, 'df.to_csv(candidate, index=False, float_format="%.17g")')
        (dest / filename).write_text(body)


def assemble(out):
    repo = ROOT.parents[2]
    name = KIT_NAME
    kit = out / name
    r.package(kit)
    require(cp.digest(r.code(kit)) == PIN, "Rebuild changed. Review and repin before packaging.")
    with (kit / "plan.tsv").open("x") as f:
        for i, (s, w, t) in enumerate(b.GROUPS):
            print(i, s, w, t or "whole", file=f, sep="\t")
    sums(kit, "SHA256SUMS")
    ops = kit / "operations"
    ops.mkdir()
    for path in HERE.iterdir():
        if (
            path.suffix in (".py", ".sh")
            and path.name != "assemble.py"
            and not path.name.startswith("test_")
        ):
            shutil.copyfile(path, ops / path.name)
    (ops / "trial").mkdir()
    for grid in b.GRIDS:
        path = repo / "cache/oxygen-grit-1365755" / f"coverage-{grid}.csv"
        shutil.copyfile(path, ops / "trial" / path.name)
    shutil.copyfile(repo / "cache/oxygen_history/ensemble.csv", ops / "trial/ensemble.csv")
    (ops / "workers").mkdir()
    prepare_workers(ops / "workers")
    for doc in ("oxygen_rebuild.md", "oxygen_operations.md"):
        shutil.copyfile(repo / "docs" / doc, kit / doc)
    for filename, action in (
        ("01_check_grit", "check"),
        ("03_submit_validation", "submit 8"),
        ("04_submit_rebuild", "submit"),
        ("05_check_progress", "progress"),
        ("06_validate_production", "verify"),
    ):
        body = "sha256sum --quiet -c OPS_SHA256SUMS\n"
        if filename.startswith("03"):
            body += 'for arg in "$@"; do [[ "$arg" != --app* ]] || exit 2; done\n'
        wrapper(
            kit / (filename + ".sh"),
            filename[3:].replace("_", " ").capitalize(),
            body + "exec python3 -B operations/manage.py " + action + ' "$@"',
        )
    wrapper(
        kit / "07_submit_remaining.sh",
        "Preview or submit all remaining oxygen groups once",
        'sha256sum --quiet -c OPS_SHA256SUMS\nexec python3 -B operations/remaining.py launch "$@"',
    )
    # Derive the second entry point from the pinned launcher. Keep every
    # resource directive, node exclusion and thread limit identical.
    script = (kit / "rebuild.slurm.sh").read_text()
    line = 'exec python3 -B -u rebuild.py run "${SLURM_ARRAY_TASK_ID:?Use a bounded array}" "$@"'
    require(script.count(line) == 1, "Review the production launcher")
    entry = ops / "remaining.slurm.sh"
    entry.write_text(script.replace(line, 'exec python3 -B -u operations/remaining.py task "$@"'))
    subprocess.run(["bash", "-n", entry], check=True)
    sums(kit, "OPS_SHA256SUMS")
    archive = out / (name + ".tar.gz")
    with tarfile.open(archive, "x:gz") as tar:
        tar.add(kit, arcname=name)
    checksum = p.sha(archive)
    (out / "archive.sha256").write_text(checksum + "  " + archive.name + "\n")
    # A single SSH connection stages a new private directory. No overwrite or submission.
    command = """set -eu
umask 077
cd "$HOME"
test ! -e NAME && test ! -L NAME || exit 1
tmp=$(mktemp -d "$HOME/.oxygen-install.XXXXXXXX")
cat > "$tmp/package.tar.gz"
echo "DIGEST  $tmp/package.tar.gz" | sha256sum -c -
tar -xzf "$tmp/package.tar.gz" -C "$tmp"
(cd "$tmp/NAME" && sha256sum --quiet -c OPS_SHA256SUMS)
mv -Tn "$tmp/NAME" "$HOME/NAME"
test ! -d "$tmp/NAME"
rm -- "$tmp/package.tar.gz"
rmdir "$tmp"
echo "Installed $HOME/NAME"
""".replace("NAME", name).replace("DIGEST", checksum)
    wrapper(
        out / "02_prepare_production.sh",
        "Install the verified private kit from the Mac in one SSH session",
        "shasum -a 256 -c archive.sha256\n"
        + 'if [[ "$#" != 1 || "$1" != --transfer ]]; then echo "[PREVIEW] Add --transfer to install on GRIT"; exit 0; fi\n'
        + "ssh -T -o BatchMode=yes -o ConnectionAttempts=1 -o ConnectTimeout=15 grit '"
        + command
        + "' < "
        + archive.name,
    )
    print("[DONE ]", archive, checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    os.umask(0o077)
    assemble(private_out(parser.parse_args().out.resolve()))
