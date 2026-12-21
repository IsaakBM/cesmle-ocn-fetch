#!/usr/bin/env bash
# ==============================================================================
#  Generic delta builder from climatology files
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Read one baseline climatology file and one future climatology file
#    - Compute future minus baseline delta
#    - Optionally regrid the resulting delta to a target lon/lat grid
#    - Write one delta product per baseline/future file pair
#
#  Intended to be run on Slurm-based HPC systems.
# ==============================================================================

#SBATCH -p grit_nodes
#SBATCH --job-name=delta_clim
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=128G
#SBATCH -t 5-00:00:00
#SBATCH --mail-type=END,FAIL
#SBATCH --mail-user=ibrito@ucsb.edu
#SBATCH --output=/home/sandbox-sparc/cesmle-ocn-fetch/logs/delta_clim_%j.out
#SBATCH --error=/home/sandbox-sparc/cesmle-ocn-fetch/logs/delta_clim_%j.err
#SBATCH --chdir=/home/sandbox-sparc/cesmle-ocn-fetch

set -euo pipefail

# Shared climatology pair orchestration. Sourcing this existing worker defines only
# the helper; scientific delta execution below is reserved for direct runs.
climatology_pair_batch() {
  python3 - "$@" <<'PY_DELTA_BATCH'
from contextlib import ExitStack
import errno
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

import netCDF4 as nc

env = os.environ.copy()
addition = len(sys.argv) > 2 and sys.argv[2] == 'addition'
if addition:
    env.update(FUTURE_FILE=env['ANOMALY_FILE'],
               DELTA_SCRATCH_ROOT=env['ADD_SCRATCH_ROOT'],
               REGRID_DELTA=env['REGRID_OUTPUT'], GRIDFILE=env.get('REGRID_GRIDFILE', ''))
mode = env['CLIMATOLOGY_MODE']
period_field = {'monthly': 'month', 'seasonal': 'season'}.get(mode)
season_months = {'DJF': (12, 2), 'MAM': (3, 5), 'JJA': (6, 8), 'SON': (9, 11)}
tokens = {'monthly': [f'{month:02d}' for month in range(1, 13)],
          'seasonal': tuple(season_months)}.get(mode, ('',))
placeholder = '{' + str(period_field) + '}'
scratch = env['DELTA_SCRATCH_ROOT']
if period_field and not scratch:
    raise SystemExit(f'ERROR: {mode.title()} deltas require DELTA_SCRATCH_ROOT')
root = Path(scratch).resolve()
root.mkdir(parents=True, exist_ok=True)
input_keys = ['BASELINE_FILE', 'FUTURE_FILE']
if addition and env.get('COASTAL_MASK_FILE'):
    input_keys.append('COASTAL_MASK_FILE')
if period_field and any(placeholder not in env[key] for key in input_keys):
    raise SystemExit(f'ERROR: {mode.title()} input templates must contain {placeholder}')

def signatures_of(paths):
    # Detect replacement even if the replacement preserves length and mtime.
    return [(st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) for st in (p.stat() for p in paths)]


pairs = []
for token in tokens:
    paths = [Path(env[key].replace(placeholder, token)).resolve() for key in input_keys]
    future_dates = {}
    for index, (path, tag) in enumerate(zip(paths, (env['BASELINE_TAG'], env['FUTURE_TAG'], env['BASELINE_TAG']))):
        if not path.is_file():
            raise SystemExit(f'ERROR: Missing delta input: {path}')
        with nc.Dataset(path) as ds:
            variable = env.get('COASTAL_MASK_VAR') or env['VAR'] if index == 2 else env['VAR']
            if variable not in ds.variables:
                raise SystemExit(f'ERROR: Missing variable in {path}')
            if addition and index == 1 and variable == "o2" and "o2_model_historical" not in ds.variables:
                raise SystemExit(f"ERROR: Regenerate oxygen delta with o2_model_historical: {path}")
            if period_field:
                import calendar
                import datetime as dt
                import numpy as np
                a, b = map(int, tag.split('-'))
                years = b - a + 1
                start_year = a
                count = years
                if mode == 'monthly':
                    first_month = last_month = int(token)
                    matches = int(getattr(ds, 'climatology_month', 0)) == first_month
                else:
                    first_month, last_month = season_months[token]
                    start_year -= token == 'DJF'
                    count *= 3
                    matches = (getattr(ds, 'climatology_season', '') == token
                               and int(getattr(ds, 'climatology_season_years', 0)) == years
                               and bool(getattr(ds, 'climatology_weighting', '')))
                other_period = 'climatology_season' if mode == 'monthly' else 'climatology_month'
                if (hasattr(ds, other_period) or getattr(ds, 'climatology_product_type', '') != mode or not matches
                        or int(getattr(ds, 'climatology_selected_timesteps', 0)) != count):
                    raise SystemExit(f'ERROR: {mode.title()} product/{period_field}/count mismatch: {path}')
                start = dt.datetime(start_year, first_month, 1)
                end = dt.datetime(b, last_month, calendar.monthrange(b, last_month)[1])
                start_text, end_text = start.date().isoformat(), end.date().isoformat()
                if ds.climatology_window_start != start_text or ds.climatology_window_end != end_text:
                    raise SystemExit(f'ERROR: {mode.title()} window mismatch: {path}')
                if index == 1:
                    future_dates.update(OUTPUT_TIME_START=start_text, OUTPUT_TIME_END=end_text)
                time, bounds = ds.variables['time'], ds.variables['time_bnds']
                if (time.shape != (1,) or bounds.shape != (1, 2)
                        or time.climatology != 'time_bnds' or time.units != bounds.units
                        or time.calendar != bounds.calendar or time.calendar != 'proleptic_gregorian'):
                    raise SystemExit(f'ERROR: Invalid {mode} time encoding: {path}')
                np.testing.assert_allclose(bounds[:], nc.date2num([[start, end]], time.units, time.calendar),
                                           rtol=0, atol=1e-8)
                midpoint = start + dt.timedelta(days=(end - start).days // 2)
                np.testing.assert_allclose(time[:], nc.date2num([midpoint], time.units, time.calendar),
                                           rtol=0, atol=1e-8)
    signatures = signatures_of(paths)
    pairs.append((token, paths, signatures, future_dates))

out = Path(env['OUT_DIR']).resolve()
out.mkdir(parents=True, exist_ok=True)
stem = f"{env['OUT_PREFIX']}_delta_{env['FUTURE_TAG']}_minus_{env['BASELINE_TAG']}"
if addition:
    stem = f"{env['OUT_PREFIX']}_downscaled_{env['FUTURE_TAG']}_minus_{env['BASELINE_TAG']}"
lock = out / f'.{stem}.lock'
try:
    lock.mkdir()
except FileExistsError:
    raise SystemExit(f'ERROR: Delta outputs locked: {lock}; confirm the previous job stopped before removing a stale lock')
child = None
def run(command, **kwargs):
    global child
    child = subprocess.Popen(command, start_new_session=True, **kwargs)
    status = child.wait()
    child = None
    if status:
        raise subprocess.CalledProcessError(status, command)

def stop(signum, frame):
    if child is not None and child.poll() is None:
        os.killpg(child.pid, signal.SIGTERM)
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
    raise SystemExit(128 + signum)

signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)

def validate_period_product(path, baseline, future, mask_source=None):
    """Reject metadata loss before any native/remapped file is published."""
    if not period_field:
        return
    import numpy as np
    with nc.Dataset(path) as result, nc.Dataset(future) as reference, nc.Dataset(baseline) as historical:
        keys = ['climatology_product_type', f'climatology_{period_field}', 'climatology_selected_timesteps',
                'climatology_window_start', 'climatology_window_end']
        if mode == 'seasonal':
            keys.extend(('climatology_season_years', 'climatology_weighting'))
        for key in keys:
            if str(getattr(result, key, '')) != str(getattr(reference, key, '')):
                raise ValueError(f'{mode.title()} output metadata mismatch: {key}: {path}')
        if any(k == 'time_bounds' or k.startswith(('climatology_bnds', 'time_bnds_'))
               for k in result.variables):
            raise ValueError(f'Detached climatology bounds in {path}')
        time, bounds = result.variables['time'], result.variables['time_bnds']
        ref_time, ref_bounds = reference.variables['time'], reference.variables['time_bnds']
        if (time.shape != (1,) or bounds.shape != (1, 2) or time.climatology != 'time_bnds'
                or time.dimensions != ref_time.dimensions or bounds.dimensions != ref_bounds.dimensions
                or getattr(time, 'bounds', None) is not None
                or time.units != bounds.units or time.units != ref_time.units
                or time.calendar != bounds.calendar or time.calendar != ref_time.calendar):
            raise ValueError(f'{mode.title()} output time encoding mismatch: {path}')
        np.testing.assert_array_equal(time[:], ref_time[:])
        np.testing.assert_array_equal(bounds[:], ref_bounds[:])
        field = result.variables[env['VAR']]
        expected_units = (getattr(historical.variables[env['VAR']], 'units', '') if addition else
                          '1' if env.get('DELTA_MODE') == 'log_ratio' else
                          getattr(reference.variables[env['VAR']], 'units', ''))
        if not expected_units or getattr(field, 'units', '') != expected_units:
            raise ValueError(f'{mode.title()} output scientific units mismatch: {path}')
        if env["VAR"] == "o2":
            companion = "o2_fractional_applied" if addition else "o2_model_historical"
            if companion not in result.variables or result[companion].dimensions != field.dimensions:
                raise ValueError(f"Missing or misaligned {companion}: {path}")
        mode_key = 'anomaly_mode' if addition else 'delta_mode'
        if getattr(field, mode_key, '') != env.get('ANOMALY_MODE' if addition else 'DELTA_MODE', 'additive'):
            raise ValueError(f'{mode.title()} output calculation-mode annotation mismatch: {path}')
        provenance = 'downscaling' if addition else 'delta'
        future_key = 'anomaly' if addition else 'future'
        for key, expected in ((f'{provenance}_baseline_file', baseline),
                              (f'{provenance}_{future_key}_file', future)):
            if getattr(result, key, '') != str(expected):
                raise ValueError(f'{mode.title()} output provenance mismatch: {key}: {path}')
        if addition:
            if getattr(result, 'downscaling_coastal_mask_file', '') != (str(mask_source) if mask_source else ''):
                raise ValueError(f'{mode.title()} output mask provenance mismatch: {path}')
        log_ratio = env.get('ANOMALY_MODE' if addition else 'DELTA_MODE') == 'log_ratio'
        if log_ratio:
            mask = f'{env["VAR"]}_log_ratio_qc_valid'
            if (getattr(result, 'log_ratio_qc_mask_variable', '') != mask
                    or mask not in result.variables or result.variables[mask].shape != field.shape):
                raise ValueError(f'{mode.title()} output QC linkage mismatch: {path}')

try:
    for token, paths, signatures, future_dates in pairs:
        if signatures != signatures_of(paths):
            raise SystemExit('ERROR: Delta sources changed after preflight')
        # Include the high-resolution target and QC/remapping intermediates in
        # a conservative per-pair space estimate. Never hold twelve HD fields.
        with nc.Dataset(paths[1]) as ds:
            field = ds.variables[env['VAR']]
            cells = field.size
            levels = 1
            for dimension in field.dimensions:
                if dimension not in ('time', 'lat', 'lon', 'latitude', 'longitude', 'x', 'y'):
                    levels *= len(ds.dimensions[dimension])
        if addition:
            with nc.Dataset(paths[0]) as ds:
                cells = max(cells, ds.variables[env['VAR']].size)
        if env['REGRID_DELTA'] == 'yes':
            grid = {}
            for line in Path(env['GRIDFILE']).read_text().splitlines():
                key, sep, value = line.partition('=')
                if sep and key.strip() in ('gridsize', 'xsize', 'ysize'):
                    grid[key.strip()] = int(value.strip())
            target_cells = grid.get('gridsize', grid.get('xsize', 0) * grid.get('ysize', 0))
            if not target_cells:
                raise SystemExit('ERROR: Cannot estimate target grid size for scratch')
            cells = max(cells, target_cells * levels)
        required = cells * 8 * 8 + 10 * 1024**3
        available = shutil.disk_usage(root).free
        print(f'[SPACE] required={required} available={available}', flush=True)
        if available < required:
            raise SystemExit('ERROR: Insufficient delta scratch space')
        with tempfile.TemporaryDirectory(prefix='delta_', dir=root) as work_text:
            work = Path(work_text)
            job_env = dict(env, CLIMATOLOGY_MODE='whole', DELTA_SCRATCH_ROOT='',
                           DELTA_MONTH=token if mode == 'monthly' else '',
                           DELTA_SEASON=token if mode == 'seasonal' else '', OUT_DIR=str(work/'native'),
                           REGRID_OUT_DIR=str(work/'regrid'), TMP_DIR=str(work/'tmp'),
                           OUT_PREFIX=env['OUT_PREFIX'] + (f'_{period_field}_{token}' if token else ''))
            for role, path in zip(('BASELINE', 'FUTURE', 'MASK'), paths):
                # The workers open source NetCDFs read-only. Only intermediates
                # and new products need space in the private workspace.
                job_env[f'{role}_FILE'] = str(path)
                job_env[f'DELTA_{role}_SOURCE'] = str(path)
            if addition:
                job_env.update(ADD_SCRATCH_ROOT='', ADD_MONTH=job_env['DELTA_MONTH'],
                               ADD_SEASON=job_env['DELTA_SEASON'],
                               ANOMALY_FILE=job_env['FUTURE_FILE'],
                               ADD_BASELINE_SOURCE=str(paths[0]), ADD_ANOMALY_SOURCE=str(paths[1]),
                               ADD_COASTAL_MASK_SOURCE='')
                if len(paths) == 3:
                    job_env['COASTAL_MASK_FILE'] = job_env['MASK_FILE']
                    job_env['ADD_COASTAL_MASK_SOURCE'] = str(paths[2])
                job_env.update(future_dates)
                for key, flag in (('ANOMALY_GRIDFILE', 'REMAP_ANOMALY_TO_BASELINE'),
                                  ('REGRID_GRIDFILE', 'REGRID_OUTPUT')):
                    if env.get(flag) == 'yes':
                        shutil.copyfile(env[key], work/f'{key}.txt')
                        job_env[key] = str(work/f'{key}.txt')
            if env['REGRID_DELTA'] == 'yes':
                shutil.copyfile(env['GRIDFILE'], work/'grid.txt')
                job_env['GRIDFILE'] = str(work/'grid.txt')
            print(f'[CALCULATE] {period_field or "window"}={token or "whole"}', flush=True)
            run(['bash', sys.argv[1]], env=job_env)
            if signatures != signatures_of(paths):
                raise SystemExit('ERROR: Delta sources changed during calculation')
            destinations = [(work/'native', out)]
            if env['REGRID_DELTA'] == 'yes':
                destinations.append((work/'regrid', Path(env['REGRID_OUT_DIR']).resolve()))
            products_to_publish = []
            for source_dir, destination_dir in destinations:
                products = list(source_dir.glob('*.nc'))
                if len(products) != 1:
                    raise SystemExit(f'ERROR: Expected exactly one delta in {source_dir}')
                product = products[0]
                validate_period_product(product, paths[0], paths[1], paths[2] if len(paths) == 3 else None)
                products_to_publish.append((product, destination_dir))
            # Stage both grids before replacing either accepted product. A
            # rename avoids a second full write unless scratch is on another mount.
            with ExitStack() as stack:
                ready = []
                for product, destination_dir in products_to_publish:
                    destination_dir.mkdir(parents=True, exist_ok=True)
                    publish = stack.enter_context(tempfile.TemporaryDirectory(
                        prefix='.delta_publish_', dir=destination_dir))
                    staged = Path(publish)/product.name
                    size = product.stat().st_size
                    with nc.Dataset(product) as original:
                        shape = original.variables[env['VAR']].shape
                    try:
                        os.replace(product, staged)
                    except OSError as exc:
                        if exc.errno != errno.EXDEV:
                            raise
                        run(['rsync', '-t', '--', str(product), str(staged)])
                    if staged.stat().st_size != size:
                        raise SystemExit('ERROR: Delta copy-back size mismatch')
                    with nc.Dataset(staged) as ds:
                        if ds.variables[env['VAR']].shape != shape:
                            raise SystemExit('ERROR: Delta copy-back shape mismatch')
                    validate_period_product(staged, paths[0], paths[1], paths[2] if len(paths) == 3 else None)
                    ready.append((staged, destination_dir/product.name))
                if signatures != signatures_of(paths):
                    raise SystemExit('ERROR: Delta sources changed during staging')
                for staged, destination in ready:
                    os.replace(staged, destination)
                    print(f'[PUBLISHED] {destination}', flush=True)
finally:
    lock.rmdir()
print(f'All {len(pairs)} delta pairs completed for VAR={env["VAR"]}', flush=True)
PY_DELTA_BATCH
}
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  return 0
fi

