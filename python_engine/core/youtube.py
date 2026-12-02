"""YouTube 업로드 — YouTube Data API v3.

- 인증: OAuth 2.0 데스크톱 앱 흐름 (루프백 리디렉션 + PKCE). 사용자가 Google Cloud 에서 만든
  "데스크톱 앱" OAuth 클라이언트 ID/보안 비밀을 등록한다. 클라이언트 정보와 갱신 토큰은
  Windows 자격 증명 관리자(keyring)에만 저장한다.
- 업로드: resumable upload. 업로드 세션 주소를 generations.options 에 저장해 두므로
  네트워크 오류·앱 재시작 후에도 이어서 올린다.
- 작업 대기열의 로컬 작업(kind="youtube_upload")으로 실행된다.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import logging
import secrets as pysecrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from config import paths
from providers.base import ProviderError
from storage import secrets
from storage.database import db, now

log = logging.getLogger("flowkit.youtube")

# 테스트에서 가짜 서버로 바꿀 수 있도록 모듈 변수로 둔다
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API_BASE = "https://www.googleapis.com/youtube/v3"
UPLOAD_BASE = "https://www.googleapis.com/upload/youtube/v3"
OPEN_BROWSER = True

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
REF_CLIENT_ID = "youtube:client_id"
REF_CLIENT_SECRET = "youtube:client_secret"
REF_REFRESH = "youtube:refresh_token"
CHUNK = 8 * 1024 * 1024          # 256KB 배수
AUTH_TIMEOUT = 300

PRIVACY = ("private", "unlisted", "public")
CATEGORIES = {"1": "영화/애니메이션", "2": "자동차", "10": "음악", "15": "동물", "17": "스포츠", "19": "여행/이벤트",
              "20": "게임", "22": "인물/블로그", "23": "코미디", "24": "엔터테인먼트", "25": "뉴스/정치",
              "26": "노하우/스타일", "27": "교육", "28": "과학기술"}

_lock = threading.Lock()
_token: dict = {"access": None, "expires": 0.0}
_auth: dict = {"status": "idle", "error": None, "url": None}


# ---------------------------------------------------------------- HTTP
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """resumable upload 의 308(Resume Incomplete)을 리디렉션으로 처리하지 않도록 한다."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _http(method: str, url: str, *, data: bytes | None = None, headers: dict | None = None,
          timeout: float = 60) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read() or b""
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise ProviderError(f"YouTube 연결 실패: {getattr(e, 'reason', e)}", "network") from e


