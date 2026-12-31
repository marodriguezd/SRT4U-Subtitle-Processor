"""History endpoints: read-only views over HistoryStore."""

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from ...services.history_store import HistoryError
from ..deps import open_history
from ..schemas import HistoryItemModel, HistoryListResponse

router = APIRouter(tags=["history"])


def _public_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Shape a store row for the API: file name only, never the full path.

    The store keeps the absolute path for the local front-ends; the API
    exposes just the name, which matters once the server is reachable
    beyond loopback (``serve --allow-remote``, no authentication).
    """
    providers_used = row.get("providers_used")
    file_path = row.get("file_path")
    return {
        **row,
        "file_path": Path(file_path).name if file_path else file_path,
        "providers_used": (
            providers_used if isinstance(providers_used, list) else None
        ),
    }


@router.get(
    "/history",
    response_model=HistoryListResponse,
    summary="List recent execution runs",
    description="Local SQLite execution history with filters. No raw query language.",
)
def list_history(
    provider: Optional[str] = Query(
        default=None, description="Filter by requested provider"
    ),
    operation: Optional[str] = Query(
        default=None,
        description="process, analyze, qa, benchmark, transcription, pipeline, extraction, merge, or split",
    ),
    limit: int = Query(default=20, ge=1, le=1000, description="Maximum rows to return"),
    errors_only: bool = Query(default=False, description="Only failed runs"),
    fallback_only: bool = Query(
        default=False, description="Only runs that used fallback"
    ),
) -> HistoryListResponse:
    if operation is not None and operation not in {
        "process",
        "analyze",
        "qa",
        "benchmark",
        "transcription",
        "pipeline",
        "extraction",
        "merge",
        "split",
    }:
        raise HTTPException(status_code=422, detail="invalid operation")
    try:
        with open_history() as store:
            rows = store.recent_runs(
                limit=limit,
                provider=provider,
                operation=operation,
                only_errors=errors_only,
                only_fallbacks=fallback_only,
            )
    except HistoryError as exc:
        raise HTTPException(
            status_code=500, detail="history store unavailable"
        ) from exc
    items = [HistoryItemModel(**_public_row(row)) for row in rows]
    return HistoryListResponse(items=items)


@router.get(
    "/history/{run_id}",
    response_model=HistoryItemModel,
    summary="Execution run details",
    description="A single history record by ID.",
    responses={404: {"description": "Run not found"}},
)
def get_history(run_id: int) -> HistoryItemModel:
    try:
        with open_history() as store:
            row = store.get_run(run_id)
    except HistoryError as exc:
        raise HTTPException(
            status_code=500, detail="history store unavailable"
        ) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="run not found")
    return HistoryItemModel(**_public_row(row))
