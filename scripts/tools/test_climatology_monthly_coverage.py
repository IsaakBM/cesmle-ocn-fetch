#!/usr/bin/env python3
# ==============================================================================
#  Preserve the original workflow test command and named test selectors
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Keep historical results separate.
#
#  python3 -B scripts/tools/test_climatology_monthly_coverage.py -v
#  Uses temporary calendar fixtures with CDO and ncgen. Prints test results.
# ==============================================================================

"""Load the canonical cases from tests/workflows with their original names."""

from pathlib import Path
import sys
import unittest


# ==============================================================================
#  1. Load only this suite from the project checkout
# ==============================================================================

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/workflows"))
try:
    from coverage_cases import (
        MonthlyCoverageTests,
    )
finally:
    sys.path.pop(0)


if __name__ == '__main__':
    unittest.main()
