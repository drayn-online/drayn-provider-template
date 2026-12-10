from __future__ import annotations

import secrets
import threading
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from adapters.coding_example import validate_coding_job
from capabilities import CODING_TASK, X_OBSERVE
from schemas import PROTOCOL_VERSION, validate_job, validate_x_observe_job


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class DRAYNProvider:
    """Reusable DRAYN provider boundary."""

    def __init__(self, provider_id: str, capabilities: dict[str, Any]):
        self.provider_id = provider_id
        self.capabilities = capabilities
        self.token = secrets.token_urlsafe(32)
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.adapters: dict[str, Any] = {}

    def register_adapter(self, capability_id: str, adapter: Any) -> None:
        self.adapters[capability_id] = adapter

    def validate(self, request: dict[str, Any]) -> tuple[bool, str]:
        versions = {key: capability["version"] for key, capability in self.capabilities.items()}
        ok, message = validate_job(request, versions)
        if not ok:
            return False, message

        capability_id = request["capability"]["id"]

        if capability_id == X_OBSERVE.id:
            return validate_x_observe_job(request)
        if capability_id == CODING_TASK.id:
            return validate_coding_job(request)

        return True, ""

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        ok, message = self.validate(request)
        if not ok:
            return {
                "status_code": 400,
                "payload": {
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": message,
                    }
                },
            }

        job_id = request["job_id"]
        capability_id = request["capability"]["id"]

        with self.lock:
            if job_id in self.jobs:
                existing = self.jobs[job_id]
                original = existing["request"]
                if CODING_TASK.id in (capability_id, original["capability"]["id"]) and request != original:
                    return {
                        "status_code": 409,
                        "payload": {"error": {
                            "code": "JOB_ID_CONFLICT",
                            "message": "The job ID is already bound to a different request.",
                        }},
                    }
                payload = {
                    "job_id": job_id,
                    "provider_id": self.provider_id,
                    "status": existing["status"],
                }
                if existing.get("error"):
                    payload["error"] = existing["error"]
                return {"status_code": 202, "payload": payload}

            if capability_id not in self.adapters:
                error = {
                    "code": "CAPABILITY_UNAVAILABLE",
                    "message": "Capability is declared but not currently available.",
                }
                self.jobs[job_id] = {
                    "request": deepcopy(request),
                    "provider_id": self.provider_id,
                    "status": "refused",
                    "error": error,
                }
                return {
                    "status_code": 409,
                    "payload": {
                        "job_id": job_id,
                        "provider_id": self.provider_id,
                        "status": "refused",
                        "error": error,
                    },
                }

            self.jobs[job_id] = {
                "request": deepcopy(request),
                "provider_id": self.provider_id,
                "status": "accepted",
                "accepted_at": now(),
            }

        threading.Thread(target=self._execute, args=(job_id,), daemon=True).start()

        return {
            "status_code": 202,
            "payload": {
                "job_id": job_id,
                "provider_id": self.provider_id,
                "status": "accepted",
            },
        }

    def _execute(self, job_id: str) -> None:
        with self.lock:
            job = self.jobs[job_id]
            job["status"] = "running"
            job["started_at"] = now()

        request = job["request"]
        adapter = self.adapters[request["capability"]["id"]]

        try:
            result = adapter.execute(request)
            with self.lock:
                job["status"] = "completed"
                job["completed_at"] = now()
                job["work_reference"] = f"work_{uuid.uuid4().hex[:12]}"
                job["result"] = result
        except Exception as exc:
            with self.lock:
                job["status"] = "failed"
                job["completed_at"] = now()
                job["error"] = {
                    "code": "EXECUTION_FAILED",
                    "message": str(exc),
                }

    def status(self, job_id: str) -> tuple[int, dict[str, Any]]:
        with self.lock:
            job = self.jobs.get(job_id)

        if not job:
            return 404, {"error": {
                "code": "JOB_NOT_FOUND",
                "message": "Job does not exist.",
            }}

        payload = {
            "job_id": job_id,
            "provider_id": self.provider_id,
            "status": job["status"],
        }
        if job.get("error"):
            payload["error"] = job["error"]
        return 200, payload

    def result(self, job_id: str) -> tuple[int, dict[str, Any]]:
        with self.lock:
            job = self.jobs.get(job_id)

        if not job:
            return 404, {"error": {
                "code": "JOB_NOT_FOUND",
                "message": "Job does not exist.",
            }}

        if job["status"] != "completed":
            return 409, {"error": {
                "code": "RESULT_NOT_READY",
                "message": "Only completed jobs have results.",
            }}

        request = job["request"]
        result = job["result"]
        provenance = result.get("provenance", [])
        if request["capability"]["id"] == CODING_TASK.id:
            result = {key: value for key, value in result.items() if key != "provenance"}

        return 200, {
            "job_id": job_id,
            "provider_id": self.provider_id,
            "capability": request["capability"],
            "status": "completed",
            "result": result,
            "provenance": provenance,
            "accounting": {
                "accepted_at": job["accepted_at"],
                "started_at": job["started_at"],
                "completed_at": job["completed_at"],
                "work_reference": job["work_reference"],
            },
            "payment": request["payment"],
        }

    def descriptor(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "protocol_version": PROTOCOL_VERSION,
            "capabilities": list(self.capabilities.values()),
            "status": "available",
        }