# ==============================================================================
# Required env vars (passed at sbatch time)
#   DATASET_LABEL   : short dataset label for logs/messages
#   VAR             : variable to process
#   BASELINE_FILE   : baseline climatology file
#   FUTURE_FILE     : future climatology file
#   OUT_DIR         : directory where delta outputs will be written
#
# Optional env vars
#   TMP_DIR           : temp directory (default: <OUT_DIR>/tmp_delta)
#   FUTURE_TAG        : label for the future window (default: future)
#   BASELINE_TAG      : label for the baseline window (default: baseline)
#   OUT_PREFIX        : output prefix (default: <DATASET_LABEL>_<VAR>)
#   DELTA_MODE        : additive | log_ratio (default: additive)
#   LOG_RATIO_FLOOR   : optional positive floor for log_ratio inputs
#                       (default: 0)
#   LOG_RATIO_INVALID_POLICY
#                     : missing | no_change for invalid/floored log_ratio cells
#                       (default: missing)
#   LOG_RATIO_MIN_FACTOR
#                     : optional inclusive lower bound for exp(log_ratio)
#                       (default: 0, no lower-factor rejection)
#   LOG_RATIO_MAX_FACTOR
#                     : optional inclusive upper bound for exp(log_ratio)
#                       (default: inf, no upper-factor rejection)
#   REGRID_DELTA      : yes | no (default: no)
#   GRIDFILE          : target grid file when REGRID_DELTA=yes
#   METHOD            : CDO remapping method (default: remapbil)
#   REGRID_OUT_DIR    : output dir for regridded deltas
#                       (default: <OUT_DIR>/regridded)
#   REGRID_SUFFIX     : suffix for regridded deltas
#                       (default: <gridfile basename>)
#   CLIMATOLOGY_MODE  : whole | monthly | seasonal (default: whole). Input templates
#                       use {month} (01..12) or {season} (DJF, MAM, JJA, SON)
#   DELTA_SCRATCH_ROOT: private workspaces under this root; required for monthly and seasonal modes
# ==============================================================================
DATASET_LABEL="${DATASET_LABEL:-dataset}"
VAR="${VAR:-}"
if [[ "$VAR" == o2 ]]; then
  # SLURM may execute a spooled copy of the worker from the repository root.
  oxygen_dir="$(dirname "${BASH_SOURCE[0]}")"
  [[ -f "$oxygen_dir/oxygen_transfer.py" ]] || oxygen_dir="$PWD/scripts/core"
  export PYTHONPATH="$oxygen_dir${PYTHONPATH:+:$PYTHONPATH}"
