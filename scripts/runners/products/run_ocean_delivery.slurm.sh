#!/usr/bin/env bash
# ==============================================================================
#  Build a private ocean delivery catalogue in one allocation
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Run the same checkpointed delivery command as the local pilot
#    - Keep one or two isolated source workers within a single allocation
#
#  Submit from the repository root. See docs/ocean_delivery.md.
# ==============================================================================

#SBATCH --job-name=ocean-delivery
#SBATCH --partition=grit_nodes
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=512G
#SBATCH --time=2-00:00:00
#SBATCH --exclude=hpc-09.grit.ucsb.edu,hpc-11.grit.ucsb.edu,hpc-17.grit.ucsb.edu
#SBATCH --no-requeue
#SBATCH --output=ocean-delivery-%j.log

set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?Submit from the repository root}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
exec python3 -B -u scripts/tools/delivery/delivery.py run "$@"
