from __future__ import annotations

from fastapi import APIRouter

from api.common import get_or_404
from core import events
from core.task_queue import queue
from storage.database import db

router = APIRouter(tags=["tasks"])


@router.get("/tasks")
def list_tasks(status: str | None = None, project_id: str | None = None, kind: str | None = None, limit: int = 200):
    sql = ("SELECT t.*, g.prompt, g.provider_kind, g.model, g.external_job_id, g.result_paths_json AS result_paths, "
           "p.name AS project_name, s.shot_number, c.scene_number FROM tasks t "
           "LEFT JOIN generations g ON g.id=t.generation_id LEFT JOIN projects p ON p.id=t.project_id "
           "LEFT JOIN shots s ON s.id=t.shot_id LEFT JOIN scenes c ON c.id=s.scene_id WHERE 1=1")
    args: list = []
    if status:
        statuses = status.split(",")
        sql += f" AND t.status IN ({','.join('?' * len(statuses))})"
        args += statuses
    if project_id:
        sql += " AND t.project_id=?"
        args.append(project_id)
    if kind:
        sql += " AND t.kind=?"
        args.append(kind)
    sql += " ORDER BY t.created_at DESC LIMIT ?"
    args.append(limit)
    rows = db().all(sql, args)
    import json
    for r in rows:
        if isinstance(r.get("result_paths"), str):
            r["result_paths"] = json.loads(r["result_paths"])
    return rows


@router.get("/tasks/{task_id}/logs")
def task_logs(task_id: str):
    get_or_404("tasks", task_id, "작업")
    return db().all("SELECT * FROM generation_logs WHERE task_id=? ORDER BY id", (task_id,))


@router.post("/tasks/{task_id}/cancel")
def cancel(task_id: str):
    get_or_404("tasks", task_id, "작업")
    queue.cancel(task_id)
    return get_or_404("tasks", task_id)


@router.post("/tasks/{task_id}/retry")
def retry(task_id: str):
    get_or_404("tasks", task_id, "작업")
    queue.retry(task_id)
    return get_or_404("tasks", task_id)


@router.post("/tasks/retry-failed")
def retry_failed(project_id: str | None = None):
    rows = db().all("SELECT id FROM tasks WHERE status='failed'" + (" AND project_id=?" if project_id else ""),
                    (project_id,) if project_id else ())
    for r in rows:
        queue.retry(r["id"])
    return {"retried": len(rows)}


@router.delete("/tasks/finished")
def clear_finished():
    n = db().scalar("SELECT COUNT(*) FROM tasks WHERE status IN ('completed','cancelled')")
    db().execute("DELETE FROM generation_logs WHERE task_id IN (SELECT id FROM tasks WHERE status IN ('completed','cancelled'))")
    db().execute("DELETE FROM tasks WHERE status IN ('completed','cancelled')")
    return {"removed": n}


@router.get("/events")
def poll_events(since: int = 0):
    return events.since(since)
