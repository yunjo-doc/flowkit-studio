"""AI 프롬프트 연구소 — 버전 관리, 비교, 최적화, 승인(고정), 평가 메모."""
from __future__ import annotations

from fastapi import APIRouter

from api.common import get_or_404, patch_dict
from engines import prompt_engine
from schemas.models import OptimizeIn, PromptPatch, PromptVersionIn
from storage.database import db, new_id, now

router = APIRouter(tags=["prompts"])


@router.get("/shots/{shot_id}/prompts")
def list_versions(shot_id: str, kind: str | None = None):
    sql = "SELECT * FROM prompts WHERE shot_id=?" + (" AND kind=?" if kind else "") + " ORDER BY kind, version DESC"
    rows = db().all(sql, (shot_id, kind) if kind else (shot_id,))
    for r in rows:
        r["generations"] = db().all(
            "SELECT g.id, g.kind, g.result_paths_json AS result_paths, g.created_at, t.status FROM generations g "
            "LEFT JOIN tasks t ON t.generation_id=g.id WHERE g.prompt_id=? ORDER BY g.created_at DESC", (r["id"],))
    return rows


@router.post("/shots/{shot_id}/prompts")
def add_version(shot_id: str, body: PromptVersionIn):
    get_or_404("shots", shot_id, "컷")
    v = (db().scalar("SELECT MAX(version) FROM prompts WHERE shot_id=? AND kind=?", (shot_id, body.kind)) or 0) + 1
    pid = new_id("pr_")
    db().insert("prompts", {"id": pid, "shot_id": shot_id, "kind": body.kind, "version": v, "source": body.source,
                            "body": body.body, "negative": body.negative, "note": body.note, "created_at": now()})
    if body.apply:
        _apply(shot_id, body.kind, body.body, body.negative)
    return get_or_404("prompts", pid)


def _apply(shot_id: str, kind: str, text: str, negative: str = "") -> None:
    data = {f"{kind}_prompt": text, "updated_at": now()}
    if negative and kind == "image":
        data["negative_prompt"] = negative
    db().update("shots", shot_id, data)


@router.post("/prompts/{prompt_id}/apply")
def apply_version(prompt_id: str):
    p = get_or_404("prompts", prompt_id, "프롬프트")
    _apply(p["shot_id"], p["kind"], p["body"], p["negative"])
    return get_or_404("shots", p["shot_id"])


@router.patch("/prompts/{prompt_id}")
def patch_version(prompt_id: str, body: PromptPatch):
    p = get_or_404("prompts", prompt_id, "프롬프트")
    data = patch_dict(body)
    if data.get("approved"):
        # 승인된 프롬프트는 컷당 종류별 하나로 고정
        db().execute("UPDATE prompts SET approved=0 WHERE shot_id=? AND kind=?", (p["shot_id"], p["kind"]))
        _apply(p["shot_id"], p["kind"], p["body"], p["negative"])
    db().update("prompts", prompt_id, data)
    return get_or_404("prompts", prompt_id)


@router.delete("/prompts/{prompt_id}")
def delete_version(prompt_id: str):
    db().execute("DELETE FROM prompts WHERE id=? AND approved=0", (prompt_id,))
    return {"ok": True}


@router.post("/shots/{shot_id}/optimize")
def optimize(shot_id: str, body: OptimizeIn):
    """기본 → 연출 개선 → 모델 최적화 프롬프트 비교용 결과를 돌려준다 (저장은 별도)."""
    shot = get_or_404("shots", shot_id, "컷")
    base = body.body or shot[f"{body.kind}_prompt"] or ""
    return {"kind": body.kind, "base": base,
            "optimized": prompt_engine.optimize(base, body.target, body.kind)}
