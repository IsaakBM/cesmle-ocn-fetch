#!/usr/bin/env bash
#SBATCH --partition=grit_nodes
#SBATCH --job-name=o2-global-trial
#SBATCH --nodes=1
#SBATCH --nodelist=hpc-11.grit.ucsb.edu
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=512G
#SBATCH --time=5-00:00:00
#SBATCH --no-requeue
#SBATCH --output=o2-global-trial-%j.log

# Single global whole-window trial. No child submissions or production publication.
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?Private validation checkout required}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
exec python3 -B -u scripts/tools/oxygen_pilot/global_trial.py --execute