fi
BASELINE_FILE="${BASELINE_FILE:-}"
FUTURE_FILE="${FUTURE_FILE:-}"
OUT_DIR="${OUT_DIR:-}"

TMP_DIR="${TMP_DIR:-}"
FUTURE_TAG="${FUTURE_TAG:-future}"
BASELINE_TAG="${BASELINE_TAG:-baseline}"
OUT_PREFIX="${OUT_PREFIX:-}"
DELTA_MODE="${DELTA_MODE:-additive}"
LOG_RATIO_FLOOR="${LOG_RATIO_FLOOR:-0}"
LOG_RATIO_INVALID_POLICY="${LOG_RATIO_INVALID_POLICY:-missing}"
LOG_RATIO_MIN_FACTOR="${LOG_RATIO_MIN_FACTOR:-0}"
LOG_RATIO_MAX_FACTOR="${LOG_RATIO_MAX_FACTOR:-inf}"
REGRID_DELTA="${REGRID_DELTA:-no}"
GRIDFILE="${GRIDFILE:-}"
METHOD="${METHOD:-remapbil}"
REGRID_OUT_DIR="${REGRID_OUT_DIR:-}"
REGRID_SUFFIX="${REGRID_SUFFIX:-}"
# Monthly and seasonal modes accept exact templates with {month} or {season}.
# One Slurm job processes twelve pairs sequentially; whole remains compatible.
CLIMATOLOGY_MODE="${CLIMATOLOGY_MODE:-whole}"
DELTA_SCRATCH_ROOT="${DELTA_SCRATCH_ROOT:-}"
DELTA_MONTH="${DELTA_MONTH:-}"
DELTA_SEASON="${DELTA_SEASON:-}"
if [[ "$CLIMATOLOGY_MODE" != whole && "$CLIMATOLOGY_MODE" != monthly && "$CLIMATOLOGY_MODE" != seasonal ]]; then
  echo "ERROR: Delta CLIMATOLOGY_MODE must be whole, monthly or seasonal" >&2
  exit 1
