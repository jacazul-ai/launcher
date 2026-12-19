import json
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
import unittest

from .base import checkout_project_id

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
FLOW = PROJECT_ROOT / "jacazul" / "cli" / "flow.py"
TASKP = PROJECT_ROOT / "jacazul" / "cli" / "taskp.py"
LAUNCHERS = ("claude", "pi", "copilot", "opencode", "gemini")


class TestLaunchFlags(unittest.TestCase):
    """Every launcher boots a session on --ini and --task."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="jacazul_launch_flags_")
        self.home = pathlib.Path(self.test_dir) / "home"
        self.bin_dir = pathlib.Path(self.test_dir) / "bin"
        self.project_id = checkout_project_id()
        self.task_dir = self.home / ".jacazul-ai" / ".task" / self.project_id
        self.task_dir.mkdir(parents=True)
        self.bin_dir.mkdir(parents=True)
        for binary in ("claude", "pi", "copilot", "opencode", "gemini"):
            fake = self.bin_dir / binary
            fake.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            fake.chmod(stat.S_IRWXU)
        self.taskrc = pathlib.Path(self.test_dir) / ".taskrc"
        self.taskrc.write_text(
            f"data.location={self.task_dir}\nconfirmation=no\n"
            "uda.externalid.type=string\nuda.externalid.label=Ticket\n",
            encoding="utf-8",
        )
        self.env = os.environ.copy()
        for name in ("JACAZUL_SESSION_ID", "JACAZUL_FOCUS_PLAN", "DRY"):
            self.env.pop(name, None)
        self.env.update(
            {
                "HOME": str(self.home),
                "JACAZUL_HOME": str(self.home / ".jacazul-ai"),
                "PROJECT_ID": self.project_id,
                "TASKDATA": str(self.task_dir),
                "TASKRC": str(self.taskrc),
                "JACAZUL_ENV_INITIALIZED": "true",
                "JACAZUL_TESTING": "true",
                "PYTHONPATH": str(PROJECT_ROOT),
                "PATH": f"{self.bin_dir}:{self.env.get('PATH', '')}",
            }
        )
        self._run(
            [
                str(FLOW),
                "plan",
                "chain",
                "DESIGN|Design it|r",
                "EXECUTE|Build it|i",
            ]
        )
        self._run([str(FLOW), "plan", "other", "EXECUTE|Elsewhere|i"])

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def _run(self, argv, extra=None):
        env = dict(self.env, **(extra or {}))
        return subprocess.run(
            argv,
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _uuids(self, project):
        out = self._run([str(TASKP), f"project:{project}", "export"]).stdout
        return [
            t["uuid"] for t in sorted(json.loads(out), key=lambda t: t["id"])
        ]

    def _launch(self, harness, *args):
        launcher = PROJECT_ROOT / "scripts" / f"jacazul-{harness}"
        return self._run([str(launcher), *args], extra={"DRY": "true"})

    def _focus(self, session):
        path = self.task_dir / f"focus-{session}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_every_launcher_anchors_ini_and_task(self):
        second = self._uuids("chain")[1]
        for harness in LAUNCHERS:
            with self.subTest(harness=harness):
                session = f"{harness[:4]}0001"
                result = self._launch(
                    harness,
                    "--jacazul-session",
                    session,
                    "--ini",
                    "chain",
                    "--task",
                    second[:8],
                    "onboard",
                )

                self.assertEqual(result.returncode, 0, msg=result.stderr)
                focus = self._focus(session)
                self.assertEqual(focus["focused_plan"], "chain")
                self.assertEqual(focus["focused_task_uuid"], second)
                # opencode's dry run does not print the harness arguments.
                if "Arguments for" in result.stdout:
                    self.assertIn("onboard", result.stdout)
                    self.assertNotIn("--ini", result.stdout)
                    self.assertNotIn("--task", result.stdout)

    def test_unknown_ini_aborts_the_launch(self):
        for harness in LAUNCHERS:
            with self.subTest(harness=harness):
                result = self._launch(
                    harness,
                    "--jacazul-session",
                    "nope0001",
                    "--ini",
                    "missing",
                )

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ACTION:", result.stderr)
                self.assertNotIn("Dry run complete", result.stdout)

    def test_a_flag_without_value_aborts_the_launch(self):
        result = self._launch("claude", "--ini")

        self.assertEqual(result.returncode, 2)
        self.assertIn("--ini needs a value", result.stderr)

    def test_resuming_a_session_refuses_ini(self):
        self._launch(
            "claude", "--jacazul-session", "back0001", "--ini", "other"
        )

        result = self._launch(
            "claude", "--jacazul-session", "back0001", "--ini", "chain"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already has a focus", result.stderr)
        self.assertEqual(self._focus("back0001")["focused_plan"], "other")

    def test_resuming_without_ini_keeps_the_focus(self):
        self._launch(
            "claude", "--jacazul-session", "keep0001", "--ini", "other"
        )

        result = self._launch("claude", "--jacazul-session", "keep0001")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(self._focus("keep0001")["focused_plan"], "other")


if __name__ == "__main__":
    unittest.main()
