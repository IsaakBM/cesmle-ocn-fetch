# ==============================================================================
#  Check model and field selection without starting a scientific worker
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Only isolated Bash functions run.
#
#  Used by both test commands. Read local script text and compare exit status.
#  python3 -IB tests/test_delivery_selection.py -v
# ==============================================================================

"""Shared delivery fixtures for the historical and default suites."""

from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]


# ==============================================================================
#  1. Keep the variable distinct from the scenario for both future layouts
# ==============================================================================

def check_fields(case, shell):
    for branch in ("New-CMIP6/r1i1p1f1", "ensemble/model_mean", "ensemble/model_sd",
                   "cesm_f09_g16/001", "legacy_downscaled_rcp85/legacy"):
        for variable in ("o2", "chl"):
            parts = f"future/{branch}/ssp585/{variable}/2090-2100/0p05/file.nc".split("/")
            accepted = variable == "o2" and not branch.startswith(("cesm_", "legacy_"))
            for depth in (0, 2, 3, 4):
                root = "/".join(["/products", *parts[:depth]])
                path = "/".join(parts[depth:])
                result = subprocess.run(
                    ["bash", "-c", shell], env=dict(VARS="o2", MODEL_SELECTION_ROOT=root,
                                                    CASE_PATH=path),
                    capture_output=True, text=True, timeout=5,
                )
                case.assertEqual(result.returncode, 0 if accepted else 1, (root, path, result.stderr))


# ==============================================================================
#  2. Exercise all five scripts including the historical depth-bin route
# ==============================================================================

def check_delivery_selection(case):
    names = ('aggregate_ocean_downscaling_products_by_depth_bins.sh',
             'split_ocean_downscaling_products_by_depth.sh',
             'export_ocean_downscaling_products_to_parquet.sh',
             'export_ocean_downscaling_products_to_geotiff.sh',
             'export_ocean_downscaling_products_bydepth_to_csv.sh')
    for name in names:
        source = (ROOT/'scripts/tools'/name).read_text()
        start = source.index('contains_word() {')
        end = source.index('\n}', source.index('include_relative_path() {')) + 2
        definitions = '\n'.join(line for line in source.splitlines()
                                if line.startswith(('VARS=', 'read -r -a VAR_LIST',
                                                    'FUTURE_MODELS=', 'EXCLUDE_FUTURE_MODELS=',
                                                    'read -r -a FUTURE_MODEL_LIST',
                                                    'read -r -a EXCLUDE_FUTURE_MODEL_LIST')))
        # Exercise the production selector without invoking scientific tools.
        shell = definitions + '\n' + source[start:end] + '\ninclude_relative_path "$CASE_PATH"'
        if name.startswith("split_"):
            check_fields(case, shell)
        cases = [('baseline/thetao/file.nc', True),
                 ('future/New-CMIP6/r1/file.nc', True),
                 ('future/ensemble/model_mean/file.nc', True),
                 ('future/cesm_f09_g16/001/file.nc', False),
                 ('future/legacy_downscaled_rcp85/legacy/file.nc', False)]
        for relative, accepted in cases:
            for subtree in (False, True):
                parts = relative.split('/')
                root = '/products/' + '/'.join(parts[:2]) if subtree else '/products'
                tail = '/'.join(parts[2:]) if subtree else relative
                result = subprocess.run(['bash', '-c', shell], env=dict(
                    FUTURE_MODELS='auto', MODEL_SELECTION_ROOT=root,
                    CASE_PATH=tail), capture_output=True, text=True)
                case.assertEqual(result.returncode == 0, accepted, (name, relative, subtree, result.stderr))
        result = subprocess.run(['bash', '-c', shell], env=dict(
            FUTURE_MODELS='Selected', MODEL_SELECTION_ROOT='/products',
            CASE_PATH='future/New-CMIP6/r1/file.nc'), capture_output=True)
        case.assertNotEqual(result.returncode, 0)
        for model, exclude, accepted in [('Selected', 'cesm_f09_g16 legacy_downscaled_rcp85', True),
                                         ('cesm_f09_g16', 'cesm_f09_g16 legacy_downscaled_rcp85', False),
                                         ('cesm_f09_g16', '', True)]:
            result = subprocess.run(['bash', '-c', shell], env=dict(
                FUTURE_MODELS=model, EXCLUDE_FUTURE_MODELS=exclude,
                MODEL_SELECTION_ROOT='/products', CASE_PATH=f'future/{model}/r1/file.nc'),
                capture_output=True)
            case.assertEqual(result.returncode == 0, accepted, (name, model, exclude))