fi

if [[ -z "$VAR" || -z "$BASELINE_FILE" || -z "$FUTURE_FILE" || -z "$OUT_DIR" ]]; then
  echo "ERROR: Missing required environment variables."
  echo "Required: VAR, BASELINE_FILE, FUTURE_FILE, OUT_DIR"
  echo "Optional: DATASET_LABEL, TMP_DIR, FUTURE_TAG, BASELINE_TAG, OUT_PREFIX, DELTA_MODE, REGRID_DELTA, GRIDFILE, METHOD, REGRID_OUT_DIR, REGRID_SUFFIX"
  exit 1
fi

if [[ "$CLIMATOLOGY_MODE" == whole && ! -f "$BASELINE_FILE" ]]; then
  echo "ERROR: Baseline file not found: ${BASELINE_FILE}"
  exit 1
fi

if [[ "$CLIMATOLOGY_MODE" == whole && ! -f "$FUTURE_FILE" ]]; then
  echo "ERROR: Future file not found: ${FUTURE_FILE}"
  exit 1
fi

if [[ "$REGRID_DELTA" != "yes" && "$REGRID_DELTA" != "no" ]]; then
  echo "ERROR: REGRID_DELTA must be one of: yes, no"
  exit 1
fi

if [[ "$DELTA_MODE" != "additive" && "$DELTA_MODE" != "log_ratio" ]]; then
  echo "ERROR: DELTA_MODE must be one of: additive, log_ratio"
  exit 1
fi

if [[ "$LOG_RATIO_INVALID_POLICY" != "missing" && "$LOG_RATIO_INVALID_POLICY" != "no_change" ]]; then
  echo "ERROR: LOG_RATIO_INVALID_POLICY must be one of: missing, no_change"
  exit 1
fi

if [[ "$REGRID_DELTA" == "yes" && ! -f "$GRIDFILE" ]]; then
  echo "ERROR: GRIDFILE must exist when REGRID_DELTA=yes"
  exit 1
