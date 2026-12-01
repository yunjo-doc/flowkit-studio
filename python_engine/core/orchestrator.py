"""orchestrator — 단계별 작업 실행과 의존성 관리.

- 컷 이미지 생성 → (승인) → 컷 영상 생성 → (승인) → 편집·출력
- 같은 컷·같은 종류의 활성 작업이 있으면 중복 제출하지 않는다.
"""
from __future__ import annotations

import hashlib
import json

from config import paths
from core import events
from core.task_queue import ACTIVE
from providers import manager
from providers.base import ProviderError
from storage.database import db, new_id, now


class PipelineError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _idem(kind: str, target: str, prompt: str, options: dict) -> str:
    raw = json.dumps([kind, target, prompt, options], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def active_task_for(shot_id: str, kind: str) -> dict | None:
    return db().one(f"SELECT * FROM tasks WHERE shot_id=? AND kind=? AND status IN ({','.join('?' * len(ACTIVE))})",
                    (shot_id, kind, *ACTIVE))


def enqueue(kind: str, project_id: str, prompt: str, options: dict, *, shot_id: str | None = None,
            provider_id: str | None = None, prompt_id: str | None = None, max_attempts: int | None = None) -> dict:
    if kind in ("image", "video"):
        try:
            pid = manager.resolve(kind, provider_id)
        except ProviderError as e:
            raise PipelineError(str(e)) from e
        prow = manager.get_row(pid)
    else:
        pid, prow = None, {"kind": "local"}

    key_base = _idem(kind, shot_id or project_id, prompt, options)
    dup = db().one(f"SELECT * FROM tasks WHERE idem_key LIKE ? AND status IN ({','.join('?' * len(ACTIVE))})",
                   (key_base + "%", *ACTIVE))
    if dup:
        return {"task": dup, "duplicate": True}
    if shot_id:
        other = active_task_for(shot_id, kind)
        if other:
            return {"task": other, "duplicate": True}

    gen_id, task_id = new_id("g_"), new_id("t_")
    model = options.get("model") or (prow.get("config") or {}).get(f"{kind}_model") or None
    db().insert("generations", {
        "id": gen_id, "project_id": project_id, "shot_id": shot_id, "kind": kind, "provider_id": pid,
        "provider_kind": prow["kind"], "model": model, "prompt": prompt, "prompt_id": prompt_id,
        "options": options, "created_at": now(),
    })
    db().insert("tasks", {
        "id": task_id, "generation_id": gen_id, "project_id": project_id, "shot_id": shot_id,
        "idem_key": f"{key_base}:{task_id}", "kind": kind, "status": "queued", "progress": 0, "attempts": 0,
        "max_attempts": max_attempts or int(db().get_setting("max_attempts", 3) or 3),
        "created_at": now(), "updated_at": now(),
    })
    db().log(task_id, f"대기열 등록: {kind} (provider={prow['kind']})")
    if shot_id:
        db().update("shots", shot_id, {"status": f"{kind}_queued", "updated_at": now()})
        events.emit("shot", id=shot_id)
    task = db().one("SELECT * FROM tasks WHERE id=?", (task_id,))
    events.emit("task", **task)
    return {"task": task, "duplicate": False}


def _latest_prompt_id(shot_id: str, kind: str) -> str | None:
    return db().scalar("SELECT id FROM prompts WHERE shot_id=? AND kind=? ORDER BY approved DESC, version DESC LIMIT 1",
                       (shot_id, kind))


def generate_for_shot(shot_id: str, kind: str, provider_id: str | None = None, extra: dict | None = None) -> dict:
    shot = db().one("SELECT * FROM shots WHERE id=?", (shot_id,))
    if not shot:
        raise PipelineError("컷을 찾을 수 없습니다", 404)
    project = db().one("SELECT * FROM projects WHERE id=?", (shot["project_id"],))
    extra = extra or {}
    options: dict = {"ratio": extra.get("ratio") or project["aspect_ratio"]}
    if extra.get("model"):
        options["model"] = extra["model"]

    if kind == "image":
        prompt = shot["image_prompt"]
        if not prompt.strip():
            raise PipelineError("이미지 프롬프트가 비어 있습니다. 먼저 프롬프트를 생성하세요.")
        options["negative_prompt"] = shot["negative_prompt"]
        # 등장 캐릭터의 승인된 참조 이미지를 함께 전달 (일관성)
        names = shot.get("characters") or []
        refs = []
        if names:
            qs = ",".join("?" * len(names))
            for c in db().all(f"SELECT reference_path FROM characters WHERE project_id=? AND (name IN ({qs}) OR code IN ({qs}))",
                              (project["id"], *names, *names)):
                if c["reference_path"]:
                    refs.append(c["reference_path"])
        options["references"] = refs
    else:
        prompt = shot["video_prompt"]
        if not prompt.strip():
            raise PipelineError("영상 프롬프트가 비어 있습니다.")
        image = shot["image_path"]
        if not image:
            raise PipelineError("영상 생성에는 컷 이미지가 필요합니다. 먼저 이미지를 생성·승인하세요.")
        if db().get_setting("require_image_approval", True) and not shot["image_approved"]:
            raise PipelineError("이미지가 승인되지 않았습니다. 이미지 승인 후 영상을 생성하세요.")
        options["image"] = image
        options["duration"] = int(extra.get("duration") or shot["duration"] or 5)
        if extra.get("resolution"):
            options["resolution"] = extra["resolution"]
    return enqueue(kind, project["id"], prompt, options, shot_id=shot_id, provider_id=provider_id,
                   prompt_id=_latest_prompt_id(shot_id, kind))


def batch_generate(project_id: str, kind: str, *, scene_id: str | None = None, only_missing: bool = True,
                   only_failed: bool = False, provider_id: str | None = None, extra: dict | None = None) -> dict:
    sql = "SELECT s.* FROM shots s JOIN scenes c ON c.id=s.scene_id WHERE s.project_id=?"
    args: list = [project_id]
    if scene_id:
        sql += " AND s.scene_id=?"
        args.append(scene_id)
    sql += " ORDER BY c.scene_number, s.shot_number"
    queued, skipped = [], []
    for s in db().all(sql, args):
        path_col, ok_col = ("image_path", "image_approved") if kind == "image" else ("video_path", "video_approved")
        if s[ok_col]:
            skipped.append({"shot_id": s["id"], "reason": "승인됨"})
            continue
        if only_failed and s["status"] != "failed":
            skipped.append({"shot_id": s["id"], "reason": "실패 상태 아님"})
            continue
        if only_missing and not only_failed and s[path_col]:
            skipped.append({"shot_id": s["id"], "reason": "결과 있음"})
            continue
        try:
            r = generate_for_shot(s["id"], kind, provider_id, extra)
            (skipped if r["duplicate"] else queued).append(
                {"shot_id": s["id"], "task_id": r["task"]["id"], **({"reason": "진행 중"} if r["duplicate"] else {})})
        except PipelineError as e:
            skipped.append({"shot_id": s["id"], "reason": str(e)})
    return {"queued": queued, "skipped": skipped}


def estimate(project_id: str, kind: str, count: int, provider_id: str | None = None) -> dict:
    try:
        pid = manager.resolve(kind, provider_id)
    except ProviderError as e:
        return {"ok": False, "message": str(e)}
    inst = manager.instance(pid)
    per = inst.estimate_cost(kind, {})
    total = per["credits"] * count if isinstance(per.get("credits"), (int, float)) else None
    row = manager.get_row(pid)
    return {"ok": True, "provider": row["name"], "count": count, "per_item": per.get("credits"),
            "total": total, "note": per.get("note", ""), "data_root": str(paths().root)}
