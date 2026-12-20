#!/usr/bin/env bash
#SBATCH --partition=grit_nodes
#SBATCH --job-name=o2-regional
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=16G
#SBATCH --time=08:00:00
#SBATCH --output=o2-regional-%j.log

# Run only from a separate checkout after the seasonal work is complete.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?Dedicated validation job required}"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
exec python3 -u scripts/tools/oxygen_pilot/regional.py --execute