def _err_message(body: bytes) -> tuple[str, str]:
    """(메시지, reason) — Google API 오류 형식에서 추출."""
    try:
        j = json.loads(body.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return body.decode("utf-8", "replace")[:300], ""
    if isinstance(j.get("error"), dict):
        e = j["error"]
        reason = (e.get("errors") or [{}])[0].get("reason", "") or e.get("status", "")
        return e.get("message", "") or reason, reason
    return str(j.get("error_description") or j.get("error") or j)[:300], str(j.get("error", ""))


def _raise_for(status: int, body: bytes, what: str) -> None:
    msg, reason = _err_message(body)
    text = f"{what} 실패 (HTTP {status}): {msg}"
    if status == 401:
        raise ProviderError(text + " — YouTube 계정을 다시 연결하세요", "auth")
    if status == 403:
        if reason in ("quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"):
            raise ProviderError(text + " — 오늘 사용 가능한 YouTube API 할당량/업로드 한도를 넘었습니다", "quota")
        raise ProviderError(text, "auth")
    if status == 429:
        raise ProviderError(text, "quota")
    if status >= 500:
        raise ProviderError(text, "service")
    raise ProviderError(text, "invalid")


# ---------------------------------------------------------------- 설정·인증
def client() -> tuple[str | None, str | None]:
    return secrets.get_secret(REF_CLIENT_ID), secrets.get_secret(REF_CLIENT_SECRET)


def set_client(client_id: str, client_secret: str) -> None:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise ProviderError("클라이언트 ID 형식이 아닙니다 (…apps.googleusercontent.com)", "invalid")
    if not client_secret:
        raise ProviderError("클라이언트 보안 비밀을 입력하세요", "invalid")
    old_id, _ = client()
    secrets.set_secret(REF_CLIENT_ID, client_id)
    secrets.set_secret(REF_CLIENT_SECRET, client_secret)
    if old_id and old_id != client_id:   # 다른 클라이언트로 바꾸면 기존 연결은 쓸 수 없다
        disconnect(revoke=False)


def status() -> dict:
    cid, csec = client()
    connected = bool(secrets.get_secret(REF_REFRESH))
    return {"client_configured": bool(cid and csec), "client_id": secrets.mask(cid), "connected": connected,
            "channel": db().get_setting("youtube_channel") if connected else None,
            "auth": dict(_auth), "secure_store": secrets.available(),
            "categories": CATEGORIES, "privacy": list(PRIVACY)}


def _pkce() -> tuple[str, str]:
    verifier = pysecrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


_DONE_PAGE = ("<!doctype html><meta charset='utf-8'><title>FlowKit Studio</title>"
              "<body style='font-family:sans-serif;padding:40px'><h2>{title}</h2><p>{msg}</p>"
              "<p>이 창을 닫고 FlowKit Studio 로 돌아가세요.</p></body>")


def start_auth() -> dict:
    """브라우저에서 Google 로그인·동의를 받고, 루프백 서버로 인증 코드를 받아 토큰을 저장한다."""
    cid, csec = client()
    if not (cid and csec):
        raise ProviderError("먼저 OAuth 클라이언트 ID와 보안 비밀을 저장하세요", "auth")
    with _lock:
        if _auth["status"] == "waiting":
            return dict(_auth)
    state = pysecrets.token_urlsafe(24)
    verifier, challenge = _pkce()
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if not q.get("state") and not q.get("error"):     # favicon 등
                self.send_response(404)
                self.end_headers()
                return
            if q.get("state", [""])[0] != state:
                result["error"] = "state 값이 일치하지 않습니다"
            elif q.get("error"):
                result["error"] = "사용자가 거부했거나 오류가 발생했습니다: " + q["error"][0]
            else:
                result["code"] = q.get("code", [""])[0]
            ok = "code" in result
            page = _DONE_PAGE.format(title="YouTube 연결 완료" if ok else "YouTube 연결 실패",
                                     msg="계정 연결이 끝났습니다." if ok else result.get("error", ""))
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # 요청 URL(인증 코드)을 로그에 남기지 않는다
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 1
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES),
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
    })
    with _lock:
        _auth.update(status="waiting", error=None, url=url)

    def worker():
        deadline = time.time() + AUTH_TIMEOUT
        try:
            while not result and time.time() < deadline:
                server.handle_request()
        finally:
            server.server_close()
        try:
            if "code" not in result:
                raise ProviderError(result.get("error") or "시간 안에 로그인이 끝나지 않았습니다 (5분)", "auth")
            _exchange(result["code"], verifier, redirect)
            ch = fetch_channel()
            with _lock:
                _auth.update(status="connected", error=None, url=None)
            log.info("YouTube 계정 연결: %s", (ch or {}).get("title"))
        except Exception as e:  # noqa: BLE001
            with _lock:
                _auth.update(status="error", error=str(e), url=None)
            log.warning("YouTube 연결 실패: %s", e)

    threading.Thread(target=worker, daemon=True, name="youtube-oauth").start()
    if OPEN_BROWSER:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    return dict(_auth)


