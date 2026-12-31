#!/usr/bin/env python3
# ==============================================================================
#  Compare the delivery selectors and historical submission arguments offline
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scheduler or scientific worker is used.
#
#  python3 -IB tests/test_delivery_selection.py -v
#  Reads the local Git baseline and current scripts. Uses disposable fixtures.
# ==============================================================================

"""Preserve existing commands while sharing the vertical product selectors."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BASE = "2ac961f3e7ad305e317fc2f835d67a413b49428f"
sys.path.insert(0, str(ROOT / "tests/workflows"))
try:
    from delivery_checks import check_delivery_selection
finally:
    sys.path.pop(0)


# ==============================================================================
#  1. Compare selectors and runner requests without a site installation
# ==============================================================================

class DeliverySelection(unittest.TestCase):
    def test_delivery_selection_for_roots_and_subtrees(self):
        check_delivery_selection(self)

    def test_vertical_runners(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "products"
            for name in ("baseline/thetao", "baseline/so", "future/New/r1/ssp585",
                         "future/ensemble/model_mean/ssp245", "future/cesm_f09_g16/r1",
                         "future/legacy_downscaled_rcp85/test"):
                (source / name).mkdir(parents=True)

            commands = root / "bin"
            commands.mkdir()
            for name in ("bash", "dirname", "tr", "sort", "find"):
                (commands / name).symlink_to(shutil.which(name, path="/usr/bin:/bin"))
            for name, body in (("mkdir", "exit 0"), ("sbatch", 'printf "%s\\0" "$@" >> "$LOG"\necho 42')):
                tool = commands / name
                tool.write_text("#!/bin/bash\n" + body + "\n")
                tool.chmod(0o700)

            # macOS Bash 3 needs only the -t variant with known array names.
            startup = root / "startup"
            startup.write_text('''if ! type mapfile >/dev/null 2>&1; then
mapfile() {
  local item
  case "$2" in
    SUBTREES) SUBTREES=() ;;
    ensemble_stat_subtrees) ensemble_stat_subtrees=() ;;
    scenario_subtrees) scenario_subtrees=() ;;
    *) exit 2 ;;
  esac
  while IFS= read -r item; do
    case "$2" in
      SUBTREES) SUBTREES+=("$item") ;;
      ensemble_stat_subtrees) ensemble_stat_subtrees+=("$item") ;;
      scenario_subtrees) scenario_subtrees+=("$item") ;;
    esac
  done
  return 0
}
fi
''')
            env = dict(PATH=str(commands), SOURCE_ROOT=str(source), BASH_ENV=str(startup),
                       EXCLUDE_NODES="fixture", TARGET_ROOT=str(root / "target"))
            folder = ROOT / "scripts/runners/products"
            runners = [f for f in folder.glob("*.sh") if "vertical_subtrees.sh" in f.read_text()]
            self.assertEqual(len(runners), 6)
            for runner in runners:
                old = subprocess.check_output(
                    ["git", "show", BASE + ":" + str(runner.relative_to(ROOT))],
                    cwd=ROOT, text=True, env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                )
                for settings in ({}, dict(INCLUDE_BASELINE="no", FUTURE_MODELS="New"),
                                 dict(VARS="so", SPLIT_FUTURE_SCENARIOS="yes", EXCLUDE_FUTURE_MODELS="")):
                    with self.subTest(runner=runner.name, settings=settings):
                        results = []
                        for version, script in (("old", old), ("new", runner.read_text())):
                            log = root / version
                            log.write_bytes(b"")
                            # Keep the source directory identical for the two job descriptions.
                            script = script.replace('${BASH_SOURCE[0]}', '$0')
                            run = subprocess.run(["bash", "-c", script, str(runner)], cwd=root, text=True,
                                                 env=dict(env, LOG=str(log), **settings),
                                                 capture_output=True, timeout=10)
                            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                            self.assertIn(b"--parsable", log.read_bytes())
                            results.append((run.stdout, run.stderr, log.read_bytes()))
                        self.assertEqual(*results)


if __name__ == "__main__":
    unittest.main()
