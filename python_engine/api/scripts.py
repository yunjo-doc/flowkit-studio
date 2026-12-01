from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.common import get_or_404
from engines import director_engine, script_engine
from engines import consistency_engine as ce
from schemas.models import ApplyAnalysisIn, ScriptIn
from storage import file_manager as fm
from storage.database import db, new_id, now

router = APIRouter(tags=["scripts"])


@router.get("/projects/{project_id}/scripts")
def list_scripts(project_id: str):
    return db().all("SELECT id, project_id, version, approved, created_at, length(raw_text) AS length "
                    "FROM scripts WHERE project_id=? ORDER BY version DESC", (project_id,))


@router.get("/projects/{project_id}/script")
def latest_script(project_id: str):
    return db().one("SELECT * FROM scripts WHERE project_id=? ORDER BY version DESC LIMIT 1", (project_id,))


@router.get("/scripts/{script_id}")
def get_script(script_id: str):
    return get_or_404("scripts", script_id, "대본")


@router.post("/projects/{project_id}/scripts")
def save_script(project_id: str, body: ScriptIn):
    """원문은 항상 새 버전으로 보존한다. 저장과 동시에 분석한다."""
    p = get_or_404("projects", project_id, "프로젝트")
    version = (db().scalar("SELECT MAX(version) FROM scripts WHERE project_id=?", (project_id,)) or 0) + 1
    analysis = script_engine.analyze(body.raw_text)
    sid = new_id("sc_")
    db().insert("scripts", {"id": sid, "project_id": project_id, "version": version, "raw_text": body.raw_text,
                            "analysis": analysis, "created_at": now()})
    f = fm.project_dir(p) / "script" / f"script_v{version}.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body.raw_text, encoding="utf-8")
    db().update("projects", project_id, {"updated_at": now()})
    return get_or_404("scripts", sid)


@router.post("/scripts/analyze")
def analyze_preview(body: ScriptIn):
    return script_engine.analyze(body.raw_text)


@router.post("/projects/{project_id}/apply-analysis")
def apply_analysis(project_id: str, body: ApplyAnalysisIn):
    """분석 결과를 장면·컷·캐릭터 데이터로 반영한다."""
    get_or_404("projects", project_id, "프로젝트")
    script = get_or_404("scripts", body.script_id, "대본")
    analysis = script.get("analysis") or script_engine.analyze(script["raw_text"])
    existing = db().scalar("SELECT COUNT(*) FROM scenes WHERE project_id=?", (project_id,))
    if existing and not body.replace_existing:
        raise HTTPException(409, f"이미 장면 {existing}개가 있습니다. '기존 장면 교체'를 선택하거나 장면을 정리하세요.")

    created_chars = []
    with db().transaction():
        if body.replace_existing:
            approved = db().scalar("SELECT COUNT(*) FROM shots WHERE project_id=? AND (image_approved=1 OR video_approved=1)",
                                   (project_id,))
            if approved:
                raise HTTPException(409, f"승인된 컷 {approved}개가 있어 교체할 수 없습니다. 승인을 해제하거나 새 프로젝트로 복제하세요.")
            db().execute("DELETE FROM scenes WHERE project_id=?", (project_id,))
        if body.create_characters:
            have = {r["name"] for r in db().all("SELECT name FROM characters WHERE project_id=?", (project_id,))}
            n = db().scalar("SELECT COUNT(*) FROM characters WHERE project_id=?", (project_id,)) or 0
            for c in analysis["characters"]:
                if c["name"] in have:
                    continue
                n += 1
                row = {"id": new_id("ch_"), "project_id": project_id, "code": f"CHAR_{n:03d}", "name": c["name"],
                       "created_at": now(), "updated_at": now()}
                row["fixed_prompt"] = ce.fixed_prompt(row)
                db().insert("characters", row)
                created_chars.append(row["name"])

        start = (db().scalar("SELECT MAX(scene_number) FROM scenes WHERE project_id=?", (project_id,)) or 0)
        folders = {r["folder"] for r in db().all("SELECT folder FROM scenes WHERE project_id=?", (project_id,))}
        for sc in analysis["scenes"]:
            num = start + sc["number"]
            folder = f"scene_{num:03d}"
            k = num
            while folder in folders:
                k += 1
                folder = f"scene_{k:03d}"
            folders.add(folder)
            scene_id = new_id("s_")
            shots = director_engine.plan_shots(sc, max_shots=body.max_shots,
                                               default_duration=body.default_duration) if body.auto_shots else []
            db().insert("scenes", {
                "id": scene_id, "project_id": project_id, "scene_number": num, "folder": folder,
                "title": sc["title"], "location": sc["location"], "time_of_day": sc["time_of_day"],
                "summary": sc["summary"], "source_text": sc["source_text"], "characters": sc["characters"],
                "duration": sum(s["duration"] for s in shots), "created_at": now(), "updated_at": now()})
            for s in shots:
                db().insert("shots", {
                    "id": new_id("sh_"), "scene_id": scene_id, "project_id": project_id,
                    "shot_number": s["shot_number"], "duration": s["duration"], "camera": s["camera"],
                    "composition": s["composition"], "lighting": s["lighting"], "action": s["action"],
                    "dialogue": s["dialogue"], "characters": s["characters"], "status": "pending",
                    "created_at": now(), "updated_at": now()})
        db().update("scripts", script["id"], {"approved": 1})
        db().update("projects", project_id, {"updated_at": now()})
    return {"scenes": len(analysis["scenes"]), "characters_created": created_chars}
