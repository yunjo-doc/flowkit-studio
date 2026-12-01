from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.common import get_or_404, patch_dict
from core import events, orchestrator
from engines import consistency_engine as ce
from engines import director_engine, prompt_engine
from schemas.models import (ApproveIn, BatchGenerateIn, ComposeIn, GenerateIn, PlanShotsIn, ReorderIn, SceneIn,
                            ScenePatch, SelectCandidateIn, ShotIn, ShotPatch)
from storage.database import db, new_id, now

router = APIRouter(tags=["storyboard"])


# ---------------------------------------------------------------- 장면
def _scene_with_shots(sc: dict) -> dict:
    sc["shots"] = db().all("SELECT * FROM shots WHERE scene_id=? ORDER BY shot_number", (sc["id"],))
    return sc


@router.get("/projects/{project_id}/storyboard")
def storyboard(project_id: str):
    scenes = db().all("SELECT * FROM scenes WHERE project_id=? ORDER BY scene_number", (project_id,))
    return [_scene_with_shots(s) for s in scenes]


@router.post("/projects/{project_id}/scenes")
def create_scene(project_id: str, body: SceneIn):
    get_or_404("projects", project_id, "프로젝트")
    num = (db().scalar("SELECT MAX(scene_number) FROM scenes WHERE project_id=?", (project_id,)) or 0) + 1
    folders = {r["folder"] for r in db().all("SELECT folder FROM scenes WHERE project_id=?", (project_id,))}
    k = num
    while f"scene_{k:03d}" in folders:
        k += 1
    sid = new_id("s_")
    db().insert("scenes", {"id": sid, "project_id": project_id, "scene_number": num, "folder": f"scene_{k:03d}",
                           **body.model_dump(), "created_at": now(), "updated_at": now()})
    return _scene_with_shots(get_or_404("scenes", sid))


@router.patch("/scenes/{scene_id}")
def update_scene(scene_id: str, body: ScenePatch):
    get_or_404("scenes", scene_id, "장면")
    db().update("scenes", scene_id, {**patch_dict(body), "updated_at": now()})
    return _scene_with_shots(get_or_404("scenes", scene_id))


@router.delete("/scenes/{scene_id}")
def delete_scene(scene_id: str):
    sc = get_or_404("scenes", scene_id, "장면")
    db().execute("DELETE FROM scenes WHERE id=?", (scene_id,))
    for i, s in enumerate(db().all("SELECT id FROM scenes WHERE project_id=? ORDER BY scene_number",
                                   (sc["project_id"],)), start=1):
        db().update("scenes", s["id"], {"scene_number": i})
    return {"ok": True}


@router.post("/projects/{project_id}/scenes/reorder")
def reorder_scenes(project_id: str, body: ReorderIn):
    with db().transaction():
        for i, sid in enumerate(body.ids, start=1):
            db().execute("UPDATE scenes SET scene_number=?, updated_at=? WHERE id=? AND project_id=?",
                         (i, now(), sid, project_id))
    return storyboard(project_id)


@router.post("/scenes/{scene_id}/plan-shots")
def plan_shots(scene_id: str, body: PlanShotsIn):
    """Director Engine 으로 장면을 컷으로 다시 나눈다. 승인된 컷이 있으면 교체하지 않는다."""
    sc = get_or_404("scenes", scene_id, "장면")
    if body.replace and db().scalar("SELECT COUNT(*) FROM shots WHERE scene_id=? AND (image_approved=1 OR video_approved=1)",
                                    (scene_id,)):
        raise HTTPException(409, "승인된 컷이 있어 컷 구성을 교체할 수 없습니다.")
    from engines import script_engine
    beats, _ = script_engine.parse_lines((sc.get("source_text") or sc.get("summary") or "").split("\n"))
    planned = director_engine.plan_shots({**sc, "beats": beats}, max_shots=body.max_shots,
                                         default_duration=body.default_duration)
    with db().transaction():
        if body.replace:
            db().execute("DELETE FROM shots WHERE scene_id=?", (scene_id,))
        base = 0 if body.replace else (db().scalar("SELECT MAX(shot_number) FROM shots WHERE scene_id=?", (scene_id,)) or 0)
        for s in planned:
            db().insert("shots", {"id": new_id("sh_"), "scene_id": scene_id, "project_id": sc["project_id"],
                                  "shot_number": base + s["shot_number"], "duration": s["duration"],
                                  "camera": s["camera"], "composition": s["composition"], "lighting": s["lighting"],
                                  "action": s["action"], "dialogue": s["dialogue"], "characters": s["characters"],
                                  "status": "pending", "created_at": now(), "updated_at": now()})
        db().update("scenes", scene_id, {"duration": sum(s["duration"] for s in planned), "updated_at": now()})
    return _scene_with_shots(get_or_404("scenes", scene_id))


