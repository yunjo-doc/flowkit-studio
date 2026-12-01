from __future__ import annotations

import shutil

from fastapi import APIRouter, File, HTTPException, UploadFile

from api.common import get_or_404, patch_dict
from config import paths
from core import orchestrator
from engines import consistency_engine as ce
from schemas.models import CharacterIn, CharacterPatch, GenerateIn
from storage import file_manager as fm
from storage.database import db, new_id, now

router = APIRouter(tags=["characters"])


def _with_assets(c: dict) -> dict:
    c["assets"] = db().all("SELECT * FROM character_assets WHERE character_id=? ORDER BY created_at DESC", (c["id"],))
    return c


@router.get("/projects/{project_id}/characters")
def list_characters(project_id: str):
    return [_with_assets(c) for c in db().all("SELECT * FROM characters WHERE project_id=? ORDER BY code", (project_id,))]


@router.post("/projects/{project_id}/characters")
def create_character(project_id: str, body: CharacterIn):
    get_or_404("projects", project_id, "프로젝트")
    codes = [r["code"] for r in db().all("SELECT code FROM characters WHERE project_id=?", (project_id,))]
    n = max([int(c.split("_")[-1]) for c in codes if c.split("_")[-1].isdigit()] or [0]) + 1
    row = {"id": new_id("ch_"), "project_id": project_id, "code": f"CHAR_{n:03d}",
           **body.model_dump(exclude={"fixed_prompt"}), "created_at": now(), "updated_at": now()}
    row["fixed_prompt"] = body.fixed_prompt or ce.fixed_prompt(row)
    db().insert("characters", row)
    return _with_assets(get_or_404("characters", row["id"]))


@router.patch("/characters/{char_id}")
def update_character(char_id: str, body: CharacterPatch, regenerate_prompt: bool = False):
    c = get_or_404("characters", char_id, "캐릭터")
    data = patch_dict(body)
    merged = {**c, **data}
    if regenerate_prompt or ("fixed_prompt" not in data and any(
            k in data for k in ("name", "age", "gender", "face", "hair", "outfit", "body", "extra"))):
        data["fixed_prompt"] = ce.fixed_prompt(merged)
    db().update("characters", char_id, {**data, "updated_at": now()})
    return _with_assets(get_or_404("characters", char_id))


@router.delete("/characters/{char_id}")
def delete_character(char_id: str):
    db().execute("DELETE FROM characters WHERE id=?", (char_id,))
    return {"ok": True}


def attach_reference(char_id: str, rel_path: str) -> None:
    c = get_or_404("characters", char_id, "캐릭터")
    p = paths().abs(rel_path)
    db().insert("character_assets", {"id": new_id("ca_"), "character_id": char_id, "path": rel_path,
                                     "kind": "reference", "size": p.stat().st_size if p and p.exists() else None,
                                     "sha256": fm.sha256_of(p) if p and p.exists() else None, "created_at": now()})
    if not c["reference_path"]:
        db().update("characters", char_id, {"reference_path": rel_path, "updated_at": now()})


@router.post("/characters/{char_id}/references")
async def upload_reference(char_id: str, file: UploadFile = File(...)):
    c = get_or_404("characters", char_id, "캐릭터")
    p = get_or_404("projects", c["project_id"])
    ext = "." + (file.filename or "ref.png").rsplit(".", 1)[-1].lower()
    if ext not in fm.IMAGE_EXT:
        raise HTTPException(400, "PNG/JPG/WEBP 이미지만 등록할 수 있습니다")
    folder = fm.project_dir(p) / "characters" / "references"
    folder.mkdir(parents=True, exist_ok=True)
    dest, _ = fm.next_version_path(folder, c["code"], ext)
    with open(dest, "wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        fm.validate_media(dest, "image")
    except fm.FileValidationError as e:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, str(e)) from e
    attach_reference(char_id, paths().rel(dest))
    return _with_assets(get_or_404("characters", char_id))


@router.post("/characters/{char_id}/references/select")
def select_reference(char_id: str, asset_id: str):
    a = get_or_404("character_assets", asset_id, "참조 이미지")
    db().update("characters", char_id, {"reference_path": a["path"], "updated_at": now()})
    return _with_assets(get_or_404("characters", char_id))


@router.post("/characters/{char_id}/generate-reference")
def generate_reference(char_id: str, body: GenerateIn):
    """고정 프롬프트로 캐릭터 기준 이미지를 생성한다 (전신·정면, 단색 배경)."""
    c = get_or_404("characters", char_id, "캐릭터")
    prompt = (c["fixed_prompt"] or ce.fixed_prompt(c)) + \
        "\nCharacter reference sheet: full body, front view, neutral pose, plain light grey background, even studio lighting."
    try:
        r = orchestrator.enqueue("image", c["project_id"], prompt,
                                 {"ratio": body.ratio or "3:4", "character_id": char_id, "file_stem": c["code"],
                                  **({"model": body.model} if body.model else {})},
                                 provider_id=body.provider_id)
    except orchestrator.PipelineError as e:
        raise HTTPException(e.code, str(e)) from e
    return r
