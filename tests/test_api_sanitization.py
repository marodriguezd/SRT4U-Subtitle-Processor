"""Regression tests for the API output sanitization (audit tanda 2).

- Pipeline job results must not carry raw stage-error messages, which are
  built from ``str(exc)`` in the service and can embed server paths.
- History responses must expose only the file name, never the absolute
  path recorded by the local front-ends.
"""

import time

import pytest
from fastapi.testclient import TestClient

from application.api.app import create_app
from application.api.deps import public_stage_error
from application.api.jobs import JobManager
from application.services.history_store import HistoryStore
from application.services.media_pipeline import PipelineResult

SECRET_DIR = "/srv/srt4u-private/tmp-jobs"


@pytest.fixture
def client():
    app = create_app(job_manager=JobManager(max_workers=2))
    with TestClient(app) as test_client:
        yield test_client


def _wait_job(client, job_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.05)
    raise TimeoutError(job_id)


def test_public_stage_error_maps_categories_only():
    assert (
        public_stage_error({"error_type": "cancelled", "message": "raw"})
        == "pipeline cancelled"
    )
    assert (
        public_stage_error({"error_type": "model_unavailable", "message": "raw"})
        == "stage failed"
    )


def test_pipeline_job_errors_do_not_leak_server_paths(client, monkeypatch):
    result = PipelineResult(
        success=False,
        failed_stage="transcribe",
        errors=[
            {
                "stage": "transcribe",
                "error_type": "model_unavailable",
                "message": f"could not load {SECRET_DIR}/model.bin",
            },
            {
                "stage": "translate",
                "error_type": "cancelled",
                "message": f"cancelled while reading {SECRET_DIR}/in.srt",
            },
        ],
    )

    class _FakePipeline:
        def run(self, config):
            return result

    monkeypatch.setattr(
        "application.api.routes.pipeline.MediaPipeline", lambda: _FakePipeline()
    )
    response = client.post(
        "/api/v1/pipeline",
        files={
            "file": ("in.srt", "1\n00:00:01,000 --> 00:00:02,000\nHi\n", "text/plain")
        },
        data={"clean": "false"},
    )
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed"
    errors = job["result"]["errors"]
    assert errors[0]["stage"] == "transcribe"
    assert errors[0]["error_type"] == "model_unavailable"
    assert errors[0]["message"] == "stage failed"
    assert errors[1]["message"] == "pipeline cancelled"
    assert SECRET_DIR not in response.text
    assert SECRET_DIR not in str(job)


def test_history_responses_expose_only_the_file_name(client):
    absolute = "/home/someone/Videos/movie.srt"
    with HistoryStore() as store:
        run_id = store.record_run(
            "process", file_path=absolute, requested_provider="google"
        )
    listing = client.get("/api/v1/history?limit=10")
    assert listing.status_code == 200
    (item,) = [i for i in listing.json()["items"] if i["id"] == run_id]
    assert item["file_path"] == "movie.srt"
    assert "/home/someone" not in listing.text

    detail = client.get(f"/api/v1/history/{run_id}")
    assert detail.status_code == 200
    assert detail.json()["file_path"] == "movie.srt"
    assert "/home/someone" not in detail.text
