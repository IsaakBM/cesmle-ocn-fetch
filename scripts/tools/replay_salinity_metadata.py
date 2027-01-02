#!/usr/bin/env python3
# ==============================================================================
#  Run the local whole-period salinity comparison with verified spatial metadata
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scheduling or scientific approval.
#
#  python3 -IB scripts/tools/replay_salinity_metadata.py --help
#  Read synthetic or pinned local parents. Write private bounded NetCDF pairs,
#  logs and provenance in a fresh destination. See docs/salinity_benchmark.md.
# ==============================================================================

"""Compare both metadata-preserving salinity programs on a private local subset."""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


BENCHMARK = "f0bb199c9d83f0b4b75ef801457d0badbe1a8873c3fe9dc80f22f248da6e12b5"


def local_harness():
    """Use the frozen CLI, input pins, execution and evidence checks in isolation."""
    path = Path(__file__).resolve().with_name("benchmark_salinity.py")
    if sha256(path.read_bytes()).hexdigest() != BENCHMARK:
        raise ValueError("Unexpected salinity benchmark")

    # Bind the provider on a private instance. Importing the normal benchmark
    # elsewhere must still select its original programs and module fingerprint.
    spec = spec_from_file_location("_salinity_metadata_replay", path)
    harness = module_from_spec(spec)
    spec.loader.exec_module(harness)
    from lib import salinity_metadata

    harness.coastal = salinity_metadata
    harness.__doc__ = __doc__
    return harness


if __name__ == "__main__":
    local_harness().main()
