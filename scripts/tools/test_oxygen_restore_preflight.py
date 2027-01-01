#!/usr/bin/env python3
# ==============================================================================
#  Replay Group 8 worker startup with synthetic Linux and Slurm observations
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No live commands, files or restoration.
#
#  python3 -IBS scripts/tools/test_oxygen_restore_preflight.py -v
#  Print local unit test results. Passing fixtures cannot qualify a live node.
# ==============================================================================

"""Exercise the pre-driver gate without loading any scientific environment."""

from contextlib import redirect_stderr
import io
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_restore_preflight as gate


# ==============================================================================
#  1. Replay the order-sensitive archive comparison and the open mount identity
# ==============================================================================

AUTO = "31 2 0:31 / /store rw - autofs systemd rw"
NFS = "32 31 0:32 / /store rw shared:9 - nfs4 server:/volume rw,vers=4.2"
OPEN = "pos:\t0\nflags:\t012200000\nmnt_id:\t32\nino:\t202\n"


class MountTests(unittest.TestCase):
    def test_old_tail_and_open_mount(self):
        for rows, old_pass in [([AUTO, NFS], True), ([NFS, AUTO], False), ([NFS], True)]:
            with self.subTest(rows=rows):
                # The old tail comparison sees only the final displayed type.
                types = [row.split(" - ")[1].split()[0] for row in rows]
                self.assertEqual(types[-1] == "nfs4", old_pass)
                self.assertEqual(gate.filesystem(OPEN, "\n".join(rows)), "nfs4")

    def test_placeholder_cannot_be_hidden_by_last_row(self):
        self.assertEqual(gate.filesystem("mnt_id: 31", AUTO + "\n" + NFS), "autofs")

    def test_missing_duplicate_and_malformed_records(self):
        for info, table in [("", NFS), (OPEN * 2, NFS), (OPEN, AUTO),
                            (OPEN, NFS + "\n" + NFS), (OPEN, "32 invalid")]:
            with self.subTest(info=info, table=table), self.assertRaises(gate.Rejected):
                gate.filesystem(info, table)

    def test_open_before_lookup_and_close_on_identity_change(self):
        with patch.object(Path, "resolve", return_value=Path("/store")), \
                patch.object(gate.os, "O_PATH", 0, create=True), \
                patch.object(gate.os, "open", return_value=7) as opened, \
                patch.object(Path, "read_text", autospec=True) as read, \
                patch.object(gate.os, "fstat", return_value=SimpleNamespace(st_ino=1, st_dev=3)), \
                patch.object(Path, "lstat", return_value=SimpleNamespace(st_ino=2, st_dev=3)), \
                patch.object(gate.os, "close") as close:
            def proc(path):
                opened.assert_called_once()
                return {"/proc/self/fdinfo/7": OPEN, "/proc/self/mountinfo": NFS}[str(path)]

            read.side_effect = proc
            with self.assertRaisesRegex(gate.Rejected, "directory changed"):
                gate.mounted(Path("/store"))
            close.assert_called_once_with(7)


# ==============================================================================
#  2. Reject one fault at a time and stop before the next stage
# ==============================================================================

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(SLURM_JOB_ID="42", SLURM_JOB_NODELIST="hpc-10.grit.ucsb.edu",
                        SLURM_JOB_PARTITION="grit_nodes", SLURM_JOB_NUM_NODES="1")
        self.host = "hpc-10\n"
        self.rows = "42|oxygen-g8-r2b4\n43|unrelated\n"
        self.mounts = ["beegfs", "tmpfs", "nfs4"]
        self.account = "fixture"

    def run_gate(self, **changes):
        self.log = io.StringIO()
        self.reached = False
        owner = SimpleNamespace(pw_name=self.account)
        with redirect_stderr(self.log), patch.object(gate.pwd, "getpwuid", return_value=owner), \
                patch.object(gate, "mounted", side_effect=self.mounts), \
                patch.object(gate, "query", side_effect=[self.host, self.rows]):
            gate.preflight("fixture", {**self.env, **changes})
            self.reached = True

    def stopped(self, label, **changes):
        with self.assertRaises(SystemExit) as failure:
            self.run_gate(**changes)
        self.assertIn("STOP " + label + " — ", str(failure.exception))
        self.assertEqual(self.log.getvalue().splitlines()[-1], "CHECK " + label)
        self.assertNotIn("SECRET", self.log.getvalue() + str(failure.exception))
        self.assertFalse(self.reached)

    def test_reviewed_worker(self):
        self.run_gate()
        self.assertTrue(self.reached)
        self.assertEqual(self.log.getvalue().count("PASS "), 13)
        self.assertTrue(self.log.getvalue().endswith("PASS queue\n"))

    def test_scheduler_guards(self):
        for label, key, value in [
            ("job ID", "JOB_ID", ""), ("node list", "JOB_NODELIST", "hpc-13.grit.ucsb.edu"),
            ("partition", "JOB_PARTITION", "other"), ("node count", "JOB_NUM_NODES", "2"),
            ("restart count", "RESTART_COUNT", "1"), ("no array", "ARRAY_TASK_ID", "0"),
        ]:
            with self.subTest(key=key):
                self.stopped(label, **{"SLURM_" + key: value})

    def test_host_and_user(self):
        self.host = "SECRET"
        self.stopped("short hostname")
        self.account = "SECRET"
        self.stopped("effective account")

    def test_mount_failures(self):
        for index, label, value in [(0, "scratch", "ext4"), (1, "shared memory", "nfs4"),
                                    (2, "archive", "autofs"), (2, "archive", "nfs"),
                                    (2, "archive", PermissionError(13, "SECRET"))]:
            with self.subTest(label=label, value=value):
                self.mounts = ["beegfs", "tmpfs", "nfs4"]
                self.mounts[index] = value
                self.stopped("mount " + label)

    def test_queue_failures(self):
        for rows in ["", self.rows * 2, "42|wrong", self.rows + "44|other-O2-task",
                     self.rows + "45|g8", self.rows + "malformed SECRET",
                     subprocess.TimeoutExpired("SECRET", 15),
                     subprocess.CalledProcessError(1, "SECRET", output=self.rows)]:
            with self.subTest(rows=rows):
                self.rows = rows
                self.stopped("queue")

    def test_failed_command_with_plausible_output(self):
        with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(
                1, "SECRET", output="hpc-10\n")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                gate.query("hostname", "-s")
            self.assertTrue(run.call_args.kwargs["check"])
            self.assertEqual(run.call_args.kwargs["timeout"], 15)


if __name__ == "__main__":
    unittest.main()
