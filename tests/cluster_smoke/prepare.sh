#!/usr/bin/env bash
# Read completed inputs, subset with CDO, and preserve immutable code snapshots.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ ${2:-} == --completed ]] || die 'Confirm source jobs are complete with --completed'
[[ ! -e $RUN ]] || die 'Run already exists; choose a new RUN_NAME'
command -v cdo >/dev/null || die 'CDO is required'
[[ -x $EXPORT_PYTHON ]] || die 'Set EXPORT_PYTHON to your existing export environment'
[[ -d $KIT/code/reference && -d $KIT/code/experimental ]] || die 'Use the built bundle, containing code snapshots'
(cd "$KIT" && if command -v sha256sum >/dev/null; then sha256sum -c code.sha256; else shasum -a 256 -c code.sha256; fi) >/dev/null
mkdir -p "$BASE"
[[ $(realpath "$BASE") == "$BASE" ]] || die 'Test base resolves through a symlink'
mkdir -m 700 "$RUN"
mkdir "$RUN/inputs" "$RUN/reference" "$RUN/experimental" "$RUN/logs" "$RUN/reports" "$RUN/scratch"
cp -R "$KIT/code" "$RUN/code"
cp "$CONFIG" "$RUN/settings.sh"
for family in layers pelagic; do
  if [[ $family == layers ]]; then source_file=$LAYERS_FILE; box=$LAYERS_BOX; else source_file=$PELAGIC_FILE; box=$PELAGIC_BOX; fi
  [[ -f $source_file && ! -e $source_file.lock ]] || die "Missing or locked input: $source_file"
  source_file=$(realpath "$source_file")
  production_root=/home/SB5/ocean_downscaling_products_$family
  # Local fixtures live under the explicitly isolated test base, never production.
  if [[ ${SMOKE_BASE:-} == /private/tmp/* || ${SMOKE_BASE:-} == /tmp/* ]]; then production_root=$BASE/source_$family; fi
  case "$source_file" in "$production_root"/baseline/*.nc|"$production_root"/future/*.nc) ;; *) die "Input must be a curated $family product" ;; esac
  [[ $source_file != */cesm_f09_g16/* && $source_file != */legacy_downscaled_rcp85/* ]] || die 'Choose a current-production model'
  [[ $box =~ ^[0-9]+,[0-9]+,[0-9]+,[0-9]+$ ]] || die 'Use four one-based CDO box indices'
  IFS=, read -r x1 x2 y1 y2 <<< "$box"
  (( x1 > 0 && y1 > 0 && x2 >= x1 && y2 >= y1 && x2-x1 < 32 && y2-y1 < 32 )) || die 'Patch must be at most 32x32'
  relative=${source_file#"$production_root/"}
  [[ $(cdo -s ntime "$source_file") -eq 1 ]] || die 'Choose a single climatological field, not a time series'
  levels=$(cdo -s nlevel "$source_file")
  awk '{for(i=1;i<=NF;i++) if($i+0!=1) bad=1} END{exit bad}' <<< "$levels" || die 'Choose an already aggregated 2D file, not a 3D volume'
  sample=$RUN/inputs/$family/$relative
  mkdir -p "$(dirname "$sample")"
  before=$(hash_files "$source_file")
  cdo -L -O "selindexbox,$box" "$source_file" "$sample"
  [[ $before == "$(hash_files "$source_file")" && ! -e $source_file.lock ]] || die 'Source changed while sampling; abandon this run'
  counts=$(cdo -s output -fldcount "$sample")
  awk '{for(i=1;i<=NF;i++) if($i+0>0) found=1} END{exit !found}' <<< "$counts" || die 'Patch is entirely missing; select a wet box and a new run name'
  cdo -s sinfon "$sample" > "$RUN/reports/${family}_input.txt"
  printf '%s\t%s\t%s\n' "$family" "$box" "$source_file" >> "$RUN/reports/sources.tsv"
done
(cd "$RUN"; find code inputs -type f | LC_ALL=C sort | while IFS= read -r file; do hash_files "$file"; done; hash_files settings.sh) > "$RUN/checksums.sha256"
echo "Prepared: $RUN. No jobs submitted."
