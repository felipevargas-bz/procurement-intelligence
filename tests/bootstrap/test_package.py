"""Meaningful regressions for task gating and source-evidence validation."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_package import fixture_errors, graph_errors, local_path, read_json, ready_tasks


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.plan = read_json(ROOT / ".ai/plan.json")
        self.state = {
            "target": self.plan["target"],
            "release_status": "not_started",
            "application_implemented": False,
            "tasks": {
                task["id"]: {"status": "pending", "evidence": [], "blocker": None}
                for task in self.plan["tasks"]
            },
        }

    def test_initial_task_is_foundation(self):
        self.assertEqual(ready_tasks(self.plan, self.state)[0]["id"], "T01")

    def test_unknown_dependency_rejected(self):
        self.plan["tasks"][0]["depends_on"] = ["missing"]
        self.assertTrue(any("unknown dependency" in x for x in graph_errors(self.plan, self.state, ROOT)))

    def test_cycle_rejected(self):
        self.plan["tasks"][0]["depends_on"] = ["T02"]
        self.assertTrue(any("cycle" in x for x in graph_errors(self.plan, self.state, ROOT)))

    def test_done_requires_evidence(self):
        self.state["tasks"]["T01"]["status"] = "done"
        self.assertTrue(any("without evidence" in x for x in graph_errors(self.plan, self.state, ROOT)))

    def test_done_cannot_skip_dependencies(self):
        self.state["tasks"]["T02"].update(status="done", evidence=["README.md"])
        self.assertTrue(any("done before T01" in x for x in graph_errors(self.plan, self.state, ROOT)))

    def test_blocker_requires_reason(self):
        self.state["tasks"]["T19"]["status"] = "blocked"
        self.assertTrue(any("without an explanation" in x for x in graph_errors(self.plan, self.state, ROOT)))

    def test_release_cannot_hide_live_verification(self):
        self.state.update(release_status="complete", application_implemented=True)
        self.assertTrue(any("unfinished tasks" in x for x in graph_errors(self.plan, self.state, ROOT)))

    def test_unrelated_external_blocker_does_not_block_local_delivery(self):
        for value in self.state["tasks"].values():
            value.update(status="done", evidence=["README.md"])
        self.state["tasks"]["T19"].update(status="blocked", evidence=[], blocker="Missing operator credential")
        self.state["tasks"]["T20"].update(status="pending", evidence=[])
        self.assertEqual([x["id"] for x in ready_tasks(self.plan, self.state)], ["T20"])

    def test_path_cannot_escape(self):
        with self.assertRaises(ValueError):
            local_path(ROOT, "../../outside")


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT / "fixtures", self.root / "fixtures")

    def tearDown(self):
        self.temp.cleanup()

    def edit(self, relative, fn):
        path = self.root / relative
        content = json.loads(path.read_text())
        fn(content)
        path.write_text(json.dumps(content))

    def test_reference_fixtures_are_consistent(self):
        self.assertEqual(fixture_errors(self.root), [])

    def test_changed_document_is_detected(self):
        path = self.root / "fixtures/sources/generators-a.txt"
        path.write_text(path.read_text().replace("185000", "186000"))
        self.assertTrue(any("hash" in x for x in fixture_errors(self.root)))

    def test_fabricated_unknown_value_is_detected(self):
        self.edit("fixtures/proposal-b.json", lambda x: x["facts"][-1].update(value=12))
        self.assertTrue(any("fabricated value" in x for x in fixture_errors(self.root)))

    def test_invalid_evidence_span_is_detected(self):
        self.edit("fixtures/proposal-a.json", lambda x: x["evidence"][0].update(start=0))
        self.assertTrue(any("excerpt" in x for x in fixture_errors(self.root)))

    def test_reference_rate_cannot_be_silently_changed(self):
        self.edit("fixtures/fx-provided.json", lambda x: x.update(rate="1.12"))
        self.assertTrue(any("FX" in x or "conversion" in x for x in fixture_errors(self.root)))

    def test_shared_document_cannot_exclude_an_offer(self):
        self.edit("fixtures/adversarial/shared-document.json", lambda x: x["expected"].update(automatically_excluded_quotes=["D"]))
        self.assertTrue(any("Shared document" in x for x in fixture_errors(self.root)))


if __name__ == "__main__":
    unittest.main()
