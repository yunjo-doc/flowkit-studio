"""YouTube 채널 연결·업로드 API."""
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


class ClientJsonIn(BaseModel):
    json_text: str


class UploadIn(BaseModel):
    path: str
    meta: dict = Field(default_factory=dict)
    force: bool = False


class AutoIn(BaseModel):
    enabled: bool
    meta: dict = Field(default_factory=dict)


def _keyring_guard(fn):
    try:
        fn()
    except RuntimeError as e:   # keyring 사용 불가
        raise HTTPException(400, str(e)) from e
    return youtube.status()


@router.get("/youtube/status")
def status():
    return youtube.status()


@router.put("/youtube/client")
def set_client(body: ClientIn):
    return _keyring_guard(lambda: youtube.set_client(body.client_id, body.client_secret))


@router.put("/youtube/client-json")
def set_client_json(body: ClientJsonIn):
    return _keyring_guard(lambda: youtube.set_client_json(body.json_text))


@router.post("/youtube/connect")
def connect():
    return youtube.start_auth()


@router.post("/youtube/channels/{channel_id}/default")
def set_default(channel_id: str):
    youtube.set_default_channel(channel_id)
    return youtube.status()


@router.post("/youtube/channels/{channel_id}/refresh")
def refresh_channel(channel_id: str):
    youtube.refresh_channel(channel_id)
    return youtube.status()


@router.delete("/youtube/channels/{channel_id}")
def disconnect(channel_id: str):
    youtube.disconnect(channel_id)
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
                "publish_at": None, "channel_id": None}
    auto = db().get_setting(f"youtube_auto:{project_id}") or {"enabled": False}
    return {"uploads": youtube.uploads_for(project_id), "defaults": {**defaults, **last, **(auto.get("meta") or {})},
            "auto": bool(auto.get("enabled"))}


@router.put("/projects/{project_id}/youtube-auto")
def set_auto(project_id: str, body: AutoIn):
    """프로젝트별 '출력 후 자동 업로드' 설정 저장 (다음 출력부터 적용)."""
    get_or_404("projects", project_id, "프로젝트")
    if body.enabled:
        youtube.resolve_channel(body.meta.get("channel_id"))
    db().set_setting(f"youtube_auto:{project_id}", {"enabled": body.enabled, "meta": body.meta})
    return project_uploads(project_id)


@router.post("/projects/{project_id}/youtube-upload")
def upload(project_id: str, body: UploadIn):
    get_or_404("projects", project_id, "프로젝트")
    try:
        return youtube.enqueue_upload(project_id, body.path, body.meta, force=body.force)
    except PipelineError as e:
        raise HTTPException(e.code, str(e)) from e
