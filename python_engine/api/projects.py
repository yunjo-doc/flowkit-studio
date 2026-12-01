from __future__ import annotations

import shutil

from fastapi import APIRouter

from api.common import get_or_404, patch_dict
from config import paths
from schemas.models import ProjectIn, ProjectPatch
from storage import file_manager as fm
from storage.database import db, new_id, now

router = APIRouter(prefix="/projects", tags=["projects"])


def project_summary(p: dict) -> dict:
    pid = p["id"]
    p["counts"] = {
        "scenes": db().scalar("SELECT COUNT(*) FROM scenes WHERE project_id=?", (pid,)),
        "shots": db().scalar("SELECT COUNT(*) FROM shots WHERE project_id=?", (pid,)),
        "images": db().scalar("SELECT COUNT(*) FROM shots WHERE project_id=? AND image_path IS NOT NULL", (pid,)),
        "images_approved": db().scalar("SELECT COUNT(*) FROM shots WHERE project_id=? AND image_approved=1", (pid,)),
        "videos": db().scalar("SELECT COUNT(*) FROM shots WHERE project_id=? AND video_path IS NOT NULL", (pid,)),
        "videos_approved": db().scalar("SELECT COUNT(*) FROM shots WHERE project_id=? AND video_approved=1", (pid,)),
        "characters": db().scalar("SELECT COUNT(*) FROM characters WHERE project_id=?", (pid,)),
        "exports": db().scalar("SELECT COUNT(*) FROM media_assets WHERE project_id=? AND kind='export'", (pid,)),
    }
    p["path"] = str(fm.project_dir(p))
    return p


@router.get("")
def list_projects(include_archived: bool = False):
    sql = "SELECT * FROM projects" + ("" if include_archived else " WHERE status='active'") + " ORDER BY updated_at DESC"
    return [project_summary(p) for p in db().all(sql)]


@router.post("")
def create_project(body: ProjectIn):
    folder = fm.next_project_folder()
    fm.create_project_tree(folder)
    p = {"id": new_id("p_"), "name": body.name, "description": body.description, "folder": folder,
         "aspect_ratio": body.aspect_ratio, "status": "active", "created_at": now(), "updated_at": now()}
    db().insert("projects", p)
    fm.write_project_json(p)
    return project_summary(get_or_404("projects", p["id"]))


@router.get("/{project_id}")
def get_project(project_id: str):
    return project_summary(get_or_404("projects", project_id, "프로젝트"))


@router.patch("/{project_id}")
def update_project(project_id: str, body: ProjectPatch):
    get_or_404("projects", project_id, "프로젝트")
    db().update("projects", project_id, {**patch_dict(body), "updated_at": now()})
    p = get_or_404("projects", project_id)
    fm.write_project_json(p)
    return project_summary(p)


@router.delete("/{project_id}")
def delete_project(project_id: str, delete_files: bool = False):
    p = get_or_404("projects", project_id, "프로젝트")
    db().execute("DELETE FROM projects WHERE id=?", (project_id,))
    if delete_files:
        shutil.rmtree(fm.project_dir(p), ignore_errors=True)
    return {"ok": True}


@router.post("/{project_id}/duplicate")
def duplicate_project(project_id: str):
    """프로젝트 복제: 대본·캐릭터·장면·컷 데이터를 복사한다 (생성 결과 파일은 복사하지 않음)."""
    src = get_or_404("projects", project_id, "프로젝트")
    folder = fm.next_project_folder()
    fm.create_project_tree(folder)
    new_pid = new_id("p_")
    p = {"id": new_pid, "name": src["name"] + " (복제)", "description": src["description"], "folder": folder,
         "aspect_ratio": src["aspect_ratio"], "status": "active", "created_at": now(), "updated_at": now()}
    with db().transaction():
        db().insert("projects", p)
        for s in db().all("SELECT * FROM scripts WHERE project_id=?", (project_id,)):
            s.update(id=new_id("sc_"), project_id=new_pid)
            db().insert("scripts", s)
        for c in db().all("SELECT * FROM characters WHERE project_id=?", (project_id,)):
            c.update(id=new_id("ch_"), project_id=new_pid, reference_path=None, approved=0)
            db().insert("characters", c)
        for sc in db().all("SELECT * FROM scenes WHERE project_id=?", (project_id,)):
            old_scene = sc["id"]
            sc.update(id=new_id("s_"), project_id=new_pid, status="draft")
            db().insert("scenes", sc)
            for sh in db().all("SELECT * FROM shots WHERE scene_id=?", (old_scene,)):
                sh.update(id=new_id("sh_"), scene_id=sc["id"], project_id=new_pid, image_path=None, video_path=None,
                          image_approved=0, video_approved=0, reference_image=None, status="pending")
                db().insert("shots", sh)
    fm.write_project_json(p)
    return project_summary(get_or_404("projects", new_pid))


@router.post("/{project_id}/open-folder")
def open_folder(project_id: str, sub: str = ""):
    import os
    p = get_or_404("projects", project_id, "프로젝트")
    target = fm.project_dir(p) / sub if sub else fm.project_dir(p)
    target = target if target.exists() else fm.project_dir(p)
    if hasattr(os, "startfile"):
        os.startfile(str(target))  # noqa: S606 - 로컬 탐색기 열기
    return {"ok": True, "path": str(target)}


dash = APIRouter(tags=["dashboard"])


@dash.get("/dashboard")
def dashboard():
    recent = [project_summary(p) for p in db().all(
        "SELECT * FROM projects WHERE status='active' ORDER BY updated_at DESC LIMIT 6")]
    counts = {r["status"]: r["n"] for r in db().all("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")}
    recent_tasks = db().all("SELECT t.*, g.prompt, g.provider_kind FROM tasks t LEFT JOIN generations g "
                            "ON g.id=t.generation_id ORDER BY t.updated_at DESC LIMIT 8")
    return {"recent_projects": recent, "task_counts": counts, "recent_tasks": recent_tasks,
            "storage": fm.disk_usage(), "data_root": str(paths().root)}
