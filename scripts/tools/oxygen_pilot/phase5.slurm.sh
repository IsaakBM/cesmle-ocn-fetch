#!/usr/bin/env bash
#SBATCH --partition=grit_nodes
#SBATCH --job-name=o2-phase5
#SBATCH --nodes=1
#SBATCH --nodelist=hpc-01.grit.ucsb.edu
#SBATCH --exclude=hpc-11.grit.ucsb.edu,hpc-17.grit.ucsb.edu
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=512G
#SBATCH --time=2-00:00:00
#SBATCH --no-requeue
#SBATCH --output=phase5-%j.log

# Only the private bundle is executable. No child submissions.
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?Private Phase 5 bundle required}"
: "${PHASE5_PREFLIGHT_SHA256:?Expected verified preflight fingerprint}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
exec python3 -B -u phase5.py --execute