fi

if [[ -z "$TMP_DIR" ]]; then
  TMP_DIR="${OUT_DIR}/tmp_delta"
fi

if [[ -z "$OUT_PREFIX" ]]; then
  OUT_PREFIX="${DATASET_LABEL}_${VAR}"
fi

if [[ "$REGRID_DELTA" == "yes" ]]; then
  if [[ -z "$REGRID_OUT_DIR" ]]; then
    REGRID_OUT_DIR="${OUT_DIR}/regridded"
  fi
  if [[ -z "$REGRID_SUFFIX" ]]; then
    REGRID_SUFFIX="$(basename "$GRIDFILE" .txt)"
  fi
fi

if [[ "$CLIMATOLOGY_MODE" != whole || -n "$DELTA_SCRATCH_ROOT" ]]; then
  # Keep orchestration here rather than introducing a second scientific worker.
  # Re-enter this same file (including Slurm's spooled copy) for each pair.
  export VAR BASELINE_FILE FUTURE_FILE OUT_DIR TMP_DIR OUT_PREFIX FUTURE_TAG BASELINE_TAG
  export CLIMATOLOGY_MODE DELTA_SCRATCH_ROOT REGRID_DELTA REGRID_OUT_DIR GRIDFILE
  export DELTA_MODE LOG_RATIO_FLOOR LOG_RATIO_INVALID_POLICY LOG_RATIO_MIN_FACTOR LOG_RATIO_MAX_FACTOR
  export METHOD REGRID_SUFFIX DATASET_LABEL
  climatology_pair_batch "$0" delta
  exit "$?"
fi

mkdir -p "${OUT_DIR}" "${TMP_DIR}"
if [[ "$REGRID_DELTA" == "yes" ]]; then
  mkdir -p "${REGRID_OUT_DIR}"
fi

echo "============================================================"
echo "Starting climatology delta processing"
echo "DATASET LABEL   : ${DATASET_LABEL}"
echo "VAR             : ${VAR}"
echo "BASELINE FILE   : ${BASELINE_FILE}"
echo "FUTURE FILE     : ${FUTURE_FILE}"
echo "OUT DIR         : ${OUT_DIR}"
echo "TMP DIR         : ${TMP_DIR}"
echo "BASELINE TAG    : ${BASELINE_TAG}"
echo "FUTURE TAG      : ${FUTURE_TAG}"
echo "OUT PREFIX      : ${OUT_PREFIX}"
echo "DELTA MODE      : ${DELTA_MODE}"
if [[ "$DELTA_MODE" == "log_ratio" ]]; then
  echo "LOG RATIO FLOOR : ${LOG_RATIO_FLOOR}"
  echo "LOG RATIO POLICY: ${LOG_RATIO_INVALID_POLICY}"
  echo "LOG RATIO FACTOR: ${LOG_RATIO_MIN_FACTOR} to ${LOG_RATIO_MAX_FACTOR}"
fi
echo "REGRID DELTA    : ${REGRID_DELTA}"
if [[ "$REGRID_DELTA" == "yes" ]]; then
  echo "GRIDFILE        : ${GRIDFILE}"
  echo "METHOD          : ${METHOD}"
  echo "REGRID OUT DIR  : ${REGRID_OUT_DIR}"
  echo "REGRID SUFFIX   : ${REGRID_SUFFIX}"
fi
echo "============================================================"

DELTA_FILE="${OUT_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}.nc"
TMP_DELTA="${TMP_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}.tmp.nc"

# ------------------------------------------------------------------------------
# Validate spatial identity for both additive and log-ratio calculations.
# Historical/future climatology dates intentionally differ; spatial positions must
# match exactly. Validate before replacing any accepted delta output.
# ------------------------------------------------------------------------------
python3 - "${BASELINE_FILE}" "${FUTURE_FILE}" "${VAR}" <<'PY_SPATIAL_CHECK'
import sys
import numpy as np
import xarray as xr

def validate_spatial_coordinates(reference, candidate, label, allow_broadcast=False):
    """Check locations before positional arithmetic; climatology time may differ."""
    ref_dims = set(reference.dims) - {"time"}
    other_dims = set(candidate.dims) - {"time"}
    if other_dims - ref_dims or (not allow_broadcast and ref_dims != other_dims):
        raise ValueError(f"{label}: spatial dimensions differ: {reference.dims} vs {candidate.dims}")
    for dim in other_dims:
        if reference.sizes[dim] != candidate.sizes[dim]:
            raise ValueError(f"{label}: size mismatch for {dim}")
        if dim not in reference.coords or dim not in candidate.coords:
            raise ValueError(f"{label}: missing coordinate for spatial dimension {dim}")
    # Compare dimension coordinates and auxiliary latitude/longitude coordinates.
    # Restrict a broadcast mask to the dimensions it actually supplies.
    names = {name for array in (reference, candidate) for name, coord in array.coords.items()
             if coord.dims and "time" not in coord.dims and set(coord.dims) <= other_dims}
    for name in sorted(names):
        if name not in reference.coords or name not in candidate.coords:
            raise ValueError(f"{label}: spatial coordinate {name} is missing in one input")
        left, right = reference.coords[name], candidate.coords[name]
        if set(left.dims) != set(right.dims):
            raise ValueError(f"{label}: coordinate dimensions differ for {name}")
        right = right.transpose(*left.dims)
        if not np.array_equal(left.values, right.values):
            raise ValueError(f"{label}: coordinate values/order differ for {name}; verify the prepared grids")
        for attribute in ("units", "positive"):
            if left.attrs.get(attribute, "") != right.attrs.get(attribute, ""):
                raise ValueError(f"{label}: {attribute} differs for {name}; no automatic conversion is performed")
    for array in (reference, candidate):
        if "time" in array.dims and array.sizes["time"] != 1:
            raise ValueError(f"{label}: expected singleton climatology time")

