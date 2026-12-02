"""YouTube 업로드 오프라인 테스트: 가짜 Google OAuth·YouTube 서버로
OAuth(루프백+PKCE) 연결, resumable upload(308 이어 올리기·일시 오류 복구·재시작 후 재개), 썸네일,
중복 업로드 방지, 할당량 오류 분류를 검증한다. 실제 Google 서버는 호출하지 않는다.

사용법: .venv\\Scripts\\python.exe tests\\youtube_test.py
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from storage import database, secrets  # noqa: E402

STORE: dict[str, str] = {}
secrets.set_secret = lambda ref, v: STORE.__setitem__(ref, v)
secrets.get_secret = lambda ref: STORE.get(ref) if ref else None
secrets.delete_secret = lambda ref: STORE.pop(ref, None)
secrets.available = lambda: True

from core import orchestrator, youtube as yt  # noqa: E402
from providers.base import ProviderError  # noqa: E402

S: dict = {"sessions": {}, "fail_once": True, "auth_codes": {}, "quota": False, "thumb": 0, "meta": None, "used_tokens": []}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, obj=None, headers: dict | None = None) -> None:
        data = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _authed(self) -> bool:
        tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if tok not in ("acc-1", "acc-2"):
            self._send(401, {"error": {"message": "bad token"}})
            return False
        S["used_tokens"].append(tok)
        return True

    def do_GET(self):
        if self.path.startswith("/yt/channels") and self._authed():
            ch = {"acc-1": ("UC123", "테스트 채널"), "acc-2": ("UC456", "두번째 채널")}[S["used_tokens"][-1]]
            self._send(200, {"items": [{"id": ch[0], "snippet": {"title": ch[1]}}]})

    def do_POST(self):
        body = self._body()
        if self.path == "/token":
            f = urllib.parse.parse_qs(body.decode())
            if f["grant_type"][0] == "authorization_code":
                verifier = f["code_verifier"][0]
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                assert S["auth_codes"].get(f["code"][0]) == challenge, "PKCE 불일치"
                assert f["client_secret"][0] == "sec"
                n = {"code-2": "1", "code-3": "2"}[f["code"][0]]
                return self._send(200, {"access_token": f"acc-{n}", "refresh_token": f"ref-{n}", "expires_in": 3600,
                                        "scope": " ".join(yt.SCOPES)})
            n = f["refresh_token"][0].removeprefix("ref-")
            if n == "dead":
                return self._send(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
            return self._send(200, {"access_token": f"acc-{n}", "expires_in": 3600})
        if self.path == "/revoke":
            return self._send(200, {})
        if not self._authed():
            return
        if self.path.startswith("/up/videos"):
            if S["quota"]:
                return self._send(403, {"error": {"message": "quota", "errors": [{"reason": "quotaExceeded"}]}})
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            assert q["uploadType"] == ["resumable"] and q["part"] == ["snippet,status"]
            assert self.headers["X-Upload-Content-Type"] == "video/mp4"
            S["meta"] = json.loads(body)
            sid = f"s{len(S['sessions']) + 1}"
            S["sessions"][sid] = {"size": int(self.headers["X-Upload-Content-Length"]), "data": b""}
            return self._send(200, None, {"Location": f"http://127.0.0.1:{PORT}/session/{sid}"})
        if self.path.startswith("/up/thumbnails/set"):
            assert self.headers["Content-Type"] == "image/png"
            S["thumb"] += 1
            return self._send(200, {"items": []})

    def do_PUT(self):
        body = self._body()
        if not self._authed():
            return
        sid = self.path.rsplit("/", 1)[1]
        sess = S["sessions"].get(sid)
        if not sess:
            return self._send(404, {"error": {"message": "gone"}})
        rng = self.headers["Content-Range"]
        have = len(sess["data"])
        if rng.startswith("bytes */"):
            pass
        else:
            start = int(rng.split(" ")[1].split("-")[0])
            if have >= 262144 and S["fail_once"]:   # 두 번째 조각에서 한 번 503
                S["fail_once"] = False
                return self._send(503, {"error": {"message": "backend error"}})
            assert start == have, f"오프셋 불일치 {start} != {have}"
            sess["data"] += body
            have = len(sess["data"])
        if have >= sess["size"]:
            return self._send(200, {"id": "VID123", "status": {"privacyStatus": "private", "uploadStatus": "uploaded"}})
        return self._send(308, None, {"Range": f"bytes=0-{have - 1}"} if have else {})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{PORT}"
yt.AUTH_URL, yt.TOKEN_URL, yt.REVOKE_URL = base + "/auth", base + "/token", base + "/revoke"
yt.API_BASE, yt.UPLOAD_BASE = base + "/yt", base + "/up"
yt.OPEN_BROWSER = False
yt.CHUNK = 256 * 1024
yt.time.sleep = lambda s: None   # 재시도 대기 생략


def check(cond: bool, msg: str) -> None:
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        sys.exit(1)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="flowkit_yt_"))
    p = config.init_paths(str(tmp))
    database.init_db(p.db_file)
    from api.projects import create_project
    from schemas.models import ProjectIn
    proj = create_project(ProjectIn(name="유튜브 테스트", description="설명입니다"))
    pid = proj["id"] if "id" in proj else proj["project"]["id"]

    # 0) 이전 버전(채널 1개) 연결 자동 이전
    STORE[yt.REF_REFRESH] = "ref-1"
    database.db().set_setting("youtube_channel", {"id": "UC123", "title": "테스트 채널"})
    chs = yt.channels()
    check(len(chs) == 1 and chs[0]["connected"] and STORE.get("youtube:refresh:UC123") == "ref-1"
          and yt.REF_REFRESH not in STORE and yt.default_channel() == "UC123", "이전 버전 연결을 채널별 저장으로 이전")
    yt.disconnect("UC123")
    check(yt.channels() == [] and "youtube:refresh:UC123" not in STORE, "채널 연결 해제")

    # 1) 클라이언트 등록: 직접 입력 / Google JSON 파일
    try:
        yt.set_client("not-a-client", "sec")
        check(False, "잘못된 클라이언트 ID 거부")
    except ProviderError:
        check(True, "잘못된 클라이언트 ID 거부")
    try:
        yt.set_client_json(json.dumps({"web": {"client_id": "x.apps.googleusercontent.com", "client_secret": "s"}}))
        check(False, "웹 애플리케이션 유형 거부")
    except ProviderError as e:
        check("데스크톱 앱" in str(e), "웹 애플리케이션 유형 JSON 거부")
    yt.set_client_json(json.dumps({"installed": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "sec",
                                                 "redirect_uris": ["http://localhost"]}}))
    st = yt.status()
    check(st["client_configured"] and not st["connected"] and STORE[yt.REF_CLIENT_SECRET] == "sec",
          "Google client_secret JSON 으로 등록")

    def wait_auth() -> None:
        for _ in range(100):
            if yt.status()["auth"]["status"] != "waiting":
                break
            threading.Event().wait(0.05)

    def login(code: str) -> None:
        a = yt.start_auth()
        q = urllib.parse.parse_qs(urllib.parse.urlparse(a["url"]).query)
        S["auth_codes"][code] = q["code_challenge"][0]
        with urllib.request.urlopen(f"{q['redirect_uri'][0]}/?state={q['state'][0]}&code={code}") as r:
            r.read()
        wait_auth()

    # 2) OAuth: 브라우저 대신 리디렉션 주소를 직접 호출
    a = yt.start_auth()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(a["url"]).query)
    check(q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
          and "select_account" in q["prompt"][0] and "youtube.upload" in q["scope"][0],
          "인증 URL: PKCE·offline·계정 선택·업로드 범위")
    with urllib.request.urlopen(f"{q['redirect_uri'][0]}/?state=wrong&code=x") as r:
        r.read()
    wait_auth()
    check(yt.status()["auth"]["status"] == "error" and not yt.status()["connected"], "state 불일치 거부")

    login("code-2")
    st = yt.status()
    check(st["connected"] and st["channel"]["title"] == "테스트 채널" and st["default_channel"] == "UC123",
          f"첫 채널 연결 → 기본 채널 ({st['auth']})")
    login("code-3")
    st = yt.status()
    check(len(st["channels"]) == 2 and st["default_channel"] == "UC123" and st["auth"]["channel"]["title"] == "두번째 채널",
          "두 번째 채널 추가 (기본 채널 유지)")
    check(STORE.get("youtube:refresh:UC123") == "ref-1" and STORE.get("youtube:refresh:UC456") == "ref-2",
          "채널별 갱신 토큰을 자격 증명 저장소에만 저장")
    yt.set_default_channel("UC456")
    check(yt.status()["channel"]["id"] == "UC456", "기본 채널 변경")
    yt.set_default_channel("UC123")

    # 3) 업로드 (700KB, 256KB 조각, 두 번째 조각에서 503 한 번)
    video = tmp / "projects" / "final.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(700 * 1024))
    thumb = tmp / "projects" / "thumb.png"
    thumb.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(100))
    rel, trel = config.paths().rel(video), config.paths().rel(thumb)
    meta = {"title": "AI 영상", "description": "<b>설명</b>", "tags": "#AI, 숏폼, ", "privacy": "public",
            "thumbnail": trel}
    r = yt.enqueue_upload(pid, rel, meta)
    task = r["task"]
    check(task["kind"] == "youtube_upload" and task["status"] == "queued", "업로드 작업 대기열 등록")
    dup = yt.enqueue_upload(pid, rel, meta)
    check(dup["duplicate"] and dup["task"]["id"] == task["id"], "같은 파일 진행 중 중복 등록 방지")

    gen = database.db().one("SELECT * FROM generations WHERE id=?", (task["generation_id"],))
    prog: list[float] = []
    S["used_tokens"].clear()
    yt.run_upload(task, gen, prog.append)
    check(set(S["used_tokens"]) == {"acc-1"}, "채널 미지정 → 기본 채널로 업로드")
    sess = S["sessions"]["s1"]
    check(sess["data"] == video.read_bytes(), "파일 전체가 순서대로 전송됨 (503 후 이어 올리기)")
    m = S["meta"]
    check(m["snippet"]["title"] == "AI 영상" and m["snippet"]["tags"] == ["AI", "숏폼"]
          and m["snippet"]["description"] == "b설명/b" and m["status"]["containsSyntheticMedia"] is True
          and m["status"]["privacyStatus"] == "public", "메타데이터 (태그 정리·꺾쇠 제거·AI 생성 표시)")
    gen = database.db().one("SELECT * FROM generations WHERE id=?", (task["generation_id"],))
    check(gen["result_paths"] == ["https://youtu.be/VID123"] and "upload_url" not in gen["options"], "결과 링크 저장")
    check(S["thumb"] == 1, "썸네일 설정")
    logs = " ".join(x["message"] for x in database.db().all("SELECT message FROM generation_logs WHERE task_id=?",
                                                             (task["id"],)))
    check("일시 오류" in logs and "비공개로 잠깁니다" in logs, "일시 오류 기록 + 공개 범위 불일치 경고")
    check(prog and prog[-1] == 1.0 and prog == sorted(prog), "진행률 증가")

    # 4) 완료된 파일은 force 없이 재업로드 거부
    database.db().update("tasks", task["id"], {"status": "completed"})
    try:
        yt.enqueue_upload(pid, rel, meta)
        check(False, "이미 올린 영상 재업로드 확인")
    except orchestrator.PipelineError as e:
        check(e.code == 409 and "youtu.be/VID123" in str(e), "이미 올린 영상 재업로드 확인 (409)")

    # 5) 재시작 후 재개: 세션에 300KB 가 이미 올라가 있는 상태에서 다시 실행
    r2 = yt.enqueue_upload(pid, rel, {"title": "재개"}, force=True)
    g2 = database.db().one("SELECT * FROM generations WHERE id=?", (r2["task"]["generation_id"],))
    S["sessions"]["s9"] = {"size": video.stat().st_size, "data": video.read_bytes()[:300 * 1024]}
    opts = {**g2["options"], "upload_url": f"{base}/session/s9"}
    database.db().update("generations", g2["id"], {"options": opts})
    g2 = database.db().one("SELECT * FROM generations WHERE id=?", (g2["id"],))
    before = len(S["sessions"])
    yt.run_upload(r2["task"], g2, lambda p: None)
    check(S["sessions"]["s9"]["data"] == video.read_bytes() and len(S["sessions"]) == before,
          "저장된 세션으로 이어 올리기 (새 세션 없음)")

    # 5-1) 다른 채널 지정 업로드
    r4 = yt.enqueue_upload(pid, rel, {"title": "두번째 채널로", "channel_id": "UC456"}, force=True)
    g4 = database.db().one("SELECT * FROM generations WHERE id=?", (r4["task"]["generation_id"],))
    S["used_tokens"].clear()
    yt.run_upload(r4["task"], g4, lambda p: None)
    ups = {u["task_id"]: u for u in yt.uploads_for(pid)}
    check(set(S["used_tokens"]) == {"acc-2"} and ups[r4["task"]["id"]]["channel_title"] == "두번째 채널",
          "채널 지정 업로드 → 해당 채널 토큰 사용, 목록에 채널 이름 표시")
    try:
        yt.enqueue_upload(pid, rel, {"title": "x", "channel_id": "UCnone"}, force=True)
        check(False, "연결 안 된 채널 거부")
    except ProviderError as e:
        check(e.kind == "auth", "연결 안 된 채널 지정 거부")

    # 6) 할당량 초과 → quota (재시도 안 함)
    S["quota"] = True
    r3 = yt.enqueue_upload(pid, rel, {"title": "할당량"}, force=True)
    g3 = database.db().one("SELECT * FROM generations WHERE id=?", (r3["task"]["generation_id"],))
    try:
        yt.run_upload(r3["task"], g3, lambda p: None)
        check(False, "할당량 오류")
    except ProviderError as e:
        check(e.kind == "quota" and not e.retryable, "할당량 초과는 quota 로 분류, 재시도 안 함")

    # 7) 갱신 토큰 만료(invalid_grant) → 해당 채널만 연결 끊김 표시
    STORE["youtube:refresh:UC456"] = "ref-dead"
    yt._token.clear()
    try:
        yt.access_token("UC456")
        check(False, "만료 토큰")
    except ProviderError as e:
        chs = {c["id"]: c["connected"] for c in yt.channels()}
        check(e.kind == "auth" and "두번째 채널" in str(e) and chs == {"UC123": True, "UC456": False},
              "만료된 채널만 연결 끊김 처리")

    # 8) 연결 해제
    yt.disconnect("UC123")
    yt.disconnect("UC456")
    check(not yt.status()["connected"] and not any(k.startswith("youtube:refresh") for k in STORE), "모든 채널 연결 해제")
    try:
        yt.enqueue_upload(pid, rel, meta, force=True)
        check(False, "미연결 업로드 거부")
    except ProviderError as e:
        check(e.kind == "auth", "미연결 상태 업로드 거부")
    print("\n모든 YouTube 테스트 통과")


if __name__ == "__main__":
    main()
