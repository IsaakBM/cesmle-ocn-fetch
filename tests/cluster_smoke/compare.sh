#!/usr/bin/env bash
# Strict encoded-file equality, plus normalized provenance and manifest text.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
rm -f "$RUN/reports/PASS.txt"
verify_files
[[ -f $RUN/jobs.tsv && $(wc -l < "$RUN/jobs.tsv") -eq 8 ]] || die 'Expected eight recorded submissions'
ids=$(cut -f1 "$RUN/jobs.tsv" | paste -sd, -)
sacct -n -X -P -j "$ids" --format=JobIDRaw,State,ExitCode > "$RUN/reports/accounting.txt"
while IFS=$'\t' read -r id name; do
  awk -F'|' -v id="$id" '$1==id && $2=="COMPLETED" && $3=="0:0" {ok=1} END {exit !ok}' "$RUN/reports/accounting.txt" || die "Job $id ($name) has not completed successfully"
done < "$RUN/jobs.tsv"
for version in reference experimental; do
  (cd "$RUN/$version"; find . -type f \( -name '*.parquet' -o -name '*.tif' -o -name '*.provenance.json' -o -name geotiff_manifest.csv \) | LC_ALL=C sort) > "$RUN/reports/$version.files"
done
cmp "$RUN/reports/reference.files" "$RUN/reports/experimental.files"
[[ -s $RUN/reports/reference.files ]] || die 'No products found'
for family in layers pelagic; do
  for format in parquet geotiff; do
    if [[ $format == parquet ]]; then suffix=parquet; else suffix=tif; fi
    [[ $(find "$RUN/reference/${family}_${format}" -name "*.$suffix" -type f | wc -l) -ge 1 ]] || die "Missing $family/$format output"
  done
done
while IFS= read -r file; do
  left=$RUN/reference/$file; right=$RUN/experimental/$file
  case "$file" in
    *.parquet|*.tif)
      cmp "$left" "$right" || die "Encoded output differs: $file. Do not assume a scientific regression; inspect format metadata/encoding."
      [[ -f $left.provenance.json && -f $right.provenance.json ]] || die 'Missing provenance receipt'
      ;;
    *) normalize "$left" > "$RUN/reports/left.txt"; normalize "$right" > "$RUN/reports/right.txt"
       cmp "$RUN/reports/left.txt" "$RUN/reports/right.txt" ;;
  esac
done < "$RUN/reports/reference.files"
for family in layers pelagic; do
  [[ $(find "$RUN/reference/${family}_geotiff" -name geotiff_manifest.csv -type f | wc -l) -ge 1 ]] || die 'Missing GeoTIFF manifest'
done
echo 'PASS: product file lists and bytes match; provenance/manifests match after destination normalization.' | tee "$RUN/reports/PASS.txt"