with xr.open_dataset(sys.argv[1]) as baseline, xr.open_dataset(sys.argv[2]) as future:
    variable = sys.argv[3]
    if variable not in baseline or variable not in future:
        raise SystemExit(f"ERROR: Requested variable {variable} missing from a delta input")
    validate_spatial_coordinates(baseline[variable], future[variable], "baseline/future")
    if baseline[variable].attrs.get('units', '') != future[variable].attrs.get('units', ''):
        raise SystemExit('ERROR: Baseline/future scientific units differ; no automatic conversion is performed')
print("SPATIAL CHECK: PASS (baseline/future)")
PY_SPATIAL_CHECK

# CDO arithmetic/remapping may drop climatology linkage or bounds. Restore the
# future product's exact serialized time record after each scientific operation.
finalize_delta() {
  python3 - "$1" "$FUTURE_FILE" "$VAR" "$DELTA_MODE" \
    "${DELTA_BASELINE_SOURCE:-$BASELINE_FILE}" "${DELTA_FUTURE_SOURCE:-$FUTURE_FILE}" \
    "$BASELINE_TAG" "$FUTURE_TAG" "$DELTA_MONTH" "$DELTA_SEASON" "$BASELINE_FILE" "$TMP_DELTA" <<'PY_DELTA_METADATA'
import sys
import netCDF4 as nc
import numpy as np

path, future, variable, mode, baseline_source, future_source, base_tag, future_tag, month, season, baseline, native = sys.argv[1:]
with nc.Dataset(future) as source, nc.Dataset(path, 'r+') as out:
    if variable not in out.variables:
        raise ValueError(f'Missing scientific delta variable: {variable}')
    if variable == "o2":
        from oxygen_transfer import HISTORY, attach_history
        if mode != "additive":
            raise ValueError("Oxygen requires an additive model delta")
        if path == native:
            with nc.Dataset(baseline) as historical:
                attach_history(out, historical, source)
        elif HISTORY not in out.variables:
            raise ValueError("Lost historical oxygen during delta remap")
    for name in source.ncattrs():
        if name.startswith('climatology_'):
            out.setncattr(name, source.getncattr(name))
    out.setncatts(dict(delta_mode=mode, delta_baseline_file=baseline_source,
                      delta_future_file=future_source, delta_baseline_window=base_tag,
                      delta_future_window=future_tag))
    out.variables[variable].setncattr('delta_mode', mode)
    if mode == 'log_ratio':
        mask = f'{variable}_log_ratio_qc_valid'
        if mask not in out.variables:
            raise ValueError(f'Missing log-ratio QC mask: {path}')
        out.setncattr('log_ratio_qc_mask_variable', mask)
    if 'time' in source.variables and 'climatology' in source.variables['time'].ncattrs():
        time = source.variables['time']
        bound_name = time.climatology
        if bound_name == 'time_bnds':
            dest_time = out.variables.get('time')
            old_bounds = getattr(dest_time, 'climatology', getattr(dest_time, 'bounds', ''))
            if (bound_name not in out.variables and old_bounds in out.variables
                    and out.variables[old_bounds].dimensions == source.variables[bound_name].dimensions):
                out.renameVariable(old_bounds, bound_name)
        for name in ('time', bound_name):
            src = source.variables[name]
            for dim in src.dimensions:
                if dim not in out.dimensions:
                    out.createDimension(dim, len(source.dimensions[dim]))
            if name not in out.variables:
                # Coordinate values are checked after writing; float64 also
                # works when the destination uses the strict classic model.
                if src.dtype.kind in 'iu' and np.any((src[:] > 2**53) | (src[:] < -2**53)):
                    raise ValueError('Time coordinate exceeds the exact float64 integer range')
                out.createVariable(name, 'f8', src.dimensions)
            dest = out.variables[name]
            if dest.dimensions != src.dimensions or dest.shape != src.shape:
                raise ValueError(f'Incorrect delta time/bounds dimensions: {name}')
            # CDO's ordinary time:bounds must not conflict with time:climatology.
            if name == 'time' and 'bounds' in dest.ncattrs():
                dest.delncattr('bounds')
            dest.setncatts({attr: src.getncattr(attr) for attr in src.ncattrs() if attr != '_FillValue'})
            dest[:] = src[:]
        # Older whole-window files encoded time relative to the midpoint
        # and bounds relative to January 1. Keep both dates, using one origin.
        if not (month or season):
            bounds = source.variables[bound_name]
            units = getattr(bounds, 'units', time.units)
            calendar = getattr(time, 'calendar', 'standard')
            if getattr(bounds, 'calendar', calendar) != calendar:
                raise ValueError('Inconsistent whole-window time and bounds calendars')
            midpoint = time[:]
            if time.units != units:
                midpoint = nc.date2num(nc.num2date(midpoint, time.units, calendar), units, calendar)
            for name in ('time', bound_name):
                out.variables[name].setncatts(dict(units=units, calendar=calendar))
            out.variables['time'][:] = midpoint
            np.testing.assert_array_equal(out.variables['time'][:], midpoint)
        if month:
            decoded = nc.num2date(out.variables['time'][:], time.units, time.calendar)[0]
            if decoded.month != int(month):
                raise ValueError('Delta time differs from requested calendar month')
        np.testing.assert_array_equal(out.variables[bound_name][:], source.variables[bound_name][:])
    elif month or season:
        raise ValueError('Delta is missing future climatology time encoding')
PY_DELTA_METADATA
}

echo "[STEP1] Clearing temporary delta; retaining existing output until replacement succeeds"
rm -f "${TMP_DELTA}"

echo "[STEP2] Computing delta with mode: ${DELTA_MODE}"
# High-resolution monthly and seasonal fields can exceed classic NetCDF size limits. Keep
# them compressed in NetCDF4, as in the existing climatology workers.
CDO_OUTPUT_ARGS=()
if [[ -n "$DELTA_MONTH$DELTA_SEASON" ]]; then
  CDO_OUTPUT_ARGS=(-f nc4c -z zip_1)
