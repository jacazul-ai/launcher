import orjson

from .base import JacazulTest


class DiveMarkerTest(JacazulTest):
    """An approved DIVE plan carries its autonomy in the workflow state."""

    def setUp(self):
        super().setUp()
        self.env["JACAZUL_TESTING"] = "true"
        self.run_cmd(
            f"{self.tw_flow} plan chain 'DESIGN|Design it|r' "
            "'EXECUTE|Build it|i'"
        )
        self.run_cmd(f"{self.tw_flow} plan other 'EXECUTE|Elsewhere|i'")

    def _tags(self, project):
        out, _, _ = self.run_cmd(f"{self.taskp} project:{project} export")
        return {t["description"]: t.get("tags", []) for t in orjson.loads(out)}

    def _focus_first(self, project):
        out, _, _ = self.run_cmd(f"{self.taskp} project:{project} export")
        uuid = min(orjson.loads(out), key=lambda t: t["id"])["uuid"]
        self.run_cmd(f"{self.tw_flow} focus task {uuid}")

    def test_dive_tags_only_the_plan_pending_tasks(self):
        out, _, code = self.run_cmd(f"{self.tw_flow} dive chain")

        self.assertEqual(code, 0)
        self.assertIn("DIVE AUTONOMY", out)
        for tags in self._tags("chain").values():
            self.assertIn("dive", tags)
        for tags in self._tags("other").values():
            self.assertNotIn("dive", tags)

    def test_dive_rejects_a_plan_without_pending_tasks(self):
        _, err, code = self.run_cmd(f"{self.tw_flow} dive missing")

        self.assertNotEqual(code, 0)
        self.assertIn("ACTION:", err)

    def test_dive_without_a_plan_names_the_command(self):
        _, err, code = self.run_cmd(f"{self.tw_flow} dive")

        self.assertNotEqual(code, 0)
        self.assertIn("tw-flow dive <plan>", err)

    def test_the_e2e_command_is_gone(self):
        _, err, code = self.run_cmd(f"{self.tw_flow} e2e chain")

        self.assertNotEqual(code, 0)
        self.assertIn("Unknown command", err)
        for tags in self._tags("chain").values():
            self.assertNotIn("e2e", tags)

    def test_help_lists_dive_and_not_e2e(self):
        out, err, _ = self.run_cmd(f"{self.tw_flow} help")

        self.assertIn("dive <plan>", out + err)
        self.assertNotIn("e2e", out + err)

    def test_status_shows_the_autonomy_of_a_dive_plan(self):
        self.run_cmd(f"{self.tw_flow} dive chain")
        self._focus_first("chain")

        out, _, _ = self.run_cmd(f"{self.tw_flow} status chain --force")

        self.assertIn("DIVE AUTONOMY", out)
        self.assertIn("push", out)
        self.assertNotIn("RESTRICTION: User confirmation required", out)

    def test_status_keeps_the_restriction_outside_dive(self):
        self._focus_first("other")

        out, _, _ = self.run_cmd(f"{self.tw_flow} status other --force")

        self.assertIn("RESTRICTION: User confirmation required", out)
        self.assertNotIn("DIVE AUTONOMY", out)
