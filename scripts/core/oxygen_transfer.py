"""Oxygen-only paired delta and limited fractional decline, in mmol/m³."""

import numpy as np

HISTORY = "o2_model_historical"
FLAG = "o2_fractional_applied"
METHOD = "limited_fractional_decline"


def factor(unit):
    """Exact whitelist, expressed relative to mmol/m³. Case matters."""
    if unit in ("mol m-3", "mol m^-3", "mol/m3", "mol/m³"):
        return 1000
    if unit in ("mmol m-3", "mmol m^-3", "mmol/m3", "mmol/m³"):
        return 1
    raise ValueError(f"Unsupported or missing oxygen unit {unit!r}")


def layers(shape):
    """Bound temporary memory to one horizontal layer."""
    return np.ndindex(shape[:-2])


def values(field, key):
    result = np.ma.asarray(field[key], dtype=float).filled(np.nan)
    if np.isinf(result).any():
        raise ValueError("Infinite oxygen input")
    return result


def attach_history(output, baseline, future):
    """Carry H with the identical mask as D, before any interpolation."""
    delta = output["o2"]
    historical, projected = baseline["o2"], future["o2"]
    factor(delta.units)
    for field in (historical, projected):
        if field.units != delta.units or field.dimensions != delta.dimensions or field.shape != delta.shape:
            raise ValueError("Incompatible model oxygen units or dimensions")
    history = output.createVariable(HISTORY, delta.dtype, delta.dimensions,
                                    fill_value=getattr(delta, "_FillValue", np.nan),
                                    zlib=True, complevel=1)
    history.setncatts(dict(units=delta.units, long_name="Historical model oxygen paired with change"))
    for key in layers(delta.shape):
        h, f, d = (values(field, key) for field in (historical, projected, delta))
        if (h < 0).any() or (f < 0).any():
            raise ValueError("Negative source oxygen concentration")
        valid = np.isfinite(h) & np.isfinite(f)
        if not np.array_equal(valid, np.isfinite(d)):
            raise ValueError("Oxygen delta mask differs from paired model inputs")
        history[key] = np.ma.array(h, mask=~valid)


def check_pair(ds):
    if HISTORY not in ds:
        raise ValueError("Regenerate oxygen delta from model climatologies with o2_model_historical")
    d, h = ds["o2"], ds[HISTORY]
    if h.dims != d.dims or h.attrs.get("units") != d.attrs.get("units"):
        raise ValueError("Historical oxygen and change must share dimensions and units")
    for key in layers(d.shape):
        if not np.array_equal(np.isnan(d.values[key]), np.isnan(h.values[key])):
            raise ValueError("Historical oxygen and change must share coastal donors")
    return factor(d.attrs.get("units"))


def transfer(baseline, history, change, scale):
    """Inputs have identical dimension order. Convert H and D once per layer."""
    result = np.empty(baseline.shape, dtype=float)
    flag = np.empty(baseline.shape, dtype="f4")
    below = 0
    for key in layers(result.shape):
        b = values(baseline, key)
        h = values(history, key) * scale
        d = values(change, key) * scale
        if not np.array_equal(np.isnan(d), np.isnan(h)):
            raise ValueError("Oxygen masks diverged during filling")
        f = h + d
        # D and H may have been independently rounded to float32 by CDO.
        tolerance = 4 * np.finfo("f4").eps * h
        if (b < 0).any() or (h < 0).any() or (f < -tolerance).any():
            raise ValueError("Negative oxygen concentration in baseline or model inputs")
        f = np.maximum(f, 0)
        raw = b + d
        below += int((raw < 0).sum())
        limited = (d < 0) & (b < h)
        raw[limited] = b[limited] * (f[limited] / h[limited])
        if (raw < -tolerance).any():
            raise ValueError("Negative corrected oxygen")
        result[key] = np.maximum(raw, 0)
        flag[key] = np.where(np.isfinite(raw), limited, np.nan)
    print(f"OXYGEN RAW BELOW ZERO : {below}")
    return result, flag


def nested_indices(source, destination, axis):
    """Map co-located target centres to the regular native grid without interpolation."""
    fine = np.asarray(source[axis][:], dtype=float)
    target = np.asarray(destination[axis][:], dtype=float)
    if np.array_equal(fine, target):
        return np.arange(len(fine))
    step = (fine[-1] - fine[0]) / (len(fine) - 1)
    idx = np.rint((target - fine[0]) / step).astype(int)
    if ((idx < 0).any() or (idx >= len(fine)).any()
            or not np.allclose(fine[idx], target, rtol=0, atol=1e-5)):
        raise ValueError(f"Oxygen remap needs nested grid centres on {axis}")
    return idx


def restore_output(source, destination):
    """Any positively weighted fractional contribution marks the coarser cell."""
    field = destination["o2"]
    field.setncatts({name: source["o2"].getncattr(name) for name in
                     ("anomaly_mode", "anomaly_apply_formula", "oxygen_transfer_method",
                      "oxygen_scale_factor", "oxygen_ensemble_support")})
    # remapdis can borrow a wet neighbour even when the coincident centre
    # lies on land or below the seafloor. Keep the native validity mask.
    y, x = field.dimensions[-2:]
    centres = np.ix_(nested_indices(source, destination, y),
                     nested_indices(source, destination, x))
    flags = destination[FLAG]
    flags.long_name = "At least one contributing cell used fractional oxygen decline"
    for key in layers(field.shape):
        oxygen, weights = values(field, key), values(flags, key)
        if (oxygen < 0).any() or not np.array_equal(np.isnan(oxygen), np.isnan(weights)):
            raise ValueError("Invalid oxygen or inconsistent flag coverage after remapping")
        valid = np.isfinite(values(source["o2"], key)[centres])
        if (valid & np.isnan(oxygen)).any():
            raise ValueError("Lost wet oxygen cells during final remap")
        field[key] = np.ma.array(oxygen, mask=~valid)
        flags[key] = np.ma.array((weights > 0).astype("f4"), mask=~valid)