# ---------------------------------------------------------------- 컷
@router.post("/scenes/{scene_id}/shots")
def create_shot(scene_id: str, body: ShotIn):
    sc = get_or_404("scenes", scene_id, "장면")
    num = (db().scalar("SELECT MAX(shot_number) FROM shots WHERE scene_id=?", (scene_id,)) or 0) + 1
    sid = new_id("sh_")
    db().insert("shots", {"id": sid, "scene_id": scene_id, "project_id": sc["project_id"], "shot_number": num,
                          **body.model_dump(), "status": "pending", "created_at": now(), "updated_at": now()})
    return get_or_404("shots", sid)


@router.get("/shots/{shot_id}")
def get_shot(shot_id: str):
    s = get_or_404("shots", shot_id, "컷")
    s["scene"] = get_or_404("scenes", s["scene_id"])
    s["candidates"] = db().all("SELECT * FROM media_assets WHERE shot_id=? ORDER BY created_at DESC", (shot_id,))
    s["tasks"] = db().all("SELECT * FROM tasks WHERE shot_id=? ORDER BY created_at DESC LIMIT 20", (shot_id,))
    return s


@router.patch("/shots/{shot_id}")
def update_shot(shot_id: str, body: ShotPatch):
    get_or_404("shots", shot_id, "컷")
    db().update("shots", shot_id, {**patch_dict(body), "updated_at": now()})
    events.emit("shot", id=shot_id)
    return get_or_404("shots", shot_id)


@router.delete("/shots/{shot_id}")
def delete_shot(shot_id: str):
    s = get_or_404("shots", shot_id, "컷")
    db().execute("DELETE FROM shots WHERE id=?", (shot_id,))
    for i, r in enumerate(db().all("SELECT id FROM shots WHERE scene_id=? ORDER BY shot_number", (s["scene_id"],)), 1):
        db().update("shots", r["id"], {"shot_number": i})
    return {"ok": True}


@router.post("/scenes/{scene_id}/shots/reorder")
def reorder_shots(scene_id: str, body: ReorderIn):
    with db().transaction():
        for i, sid in enumerate(body.ids, start=1):
            db().execute("UPDATE shots SET shot_number=? WHERE id=? AND scene_id=?", (i, sid, scene_id))
    return _scene_with_shots(get_or_404("scenes", scene_id))


def _context(shot: dict) -> tuple[dict, dict, list[dict], dict | None]:
    scene = get_or_404("scenes", shot["scene_id"])
    project = get_or_404("projects", shot["project_id"])
    chars = db().all("SELECT * FROM characters WHERE project_id=?", (shot["project_id"],))
    prev = db().one("SELECT * FROM shots WHERE scene_id=? AND shot_number<? ORDER BY shot_number DESC LIMIT 1",
                    (shot["scene_id"], shot["shot_number"]))
    return scene, project, chars, prev


def compose_shot(shot_id: str, style: str | None = None, save_version: bool = True) -> dict:
    shot = get_or_404("shots", shot_id, "컷")
    scene, project, chars, prev = _context(shot)
    style = style or db().get_setting("default_style", "cinematic")
    out = prompt_engine.compose(shot, scene, chars, prev, style=style, aspect_ratio=project["aspect_ratio"])
    db().update("shots", shot_id, {"image_prompt": out["image_prompt"], "video_prompt": out["video_prompt"],
                                   "negative_prompt": out["negative_prompt"], "updated_at": now()})
    if save_version:
        for kind in ("image", "video"):
            v = (db().scalar("SELECT MAX(version) FROM prompts WHERE shot_id=? AND kind=?", (shot_id, kind)) or 0) + 1
            db().insert("prompts", {"id": new_id("pr_"), "shot_id": shot_id, "kind": kind, "version": v,
                                    "source": "director", "body": out[f"{kind}_prompt"],
                                    "negative": out["negative_prompt"], "created_at": now()})
    return {**get_or_404("shots", shot_id), "elements": out["elements"]}