fi
if [[ "$DELTA_MODE" == "additive" ]]; then
  cdo -L -O ${CDO_OUTPUT_ARGS[@]+"${CDO_OUTPUT_ARGS[@]}"} sub -selname,"${VAR}" "${FUTURE_FILE}" -selname,"${VAR}" "${BASELINE_FILE}" "${TMP_DELTA}"
else
  python3 - <<PY
import numpy as np
import xarray as xr

baseline_file = "${BASELINE_FILE}"
future_file = "${FUTURE_FILE}"
tmp_delta = "${TMP_DELTA}"
requested_var = "${VAR}"
delta_mode = "${DELTA_MODE}"
log_ratio_floor = float("${LOG_RATIO_FLOOR}")
log_ratio_invalid_policy = "${LOG_RATIO_INVALID_POLICY}"
log_ratio_min_factor = float("${LOG_RATIO_MIN_FACTOR}")
log_ratio_max_factor = float("${LOG_RATIO_MAX_FACTOR}")

if log_ratio_floor < 0:
    raise ValueError(f"LOG_RATIO_FLOOR must be non-negative, got {log_ratio_floor}")
if log_ratio_min_factor < 0:
    raise ValueError(
        f"LOG_RATIO_MIN_FACTOR must be non-negative, got {log_ratio_min_factor}"
    )
if log_ratio_max_factor <= 0:
    raise ValueError(
        f"LOG_RATIO_MAX_FACTOR must be positive, got {log_ratio_max_factor}"
    )
if log_ratio_min_factor > log_ratio_max_factor:
    raise ValueError(
        "LOG_RATIO_MIN_FACTOR cannot exceed LOG_RATIO_MAX_FACTOR: "
        f"{log_ratio_min_factor} > {log_ratio_max_factor}"
    )

def pick_main_var(ds, requested=None):
    if requested and requested in ds.data_vars:
        return requested
    candidates = [
        name for name in ds.data_vars
        if "bnds" not in name.lower() and "bounds" not in name.lower()
    ]
    if not candidates:
        raise ValueError(f"No valid data variable found in dataset: {list(ds.data_vars)}")
    return candidates[0]

with xr.open_dataset(baseline_file) as ds_base, xr.open_dataset(future_file) as ds_future:
    base_var = pick_main_var(ds_base, requested_var)
    future_var = pick_main_var(ds_future, requested_var)
    if base_var != future_var:
        raise ValueError(f"Baseline/future variable mismatch: {base_var} vs {future_var}")

    da_base = ds_base[base_var]
    da_future = ds_future[future_var]
    if set(da_base.dims) != set(da_future.dims):
        raise ValueError(
            f"Baseline/future dimensions differ: {da_base.dims} vs {da_future.dims}"
        )
    da_base = da_base.transpose(*da_future.dims)
    if da_base.shape != da_future.shape:
        raise ValueError(
            f"Baseline/future shapes differ after transpose: {da_base.shape} vs {da_future.shape}"
        )

    future_values = np.asarray(da_future.values, dtype=float)
    base_values = np.asarray(da_base.values, dtype=float)
    finite = np.isfinite(future_values) & np.isfinite(base_values)
    positive = (future_values > 0) & (base_values > 0)
    above_floor = (future_values >= log_ratio_floor) & (base_values >= log_ratio_floor)
    source_valid = finite & positive & above_floor
    factor = np.full(future_values.shape, np.nan, dtype=float)
    factor[source_valid] = future_values[source_valid] / base_values[source_valid]
    below_min_factor = source_valid & (factor < log_ratio_min_factor)
    above_max_factor = source_valid & (factor > log_ratio_max_factor)
    factor_rejected = below_min_factor | above_max_factor
    valid = source_valid & ~factor_rejected
    no_change = np.zeros(future_values.shape, dtype=bool)
    delta_values = np.full(future_values.shape, np.nan, dtype=float)
    delta_values[valid] = np.log(future_values[valid]) - np.log(base_values[valid])
    if log_ratio_invalid_policy == "no_change":
        # Preserve the existing treatment of finite nonpositive/floored source
        # values. Factor-bound failures are deliberately missing so an unstable
        # multiplicative change cannot contribute a baseline/no-change value.
        no_change = finite & ~source_valid
        delta_values[no_change] = 0.0
    missing = ~np.isfinite(delta_values)
    da_delta = xr.DataArray(
        delta_values,
        coords=da_future.coords,
        dims=da_future.dims,
        name=future_var,
    )
    da_delta.attrs = da_future.attrs.copy()
    da_delta.attrs.update({
        "delta_mode": delta_mode,
        "delta_formula": "log(future) - log(baseline)",
        "log_ratio_floor": log_ratio_floor,
        "invalid_log_ratio_policy": log_ratio_invalid_policy,
        "log_ratio_min_factor": log_ratio_min_factor,
        "log_ratio_max_factor": log_ratio_max_factor,
        "log_ratio_factor_policy": "outside inclusive bounds is missing",
        "log_ratio_policy_note": (
            "missing leaves invalid/floored cells as missing; no_change sets "
            "finite invalid/floored cells to zero log change; factor-bound "
            "failures remain missing under either policy"
        ),
        "log_ratio_valid_cells": int(valid.sum()),
        "log_ratio_below_min_factor_cells": int(below_min_factor.sum()),
        "log_ratio_above_max_factor_cells": int(above_max_factor.sum()),
        "log_ratio_factor_rejected_cells": int(factor_rejected.sum()),
        "log_ratio_no_change_cells": int(no_change.sum()),
        "log_ratio_missing_cells": int(missing.sum()),
        "units": "1",
    })
    qc_mask_name = f"{future_var}_log_ratio_qc_valid"
    da_qc_mask = xr.DataArray(
        (~factor_rejected).astype(np.int8),
        coords=da_future.coords,
        dims=da_future.dims,
        name=qc_mask_name,
        attrs={
            "long_name": "Log-ratio factor quality-control validity mask",
            "flag_values": np.array([0, 1], dtype=np.int8),
            "flag_meanings": "factor_rejected factor_accepted_or_not_evaluated",
            "qc_min_factor": log_ratio_min_factor,
            "qc_max_factor": log_ratio_max_factor,
            "comment": (
                "Zero identifies a positive finite source cell rejected solely "
                "because its future-to-historical factor was outside the inclusive bounds."
            ),
        },
    )
    print(f"LOG RATIO FLOOR          : {log_ratio_floor}")
    print(f"LOG RATIO POLICY         : {log_ratio_invalid_policy}")
    print(f"LOG RATIO FACTOR BOUNDS  : {log_ratio_min_factor} to {log_ratio_max_factor}")
    print(f"LOG RATIO FINITE CELLS   : {int(finite.sum())}")
    print(f"LOG RATIO VALID CELLS    : {int(valid.sum())}")
    print(f"LOG RATIO BELOW MIN      : {int(below_min_factor.sum())}")
    print(f"LOG RATIO ABOVE MAX      : {int(above_max_factor.sum())}")
    print(f"LOG RATIO FACTOR REJECTED: {int(factor_rejected.sum())}")
    print(f"LOG RATIO NO-CHANGE CELLS: {int(no_change.sum())}")
    print(f"LOG RATIO MISSING CELLS  : {int(missing.sum())}")

    # Keep the referenced time record. Drop unused CDO aliases before
    # writing the log-ratio product, including numbered copies.
    time_attrs = ds_future.time.attrs if "time" in ds_future else {}
    linked = time_attrs.get("climatology", time_attrs.get("bounds"))
    aliases = [k for k in ds_future.variables if k != linked and
               (k == "time_bounds" or k.startswith(("climatology_bnds", "time_bnds_")))]
    ds_out = ds_future.drop_vars(aliases).copy(deep=True)
    ds_out[future_var] = da_delta
    ds_out[qc_mask_name] = da_qc_mask
    ds_out.attrs = ds_future.attrs.copy()
    ds_out.attrs.update({
        "delta_mode": delta_mode,
        "delta_baseline_file": baseline_file,
        "delta_future_file": future_file,
        "log_ratio_qc_mask_variable": qc_mask_name,
    })
    ds_out.to_netcdf(tmp_delta, format="NETCDF4")
