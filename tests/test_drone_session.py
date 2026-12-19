import os
import shutil
import stat
import subprocess
import time
import unittest

import orjson

from .base import JacazulTest

FAKE_WORKER = """#!/usr/bin/env bash
# Fake harness launcher: anchors like a real one, then answers orders.
session="" ini="" task="" first=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --jacazul-session) session="$2"; shift 2 ;;
        --ini) ini="$2"; shift 2 ;;
        --task) task="$2"; shift 2 ;;
        --model) model="$2"; shift 2 ;;
        *) first="$1"; shift ;;
    esac
done
export JACAZUL_SESSION_ID="$session"
if [ -n "$ini" ]; then
    "$FAKE_FLOW" session anchor --ini "$ini" ${task:+--task "$task"} || exit 1
fi
echo "booted $session first=$first leak=${JACAZUL_ENV_INITIALIZED:-none}" \\
    "model=${model:-none}"
while IFS= read -r line; do
    nonce=""
    case "$line" in
        D.O\\ *)
            set -- $line
            nonce="${2#*#}"
            line="${line#D.O $2 }" ;;
    esac
    case "$line" in
        answer\\ *)
            set -- $line
            "$FAKE_FLOW" note "$2" research "DRONE A: $3 nonce=$nonce" \\
                >/dev/null
            echo "answered" ;;
        ask) echo "Do you want to proceed?" ;;
        *) echo "heard: $line" ;;
    esac
done
"""

MUTE_WORKER = "#!/usr/bin/env bash\nstty -echo\nexec cat >/dev/null\n"


