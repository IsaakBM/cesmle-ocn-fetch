#!/usr/bin/env python3
# ==============================================================================
#  Preserve the original workflow test command and named test selectors
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Keep historical results separate.
#
#  python3 -B scripts/tools/test_pipeline_safeguards.py -v
#  Uses local worker fixtures and scientific dependencies in temporary directories.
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
    from safeguard_cases import (
        SafeguardTests,
        SharedScratchTests,
        MonthlyDeltaBatchTests,
        SeasonalPairBatchTests,
        MonthlyAdditionBatchTests,
    )
    from runner_cases import (
        MonthlyDeltaRunnerTests,
        MonthlyCoastalBaselineRunnerTests,
        MonthlyDownscalingRunnerTests,
    )
finally:
    sys.path.pop(0)


if __name__ == '__main__':
    unittest.main()
