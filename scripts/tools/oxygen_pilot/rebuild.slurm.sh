#!/usr/bin/env bash
# ==============================================================================
#  Run one oxygen rebuild group per Slurm array task
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Process the five models sequentially on both output grids
#    - Validate one whole window by default and retain its checkpoints
#    - Enable replacement only when the operator supplies --apply
#
#  Required environment
#    O2_BUNDLE_SHA256    SHA-256 digest printed by the local packager
#    SLURM_SUBMIT_DIR    Private oxygen rebuild bundle under HOME
#    SLURM_ARRAY_TASK_ID Group index from plan.tsv
#
#  Options
#    --slots 1 or 2      Match the Slurm array concurrency limit
#    --apply             Allow publication after all validation checks
#
#  See docs/oxygen_rebuild.md before submitting or resuming a group.
# ==============================================================================

#SBATCH --job-name=o2-rebuild
#SBATCH --partition=grit_nodes
#SBATCH --array=0-0%1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=512G
#SBATCH --time=2-00:00:00
#SBATCH --exclude=hpc-09.grit.ucsb.edu,hpc-11.grit.ucsb.edu,hpc-17.grit.ucsb.edu
#SBATCH --no-requeue
#SBATCH --output=o2-rebuild-%A-%a.log

# ==============================================================================
# Private job environment and thread limits
# ==============================================================================
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?Submit from the prepared private bundle}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1

# ==============================================================================
# Run the selected group without submitting child jobs
# ==============================================================================
exec python3 -B -u rebuild.py run "${SLURM_ARRAY_TASK_ID:?Use a bounded array}" "$@"
