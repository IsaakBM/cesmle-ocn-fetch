#!/usr/bin/env bash
# ==============================================================================
#  Check the current GRIT node before oxygen recovery
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Diagnose the assigned host without starting a job or changing files
#    - Report independent failures before the full operations preflight
#
#  Usage from the private kit
#    bash operations/check_node.sh
# ==============================================================================

set -euo pipefail
cd "$(dirname "$0")/.."
sha256sum --quiet -c OPS_SHA256SUMS
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
host=$(hostname -s)
failed=0

check_node_item() {
    local label=$1
    shift
    if timeout 25 "$@"; then
        printf '[PASS ] %s\n' "$label"
    else
        printf '[FAIL ] %s\n' "$label" >&2
        failed=1
    fi
}

echo "[INFO ] Inspecting $host only. Capacity is not reserved."
check_node_item "Bash 5 and CDO" bash -c '((BASH_VERSINFO[0] >= 5)) && cdo -V'
check_node_item "Python dependencies" python3 -B -c 'import netCDF4, numpy, scipy, xarray'
check_node_item "rsync" rsync --version
check_node_item "Slurm state and configured capacity" python3 -B - "$host" <<'PYTHON'
import sys
from rebuild import EXCLUDED, p, require

host = sys.argv[1]
require(host.startswith("hpc-") and host not in EXCLUDED, "Excluded or unexpected node")
row = p.command("scontrol", "-o", "show", "node", p.command("hostname", "-f"))
values = dict(token.split("=", 1) for token in row.split() if "=" in token)
print({key: values.get(key) for key in ("NodeName", "State", "CPUTot", "CPUAlloc",
                                        "RealMemory", "AllocMem", "FreeMem")})
require(values["NodeName"].split(".")[0] == host, "Wrong host")
require(values["State"] in ("IDLE", "MIXED", "ALLOCATED"), "Check node state")
require(int(values["RealMemory"]) >= 524288 and int(values["CPUTot"]) >= 2, "Host too small")
PYTHON
check_node_item "SB5 inputs and free space" python3 -B - <<'PYTHON'
import shutil
from rebuild import check_sb5_mount, p, require

for name in ("downscaled", "reanalysis", "ipcc_esgf/monthly_1deg",
             "ocean_downscaling_products/future"):
    path = p.SB5 / name
    require(path.is_dir(), str(path))
    check_sb5_mount(path)
require(shutil.disk_usage(p.SB5).free > 32 * p.GIB, "Check SB5 capacity")
PYTHON
check_node_item "BeeGFS and retained group 8 workspace" python3 -B - <<'PYTHON'
import os
from pathlib import Path
from rebuild import cp, p, require

root = p.scratch_root()
pointer = Path.home() / ".oxygen-rebuild/group-008/workspace.json"
if os.path.lexists(pointer):
    saved = cp.load(pointer)
    path = Path(saved["path"])
    require(path.parent == root and path.name.startswith("oxygen-phase5-")
            and path.resolve(strict=True) == path and path.is_dir()
            and path.stat().st_ino == saved["inode"]
            and (path / ".ready").read_text() == saved["token"], "Wrong retained workspace")
    print("[KEEP ]", path)
else:
    require(not (pointer.parent / "validated.json").exists()
            or (pointer.parent / "published.json").exists(), "Missing workspace pointer")
    print("[INFO ] No retained group 8 pointer")
PYTHON
echo "[INFO ] Review available resources and quota. Run 01_check_grit.sh for full preflight."
exit "$failed"
