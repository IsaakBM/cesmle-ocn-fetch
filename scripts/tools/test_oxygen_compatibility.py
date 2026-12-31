#!/usr/bin/env python3
# ==============================================================================
#  Test the oxygen submission boundary without a cluster or research data
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. These simulations cannot approve a recovery.
#
#  python3 -EsB scripts/tools/test_oxygen_compatibility.py -v
#  Optional local inputs and coverage are described in docs/oxygen_compatibility.md.
#  Write only temporary fixtures. No network, installations or scientific jobs.
# ==============================================================================

"""Exercise controller authorization, guarded submission and failed task admission."""

import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import oxygen_compatibility as adapter


# ==============================================================================
#  1. Check the adapter contract without requiring either private input
# ==============================================================================

def arguments(controller="04", groups="8", **kwargs):
    values = dict(controller=controller, groups=groups, slots=1, apply=False,
                  submit=False, reviewed=False, capacity_reviewed=False, resume=False)
    return argparse.Namespace(**{**values, **kwargs})


def request(array="8%1", script=adapter.REBUILD, slots=1, apply=False):
    return ["--parsable", "--export=ALL", "--array=" + array, script, "--slots",
            str(slots)] + (["--apply"] if apply else [])


class Contract(unittest.TestCase):
    def test_original_authorizations(self):
        invalid = [arguments("03", None, apply=True), arguments(submit=True),
                   arguments("04", "7-9", apply=True), arguments("04", "0-12", apply=True),
                   arguments("04", "1-3", slots=2), arguments("04", "8", slots=2),
                   arguments("04", resume=True), arguments("07", None, slots=4),
                   arguments("07", None, submit=True, reviewed=True)]
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(ValueError):
                adapter.controller(args)
        command, selected = adapter.controller(arguments(
            "07", None, slots=4, capacity_reviewed=True, resume=True,
            submit=True, reviewed=True, apply=True))
        self.assertIsNone(selected)
        self.assertEqual(command, ["07_submit_remaining.sh", "--slots", "4", "--apply",
                                   "--reviewed", "--capacity-reviewed", "--resume", "--submit"])

    def test_indices_are_never_repaired(self):
        for value in ("", "0-0", "2-1", "0-3,3", "2,1", "1,1", "08", "-1", "153",
                      "1:3", "1,", "0-999999999", "1%2", "1 2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                adapter.groups(value)
        self.assertEqual(adapter.groups("0-2,7,9,151-152"), [0, 1, 2, 7, 9, 151, 152])

    def test_no_passthrough(self):
        with patch.dict(os.environ, {"O2_BUNDLE_SHA256": adapter.WORKER}, clear=True):
            for cmd in ([], request() + ["--apply"], request()[1:], request("7%1"),
                        request("8%2"), request(script="/other"), request(slots=2),
                        request("0-1%1"), request() + ["--wrap", "echo"]):
                with self.subTest(cmd=cmd), self.assertRaises(ValueError):
                    adapter.translate(cmd, [8], 1, False)
            os.environ["O2_PLAN_SHA256"] = "0" * 64
            with self.assertRaises(ValueError):
                adapter.translate(request(), [8], 1, False)
            os.environ["O2_BUNDLE_SHA256"] = "1" * 64
            with self.assertRaises(ValueError):
                adapter.translate(request("1%1", adapter.REMAINING, apply=True), None, 1, True)

    def test_intent_must_match_and_still_be_unassigned(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {
                "HOME": str(Path(home).resolve()), "O2_BUNDLE_SHA256": adapter.WORKER}, clear=True):
            path = Path.home() / ".oxygen-rebuild/remaining/current.json"
            path.parent.mkdir(parents=True)
            plan = dict(groups=[2, 3, 9, 152], slots=3, worker=adapter.WORKER,
                        kit=adapter.INVENTORY, capacity_reviewed=True)
            state = dict(plan=plan, array=None, verified=False, active={}, finished={}, halted=None)

            def translate(indices="2-3,9,152", pin=None):
                path.write_text(json.dumps(dict(record=state, sha256=adapter.digest(state))))
                os.environ["O2_PLAN_SHA256"] = pin or adapter.digest(plan)
                cmd = request(indices + "%3", adapter.REMAINING, 3, True)
                return adapter.translate(cmd, None, 3, True)

            self.assertEqual(translate()[2], "2,3,9,152%3")
            for text in ("2-3,8-9,152", "2-3,11,152", "2-3"):
                with self.assertRaises(ValueError):
                    translate(text)
            with self.assertRaises(ValueError):
                translate(pin="a" * 64)
            plan["capacity_reviewed"] = False
            with self.assertRaises(ValueError):
                translate()
            plan["capacity_reviewed"] = True
            state["array"] = "500"
            with self.assertRaises(ValueError):
                translate()


# ==============================================================================
#  2. Use temporary copies of the reviewed kit and interface 2
# ==============================================================================

KIT = os.getenv("OXYGEN_TEST_KIT")
SCRIPTS = os.getenv("OXYGEN_TEST_LAUNCHERS")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def executable(path, source):
    path.write_text(f"#!{sys.executable} -I\nimport sys\nsys.dont_write_bytecode = True\n" + source)
    path.chmod(0o700)


# An isolated substitute for the controller's scientific dependencies. Run the
# original controller logic against synthetic storage only. Never call r.run.

CONTROLLER = """
import json, os, types
from pathlib import Path

home = Path.home()
if Path.cwd() != home / KIT or not (home / "synthetic").is_file():
    raise SystemExit("Expected temporary kit")
args = [arg for arg in sys.argv[1:] if arg not in ("-B", "-u")]
if args[0] == "rebuild.py":
    (home / "marker").write_text(json.dumps([args, dict(os.environ)]))
    sys.exit(0)
sys.argv = args
sys.path.insert(0, str(Path.cwd() / "operations"))
for name in ("numpy", "netCDF4"):
    sys.modules[name] = types.ModuleType(name)
import manage, remaining
r, p = remaining.r, remaining.p
if remaining.cp.digest(r.code(Path.cwd())) != remaining.c.PIN:
    sys.exit("Controller fingerprint mismatch")
p.SB5 = p.SCRATCH = home
r.run = lambda *a: sys.exit("Unexpected scientific work")
manage.health = lambda slots: (home / "queue").read_text()
if not (home / ".oxygen-rebuild/group-008/validated.json").exists():
    manage.receipt = lambda *a: {}
manage.check_coverage = lambda *a: None
p.inputs = lambda *a: {"input": home / "synthetic"}
remaining.published = lambda i: "a" * 64
p.command = lambda name, *a: {"hostname": "hpc-offline", "sha256sum": "",
                              "sacct": "501_0|FAILED|1:0\\n501_1|RUNNING|0:0"}[name]
manage.check_storage = lambda *a: sys.exit("Admission should have stopped")
if args[0] == "operations/manage.py":
    manage.main()
elif args[0] == "operations/remaining.py":
    remaining.main()
else:
    sys.exit("Unexpected executable")
"""


@unittest.skipUnless(KIT and SCRIPTS, "Set both offline fixture paths to test the pinned pair and kit")
class Integration(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.callback(os.umask, os.umask(0o077))
        stack.callback(os.chdir, Path.cwd())
        base = Path(tempfile.gettempdir()).resolve()
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        stack.enter_context(patch.object(sys, "path", sys.path.copy()))
        stack.enter_context(patch.dict(sys.modules))
        for name in ("submit_slurm", "run_slurm", "activate_environment"):
            sys.modules.pop(name, None)
        if base == Path("/tmp").resolve() or Path("/tmp").resolve() in base.parents:
            base = Path("/var/tmp")
        home = self.home = Path(stack.enter_context(
            tempfile.TemporaryDirectory(dir=base, prefix="operator home "))).resolve()
        os.environ.update(HOME=str(home), SBATCH_ACCOUNT="unexpected", O2_PLAN_SHA256="stale")
        stack.enter_context(patch.object(adapter.pwd, "getpwuid", return_value=argparse.Namespace(
            pw_dir=str(home), pw_name="test")))
        self.root = home / adapter.KIT
        self.root.mkdir()
        inventory = adapter.checked(Path(KIT) / "OPS_SHA256SUMS", adapter.INVENTORY)
        (self.root / "OPS_SHA256SUMS").write_bytes(inventory)
        for line in inventory.decode().splitlines():
            checksum, name = line.split("  ", 1)
            target = self.root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(adapter.checked(Path(KIT) / name, checksum))
        self.files = adapter.check_kit(self.root)
        self.addCleanup(self.check_original)
        self.scripts = home / "launcher"
        self.scripts.mkdir()
        for name, checksum in adapter.LAUNCHERS.items():
            (self.scripts / name).write_bytes(adapter.checked(Path(SCRIPTS) / name, checksum))
        sys.path.insert(0, str(self.scripts))
        import run_slurm
        self.batch = run_slurm
        stack.enter_context(patch.object(run_slurm, "assigned_cpu_features",
                                         return_value={"missing_v2_flags": []}))
        stack.enter_context(patch.object(run_slurm.platform, "node", return_value="test1"))
        stack.enter_context(patch.object(run_slurm.platform, "platform", return_value="fixture"))
        self.probe = stack.enter_context(patch.object(run_slurm, "preflight"))
        self.work = home / "private work"
        self.work.mkdir()
        self.tools = home / "bin"
        self.tools.mkdir()
        (home / "synthetic").write_text("fixture")
        (home / "queue").touch()
        (home / "reply").write_text("501;local\n")
        self.calls = home / "calls"
        executable(self.tools / "python3", f"KIT = {adapter.KIT!r}\n" + CONTROLLER)
        (self.tools / "bash").symlink_to("/bin/bash")
        for name in ("cdo", "rsync", "squeue", "sacct", "findmnt"):
            executable(self.tools / name, "raise SystemExit('Unexpected external tool')")
        which = shutil.which
        stack.enter_context(patch.object(shutil, "which", side_effect=lambda name, **kw:
                            str(self.tools / name) if name == "findmnt" else which(name, **kw)))
        self.exclusions = next(line.split("=")[1].split(",") for line in
                               (self.root / adapter.REBUILD).read_text().splitlines()
                               if line.startswith("#SBATCH --exclude="))
        nodes = ["test1.test", "test2.test", "new.test", *self.exclusions]
        executable(self.tools / "sinfo", f"print({chr(10).join(nodes)!r})")
        executable(self.tools / "sbatch", """
import json, os
from pathlib import Path
home = Path.home()
with (home / 'calls').open('a') as stream:
    print(json.dumps([sys.argv[1:], os.getcwd(), dict(os.environ)]), file=stream)
sys.stdout.write((home / 'reply').read_text())
""")
        self.release(stack)

    def check_original(self):
        self.assertEqual(adapter.check_kit(self.root), self.files)

    def release(self, stack):
        release = self.home / "release"
        release.mkdir()
        source = self.home / "source"
        modules = source / "scripts"
        modules.mkdir(parents=True)
        (modules / "ocean_release.py").touch()
        (modules / "activate_environment.py").write_text(
            "import os\ndef activate(path, name):\n"
            "    return dict(os.environ, CONDA_PREFIX=str(path.parent), "
            "PATH=str(path.parent / 'bin'), OCEAN_RELEASE_ENV=name)\n")
        pixi = self.home / "pixi"
        pixi.write_text("never executed")
        (release / "pixi.lock").write_text("offline")
        lock = sha(release / "pixi.lock")
        receipt = release / "release.json"
        receipt.write_text(json.dumps(dict(
            platform="linux-64", release=str(release), hashes={"pixi.lock": lock},
            pixi_sha256=sha(pixi), packages={adapter.CORE: {}},
            scripts_sha256={p.name: sha(p) for p in modules.iterdir()})))
        evidence = self.home / "audit"
        evidence.mkdir()
        self.evidence = evidence
        (evidence / "passed.txt").write_text("test1.test\ntest2.test\n")
        table = "node,release,result,job_id,missing_v2_flags,gdal_netcdf,core_python," \
                "delivery_python,core_cdo_nco,delivery_cdo_nco\n"
        for node in ("test1", "test2"):
            table += node + ",release,passed,42,,pass,pass,pass,19,19\n"
            for env in self.batch.ENVIRONMENTS:
                directory = evidence / node / env / (env + "-probe")
                directory.mkdir(parents=True)
                (directory / "report.json").write_text(json.dumps(dict(
                    host=node, environment=env, release="release", status="passed",
                    receipt_sha256=sha(receipt), lock_sha256=lock)))
        (evidence / "nodes.csv").write_text(table)
        index = evidence / "evidence.sha256"
        index.write_text("".join(f"{sha(p)}  ./{p.relative_to(evidence)}\n"
                                 for p in evidence.rglob("*") if p.is_file()))
        stack.enter_context(patch.multiple(adapter, RECEIPT=sha(receipt), LOCK=lock,
                                           NODE_AUDIT=sha(index)))
        self.paths = dict(launchers=self.scripts, evidence=evidence, release=release, work=self.work,
                          source=source, pixi=pixi, slurm_bin=self.tools, eligible=["test1.test"])

    def launch(self, *args, **kwargs):
        execute = subprocess.run

        def capture(command, **options):
            try:
                result = execute(command, capture_output=True, **options)
            except subprocess.CalledProcessError as failure:
                self.error = failure.stderr
                raise
            self.output = result.stdout

        with patch.dict(os.environ), redirect_stderr(io.StringIO()), \
                patch.object(subprocess, "run", side_effect=capture):
            adapter.run(arguments(*args, **self.paths, **kwargs))

    def submission(self):
        lines = self.calls.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        cmd, cwd, env = json.loads(lines[0])
        self.assertEqual(cwd, str(self.root))
        self.assertFalse({"SBATCH_ACCOUNT", "O2_PLAN_SHA256", "O2_BUNDLE_SHA256"} & env.keys())
        self.attempt = Path(cmd[cmd.index("--work") + 1])
        self.assertEqual(self.attempt.parent, self.work)
        scheduler = Path(env["PATH"])
        self.assertEqual(scheduler.parent.parent, self.attempt)
        self.assertFalse(scheduler.parent.exists())
        self.assertEqual(cmd[cmd.index("--allowed-nodes") + 1], "test1.test")
        self.assertIn("--exclude=" + ",".join(sorted([*self.exclusions, "new.test", "test2.test"])), cmd)
        for flag in ("--export=NIL", "--no-requeue", "--cpus-per-task=2", "--mem=512G",
                     "--time=2-00:00:00", "--nodes=1", "--ntasks=1", "--job-name=o2-rebuild",
                     "--check-child", "--parsable", f"--output={self.attempt}/o2-rebuild-%A-%a.log"):
            self.assertIn(flag, cmd)
        self.assertNotIn("--export=ALL", cmd)
        self.settings = self.attempt / "settings.json"
        self.assertEqual(self.settings.stat().st_mode & 0o077, 0)
        self.assertEqual(sha(self.settings), cmd[cmd.index("--settings-sha256") + 1])
        self.argv = cmd[cmd.index(str(self.attempt / "run_slurm.py")):]
        return cmd

    def task(self, index, node="test1.test"):
        env = dict(SLURM_JOB_ID="502", SLURM_ARRAY_JOB_ID="501", SLURM_ARRAY_TASK_ID=str(index),
                   SLURM_ARRAY_TASK_COUNT=str(len(self.argv[self.argv.index("--array") + 1]
                                                  .split("%")[0].split(","))),
                   SLURM_JOB_NAME="o2-rebuild", SLURM_JOB_NODELIST=node,
                   SLURM_CPUS_PER_TASK="2", SLURM_MEM_PER_NODE="524288",
                   SLURM_JOB_PARTITION="grit_nodes", SLURM_SUBMIT_DIR=str(self.root))
        os.chdir(self.attempt)
        with patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", self.argv), \
                patch.object(os, "execvpe") as execute, redirect_stdout(io.StringIO()):
            self.execute = execute
            self.batch.main()
        execute.assert_called_once()
        _, cmd, child = execute.call_args.args
        return subprocess.run([str(self.tools / cmd[0]), *cmd[1:]], env=child, capture_output=True)


    # ==========================================================================
    #  3. Exercise the wrapper, scheduler reply, task handoff and failure gate
    # ==========================================================================

    def test_preview_and_failure_before_controller(self):
        self.launch("03", None)
        self.launch("07", None)
        self.assertFalse(self.calls.exists())
        self.assertFalse((self.home / ".oxygen-rebuild").exists())
        (self.evidence / "passed.txt").write_text("unknown\n")
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.launch(submit=True, reviewed=True)
        self.assertFalse(self.calls.exists())

    def test_retained_state_and_queue_guards(self):
        retained = self.home / ".oxygen-rebuild/group-008"
        retained.mkdir(parents=True)
        marker = retained / "workspace.json"
        marker.write_text("preserve")
        with self.assertRaisesRegex(ValueError, "fresh state"):
            self.launch("03", None, submit=True, reviewed=True)
        (self.home / "queue").write_text("22|o2-rebuild|RUNNING|test1")
        with self.assertRaises(subprocess.CalledProcessError):
            self.launch(apply=True, submit=True, reviewed=True)
        self.assertIn(b"Another oxygen array is active", self.error)
        self.assertEqual(marker.read_text(), "preserve")
        self.assertFalse(self.calls.exists())

    def test_manual_handoff(self):
        self.launch(apply=True, submit=True, reviewed=True)
        self.assertEqual(self.output.splitlines()[-1], b"501;local")
        cmd = self.submission()
        self.assertIn("--array=8%1", cmd)
        self.assertEqual(cmd[cmd.index("--") + 1:], [
            "bash", str(self.root / adapter.REBUILD), "--slots", "1", "--apply"])
        result = self.task(8)
        self.assertEqual(result.returncode, 0, result.stderr)
        args, env = json.loads((self.home / "marker").read_text())
        self.assertEqual(args, ["rebuild.py", "run", "8", "--slots", "1", "--apply"])
        self.assertEqual(env["O2_BUNDLE_SHA256"], adapter.WORKER)
        self.assertNotIn("O2_PLAN_SHA256", env)
        self.assertEqual(env["PWD"], str(self.root))
        self.assertEqual(env["SLURM_SUBMIT_DIR"], str(self.root))
        self.assertEqual(env["HOME"], str(self.home))
        for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            self.assertEqual(env[key], "1")

    def test_damaged_validation_cannot_authorize_group_eight(self):
        retained = self.home / ".oxygen-rebuild/group-008"
        retained.mkdir(parents=True)
        validation = retained / "validated.json"
        validation.write_text(json.dumps(dict(record={}, sha256="0" * 64)))
        before = sha(validation)
        with self.assertRaises(subprocess.CalledProcessError):
            self.launch(apply=True, submit=True, reviewed=True)
        self.assertIn(b"Damaged checkpoint", self.error)
        self.assertEqual(sha(validation), before)
        self.assertFalse(self.calls.exists())

    def test_changed_settings_and_worker_stop_execution(self):
        self.launch("04", "0,152", slots=2, submit=True, reviewed=True)
        cmd = self.submission()
        self.assertIn("--array=0,152%2", cmd)
        self.assertNotIn("--apply", cmd)
        for path in (self.settings, self.root / adapter.REBUILD):
            original = path.read_bytes()
            try:
                path.write_bytes(original + b"\n")
                with self.assertRaisesRegex(ValueError, "Changed"):
                    self.task(152)
                self.execute.assert_not_called()
            finally:
                path.write_bytes(original)

    def test_failure_before_python_halts_remaining_admission(self):
        self.launch("07", None, slots=2, apply=True, reviewed=True, submit=True)
        cmd = self.submission()
        indices = [i for i in range(153) if i != 8]
        self.assertIn("--array=" + ",".join(map(str, indices)) + "%2", cmd)
        path = self.home / ".oxygen-rebuild/remaining/current.json"
        state = json.loads(path.read_bytes())["record"]
        self.assertEqual(state["array"], "501")
        settings = json.loads(self.settings.read_bytes())["settings"]
        self.assertEqual(settings, dict(O2_PLAN_SHA256=adapter.digest(state["plan"]),
                                        O2_BUNDLE_SHA256=adapter.WORKER))
        with self.assertRaisesRegex(ValueError, "Unverified Slurm allocation"):
            self.task(0, "new.test")
        self.execute.assert_not_called()
        report = next(self.attempt.glob("slurm-*/preflight.json"))
        self.assertEqual(json.loads(report.read_bytes())["status"], "failed")
        result = self.task(1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"501_0 FAILED", result.stderr)
        state = json.loads(path.read_bytes())["record"]
        self.assertEqual(state["halted"], dict(job="502", index=1))
        self.assertFalse(state["verified"])
        self.assertIn(b"Array stopped", self.task(2).stderr)
        self.assertFalse((self.home / "marker").exists())

    def test_ambiguous_reply_has_no_automatic_retry(self):
        (self.home / "reply").write_text("501\n502\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.launch("07", None, slots=1, apply=True, reviewed=True, submit=True)
        self.assertIn(b"Unconfirmed submission", self.error)
        self.submission()
        path = self.home / ".oxygen-rebuild/remaining/current.json"
        self.assertIsNone(json.loads(path.read_bytes())["record"]["array"])

    def test_sparse_reviewed_resume_keeps_original_indices(self):
        state = self.home / ".oxygen-rebuild"
        remaining = state / "remaining"
        remaining.mkdir(parents=True)
        selected = [2, 3, 9, 152]
        prior = {}
        for i in range(153):
            if i not in [8, *selected]:
                folder = state / f"group-{i:03d}"
                folder.mkdir()
                (folder / "published.json").touch()
                prior[str(i)] = "a" * 64
        previous = dict(plan=dict(reference="a" * 64, prior=prior), array="400", verified=True,
                        active={}, finished={}, halted=None)
        path = remaining / "current.json"
        path.write_text(json.dumps(dict(record=previous, sha256=adapter.digest(previous))))
        flags = dict(slots=3, apply=True, reviewed=True, submit=True, capacity_reviewed=True)
        with self.assertRaises(subprocess.CalledProcessError):
            self.launch("07", None, **flags)
        self.assertIn(b"Check the previous array", self.error)
        self.assertFalse(self.calls.exists())
        self.launch("07", None, resume=True, **flags)
        self.assertIn("--array=2,3,9,152%3", self.submission())
        backup = remaining / (adapter.digest(previous["plan"]) + ".json")
        self.assertEqual(json.loads(backup.read_bytes())["record"], previous)
        self.assertEqual(json.loads(path.read_bytes())["record"]["plan"]["groups"], selected)

    def test_host_and_candidate_must_pass_separate_checks(self):
        self.paths["eligible"] = ["new.test"]
        with self.assertRaisesRegex(ValueError, "eligible"):
            self.launch(submit=True, reviewed=True)
        self.paths["eligible"] = ["test2.test"]
        with patch.object(self.batch, "assigned_cpu_features", return_value={"missing_v2_flags": ["pni"]}):
            with self.assertRaisesRegex(ValueError, "CPU"):
                self.launch(submit=True, reviewed=True)
        self.assertFalse(self.calls.exists())

    def test_missing_shim_has_no_scheduler_fallback(self):
        build = adapter.controller_path

        def remove_shim(directory, *args):
            build(directory, *args)
            (directory / "sbatch").unlink()

        with patch.object(adapter, "controller_path", side_effect=remove_shim):
            with self.assertRaises(subprocess.CalledProcessError):
                self.launch(submit=True, reviewed=True)
        self.assertIn(b"FileNotFoundError", self.error)
        self.assertFalse(self.calls.exists())

    def test_changed_launcher_or_package(self):
        for path in (self.scripts / "run_slurm.py", self.root / "operations/manage.py",
                     self.root / "SHA256SUMS", self.root / "rebuild.py"):
            original = path.read_bytes()
            try:
                path.write_bytes(original + b"\n")
                with self.assertRaisesRegex(ValueError, "Changed file"):
                    self.launch(apply=True, submit=True, reviewed=True)
            finally:
                path.write_bytes(original)
        self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
