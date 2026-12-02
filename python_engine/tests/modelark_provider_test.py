"""BytePlus ModelArk Provider 오프라인 테스트: 공식 SDK 형식을 흉내 낸 가짜 서버로
이미지(/images/generations)·영상 작업(/contents/generations/tasks) 요청 형식, 상태 조회, 결과 저장,
오류 분류(키·잔액·모델 미활성화·안전 차단·속도 제한), 재시작 후 영상 작업 이어 받기를 검증한다.

사용법: .venv\\Scripts\\python.exe tests\\modelark_provider_test.py
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from providers.base import ProviderError  # noqa: E402
from providers.modelark import ModelArkProvider, size_for  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
SEEN: list[dict] = []
MODE = {"err": None, "polls": 0, "models": True}
ERRORS = {
    "balance": (403, {"error": {"code": "AccountOverdueError", "message": "Your account has an overdue balance."}}),
    "notopen": (404, {"error": {"code": "ModelNotOpen", "message": "Your account has not activated the model."}}),
    "sensitive": (400, {"error": {"code": "InputTextSensitiveContentDetected", "message": "The request failed because the input text may contain sensitive information."}}),
    "rate": (429, {"error": {"code": "RateLimitExceeded", "message": "Too many requests"}}),
    "badmodel": (404, {"error": {"code": "InvalidEndpointOrModel.NotFound", "message": "The model or endpoint does not exist"}}),
}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, obj=None, raw: bytes | None = None, ctype="application/json") -> None:
        data = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _auth(self) -> bool:
        if self.headers.get("Authorization") != "Bearer ark-good":
            self._send(401, {"error": {"code": "AuthenticationError", "message": "The API key in the request is missing or invalid."}})
            return False
        return True

    def do_GET(self):
        if self.path == "/files/out.mp4":
            return self._send(200, raw=MP4, ctype="video/mp4")
        if not self._auth():
            return
        if self.path == "/api/v3/models":
            if not MODE["models"]:
                return self._send(404, {"error": {"code": "NotFound", "message": "not found"}})
            return self._send(200, {"data": [{"id": "seedream-5-5-test"}, {"id": "seedance-2-5-test"}, {"id": "skylark-chat"}]})
        if self.path.startswith("/api/v3/contents/generations/tasks?"):
            return self._send(200, {"items": [], "total": 0})
        if self.path.startswith("/api/v3/contents/generations/tasks/"):
            tid = self.path.rsplit("/", 1)[1]
            MODE["polls"] += 1
            if tid == "cgt-fail":
                return self._send(200, {"id": tid, "status": "failed",
                                        "error": {"code": "OutputVideoSensitiveContentDetected", "message": "output may contain sensitive info"}})
            st = ["queued", "running", "succeeded"][min(MODE["polls"] - 1, 2)]
            body = {"id": tid, "status": st}
            if st == "succeeded":
                body["content"] = {"video_url": f"http://127.0.0.1:{PORT}/files/out.mp4"}
            return self._send(200, body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if not self._auth():
            return
        SEEN.append({"path": self.path, "body": body})
        if MODE["err"]:
            return self._send(*ERRORS[MODE["err"]])
        if self.path == "/api/v3/images/generations":
            return self._send(200, {"model": body["model"], "data": [{"b64_json": base64.b64encode(PNG).decode(), "size": body["size"]}],
                                    "usage": {"generated_images": 1}})
        if self.path == "/api/v3/contents/generations/tasks":
            return self._send(200, {"id": "cgt-123" if body["content"][0]["text"] != "FAIL" else "cgt-fail"})


def check(cond: bool, msg: str) -> None:
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        sys.exit(1)


def wait(p: ModelArkProvider, job: str):
    for _ in range(300):
        try:
            st = p.get_status(job)
        except ProviderError as e:
            return e
        if st.state == "completed":
            return st
        time.sleep(0.01)
    return None


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
PORT = srv.server_address[1]


def main() -> None:
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{PORT}/api/v3"
    tmp = Path(tempfile.mkdtemp(prefix="flowkit_ark_"))
    cfg = {"api_base": base, "image_model": "seedream-5-5-test", "video_model": "seedance-2-5-test",
           "image_size": "2K", "video_resolution": "720p", "generate_audio": True, "camera_fixed": False, "watermark": False}

    check(size_for("16:9", "2K") == "2720x1536", f"16:9 2K → {size_for('16:9', '2K')}")
    check(size_for("1:1", "2K") == "2048x2048" and size_for("9:16", "1K") == "768x1360", "1:1 2K, 9:16 1K")
    w, h = (int(x) for x in size_for("16:9", "4K").split("x"))
    check(w <= 4096 and h <= 4096 and w % 16 == 0 and h % 16 == 0, f"4K 한 변 최대 4096 ({w}x{h})")

    # 키·모델 ID 확인
    try:
        ModelArkProvider("p0", cfg, None, tmp / "w0").submit_image("x", {})
        check(False, "키 없음")
    except ProviderError as e:
        check(e.kind == "auth", "키 없음 → auth")
    try:
        ModelArkProvider("p1", {**cfg, "image_model": ""}, "ark-good", tmp / "w1").submit_image("x", {})
        check(False, "모델 ID 없음")
    except ProviderError as e:
        check(e.kind == "invalid" and "모델 ID" in str(e), "모델 ID 비어 있음 → 안내")

    r = ModelArkProvider("p2", cfg, "ark-bad", tmp / "w2").test_connection()
    check(not r["ok"] and "API 키" in r["message"], "잘못된 키 → 연결 테스트 실패")
    p = ModelArkProvider("p3", cfg, "ark-good", tmp / "w3")
    r = p.test_connection()
    check(r["ok"] and "seedream-5-5-test" in r["message"] and "skylark" not in r["message"], f"연결 테스트: {r['message']}")
    r = ModelArkProvider("p4", {**cfg, "video_model": "seedance-x"}, "ark-good", tmp / "w4").test_connection()
    check(not r["ok"] and "seedance-x" in r["message"], "목록에 없는 모델 ID 경고")
    MODE["models"] = False
    r = ModelArkProvider("p5", {**cfg, "image_model": ""}, "ark-good", tmp / "w5").test_connection()
    check(r["ok"] and "이미지" in r["message"], "모델 목록 API 없으면 작업 목록으로 키 확인 + 빈 모델 ID 안내")
    MODE["models"] = True

    # 이미지 (참조 없음 / 있음)
    st = wait(p, p.submit_image("A cat", {"ratio": "16:9", "negative_prompt": "blurry"}))
    b = SEEN[-1]["body"]
    check(SEEN[-1]["path"] == "/api/v3/images/generations" and b["model"] == "seedream-5-5-test"
          and b["size"] == "2720x1536" and b["response_format"] == "b64_json" and b["watermark"] is False
          and "Avoid: blurry" in b["prompt"] and "image" not in b, "이미지 요청 본문")
    check(not isinstance(st, ProviderError) and Path(st.results[0]).read_bytes() == PNG, "이미지 저장")
    ref1, ref2 = tmp / "a.png", tmp / "b.jpg"
    ref1.write_bytes(PNG)
    ref2.write_bytes(PNG)
    job = p.submit_image("Same girl", {"ratio": "9:16"}, [ref1])
    wait(p, job)
    check(isinstance(SEEN[-1]["body"]["image"], str) and SEEN[-1]["body"]["image"].startswith("data:image/png;base64,"),
          "참조 1장 → image 문자열(data URL)")
    job = p.submit_image("Two", {"ratio": "1:1"}, [ref1, ref2, tmp / "none.png"])
    wait(p, job)
    imgs = SEEN[-1]["body"]["image"]
    check(isinstance(imgs, list) and len(imgs) == 2 and imgs[1].startswith("data:image/jpeg;base64,"), "참조 여러 장 → 배열")
    saved = p.download_result(job, tmp / "out" / "shot_01.png")
    check(saved[0].read_bytes() == PNG, "이미지 결과 다운로드")

    # 영상: 작업 생성 → queued → running → succeeded → 다운로드
    frame = tmp / "frame.png"
    frame.write_bytes(PNG)
    MODE["polls"] = 0
    job = p.submit_video("camera slowly pushes in", frame, {"ratio": "9:16", "duration": 10})
    b = SEEN[-1]["body"]
    check(SEEN[-1]["path"] == "/api/v3/contents/generations/tasks" and b["model"] == "seedance-2-5-test"
          and b["content"][0] == {"type": "text", "text": "camera slowly pushes in"}
          and b["content"][1]["type"] == "image_url" and b["content"][1]["role"] == "first_frame"
          and b["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
          and b["ratio"] == "9:16" and b["duration"] == 10 and b["resolution"] == "720p"
          and b["generate_audio"] is True and "camera_fixed" not in b and b["watermark"] is False,
          "영상 작업 본문 (첫 프레임 이미지·비율·길이·해상도·소리)")
    states = [p.get_status(job).state for _ in range(2)]
    check(states == ["submitted", "processing"], f"상태 queued→submitted, running→processing ({states})")
    st = p.get_status(job)
    check(st.state == "completed", "succeeded → completed")
    saved = p.download_result(job, tmp / "out" / "shot_01.mp4")
    check(saved[0].read_bytes() == MP4 and saved[0].suffix == ".mp4", "영상 다운로드")

    # 재시작 후: 새 인스턴스(스레드 없음)로도 작업 ID로 결과 조회
    MODE["polls"] = 2
    job2 = p.submit_video("again", frame, {"ratio": "4:5"})
    check(SEEN[-1]["body"]["ratio"] == "adaptive", "지원하지 않는 비율 + 이미지 → adaptive")
    p2 = ModelArkProvider("p3", cfg, "ark-good", tmp / "w3")
    check(p2.get_status(job2).state == "completed", "앱 재시작 후에도 영상 작업 이어서 조회")

    # 실패한 영상 작업
    e = wait(p, p.submit_video("FAIL", None, {}))
    check(isinstance(e, ProviderError) and e.kind == "invalid" and "안전 정책" in str(e), "영상 실패(안전 차단) → invalid")

    # 오류 분류
    for mode, kind, word in (("balance", "quota", "잔액"), ("notopen", "auth", "활성화"), ("sensitive", "invalid", "안전 정책"),
                             ("rate", "service", "자동 재시도"), ("badmodel", "invalid", "모델 ID")):
        MODE["err"] = mode
        e = wait(p, p.submit_image("x", {}))
        check(isinstance(e, ProviderError) and e.kind == kind and word in str(e), f"이미지 오류 {mode} → {kind}")
        try:
            p.submit_video("x", None, {})
            check(False, f"영상 오류 {mode}")
        except ProviderError as e2:
            check(e2.kind == kind, f"영상 작업 생성 오류 {mode} → {kind}")
    MODE["err"] = None

    # 끊긴 이미지 요청
    p.save_job("ark_image_lost", {"kind": "image", "done": False, "started": time.time(), "results": [], "error": None})
    e = wait(p, "ark_image_lost")
    check(isinstance(e, ProviderError) and e.kind == "interrupted", "재시작으로 끊긴 이미지 요청 → interrupted")
    print("\n모든 ModelArk Provider 테스트 통과")


if __name__ == "__main__":
    main()
