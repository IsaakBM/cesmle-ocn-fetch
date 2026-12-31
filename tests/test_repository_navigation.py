#!/usr/bin/env python3
# ==============================================================================
#  Check the data paper guide and its local consumers
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. These checks do not validate the science.
#
#  python3 -IB tests/test_repository_navigation.py -v
#  Read Markdown, source text and optional local figure inputs. Print results.
#  No rendering, command execution, network requests or file writes.
# ==============================================================================

"""Check navigation and compatibility without running operational examples."""

import ast
from collections import Counter
import csv
import hashlib
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "README.md").read_text()
REFERENCE = (ROOT / "docs/pipeline_reference.md").read_text()
OLD_GUIDE = "55cccd52ac9f07b2edb7c326644d8e28c046a1fa51d18d43bff484a5dbbf08bf"


# ==============================================================================
#  1. Retain the original text, internal bookmarks and file destinations
# ==============================================================================

def anchors(text):
    text = re.sub(r"^```.*?^```[ \t]*$", "", text, flags=re.M | re.S)
    titles = re.findall(r"^#{1,5} (.+)$", text, re.M)
    ids = {re.sub(r"[^a-z0-9_ -]", "", t.lower()).replace(" ", "-") for t in titles}
    return ids.union(re.findall(r'<a id="([^"]+)"', text))


class Navigation(unittest.TestCase):
    def test_reference_and_bookmarks(self):
        body = REFERENCE.split("\n\n", 1)[1]
        original = re.sub(r'(\]\(|src=")\.\./(?=(?:docs|scripts|legacy|data)/)', r"\1", body)
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(), OLD_GUIDE)
        self.assertFalse(anchors(body) - anchors(GUIDE))

    def test_local_destinations(self):
        for relative in ("README.md", "docs/README.md", "scripts/README.md", "data/manifests/README.md",
                         "legacy/README.md", "tests/README.md",
                         "docs/pipeline_reference.md", "docs/ocean_pipeline.md"):
            source = ROOT / relative
            for link in re.findall(r'(?:\]\(|src=")([^)"]+)', source.read_text()):
                if link.startswith("https://"):
                    continue
                with self.subTest(page=relative, link=link):
                    path, _, anchor = link.partition("#")
                    dest = source.parent / path if path else source
                    self.assertTrue(dest.exists())
                    if anchor:
                        self.assertIn(anchor, anchors(dest.read_text()))


# ==============================================================================
#  2. Mirror the safeguard extraction and the infographic input checks
# ==============================================================================

    def test_repack_fixture(self):
        def recipe(text):
            section = text.split("Existing prepared files are not changed by a Git update", 1)[1]
            return section.split("```bash\n", 1)[1].split("\n```", 1)[0]

        self.assertEqual(recipe(GUIDE), recipe(REFERENCE))
        self.assertIn("[REPACKED]", recipe(GUIDE))

    def test_local_infographic_inputs(self):
        renderer = ROOT / "output/sb5_climate_infographics/generate_figures.py"
        if not renderer.exists():
            self.skipTest("Local infographic renderer unavailable")
        config = {node.targets[0].id: ast.literal_eval(node.value)
                  for node in ast.parse(renderer.read_text()).body
                  if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                  and node.targets[0].id in ("EVIDENCE", "models")}
        sources = [ROOT / path for path in config["EVIDENCE"]]
        self.assertTrue(all(path.is_file() for path in sources))
        with sources[2].open() as stream:
            members = {row["source_id"] for row in csv.DictReader(stream)}
        self.assertEqual(len(config["models"]), 5)
        self.assertTrue(all(m in members and m in GUIDE for m in config["models"]))
        delta, transfer, ensemble = (path.read_text() for path in sources[4:7])
        self.assertIn("chl=log_ratio", delta)
        self.assertEqual(len(re.search(r"VARS_DEFAULT=\((.*?)\)", delta, re.S)[1].split()), 11)
        self.assertEqual(re.search(r"SCENARIOS:-([^}]+)", ensemble)[1].split(),
                         ["ssp126", "ssp245", "ssp585"])
        self.assertEqual(re.search(r"WINDOWS:-([^}]+)", ensemble)[1].split(),
                         ["2030-2040", "2050-2060", "2090-2100"])
        fields = [v for baseline in ("GLORYS", "HINDCAST")
                  for v in re.search(baseline + r"_BASELINE_VARS:-([^}]+)", transfer)[1].split()]
        self.assertEqual(len(fields), 10)
        self.assertNotIn("zooc", fields)


# ==============================================================================
#  3. Keep historical scripts outside active selection and retain old test names
# ==============================================================================

    def test_legacy_scope(self):
        archive = ROOT / "legacy"
        classified = Counter()
        with (archive / "workflows.csv").open() as stream:
            for row in csv.DictReader(stream, strict=True):
                scripts = list(archive.glob(row["relative_pattern"]))
                self.assertTrue(scripts, row["family"])
                self.assertTrue(all(p.is_file() and not p.is_symlink() for p in scripts))
                classified.update(scripts)
                reference = (ROOT / row["current_reference"]).resolve(strict=True)
                self.assertIn(ROOT / "scripts", reference.parents)
        self.assertEqual(classified, Counter(archive.rglob("*.sh")))
        with (ROOT / "data/manifests/paper_products.csv").open() as stream:
            for row in csv.DictReader(stream):
                runner = (ROOT / row["main_runner"]).resolve(strict=True)
                self.assertIn(ROOT / "scripts/runners", runner.parents)
        for path in (ROOT / "scripts/runners").rglob("*.sh"):
            self.assertNotIn("legacy/", path.read_text(), str(path))

    def test_workflow_test_entry_points(self):
        # Match each former CLI's class names to exactly one implementation.
        folder = ROOT / "tests/workflows"
        seen = Counter()
        for name in ("test_pipeline_safeguards.py", "test_climatology_monthly_coverage.py"):
            tree = ast.parse((ROOT / "scripts/tools" / name).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module.endswith("_cases"):
                    source = folder / (node.module + ".py")
                    classes = [c.name for c in ast.parse(source.read_text()).body
                               if isinstance(c, ast.ClassDef)]
                    self.assertCountEqual(classes, [alias.name for alias in node.names])
                    seen.update(classes)
        self.assertEqual(seen, Counter((
            "MonthlyCoverageTests", "SafeguardTests", "SharedScratchTests", "MonthlyDeltaBatchTests",
            "SeasonalPairBatchTests", "MonthlyAdditionBatchTests", "MonthlyDeltaRunnerTests",
            "MonthlyCoastalBaselineRunnerTests", "MonthlyDownscalingRunnerTests",
        )))


if __name__ == "__main__":
    unittest.main()
