#!/usr/bin/env bash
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

# No child submissions. With no action argument this only validates one group.
set -euo pipefail
umask 077
cd "${SLURM_SUBMIT_DIR:?Submit from the prepared private bundle}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
exec python3 -B -u rebuild.py run "${SLURM_ARRAY_TASK_ID:?Use a bounded array}" "$@"
