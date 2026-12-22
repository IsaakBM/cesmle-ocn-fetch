#!/usr/bin/env bash
# ==============================================================================
#  Run a single private audit, figure extraction or export task
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Use the verified operations kit and private temporary storage
#    - Keep production trees read-only for all diagnostic jobs
#
#  Submit from the private kit. The first argument selects the operation.
#  See docs/oxygen_operations.md for command examples.
# ==============================================================================

#SBATCH --job-name=o2-review
#SBATCH --partition=grit_nodes
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=96G
#SBATCH --time=1-00:00:00
#SBATCH --exclude=hpc-09.grit.ucsb.edu,hpc-11.grit.ucsb.edu,hpc-17.grit.ucsb.edu
#SBATCH --no-requeue
#SBATCH --output=o2-review-%j.log

# ==============================================================================
# Private allocation
# ==============================================================================

set -euo pipefail
umask 077
cd "$SLURM_SUBMIT_DIR"
sha256sum --quiet -c OPS_SHA256SUMS
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 GDAL_PAM_ENABLED=NO
scratch="/home/hpc-scratch/$USER"
[[ "$(findmnt -n -o FSTYPE -T "$scratch")" == beegfs ]]
export TMPDIR
TMPDIR="$(mktemp -d "$scratch/o2-review-$SLURM_JOB_ID.XXXXXXXX")"
trap 'rmdir "$TMPDIR" 2>/dev/null || true' EXIT

# ==============================================================================
# Dispatch without child submissions
# ==============================================================================

task="$1"
shift
case "$task" in
  chlorophyll|time_audit|exports|figures)
    python3 -B -u "operations/$task.py" "$@"
    ;;
  *)
    echo "ERROR: Unknown operation" >&2
    exit 1
    ;;
esac