PY
fi
finalize_delta "$TMP_DELTA"
mv -f "${TMP_DELTA}" "${DELTA_FILE}"
echo "[DONE ] ${DELTA_FILE}"

if [[ "$REGRID_DELTA" == "yes" ]]; then
  REGRID_FILE="${REGRID_OUT_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}_${REGRID_SUFFIX}.nc"
  TMP_REGRID="${TMP_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}_${REGRID_SUFFIX}.tmp.nc"

  QC_MASK_NAME="${VAR}_log_ratio_qc_valid"
  TMP_REGRID_DATA="${TMP_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}_${REGRID_SUFFIX}.data.tmp.nc"
  TMP_REGRID_MASK="${TMP_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}_${REGRID_SUFFIX}.mask.tmp.nc"
  TMP_REGRID_MASKED="${TMP_DIR}/${OUT_PREFIX}_delta_${FUTURE_TAG}_minus_${BASELINE_TAG}_${REGRID_SUFFIX}.masked.tmp.nc"

  rm -f "${TMP_REGRID}" "${TMP_REGRID_DATA}" "${TMP_REGRID_MASK}" "${TMP_REGRID_MASKED}"

  echo "[STEP3] Regridding delta"
  if cdo -s showname "${DELTA_FILE}" | tr ' ' '\n' | grep -Fxq "${QC_MASK_NAME}"; then
    # The scientific delta follows the configured interpolation, while the
    # categorical QC mask uses nearest-neighbor remapping. Reapply the mask
    # after interpolation so rejected source cells cannot be reconstructed.
    cdo -L -O ${CDO_OUTPUT_ARGS[@]+"${CDO_OUTPUT_ARGS[@]}"} ${METHOD},"${GRIDFILE}" -selname,"${VAR}" "${DELTA_FILE}" "${TMP_REGRID_DATA}"
    cdo -L -O ${CDO_OUTPUT_ARGS[@]+"${CDO_OUTPUT_ARGS[@]}"} remapnn,"${GRIDFILE}" -selname,"${QC_MASK_NAME}" "${DELTA_FILE}" "${TMP_REGRID_MASK}"
    cdo -L -O ${CDO_OUTPUT_ARGS[@]+"${CDO_OUTPUT_ARGS[@]}"} ifthen -selname,"${QC_MASK_NAME}" "${TMP_REGRID_MASK}" -selname,"${VAR}" "${TMP_REGRID_DATA}" "${TMP_REGRID_MASKED}"
    cdo -L -O ${CDO_OUTPUT_ARGS[@]+"${CDO_OUTPUT_ARGS[@]}"} merge -selname,"${VAR}" "${TMP_REGRID_MASKED}" -selname,"${QC_MASK_NAME}" "${TMP_REGRID_MASK}" "${TMP_REGRID}"
    rm -f "${TMP_REGRID_DATA}" "${TMP_REGRID_MASK}" "${TMP_REGRID_MASKED}"
  else
    fields="$VAR"
    if [[ "$VAR" == o2 ]]; then fields="o2,o2_model_historical"; fi
    cdo -L -O ${CDO_OUTPUT_ARGS[@]+"${CDO_OUTPUT_ARGS[@]}"} ${METHOD},"${GRIDFILE}" -selname,"${fields}" "${DELTA_FILE}" "${TMP_REGRID}"
  fi
  finalize_delta "$TMP_REGRID"
  mv -f "${TMP_REGRID}" "${REGRID_FILE}"
  echo "[DONE ] ${REGRID_FILE}"
fi

echo
echo "All climatology delta processing completed for VAR=${VAR}"
