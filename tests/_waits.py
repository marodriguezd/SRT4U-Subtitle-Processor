"""Shared deterministic waits for the test suite.

One home for the polling helpers that used to be copy-pasted across
test modules (``_wait_job`` existed in two variants): every wait here
is a deadline poll on real state, never a fixed sleep.
"""

import time

WAIT = 15.0


def _wait_job(client, job_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.05)
    raise TimeoutError(f"job {job_id} did not finish")


def _pump_until(qapp, predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _wait_for_batch(window, qapp, timeout=15.0):
    """Wait for the batch worker: pump queued signals, then join the thread."""
    worker = getattr(window, "batch_worker", None)
    assert worker is not None, "batch worker was not started"
    assert _pump_until(qapp, lambda: not window._batch_running, timeout=timeout), (
        "batch timed out"
    )
    assert worker.wait(int(timeout * 1000))
    qapp.processEvents()
