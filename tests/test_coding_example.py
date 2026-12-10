import json
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from adapters.coding_example import CodingExampleAdapter, fixture_response
from capabilities import CODING_TASK, capability_document
from provider import DRAYNProvider


def coding_job():
    sample = Path(__file__).resolve().parents[1] / "sample-coding-job.json"
    return json.loads(sample.read_text(encoding="utf-8"))


class CodingExampleTests(unittest.TestCase):
    def setUp(self):
        self.provider = DRAYNProvider("provider-local", {CODING_TASK.id: capability_document(CODING_TASK)})
        self.respond = Mock(wraps=fixture_response)
        self.provider.register_adapter(CODING_TASK.id, CodingExampleAdapter(self.respond))

    def completed(self, job_id):
        for _ in range(100):
            _, status = self.provider.status(job_id)
            if status.get("status") == "completed":
                code, result = self.provider.result(job_id)
                self.assertEqual(code, 200)
                return result
            if status.get("status") == "failed":
                self.fail(status)
            time.sleep(0.01)
        self.fail(f"Fixture job did not complete: {job_id}")

    def test_separate_jobs_forward_low_and_medium_on_wire_02(self):
        low = coding_job()
        medium = coding_job()
        medium["job_id"] = "coding-example-medium"
        medium["payment"]["payment_reference"] = "fixture-coding-example-medium"
        medium["constraints"]["reasoning_effort"] = "medium"
        for request in (low, medium):
            self.assertEqual(self.provider.submit(request)["status_code"], 202)
            result = self.completed(request["job_id"])
            self.assertEqual(result["capability"], {"id": CODING_TASK.id, "version": "1"})
            self.assertEqual(result["payment"], request["payment"])
            self.assertEqual(result["result"]["findings"][0]["file_id"], "source-1")
            self.assertEqual(result["provenance"][0]["base_revision"], "synthetic-snapshot-1")
            self.assertEqual(result["result"]["verification"]["status"], "not_run")
            self.assertIsNone(result["result"]["model"]["reasoning_effort"])
        self.assertEqual(self.respond.call_args_list, [
            call(low, {"reasoning": {"effort": "low"}}),
            call(medium, {"reasoning": {"effort": "medium"}}),
        ])
        self.assertEqual(self.provider.descriptor()["protocol_version"], "0.2")

    def test_invalid_or_missing_effort_and_wrong_capability_version_never_execute(self):
        for effort in (None, "none", "high", 1):
            with self.subTest(effort=effort):
                request = coding_job()
                if effort is None:
                    del request["constraints"]["reasoning_effort"]
                else:
                    request["constraints"]["reasoning_effort"] = effort
                self.assertEqual(self.provider.submit(request)["status_code"], 400)
        request = coding_job()
        request["capability"]["version"] = "0.2"
        self.assertEqual(self.provider.submit(request)["status_code"], 400)
        self.assertEqual(self.provider.submit({**coding_job(), "model": "caller-selected"})["status_code"], 400)
        self.respond.assert_not_called()

    def test_rejects_unsafe_or_oversized_utf8_source_before_execution(self):
        for text in ("é" * 16_001, "\0", "\ud800"):
            request = coding_job()
            request["inputs"]["files"][0]["text"] = text
            self.assertEqual(self.provider.submit(request)["status_code"], 400)
        self.respond.assert_not_called()

    def test_replay_keeps_original_effort_and_changed_effort_conflicts(self):
        request = coding_job()
        self.provider.submit(request)
        original = self.completed(request["job_id"])
        self.assertEqual(self.provider.submit(coding_job())["payload"]["status"], "completed")
        request["constraints"]["reasoning_effort"] = "medium"
        conflict = self.provider.submit(request)
        self.assertEqual(conflict["status_code"], 409)
        self.assertEqual(conflict["payload"]["error"]["code"], "JOB_ID_CONFLICT")
        self.assertEqual(self.completed(request["job_id"]), original)
        self.respond.assert_called_once_with(coding_job(), {"reasoning": {"effort": "low"}})

    def test_fixture_patch_respects_editable_paths(self):
        request = coding_job()
        request["inputs"]["operation"] = "propose_change"
        request["constraints"]["editable_paths"] = ["../maths.py"]
        self.assertEqual(self.provider.submit(request)["status_code"], 400)
        request["constraints"]["editable_paths"] = ["other.py"]
        self.assertEqual(self.provider.submit(request)["status_code"], 202)
        result = self.completed(request["job_id"])["result"]
        self.assertEqual(result["outcome"], "needs_context")
        self.assertNotIn("patch", result)

        request["job_id"] = "coding-fixture-patch"
        request["constraints"]["editable_paths"] = ["maths.py"]
        self.assertEqual(self.provider.submit(request)["status_code"], 202)
        result = self.completed(request["job_id"])["result"]
        self.assertEqual(result["outcome"], "patch_proposed")
        self.assertIn("+    return left + right", result["patch"])


if __name__ == "__main__":
    unittest.main()