@router.post("/shots/{shot_id}/compose")
def compose(shot_id: str, body: ComposeIn):
    return compose_shot(shot_id, body.style, body.save_version)


@router.post("/projects/{project_id}/compose-all")
def compose_all(project_id: str, body: ComposeIn, only_empty: bool = True):
    done = skipped = 0
    for s in db().all("SELECT s.id, s.image_prompt FROM shots s JOIN scenes c ON c.id=s.scene_id "
                      "WHERE s.project_id=? ORDER BY c.scene_number, s.shot_number", (project_id,)):
        if only_empty and (s["image_prompt"] or "").strip():
            skipped += 1
            continue
        compose_shot(s["id"], body.style, body.save_version)
        done += 1
    return {"composed": done, "skipped": skipped}


@router.get("/shots/{shot_id}/validate")
def validate(shot_id: str):
    shot = get_or_404("shots", shot_id, "컷")
    scene, _, chars, prev = _context(shot)
    versions = db().scalar("SELECT COUNT(*) FROM prompts WHERE shot_id=?", (shot_id,))
    linked = db().scalar("SELECT COUNT(*) FROM generations WHERE shot_id=? AND prompt_id IS NOT NULL", (shot_id,))
    return {"checks": prompt_engine.validate(shot, scene, chars, prev, versions, linked),
            "consistency": ce.check_shot(shot, chars)}


@router.post("/shots/{shot_id}/approve")
def approve(shot_id: str, body: ApproveIn):
    shot = get_or_404("shots", shot_id, "컷")
    col = "image_approved" if body.kind == "image" else "video_approved"
    path = shot["image_path"] if body.kind == "image" else shot["video_path"]
    if body.approved and not path:
        raise HTTPException(400, "승인할 결과가 없습니다")
    status = f"{body.kind}_approved" if body.approved else f"{body.kind}_ready"
    db().update("shots", shot_id, {col: body.approved, "status": status, "updated_at": now()})
    events.emit("shot", id=shot_id)
    return get_or_404("shots", shot_id)


@router.post("/shots/{shot_id}/select-candidate")
def select_candidate(shot_id: str, body: SelectCandidateIn):
    """이전 버전 결과를 현재 결과로 지정한다 (승인 상태는 해제)."""
    a = get_or_404("media_assets", body.asset_id, "후보")
    if a["shot_id"] != shot_id or a["kind"] not in ("image", "video"):
        raise HTTPException(400, "이 컷의 후보가 아닙니다")
    col, ok = ("image_path", "image_approved") if a["kind"] == "image" else ("video_path", "video_approved")
    db().update("shots", shot_id, {col: a["path"], ok: 0, "status": f"{a['kind']}_ready", "updated_at": now()})
    events.emit("shot", id=shot_id)
    return get_shot(shot_id)


# ---------------------------------------------------------------- 생성
def _run(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except orchestrator.PipelineError as e:
        raise HTTPException(e.code, str(e)) from e


@router.post("/shots/{shot_id}/generate/{kind}")
def generate(shot_id: str, kind: str, body: GenerateIn):
    if kind not in ("image", "video"):
        raise HTTPException(400, "kind 는 image 또는 video 입니다")
    return _run(orchestrator.generate_for_shot, shot_id, kind, body.provider_id, body.model_dump(exclude_none=True))


@router.post("/projects/{project_id}/generate")
def batch_generate(project_id: str, body: BatchGenerateIn):
    return _run(orchestrator.batch_generate, project_id, body.kind, scene_id=body.scene_id,
                only_missing=body.only_missing, only_failed=body.only_failed, provider_id=body.provider_id,
                extra=body.model_dump(exclude_none=True, exclude={"kind", "scene_id", "only_missing", "only_failed"}))


@router.get("/projects/{project_id}/estimate")
def estimate(project_id: str, kind: str = "image", count: int = 1, provider_id: str | None = None):
    return orchestrator.estimate(project_id, kind, count, provider_id)