@unittest.skipUnless(shutil.which("tmux"), "tmux is required")
class DroneSessionTest(JacazulTest):
    """tw-flow session drives worker sessions in tmux, one order at a time."""

    def setUp(self):
        super().setUp()
        self.bin_dir = os.path.join(self.test_dir, "bin")
        os.makedirs(self.bin_dir)
        for name, body in (("fake", FAKE_WORKER), ("mute", MUTE_WORKER)):
            path = os.path.join(self.bin_dir, f"jacazul-{name}")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            os.chmod(path, stat.S_IRWXU)
        for name in ("TMUX", "TMUX_PANE", "JACAZUL_TASK_SIGNATURE"):
            self.env.pop(name, None)
        self.env.update(
            {
                "JACAZUL_TESTING": "true",
                "TMUX_TMPDIR": self.test_dir,
                "PATH": f"{self.bin_dir}:{self.env['PATH']}",
                "FAKE_FLOW": self.tw_flow,
                "JACAZUL_ENV_INITIALIZED": "leaked",
                "JACAZUL_SESSION_SHORT": "orch0001",
                "JACAZUL_DRONE_POLL": "0.3",
                "JACAZUL_DRONE_SUBMIT_GRACE": "2",
            }
        )
        self.run_cmd("tmux new-session -d -s drones -x 200 -y 50")
        self.run_cmd(
            f"{self.tw_flow} plan chain 'DESIGN|Design it|r' "
            "'EXECUTE|Build it|i'"
        )
        out, _, _ = self.run_cmd(f"{self.taskp} project:chain export")
        self.first = min(orjson.loads(out), key=lambda t: t["id"])["uuid"]

    def tearDown(self):
        self.run_cmd("tmux kill-server")
        super().tearDown()

    def flow(self, args):
        return self.run_cmd(f"{self.tw_flow} session {args}")

    def fields(self, out):
        return dict(
            line.split("=", 1) for line in out.splitlines() if "=" in line
        )

    def spawn(self, extra="--ini chain", tail=""):
        out, err, code = self.flow(
            f"spawn fake {extra} --tmux-session drones --dir {self.test_dir}"
            f" {tail}"
        )
        self.assertEqual(code, 0, msg=err)
        info = self.fields(out)
        self.wait_screen(info["target"], "booted")
        return info

    def screen(self, target):
        out, _, _ = self.run_cmd(f"tmux capture-pane -p -t '{target}'")
        return out

    def wait_screen(self, target, text, secs=10):
        deadline = time.time() + secs
        while time.time() < deadline:
            if text in self.screen(target):
                return
            time.sleep(0.2)
        self.fail(f"'{text}' never showed on {target}:\n{self.screen(target)}")

    def focus_file(self, session):
        return os.path.join(self.taskdata, f"focus-{session}.json")

    def test_spawn_boots_a_new_session_on_the_ini(self):
        info = self.spawn()

        self.assertRegex(info["session"], r"^[0-9a-f]{8}$")
        self.assertTrue(info["receipt"])
        screen = self.screen(info["target"])
        self.assertIn(f"booted {info['session']} first=onboard", screen)
        self.assertIn("leak=none", screen)
        with open(self.focus_file(info["session"]), "rb") as fh:
            self.assertEqual(orjson.loads(fh.read())["focused_plan"], "chain")

    def test_spawn_passes_arguments_after_a_double_dash_to_the_launcher(self):
        info = self.spawn("--ini chain hello", "-- --model m1")

        screen = self.screen(info["target"])
        self.assertIn("first=hello", screen)
        self.assertIn("model=m1", screen)

    def test_spawn_without_a_double_dash_passes_no_launcher_arguments(self):
        info = self.spawn()

        self.assertIn("model=none", self.screen(info["target"]))

    def test_spawn_refuses_an_unknown_ini_before_opening_a_window(self):
        _, err, code = self.flow(
            "spawn fake --ini missing --tmux-session drones"
        )

        self.assertEqual(code, 2)
        self.assertIn("ACTION:", err)
        out, _, _ = self.run_cmd("tmux list-windows -t drones")
        self.assertEqual(len(out.splitlines()), 1)

    def test_spawn_resumes_a_session_with_its_own_focus(self):
        self.run_cmd(
            f"{self.tw_flow} session anchor --ini chain",
            env={"JACAZUL_SESSION_ID": "back0001"},
        )

        out, err, code = self.flow(
            "spawn fake --session back0001 --tmux-session drones"
        )

        self.assertEqual(code, 0, msg=err)
        info = self.fields(out)
        self.assertEqual(info["session"], "back0001")
        self.wait_screen(info["target"], "booted back0001")

    def test_spawn_resume_refuses_ini_and_unknown_sessions(self):
        self.run_cmd(
            f"{self.tw_flow} session anchor --ini chain",
            env={"JACAZUL_SESSION_ID": "back0002"},
        )

        _, err, code = self.flow(
            "spawn fake --session back0002 --ini chain --tmux-session drones"
        )
        self.assertEqual(code, 2)
        self.assertIn("already", err)

        _, err, code = self.flow(
            "spawn fake --session nope0001 --tmux-session drones"
        )
        self.assertEqual(code, 2)
        self.assertIn("ACTION:", err)

    def test_send_and_wait_return_the_workers_signed_answer(self):
        info = self.spawn()
        # Stale-marker trap: the same text, written by someone else first.
        self.run_cmd(
            f"{self.tw_flow} note {self.first} research 'DRONE A: 42'"
        )
        out, err, code = self.flow(
            f"send {info['target']} 'answer {self.first[:8]} 42'"
        )
        self.assertEqual(code, 0, msg=err)
        receipt = self.fields(out)["receipt"]

        out, err, code = self.flow(
            f"wait {info['target']} --session {info['session']} "
            f"--receipt {receipt} --timeout 15"
        )

        self.assertEqual(code, 0, msg=err)
        self.assertIn("DRONE A: 42", out)
        self.assertIn(f"session: {info['session']})", out)

    def test_send_marks_the_order_as_a_drone_order(self):
        info = self.spawn()

        out, err, code = self.flow(f"send {info['target']} 'hello there'")

        self.assertEqual(code, 0, msg=err)
        nonce = self.fields(out)["nonce"]
        self.assertRegex(nonce, r"^[0-9a-f]{6}$")
        self.wait_screen(info["target"], "heard: hello there")
        self.assertIn(
            f"D.O orch0001#{nonce} hello there", self.screen(info["target"])
        )

    def test_send_refuses_without_an_orchestrator_session(self):
        info = self.spawn()
        for name in ("JACAZUL_SESSION_SHORT", "JACAZUL_SESSION_ID"):
            self.env.pop(name, None)

        _, err, code = self.flow(f"send {info['target']} 'hello'")

        self.assertEqual(code, 2)
        self.assertIn("ACTION:", err)
        self.assertNotIn("hello", self.screen(info["target"]))

    def test_wait_with_a_nonce_returns_that_orders_answer(self):
        info = self.spawn()
        out, err, code = self.flow(
            f"send {info['target']} 'answer {self.first[:8]} 1'"
        )
        self.assertEqual(code, 0, msg=err)
        first = self.fields(out)
        self.wait_screen(info["target"], "answered")
        out, err, code = self.flow(
            f"send {info['target']} 'answer {self.first[:8]} 2'"
        )
        self.assertEqual(code, 0, msg=err)
        second = self.fields(out)
        deadline = time.time() + 10
        while self.screen(info["target"]).count("answered") < 2:
            self.assertLess(time.time(), deadline, "second answer missing")
            time.sleep(0.2)

        out, err, code = self.flow(
            f"wait {info['target']} --session {info['session']} "
            f"--receipt {first['receipt']} --nonce {first['nonce']} "
            "--timeout 10"
        )

        self.assertEqual(code, 0, msg=err)
        self.assertIn(f"DRONE A: 1 nonce={first['nonce']}", out)
        self.assertNotIn(second["nonce"], out)

    def test_wait_refuses_without_a_receipt(self):
        info = self.spawn()

        _, err, code = self.flow(f"wait {info['target']}")

        self.assertEqual(code, 2)
        self.assertIn("ACTION:", err)

    def test_wait_refuses_a_timeout_that_is_not_a_number(self):
        _, err, code = self.flow(
            "wait drones:nowhere --receipt 20261219T000000Z --timeout soon"
        )

        self.assertEqual(code, 2)
        self.assertIn("--timeout", err)
        self.assertIn("ACTION:", err)
        self.assertNotIn("Traceback", err)

    def test_send_refuses_a_missing_pane(self):
        _, err, code = self.flow("send drones:nowhere 'hello'")

        self.assertEqual(code, 2)
        self.assertIn("ACTION:", err)

    def test_send_reports_an_order_that_never_arrives(self):
        self.run_cmd("tmux new-window -d -t drones: -n mute jacazul-mute")
        time.sleep(0.5)

        _, err, code = self.flow("send drones:mute 'hello'")

        self.assertEqual(code, 3)
        self.assertIn("ACTION:", err)

    def test_wait_reports_a_permission_prompt(self):
        info = self.spawn()
        out, _, _ = self.flow(f"send {info['target']} ask")
        receipt = self.fields(out)["receipt"]

        _, err, code = self.flow(
            f"wait {info['target']} --session {info['session']} "
            f"--receipt {receipt} --timeout 10"
        )

        self.assertEqual(code, 6)
        self.assertIn("permission", err)

    def test_wait_reports_an_idle_worker_without_an_answer(self):
        info = self.spawn()
        out, _, _ = self.flow(f"send {info['target']} hello")
        receipt = self.fields(out)["receipt"]

        _, err, code = self.flow(
            f"wait {info['target']} --session {info['session']} "
            f"--receipt {receipt} --idle 2 --timeout 10"
        )

        self.assertEqual(code, 7)
        self.assertIn("ACTION:", err)

    def test_wait_on_the_screen_returns_when_the_worker_settles(self):
        info = self.spawn()

        _, err, code = self.flow(
            f"wait {info['target']} --receipt {info['receipt']} "
            "--idle 2 --timeout 10"
        )

        self.assertEqual(code, 0, msg=err)

    def test_wait_times_out_and_can_be_called_again(self):
        info = self.spawn()
        out, _, _ = self.flow(f"send {info['target']} hello")
        receipt = self.fields(out)["receipt"]

        _, err, code = self.flow(
            f"wait {info['target']} --session {info['session']} "
            f"--receipt {receipt} --idle 30 --timeout 1"
        )

        self.assertEqual(code, 4)
        self.assertIn(f"--receipt {receipt}", err)

    def test_wait_reports_a_closed_window(self):
        info = self.spawn()
        out, _, _ = self.flow(f"send {info['target']} hello")
        receipt = self.fields(out)["receipt"]
        self.run_cmd(f"tmux kill-window -t '{info['target']}'")

        _, err, code = self.flow(
            f"wait {info['target']} --session {info['session']} "
            f"--receipt {receipt} --timeout 5"
        )

        self.assertEqual(code, 5)
        self.assertIn("ACTION:", err)

    def test_look_prints_the_screen(self):
        info = self.spawn()

        out, err, code = self.flow(f"look {info['target']}")

        self.assertEqual(code, 0, msg=err)
        self.assertIn("booted", out)

    def test_kill_closes_the_window_and_removes_the_session_files(self):
        info = self.spawn()
        note = os.path.join(
            self.taskdata, f"session-note-{info['session']}.md"
        )
        with open(note, "w", encoding="utf-8") as fh:
            fh.write("# note\n")

        _, err, code = self.flow(
            f"kill {info['target']} --session {info['session']}"
        )

        self.assertEqual(code, 0, msg=err)
        self.assertFalse(os.path.exists(self.focus_file(info["session"])))
        self.assertFalse(os.path.exists(note))
        res = subprocess.run(
            ["tmux", "list-panes", "-t", info["target"]],
            env=self.env,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(res.returncode, 0)
