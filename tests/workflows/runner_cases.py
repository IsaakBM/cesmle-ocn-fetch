#!/usr/bin/env python3
# ==============================================================================
#  Check monthly and seasonal runner settings in disposable fixtures
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Keep historical results separate.
#
#  python3 -IB tests/workflows/runner_cases.py -v
#  Uses empty inputs, intercepted setup and a fake scheduler. Prints test results.
# ==============================================================================

"""Runner checks extracted from scripts/tools/test_pipeline_safeguards.py."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


# ==============================================================================
#  1. Check delta windows and member filters
# ==============================================================================

class MonthlyDeltaRunnerTests(unittest.TestCase):
    """Submission fixtures use empty input files and never contact Slurm."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bindir = self.root/'bin'; bindir.mkdir()
        self.log = self.root/'calls.jsonl'
        mkdir = bindir/'mkdir'
        mkdir.write_text('#!/bin/bash\nexit 0\n'); mkdir.chmod(0o755)
        sbatch = bindir/'sbatch'
        sbatch.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
with Path(os.environ['SUBMIT_CALLS']).open('a') as handle:
    handle.write(json.dumps({'env': dict(os.environ), 'args': sys.argv[1:]}) + '\\n')
print('12345')
''')
        sbatch.chmod(0o755)
        startup = self.root/'bash_env'
        startup.write_text('''if ! type mapfile >/dev/null 2>&1; then
