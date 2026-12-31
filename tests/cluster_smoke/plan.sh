#!/usr/bin/env bash
# Execute the unchanged runners with mkdir/sbatch intercepted; save shell commands.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
verify_files
[[ ! -e $RUN/jobs && ! -e $RUN/submission_started ]] || die 'Plan exists; use a new run for a different plan'
mkdir "$RUN/jobs"
for family in layers pelagic; do
  for format in parquet geotiff; do
    for version in reference experimental; do
      name=${version}_${family}_${format}
      runner=$RUN/code/$version/scripts/runners/products/run_export_ocean_downscaling_products_${family}_to_${format}.sh
      # Run in a clean shell, so production environment overrides cannot leak in.
      env -i PATH="$PATH" HOME="$HOME" USER="${USER:-}" \
        LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" \
        SOURCE_ROOT="$RUN/inputs/$family" TARGET_ROOT="$RUN/$version/${family}_${format}" \
        RUN="$RUN" NAME="$name" VERSION="$version" EXPORT_PYTHON="$EXPORT_PYTHON" \
        bash -s "$runner" > "$RUN/logs/$name.plan.log" 2>&1 <<'PLAN'
set -euo pipefail
mkdir() { [[ $# == 2 && $1 == -p && $2 == /home/sandbox-sparc/cesmle-ocn-fetch/logs ]]; }
sbatch() {
  [[ ! -e $RUN/jobs/$NAME.sh ]] || { echo 'Expected only one job per runner' >&2; return 1; }
  printf '%s\n' "$@" > "$RUN/reports/$NAME.raw-arguments"
  local args=() arg worker=${!#}
  for arg in "${@:1:$#-1}"; do
    case "$arg" in --output=*|--error=*) ;; *) args+=("$arg") ;; esac
  done
  args+=("--output=$RUN/logs/${NAME}_%j.out" "--error=$RUN/logs/${NAME}_%j.err"
         "--chdir=$RUN/code/$VERSION" --mem=4G --time=00:10:00 --mail-type=NONE "$worker")
  {
    printf '#!/usr/bin/env bash\nset -euo pipefail\n'
    printf 'dependency=()\nif [[ -n ${PREVIOUS_JOB:-} ]]; then\n  [[ $PREVIOUS_JOB =~ ^[0-9]+$ ]] || exit 1\n  dependency=("--dependency=afterok:$PREVIOUS_JOB")\nfi\n'
    printf 'exec env -i '
    printf '%q ' "PATH=$PATH" "HOME=$HOME" "USER=$USER" "LD_LIBRARY_PATH=${LD_LIBRARY_PATH:-}"
    printf '%q ' "PARQUET_PYTHON=$EXPORT_PYTHON" "GEOTIFF_PYTHON=$EXPORT_PYTHON" "TMPDIR=$RUN/scratch/$NAME" "TMP_DIR=$RUN/scratch/$NAME"
    printf 'sbatch "${dependency[@]}" '
    printf '%q ' "${args[@]}"
    printf '\n'
  } > "$RUN/jobs/$NAME.sh"
  echo 12345
}
source "$1"
PLAN
      [[ -f $RUN/jobs/$name.sh ]] || die "No job planned for $name"
      normalize "$RUN/reports/$name.raw-arguments" > "$RUN/reports/$name.normalized"
    done
    cmp "$RUN/reports/reference_${family}_${format}.normalized" "$RUN/reports/experimental_${family}_${format}.normalized"
  done
done
(cd "$RUN"; for file in jobs/*.sh; do hash_files "$file"; done) >> "$RUN/checksums.sha256"
echo "PASS: runner arguments match; eight Bash job commands saved in $RUN/jobs. No jobs submitted."
