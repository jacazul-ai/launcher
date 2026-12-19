import os

import orjson

from .base import JacazulTest


class SessionAnchorTest(JacazulTest):
    """A launch anchors a new session on an initiative before it starts."""

    def setUp(self):
        super().setUp()
        self.env["JACAZUL_TESTING"] = "true"
        self.run_cmd(
            f"{self.tw_flow} plan chain 'DESIGN|Design it|r' "
            "'EXECUTE|Build it|i'"
        )
        self.run_cmd(f"{self.tw_flow} plan other 'EXECUTE|Elsewhere|i'")
        self.session = {"JACAZUL_SESSION_ID": "drone001"}
        self.focus_file = os.path.join(self.taskdata, "focus-drone001.json")

    def _uuids(self, project):
        out, _, _ = self.run_cmd(f"{self.taskp} project:{project} export")
        tasks = sorted(orjson.loads(out), key=lambda t: t["id"])
        return [t["uuid"] for t in tasks]

    def _anchor(self, args, env=None):
        return self.run_cmd(
            f"{self.tw_flow} session anchor {args}", env=env or self.session
        )

    def _focus(self):
        with open(self.focus_file, "rb") as fh:
            return orjson.loads(fh.read())

    def test_anchor_on_ini_focuses_its_first_pending_task(self):
        _, err, code = self._anchor("--ini chain")

        self.assertEqual(code, 0, msg=err)
        focus = self._focus()
        self.assertEqual(focus["focused_plan"], "chain")
        self.assertEqual(focus["focused_task_uuid"], self._uuids("chain")[0])

    def test_anchor_with_task_focuses_that_task(self):
        second = self._uuids("chain")[1]

        _, err, code = self._anchor(f"--ini chain --task {second[:8]}")

        self.assertEqual(code, 0, msg=err)
        self.assertEqual(self._focus()["focused_task_uuid"], second)

    def test_anchor_refuses_an_unknown_ini(self):
        _, err, code = self._anchor("--ini missing")

        self.assertNotEqual(code, 0)
        self.assertIn("ACTION:", err)
        self.assertIn("tw-flow plans", err)
        self.assertFalse(os.path.exists(self.focus_file))

    def test_anchor_refuses_a_task_from_another_ini(self):
        foreign = self._uuids("other")[0]

        _, err, code = self._anchor(f"--ini chain --task {foreign[:8]}")

        self.assertNotEqual(code, 0)
        self.assertIn("belongs to 'other'", err)
        self.assertFalse(os.path.exists(self.focus_file))

    def test_anchor_refuses_a_task_without_ini(self):
        first = self._uuids("chain")[0]

        _, err, code = self._anchor(f"--task {first[:8]}")

        self.assertNotEqual(code, 0)
        self.assertIn("--ini", err)

    def test_anchor_needs_a_session(self):
        env = {"JACAZUL_SESSION_ID": ""}

        _, err, code = self._anchor("--ini chain", env=env)

        self.assertNotEqual(code, 0)
        self.assertIn("ACTION:", err)

    def test_anchor_refuses_a_session_that_already_has_focus(self):
        self._anchor("--ini other")

        _, err, code = self._anchor("--ini chain")

        self.assertNotEqual(code, 0)
        self.assertIn("already", err)
        self.assertIn("ACTION:", err)
        self.assertEqual(self._focus()["focused_plan"], "other")