mapfile() {
    local destination="$2" item index=0
    unset "$destination"
    while IFS= read -r item; do
        eval "$destination[$index]=\\"\\$item\\""
        index=$((index + 1))
    done
    return 0
}
fi
''')
        grid = self.root/'grid.txt'; grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\n')
        self.env = dict(os.environ, PATH=str(bindir)+os.pathsep+os.environ['PATH'],
                        BASH_ENV=str(startup), SUBMIT_CALLS=str(self.log),
                        ROOT=str(self.root/'inputs'), MODELS='A B', MEMBER='auto',
                        SCENARIOS='ssp585', VARS='thetao chl', WINDOWS='',
                        CLIMATOLOGY_MODE='monthly', DELTA_SCRATCH_ROOT=str(self.root/'scratch'),
                        GLORYS_GRIDFILE=str(grid), HINDCAST_GRIDFILE=str(grid))
        self.files = []
        for model, member in (('A', 'r1i1p1f1'), ('B', 'r1i1p1f2')):
            for variable in ('thetao', 'chl'):
                for scenario, tags in (('historical', ('2006-2014',)),
                                       ('ssp585', ('2030-2040', '2050-2060', '2090-2100'))):
                    for tag in tags:
                        folder = Path(self.env['ROOT'])/model/member/scenario/variable/'clim_monthly'
                        folder.mkdir(parents=True, exist_ok=True)
                        for month in range(1, 13):
                            path = folder/f'ipcc_esgf_{model}_{scenario}_{member}_{variable}_clim_month_{month:02d}_{tag}.nc'
                            path.touch(); self.files.append(path)

    def run_runner(self, **settings):
        return subprocess.run(['bash', str(ROOT/'scripts/runners/ipcc_esgf/run_delta_from_climatologies.sh')],
                              cwd=ROOT, env=dict(self.env, **settings), capture_output=True, text=True)

    def test_two_models_monthly_batch_and_formula_defaults(self):
        result = self.run_runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row)['env'] for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 12)  # two models, two variables, three windows
        for call in calls:
            self.assertEqual(call['CLIMATOLOGY_MODE'], 'monthly')
            self.assertIn('{month}', call['BASELINE_FILE'])
            self.assertIn('{month}', call['FUTURE_FILE'])
            self.assertIn('/historical/', call['BASELINE_FILE'])
            self.assertIn('/delta_monthly', call['OUT_DIR'])
            self.assertEqual(call['DELTA_SCRATCH_ROOT'], self.env['DELTA_SCRATCH_ROOT'])
            if call['VAR'] == 'chl':
                self.assertEqual(call['DELTA_MODE'], 'log_ratio')
                self.assertEqual(call['LOG_RATIO_MIN_FACTOR'], '0.01')
                self.assertEqual(call['LOG_RATIO_MAX_FACTOR'], '100')
                self.assertTrue(call['REGRID_OUT_DIR'].endswith('delta_monthly_0p25'))
            else:
                self.assertEqual(call['DELTA_MODE'], 'additive')
                self.assertTrue(call['REGRID_OUT_DIR'].endswith('delta_monthly_0p05'))

    def test_missing_last_month_aborts_entire_batch_before_submission(self):
        self.files[-1].unlink()
        result = self.run_runner()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing monthly delta input', result.stderr)
        self.assertFalse(self.log.exists())

    def test_missing_requested_group_aborts_before_submission(self):
        result = self.run_runner(MODELS='A Absent')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing future monthly group', result.stderr)
        self.assertFalse(self.log.exists())

    def test_filtered_windows_and_member(self):
        result = self.run_runner(MODELS='B', MEMBER='r1i1p1f2', WINDOWS='2050-2060 2090-2100')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row)['env'] for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 4)
        self.assertTrue(all('/B/r1i1p1f2/' in row['BASELINE_FILE'] for row in calls))

    def test_whole_period_default_uses_legacy_names(self):
        for experiment, tag in (('historical', '2006-2014'), ('ssp585', '2050-2060')):
            folder = Path(self.env['ROOT'])/'A/r1i1p1f1'/experiment/'thetao/clim_windows'
            folder.mkdir(parents=True)
            (folder/f'ipcc_esgf_A_{experiment}_r1i1p1f1_thetao_clim_{tag}.nc').touch()
        result = self.run_runner(CLIMATOLOGY_MODE='whole', DELTA_SCRATCH_ROOT='',
                                 MODELS='A', VARS='thetao', WINDOWS='2050-2060')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row)['env'] for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertIn('/delta_windows', calls[0]['OUT_DIR'])
        self.assertNotIn('{month}', calls[0]['BASELINE_FILE'])


# ==============================================================================
#  2. Check hindcast baselines and seasonal masks
# ==============================================================================

class MonthlyCoastalBaselineRunnerTests(unittest.TestCase):
    def setUp(self):
        MonthlyDeltaRunnerTests.setUp(self)
        self.env.update(IN_ROOT=str(self.root/'bgc'), OUT_ROOT=str(self.root/'coastal'),
                        GRIDFILE=str(self.root/'grid.txt'), VARS='chl o2 ph', NPROC='4',
                        BASELINE_TAG='2006-2014', BASELINE_SCRATCH_ROOT=str(self.root/'scratch'),
                        COASTAL_MASK_FILE_TEMPLATE=str(self.root/'masks/thetao_{month}.nc'))
        masks = self.root/'masks'; masks.mkdir()
        self.files = []
        for var in ('chl', 'o2', 'ph'):
            directory = self.root/'bgc'/var/'clim_monthly'; directory.mkdir(parents=True)
            for month in range(1, 13):
                path = directory/f'global_ocean_biogeochemistry_hindcast_{var}_clim_month_{month:02d}_2006-2014.nc'
                path.touch(); self.files.append(path)
                (masks/f'thetao_{month:02d}.nc').touch()

    def run_runner(self):
        return subprocess.run(['bash', str(ROOT/'scripts/runners/products/run_remap_hindcast_baseline_to_0p05_glorys_coast.sh')],
                              cwd=ROOT, env=self.env, capture_output=True, text=True)

    def test_all_three_variables_forward_monthly_scratch_and_one_worker(self):
        result = self.run_runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row) for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 3)
        for call in calls:
            exports = [arg for arg in call['args'] if arg.startswith('--export=')]
            self.assertEqual(len(exports), 1)
            config = dict(item.split('=', 1) for item in exports[0].split(',')[1:])
            self.assertEqual(config['NPROC'], '1')
            self.assertEqual(config['CLIMATOLOGY_MODE'], 'monthly')
            self.assertEqual(config['BASELINE_SCRATCH_ROOT'], self.env['BASELINE_SCRATCH_ROOT'])
            self.assertIn('{month}', config['COASTAL_MASK_FILE_TEMPLATE'])

    def test_missing_last_baseline_or_mask_prevents_all_submissions(self):
        for path in (self.files[-1], self.root/'masks/thetao_12.nc'):
            path.unlink()
            result = self.run_runner()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Missing monthly', result.stderr)
            self.assertFalse(self.log.exists())
            path.touch()

    def test_default_monthly_mask_template_and_whole_mode_compatibility(self):
        masks = self.root/'glorys/thetao/clim_monthly'
        masks.mkdir(parents=True)
        for month in range(1, 13):
            (masks/f'glorys12v1_thetao_clim_month_{month:02d}_2006-2014.nc').touch()
        self.env.pop('COASTAL_MASK_FILE_TEMPLATE')
        self.env['GLORYS_ROOT'] = str(self.root/'glorys')
        result = self.run_runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.log.unlink()
        self.env['CLIMATOLOGY_MODE'] = 'whole'
        result = self.run_runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row) for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all('CLIMATOLOGY_MODE=whole' in ' '.join(call['args']) for call in calls))

    def test_seasonal_submission_requires_all_four_matching_masks(self):
        self.env.pop('COASTAL_MASK_FILE_TEMPLATE')
        self.env.update(CLIMATOLOGY_MODE='seasonal', GLORYS_ROOT=str(self.root/'glorys'))
        masks = self.root/'glorys/thetao/clim_seasonal'
        masks.mkdir(parents=True)
        for var in ('chl', 'o2', 'ph'):
            directory = self.root/'bgc'/var/'clim_seasonal'
            directory.mkdir()
            for season in ('DJF', 'MAM', 'JJA', 'SON'):
                (directory/f'global_ocean_biogeochemistry_hindcast_{var}_clim_season_{season}_2006-2014.nc').touch()
        for season in ('DJF', 'MAM', 'JJA'):
            (masks/f'glorys12v1_thetao_clim_season_{season}_2006-2014.nc').touch()

        result = self.run_runner()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing seasonal GLORYS mask', result.stderr)
        self.assertFalse(self.log.exists())

        (masks/'glorys12v1_thetao_clim_season_SON_2006-2014.nc').touch()
        result = self.run_runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row) for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 3)
        for call in calls:
            exports = next(arg for arg in call['args'] if arg.startswith('--export='))
            self.assertIn('CLIMATOLOGY_MODE=seasonal', exports)
            self.assertIn('NPROC=1', exports)
            self.assertIn(str(masks/'glorys12v1_thetao_clim_season_{season}_2006-2014.nc'), exports)


# ==============================================================================
#  3. Check downscaling settings and the spooled entry point
# ==============================================================================

class MonthlyDownscalingRunnerTests(unittest.TestCase):
    def setUp(self):
        MonthlyDeltaRunnerTests.setUp(self)
        self.variables = 'thetao so ph o2 chl uo vo zos mlotst siconc'.split()
        self.env.update(IPCC_ROOT=str(self.root/'ipcc'), GLORYS_ROOT=str(self.root/'glorys'),
                        HINDCAST_ROOT=str(self.root/'hindcast'), OUTROOT=str(self.root/'downscaled'),
                        ADD_SCRATCH_ROOT=str(self.root/'scratch'), VARS=' '.join(self.variables),
                        REGRID_GRIDFILE=str(self.root/'grid.txt'), RUN='yes',
                        EXCLUDE_NODES='fixture-node')
        (self.root/'glorys').mkdir()
        (self.root/'glorys/grid_0p05_global.txt').write_text((self.root/'grid.txt').read_text())
        for var in self.variables:
            bgc = var in ('chl', 'o2', 'ph')
            folder = self.root/('hindcast' if bgc else 'glorys')/var/'clim_monthly'
            folder.mkdir(parents=True, exist_ok=True)
            prefix = f'global_ocean_biogeochemistry_hindcast_{var}' if bgc else f'glorys12v1_{var}'
            suffix = '_grid_0p05_global' if bgc else ''
            for month in range(1, 13):
                (folder/f'{prefix}_clim_month_{month:02d}_2006-2014{suffix}.nc').touch()
        self.products = []
        for model, member in (('A', 'r1i1p1f1'), ('B', 'r1i1p1f2')):
            for var in self.variables:
                resolution = '0p25' if var in ('chl', 'o2', 'ph') else '0p05'
                folder = self.root/'ipcc'/model/member/'ssp585'/var/f'delta_monthly_{resolution}'
                folder.mkdir(parents=True)
                for window in ('2030-2040', '2050-2060', '2090-2100'):
                    for month in range(1, 13):
                        path = folder/f'ipcc_esgf_{model}_ssp585_{member}_{var}_month_{month:02d}_delta_{window}_minus_2006-2014_grid_{resolution}_global.nc'
                        path.touch(); self.products.append(path)

    def run_wrapper(self, **settings):
        return subprocess.run(['bash', str(ROOT/'scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh')],
                              cwd=ROOT, env=dict(self.env, **settings), capture_output=True, text=True)

    def test_two_models_all_variables_windows_and_existing_science_policies(self):
        result = self.run_wrapper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row) for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 60)
        for call in calls:
            config = call['env']; var = config['VAR']
            self.assertIn('{month}', config['BASELINE_FILE'])
            self.assertIn('{month}', config['ANOMALY_FILE'])
            self.assertTrue(config['OUT_DIR'].endswith('/monthly'))
            self.assertIn('delta_monthly_', config['ANOMALY_FILE'])
            self.assertEqual(config['ADD_SCRATCH_ROOT'], self.env['ADD_SCRATCH_ROOT'])
            self.assertIn('--exclude=fixture-node', call['args'])
            self.assertEqual(config['FILL_BASELINE_COASTAL_GAPS'], 'no')
            self.assertEqual(config['ANOMALY_SCALE_SPEC'], 'siconc:0.01')
            self.assertEqual(config['OUTPUT_BOUNDS_SPEC'], 'mlotst:0: siconc:0:1 so:0:')
            self.assertEqual(config['COASTAL_FILL_METHOD'], 'distance_weighted')
            self.assertEqual(config['COASTAL_FILL_REQUIRE_COMPLETE'], 'yes')
            bgc = var in ('chl', 'o2', 'ph')
            self.assertEqual(config['REMAP_ANOMALY_TO_BASELINE'], 'yes' if bgc else 'no')
            self.assertEqual(config['REGRID_OUTPUT'], 'yes' if bgc else 'no')
            self.assertEqual(config['ANOMALY_MODE'], 'log_ratio' if var == 'chl' else 'additive')
            if bgc:
                self.assertIn('{month}', config['COASTAL_MASK_FILE'])
                self.assertIn('/hindcast/', config['BASELINE_FILE'])
            else:
                self.assertEqual(config['COASTAL_MASK_FILE'], '')
                self.assertIn('/glorys/', config['BASELINE_FILE'])

    def test_missing_late_month_aborts_entire_batch(self):
        self.products[-1].unlink()
        result = self.run_wrapper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing monthly downscaling input', result.stderr)
        self.assertFalse(self.log.exists())

    def test_missing_model_and_member_filter(self):
        result = self.run_wrapper(MODELS='A Missing')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing monthly delta group', result.stderr)
        self.assertFalse(self.log.exists())
        result = self.run_wrapper(MODELS='B', MEMBER='r1i1p1f2', VARS='chl thetao', WINDOWS='2050-2060')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row)['env'] for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(config['REALIZATION_LABEL'] == 'r1i1p1f2' for config in calls))

    def test_whole_period_paths_remain_compatible(self):
        folder = self.root/'ipcc/A/r1i1p1f1/ssp585/thetao/delta_windows_0p05'
        folder.mkdir(parents=True)
        (folder/'ipcc_esgf_A_ssp585_r1i1p1f1_thetao_delta_2050-2060_minus_2006-2014_grid_0p05_global.nc').touch()
        baseline = self.root/'glorys/thetao/clim_windows'
        baseline.mkdir()
        (baseline/'glorys12v1_thetao_clim_2006-2014.nc').touch()
        result = self.run_wrapper(CLIMATOLOGY_MODE='whole', MODELS='A', VARS='thetao', WINDOWS='2050-2060')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(row)['env'] for row in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]['OUT_DIR'].endswith('/0p05/2050-2060'))
        self.assertNotIn('{month}', calls[0]['ANOMALY_FILE'])

    def test_spooled_worker_sources_pair_helper_from_workspace(self):
        import shutil
        python = self.root/'bin/python3'
        python.write_text('#!/bin/bash\nprintf "pair-entry %s %s\\n" "$2" "$3"\ncat >/dev/null\n')
        python.chmod(0o755)
        spool = self.root/'slurm_script'
        shutil.copyfile(ROOT/'scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh', spool)
        result = subprocess.run(['bash', str(spool)], cwd=ROOT, capture_output=True, text=True,
                                env=dict(self.env, VAR='thetao', BASELINE_FILE='baseline_{month}.nc',
                                         ANOMALY_FILE='anomaly_{month}.nc', OUT_DIR=str(self.root/'out'),
                                         REGRID_OUTPUT='no', REMAP_ANOMALY_TO_BASELINE='no',
                                         COASTAL_MASK_FILE='', WRITE_FILLED_ANOM='no'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'pair-entry {spool} addition', result.stdout)


if __name__ == '__main__':
    unittest.main()
