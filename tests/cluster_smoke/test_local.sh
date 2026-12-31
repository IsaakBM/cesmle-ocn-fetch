#!/usr/bin/env bash
# Local-only fixture test. sbatch and sacct below are stubs, not cluster commands.
set -euo pipefail
kit=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
python=${EXPORT_PYTHON:?Set EXPORT_PYTHON to the existing local exporter test environment}
work=$(mktemp -d /private/tmp/ocn-bash-check.XXXXXX)
trap 'rm -rf "$work"' EXIT
export SMOKE_BASE=$work/reorganization_smoke_test
mkdir -p "$SMOKE_BASE" "$work/kit" "$work/bin"
bash "$kit/build_bundle.sh" "$work/kit.tar.gz"
tar -xzf "$work/kit.tar.gz" -C "$work/kit"
awk 'BEGIN {
 print "netcdf fixture { dimensions: time=1; lat=64; lon=64;"
 print "variables: double time(time); time:units=\"days since 2000-01-01\";"
 print "double lat(lat); lat:units=\"degrees_north\"; double lon(lon); lon:units=\"degrees_east\";"
 print "float thetao(time,lat,lon); thetao:units=\"degC\"; thetao:_FillValue=-999.f;"
 print ":depth_bin_label=\"0000_0010m\"; data: time=0;"
 printf "lat="; for(i=0;i<64;i++) printf "%s%.2f", i?",":"", -20+i*.05; print ";"
 printf "lon="; for(i=0;i<64;i++) printf "%s%.2f", i?",":"", 100+i*.05; print ";"
 printf "thetao="; for(i=0;i<4096;i++) printf "%s%.3f", (i?",":""), ((i%100==0)?-999:(1+i*.001)); print ";}"
}' > "$work/fixture.cdl"
ncgen -o "$work/fixture.nc" "$work/fixture.cdl"
for family in layers pelagic; do
  folder=$SMOKE_BASE/source_$family/baseline/thetao/0p05
  mkdir -p "$folder"
  cp "$work/fixture.nc" "$folder/fixture_layer_0000_0010m.nc"
done
{
  printf 'RUN_NAME=run_01\n'
  printf 'LAYERS_FILE=%q\n' "$SMOKE_BASE/source_layers/baseline/thetao/0p05/fixture_layer_0000_0010m.nc"
  printf 'PELAGIC_FILE=%q\n' "$SMOKE_BASE/source_pelagic/baseline/thetao/0p05/fixture_layer_0000_0010m.nc"
  printf 'EXPORT_PYTHON=%q\n' "$python"
  printf 'LAYERS_BOX=1,32,1,32\nPELAGIC_BOX=1,32,1,32\n'
} > "$work/settings.sh"
cat > "$work/bin/sbatch" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
counter=$(dirname "$0")/counter
id=100
[[ ! -f $counter ]] || id=$(( $(cat "$counter") + 1 ))
echo "$id" > "$counter"
worker=${!#}
for arg in "$@"; do
  case "$arg" in
    --export=*) IFS=, read -ra settings <<< "${arg#--export=}"; for item in "${settings[@]:1}"; do export "$item"; done ;;
    --chdir=*) cwd=${arg#*=} ;;
    --output=*) log=${arg#*=}; log=${log//%j/$id} ;;
  esac
done
export SLURM_CPUS_PER_TASK=5
(cd "$cwd" && bash "$worker") > "$log" 2>&1 || { cat "$log" >&2; exit 1; }
echo "$id"
STUB
cat > "$work/bin/sacct" <<'STUB'
#!/usr/bin/env bash
while (( $# )); do
  if [[ $1 == -j ]]; then IFS=, read -ra ids <<< "$2"; break; fi
  shift
done
for id in "${ids[@]}"; do echo "$id|COMPLETED|0:0|"; done
STUB
chmod +x "$work/bin/sbatch" "$work/bin/sacct"
export PATH=$work/bin:$PATH
if SMOKE_BASE=/home/SB5/downscaled bash "$work/kit/prepare.sh" "$work/settings.sh" --completed >/dev/null 2>&1; then
  echo 'FAIL: production destination accepted' >&2; exit 1
fi
bash "$work/kit/prepare.sh" "$work/settings.sh" --completed
run=$SMOKE_BASE/run_01
bash "$work/kit/plan.sh" "$work/settings.sh"
[[ ! -e $work/bin/counter && ! -e $run/submission_started ]]
if bash "$work/kit/submit.sh" "$work/settings.sh" >/dev/null 2>&1; then echo 'FAIL: submitted without flag'; exit 1; fi
bash "$work/kit/submit.sh" "$work/settings.sh" --submit
bash "$work/kit/compare.sh" "$work/settings.sh"
[[ -s $run/reports/PASS.txt ]]
if bash "$work/kit/submit.sh" "$work/settings.sh" --submit >/dev/null 2>&1; then echo 'FAIL: duplicate submission'; exit 1; fi
receipt=$(find "$run/experimental" -name '*.provenance.json' | head -1)
echo 'changed' >> "$receipt"
if bash "$work/kit/compare.sh" "$work/settings.sh" >/dev/null 2>&1; then echo 'FAIL: changed receipt accepted'; exit 1; fi
[[ ! -e $run/reports/PASS.txt ]]
cmp "$work/fixture.nc" "$SMOKE_BASE/source_layers/baseline/thetao/0p05/fixture_layer_0000_0010m.nc"
cmp "$work/fixture.nc" "$SMOKE_BASE/source_pelagic/baseline/thetao/0p05/fixture_layer_0000_0010m.nc"
echo 'PASS: Bash/CDO fixture workflow, eight local exporter executions, isolation and failure guards.'
