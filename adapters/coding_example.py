from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from adapters.base import ProviderAdapter
from schemas import valid_nonempty_string


EFFORT_LEVELS = ("low", "medium")
EXAMPLE_PATH = "maths.py"
EXAMPLE_TEXT = "def add(left, right):\n    return left - right\n"


def valid_path(value: Any) -> bool:
    return (
        valid_nonempty_string(value)
        and "\\" not in value
        and ":" not in value
        and len(value) <= 240
        and value.isprintable()
        and all(part == part.strip() and part not in ("", ".", "..") for part in value.split("/"))
    )


def valid_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or "T" not in value:
        return False
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except ValueError:
        return False


def validate_coding_job(job: dict[str, Any]) -> tuple[bool, str]:
    fields = {"job_id", "protocol_version", "capability", "consumer", "objective", "inputs", "constraints", "output", "payment"}
    if set(job) != fields:
        return False, "Supply only the coding profile's job fields."
    if job["objective"]["type"] != "coding" or job["output"] != {"format": "structured_coding"}:
        return False, "Coding jobs require a coding objective and structured_coding output."
    inputs = job.get("inputs")
    if not isinstance(inputs, dict) or set(inputs) != {"operation", "base_revision", "files"}:
        return False, "Supply the operation, base revision and source files."
    operation = inputs["operation"]
    if operation not in ("propose_change", "review_code") or not valid_nonempty_string(inputs["base_revision"]):
        return False, "Supply a supported coding operation and a base revision."
    constraints = job.get("constraints")
    fields = {"max_output_tokens", "reasoning_effort"}
    if operation == "propose_change":
        fields.add("editable_paths")
    if not isinstance(constraints, dict) or set(constraints) != fields:
        return False, "Supply reasoning_effort, max_output_tokens and editable paths for a patch."
    if constraints["reasoning_effort"] not in EFFORT_LEVELS:
        return False, "reasoning_effort must be low or medium in this example."
    output_limit = constraints["max_output_tokens"]
    if type(output_limit) is not int or not 1 <= output_limit <= 2000:
        return False, "max_output_tokens must be an integer from 1 to 2000 in this example."
    if operation == "propose_change":
        paths = constraints["editable_paths"]
        if not isinstance(paths, list) or not 1 <= len(paths) <= 16 or not all(map(valid_path, paths)):
            return False, "Supply bounded repository-relative editable paths."
        if len(set(paths)) != len(paths):
            return False, "Editable paths must be unique."
    files = inputs["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= 16:
        return False, "Supply one to 16 source files in this example."
    ids, paths = set(), set()
    required, optional = {"id", "path", "text"}, {"observed_at", "retrieved_at"}
    for file in files:
        if not isinstance(file, dict) or not required <= file.keys() <= required | optional:
            return False, "Each source file requires id, path and text."
        if not valid_nonempty_string(file["id"]) or not valid_path(file["path"]) or not isinstance(file["text"], str):
            return False, "Each source file requires a valid id, repository-relative path and text."
        if file["id"] in ids or file["path"] in paths:
            return False, "Source file IDs and paths must be unique."
        if any(key in file and not valid_timestamp(file[key]) for key in optional):
            return False, "Source timestamps must be ISO 8601 timestamps with a time zone."
        ids.add(file["id"])
        paths.add(file["path"])
    try:
        source_bytes = sum(len(file["text"].encode("utf-8")) for file in files)
    except UnicodeEncodeError:
        return False, "Source snapshots must be valid UTF-8."
    if source_bytes > 32_000 or any("\0" in file["text"] for file in files):
        return False, "The source snapshot exceeds the example's input limit."
    return True, ""


def fixture_response(job: dict[str, Any], _upstream_options: dict[str, Any]) -> dict[str, Any]:
    inputs = job["inputs"]
    result = {
        "format": "structured_coding",
        "operation": inputs["operation"],
        "base_revision": inputs["base_revision"],
        "summary": "Synthetic fixture. Supply the documented maths.py example to see a sample review or patch.",
        "outcome": "needs_context",
        "assumptions": [],
        "evidence_used": [],
        "verification": {"status": "not_run", "suggested_checks": []},
        "model": {"provider": None, "name": None, "version": None, "reasoning_effort": None},
        "provenance": [],
    }
    source = next((file for file in inputs["files"] if file["path"] == EXAMPLE_PATH and file["text"] == EXAMPLE_TEXT), None)
    if source is None:
        return result

    if inputs["operation"] == "review_code":
        result.update(
            outcome="review_completed",
            summary="Synthetic review of the documented addition fixture.",
            findings=[{
                "severity": "medium", "file_id": source["id"], "start_line": 2, "end_line": 2,
                "message": "The addition function subtracts its second argument.",
                "recommendation": "Replace subtraction with addition.",
            }],
        )
    elif EXAMPLE_PATH in job["constraints"]["editable_paths"]:
        result.update(
            outcome="patch_proposed",
            summary="Synthetic patch for the documented addition fixture.",
            patch="--- a/maths.py\n+++ b/maths.py\n@@ -1,2 +1,2 @@\n def add(left, right):\n-    return left - right\n+    return left + right\n",
        )
    else:
        return result

    result["verification"]["suggested_checks"] = ["Verify add(2, 3) returns 5."]
    result["evidence_used"] = [source["id"]]
    result["provenance"] = [{
        "source": "supplied_snapshot", "reference": source["id"], "base_revision": inputs["base_revision"],
        **{key: source[key] for key in ("observed_at", "retrieved_at") if key in source},
    }]
    return result


class CodingExampleAdapter(ProviderAdapter):
    """Deterministic contract fixture with a replaceable local response function."""

    def __init__(self, respond: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] = fixture_response):
        self.respond = respond

    def execute(self, job: dict[str, Any]) -> dict[str, Any]:
        upstream_options = {"reasoning": {"effort": job["constraints"]["reasoning_effort"]}}
        return self.respond(job, upstream_options)
