#!/usr/bin/env bash
#SBATCH --partition=grit_nodes
#SBATCH --job-name=o2-regional
#SBATCH --nodes=1
#SBATCH --nodelist=hpc-13.grit.ucsb.edu
#SBATCH --no-requeue
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=16G
#SBATCH --time=08:00:00
#SBATCH --output=o2-regional-%j.log

# Separate checkout, enforced seasonal exclusions and private local scratch.
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?Dedicated validation job required}"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
exec python3 -u scripts/tools/oxygen_pilot/regional.py --execute "$@"
