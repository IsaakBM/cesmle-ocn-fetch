#!/usr/bin/env python3
"""Small local regression fixtures; no downloads or Slurm submissions are made."""
import ast
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import xarray as xr

ROOT = Path(__file__).resolve().parents[2]
DELTA = ROOT/'scripts/core/delta_from_climatologies.slurm.sh'
ADD = ROOT/'scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh'
AUDIT = ROOT/'scripts/tools/audit_ocean_downscaling_product_integrity.sh'
SMOKE = ROOT/'scripts/runners/ipcc_esgf/run_one_model_smoke_test.sh'


def embedded(path, marker):
    return path.read_text().split("<<'"+marker+"'\n", 1)[1].split('\n'+marker, 1)[0]


class SafeguardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = dict(os.environ, PATH=str(Path(sys.executable).parent)+os.pathsep+os.environ['PATH'])

    def run_script(self, path, **env):
        return subprocess.run(['bash', str(path)], cwd=ROOT, env=dict(self.env, **env), capture_output=True, text=True)

    def field(self, value=1., time='2006-01-01'):
        da = xr.DataArray(np.full((1, 2, 2, 2), value), dims=('time', 'lev', 'lat', 'lon'),
                          coords={'time': [np.datetime64(time)], 'lev': [0., 10.], 'lat': [-1., 1.], 'lon': [0., 2.]}, name='thetao')
        for name, unit in [('lev', 'm'), ('lat', 'degrees_north'), ('lon', 'degrees_east')]:
            da[name].attrs['units'] = unit
        da.attrs['units'] = 'degC'
        return da

    def assert_climatology_time(self, path, expected_month, start, end):
        with xr.open_dataset(path, decode_times=False) as raw:
            self.assertEqual(raw.time.attrs['climatology'], 'time_bnds')
            self.assertIn('time_bnds', raw.variables)
            self.assertNotIn('bounds', raw.time.attrs)
            self.assertFalse([k for k in raw.variables if k == 'time_bounds' or
                              k.startswith(('climatology_bnds', 'time_bnds_'))])
            self.assertEqual(raw.time_bnds.dims, ('time', 'bnds'))
            self.assertEqual(raw.time_bnds.shape, (1, 2))
            self.assertEqual(raw.time.attrs['units'], raw.time_bnds.attrs['units'])
            self.assertEqual(raw.time.attrs['calendar'], raw.time_bnds.attrs['calendar'])
            self.assertLessEqual(float(raw.time_bnds[0, 0]), float(raw.time[0]))
            self.assertLessEqual(float(raw.time[0]), float(raw.time_bnds[0, 1]))
        with xr.open_dataset(path) as decoded:
            self.assertEqual(int(str(decoded.time.values[0])[5:7]), expected_month)
            expected = np.array([np.datetime64(start), np.datetime64(end)])
            np.testing.assert_array_equal(decoded.time_bnds.values[0], expected)

    def spatial_helper(self, path):
        text = path.read_text()
        start = text.index('def validate_spatial_coordinates(')
        end = text.index('\n\n', text.index('raise ValueError(f"{label}: expected singleton climatology time")', start))
        scope = {'np': np}
        exec(text[start:end], scope)
        return scope['validate_spatial_coordinates']

    def test_spatial_matching_and_different_times(self):
        for path in (DELTA, ADD):
            self.spatial_helper(path)(self.field(), self.field(time='2050-01-01'), 'test')

    def test_reversed_coordinates_and_depth_units_fail(self):
        for path in (DELTA, ADD):
            check = self.spatial_helper(path)
            with self.assertRaisesRegex(ValueError, 'values/order'):
                check(self.field(), self.field().isel(lat=slice(None, None, -1)), 'test')
            candidate = self.field(); candidate.lev.attrs['units'] = 'cm'
            with self.assertRaisesRegex(ValueError, 'units'):
                check(self.field(), candidate, 'test')

    def test_2d_mask_broadcast_only_when_explicit(self):
        for path in (DELTA, ADD):
            check = self.spatial_helper(path)
            mask = self.field().isel(time=0, lev=0, drop=True)
            check(self.field(), mask, 'mask', allow_broadcast=True)
            with self.assertRaises(ValueError):
                check(self.field(), mask, 'anomaly')

    def test_real_delta_calculations(self):
        base = self.root/'base.nc'; future = self.root/'future.nc'
        self.field(2.).to_netcdf(base); self.field(6., '2050-01-01').to_netcdf(future)
        for mode, expected in [('additive', 4.), ('log_ratio', np.log(3.))]:
            out = self.root/mode
            result = self.run_script(DELTA, VAR='thetao', BASELINE_FILE=str(base), FUTURE_FILE=str(future), OUT_DIR=str(out), DELTA_MODE=mode, OUT_PREFIX='fixture', FUTURE_TAG='2050-2060', BASELINE_TAG='2006-2014')
            self.assertEqual(result.returncode, 0, result.stderr)
            with xr.open_dataset(out/'fixture_delta_2050-2060_minus_2006-2014.nc') as ds:
                np.testing.assert_allclose(ds.thetao, expected)

    def test_invalid_delta_preserves_old_output(self):
        base = self.root/'base.nc'; future = self.root/'future.nc'; out = self.root/'out'; out.mkdir()
        self.field().to_netcdf(base); self.field().isel(lat=slice(None, None, -1)).to_netcdf(future)
        old = out/'fixture_delta_future_minus_baseline.nc'; old.write_bytes(b'accepted')
        result = self.run_script(DELTA, VAR='thetao', BASELINE_FILE=str(base), FUTURE_FILE=str(future), OUT_DIR=str(out), OUT_PREFIX='fixture')
        self.assertNotEqual(result.returncode, 0); self.assertEqual(old.read_bytes(), b'accepted')

    def monthly_delta_fixture(self, variable='thetao'):
        import calendar
        import datetime as dt
        import netCDF4 as nc
        for role, year in (('baseline', 2006), ('future', 2050)):
            for month in range(1, 13):
                path = self.root/f'{role}_{month:02d}.nc'
                value = month if role == 'baseline' else 3 * month
                data = self.field(float(value), f'{year}-{month:02d}-15').rename(variable)
                data.values[0, 0, 0, 0] = np.nan
                data.to_netcdf(path)
                with nc.Dataset(path, 'r+') as ds:
                    start = dt.datetime(year, month, 1)
                    end = dt.datetime(year + 8, month, calendar.monthrange(year + 8, month)[1])
                    midpoint = start + dt.timedelta(days=(end - start).days // 2)
                    units = f'days since {year}-01-01 00:00:00'
                    ds.createDimension('bnds', 2)
                    bounds = ds.createVariable('time_bnds', 'f8', ('time', 'bnds'))
                    for coord in (ds.variables['time'], bounds):
                        coord.setncatts(dict(units=units, calendar='proleptic_gregorian'))
                    ds.variables['time'].setncattr('climatology', 'time_bnds')
                    ds.variables['time'][:] = nc.date2num([midpoint], units, 'proleptic_gregorian')
                    bounds[:] = nc.date2num([[start, end]], units, 'proleptic_gregorian')
                    ds.setncatts(dict(climatology_product_type='monthly', climatology_month=month,
                                     climatology_selected_timesteps='9',
                                     climatology_window_start=start.date().isoformat(),
                                     climatology_window_end=end.date().isoformat()))
        grid = self.root/'grid.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\nxfirst = 0\nxinc = 2\nyfirst = -1\nyinc = 2\n')
        return dict(VAR=variable, BASELINE_FILE=str(self.root/'baseline_{month}.nc'),
                    FUTURE_FILE=str(self.root/'future_{month}.nc'),
                    BASELINE_TAG='2006-2014', FUTURE_TAG='2050-2058', OUT_PREFIX='fixture',
                    CLIMATOLOGY_MODE='monthly', DELTA_SCRATCH_ROOT=str(self.root/'scratch'),
                    OUT_DIR=str(self.root/'native'), REGRID_OUT_DIR=str(self.root/'regrid'),
                    REGRID_DELTA='yes', GRIDFILE=str(grid), REGRID_SUFFIX='grid_fixture')

    def test_monthly_deltas_scratch_arithmetic_remap_and_time(self):
        for variable, mode in (('thetao', 'additive'), ('chl', 'log_ratio')):
            with self.subTest(mode=mode):
                settings = self.monthly_delta_fixture(variable)
                result = self.run_script(DELTA, **dict(settings, DELTA_MODE=mode))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(len(list((self.root/'native').glob('*.nc'))), 12)
                self.assertEqual(len(list((self.root/'regrid').glob('*.nc'))), 12)
                for month in range(1, 13):
                    stem = f'fixture_month_{month:02d}_delta_2050-2058_minus_2006-2014'
                    for directory, suffix in (('native', ''), ('regrid', '_grid_fixture')):
                        path = self.root/directory/f'{stem}{suffix}.nc'
                        with xr.open_dataset(path) as ds:
                            expected = month * 2 if mode == 'additive' else np.log(3.)
                            np.testing.assert_allclose(ds[variable].values[np.isfinite(ds[variable].values)], expected,
                                                       rtol=1e-6, atol=1e-6)
                            self.assertTrue(np.isnan(ds[variable][0, 0, 0, 0]))
                            self.assertEqual(ds.attrs['delta_mode'], mode)
                            self.assertEqual(ds.attrs['climatology_month'], month)
                            self.assertEqual(ds.attrs['delta_baseline_file'], str((self.root/f'baseline_{month:02d}.nc').resolve()))
                            if mode == 'log_ratio':
                                self.assertIn('chl_log_ratio_qc_valid', ds)
                        import calendar
                        self.assert_climatology_time(path, month, f'2050-{month:02d}-01',
                                                     f'2058-{month:02d}-{calendar.monthrange(2058, month)[1]:02d}')
                self.assertFalse(list((self.root/'scratch').iterdir()))
                self.assertFalse(list((self.root/'native').glob('.*.lock')))

    def test_monthly_delta_rejects_wrong_month_before_copy_or_publication(self):
        import netCDF4 as nc
        settings = self.monthly_delta_fixture()
        with nc.Dataset(self.root/'future_12.nc', 'r+') as ds:
            ds.climatology_month = 11
        result = self.run_script(DELTA, **settings)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Monthly product/month/count mismatch', result.stderr)
        self.assertNotIn('[COPY IN]', result.stdout)
        self.assertFalse(list((self.root/'native').glob('*.nc')))

    def test_monthly_delta_rejects_units_and_preserves_previous_output(self):
        import netCDF4 as nc
        settings = self.monthly_delta_fixture()
        out = self.root/'native'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        with nc.Dataset(self.root/'future_01.nc', 'r+') as ds:
            ds.variables['thetao'].units = 'K'
        result = self.run_script(DELTA, **settings)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('scientific units differ', result.stderr)
        self.assertEqual(accepted.read_bytes(), b'accepted')
        self.assertFalse(list((self.root/'scratch').iterdir()))

    def test_monthly_coastal_baseline_fill_time_and_scratch(self):
        import calendar
        import shutil
        self.monthly_delta_fixture()
        # A missing corner on a 2x2 source removes every four-corner bilinear
        # stencil in that layer. Use a larger field so the real remapper leaves
        # finite donors as well as the coastal gap this test is meant to fill.
        latitudes = [-3., -1., 1., 3.]
        longitudes = [0., 2., 4., 6.]
        (self.root/'grid.txt').write_text(
            'gridtype = lonlat\nxsize = 4\nysize = 4\nxfirst = 0\nxinc = 2\nyfirst = -3\nyinc = 2\n')
        inputs = self.root/'baseline_input/chl/clim_monthly'
        masks = self.root/'masks'; masks.mkdir()
        inputs.mkdir(parents=True)
        for month in range(1, 13):
            source = self.root/f'baseline_{month:02d}.nc'
            with xr.open_dataset(source) as ds:
                expanded = ds.reindex(lat=latitudes, lon=longitudes,
                                      fill_value={'thetao': float(month)})
                prepared = expanded.rename({'thetao': 'chl'})
                prepared.chl.attrs['units'] = 'mg m-3'
                prepared.to_netcdf(inputs/f'global_ocean_biogeochemistry_hindcast_chl_clim_month_{month:02d}_2006-2014.nc')
                mask = expanded.copy()
                mask['thetao'] = xr.ones_like(expanded.thetao)
                mask.to_netcdf(masks/f'thetao_{month:02d}.nc')
        outputs = self.root/'baseline_output'
        scratch = self.root/'baseline_scratch'
        result = self.run_script(
            ROOT/'scripts/tools/remap_hindcast_baseline_to_0p05_glorys_coast.sh',
            IN_ROOT=str(self.root/'baseline_input'), OUT_ROOT=str(outputs),
            GRIDFILE=str(self.root/'grid.txt'), CDO=shutil.which('cdo'), VARS='chl',
            CLIMATOLOGY_MODE='monthly', BASELINE_TAG='2006-2014',
            BASELINE_SCRATCH_ROOT=str(scratch), NPROC='1', OVERWRITE='yes',
            COASTAL_MASK_FILE_TEMPLATE=str(masks/'thetao_{month}.nc'),
            COASTAL_MASK_VAR='thetao', COASTAL_FILL_MAX_STEPS='1', COASTAL_FILL_MIN_DONORS='1',
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        products = sorted((outputs/'chl/clim_monthly').glob('*.nc'))
        self.assertEqual(len(products), 12)
        for month, path in enumerate(products, 1):
            with xr.open_dataset(path) as ds:
                self.assertTrue(np.isfinite(ds.chl).all())
                np.testing.assert_allclose(ds.chl, month)
                self.assertEqual(ds.chl.attrs['units'], 'mg m-3')
                self.assertEqual(ds.attrs['climatology_month'], month)
            self.assert_climatology_time(path, month, f'2006-{month:02d}-01',
                                         f'2014-{month:02d}-{calendar.monthrange(2014, month)[1]:02d}')
        self.assertFalse(list(scratch.iterdir()))
        self.assertFalse(list(outputs.rglob('*.lock')))
        self.assertFalse(list(outputs.rglob('*.publish.*')))

    def test_monthly_downscaling_arithmetic_qc_time_and_scratch(self):
        import calendar
        import netCDF4 as nc
        self.monthly_delta_fixture()
        grid = self.root/'add_grid.txt'
        grid.write_text('gridtype = lonlat\nxsize = 4\nysize = 4\nxfirst = 0\nxinc = 2\nyfirst = -3\nyinc = 2\n')
        for variable, mode in (('thetao', 'additive'), ('chl', 'log_ratio'), ('siconc', 'additive')):
            with self.subTest(mode=mode):
                for month in range(1, 13):
                    for role in ('baseline', 'future'):
                        with xr.open_dataset(self.root/f'{role}_{month:02d}.nc') as ds:
                            product = ds.reindex(lat=[-3., -1., 1., 3.], lon=[0., 2., 4., 6.])
                            amount = 2. if role == 'baseline' else (3. if mode == 'additive' else np.log(3.))
                            if variable == 'siconc':
                                amount = 0.4 if role == 'baseline' else 10.
                            product['thetao'] = xr.full_like(product.thetao, amount)
                            product = product.rename({'thetao': variable})
                            if variable == 'thetao':
                                product[variable].attrs['units'] = 'degC'
                            if variable == 'chl':
                                product[variable].attrs['units'] = 'mg m-3' if role == 'baseline' else '1'
                            if variable == 'siconc':
                                product[variable].attrs['units'] = '1' if role == 'baseline' else '%'
                                if role == 'future':
                                    product[variable].values[0, 0, 1, 1] = 100.
                                    product[variable].values[0, 0, 0, 0] = -100.
                            if role == 'future' and variable == 'chl':
                                qc = xr.ones_like(product.chl, dtype=np.int8)
                                qc.values[0, 0, 1, 1] = 0
                                product['chl_log_ratio_qc_valid'] = qc
                                product.chl.values[0, 0, 1, 1] = np.nan
                            # Reproduce legacy CDO products with detached bounds
                            # arrays. These must never enter scientific CDO math.
                            for name in ('climatology_bnds', 'climatology_bnds_2'):
                                product[name] = xr.DataArray([[10000., 20000.]], dims=('time', 'bnds'))
                            product.to_netcdf(self.root/f'add_{role}_{month:02d}.nc')
                            if role == 'baseline':
                                mask = product.rename({variable: 'thetao'}) if variable != 'thetao' else product.copy()
                                mask['thetao'] = xr.ones_like(mask.thetao)
                                mask.to_netcdf(self.root/f'add_mask_{month:02d}.nc')
                settings = dict(VAR=variable, CLIMATOLOGY_MODE='monthly',
                                ADD_SCRATCH_ROOT=str(self.root/'add_scratch'),
                                BASELINE_FILE=str(self.root/'add_baseline_{month}.nc'),
                                ANOMALY_FILE=str(self.root/'add_future_{month}.nc'),
                                COASTAL_MASK_FILE=str(self.root/'add_mask_{month}.nc'), COASTAL_MASK_VAR='thetao',
                                BASELINE_TAG='2006-2014', FUTURE_TAG='2050-2058', OUT_PREFIX='fixture',
                                OUT_DIR=str(self.root/'add_native'), REGRID_OUT_DIR=str(self.root/'add_regrid'),
                                NATIVE_SUFFIX='grid_fixture', REGRID_SUFFIX='grid_fixture',
                                ANOMALY_MODE=mode, FILL_TOP_MISSING_ANOMALY='yes',
                                ANOMALY_SCALE_SPEC='siconc:0.01', OUTPUT_BOUNDS_SPEC='siconc:0:1',
                                COASTAL_FILL_METHOD='distance_weighted', COASTAL_FILL_MIN_DONORS='1',
                                COASTAL_FILL_MAX_STEPS='1', COASTAL_FILL_REQUIRE_COMPLETE='yes',
                                REMAP_ANOMALY_TO_BASELINE='yes' if variable == 'chl' else 'no',
                                REGRID_OUTPUT='yes' if variable == 'chl' else 'no',
                                ANOMALY_GRIDFILE=str(grid), REGRID_GRIDFILE=str(grid))
                result = self.run_script(ADD, **settings)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                directories = ('add_native', 'add_regrid') if variable == 'chl' else ('add_native',)
                for directory in directories:
                    products = sorted((self.root/directory).glob('*.nc'))
                    self.assertEqual(len(products), 12)
                    for month, path in enumerate(products, 1):
                        with xr.open_dataset(path) as ds:
                            data = ds[variable].values
                            if variable == 'siconc':
                                expected = np.full(data.shape, .5)
                                expected[0, 0, 1, 1] = 1.
                                expected[0, 0, 0, 0] = 0.
                                np.testing.assert_allclose(data, expected, rtol=1e-5)
                            else:
                                np.testing.assert_allclose(data[np.isfinite(data)], 6. if variable == 'chl' else 5., rtol=1e-5)
                            self.assertEqual(ds.attrs['climatology_month'], month)
                            self.assertEqual(int(ds.attrs['climatology_selected_timesteps']), 9)
                            self.assertEqual(ds.attrs['downscaling_baseline_file'], str((self.root/f'add_baseline_{month:02d}.nc').resolve()))
                            self.assertEqual(ds.attrs['downscaling_anomaly_file'], str((self.root/f'add_future_{month:02d}.nc').resolve()))
                            self.assertEqual(ds.attrs['downscaling_coastal_mask_file'], str((self.root/f'add_mask_{month:02d}.nc').resolve()))
                            self.assertEqual(ds[variable].attrs['units'], 'mg m-3' if variable == 'chl' else '1' if variable == 'siconc' else 'degC')
                            self.assertEqual(ds[variable].attrs['anomaly_mode'], mode)
                            if directory == 'add_regrid':
                                names = subprocess.check_output(
                                    ['cdo', '-s', 'showname', str(path)], text=True).split()
                                self.assertEqual(set(names), {variable, f'{variable}_log_ratio_qc_valid'})
                            if variable == 'chl':
                                self.assertTrue(np.isnan(data[0, 0, 1, 1]))
                                self.assertEqual(ds.chl_log_ratio_qc_valid[0, 0, 1, 1], 0)
                                self.assertEqual(ds.attrs['log_ratio_qc_mask_variable'], 'chl_log_ratio_qc_valid')
                            else:
                                self.assertTrue(np.isfinite(data).all())
                        self.assert_climatology_time(path, month, f'2050-{month:02d}-01',
                                                     f'2058-{month:02d}-{calendar.monthrange(2058, month)[1]:02d}')
                self.assertFalse(list((self.root/'add_scratch').iterdir()))
                self.assertFalse(list((self.root/'add_native').glob('.*.lock')))

    def test_seasonal_delta_and_downscaling_keep_future_bounds(self):
        self.run_seasonal_pair("thetao")

    def test_seasonal_oxygen_limited_decline(self):
        self.run_seasonal_pair("o2")

    def run_seasonal_pair(self, variable):
        import datetime as dt
        import netCDF4 as nc

        seasons = {'DJF': (12, 2, 28, 1), 'MAM': (3, 5, 31, 4),
                   'JJA': (6, 8, 31, 7), 'SON': (9, 11, 30, 10)}
        for index, (season, (first, last, day, _)) in enumerate(seasons.items(), 1):
            for role, year, value in (('baseline', 2006, 10.), ('future', 2050, 10. + index),
                                      ('trusted', 2006, 20.)):
                start = dt.datetime(year - (season == 'DJF'), first, 1)
                end = dt.datetime(year + 8, last, day)
                midpoint = start + dt.timedelta(days=(end - start).days // 2)
                path = self.root/f'{role}_{season}.nc'
                field = self.field(value, midpoint.date().isoformat())
                if variable == "o2":
                    field = field.rename("o2")
                    field.attrs["units"] = "mmol m-3" if role == "trusted" else "mol m-3"
                    field.values[:] = {"baseline": .1, "future": .01*index, "trusted": 20.}[role]
                field.to_netcdf(path)
                with nc.Dataset(path, 'r+') as ds:
                    ds.createDimension('bnds', 2)
                    bounds = ds.createVariable('time_bnds', 'f8', ('time', 'bnds'))
                    time = ds.variables['time']
                    units = f'days since {start.year}-01-01'
                    calendar = 'proleptic_gregorian'
                    for coordinate in (time, bounds):
                        coordinate.setncatts(dict(units=units, calendar=calendar))
                    time.climatology = 'time_bnds'
                    time[:] = nc.date2num([midpoint], units, calendar)
                    bounds[:] = nc.date2num([[start, end]], units, calendar)
                    ds.setncatts(dict(climatology_product_type='seasonal', climatology_season=season,
                                     climatology_season_years='9', climatology_selected_timesteps='27',
                                     climatology_weighting='source-calendar month lengths',
                                     climatology_window_start=start.date().isoformat(),
                                     climatology_window_end=end.date().isoformat()))
        grid = self.root/'grid.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\nxfirst = 0\nxinc = 2\nyfirst = -1\nyinc = 2\n')
        scratch, delta, output = (self.root/name for name in ('scratch', 'delta', 'downscaled'))
        common = dict(VAR=variable, CLIMATOLOGY_MODE='seasonal', BASELINE_TAG='2006-2014',
                      FUTURE_TAG='2050-2058', OUT_PREFIX='fixture')
        result = self.run_script(
            DELTA, **common, DELTA_MODE='additive', DELTA_SCRATCH_ROOT=str(scratch),
            BASELINE_FILE=str(self.root/'baseline_{season}.nc'),
            FUTURE_FILE=str(self.root/'future_{season}.nc'), OUT_DIR=str(delta),
            REGRID_DELTA='yes', GRIDFILE=str(grid), METHOD='remapnn',
            REGRID_OUT_DIR=str(self.root/'delta_regrid'), REGRID_SUFFIX='grid_fixture',
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.run_script(
            ADD, **common, ANOMALY_MODE='additive', ADD_SCRATCH_ROOT=str(scratch),
            BASELINE_FILE=str(self.root/'trusted_{season}.nc'),
            ANOMALY_FILE=str(self.root/'delta_regrid/fixture_season_{season}_delta_2050-2058_minus_2006-2014_grid_fixture.nc'),
            COASTAL_MASK_FILE=str(self.root/'trusted_{season}.nc'), COASTAL_MASK_VAR=variable,
            OUT_DIR=str(output), REGRID_OUTPUT='yes', REGRID_METHOD='remapnn',
            REGRID_GRIDFILE=str(grid), REGRID_OUT_DIR=str(self.root/'downscaled_regrid'),
            REGRID_SUFFIX='grid_fixture',
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for index, (season, (_, last, day, month)) in enumerate(seasons.items(), 1):
            stem = f'fixture_season_{season}_downscaled_2050-2058'
            start = '2049-12-01' if season == 'DJF' else f'2050-{month-1:02d}-01'
            end = f'2058-{last:02d}-{day:02d}'
            for path in (output/f'{stem}.nc', self.root/'downscaled_regrid'/f'{stem}_grid_fixture.nc'):
                self.assert_climatology_time(path, month, start, end)
                with xr.open_dataset(path) as ds:
                    if variable == "o2":
                        np.testing.assert_allclose(ds.o2, 2.*index)
                        np.testing.assert_array_equal(ds.o2_fractional_applied.values, 1)
                        self.assertEqual(ds.o2.units, "mmol m-3")
                    else:
                        np.testing.assert_allclose(ds.thetao, 20. + index)
                    self.assertEqual(ds.attrs['climatology_season'], season)
                    self.assertEqual(int(ds.attrs['climatology_season_years']), 9)
        self.assertFalse(list(scratch.iterdir()))

    def test_top_fill_matches_scalar_reference(self):
        # Compare with the original column-wise worker including its diagnostics.
        text = ADD.read_text()
        scope = {'np': np}
        exec(text[text.index('def fill_top_columns('):text.index('def set_climatology_time(')], scope)
        fill = scope['fill_top_columns']
        rng = np.random.default_rng(21)
        for oxygen in (False, True):
            for depth in (1, 6, 50):
                values = rng.normal(size=(depth, 257))
                values[rng.random(values.shape) < .65] = np.nan
                values[:, 0] = np.nan
                values[:, 1] = np.nan
                values[-1, 1] = 0.0
                anchor = values.copy() if oxygen else values
                flags = np.where(np.isfinite(values), rng.integers(2, size=values.shape), np.nan)
                if oxygen and depth > 1:
                    # An unsupported wet level blocks a deeper donor, even
                    # when the level above the boundary is dry.
                    anchor[-2, 1] = 1.
                    anchor[:, 2] = np.nan
                    anchor[-1, 2] = values[-1, 2] = 8.
                    flags[-1, 2] = 1.
                reference, expected_flags = values.copy(), flags.copy()
                first, count = depth, 0
                for col in range(values.shape[1]):
                    donors = np.flatnonzero(np.isfinite(anchor[:, col]))
                    if not len(donors):
                        continue
                    donor = donors[0]
                    first = min(first, donor)
                    if not np.isfinite(reference[donor, col]):
                        continue
                    for level in range(donor):
                        if not np.isfinite(reference[level, col]):
                            reference[level, col] = reference[donor, col]
                            if oxygen:
                                expected_flags[level, col] = flags[donor, col]
                            count += 1
                self.assertEqual(fill(values, anchor, flags if oxygen else None),
                                 (count, None if first == depth else first))
                self.assertEqual(values.tobytes(), reference.tobytes())
                self.assertEqual(flags.tobytes(), expected_flags.tobytes())
        dry = np.full((5, 9), np.nan)
        self.assertEqual(fill(dry, dry), (0, None))

    def test_whole_delta_normalizes_different_time_origins(self):
        import netCDF4 as nc
        grid = self.root/'target.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\nxfirst = 0\nxinc = 2\nyfirst = -1\nyinc = 2\n')
        base, future = self.root/'base.nc', self.root/'future.nc'
        self.field(1.).to_netcdf(base)
        self.field(3., '2095-07-02').to_netcdf(future)
        with nc.Dataset(future, 'r+') as ds:
            ds.createDimension('bnds', 2)
            ds['time'].climatology = 'time_bnds'
            bounds = ds.createVariable('time_bnds', 'f8', ('time', 'bnds'))
            bounds.setncatts(dict(units='days since 2090-01-01', calendar='proleptic_gregorian'))
            bounds[:] = [[0, 4016]]
        for mode in ('additive', 'log_ratio'):
            result = self.run_script(
                DELTA, VAR='thetao', BASELINE_FILE=str(base), FUTURE_FILE=str(future),
                DELTA_MODE=mode, REGRID_DELTA='yes', GRIDFILE=str(grid), METHOD='remapnn',
                OUT_DIR=str(self.root/'native'), REGRID_OUT_DIR=str(self.root/'coarse'))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for folder in ('native', 'coarse'):
                path, = (self.root/folder).glob('*.nc')
                self.assert_climatology_time(path, 7, '2090-01-01', '2100-12-31')
                with xr.open_dataset(path) as ds:
                    self.assertEqual(ds.time.values[0], np.datetime64('2095-07-02'))
                    np.testing.assert_allclose(ds.thetao, 2. if mode == 'additive' else np.log(3.))

    def test_whole_oxygen_native_and_coarse_dates(self):
        grid = self.root/'coarse.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\nxfirst = 0\nxinc = 2\nyfirst = -1\nyinc = 2\n')
        base = self.field(20.).rename('o2').to_dataset()
        base.o2.attrs['units'] = 'mmol m-3'
        base.attrs.update(climatology_selected_timesteps=108, climatology_month=1)
        base['climatology_bnds'] = (('time', 'bnds'), [[0., 3286.]])
        base['time_bnds_2'] = (('time', 'bnds'), [[10., 20.]])
        base.to_netcdf(self.root/'base.nc')
        delta = self.field(-.01).rename('o2').to_dataset()
        delta.o2.attrs['units'] = 'mol m-3'
        delta['o2_model_historical'] = xr.full_like(delta.o2, .1)
        delta.attrs.update(climatology_selected_timesteps=132, climatology_window_start='2090-01-01',
                           climatology_window_end='2100-12-31')
        delta.to_netcdf(self.root/'delta.nc')
        for first, last in [(2030, 2040), (2050, 2060), (2090, 2100)]:
            start, end = f'{first}-01-01', f'{last}-12-31'
            result = self.run_script(
                ADD, VAR='o2', BASELINE_FILE=str(self.root/'base.nc'),
                ANOMALY_FILE=str(self.root/'delta.nc'), OUT_DIR=str(self.root/'native'),
                OUT_PREFIX='fixture', FUTURE_TAG=f'{first}-{last}', BASELINE_TAG='2006-2014',
                OUTPUT_TIME_START=start, OUTPUT_TIME_END=end, REGRID_OUTPUT='yes',
                REGRID_GRIDFILE=str(grid), REGRID_METHOD='remapnn',
                REGRID_OUT_DIR=str(self.root/'coarse'), ADD_SCRATCH_ROOT=str(self.root/'work'))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for folder in ('native', 'coarse'):
                path, = (self.root/folder).glob(f'*{first}-{last}*.nc')
                self.assert_climatology_time(path, 7, start, end)
                with xr.open_dataset(path) as ds:
                    np.testing.assert_allclose(ds.o2, 18.)
                    np.testing.assert_array_equal(ds.o2_fractional_applied, 1.)
                    self.assertEqual(ds.climatology_window_start, start)
                    self.assertEqual(ds.climatology_window_end, end)
                    self.assertNotIn('climatology_month', ds.attrs)
                    self.assertEqual(ds.attrs.get('climatology_selected_timesteps'),
                                     132 if first == 2090 else None)

    def test_monthly_oxygen_deltas_and_members(self):
        import calendar
        import netCDF4 as nc

        settings = self.monthly_delta_fixture('o2')
        for month in range(1, 13):
            for role in ('baseline', 'future', 'trusted'):
                path = self.root/f'{role}_{month:02d}.nc'
                if role == 'trusted':
                    path.write_bytes((self.root/f'baseline_{month:02d}.nc').read_bytes())
                with nc.Dataset(path, 'r+') as ds:
                    ds['o2'].units = 'mmol m-3' if role == 'trusted' else 'mol m-3'
                    ds['o2'][:] = dict(baseline=.1, future=month * .005, trusted=20.)[role]
                    if role != 'trusted':  # The trusted fixture copied the historical alias.
                        ds.createVariable('climatology_bnds', 'f8', ('time', 'bnds'))[:] = [[10, 20]]
        sources = {p: p.read_bytes() for p in self.root.glob('*.nc')}
        result = self.run_script(DELTA, **settings, METHOD='remapnn')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.run_script(
            ADD, VAR='o2', BASELINE_TAG='2006-2014', FUTURE_TAG='2050-2058',
            CLIMATOLOGY_MODE='monthly', ADD_SCRATCH_ROOT=settings['DELTA_SCRATCH_ROOT'],
            BASELINE_FILE=str(self.root/'trusted_{month}.nc'),
            ANOMALY_FILE=str(self.root/'regrid/fixture_month_{month}_delta_2050-2058_minus_2006-2014_grid_fixture.nc'),
            OUT_DIR=str(self.root/'fine'), REGRID_OUTPUT='yes', REGRID_METHOD='remapnn',
            REGRID_GRIDFILE=settings['GRIDFILE'], REGRID_OUT_DIR=str(self.root/'coarse'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for folder in ('native', 'regrid', 'fine', 'coarse'):
            for month in range(1, 13):
                path, = (self.root/folder).glob(f'*_month_{month:02d}_*.nc')
                self.assert_climatology_time(path, month, f'2050-{month:02d}-01',
                                             f'2058-{month:02d}-{calendar.monthrange(2058, month)[1]}')
                with xr.open_dataset(path) as ds:
                    self.assertEqual(ds.climatology_month, month)
                    if folder in ('native', 'regrid'):
                        np.testing.assert_allclose(ds.o2_model_historical, .1)
                        np.testing.assert_allclose(ds.o2, month * .005 - .1)
                    else:
                        np.testing.assert_allclose(ds.o2, month, rtol=1e-6)
                        np.testing.assert_array_equal(ds.o2_fractional_applied, 1.)
        for path, data in sources.items():
            self.assertEqual(path.read_bytes(), data)

    def test_oxygen_guards_and_top_fill(self):
        baseline, delta = self.root/"base.nc", self.root/"delta.nc"
        b = self.field(10.).rename("o2")
        b.attrs["units"] = "mmol m-3"
        b.values[..., 1, 1] = np.nan
        b.to_netcdf(baseline)
        h = b.copy(data=np.full(b.shape, 20.)).rename("o2_model_historical")
        d = b.copy(data=np.full(b.shape, -4.))
        d.values[:, 0] = np.nan
        h.values[:, 0] = np.nan

        def run(**kwargs):
            return self.run_script(ADD, VAR="o2", BASELINE_FILE=str(baseline),
                                   ANOMALY_FILE=str(delta), OUT_DIR=str(self.root/"out"),
                                   COASTAL_FILL_REQUIRE_COMPLETE="yes", **kwargs)

        d.to_netcdf(delta)
        self.assertIn("Regenerate oxygen delta", run().stderr)
        ds = xr.merge([d, h])
        ds.to_netcdf(delta)
        self.assertIn("manual scale", run(ANOMALY_SCALE_SPEC="o2:1000").stderr)
        self.assertIn("Manual bounds", run(OUTPUT_BOUNDS_SPEC="o2:0:").stderr)
        for top, expected, flag in (("yes", 8, 1), ("no", np.nan, np.nan)):
            result = run(FILL_TOP_MISSING_ANOMALY=top)
            self.assertEqual(result.returncode, 0, result.stderr)
            path, = (self.root/"out").glob("*.nc")
            with xr.open_dataset(path) as out:
                self.assertEqual(out.o2.oxygen_scale_factor, 1)
                self.assertEqual(out.o2.oxygen_ensemble_support, "exclude_missing_change")
                np.testing.assert_equal(out.o2.values[0, 0, 0, 0], expected)
                np.testing.assert_equal(out.o2_fractional_applied.values[0, 0, 0, 0], flag)
                np.testing.assert_equal(out.o2.values[0, 1, 0, 0], 8)
                np.testing.assert_equal(out.o2.isnull().values, out.o2_fractional_applied.isnull().values)
                self.assertTrue(np.isnan(out.o2.values[..., 1, 1]).all())
        ds.o2_model_historical.values[0, 0, 0, 0] = 1
        ds.to_netcdf(delta)
        self.assertIn("share coastal donors", run().stderr)

    def test_oxygen_transfer_edges(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("oxygen_transfer", ADD.with_name("oxygen_transfer.py"))
        oxygen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(oxygen)
        b = np.array([[10., 10., 10., 10., 10., 10., 0., np.nan]])
        h = np.array([[20., 20., 10., 5., 0., 20., 20., 5.]])
        d = np.array([[-15., -1., -3., -3., 5., -20., -5., 1.]])
        for scale in (1, 1000):
            result, flags = oxygen.transfer(b, h/scale, d/scale, scale)
            np.testing.assert_allclose(result, [[2.5, 9.5, 7., 7., 15., 0., 0., np.nan]])
            np.testing.assert_equal(flags, [[1., 1., 0., 0., 0., 1., 1., np.nan]])
        for unit in ("Mol m-3", "µmol/kg", "", None):
            with self.assertRaises(ValueError):
                oxygen.factor(unit)
        for invalid in ((-b, h, d), (b, -h, d), (b, h, d-21)):
            with self.assertRaises(ValueError):
                oxygen.transfer(*invalid, 1)

    def test_log_ratio_factor_bounds_mask_extremes(self):
        base = self.root/'base.nc'; future_path = self.root/'future.nc'; out = self.root/'out'
        baseline = self.field(1.).rename('chl')
        future_values = baseline.values.copy()
        future_values[0, 0, 0, 0] = 2.
        future_values[0, 0, 0, 1] = 200.
        future_values[0, 0, 1, 0] = 0.005
        future = baseline.copy(data=future_values).assign_coords(time=[np.datetime64('2050-01-01')])
        baseline.to_netcdf(base); future.to_netcdf(future_path)
        result = self.run_script(
            DELTA, VAR='chl', BASELINE_FILE=str(base), FUTURE_FILE=str(future_path),
            OUT_DIR=str(out), OUT_PREFIX='fixture', DELTA_MODE='log_ratio',
            LOG_RATIO_MIN_FACTOR='0.01', LOG_RATIO_MAX_FACTOR='100',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with xr.open_dataset(out/'fixture_delta_future_minus_baseline.nc') as ds:
            self.assertAlmostEqual(float(ds.chl[0, 0, 0, 0]), np.log(2.))
            self.assertTrue(np.isnan(ds.chl[0, 0, 0, 1]))
            self.assertTrue(np.isnan(ds.chl[0, 0, 1, 0]))
            self.assertEqual(ds.chl.attrs['log_ratio_factor_rejected_cells'], 2)
            np.testing.assert_array_equal(
                ds.chl_log_ratio_qc_valid[0, 0], np.array([[1, 0], [0, 1]])
            )

    def test_log_ratio_qc_mask_survives_operational_fill(self):
        base = self.root/'base.nc'; anomaly = self.root/'anomaly.nc'; out = self.root/'out'
        baseline = self.field(2.).rename('chl')
        delta = self.field(0.).rename('chl').assign_coords(time=[np.datetime64('2050-01-01')])
        delta.values[0, 0, 0, 0] = np.nan
        qc = xr.ones_like(delta, dtype=np.int8).rename('chl_log_ratio_qc_valid')
        qc.values[0, 0, 0, 0] = 0
        baseline.to_netcdf(base)
        xr.Dataset({'chl': delta, 'chl_log_ratio_qc_valid': qc}).to_netcdf(anomaly)
        result = self.run_script(
            ADD, VAR='chl', BASELINE_FILE=str(base), ANOMALY_FILE=str(anomaly),
            OUT_DIR=str(out), OUT_PREFIX='fixture', FUTURE_TAG='2050-2060',
            ANOMALY_MODE='log_ratio', COASTAL_FILL='yes',
            COASTAL_FILL_METHOD='nearest', COASTAL_FILL_REQUIRE_COMPLETE='yes',
            FILL_TOP_MISSING='yes', FILL_TOP_MISSING_ANOMALY='yes',
            REGRID_OUTPUT='no',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        product = next(out.glob('*.nc'))
        with xr.open_dataset(product) as ds:
            self.assertTrue(np.isnan(ds.chl[0, 0, 0, 0]))
            self.assertEqual(int(ds.chl_log_ratio_qc_valid[0, 0, 0, 0]), 0)

    def test_remap_restores_climatology_time_encoding(self):
        import datetime as dt
        import netCDF4

        source = self.root/'source.nc'
        destination = self.root/'destination.nc'
        units = 'days since 2030-01-01 00:00:00'
        start, end = dt.datetime(2030, 7, 1), dt.datetime(2040, 7, 31)
        midpoint = start + dt.timedelta(days=(end-start).days//2)
        expected_time = netCDF4.date2num([midpoint], units, 'proleptic_gregorian')
        expected_bounds = netCDF4.date2num([[start, end]], units, 'proleptic_gregorian')
        scientific_attrs = dict(climatology_product_type='monthly', climatology_month=np.int32(7),
                                climatology_selected_timesteps='11',
                                climatology_window_start='2030-07-01', climatology_window_end='2040-07-31',
                                downscaling_baseline_file='/fixture/baseline.nc',
                                downscaling_anomaly_file='/fixture/anomaly.nc',
                                downscaling_coastal_mask_file='/fixture/mask.nc',
                                log_ratio_qc_mask_variable='chl_log_ratio_qc_valid')
        with netCDF4.Dataset(source, 'w') as ds:
            ds.setncatts(scientific_attrs)
            ds.createDimension('time', 1)
            ds.createDimension('bnds', 2)
            time = ds.createVariable('time', 'i8', ('time',))
            time.units = 'days since 2030-01-01 00:00:00'
            time.calendar = 'proleptic_gregorian'
            time.climatology = 'time_bnds'
            time[:] = expected_time
            bounds = ds.createVariable('time_bnds', 'i8', ('time', 'bnds'))
            bounds.units = time.units
            bounds.calendar = time.calendar
            bounds[:] = expected_bounds
            data = ds.createVariable('chl', 'f4', ('time',))
            data[:] = [2.]
            data.setncatts(dict(units='mg m-3', anomaly_mode='log_ratio',
                               anomaly_apply_formula='baseline * exp(anomaly)'))
        def make_destination(include_bounds=True):
            with netCDF4.Dataset(destination, 'w', format='NETCDF4_CLASSIC') as ds:
                ds.createDimension('time', 1)
                ds.createDimension('bnds', 2)
                time = ds.createVariable('time', 'f8', ('time',))
                time.units = 'days since 2035-07-02 00:00:00'
                time.calendar = 'proleptic_gregorian'
                time.climatology = 'climatology_bnds'
                time.bounds = 'climatology_bnds'
                time[:] = [0]
                if include_bounds:
                    bounds = ds.createVariable('climatology_bnds', 'f8', ('time', 'bnds'))
                    bounds[:] = [[0, 4017]]
                data = ds.createVariable('chl', 'f4', ('time',))
                data[:] = [2.]
                data.units = 'lost'
                data.anomaly_mode = 'lost'

        make_destination()
        result = subprocess.run(
            [sys.executable, '-', str(source), str(destination)],
            input=embedded(ADD, 'PY_RESTORE_CLIMATOLOGY_TIME'),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with netCDF4.Dataset(destination) as ds:
            self.assertEqual(ds.variables['time'].units, 'days since 2030-01-01 00:00:00')
            self.assertEqual(ds.variables['time'].climatology, 'time_bnds')
            self.assertNotIn('climatology_bnds', ds.variables)
            self.assertEqual(ds.variables['time_bnds'].dtype, np.dtype('float64'))
            self.assertEqual(ds.data_model, 'NETCDF4_CLASSIC')
            self.assertNotIn('bounds', ds.variables['time'].ncattrs())
            np.testing.assert_allclose(ds.variables['time'][:], expected_time)
            np.testing.assert_allclose(ds.variables['time_bnds'][:], expected_bounds)
            for name, expected in scientific_attrs.items():
                self.assertEqual(ds.getncattr(name), expected)
            self.assertEqual(ds.variables['chl'].units, 'mg m-3')
            self.assertEqual(ds.variables['chl'].anomaly_mode, 'log_ratio')
            self.assertEqual(ds.variables['chl'].anomaly_apply_formula, 'baseline * exp(anomaly)')
            np.testing.assert_array_equal(ds.variables['chl'][:], [2.])
            self.assertEqual(
                ds.variables['time_bnds'].units,
                'days since 2030-01-01 00:00:00',
            )
        make_destination(include_bounds=False)
        result = subprocess.run([sys.executable, '-', str(source), str(destination)],
                                input=embedded(ADD, 'PY_RESTORE_CLIMATOLOGY_TIME'),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with netCDF4.Dataset(destination) as ds:
            self.assertEqual(ds.variables['time_bnds'].dtype, np.dtype('float64'))
            np.testing.assert_array_equal(ds.variables['time_bnds'][:], expected_bounds)
        # Whole-window remaps should also canonicalize CDO's renamed bounds.
        with netCDF4.Dataset(source, 'r+') as ds:
            ds.climatology_product_type = 'whole'
        make_destination()
        result = subprocess.run([sys.executable, '-', str(source), str(destination)],
                                input=embedded(ADD, 'PY_RESTORE_CLIMATOLOGY_TIME'),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with netCDF4.Dataset(destination) as ds:
            self.assertEqual(ds.variables['time'].climatology, 'time_bnds')
            self.assertNotIn('climatology_bnds', ds.variables)
            np.testing.assert_allclose(ds.variables['time_bnds'][:], expected_bounds)

    def test_real_add_and_mismatch(self):
        base = self.root/'base.nc'; anomaly = self.root/'anomaly.nc'; out = self.root/'out'
        self.field(2.).to_netcdf(base); self.field(4., '2050-01-01').to_netcdf(anomaly)
        env = dict(VAR='thetao', BASELINE_FILE=str(base), ANOMALY_FILE=str(anomaly), OUT_DIR=str(out), OUT_PREFIX='fixture', FUTURE_TAG='2050-2060', COASTAL_FILL='no', FILL_TOP_MISSING='no')
        result = self.run_script(ADD, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        product = next(out.glob('*.nc'))
        with xr.open_dataset(product) as ds: np.testing.assert_allclose(ds.thetao, 6.)
        original = product.read_bytes()
        self.field().isel(lon=slice(None, None, -1)).to_netcdf(anomaly)
        result = self.run_script(ADD, **env)
        self.assertNotEqual(result.returncode, 0); self.assertEqual(product.read_bytes(), original)

    def test_integrity_rejects_empty_and_missing_time_bounds(self):
        products = self.root/'products'; products.mkdir()
        report = self.root/'audit.csv'
        env = dict(PRODUCT_ROOT=str(products), OUT_FILE=str(report))
        self.assertNotEqual(self.run_script(AUDIT, **env).returncode, 0)
        file = products/'future/Model/r1i1p1f1/ssp585/thetao/2050-2060/0p05/Model_ssp585_thetao_2050-2060_0p05.nc'
        file.parent.mkdir(parents=True); self.field(time='2055-01-01').to_netcdf(file)
        result = self.run_script(AUDIT, **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing_time_bounds', report.read_text())
        self.assertEqual(self.run_script(AUDIT, **env, FAIL_ON_ISSUE='no').returncode, 0)

        # CDO can rename time_bnds while retaining the CF climatology
        # reference. The audit must follow that reference rather than require
        # one hard-coded auxiliary-variable name.
        field = self.field(time='2055-01-01').to_dataset()
        field['climatology_bnds'] = xr.DataArray(
            np.array([[np.datetime64('2050-01-01'), np.datetime64('2060-12-31')]]),
            dims=('time', 'bnds'),
            coords={'time': field.time, 'bnds': [0, 1]},
        )
        field.time.attrs['climatology'] = 'climatology_bnds'
        field.to_netcdf(file)
        result = self.run_script(AUDIT, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(',ok,', report.read_text())

    def test_expected_missing_product_is_reported(self):
        products = self.root/'products'; products.mkdir()
        expected = self.root/'expected.txt'; expected.write_text('future/missing.nc\n')
        report = self.root/'report.csv'
        result = self.run_script(AUDIT, PRODUCT_ROOT=str(products), OUT_FILE=str(report), EXPECTED_FILES=str(expected))
        self.assertNotEqual(result.returncode, 0); self.assertIn('missing_product', report.read_text())

    def test_organizer_resumes_missing_files_and_rejects_different_copy(self):
        source = self.root/'downscaled/Model/r1i1p1f1/ssp585/thetao/0p05/2050-2060'; source.mkdir(parents=True)
        (source/'one.nc').write_bytes(b'one'); (source/'two.nc').write_bytes(b'two')
        products = self.root/'products'; target = products/'future/Model/r1i1p1f1/ssp585/thetao/2050-2060/0p05'; target.mkdir(parents=True)
        (target/'one.nc').write_bytes(b'one')
        tool = ROOT/'scripts/tools/organize_ocean_downscaling_products.sh'
        env = dict(PRODUCT_ROOT=str(products), DOWNSCALED_ROOT=str(self.root/'downscaled'), ORGANIZE_SCOPE='future', VAR='thetao', WINDOW='2050-2060', MODELS='Model', NPROC='2')
        result = self.run_script(tool, **env)
        self.assertEqual(result.returncode, 0, result.stderr); self.assertEqual((target/'two.nc').read_bytes(), b'two')
        (target/'one.nc').write_bytes(b'partial')
        result = self.run_script(tool, **env)
        self.assertNotEqual(result.returncode, 0); self.assertEqual((target/'one.nc').read_bytes(), b'partial')

    def test_delivery_selection_for_roots_and_subtrees(self):
        names = ('split_ocean_downscaling_products_by_depth.sh',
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
            if name.startswith('split_'):
                for var in ('o2', 'chl'):
                    result = subprocess.run(['bash', '-c', shell], env=dict(
                        self.env, VARS='o2', MODEL_SELECTION_ROOT='/products/future/ensemble',
                        CASE_PATH=f'model_mean/ssp585/{var}/2090-2100/0p05/file.nc'),
                        capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, var == 'o2', result.stderr)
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
                        self.env, FUTURE_MODELS='auto', MODEL_SELECTION_ROOT=root,
                        CASE_PATH=tail), capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, accepted, (name, relative, subtree, result.stderr))
            result = subprocess.run(['bash', '-c', shell], env=dict(
                self.env, FUTURE_MODELS='Selected', MODEL_SELECTION_ROOT='/products',
                CASE_PATH='future/New-CMIP6/r1/file.nc'), capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            for model, exclude, accepted in [('Selected', 'cesm_f09_g16 legacy_downscaled_rcp85', True),
                                             ('cesm_f09_g16', 'cesm_f09_g16 legacy_downscaled_rcp85', False),
                                             ('cesm_f09_g16', '', True)]:
                result = subprocess.run(['bash', '-c', shell], env=dict(
                    self.env, FUTURE_MODELS=model, EXCLUDE_FUTURE_MODELS=exclude,
                    MODEL_SELECTION_ROOT='/products', CASE_PATH=f'future/{model}/r1/file.nc'),
                    capture_output=True)
                self.assertEqual(result.returncode == 0, accepted, (name, model, exclude))

    def test_organizer_default_excludes_retired_models_and_fallback(self):
        downscaled = self.root/'downscaled'
        for model in ('New-CMIP6', 'cesm_f09_g16'):
            source = downscaled/model/'r1/ssp585/thetao/0p05/2050-2060'
            source.mkdir(parents=True); (source/'one.nc').write_bytes(model.encode())
        legacy = self.root/'legacy/thetao/2050-2060'
        legacy.mkdir(parents=True); (legacy/'old.nc').write_bytes(b'legacy')
        products = self.root/'products'
        env = dict(PRODUCT_ROOT=str(products), DOWNSCALED_ROOT=str(downscaled),
                   CESM_LEGACY_DOWNSCALED_ROOT=str(self.root/'legacy'),
                   ORGANIZE_SCOPE='future', VAR='thetao', WINDOW='2050-2060', MODELS='auto', NPROC='1')
        tool = ROOT/'scripts/tools/organize_ocean_downscaling_products.sh'
        result = self.run_script(tool, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list((products/'future').iterdir()), [products/'future/New-CMIP6'])
        self.assertEqual(next(products.rglob('one.nc')).read_bytes(), b'New-CMIP6')
        # With no accepted modern source, the existing legacy fallback stays excluded.
        result = self.run_script(tool, **dict(env, DOWNSCALED_ROOT=str(self.root/'absent')))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((products/'future/legacy_downscaled_rcp85').exists())

    def test_product_runners_forward_default_exclusions(self):
        bindir = self.root/'bin'; bindir.mkdir()
        # No cluster directories or jobs are created: intercept only runner setup/submission.
        for name, body in [('mkdir', 'exit 0'), ('sbatch', 'printf "%s\\n" "$@" >> "$CAPTURE"; echo 12345')]:
            stub = bindir/name; stub.write_text('#!/bin/bash\n' + body + '\n'); stub.chmod(0o755)
        # macOS Bash 3 lacks mapfile. Supply only the -t array-reading operation
        # for this submission harness; production still requires Bash 4+.
        startup = self.root/'bash_env'
        startup.write_text(r"""if ! type mapfile >/dev/null 2>&1; then
mapfile() {
    [[ "$1" == "-t" && "$#" == 2 ]] || return 2
    local destination="$2" item index=0
    unset "$destination"
    while IFS= read -r item; do
        eval "$destination[$index]=\"\$item\""
        index=$((index + 1))
    done
    return 0
}
fi
""")
        runners = [p for p in (ROOT/'scripts/runners/products').glob('*.sh')
                   if 'EXCLUDE_FUTURE_MODELS-cesm_f09_g16' in p.read_text()]
        self.assertEqual({runner.name for runner in runners}, {
            'run_split_ocean_downscaling_products_by_depth.sh',
            'run_organize_ocean_downscaling_products.sh',
            'run_export_ocean_downscaling_products_bydepth_to_csv.sh',
            'run_export_ocean_downscaling_products_depths_to_parquet.sh',
        })
        source = self.root/'products'
        (source/'baseline/thetao').mkdir(parents=True)
        (source/'future/New-CMIP6').mkdir(parents=True)
        (source/'future/cesm_f09_g16').mkdir(parents=True)
        bash_major = int(subprocess.check_output(['bash', '-c', 'echo "${BASH_VERSINFO[0]}"'], text=True))
        for runner in runners:
            if bash_major < 4 and '${MAX_DEPTH_M,,}' in runner.read_text():
                # Lowercase expansion cannot be emulated by a function in Bash 3.
                # These two runners are fully exercised on the production Bash 4+.
                with self.subTest(runner=runner.name):
                    self.skipTest('Full runner requires Bash 4+ lowercase expansion')
                continue
            capture = self.root/'submission.txt'
            if capture.exists(): capture.unlink()
            result = self.run_script(runner, PATH=str(bindir)+os.pathsep+self.env['PATH'],
                CAPTURE=str(capture), BASH_ENV=str(startup), SOURCE_ROOT=str(source), IN_ROOT=str(source),
                PRODUCT_ROOT=str(source), FUTURE_MODELS='auto', MODELS='auto',
                VARS='thetao', WINDOWS='2050-2060', EXCLUDE_NODES='fixture-node')
            self.assertEqual(result.returncode, 0, (runner.name, result.stdout, result.stderr))
            submitted = capture.read_text()
            self.assertIn('EXCLUDE_FUTURE_MODELS', submitted, runner.name)
            self.assertIn('cesm_f09_g16 legacy_downscaled_rcp85', submitted, runner.name)

    def daily_field(self, name, year, month, count, calendar='standard', offsets=None):
        import netCDF4
        dates = netCDF4.num2date(np.arange(count) if offsets is None else offsets,
            f'days since {year:04d}-{month:02d}-01', calendar=calendar,
            only_use_cftime_datetimes=True)
        data = xr.DataArray(np.arange(len(dates)*4, dtype=float).reshape(len(dates), 2, 2),
            dims=('time', 'lat', 'lon'), name='thetao',
            coords={'time': dates, 'lat': [-1., 1.], 'lon': [0., 2.]})
        data.lat.attrs['units'] = 'degrees_north'
        data.lon.attrs['units'] = 'degrees_east'
        path = self.root/name
        data.to_netcdf(path)
        return path

    def test_daily_calendar_coverage_and_conflicting_versions(self):
        workers = [ROOT/'scripts/core/temporal_aggregate_regrid.slurm.sh',
                   ROOT/'scripts/bash/download_GLORYS_parallel.sh']
        self.assertEqual(embedded(workers[0], 'PY_DAILY_COVERAGE'),
                         embedded(workers[1], 'PY_DAILY_COVERAGE'))
        for year, month, count, calendar in [(2001, 2, 28, 'standard'),
                (2000, 2, 29, 'standard'), (2001, 4, 30, 'standard'),
                (2001, 1, 31, 'standard'), (2000, 2, 28, 'noleap'),
                (2001, 2, 30, '360_day'), (2001, 2, 29, 'all_leap')]:
            source = self.daily_field('daily.nc', year, month, count, calendar)
            for worker in workers:
                result = subprocess.run([sys.executable, '-', str(year), str(month), str(source)],
                    input=embedded(worker, 'PY_DAILY_COVERAGE'), capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
        for offsets, message in [(range(27), 'Missing days'),
                                 ([0, 0], 'duplicate'), ([28], 'out-of-month')]:
            source = self.daily_field('bad.nc', 2001, 2, 0, offsets=offsets)
            for worker in workers:
                result = subprocess.run([sys.executable, '-', '2001', '2', str(source)],
                    input=embedded(worker, 'PY_DAILY_COVERAGE'), capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
        source = self.daily_field('complete.nc', 2001, 2, 28)
        result = subprocess.run([sys.executable, '-', '2001', '2', str(source), str(source)],
            input=embedded(workers[0], 'PY_DAILY_COVERAGE'), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('duplicate', result.stderr)
        import netCDF4
        with netCDF4.Dataset(source, 'a') as ds:
            ds.variables['time'].calendar = 'unknown'
        result = subprocess.run([sys.executable, '-', '2001', '2', str(source)],
            input=embedded(workers[0], 'PY_DAILY_COVERAGE'), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unsupported calendar', result.stderr)
        for paths, message in [([], 'Missing days'), ([str(self.root/'absent.nc')], 'failed')]:
            result = subprocess.run([sys.executable, '-', '2001', '2', *paths],
                input=embedded(workers[0], 'PY_DAILY_COVERAGE'), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)

    def preparation_shell(self):
        text = (ROOT/'scripts/core/temporal_aggregate_regrid.slurm.sh').read_text()
        helpers = text[text.index('detect_gridtype() {'):text.index('export CDO')]
        # Function harness avoids HPC setup; emulate mapfile -t on macOS Bash 3.
        compat = r'''
if ! type mapfile >/dev/null 2>&1; then
mapfile() {
  local destination="$2" item index=0
  unset "$destination"
  while IFS= read -r item; do
    eval "$destination[$index]=\"\$item\""
    index=$((index + 1))
  done
  return 0
}
fi
'''
        return compat + helpers

    def preparation_env(self):
        import shutil
        (self.root/'parts').mkdir(exist_ok=True)
        grid = self.root/'grid.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\nxfirst = 0\nxinc = 2\nyfirst = -1\nyinc = 2\n')
        return dict(self.env, CDO=shutil.which('cdo'), VAR='thetao',
                    PARTS=str(self.root/'parts'), GRIDFILE=str(grid), METHOD='remapbil',
                    DATASET_LABEL='fixture', INPUT_TIMESTEP='daily', FILE_GLOB='*.nc',
                    INROOT=str(self.root/'raw'), OVERWRITE_OUTPUTS='yes',
                    OUTPUT_CHUNK_TYPE='inherit')

    def test_preparation_real_values_failures_and_output_locks(self):
        import shutil
        env = self.preparation_env()
        env['OUTPUT_CHUNK_TYPE'] = 'auto'
        source = self.daily_field('source.nc', 2001, 2, 28)
        folder = self.root/'raw/2001/02'
        folder.mkdir(parents=True)
        shutil.copyfile(source, folder/'daily.nc')
        output = self.root/'parts/fixture_thetao_200102.monmean.grid.nc'
        expected = self.root/'expected.nc'
        subprocess.run([env['CDO'], '-s', '-O', 'remapbil,'+env['GRIDFILE'], '-monmean',
                        '-selname,thetao', str(source), str(expected)], check=True, capture_output=True)
        shell = self.preparation_shell() + '\nprocess_month 2001 02'
        result = subprocess.run(['bash', '-c', shell], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with xr.open_dataset(output) as actual, xr.open_dataset(expected) as reference:
            xr.testing.assert_allclose(actual, reference)
        accepted = output.read_bytes()
        shutil.copyfile(source, folder/'duplicate.nc')
        result = subprocess.run(['bash', '-c', shell], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_bytes(), accepted)
        (folder/'duplicate.nc').unlink()
        lock = Path(str(output)+'.lock')
        lock.mkdir()
        result = subprocess.run(['bash', '-c', shell], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(lock.exists())
        self.assertEqual(output.read_bytes(), accepted)
        lock.rmdir()
        # Hold one actual writer at the remap boundary; a second writer must fail.
        import time
        blocker = self.root/'cdo_block'
        blocker.write_text('#!/bin/bash\nfor arg in "$@"; do case "$arg" in remap*)\n'
            'touch "$READY"\nfor attempt in {1..100}; do\n'
            '[[ -f "$RELEASE" ]] && break\nsleep 0.05\ndone\n'
            '[[ -f "$RELEASE" ]] || exit 88\n;; esac; done\nexec "'+env['CDO']+'" "$@"\n')
        blocker.chmod(0o755)
        ready, release = self.root/'ready', self.root/'release'
        writer = subprocess.Popen(['bash', '-c', shell], env=dict(env,
            CDO=str(blocker), READY=str(ready), RELEASE=str(release)),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and writer.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            other = subprocess.run(['bash', '-c', shell], env=env, capture_output=True, text=True)
            self.assertNotEqual(other.returncode, 0)
            self.assertIn('Output locked', other.stderr)
            self.assertEqual(output.read_bytes(), accepted)
        finally:
            release.touch()
            stdout, stderr = writer.communicate(timeout=10)
        self.assertEqual(writer.returncode, 0, stderr)
        accepted = output.read_bytes()
        stub = self.root/'cdo_fail'
        stub.write_text('#!/bin/bash\nfor last; do :; done\n'
            'for arg in "$@"; do case "$arg" in remap*)\n'
            'if [[ "$INVALID" == yes ]]; then printf corrupt > "$last"; exit 0; fi\n'
            'exit 7;; esac; done\nexec "'+env['CDO']+'" "$@"\n')
        stub.chmod(0o755)
        for call, destination in [('process_month 2001 02', output),
                ('process_timeseries_file "$SOURCE"', self.root/'parts/source.grid.nc')]:
            destination.write_bytes(accepted)
            for invalid in ('yes', 'no'):
                result = subprocess.run(['bash', '-c', self.preparation_shell()+'\n'+call],
                    env=dict(env, CDO=str(stub), SOURCE=str(source), INVALID=invalid),
                    capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(destination.read_bytes(), accepted)
        self.assertFalse(list((self.root/'parts').glob('*.lock')))
        self.assertFalse(list((self.root/'parts').glob('*.work.*')))
        # Successful monthly time-series regridding retains the old calculation.
        result = subprocess.run(['bash', '-c', self.preparation_shell()+'\nprocess_timeseries_file "$SOURCE"'],
            env=dict(env, SOURCE=str(source)), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        subprocess.run([env['CDO'], '-s', '-O', 'remapbil,'+env['GRIDFILE'],
                        '-selname,thetao', str(source), str(expected)], check=True, capture_output=True)
        with xr.open_dataset(self.root/'parts/source.grid.nc') as actual, xr.open_dataset(expected) as reference:
            xr.testing.assert_allclose(actual, reference)
        # Incremental runs retain already-published monthly and time-series
        # outputs without invoking CDO again.
        for call, destination in [
                ('process_month 2001 02', output),
                ('process_timeseries_file "$SOURCE"', self.root/'parts/source.grid.nc')]:
            accepted = destination.read_bytes()
            result = subprocess.run(
                ['bash', '-c', self.preparation_shell()+'\n'+call],
                env=dict(env, SOURCE=str(source), OVERWRITE_OUTPUTS='no', CDO='/missing/cdo'),
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('[SKIP] Existing output retained', result.stdout)
            self.assertEqual(destination.read_bytes(), accepted)

    def test_glorys_automatic_chunks_preserve_fields_and_missing_values(self):
        import netCDF4 as nc
        # One full GLORYS horizontal field exercises the size at which CDO 2.4
        # switches grid chunks to lines. This is a local correctness fixture,
        # not a throughput benchmark or a cluster job.
        source, output = self.root/'rows.nc', self.root/'auto.nc'
        with nc.Dataset(source, 'w', format='NETCDF4_CLASSIC') as ds:
            for name, size in [('time', None), ('depth', 1), ('lat', 3601), ('lon', 7200), ('bnds', 2)]:
                ds.createDimension(name, size)
            time = ds.createVariable('time', 'f8', ('time',))
            time.units = 'days since 2006-01-01'
            time.calendar = 'standard'
            time.bounds = 'time_bnds'
            time[:] = [45.5]
            ds.createVariable('time_bnds', 'f8', ('time', 'bnds'))[:] = [[31., 59.]]
            for name, values, units in [
                    ('depth', [0.5], 'm'),
                    ('lat', np.linspace(-90., 90., 3601), 'degrees_north'),
                    ('lon', np.arange(7200)*0.05-180., 'degrees_east')]:
                coordinate = ds.createVariable(name, 'f8', (name,))
                coordinate[:] = values
                coordinate.units = units
            ds.variables['depth'].positive = 'down'
            field = ds.createVariable('so', 'f4', ('time', 'depth', 'lat', 'lon'),
                                      chunksizes=(1, 1, 1, 7200), fill_value=-32767.)
            field.units = '1e-3'
            field[:] = np.float32(35.)
            field[0, 0, :3, :] = -32767.
            field[0, 0, 1800, 3600] = np.float32(34.125)
        env = self.preparation_env()
        result = subprocess.run(
            ['bash', '-c', self.preparation_shell()+'\nremap_prepared_output copy "$SOURCE" "$OUTPUT"'],
            env=dict(env, OUTPUT_CHUNK_TYPE='auto', SOURCE=str(source), OUTPUT=str(output)),
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        # Exercise the documented replacement, including exact data comparison,
        # coordinate validation, publication and removal of the sibling workspace.
        import shutil
        production_copy = self.root/'repack.nc'
        shutil.copyfile(source, production_copy)
        documentation = (ROOT/'README.md').read_text().split(
            'Existing prepared files are not changed by a Git update', 1)[1]
        recipe = documentation.split('```bash\n', 1)[1].split('\n```', 1)[0]
        recipe = recipe.replace(
            'file="/home/SB5/reanalysis/glorys12v1/monthly_0p05/so/parts/glorys12v1_so_200602.monmean.0p05.nc"',
            'file="$SOURCE"')
        result = subprocess.run(['bash', '-c', recipe],
            env=dict(self.env, SOURCE=str(production_copy)), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[REPACKED]', result.stdout)
        self.assertFalse(Path(str(production_copy)+'.lock').exists())
        self.assertFalse(list(self.root.glob('repack.nc.rechunk.*')))
        with nc.Dataset(production_copy) as ds:
            self.assertGreater(ds.variables['so'].chunking()[2], 1)
        with nc.Dataset(source) as original, nc.Dataset(output) as actual:
            field = actual.variables['so']
            self.assertEqual(field.shape, (1, 1, 3601, 7200))
            chunks = field.chunking()
            self.assertIsInstance(chunks, list)
            self.assertEqual(chunks[:2], [1, 1])
            self.assertGreater(chunks[2], 1)
            self.assertEqual(chunks[3], 7200)
            self.assertEqual(field.dtype, original.variables['so'].dtype)
            self.assertEqual(field.units, original.variables['so'].units)
            self.assertEqual(field._FillValue, original.variables['so']._FillValue)
            self.assertFalse(field.filters()['zlib'])
            for name in ('depth', 'lat', 'lon'):
                np.testing.assert_array_equal(actual.variables[name][:], original.variables[name][:])
            for ds in (original, actual):
                time = ds.variables['time']
                dates = nc.num2date(time[:], time.units, time.calendar)
                bounds = nc.num2date(ds.variables[time.bounds][:], time.units, time.calendar)
                if ds is original:
                    expected_dates, expected_bounds = dates, bounds
                else:
                    np.testing.assert_array_equal(dates, expected_dates)
                    np.testing.assert_array_equal(bounds, expected_bounds)
            for offset in range(0, 3601, 36):
                key = (0, 0, slice(offset, offset+36), slice(None))
                expected, values = original.variables['so'][key], field[key]
                np.testing.assert_array_equal(np.ma.getmaskarray(values), np.ma.getmaskarray(expected))
                np.testing.assert_array_equal(values.compressed(), expected.compressed())

    def test_glorys_preparation_passes_chunk_policy_to_worker(self):
        runner = ROOT/'scripts/runners/glorys/run_temporal_aggregate_regrid.sh'
        script = runner.read_text().replace(
            '/home/SB5/reanalysis/glorys12v1/monthly_0p05', str(self.root/'prepared')).replace(
            '/home/sandbox-sparc/cesmle-ocn-fetch/logs', str(self.root/'logs'))
        compatibility = self.preparation_shell().split('detect_gridtype() {', 1)[0]
        local_runner = self.root/'runner.sh'
        local_runner.write_text(compatibility+script)
        fake_bin = self.root/'bin'
        fake_bin.mkdir()
        capture = self.root/'submission.txt'
        sbatch = fake_bin/'sbatch'
        sbatch.write_text('#!/bin/sh\nprintf "%s\\n" "$OUTPUT_CHUNK_TYPE" >> "$CAPTURE"\necho 1234\n')
        sbatch.chmod(0o755)
        env = dict(self.env, PATH=str(fake_bin)+os.pathsep+self.env['PATH'],
                   VARS='so', YEARS='2006', MONTHS='02', EXCLUDE_NODES='hpc-09', CAPTURE=str(capture))
        env.pop('OUTPUT_CHUNK_TYPE', None)
        for settings in ({}, {'OUTPUT_CHUNK_TYPE': 'inherit'}):
            result = subprocess.run(['bash', str(local_runner)], env=dict(env, **settings),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(capture.read_text().splitlines(), ['auto', 'inherit'])
        result = subprocess.run(['bash', str(local_runner)], env=dict(env, OUTPUT_CHUNK_TYPE='bad'),
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(capture.read_text().splitlines(), ['auto', 'inherit'])

    def test_vertical_replacement_and_custom_target(self):
        import shutil
        tool = ROOT/'scripts/core/vertical_interpolate_to_reference.slurm.sh'
        source_dir = self.root/'input'
        source_dir.mkdir()
        source = source_dir/'field.nc'
        field = self.field()
        field.values[:, 0] = 0.
        field.values[:, 1] = 10.
        field.to_netcdf(source)
        target = self.root/'target.txt'
        target.write_text('zaxistype = depth_below_sea\nsize = 1\nname = lev\nunits = m\nlevels = 5\n')
        env = dict(IN_DIR=str(source_dir), OUT_DIR=str(self.root/'vertical'),
                   TARGET_REF_FILE=str(source), TARGET_ZAXIS_FILE=str(target),
                   SHARED_TMP_DIR=str(self.root/'shared'), SOURCE_ZDIM_NAME='lev',
                   SOURCE_UNITS_IN='m', SOURCE_UNITS_OUT='m', MAX_JOBS='2',
                   CDO=shutil.which('cdo'))
        result = self.run_script(tool, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.root/'vertical/field_on_reference.nc'
        with xr.open_dataset(output) as data:
            np.testing.assert_allclose(data.thetao.values, 5.)
        accepted = output.read_bytes()
        stub = self.root/'cdo_fail'
        stub.write_text('#!/bin/bash\ncase "$1" in intlevel*) exit 7;; esac\nexec "'+env['CDO']+'" "$@"\n')
        stub.chmod(0o755)
        result = self.run_script(tool, **dict(env, CDO=str(stub)))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('workers failed', result.stderr)
        self.assertEqual(output.read_bytes(), accepted)

    def test_glorys_download_skip_and_postdownload_validation(self):
        text = (ROOT/'scripts/bash/download_GLORYS_parallel.sh').read_text()
        functions = text[text.index('validate_daily_coverage() {'):text.index('# ========= Build per-month tasks')]
        functions += text[text.index('fetch_month() ('):text.index('export -f validate_daily_coverage')]
        source = self.daily_field('daily.nc', 2001, 2, 28)
        folder = self.root/'2001/02'
        folder.mkdir(parents=True)
        client = self.root/'client'
        client.write_text('#!/bin/bash\nprintf called >> "$MARKER"\ncp "$SOURCE" "$DEST/daily.nc"\n')
        client.chmod(0o755)
        env = dict(self.env, CM=str(client), SOURCE=str(source), DEST=str(folder),
                   MARKER=str(self.root/'calls'))
        command = functions+'\nfetch_month dataset regex "$DEST"'
        result = subprocess.run(['bash', '-c', command], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(['bash', '-c', command], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root/'calls').read_text(), 'called')
        (folder/'daily.nc').unlink()
        source = self.daily_field('incomplete.nc', 2001, 2, 27)
        result = subprocess.run(['bash', '-c', command], env=dict(env, SOURCE=str(source)),
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing days', result.stderr)
        # Duplicate versions stop before invoking the client.
        (folder/'duplicate.nc').write_bytes((folder/'daily.nc').read_bytes())
        calls = (self.root/'calls').read_text()
        result = subprocess.run(['bash', '-c', command], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('duplicate', result.stderr)
        self.assertEqual((self.root/'calls').read_text(), calls)

    def delivery_block(self, name, original=False):
        import re
        path = 'scripts/tools/' + name
        text = subprocess.check_output(['git', 'show', 'HEAD:'+path], cwd=ROOT, text=True) if original else (ROOT/path).read_text()
        blocks = re.findall(r"<<'PY'\n(.*?)\nPY", text, re.S)
        marker = {
            'split_ocean_downscaling_products_by_depth.sh': 'infile, out_dir, base, zdim',
            'export_ocean_downscaling_products_bydepth_to_csv.sh': 'infile, outfile, drop_missing_flag',
            'export_ocean_downscaling_products_to_parquet.sh': 'infile, outfile, drop_missing_flag',
            'export_ocean_downscaling_products_to_geotiff.sh': '    tmp_encoded_nc,',
        }[name]
        return next(block for block in blocks if marker in block)

    def run_delivery_block(self, code, args, **env):
        return subprocess.run([sys.executable, '-', *map(str, args)], input=code,
            env=dict(self.env, OVERWRITE='yes', **env), capture_output=True, text=True)

    def test_delivery_outputs_match_committed_calculations_and_survive_failure(self):
        import pandas as pd
        import rasterio
        volume = self.root/'thetao.nc'
        field = self.field()
        field.values[0, 0] = [[1., 2.], [3., np.nan]]
        field.values[0, 1] = [[4., 5.], [6., 7.]]
        field.to_netcdf(volume)
        surface = self.root/'thetao_depth_0000p000m.nc'
        field.isel(lev=0).to_netcdf(surface)
        names = ['split_ocean_downscaling_products_by_depth.sh',
                 'export_ocean_downscaling_products_bydepth_to_csv.sh',
                 'export_ocean_downscaling_products_to_parquet.sh',
                 'export_ocean_downscaling_products_to_geotiff.sh']
        for name in names:
            with self.subTest(tool=name):
                outputs = []
                args = None
                for original in (True, False):
                    dest = self.root/(name + ('_old' if original else '_new'))
                    dest.mkdir()
                    if 'split_' in name:
                        args = [volume, dest, 'thetao', 'lev', '3', '4', 'all']; pattern = '*.nc'
                    elif 'bydepth_to_csv' in name:
                        args = [surface, dest/'out.csv', 'yes']; pattern = '*.csv'
                    elif 'parquet' in name:
                        args = [surface, dest/'out.parquet', 'yes', 'pyarrow', surface.name, 'yes']; pattern = '*.parquet'
                    else:
                        args = [surface, dest/'out.tif', surface.name, 'thetao=100', '100',
                                'int16', 'LZW', dest/'part.csv', 'yes', 'yes', dest/'encoded.nc']
                        pattern = '*.tif'
                    result = self.run_delivery_block(self.delivery_block(name, original), args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    outputs.append(sorted(dest.glob(pattern)))
                    self.assertTrue(outputs[-1], name)
                self.assertEqual([p.name for p in outputs[0]], [p.name for p in outputs[1]])
                for old, new in zip(*outputs):
                    if pattern == '*.nc':
                        with xr.open_dataset(old) as a, xr.open_dataset(new) as b:
                            xr.testing.assert_identical(a, b)
                    elif pattern == '*.csv':
                        pd.testing.assert_frame_equal(pd.read_csv(old), pd.read_csv(new))
                    elif pattern == '*.parquet':
                        pd.testing.assert_frame_equal(pd.read_parquet(old), pd.read_parquet(new))
                    else:
                        with rasterio.open(old) as a, rasterio.open(new) as b:
                            np.testing.assert_array_equal(a.read(), b.read())
                            self.assertEqual(a.profile, b.profile)
                            self.assertEqual(a.tags(), b.tags())
                preserved = {p: p.read_bytes() for p in outputs[1]}
                # Fail at the final publication boundary after a valid candidate exists.
                failure = "import os\ndef refuse(*args, **kwargs): raise OSError('injected publication failure')\nos.replace = refuse\n"
                result = self.run_delivery_block(failure+self.delivery_block(name), args)
                self.assertNotEqual(result.returncode, 0, name)
                self.assertIn('injected publication failure', result.stderr)
                for path, data in preserved.items():
                    self.assertEqual(path.read_bytes(), data)
                self.assertFalse(list(outputs[1][0].parent.glob('*.lock')))
                self.assertFalse(list(outputs[1][0].parent.glob('.*.work.*')))
                # A pre-existing lock belongs to another writer and must survive.
                lock = Path(str(outputs[1][0])+'.lock')
                lock.mkdir()
                result = self.run_delivery_block(self.delivery_block(name), args)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(lock.exists())
                for path, data in preserved.items():
                    self.assertEqual(path.read_bytes(), data)
                lock.rmdir()

    def test_delivery_validation_rejects_corrupt_candidates(self):
        surface = self.root/'thetao_depth_0000p000m.nc'
        self.field().isel(lev=0).to_netcdf(surface)
        for name, extension in [('export_ocean_downscaling_products_bydepth_to_csv.sh', 'csv'),
                                ('export_ocean_downscaling_products_to_parquet.sh', 'parquet')]:
            final = self.root/('accepted.'+extension)
            final.write_bytes(b'previous accepted output')
            method = 'to_csv' if extension == 'csv' else 'to_parquet'
            fault = ("import pandas as pd\nfrom pathlib import Path\n"
                     "def corrupt(self, path, *a, **kw): Path(path).write_bytes(b'broken')\n"
                     f"pd.DataFrame.{method} = corrupt\n")
            args = [surface, final, 'yes']
            if extension == 'parquet':
                args += ['pyarrow', surface.name, 'yes']
            result = self.run_delivery_block(fault+self.delivery_block(name), args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(final.read_bytes(), b'previous accepted output')

    def test_geotiff_manifest_failure_lock_and_cli_backend(self):
        import shutil
        source_dir = self.root/'source'
        source_dir.mkdir()
        source = source_dir/'thetao_depth_0000p000m.nc'
        self.field().isel(lev=0).to_netcdf(source)
        output = self.root/'geotiffs'
        startup = self.root/'bash_env'
        startup.write_text(self.preparation_shell().split('detect_gridtype() {')[0])
        tool = ROOT/'scripts/tools/export_ocean_downscaling_products_to_geotiff.sh'
        env = dict(IN_ROOT=str(source_dir), OUT_ROOT=str(output),
                   GEOTIFF_PYTHON=sys.executable, OVERWRITE='yes', NPROC='1',
                   BASH_ENV=str(startup))
        result = self.run_script(tool, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        final = output/'thetao_depth_0000p000m.tif'
        manifest = output/'geotiff_manifest.csv'
        accepted, record = final.read_bytes(), manifest.read_bytes()
        with manifest.open() as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row['geotiff_file'], str(final))
        self.assertEqual(row['publication_status'], 'validated_replacement')
        # Keep the valid input first so preflight passes; a later worker must fail.
        (source_dir/'zzz_invalid.nc').write_bytes(b'corrupt')
        result = self.run_script(tool, **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(manifest.read_bytes(), record)
        self.assertFalse(list(output.glob('.geotiff_run.*')))
        (source_dir/'zzz_invalid.nc').unlink()
        accepted = final.read_bytes()
        lock = output/'geotiff_manifest.csv.lock'
        lock.mkdir()
        result = self.run_script(tool, **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(lock.exists())
        self.assertEqual(final.read_bytes(), accepted)
        self.assertEqual(manifest.read_bytes(), record)
        lock.rmdir()
        # Skipping now requires provenance to match current inputs and settings.
        result = self.run_script(tool, **dict(env, OVERWRITE='no'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(final.read_bytes(), accepted)
        with manifest.open() as handle:
            skipped = next(csv.DictReader(handle))
        self.assertEqual(skipped['publication_status'], 'fresh_existing')
        self.assertEqual(skipped['scale_factor'], row['scale_factor'])
        self.assertEqual(skipped['min_real'], row['min_real'])
        fresh_record = manifest.read_bytes()
        changed = self.field(value=9.).isel(lev=0)
        changed.to_netcdf(source)
        result = self.run_script(tool, **dict(env, OVERWRITE='no', SCALE_FACTORS='thetao=1000'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('provenance does not match', result.stderr)
        self.assertEqual(final.read_bytes(), accepted)
        self.assertEqual(manifest.read_bytes(), fresh_record)
        # Exercise the supported CLI-only writer/readback without Python GDAL.
        if shutil.which('gdal_translate') and shutil.which('gdalinfo'):
            code = self.delivery_block(tool.name)
            prefix = """import builtins
real_import = builtins.__import__
def without_raster_bindings(name, *args, **kwargs):
    if name.split('.')[0] in ('rasterio', 'osgeo'):
        raise ImportError('CLI-only fixture')
    return real_import(name, *args, **kwargs)
builtins.__import__ = without_raster_bindings
"""
            args = [source, output/'cli.tif', source.name, 'thetao=100', '100',
                    'int16', 'LZW', output/'cli.csv', 'yes', 'yes', output/'encoded.nc']
            result = self.run_delivery_block(prefix+code, args)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_delivery_concurrent_publication_and_interruption(self):
        import time
        names = ['split_ocean_downscaling_products_by_depth.sh',
                 'export_ocean_downscaling_products_bydepth_to_csv.sh',
                 'export_ocean_downscaling_products_to_parquet.sh',
                 'export_ocean_downscaling_products_to_geotiff.sh']
        helpers = []
        for name in names:
            block = self.delivery_block(name)
            node = next(n for n in ast.parse(block).body if isinstance(n, ast.FunctionDef) and n.name == 'atomic_product')
            helpers.append('@contextmanager\n' + ast.get_source_segment(block, node))
        self.assertTrue(all(helper == helpers[0] for helper in helpers))
        helper = 'from contextlib import contextmanager\nimport os, shutil, signal, tempfile, sys, time\n'+helpers[0]
        final = self.root/'accepted'
        final.write_bytes(b'old')
        ready = self.root/'ready'
        script = helper + '''
with atomic_product(sys.argv[1]) as candidate:
    open(candidate, 'wb').write(b'new')
    open(sys.argv[2], 'w').close()
    time.sleep(10)
'''
        writer = subprocess.Popen([sys.executable, '-c', script, str(final), str(ready)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and writer.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            other = subprocess.run([sys.executable, '-c',
                helper+'\nwith atomic_product(sys.argv[1]): pass', str(final)],
                capture_output=True, text=True)
            self.assertNotEqual(other.returncode, 0)
            self.assertIn('Output locked', other.stderr)
            self.assertEqual(final.read_bytes(), b'old')
        finally:
            writer.terminate()
            writer.communicate(timeout=5)
        self.assertNotEqual(writer.returncode, 0)
        self.assertEqual(final.read_bytes(), b'old')
        self.assertFalse(Path(str(final)+'.lock').exists())
        self.assertFalse(list(self.root.glob('.*.work.*')))

    def test_delivery_shell_propagates_writer_failure(self):
        names = ['split_ocean_downscaling_products_by_depth.sh',
                 'export_ocean_downscaling_products_bydepth_to_csv.sh',
                 'export_ocean_downscaling_products_to_parquet.sh',
                 'export_ocean_downscaling_products_to_geotiff.sh']
        bindir = self.root/'bin'
        bindir.mkdir()
        stub = bindir/'python3'
        stub.write_text('#!/bin/bash\nexit 17\n')
        stub.chmod(0o755)
        source = self.root/'source.nc'
        source.write_bytes(b'fixture')
        out = self.root/'out'
        out.mkdir()
        (out/'manifest_parts').mkdir()
        for name in names:
            text = (ROOT/'scripts/tools'/name).read_text()
            start = text.index('process_one_file() (')
            # The outer shell function closes immediately before the main section.
            end = text.index('\n)\n', text.index('\nPY\n', start)) + 3 if 'split_' not in name else text.index('\n)\n', start) + 3
            function = text[start:end]
            if 'split_' in name:
                # Include the real dimension discovery helper that invokes Python.
                begin = text.index('find_vertical_dim() {')
                stop = text.index('\n}\n', begin) + 3
                function = text[begin:stop] + function
            env = dict(self.env, PATH=str(bindir)+os.pathsep+self.env['PATH'],
                       IN_ROOT=str(self.root), OUT_ROOT=str(out), TMP_DIR=str(out),
                       PARQUET_PYTHON=str(stub), GEOTIFF_PYTHON=str(stub),
                       SOURCE=str(source), DROP_MISSING='yes', PARQUET_ENGINE='pyarrow',
                       OVERWRITE='yes', BIN_SET='fine', COPY_2D_FILES='yes',
                       FUTURE_UO_UVEL_CM_S_TO_M_S='yes', SCALE_FACTORS='thetao=100',
                       DEFAULT_SCALE='100', ENCODE_DTYPE='int16', COMPRESS='LZW')
            result = subprocess.run(['bash', '-c', function+'\nprocess_one_file "$SOURCE"'],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 17, (name, result.stdout, result.stderr))

    def test_all_cannot_submit_and_predecessors_checked(self):
        result = self.run_script(SMOKE, RUN='yes', STEP='all')
        self.assertNotEqual(result.returncode, 0); self.assertIn('unsafe', result.stderr)
        block = embedded(SMOKE, 'PY_JOB_STATUS')
        for accounting, status in [('123|COMPLETED|0:0|', 0), ('123|RUNNING|0:0|', 1), ('', 1), ('123|COMPLETED|1:0|', 1)]:
            result = subprocess.run([sys.executable, '-', '123', accounting], input=block, text=True, capture_output=True)
            self.assertEqual(result.returncode, status)

    def test_complete_climatologies_match_committed_calculation(self):
        times = xr.date_range('2000-01-01', periods=3, freq='MS')
        field = self.field().isel(time=0, drop=True).expand_dims(time=times).copy()
        field.values[:] = np.arange(3)[:, None, None, None] + 1
        inputs = self.root/'inputs'; inputs.mkdir()
        series = self.root/'series.nc'; field.to_netcdf(series)
        for i in range(3): field.isel(time=slice(i, i+1)).to_netcdf(inputs/f'thetao_20000{i+1}.nc')
        for kind in ('timeseries', 'monthly_files'):
            worker = ROOT/f'scripts/core/climatology_window_from_{kind}.slurm.sh'
            old = self.root/f'old_{kind}.sh'
            old.write_text(subprocess.check_output(['git', 'show', 'HEAD:'+str(worker.relative_to(ROOT))], cwd=ROOT, text=True))
            outputs = []
            for label, script in [('old', old), ('new', worker)]:
                out = self.root/f'{kind}_{label}'
                env = dict(VAR='thetao', OUT_DIR=str(out), OUT_PREFIX='fixture', FILL_TOP_MISSING='no')
                if kind == 'timeseries': env.update(IN_FILE=str(series), IN_DIR='', WINDOW_START='2000-01-01', WINDOW_END='2000-03-31')
                else: env.update(IN_DIR=str(inputs), WINDOW_START='200001', WINDOW_END='200003', EXPECTED_N='3')
                result = self.run_script(script, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                with xr.open_dataset(next(out.glob('*.nc'))) as ds: outputs.append(ds.load())
            xr.testing.assert_equal(outputs[0], outputs[1])
            np.testing.assert_allclose(outputs[1].thetao, 2.)

    def test_climatology_chunked_fill_preserves_missing_columns_and_interior_gaps(self):
        # More than 16 latitude rows crosses the slab boundary. Compare against
        # the original per-column fill rule, including inf and entirely dry cells.
        import netCDF4
        worker = ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh'
        block = embedded(worker, 'PY_FINALIZE')
        rng = np.random.default_rng(42)
        values = rng.normal(size=(1, 5, 35, 4)).astype('float32')
        values[:, :2, :, 0] = np.nan
        values[:, :, :, 1] = np.nan
        values[:, 3, :, 2] = np.nan
        values[:, 0, :, 3] = np.inf
        expected = values.copy()
        for lat in range(35):
            for lon in range(4):
                column = expected[0, :, lat, lon]
                valid = np.flatnonzero(np.isfinite(column))
                if valid.size:
                    column[:valid[0]] = column[valid[0]]
        path = self.root/'chunked.nc'
        xr.Dataset({'thetao': (('time', 'depth', 'lat', 'lon'), values)},
                   coords={'time': [np.datetime64('2000-01-15')],
                           'depth': np.arange(5), 'lat': np.arange(35),
                           'lon': np.arange(4)}).to_netcdf(
                               path, encoding={'thetao': {'zlib': True, 'complevel': 1}})
        result = subprocess.run(
            [sys.executable, '-', str(path), '2000-01-01', '2000-01-last',
             '1', 'monthly', '1', 'calendar_month', '', '', 'yes', 'thetao'],
            input=block, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with xr.open_dataset(path) as actual:
            np.testing.assert_equal(actual.thetao.values, expected)
        with netCDF4.Dataset(path) as actual:
            self.assertTrue(actual.variables['thetao'].filters()['zlib'])
        self.assert_climatology_time(path, 1, '2000-01-01', '2000-01-31')

    def test_filtered_climatology_discovery_supports_both_layouts(self):
        lib = ROOT/'scripts/lib/ipcc_esgf_discovery.sh'
        base = self.root/'monthly'
        groups = [
            ('A/r1i1p1f1/historical/thetao/on_glorys', None),
            ('A/r2i1p1f1/historical/thetao/on_glorys', None),
            ('A/r1i1p1f1/ssp585/thetao/on_glorys', None),
            ('B/r1i1p1f1/historical/thetao/on_glorys', None),
            ('Legacy/historical/thetao/on_glorys',
             'thetao_Omon_Legacy_historical_r1i1p1f1_gn_200001-201412.nc'),
        ]
        for relative, filename in groups:
            folder = base/relative; folder.mkdir(parents=True)
            if filename:
                (folder/filename).touch()
        def discover(*filters):
            result = subprocess.run(
                ['bash', '-c', 'source "$1"; shift; ipcc_esgf_discover_monthly_groups_any_layout "$@"',
                 '_', str(lib), str(base), 'on_glorys', *filters],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return set(result.stdout.splitlines())
        self.assertEqual(discover('A', 'historical', 'thetao', 'r1i1p1f1'),
                         {'A\tr1i1p1f1\thistorical\tthetao'})
        self.assertEqual(discover('Legacy', 'historical', 'thetao', 'auto'),
                         {'Legacy\tr1i1p1f1\thistorical\tthetao'})
        self.assertEqual(len(discover()), 5)
        self.assertEqual(discover('absent', 'historical', 'thetao'), set())

    def test_climatology_submission_receipts_survive_partial_failure(self):
        # Intercept sbatch and cluster mkdir; no real jobs or /home writes.
        bindir = self.root/'bin'; bindir.mkdir()
        stub = bindir/'mkdir'
        stub.write_text('#!/bin/bash\nexit 0\n'); stub.chmod(0o755)
        stub = bindir/'sbatch'
        stub.write_text('#!/bin/bash\n'
                        'if [[ "$VAR" == uo ]]; then exit 17; fi\n'
                        'echo 12345\n')
        stub.chmod(0o755)
        startup = self.root/'bash_env'
        startup.write_text(r"""if ! type mapfile >/dev/null 2>&1; then
mapfile() {
    local destination="$2" item index=0
    unset "$destination"
    while IFS= read -r item; do
        eval "$destination[$index]=\"\$item\""
        index=$((index + 1))
    done
    return 0
}
fi
""")
        base = self.root/'monthly'
        for var in ('thetao', 'uo'):
            folder = base/'A/r1i1p1f1/historical'/var/'on_glorys'
            folder.mkdir(parents=True)
            (folder/f'{var}_Omon_A_historical_r1i1p1f1_gn_200001-201412.nc').touch()
        log = self.root/'submissions.tsv'
        result = self.run_script(
            ROOT/'scripts/runners/ipcc_esgf/run_climatology_window.sh',
            PATH=str(bindir)+os.pathsep+self.env['PATH'], BASH_ENV=str(startup),
            INROOT_BASE=str(base), MODELS='A', SCENARIOS='historical',
            VARS='thetao uo', WINDOWS='baseline', MEMBER='auto', EXCLUDE_NODES='fixture-node',
            CLIMATOLOGY_MODE='monthly', SUBMISSION_LOG=str(log))
        self.assertNotEqual(result.returncode, 0)
        receipts = log.read_text().splitlines()
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0].split('\t')[1:],
                         ['12345', 'ipcc_esgf_A_historical_r1i1p1f1',
                          'thetao', 'baseline', 'monthly'])
        self.assertIn('discovery complete:', result.stdout)
        self.assertIn('submitting MODEL=A', result.stdout)

    def test_timeseries_streamed_months_match_reference_across_calendars(self):
        import netCDF4
        import shutil
        worker = ROOT/'scripts/core/climatology_window_from_timeseries.slurm.sh'
        real_cdo = shutil.which('cdo')
        bindir = self.root/'bin'; bindir.mkdir()
        wrapper = bindir/'cdo'
        wrapper.write_text('#!/bin/bash\n'
                           'printf "%s " "$@" >> "$CDO_CALLS"\n'
                           'printf "\\n" >> "$CDO_CALLS"\n'
                           'exec "' + real_cdo + '" "$@"\n')
        wrapper.chmod(0o755)
        for calendar in ('standard', 'noleap', '360_day'):
            with self.subTest(calendar=calendar):
                folder = self.root/calendar; folder.mkdir()
                times = xr.date_range('2028-01-01', periods=96, freq='MS',
                                      calendar=calendar, use_cftime=True)
                # CDO intentionally skips compression for tiny grids. Use a
                # 32x32 fixture to exercise direct compressed output as well.
                spatial = self.field().isel(time=0, drop=True).reindex(
                    lat=np.linspace(-1, 1, 32), lon=np.linspace(0, 2, 32), method='nearest')
                data = spatial.expand_dims(time=times).copy()
                data.values[:] = np.arange(96)[:, None, None, None] * 0.125
                data.values[::5, 0, 0, 0] = np.nan
                data.values[:, 1, 1, 1] = np.nan
                for index, section in enumerate((slice(0,36), slice(36,60), slice(60,96))):
                    data.isel(time=section).to_netcdf(folder/f'chunk_{index}.nc')
                log = folder/'calls.txt'
                out = folder/'out'
                result = self.run_script(
                    worker, VAR='thetao', IN_DIR=str(folder), FILE_GLOB='chunk_*.nc',
                    OUT_DIR=str(out), OUT_PREFIX='fixture',
                    WINDOW_START='2030-01-01', WINDOW_END='2032-12-31',
                    CLIMATOLOGY_MODE='monthly',
                    PATH=str(bindir)+os.pathsep+self.env['PATH'], CDO_CALLS=str(log))
                self.assertEqual(result.returncode, 0, result.stderr)
                selected = data.sel(time=slice('2030-01-01', '2032-12-30'))
                for month in range(1, 13):
                    expected = selected.where(selected.time.dt.month == month, drop=True).mean('time')
                    path = out/f'fixture_clim_month_{month:02d}_2030-2032.nc'
                    with xr.open_dataset(path) as actual:
                        np.testing.assert_allclose(actual.thetao.values[0], expected.values,
                                                   rtol=1e-12, equal_nan=True)
                        self.assertEqual(actual.attrs['climatology_selected_timesteps'], '3')
                    with netCDF4.Dataset(path) as actual:
                        self.assertTrue(actual.variables['thetao'].filters()['zlib'])
                calls = log.read_text().splitlines()
                reduction = [line for line in calls if 'splitmon' in line]
                self.assertEqual(len(reduction), 1)
                self.assertNotIn('chunk_2.nc', reduction[0])
                self.assertIn('Using 2 contributing source chunks', result.stdout)
                self.assertFalse(list(out.rglob('*_merged_*.nc')))
                self.assertFalse(list(out.rglob('*_sel_*.nc')))
                self.assert_climatology_time(
                    out/'fixture_clim_month_02_2030-2032.nc', 2, '2030-02-01', '2032-02-29')

    def test_timeseries_seasons_match_reviewed_yearmonmean_across_calendars(self):
        worker = ROOT/'scripts/core/climatology_window_from_timeseries.slurm.sh'
        for calendar in ('standard', 'noleap', '360_day'):
            with self.subTest(calendar=calendar):
                folder = self.root/calendar; folder.mkdir()
                times = xr.date_range('2029-12-01', periods=37, freq='MS',
                                      calendar=calendar, use_cftime=True)
                data = self.field().isel(time=0, drop=True).expand_dims(time=times).copy()
                data.values[:] = np.arange(37)[:, None, None, None] * 0.25
                data.values[::4, 0, 0, 0] = np.nan
                series = folder/'series.nc'; data.to_netcdf(series)
                out = folder/'out'
                result = self.run_script(
                    worker, VAR='thetao', IN_FILE=str(series), OUT_DIR=str(out),
                    OUT_PREFIX='fixture', WINDOW_START='2030-01-01', WINDOW_END='2032-12-31',
                    CLIMATOLOGY_MODE='seasonal', CLIM_WORKERS='1')
                self.assertEqual(result.returncode, 0, result.stderr)
                # Use the installed tools end-to-end as well as the mocked
                # orchestration tests: monthly stages once, seasonal reuses it.
                shared = dict(VAR='thetao', IN_FILE=str(series), IN_DIR='', OUT_PREFIX='fixture',
                              WINDOW_START='2030-01-01', WINDOW_END='2032-12-31',
                              TMP_DIR=str(folder/'shared_tmp'), CLIM_WORKERS='1',
                              CLIM_SCRATCH_POLICY='shared', CLIM_REUSE_MONTHS='',
                              CLIM_SCRATCH_ROOT=str(folder/'scratch'), CLIM_SCRATCH_HEADROOM_GB='0')
                shared_monthly = folder/'shared_monthly'
                monthly_result = self.run_script(worker, **shared, CLIMATOLOGY_MODE='monthly',
                                                 OUT_DIR=str(shared_monthly))
                self.assertEqual(monthly_result.returncode, 0, monthly_result.stderr)
                self.assertEqual(monthly_result.stdout.count('[COPY IN]'), 1)
                for month in range(1, 13):
                    selected = data.where((data.time.dt.year >= 2030) & (data.time.dt.month == month), drop=True)
                    with xr.open_dataset(shared_monthly/f'fixture_clim_month_{month:02d}_2030-2032.nc') as actual:
                        np.testing.assert_allclose(actual.thetao.values[0], selected.mean('time').values,
                                                   rtol=1e-12, equal_nan=True)
                shared_seasonal = folder/'shared_seasonal'
                seasonal_result = self.run_script(worker, **shared, CLIMATOLOGY_MODE='seasonal',
                                                  OUT_DIR=str(shared_seasonal))
                self.assertEqual(seasonal_result.returncode, 0, seasonal_result.stderr)
                self.assertEqual(seasonal_result.stdout.count('[CACHE HIT]'), 1)
                self.assertNotIn('[COPY IN]', seasonal_result.stdout)
                for season, months in [('DJF', (12,1,2)), ('MAM', (3,4,5)),
                                       ('JJA', (6,7,8)), ('SON', (9,10,11))]:
                    references = []
                    for year in (2030,2031,2032):
                        indices = [i for i,t in enumerate(times)
                                   if (t.year == year and t.month in months and t.month != 12)
                                   or (season == 'DJF' and t.year == year - 1 and t.month == 12)]
                        source = folder/f'{season}_{year}.source.nc'
                        data.isel(time=indices).to_netcdf(source)
                        reference = folder/f'{season}_{year}.reference.nc'
                        subprocess.run(['cdo', '-s', '-O', 'yearmonmean', f'-setyear,{year}',
                                        str(source), str(reference)], check=True, capture_output=True)
                        with xr.open_dataset(reference) as ds:
                            references.append(ds.thetao.values[0])
                    with xr.open_dataset(out/f'fixture_clim_season_{season}_2030-2032.nc') as actual:
                        np.testing.assert_allclose(actual.thetao.values[0], np.nanmean(references, axis=0),
                                                   rtol=1e-12, equal_nan=True)
                        with xr.open_dataset(shared_seasonal/f'fixture_clim_season_{season}_2030-2032.nc') as cached:
                            xr.testing.assert_equal(cached, actual)
                self.assert_climatology_time(out/'fixture_clim_season_DJF_2030-2032.nc',
                                              1, '2029-12-01', '2032-02-29')

    def test_timeseries_failed_reduction_preserves_existing_outputs(self):
        import shutil
        worker = ROOT/'scripts/core/climatology_window_from_timeseries.slurm.sh'
        source = self.root/'series.nc'
        data = self.field().isel(time=0, drop=True).expand_dims(
            time=xr.date_range('2000-01-01', periods=12, freq='MS'))
        data.to_netcdf(source)
        bindir = self.root/'bin'; bindir.mkdir()
        wrapper = bindir/'cdo'
        wrapper.write_text('#!/bin/bash\n'
                           'for arg in "$@"; do [[ "$arg" != splitmon ]] || exit 17; done\n'
                           'exec "' + shutil.which('cdo') + '" "$@"\n')
        wrapper.chmod(0o755)
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_clim_month_01_2000-2000.nc'
        accepted.write_bytes(b'accepted January')
        result = self.run_script(
            worker, VAR='thetao', IN_FILE=str(source), OUT_DIR=str(out), OUT_PREFIX='fixture',
            WINDOW_START='2000-01-01', WINDOW_END='2000-12-31', CLIMATOLOGY_MODE='monthly',
            PATH=str(bindir)+os.pathsep+self.env['PATH'])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(accepted.read_bytes(), b'accepted January')
        self.assertEqual(list(out.glob('*.nc')), [accepted])

    def test_monthly_climatologies_publish_twelve_calendar_months(self):
        times = xr.date_range('1999-12-01', periods=13, freq='MS')
        field = self.field().isel(time=0, drop=True).expand_dims(time=times).copy()
        field.values[:] = np.arange(13)[:, None, None, None]
        inputs = self.root/'monthly_inputs'; inputs.mkdir()
        series = self.root/'monthly_series.nc'; field.to_netcdf(series)
        for index, stamp in enumerate(times):
            yyyymm = f'{stamp.year:04d}{stamp.month:02d}'
            field.isel(time=slice(index, index + 1)).to_netcdf(inputs/f'thetao_{yyyymm}.nc')

        for kind in ('timeseries', 'monthly_files'):
            worker = ROOT/f'scripts/core/climatology_window_from_{kind}.slurm.sh'
            out = self.root/f'{kind}_monthly'
            env = dict(
                VAR='thetao', OUT_DIR=str(out), OUT_PREFIX='fixture',
                FILL_TOP_MISSING='no', CLIMATOLOGY_MODE='monthly', CLIM_WORKERS='4',
            )
            if kind == 'timeseries':
                env.update(
                    IN_FILE=str(series), IN_DIR='', WINDOW_START='2000-01-01',
                    WINDOW_END='2000-12-31',
                )
            else:
                env.update(
                    IN_DIR=str(inputs), WINDOW_START='200001', WINDOW_END='200012',
                    EXPECTED_N='12',
                )
            result = self.run_script(worker, **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs = sorted(out.glob('*.nc'))
            self.assertEqual(len(outputs), 12)

            with xr.open_dataset(out/'fixture_clim_month_01_2000-2000.nc') as january:
                np.testing.assert_allclose(january.thetao, 1.)
                self.assertEqual(january.attrs['climatology_product_type'], 'monthly')
                self.assertEqual(january.attrs['climatology_month'], 1)
                self.assertEqual(january.attrs['climatology_field_role'], 'calendar_month')
                self.assertEqual(january.attrs['climatology_selected_timesteps'], '1')
            self.assert_climatology_time(
                out/'fixture_clim_month_01_2000-2000.nc', 1,
                '2000-01-01', '2000-01-31',
            )
            self.assertFalse(list(out.glob('*previous_december*.nc')))

    def test_parallel_climatology_failure_retains_previous_products(self):
        import shutil
        times = xr.date_range('2000-01-01', periods=12, freq='MS')
        inputs = self.root/'parallel_inputs'; inputs.mkdir()
        for stamp in times:
            self.field(time=str(stamp.date())).to_netcdf(
                inputs/f'thetao_{stamp.year:04d}{stamp.month:02d}.nc')
        out = self.root/'parallel_output'; out.mkdir()
        existing = out/'fixture_clim_month_01_2000-2000.nc'
        existing.write_bytes(b'previous accepted January')
        real_cdo = shutil.which('cdo')
        self.assertIsNotNone(real_cdo)
        wrapper_dir = self.root/'bin'; wrapper_dir.mkdir()
        wrapper = wrapper_dir/'cdo'
        wrapper.write_text(
            '#!/usr/bin/env bash\n'
            'for arg in "$@"; do\n'
            '  if [[ "$arg" == *clim_month_03_*.tmp.nc ]]; then exit 17; fi\n'
            'done\n'
            'exec "' + real_cdo + '" "$@"\n')
        wrapper.chmod(0o755)
        result = self.run_script(
            ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh',
            PATH=str(wrapper_dir)+os.pathsep+self.env['PATH'],
            VAR='thetao', IN_DIR=str(inputs), OUT_DIR=str(out), OUT_PREFIX='fixture',
            WINDOW_START='200001', WINDOW_END='200012', EXPECTED_N='12',
            FILL_TOP_MISSING='no', CLIMATOLOGY_MODE='monthly', CLIM_WORKERS='4')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(existing.read_bytes(), b'previous accepted January')
        self.assertEqual(list(out.glob('*.nc')), [existing])

    def scratch_monthly_fixture(self):
        inputs, scratch, output = (self.root/name for name in ('inputs', 'scratch', 'output'))
        inputs.mkdir(); scratch.mkdir(); output.mkdir()
        (scratch/'another_job.txt').write_text('keep')
        for index, stamp in enumerate(xr.date_range('2000-01-01', periods=36, freq='MS')):
            field = self.field(float(index), time=str(stamp.date()))
            field.values[0, 0, 0, 0] = np.nan
            field.values[0, :, 1, 1] = np.nan
            field.to_netcdf(inputs/f'thetao_{stamp.year:04d}{stamp.month:02d}.nc')
        return dict(VAR='thetao', IN_DIR=str(inputs), OUT_DIR=str(output), OUT_PREFIX='fixture',
                    WINDOW_START='200001', WINDOW_END='200212', EXPECTED_N='36',
                    CLIMATOLOGY_MODE='monthly', CLIM_WORKERS='1', FILL_TOP_MISSING='no',
                    CLIM_SCRATCH_ROOT=str(scratch), CLIM_SCRATCH_HEADROOM_GB='0')

    def test_monthly_scratch_stages_only_needed_inputs_and_reuses_requested_month(self):
        import shutil
        worker = ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh'
        env = self.scratch_monthly_fixture()
        inputs, scratch, out = map(Path, (env['IN_DIR'], env['CLIM_SCRATCH_ROOT'], env['OUT_DIR']))
        hashes = {p.name: hashlib.sha256(p.read_bytes()).digest() for p in inputs.glob('*.nc')}
        reference = self.root/'reference'
        result = self.run_script(worker, **dict(env, OUT_DIR=str(reference), CLIM_SCRATCH_ROOT=''))
        self.assertEqual(result.returncode, 0, result.stderr)
        temporary = out/'tmp_clim'; temporary.mkdir()
        january = temporary/'fixture_clim_month_01_2000-2002.tmp.nc'
        shutil.copyfile(reference/'fixture_clim_month_01_2000-2002.nc', january)
        accepted = january.read_bytes()
        bindir = self.root/'bin'; bindir.mkdir()
        calls = self.root/'cdo_calls.txt'
        wrapper = bindir/'cdo'
        wrapper.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$CALLS"\nexec "'+shutil.which('cdo')+'" "$@"\n')
        wrapper.chmod(0o755)
        result = self.run_script(worker, **dict(env, CLIM_REUSE_MONTHS='01', CALLS=str(calls),
                                                PATH=str(bindir)+os.pathsep+self.env['PATH']))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[REUSE] month=01', result.stdout)
        self.assertEqual(result.stdout.count('[COPY IN]'), 33)
        self.assertEqual(result.stdout.count('[RETURNED]'), 11)
        reductions = [line for line in calls.read_text().splitlines() if 'timmean' in line]
        self.assertEqual(len(reductions), 11)
        self.assertTrue(all(str(scratch) in line and str(inputs) not in line for line in reductions))
        self.assertEqual((out/'fixture_clim_month_01_2000-2002.nc').read_bytes(), accepted)
        for month in range(1, 13):
            name = f'fixture_clim_month_{month:02d}_2000-2002.nc'
            with xr.open_dataset(out/name) as actual, xr.open_dataset(reference/name) as expected:
                xr.testing.assert_equal(actual, expected)
        self.assertEqual({p.name: hashlib.sha256(p.read_bytes()).digest() for p in inputs.glob('*.nc')}, hashes)
        self.assertEqual([p.name for p in scratch.iterdir()], ['another_job.txt'])
        self.assertFalse(list(temporary.glob('*.lock')))
        self.assertFalse(list(temporary.glob('*.publish.*')))

    def test_monthly_scratch_failures_clean_only_private_files_and_preserve_products(self):
        import shutil
        worker = ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh'
        env = self.scratch_monthly_fixture()
        scratch, out = map(Path, (env['CLIM_SCRATCH_ROOT'], env['OUT_DIR']))
        accepted = out/'fixture_clim_month_01_2000-2002.nc'
        accepted.write_bytes(b'accepted product')
        bindir = self.root/'bin'; bindir.mkdir()
        wrapper = bindir/'cp'
        wrapper.write_text('#!/bin/bash\nfor last; do :; done\n'
                           'case "$FAIL_AT:$last" in\n'
                           'in:*/month_*/*|out:*.publish.*/output.nc) printf partial > "$last"; exit 17;;\n'
                           'esac\nexec "'+shutil.which('cp')+'" "$@"\n')
        wrapper.chmod(0o755)
        for failure in ('in', 'out'):
            result = self.run_script(worker, **dict(env, FAIL_AT=failure,
                                                    PATH=str(bindir)+os.pathsep+self.env['PATH']))
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(accepted.read_bytes(), b'accepted product')
            self.assertEqual([p.name for p in scratch.iterdir()], ['another_job.txt'])
            self.assertFalse(list((out/'tmp_clim').glob('*.lock')))
            self.assertFalse(list((out/'tmp_clim').glob('*.publish.*')))
        result = self.run_script(worker, **dict(env, CLIM_SCRATCH_HEADROOM_GB='9999999999'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Insufficient scratch space', result.stderr)
        self.assertNotIn('[COPY IN]', result.stdout)
        self.assertEqual([p.name for p in scratch.iterdir()], ['another_job.txt'])
        temporary = out/'tmp_clim/fixture_clim_month_01_2000-2002.tmp.nc'
        temporary.write_bytes(b'partial previous field')
        result = self.run_script(worker, **dict(env, CLIM_REUSE_MONTHS='01'))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(temporary.read_bytes(), b'partial previous field')
        self.assertEqual(accepted.read_bytes(), b'accepted product')
        self.assertEqual([p.name for p in scratch.iterdir()], ['another_job.txt'])

    def test_monthly_scratch_rejects_parallel_fields_and_existing_lock(self):
        worker = ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh'
        env = self.scratch_monthly_fixture()
        result = self.run_script(worker, **dict(env, CLIM_WORKERS='4'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CLIM_WORKERS=1', result.stderr)
        lock = Path(env['OUT_DIR'])/'tmp_clim/fixture_monthly_200001-200212.lock'
        lock.mkdir(parents=True)
        result = self.run_script(worker, **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('outputs locked', result.stderr)
        self.assertTrue(lock.exists())

    def test_monthly_scratch_cancellation_removes_only_job_workspace(self):
        import shutil
        import signal
        import time
        worker = ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh'
        settings = self.scratch_monthly_fixture()
        bindir = self.root/'bin'; bindir.mkdir()
        marker = self.root/'copy_started'
        cp = bindir/'cp'
        cp.write_text('#!/bin/bash\ntouch "$MARKER"\nsleep 30\nexec "'+shutil.which('cp')+'" "$@"\n')
        cp.chmod(0o755)
        process = subprocess.Popen(['bash', str(worker)], cwd=ROOT,
            env=dict(self.env, **settings, PATH=str(bindir)+os.pathsep+self.env['PATH'], MARKER=str(marker)),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = time.monotonic()+15
            while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(marker.exists())
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=10)
        self.assertNotEqual(process.returncode, 0)
        scratch = Path(settings['CLIM_SCRATCH_ROOT'])
        self.assertEqual([p.name for p in scratch.iterdir()], ['another_job.txt'])
        self.assertFalse(list((Path(settings['OUT_DIR'])/'tmp_clim').glob('*.lock')))
        self.assertFalse(list(Path(settings['OUT_DIR']).glob('*.nc')))

    def test_monthly_climatology_rejects_missing_month_without_publication(self):
        times = xr.date_range('1999-12-01', periods=13, freq='MS').delete(4)
        field = self.field().isel(time=0, drop=True).expand_dims(time=times)
        inputs = self.root/'incomplete_monthly_inputs'; inputs.mkdir()
        for index, stamp in enumerate(times):
            yyyymm = f'{stamp.year:04d}{stamp.month:02d}'
            field.isel(time=slice(index, index + 1)).to_netcdf(inputs/f'thetao_{yyyymm}.nc')
        out = self.root/'incomplete_monthly_output'
        result = self.run_script(
            ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh',
            VAR='thetao', IN_DIR=str(inputs), OUT_DIR=str(out), OUT_PREFIX='fixture',
            WINDOW_START='200001', WINDOW_END='200012', EXPECTED_N='12',
            FILL_TOP_MISSING='no', CLIMATOLOGY_MODE='monthly', CLIM_WORKERS='4',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing months', result.stderr)
        self.assertFalse(list(out.glob('*.nc')))

    def test_seasonal_climatologies_use_previous_december_and_month_lengths(self):
        times = xr.date_range('1999-12-01', periods=13, freq='MS')
        field = self.field().isel(time=0, drop=True).expand_dims(time=times).copy()
        field.values[:] = np.arange(13)[:, None, None, None]
        inputs = self.root/'seasonal_inputs'; inputs.mkdir()
        series = self.root/'seasonal_series.nc'; field.to_netcdf(series)
        for index, stamp in enumerate(times):
            yyyymm = f'{stamp.year:04d}{stamp.month:02d}'
            field.isel(time=slice(index, index + 1)).to_netcdf(inputs/f'thetao_{yyyymm}.nc')

        expected = {
            'DJF': (31 * 0 + 31 * 1 + 29 * 2) / (31 + 31 + 29),
            'MAM': (31 * 3 + 30 * 4 + 31 * 5) / (31 + 30 + 31),
            'JJA': (30 * 6 + 31 * 7 + 31 * 8) / (30 + 31 + 31),
            'SON': (30 * 9 + 31 * 10 + 30 * 11) / (30 + 31 + 30),
        }
        for kind, stage_on_scratch in (('timeseries', False), ('monthly_files', False), ('monthly_files', True)):
            worker = ROOT/f'scripts/core/climatology_window_from_{kind}.slurm.sh'
            out = self.root/f'{kind}_seasonal_{stage_on_scratch}'
            env = dict(
                VAR='thetao', OUT_DIR=str(out), OUT_PREFIX='fixture',
                FILL_TOP_MISSING='no', CLIMATOLOGY_MODE='seasonal', CLIM_WORKERS='4',
                SLURM_CPUS_PER_TASK='4',
            )
            if kind == 'timeseries':
                env.update(
                    IN_FILE=str(series), IN_DIR='', WINDOW_START='2000-01-01',
                    WINDOW_END='2000-12-31',
                )
            else:
                env.update(
                    IN_DIR=str(inputs), WINDOW_START='200001', WINDOW_END='200012',
                    EXPECTED_N='12',
                )
            if stage_on_scratch:
                scratch = self.root/'seasonal_scratch'
                env.update(CLIM_SCRATCH_ROOT=str(scratch), CLIM_SCRATCH_POLICY='per_month',
                           CLIM_SCRATCH_HEADROOM_GB='0', CLIM_WORKERS='1')
            result = self.run_script(worker, **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(list(out.glob('*.nc'))), 4)
            if stage_on_scratch:
                self.assertEqual(result.stdout.count('[COPY IN]'), 12)
                self.assertFalse(list(scratch.iterdir()))
                self.assertFalse(list(out.rglob('*.lock')))
            for season, expected_value in expected.items():
                path = out/f'fixture_clim_season_{season}_2000-2000.nc'
                with xr.open_dataset(path) as seasonal:
                    np.testing.assert_allclose(seasonal.thetao, expected_value)
                    self.assertEqual(seasonal.attrs['climatology_product_type'], 'seasonal')
                    self.assertEqual(seasonal.attrs['climatology_season'], season)
                    self.assertEqual(seasonal.attrs['climatology_season_years'], '1')
                    self.assertIn('source-calendar month length', seasonal.attrs['climatology_weighting'])
            self.assert_climatology_time(
                out/'fixture_clim_season_DJF_2000-2000.nc', 1,
                '1999-12-01', '2000-02-29',
            )
            self.assert_climatology_time(
                out/'fixture_clim_season_MAM_2000-2000.nc', 4,
                '2000-03-01', '2000-05-31',
            )
            self.assert_climatology_time(
                out/'fixture_clim_season_JJA_2000-2000.nc', 7,
                '2000-06-01', '2000-08-31',
            )
            self.assert_climatology_time(
                out/'fixture_clim_season_SON_2000-2000.nc', 10,
                '2000-09-01', '2000-11-30',
            )

    def test_new_model_input_preflight(self):
        downloads = self.root/'downloads'
        def write_input(experiment, start, periods, member='r1i1p1f1', units='degC'):
            path = downloads/'Model'/member/experiment/'thetao'/f'thetao_Omon_Model_{experiment}_{member}_gn_chunks.nc'
            path.parent.mkdir(parents=True, exist_ok=True)
            field = self.field().isel(time=0, drop=True).expand_dims(time=xr.date_range(start, periods=periods, freq='MS'))
            field.attrs['units'] = units
            field.to_netcdf(path)
            return path
        write_input('historical', '2006-01-01', 108)
        future = write_input('ssp585', '2050-01-01', 12)
        env = dict(STEP='inputs', IPCC_ESGF_ROOT=str(self.root), SMOKE_MODEL='Model', SMOKE_SCENARIO='ssp585', SMOKE_VARS='thetao', SMOKE_WINDOWS='2050-2050')
        result = self.run_script(SMOKE, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        future.unlink(); future = write_input('ssp585', '2050-01-01', 11)
        result = self.run_script(SMOKE, **env)
        self.assertNotEqual(result.returncode, 0); self.assertIn('2050-12=0', result.stderr)
        future.unlink(); future = write_input('ssp585', '2050-01-01', 12, member='r2i1p1f1')
        result = self.run_script(SMOKE, **env)
        self.assertNotEqual(result.returncode, 0); self.assertIn('members differ', result.stderr)
        future.unlink(); write_input('ssp585', '2050-01-01', 12, units='K')
        result = self.run_script(SMOKE, **env)
        self.assertNotEqual(result.returncode, 0); self.assertIn('source units differ', result.stderr)

    def test_fetch_manifest_conflicts_empty_selection_and_download_failure(self):
        manifest = self.root/'manifest.csv'
        fields = ['filename', 'source_id', 'member_id', 'experiment_id', 'variable_id', 'url', 'checksum_type', 'checksum']
        row = dict(zip(fields, ['thetao_Omon_Model_historical_r1i1p1f1_gn_200601-201412.nc', 'Model', 'r1i1p1f1', 'historical', 'thetao', 'https://example.invalid/fixture.nc', 'sha256', 'a'*64]))
        def write(rows):
            with manifest.open('w') as stream:
                writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(rows)
        def run(**options):
            env = dict(self.env, MANIFEST=str(manifest), OUT_ROOT=str(self.root/'fetch'), DOWNLOAD='no', MODELS='Model', REPLICA_FALLBACK='no')
            env.update(options)
            return subprocess.run(['Rscript', str(ROOT/'scripts/R/fetch_ipcc_esgf_cmip6_manifest.R')], env=env, capture_output=True, text=True)
        write([row]); self.assertEqual(run().returncode, 0)
        result = run(MODELS='Absent'); self.assertNotEqual(result.returncode, 0); self.assertIn('No manifest rows', result.stderr)
        write([row, dict(row, checksum='b'*64)])
        result = run(LIMIT='1'); self.assertNotEqual(result.returncode, 0); self.assertIn('Conflicting checksums', result.stderr)
        write([row])
        fake_bin = self.root/'bin'; fake_bin.mkdir()
        wget = fake_bin/'wget'
        wget.write_text(
            '#!/bin/sh\n'
            'output=""\n'
            'previous=""\n'
            'for argument in "$@"; do\n'
            '  if [ "$previous" = "-O" ]; then output="$argument"; fi\n'
            '  previous="$argument"\n'
            'done\n'
            'printf partial >> "$output"\n'
            'printf "%s\\n" "$@" > "${output}.arguments"\n'
            'exit 1\n'
        )
        wget.chmod(0o755)
        result = run(DOWNLOAD='yes', PATH=str(fake_bin)+os.pathsep+self.env['PATH'])
        self.assertNotEqual(result.returncode, 0); self.assertIn('Failed: 1', result.stderr)
        target = self.root/'fetch'/'Model'/'r1i1p1f1'/'historical'/'thetao'/row['filename']
        partial = Path(str(target)+'.part')
        self.assertEqual(partial.read_bytes(), b'partial')
        arguments = Path(str(partial)+'.arguments').read_text().splitlines()
        self.assertIn('--continue', arguments)
        self.assertIn('--waitretry', arguments)
        self.assertIn('Preserved partial download for a later retry', result.stderr)

    def test_provenance_hashes_and_preserves_record(self):
        settings = self.root/'settings.json'; settings.write_text('{"window":"2050-2060"}')
        product = self.root/'product.nc'; product.write_bytes(b'fixture')
        output = self.root/'release.json'; tool = ROOT/'scripts/tools/record_ocean_pipeline_release.sh'
        args = ['bash', str(tool), str(product)]
        env = dict(self.env, SETTINGS_FILE=str(settings), OUT_FILE=str(output))
        result = subprocess.run(args, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(output.read_text())
        self.assertEqual(record['files'][0]['sha256'], hashlib.sha256(b'fixture').hexdigest())
        self.assertNotEqual(subprocess.run(args, env=env, capture_output=True).returncode, 0)


class SharedScratchTests(unittest.TestCase):
    """Exercise orchestration with mocked NetCDF/CDO boundaries, no cluster I/O.

    Scientific equivalence remains covered by the existing worker fixtures. These
    tests isolate cache invalidation, locking and publication failure behavior.
    """
    def setUp(self):
        import types
        from unittest import mock
        self.mock = mock
        self.types = types
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs = self.root/'inputs'; self.inputs.mkdir()
        self.copies = []
        self.fail_copy = False
        self.fail_worker = False
        self.env = dict(VAR='thetao', IN_DIR=str(self.inputs), OUT_DIR=str(self.root/'monthly'),
                        TMP_DIR=str(self.root/'canonical_tmp'), OUT_PREFIX='fixture',
                        WINDOW_START='200001', WINDOW_END='200012', EXPECTED_N='12',
                        CLIMATOLOGY_MODE='monthly', CLIM_SCRATCH_POLICY='shared',
                        CLIM_SCRATCH_ROOT=str(self.root/'scratch'), CLIM_SCRATCH_HEADROOM_GB='0')
        for stamp in ['1999-12-01'] + [f'2000-{month:02d}-01' for month in range(1, 13)]:
            self.write_source(self.inputs/f'thetao_{stamp[:7].replace("-", "")}.nc', [stamp])

    def write_source(self, path, dates):
        path.write_text(json.dumps({'dates': dates, 'attrs': {}, 'values': {}, 'units': 'days', 'calendar': 'standard'}))

    def run_shared(self, **changes):
        import contextlib
        import datetime
        import io
        import shutil
        import types
        settings = dict(self.env, **changes)
        kind = settings.pop('_kind', 'monthly')
        test = self

        class Variable:
            def __init__(self, dataset, name):
                self.dataset, self.name = dataset, name
                self.dimensions = ('time', 'lev', 'lat', 'lon') if name == 'thetao' else ('time', 'bnds') if name == 'time_bnds' else (name,)
                self.shape = (len(dataset.data['dates']), 2, 2, 2) if name == 'thetao' else (1, 2) if name == 'time_bnds' else (len(dataset.data['dates']),) if name == 'time' else (2,)
                self.dtype = types.SimpleNamespace(itemsize=4)
                self.units = dataset.data['units']
                self.calendar = dataset.data['calendar']
                self.climatology = 'time_bnds'
            def __getitem__(self, key):
                return self.dataset.data['dates'] if self.name == 'time' else self.dataset.data['values'].get(self.name, [0, 1])

        class Dataset:
            def __init__(self, path):
                self.data = json.loads(Path(path).read_text())
                self.variables = {name: Variable(self, name) for name in ('thetao', 'time', 'lev', 'lat', 'lon', 'time_bnds')}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def ncattrs(self): return list(self.data['attrs'])
            def getncattr(self, attr): return self.data['attrs'][attr]
            def __getattr__(self, attr): return self.data['attrs'][attr]

        class Process:
            def __init__(self, command, **kwargs):
                self.returncode = 0
                if command[0] == 'rsync':
                    source, target = map(Path, command[-2:])
                    test.copies.append(command)
                    if test.fail_copy:
                        self.returncode = 19
                    else:
                        shutil.copy2(source, target)
                else:
                    child = kwargs['env']
                    test.assertEqual(child['CLIM_SCRATCH_ROOT'], '')
                    test.assertEqual(child['CLIM_WORKERS'], '1')
                    test.assertTrue(Path(child['TMP_DIR']).is_relative_to(test.root/'scratch'))
                    if test.fail_worker:
                        self.returncode = 17
                        return
                    folder = Path(child['OUT_DIR']); folder.mkdir()
                    mode = child['CLIMATOLOGY_MODE']
                    suffixes = [f'month_{m:02d}' for m in range(1, 13)] if mode == 'monthly' else [f'season_{s}' for s in ('DJF', 'MAM', 'JJA', 'SON')]
                    for suffix in suffixes:
                        data = {'dates': ['2000-01-01'], 'attrs': {'climatology_product_type': mode},
                                'values': {'time_bnds': [[0, 365]]}, 'units': 'days', 'calendar': 'standard'}
                        (folder/f'fixture_clim_{suffix}_2000-2000.nc').write_text(json.dumps(data))
            def wait(self, **kwargs): return self.returncode
            def poll(self): return self.returncode

        nc = types.SimpleNamespace(Dataset=Dataset, num2date=lambda values, *args: [datetime.datetime.fromisoformat(v) for v in values])
        def equal(a, b):
            test.assertEqual(a, b)
        import math
        fake_numpy = types.SimpleNamespace(prod=math.prod, testing=types.SimpleNamespace(assert_array_equal=equal))
        worker = ROOT/'scripts/core/climatology_window_from_monthly_files.slurm.sh'
        code = embedded(worker, 'PY_SHARED_SCRATCH')
        stream = io.StringIO()
        with self.mock.patch.dict(os.environ, settings, clear=True), \
             self.mock.patch.dict(sys.modules, {'netCDF4': nc, 'numpy': fake_numpy}), \
             self.mock.patch.object(sys, 'argv', ['python', str(worker), kind]), \
             self.mock.patch.object(subprocess, 'Popen', Process), \
             self.mock.patch.object(shutil, 'which', return_value='/usr/bin/tool'), \
             contextlib.redirect_stdout(stream):
            exec(compile(code, str(worker), 'exec'), {'__name__': '__main__'})
        return stream.getvalue()

    def test_monthly_then_seasonal_reuses_all_staged_sources(self):
        self.run_shared()
        self.assertEqual(len(self.copies), 25)  # 13 inputs + 12 returned fields
        self.copies.clear()
        result = self.run_shared(CLIMATOLOGY_MODE='seasonal', OUT_DIR=str(self.root/'seasonal'))
        self.assertEqual(result.count('[CACHE HIT]'), 13)
        self.assertEqual(len(self.copies), 4)  # only the four results cross storage
        self.assertTrue(all('-z' not in command for command in self.copies))
        self.assertEqual(len(list((self.root/'seasonal').glob('*.nc'))), 4)
        cache = next((self.root/'scratch').glob('clim_cache_*'))
        self.assertFalse((cache/'.lock').exists())
        self.assertFalse(list(cache.glob('work_*')))

    def test_source_change_and_staged_mutation_force_retransfer(self):
        self.run_shared()
        source = self.inputs/'thetao_200001.nc'
        source.write_text(source.read_text() + ' ')
        cache = next((self.root/'scratch').glob('clim_cache_*'))
        staged = cache/'inputs'/'thetao_200002.nc'
        staged.write_text(staged.read_text() + ' ')
        self.copies.clear()
        result = self.run_shared()
        self.assertEqual(result.count('[CACHE HIT]'), 11)
        self.assertEqual(len(self.copies), 14)
        self.assertTrue(all('--ignore-times' in command for command in self.copies[:2]))

    def test_failure_retains_cache_and_accepted_outputs(self):
        self.run_shared()
        final = self.root/'monthly'/'fixture_clim_month_01_2000-2000.nc'
        accepted = final.read_bytes()
        self.fail_worker = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_shared()
        self.assertEqual(final.read_bytes(), accepted)
        self.fail_worker = False
        self.copies.clear()
        self.assertEqual(self.run_shared().count('[CACHE HIT]'), 13)
        self.assertEqual(len(self.copies), 12)

    def test_coverage_space_and_lock_rejection_before_copy(self):
        boundary = self.inputs/'thetao_199912.nc'
        data = boundary.read_bytes(); boundary.unlink()
        with self.assertRaisesRegex(SystemExit, 'source coverage failed'):
            self.run_shared()
        self.assertFalse(self.copies)
        boundary.write_bytes(data)
        with self.assertRaisesRegex(SystemExit, 'Insufficient shared scratch'):
            self.run_shared(CLIM_SCRATCH_HEADROOM_GB='9999999999')
        self.assertFalse(self.copies)
        cache = next((self.root/'scratch').glob('clim_cache_*'))
        (cache/'.lock').mkdir()
        with self.assertRaisesRegex(SystemExit, 'locked'):
            self.run_shared()
        self.assertTrue((cache/'.lock').is_dir())
        self.assertFalse(self.copies)

    def test_copy_failure_does_not_replace_accepted_outputs_or_reuse_bad_copy(self):
        self.run_shared()
        final = self.root/'monthly'/'fixture_clim_month_01_2000-2000.nc'
        accepted = final.read_bytes()
        source = self.inputs/'thetao_200001.nc'
        source.write_text(source.read_text() + ' ')
        self.fail_copy = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_shared()
        self.assertEqual(final.read_bytes(), accepted)
        cache = next((self.root/'scratch').glob('clim_cache_*'))
        manifest = json.loads((cache/'sources.json').read_text())
        self.assertNotIn(source.name, manifest)
        self.assertFalse((cache/'.lock').exists())
        self.fail_copy = False
        self.copies.clear()
        self.assertEqual(self.run_shared().count('[CACHE HIT]'), 12)
        self.assertEqual(len(self.copies), 13)
        self.fail_copy = True  # this time the failure is during copy-back
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_shared()
        self.assertEqual(final.read_bytes(), accepted)
        self.assertFalse(list((self.root/'monthly').glob('*.publish.*')))

    def test_foreign_cache_is_not_modified(self):
        self.run_shared()
        cache = next((self.root/'scratch').glob('clim_cache_*'))
        marker = cache/'owner.json'
        marker.write_text('{}')
        self.copies.clear()
        with self.assertRaisesRegex(SystemExit, 'Unrecognized scratch cache'):
            self.run_shared()
        self.assertEqual(marker.read_text(), '{}')
        self.assertFalse(self.copies)

    def test_timeseries_uses_same_cache_across_modes(self):
        dates = ['1999-12-01'] + [f'2000-{month:02d}-01' for month in range(1, 13)]
        series = self.root/'series.nc'; self.write_source(series, dates)
        config = dict(_kind='timeseries', IN_FILE=str(series), IN_DIR='',
                      WINDOW_START='2000-01-01', WINDOW_END='2000-12-31')
        self.run_shared(**config)
        self.copies.clear()
        result = self.run_shared(**dict(config, CLIMATOLOGY_MODE='seasonal', OUT_DIR=str(self.root/'seasonal')))
        self.assertEqual(result.count('[CACHE HIT]'), 1)
        self.assertEqual(len(self.copies), 4)

    def test_spooled_timeseries_script_finds_shared_helper(self):
        import shutil
        bindir = self.root/'bin'; bindir.mkdir()
        python = bindir/'python3'
        python.write_text('#!/bin/bash\nprintf "shared-entry %s %s\\n" "$2" "$3"\ncat >/dev/null\n')
        python.chmod(0o755)
        spool = self.root/'slurm_script'
        shutil.copyfile(ROOT/'scripts/core/climatology_window_from_timeseries.slurm.sh', spool)
        result = subprocess.run(['bash', str(spool)], cwd=ROOT, capture_output=True, text=True,
                                env=dict(os.environ, CLIM_SCRATCH_POLICY='shared',
                                         PATH=str(bindir)+os.pathsep+os.environ['PATH']))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'shared-entry {spool} timeseries', result.stdout)

    def test_future_batch_chains_shared_windows_but_not_variables(self):
        bindir = self.root/'bin'; bindir.mkdir()
        mkdir = bindir/'mkdir'
        mkdir.write_text('#!/bin/bash\nexit 0\n'); mkdir.chmod(0o755)
        stub = bindir/'sbatch'
        stub.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
log = Path(os.environ['SUBMIT_CALLS'])
count = len(log.read_text().splitlines()) if log.exists() else 0
with log.open('a') as handle:
    handle.write(json.dumps({'var': os.environ['VAR'], 'args': sys.argv[1:]}) + '\\n')
print(str(101 + count) + ';fixture')
''')
        stub.chmod(0o755)
        startup = self.root/'bash_env'
        # macOS Bash 3 lacks mapfile; this is only fixture portability support.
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
        base = self.root/'monthly_inputs'
        for var in ('thetao', 'uo'):
            folder = base/'A/r1i1p1f1/ssp585'/var/'on_glorys'
            folder.mkdir(parents=True)
            (folder/f'{var}_Omon_A_ssp585_r1i1p1f1_gn_201501-210012.nc').touch()
        for policy, windows, dependencies in (
                ('shared', '2030-2040 2050-2060 2090-2100', [None, '101', '102', None, '104', '105']),
                ('shared', '2050-2060 2090-2100', [None, '101', None, '103']),
                ('per_month', '2030-2040 2050-2060 2090-2100', [None] * 6)):
            with self.subTest(policy=policy, windows=windows):
                log = self.root/'calls.jsonl'
                log.unlink(missing_ok=True)
                result = subprocess.run(
                    ['bash', str(ROOT/'scripts/runners/ipcc_esgf/run_climatology_window.sh')],
                    cwd=ROOT, capture_output=True, text=True,
                    env=dict(os.environ, PATH=str(bindir)+os.pathsep+os.environ['PATH'],
                             BASH_ENV=str(startup), SUBMIT_CALLS=str(log),
                             SUBMISSION_LOG=str(self.root/'receipts.tsv'),
                             INROOT_BASE=str(base), MODELS='A', MEMBER='r1i1p1f1',
                             SCENARIOS='ssp585', VARS='thetao uo', WINDOWS=windows,
                             CLIMATOLOGY_MODE='monthly', CLIM_SCRATCH_POLICY=policy,
                             CLIM_SCRATCH_ROOT=str(self.root/'scratch'), EXCLUDE_NODES='fixture-node'))
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual(len(calls), len(dependencies))
                for call, dependency in zip(calls, dependencies):
                    actual = [arg for arg in call['args'] if arg.startswith('--dependency=')]
                    self.assertEqual(actual, [] if dependency is None else [f'--dependency=afterok:{dependency}'])
                half = len(calls) // 2
                self.assertEqual([call['var'] for call in calls], ['thetao'] * half + ['uo'] * half)


class MonthlyDeltaBatchTests(unittest.TestCase):
    """Exercise copying, publication and failures without scientific packages."""

    def setUp(self):
        import calendar
        import datetime as dt
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = dict(VAR='thetao', CLIMATOLOGY_MODE='monthly',
                        DELTA_SCRATCH_ROOT=str(self.root/'scratch'),
                        BASELINE_FILE=str(self.root/'baseline_{month}.nc'),
                        FUTURE_FILE=str(self.root/'future_{month}.nc'),
                        BASELINE_TAG='2006-2014', FUTURE_TAG='2050-2058',
                        OUT_PREFIX='fixture', OUT_DIR=str(self.root/'out'),
                        REGRID_OUT_DIR=str(self.root/'regrid'), REGRID_DELTA='no',
                        TMP_DIR=str(self.root/'tmp'), GRIDFILE='')
        for role, year in (('baseline', 2006), ('future', 2050)):
            for month in range(1, 13):
                start = dt.datetime(year, month, 1)
                end = dt.datetime(year + 8, month, calendar.monthrange(year + 8, month)[1])
                midpoint = start + dt.timedelta(days=(end - start).days // 2)
                data = dict(climatology_product_type='monthly', climatology_month=month,
                            climatology_selected_timesteps='9',
                            climatology_window_start=start.date().isoformat(),
                            climatology_window_end=end.date().isoformat(),
                            bounds=[[start.toordinal(), end.toordinal()]],
                            time=[midpoint.toordinal()])
                (self.root/f'{role}_{month:02d}.nc').write_text(json.dumps(data))
        self.calls = []
        self.jobs = []
        self.fail_copy = False
        self.fail_worker = False
        self.corrupt_metadata = None
        self.corrupt_publication = False
        self.corrupt_regrid_metadata = False
        self.cross_device = False
        self.fail_second_grid = False
        self.replace_source = False

    def run_batch(self, kind='delta'):
        import shutil
        import types
        # NumPy lazily imports testing helpers; on Linux that import can launch
        # a CPU-feature probe. Finish it before replacing subprocess.Popen or
        # snapshotting sys.modules, so the probe never uses our worker mock.
        import numpy.testing
        from unittest import mock
        owner = self

        class Variable:
            def __init__(self, data=None):
                self.data = data
                self.dimensions = ('time', 'lev', 'lat', 'lon')
                self.shape = (1, 2, 2, 2)
                self.size = 8
                self.units = 'days'
                self.calendar = 'proleptic_gregorian'
                self.climatology = 'time_bnds'
            def __getitem__(self, key):
                return self.data

        class Dataset:
            def __init__(self, path):
                self.__dict__.update(json.loads(Path(path).read_text()))
                self.variables = dict(thetao=Variable(), time=Variable(self.time),
                                      time_bnds=Variable(self.bounds))
                self.variables['time'].shape = (1,)
                self.variables['time_bnds'].shape = (1, 2)
                self.variables['thetao'].units = getattr(self, 'field_units', 'days')
                self.variables['thetao'].delta_mode = getattr(self, 'field_mode', '')
                self.variables['thetao'].anomaly_mode = getattr(self, 'field_mode', '')
                if getattr(self, 'qc_variable_present', False):
                    self.variables['thetao_log_ratio_qc_valid'] = Variable()
                self.variables['time'].units = getattr(self, 'time_units', 'days')
                self.variables['time'].calendar = getattr(self, 'time_calendar', 'proleptic_gregorian')
                self.variables['time'].climatology = getattr(self, 'time_link', 'time_bnds')
                self.dimensions = dict(time=[0], lev=[0, 1], lat=[0, 1], lon=[0, 1])
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        def date2num(values, *args):
            return [[v.toordinal() for v in row] if isinstance(row, list) else row.toordinal()
                    for row in values]

        class Process:
            def __init__(self, command, **kwargs):
                self.returncode = 0
                owner.calls.append(command)
                if command[0] == 'rsync':
                    if owner.fail_copy and '.delta_publish_' in command[-1]:
                        Path(command[-1]).write_bytes(b'partial')
                        self.returncode = 23
                    else:
                        shutil.copyfile(command[-2], command[-1])
                        if owner.corrupt_publication and '.delta_publish_' in command[-1]:
                            data = json.loads(Path(command[-1]).read_text())
                            data['climatology_month'] = 2
                            Path(command[-1]).write_text(json.dumps(data))
                else:
                    owner.jobs.append(kwargs['env'])
                    if owner.fail_worker:
                        self.returncode = 1
                        return
                    config = kwargs['env']
                    folder = Path(config['OUT_DIR']); folder.mkdir()
                    product = folder/f'{config["OUT_PREFIX"]}_delta_{config["FUTURE_TAG"]}_minus_{config["BASELINE_TAG"]}.nc'
                    data = json.loads(Path(config['FUTURE_FILE']).read_text())
                    addition = bool(config.get('ADD_MONTH') or config.get('ADD_SEASON'))
                    prefix = 'downscaling' if addition else 'delta'
                    future_key = 'anomaly' if addition else 'future'
                    data['field_mode'] = config.get('ANOMALY_MODE' if addition else 'DELTA_MODE', 'additive')
                    data[f'{prefix}_baseline_file'] = config['DELTA_BASELINE_SOURCE']
                    data[f'{prefix}_{future_key}_file'] = config['DELTA_FUTURE_SOURCE']
                    if addition:
                        data['downscaling_coastal_mask_file'] = config.get('ADD_COASTAL_MASK_SOURCE', '')
                    if config.get('ANOMALY_MODE' if addition else 'DELTA_MODE') == 'log_ratio':
                        data.update(qc_variable_present=True, log_ratio_qc_mask_variable='thetao_log_ratio_qc_valid')
                        if not addition:
                            data['field_units'] = '1'
                    if owner.corrupt_metadata in ('field_units', 'field_mode'):
                        data[owner.corrupt_metadata] = ''
                    elif owner.corrupt_metadata in ('time_units', 'time_calendar', 'time_link'):
                        data[owner.corrupt_metadata] = 'invalid'
                    elif owner.corrupt_metadata == 'time':
                        data['time'][0] += 1
                    elif owner.corrupt_metadata == 'bounds':
                        data['bounds'][0][1] += 1
                    elif owner.corrupt_metadata:
                        data.pop(owner.corrupt_metadata, None)
                    product.write_text(json.dumps(data))
                    if config.get('REGRID_DELTA') == 'yes':
                        regrid = Path(config['REGRID_OUT_DIR']); regrid.mkdir()
                        if owner.corrupt_regrid_metadata:
                            data.pop('climatology_month')
                        (regrid/product.name).write_text(json.dumps(data))
            def wait(self):
                return self.returncode

        real_replace = os.replace

        def replace(src, dst):
            import errno
            if '.delta_publish_' in str(dst):
                if owner.fail_second_grid and Path(dst).parent.parent.name == 'regrid':
                    raise PermissionError('Cannot stage second grid')
                if owner.replace_source:
                    # Preserve size and mtime. Only the inode identifies this change.
                    original = owner.root/'future_01.nc'
                    tmp = owner.root/'new.nc'
                    shutil.copy2(original, tmp)
                    real_replace(tmp, original)
                if owner.cross_device:
                    raise OSError(errno.EXDEV, 'Cross-device link')
            return real_replace(src, dst)

        fake = types.SimpleNamespace(Dataset=Dataset, date2num=date2num)
        code = embedded(DELTA, 'PY_DELTA_BATCH')
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.dict(sys.modules, {'netCDF4': fake}), \
                mock.patch.object(sys, 'argv', ['python3', str(DELTA), kind]), \
                mock.patch('subprocess.Popen', Process), \
                mock.patch('shutil.disk_usage', return_value=types.SimpleNamespace(free=10**13)), \
                mock.patch('os.replace', replace), \
                mock.patch('signal.signal'):
            exec(compile(code, '<delta batch>', 'exec'), {})

    def test_twelve_pairs_publish_and_clean_scratch(self):
        self.run_batch()
        self.assertEqual(len(list((self.root/'out').glob('*.nc'))), 12)
        self.assertEqual([command[0] for command in self.calls], ['bash'] * 12)
        for month, job in enumerate(self.jobs, 1):
            for role in ('baseline', 'future'):
                self.assertEqual(job[role.upper() + '_FILE'],
                                 str((self.root/f'{role}_{month:02d}.nc').resolve()))
        self.assertFalse(list((self.root/'scratch').iterdir()))
        self.assertFalse(list((self.root/'out').glob('.*.lock')))

    def test_cross_device_copies_only_outputs(self):
        self.cross_device = True
        self.run_batch()
        copies = [cmd for cmd in self.calls if cmd[0] == 'rsync']
        self.assertEqual(len(copies), 12)
        self.assertTrue(all('.delta_publish_' in cmd[-1] for cmd in copies))
        self.assertEqual(len(list((self.root/'out').glob('*.nc'))), 12)

    def test_source_replaced_during_staging(self):
        self.replace_source = True
        with self.assertRaisesRegex(SystemExit, 'sources changed during staging'):
            self.run_batch()
        self.assertFalse(list((self.root/'out').iterdir()))

    def test_staging_second_grid_failure_preserves_both_outputs(self):
        grid = self.root/'grid.txt'
        grid.write_text('gridsize = 4\n')
        self.env.update(GRIDFILE=str(grid), REGRID_DELTA='yes')
        accepted = []
        for folder in ('out', 'regrid'):
            path = self.root/folder/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
            path.parent.mkdir()
            path.write_bytes(b'accepted')
            accepted.append(path)
        self.fail_second_grid = True
        with self.assertRaisesRegex(PermissionError, 'second grid'):
            self.run_batch()
        for path in accepted:
            self.assertEqual(path.read_bytes(), b'accepted')
            self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertFalse(list((self.root/'scratch').iterdir()))

    def test_copy_back_failure_preserves_old_output_and_cleans(self):
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        self.cross_device = self.fail_copy = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_batch()
        self.assertEqual(accepted.read_bytes(), b'accepted')
        self.assertFalse(list((self.root/'scratch').iterdir()))
        self.assertFalse(list(out.glob('.*.lock')))
        self.assertFalse(list(out.glob('.delta_publish_*')))

    def test_worker_failure_does_not_publish(self):
        self.fail_worker = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_batch()
        self.assertFalse(list((self.root/'out').glob('*.nc')))
        self.assertFalse(list((self.root/'scratch').iterdir()))

    def test_missing_metadata_or_units_never_replaces_accepted_output(self):
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        prefix = 'downscaling' if 'ADD_SCRATCH_ROOT' in self.env else 'delta'
        future_key = 'anomaly' if prefix == 'downscaling' else 'future'
        keys = ['climatology_month', 'climatology_selected_timesteps', 'climatology_window_start',
                'climatology_window_end', 'climatology_product_type', 'field_units', 'field_mode',
                'time_units', 'time_calendar', 'time_link', f'{prefix}_baseline_file', f'{prefix}_{future_key}_file']
        if prefix == 'downscaling':
            keys.append('downscaling_coastal_mask_file')
        for key in keys:
            with self.subTest(attribute=key):
                self.corrupt_metadata = key
                with self.assertRaisesRegex(ValueError, 'Monthly output'):
                    self.run_batch()
                self.assertEqual(accepted.read_bytes(), b'accepted')
                self.assertFalse(list(out.glob('.*.lock')))
                self.assertFalse(list((self.root/'scratch').iterdir()))

    def test_copy_back_metadata_change_rejected_even_when_size_matches(self):
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        self.cross_device = self.corrupt_publication = True
        with self.assertRaisesRegex(ValueError, 'climatology_month'):
            self.run_batch()
        self.assertEqual(accepted.read_bytes(), b'accepted')
        self.assertFalse(list(out.glob('.delta_publish_*')))
        self.assertFalse(list(out.glob('.*.lock')))

    def test_changed_time_values_or_bounds_prevent_publication(self):
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        for key in ('time', 'bounds'):
            with self.subTest(coordinate=key):
                self.corrupt_metadata = key
                with self.assertRaises(AssertionError):
                    self.run_batch()
                self.assertEqual(accepted.read_bytes(), b'accepted')
                self.assertFalse(list(out.glob('.*.lock')))

    def test_missing_qc_link_or_variable_prevents_publication(self):
        key = 'ANOMALY_MODE' if 'ADD_SCRATCH_ROOT' in self.env else 'DELTA_MODE'
        self.env[key] = 'log_ratio'
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        for attribute in ('log_ratio_qc_mask_variable', 'qc_variable_present'):
            with self.subTest(attribute=attribute):
                self.corrupt_metadata = attribute
                with self.assertRaisesRegex(ValueError, 'QC linkage'):
                    self.run_batch()
                self.assertEqual(accepted.read_bytes(), b'accepted')
                self.assertFalse(list(out.glob('.*.lock')))

    def test_remapped_metadata_failure_prevents_native_publication(self):
        grid = self.root/'grid.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\n')
        self.env.update(GRIDFILE=str(grid), REGRID_GRIDFILE=str(grid),
                        REGRID_DELTA='yes', REGRID_OUTPUT='yes')
        out = self.root/'out'; out.mkdir()
        accepted = out/'fixture_month_01_delta_2050-2058_minus_2006-2014.nc'
        accepted.write_bytes(b'accepted')
        self.corrupt_regrid_metadata = True
        with self.assertRaisesRegex(ValueError, 'climatology_month'):
            self.run_batch()
        self.assertEqual(accepted.read_bytes(), b'accepted')
        self.assertFalse(any('.delta_publish_' in command[-1] for command in self.calls))
        self.assertFalse(list((self.root/'scratch').iterdir()))

    def test_conflicting_period_labels_rejected_before_calculation(self):
        path = self.root/'future_12.nc'
        data = json.loads(path.read_text())
        data['climatology_season'] = 'DJF'
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(SystemExit, 'Monthly product/month/count mismatch'):
            self.run_batch()
        self.assertFalse(self.calls)

    def test_wrong_month_and_existing_lock_rejected(self):
        path = self.root/'future_12.nc'
        data = json.loads(path.read_text()); data['climatology_month'] = 11
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(SystemExit, 'Monthly product/month/count mismatch'):
            self.run_batch()
        self.assertFalse(self.calls)
        data['climatology_month'] = 12; path.write_text(json.dumps(data))
        lock = self.root/'out/.fixture_delta_2050-2058_minus_2006-2014.lock'
        lock.mkdir(parents=True)
        with self.assertRaisesRegex(SystemExit, 'outputs locked'):
            self.run_batch()
        self.assertTrue(lock.is_dir())
        self.assertFalse(self.calls)


class SeasonalPairBatchTests(unittest.TestCase):
    setUp = MonthlyDeltaBatchTests.setUp
    run_batch = MonthlyDeltaBatchTests.run_batch

    def test_pairs_four_matching_seasons_and_rejects_wrong_mask(self):
        import datetime as dt

        self.env.update(CLIMATOLOGY_MODE='seasonal', FUTURE_TAG='2050-2058',
                        BASELINE_FILE=str(self.root/'baseline_{season}.nc'),
                        FUTURE_FILE=str(self.root/'future_{season}.nc'))
        seasons = {'DJF': (12, 2, 28), 'MAM': (3, 5, 31),
                   'JJA': (6, 8, 31), 'SON': (9, 11, 30)}
        for role, year in (('baseline', 2006), ('future', 2050), ('mask', 2006)):
            for season, (first, last, day) in seasons.items():
                start = dt.datetime(year - (season == 'DJF'), first, 1)
                end = dt.datetime(year + 8, last, day)
                midpoint = start + dt.timedelta(days=(end - start).days // 2)
                data = dict(climatology_product_type='seasonal', climatology_season=season,
                            climatology_season_years='9', climatology_selected_timesteps='27',
                            climatology_weighting='source-calendar month lengths',
                            climatology_window_start=start.date().isoformat(),
                            climatology_window_end=end.date().isoformat(),
                            bounds=[[start.toordinal(), end.toordinal()]], time=[midpoint.toordinal()])
                (self.root/f'{role}_{season}.nc').write_text(json.dumps(data))

        self.run_batch()
        self.assertEqual([job['DELTA_SEASON'] for job in self.jobs], list(seasons))
        out = self.root/'out'
        for season in seasons:
            product = out/f'fixture_season_{season}_delta_2050-2058_minus_2006-2014.nc'
            future = json.loads((self.root/f'future_{season}.nc').read_text())
            self.assertEqual(json.loads(product.read_text())['bounds'], future['bounds'])

        self.env.update(ADD_SCRATCH_ROOT=self.env['DELTA_SCRATCH_ROOT'], REGRID_OUTPUT='no',
                        ANOMALY_FILE=self.env['FUTURE_FILE'], COASTAL_MASK_VAR='thetao',
                        COASTAL_MASK_FILE=str(self.root/'mask_{season}.nc'))
        self.jobs.clear()
        self.run_batch('addition')
        self.assertEqual([job['ADD_SEASON'] for job in self.jobs], list(seasons))
        self.assertEqual(self.jobs[0]['OUTPUT_TIME_START'], '2049-12-01')
        self.assertEqual(self.jobs[0]['OUTPUT_TIME_END'], '2058-02-28')
        self.jobs.clear()
        (self.root/'mask_SON.nc').write_text((self.root/'mask_DJF.nc').read_text())
        with self.assertRaisesRegex(SystemExit, 'Seasonal product/season/count mismatch'):
            self.run_batch('addition')
        self.assertEqual(self.jobs, [])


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


class MonthlyAdditionBatchTests(unittest.TestCase):
    def setUp(self):
        MonthlyDeltaBatchTests.setUp(self)
        grid = self.root/'grid.txt'
        grid.write_text('gridtype = lonlat\nxsize = 2\nysize = 2\n')
        self.env.update(ANOMALY_FILE=self.env['FUTURE_FILE'],
                        ADD_SCRATCH_ROOT=self.env['DELTA_SCRATCH_ROOT'], REGRID_OUTPUT='no',
                        REMAP_ANOMALY_TO_BASELINE='yes', ANOMALY_GRIDFILE=str(grid),
                        COASTAL_MASK_FILE=self.env['BASELINE_FILE'], COASTAL_MASK_VAR='thetao')

    def run_batch(self):
        MonthlyDeltaBatchTests.run_batch(self, 'addition')

    def test_monthly_pairs_mask_grids_and_future_dates(self):
        self.run_batch()
        self.assertEqual(len(self.jobs), 12)
        for month, config in enumerate(self.jobs, 1):
            self.assertEqual(config['ADD_MONTH'], f'{month:02d}')
            self.assertEqual(config['OUTPUT_TIME_START'], f'2050-{month:02d}-01')
            self.assertTrue(config['OUTPUT_TIME_END'].startswith(f'2058-{month:02d}-'))
            self.assertEqual(config['ADD_BASELINE_SOURCE'], str((self.root/f'baseline_{month:02d}.nc').resolve()))
            self.assertEqual(config['ADD_ANOMALY_SOURCE'], str((self.root/f'future_{month:02d}.nc').resolve()))
            self.assertEqual(config['COASTAL_MASK_FILE'], config['ADD_COASTAL_MASK_SOURCE'])
            self.assertEqual(config['BASELINE_FILE'], config['ADD_BASELINE_SOURCE'])
            self.assertEqual(config['ANOMALY_FILE'], config['ADD_ANOMALY_SOURCE'])
            self.assertNotEqual(config['ANOMALY_GRIDFILE'], self.env['ANOMALY_GRIDFILE'])
            self.assertEqual(config['ADD_SCRATCH_ROOT'], '')
        self.assertEqual(len(list((self.root/'out').glob('*.nc'))), 12)
        self.assertFalse(list((self.root/'scratch').iterdir()))

    def test_copy_back_failure_preserves_output(self):
        MonthlyDeltaBatchTests.test_copy_back_failure_preserves_old_output_and_cleans(self)

    def test_worker_failure_does_not_publish(self):
        MonthlyDeltaBatchTests.test_worker_failure_does_not_publish(self)

    def test_missing_metadata_or_units_never_replaces_accepted_output(self):
        MonthlyDeltaBatchTests.test_missing_metadata_or_units_never_replaces_accepted_output(self)

    def test_copy_back_metadata_change_rejected_even_when_size_matches(self):
        MonthlyDeltaBatchTests.test_copy_back_metadata_change_rejected_even_when_size_matches(self)

    def test_remapped_metadata_failure_prevents_native_publication(self):
        MonthlyDeltaBatchTests.test_remapped_metadata_failure_prevents_native_publication(self)

    def test_changed_time_values_or_bounds_prevent_publication(self):
        MonthlyDeltaBatchTests.test_changed_time_values_or_bounds_prevent_publication(self)

    def test_missing_qc_link_or_variable_prevents_publication(self):
        MonthlyDeltaBatchTests.test_missing_qc_link_or_variable_prevents_publication(self)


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


if __name__ == '__main__': unittest.main()