def _token_request(fields: dict) -> dict:
    st, _, body = _http("POST", TOKEN_URL, data=urllib.parse.urlencode(fields).encode(),
                        headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    if st != 200:
        msg, reason = _err_message(body)
        if reason == "invalid_grant":
            secrets.delete_secret(REF_REFRESH)
            raise ProviderError("YouTube 연결이 만료되었거나 취소되었습니다. 환경 설정에서 다시 연결하세요", "auth")
        if st >= 500:
            raise ProviderError(f"Google 토큰 발급 실패 (HTTP {st}): {msg}", "service")
        raise ProviderError(f"Google 토큰 발급 실패 (HTTP {st}): {msg}", "auth")
    return json.loads(body)


def _exchange(code: str, verifier: str, redirect: str) -> None:
    cid, csec = client()
    tok = _token_request({"code": code, "client_id": cid, "client_secret": csec, "redirect_uri": redirect,
                          "grant_type": "authorization_code", "code_verifier": verifier})
    if not tok.get("refresh_token"):
        raise ProviderError("갱신 토큰을 받지 못했습니다. Google 계정의 '타사 앱 액세스'에서 이 앱을 삭제한 뒤 다시 연결하세요",
                            "auth")
    secrets.set_secret(REF_REFRESH, tok["refresh_token"])
    with _lock:
        _token.update(access=tok.get("access_token"), expires=time.time() + int(tok.get("expires_in", 3600)) - 60)


def access_token(force: bool = False) -> str:
    with _lock:
        if not force and _token["access"] and time.time() < _token["expires"]:
            return _token["access"]
    refresh = secrets.get_secret(REF_REFRESH)
    if not refresh:
        raise ProviderError("YouTube 계정이 연결되어 있지 않습니다. 환경 설정 → YouTube 에서 연결하세요", "auth")
    cid, csec = client()
    if not (cid and csec):
        raise ProviderError("YouTube OAuth 클라이언트 정보가 없습니다", "auth")
    tok = _token_request({"client_id": cid, "client_secret": csec, "refresh_token": refresh,
                          "grant_type": "refresh_token"})
    with _lock:
        _token.update(access=tok["access_token"], expires=time.time() + int(tok.get("expires_in", 3600)) - 60)
        return _token["access"]


def _api(method: str, url: str, *, data: bytes | None = None, headers: dict | None = None,
         timeout: float = 60, what: str = "YouTube 요청") -> tuple[int, dict, bytes]:
    """인증 헤더를 붙여 호출하고, 401 이면 토큰을 한 번 갱신해 다시 시도한다."""
    for attempt in (0, 1):
        h = {"Authorization": f"Bearer {access_token(force=attempt == 1)}", **(headers or {})}
        st, hdr, body = _http(method, url, data=data, headers=h, timeout=timeout)
        if st != 401:
            return st, hdr, body
    _raise_for(st, body, what)
    return st, hdr, body  # pragma: no cover


def fetch_channel() -> dict | None:
    st, _, body = _api("GET", f"{API_BASE}/channels?part=snippet&mine=true", what="채널 조회")
    if st != 200:
        _raise_for(st, body, "채널 조회")
    items = json.loads(body).get("items") or []
    ch = None
    if items:
        sn = items[0].get("snippet", {})
        ch = {"id": items[0]["id"], "title": sn.get("title", ""),
              "thumbnail": ((sn.get("thumbnails") or {}).get("default") or {}).get("url")}
    db().set_setting("youtube_channel", ch)
    if not ch:
        raise ProviderError("이 Google 계정에는 YouTube 채널이 없습니다. YouTube 에서 채널을 먼저 만드세요", "invalid")
    return ch


def disconnect(revoke: bool = True) -> None:
    refresh = secrets.get_secret(REF_REFRESH)
    if refresh and revoke:
        try:
            _http("POST", REVOKE_URL, data=urllib.parse.urlencode({"token": refresh}).encode(),
                  headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=15)
        except ProviderError:
            pass
    secrets.delete_secret(REF_REFRESH)
    db().set_setting("youtube_channel", None)
    with _lock:
        _token.update(access=None, expires=0.0)
        _auth.update(status="idle", error=None, url=None)


# ---------------------------------------------------------------- 업로드
def normalize_meta(meta: dict, project: dict) -> dict:
    title = (meta.get("title") or project["name"]).strip().replace("<", "").replace(">", "")
    if not title:
        raise ProviderError("제목을 입력하세요", "invalid")
    if len(title) > 100:
        raise ProviderError(f"제목은 100자 이하여야 합니다 (현재 {len(title)}자)", "invalid")
    desc = (meta.get("description") or "").replace("<", "").replace(">", "")
    if len(desc.encode("utf-8")) > 5000:
        raise ProviderError("설명은 5000바이트 이하여야 합니다", "invalid")
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    tags = [t.strip().lstrip("#") for t in tags if t and t.strip().lstrip("#")]
    if sum(len(t) + 2 for t in tags) > 500:
        raise ProviderError("태그는 모두 합쳐 500자 이하여야 합니다", "invalid")
    privacy = meta.get("privacy") or "private"
    if privacy not in PRIVACY:
        raise ProviderError("공개 범위는 private/unlisted/public 중 하나입니다", "invalid")
    publish_at = (meta.get("publish_at") or "").strip() or None
    if publish_at:
        privacy = "private"   # 예약 공개는 비공개 상태로 올려야 한다
    category = str(meta.get("category_id") or "22")
    if category not in CATEGORIES:
        raise ProviderError("지원하지 않는 카테고리입니다", "invalid")
    return {"title": title, "description": desc, "tags": tags, "privacy": privacy, "publish_at": publish_at,
            "category_id": category, "made_for_kids": bool(meta.get("made_for_kids", False)),
            "synthetic_media": bool(meta.get("synthetic_media", True)),
            "notify_subscribers": bool(meta.get("notify_subscribers", True)),
            "thumbnail": meta.get("thumbnail") or None}


def _video_resource(m: dict) -> dict:
    status = {"privacyStatus": m["privacy"], "selfDeclaredMadeForKids": m["made_for_kids"],
              "containsSyntheticMedia": m["synthetic_media"]}
    if m.get("publish_at"):
        status["publishAt"] = m["publish_at"]
    snippet = {"title": m["title"], "description": m["description"], "categoryId": m["category_id"]}
    if m["tags"]:
        snippet["tags"] = m["tags"]
    return {"snippet": snippet, "status": status}


def _save_opts(gen_id: str, opts: dict) -> None:
    db().update("generations", gen_id, {"options": opts})


def _new_session(m: dict, size: int) -> str:
    url = (f"{UPLOAD_BASE}/videos?uploadType=resumable&part=snippet,status"
           f"&notifySubscribers={'true' if m['notify_subscribers'] else 'false'}")
    st, hdr, body = _api("POST", url, data=json.dumps(_video_resource(m)).encode("utf-8"),
                         headers={"Content-Type": "application/json; charset=UTF-8",
                                  "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
                         what="업로드 시작")
    if st not in (200, 201) or not hdr.get("location"):
        _raise_for(st, body, "업로드 시작")
    return hdr["location"]


def _query_offset(session: str, size: int) -> tuple[int | None, dict | None]:
    """업로드 세션 상태 조회. (다음 오프셋, 완료 시 영상 리소스). 세션이 만료되면 (None, None)."""
    st, hdr, body = _api("PUT", session, data=b"", headers={"Content-Range": f"bytes */{size}",
                                                            "Content-Length": "0"}, what="업로드 상태 조회")
    if st in (200, 201):
        return size, json.loads(body)
    if st == 308:
        rng = hdr.get("range")
        return (int(rng.rsplit("-", 1)[1]) + 1 if rng else 0), None
    if st in (404, 410):
        return None, None
    _raise_for(st, body, "업로드 상태 조회")
    return None, None  # pragma: no cover


def _cancelled(task_id: str) -> bool:
    return db().scalar("SELECT status FROM tasks WHERE id=?", (task_id,)) == "cancelled"


def _upload_file(task: dict, gen: dict, opts: dict, m: dict, src: Path, progress) -> dict | None:
    size = src.stat().st_size
    session, offset, video = opts.get("upload_url"), 0, None
    if session:
        offset, video = _query_offset(session, size)
        if offset is None:
            db().log(task["id"], "이전 업로드 세션이 만료되어 처음부터 다시 올립니다", "warn")
            session, offset = None, 0
        elif video is None:
            db().log(task["id"], f"이전 업로드를 이어서 진행합니다 ({offset / max(size, 1):.0%})")
    if not session:
        session = _new_session(m, size)
        opts["upload_url"] = session
        _save_opts(gen["id"], opts)
        db().log(task["id"], f"업로드 세션 생성 ({size / 1024 / 1024:.1f} MB)")

    errors = 0
    with open(src, "rb") as f:
        while video is None:
            if _cancelled(task["id"]):
                return None
            f.seek(offset)
            chunk = f.read(CHUNK)
            end = offset + len(chunk) - 1
            try:
                st, hdr, body = _api("PUT", session, data=chunk, timeout=300, what="영상 업로드",
                                     headers={"Content-Type": "video/mp4", "Content-Length": str(len(chunk)),
                                              "Content-Range": f"bytes {offset}-{end}/{size}"})
            except ProviderError as e:
                if e.kind != "network":
                    raise
                st, hdr, body = 0, {}, str(e).encode()
            if st in (200, 201):
                video = json.loads(body)
                break
            if st == 308:
                rng = hdr.get("range")
                offset = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
                errors = 0
                progress(0.02 + 0.9 * offset / max(size, 1))
                continue
            if st in (404, 410):
                opts.pop("upload_url", None)
                _save_opts(gen["id"], opts)
                raise ProviderError("업로드 세션이 만료되었습니다. 재시도하면 처음부터 다시 올립니다", "service")
            if st and st < 500 and st != 429:
                _raise_for(st, body, "영상 업로드")
            # 일시 오류(네트워크·5xx·429) → 잠시 후 서버가 받은 위치를 확인하고 이어서 올린다
            errors += 1
            if errors > 6:
                raise ProviderError(f"업로드가 계속 실패합니다: {body.decode('utf-8', 'replace')[:200]}", "network")
            wait = min(2 ** errors, 60)
            db().log(task["id"], f"업로드 일시 오류 (HTTP {st or '연결'}), {wait}초 후 이어서 진행", "warn")
            time.sleep(wait)
            q_off, video = _query_offset(session, size)
            if q_off is None:
                opts.pop("upload_url", None)
                _save_opts(gen["id"], opts)
                raise ProviderError("업로드 세션이 만료되었습니다. 재시도하면 처음부터 다시 올립니다", "service")
            offset = q_off
    return video


def _set_thumbnail(task_id: str, video_id: str, rel: str) -> None:
    p = paths().abs(rel)
    if not p or not p.is_file():
        db().log(task_id, f"썸네일 파일이 없어 건너뜁니다: {rel}", "warn")
        return
    if p.stat().st_size > 2 * 1024 * 1024:
        db().log(task_id, "썸네일이 2MB를 넘어 건너뜁니다 (YouTube 제한)", "warn")
        return
    ctype = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    st, _, body = _api("POST", f"{UPLOAD_BASE}/thumbnails/set?videoId={urllib.parse.quote(video_id)}",
                       data=p.read_bytes(), headers={"Content-Type": ctype}, what="썸네일 설정")
    if st == 200:
        db().log(task_id, "썸네일을 설정했습니다")
    else:
        msg, _ = _err_message(body)
        db().log(task_id, f"썸네일 설정 실패 (HTTP {st}): {msg} — 맞춤 썸네일은 채널 전화번호 인증이 필요할 수 있습니다",
                 "warn")


def run_upload(task: dict, gen: dict, progress) -> None:
    """작업 대기열 로컬 처리기 (kind="youtube_upload")."""
    opts = dict(gen.get("options") or {})
    project = db().one("SELECT * FROM projects WHERE id=?", (gen["project_id"],))
    src = paths().abs(opts.get("path"))
    if not src or not src.is_file():
        raise ProviderError(f"업로드할 영상 파일이 없습니다: {opts.get('path')}", "invalid")
    m = normalize_meta(opts.get("meta") or {}, project)
    progress(0.01)
    video = _upload_file(task, gen, opts, m, src, progress)
    if video is None:   # 취소
        return
    vid = video.get("id")
    if not vid:
        raise ProviderError(f"업로드 응답에 영상 ID가 없습니다: {str(video)[:200]}", "service")
    url = f"https://youtu.be/{vid}"
    opts.pop("upload_url", None)
    opts["video_id"], opts["video_url"] = vid, url
    _save_opts(gen["id"], opts)
    db().update("generations", gen["id"], {"result_paths": [url]})
    db().log(task["id"], f"업로드 완료: {url}")
    got = (video.get("status") or {}).get("privacyStatus")
    if got and got != m["privacy"]:
        db().log(task["id"], f"요청한 공개 범위({m['privacy']})와 달리 '{got}'(으)로 올라갔습니다. "
                 "Google 의 검증(감사)을 받지 않은 API 프로젝트로 올린 영상은 비공개로 잠깁니다", "warn")
    if m.get("thumbnail"):
        progress(0.95)
        try:
            _set_thumbnail(task["id"], vid, m["thumbnail"])
        except ProviderError as e:
            db().log(task["id"], f"썸네일 설정 실패: {e}", "warn")
    progress(1.0)


# ---------------------------------------------------------------- 대기열 등록
def uploads_for(project_id: str) -> list[dict]:
    rows = db().all("SELECT t.id AS task_id, t.status, t.progress, t.error, t.created_at, t.updated_at, "
                    "g.options_json AS options FROM tasks t JOIN generations g ON g.id=t.generation_id "
                    "WHERE t.project_id=? AND t.kind='youtube_upload' ORDER BY t.created_at DESC", (project_id,))
    out = []
    for r in rows:
        o = json.loads(r.pop("options") or "{}")
        out.append({**r, "path": o.get("path"), "title": (o.get("meta") or {}).get("title"),
                    "privacy": (o.get("meta") or {}).get("privacy"), "video_url": o.get("video_url")})
    return out


def enqueue_upload(project_id: str, path: str, meta: dict, *, force: bool = False, auto: bool = False) -> dict:
    from core import orchestrator  # 순환 import 방지

    project = db().one("SELECT * FROM projects WHERE id=?", (project_id,))
    if not project:
        raise ProviderError("프로젝트를 찾을 수 없습니다", "invalid")
    src = paths().abs(path)
    if not src or not src.is_file():
        raise ProviderError(f"영상 파일이 없습니다: {path}", "invalid")
    if not secrets.get_secret(REF_REFRESH):
        raise ProviderError("YouTube 계정이 연결되어 있지 않습니다. 환경 설정 → YouTube 에서 연결하세요", "auth")
    m = normalize_meta(meta, project)
    rel = paths().rel(src)
    active = [u for u in uploads_for(project_id) if u["path"] == rel and u["status"] in ("queued", "submitted", "processing")]
    if active:
        return {"task": db().one("SELECT * FROM tasks WHERE id=?", (active[0]["task_id"],)), "duplicate": True}
    if not force:
        done = [u for u in uploads_for(project_id) if u["path"] == rel and u["status"] == "completed"]
        if done:
            raise orchestrator.PipelineError(f"이미 업로드한 영상입니다: {done[0]['video_url']}", 409)
    db().set_setting(f"youtube_meta:{project_id}", {k: v for k, v in m.items() if k != "thumbnail"})
    return orchestrator.enqueue("youtube_upload", project_id, f"YouTube: {m['title']}",
                                {"path": rel, "meta": m, "auto": auto, "_requested": now()}, max_attempts=3)


def auto_upload_after_export(project_id: str, final: Path, yt: dict, task_id: str) -> None:
    """출력 직후 자동 업로드 (출력 옵션 youtube.enabled)."""
    try:
        r = enqueue_upload(project_id, paths().rel(final), yt.get("meta") or {}, force=True, auto=True)
        db().log(task_id, f"YouTube 자동 업로드를 대기열에 등록했습니다 (작업 {r['task']['id']})")
    except Exception as e:  # noqa: BLE001 — 출력 자체는 성공으로 둔다
        db().log(task_id, f"YouTube 자동 업로드 등록 실패: {e}", "warn")
