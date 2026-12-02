"""YouTube 계정 연결·업로드 API."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api.common import get_or_404
from core import youtube
from core.orchestrator import PipelineError
from storage.database import db

router = APIRouter(tags=["youtube"])


class ClientIn(BaseModel):
    client_id: str
    client_secret: str


class UploadIn(BaseModel):
    path: str
    meta: dict = Field(default_factory=dict)
    force: bool = False


@router.get("/youtube/status")
def status():
    return youtube.status()


@router.put("/youtube/client")
def set_client(body: ClientIn):
    try:
        youtube.set_client(body.client_id, body.client_secret)
    except RuntimeError as e:   # keyring 사용 불가
        raise HTTPException(400, str(e)) from e
    return youtube.status()


@router.post("/youtube/connect")
def connect():
    return youtube.start_auth()


@router.post("/youtube/refresh-channel")
def refresh_channel():
    youtube.fetch_channel()
    return youtube.status()


@router.post("/youtube/disconnect")
def disconnect():
    youtube.disconnect()
    return youtube.status()


OPEN_HOSTS = {"youtu.be", "www.youtube.com", "studio.youtube.com", "accounts.google.com", "console.cloud.google.com",
              "myaccount.google.com"}


@router.post("/youtube/open")
def open_url(url: str):
    """앱 웹뷰 대신 기본 브라우저로 YouTube/Google 페이지를 연다 (허용된 주소만)."""
    import urllib.parse
    import webbrowser
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in OPEN_HOSTS:
        raise HTTPException(400, "열 수 없는 주소입니다")
    webbrowser.open(url)
    return {"ok": True}


@router.get("/projects/{project_id}/youtube")
def project_uploads(project_id: str):
    p = get_or_404("projects", project_id, "프로젝트")
    last = db().get_setting(f"youtube_meta:{project_id}") or {}
    defaults = {"title": p["name"], "description": p.get("description") or "", "tags": [], "privacy": "private",
                "category_id": "22", "made_for_kids": False, "synthetic_media": True, "notify_subscribers": True,
                "publish_at": None}
    return {"uploads": youtube.uploads_for(project_id), "defaults": {**defaults, **last}}


@router.post("/projects/{project_id}/youtube-upload")
def upload(project_id: str, body: UploadIn):
    get_or_404("projects", project_id, "프로젝트")
    try:
        return youtube.enqueue_upload(project_id, body.path, body.meta, force=body.force)
    except PipelineError as e:
        raise HTTPException(e.code, str(e)) from e
