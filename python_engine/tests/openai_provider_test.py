"""OpenAI(ChatGPT) 이미지 Provider 오프라인 테스트: 문서의 Images API 형식을 흉내 낸 가짜 서버로
요청 형식(Bearer 키·모델·크기·참조 이미지 edits)과 응답 처리, 오류 분류를 검증한다.
실제 OpenAI API 는 호출하지 않는다.

사용법: .venv\\Scripts\\python.exe tests\\openai_provider_test.py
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
from providers.openai_images import OpenAIImageProvider, size_for  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
SEEN: list[dict] = []
MODE = {"err": None}
ERRORS = {
    "quota": (429, {"error": {"message": "You exceeded your current quota", "type": "insufficient_quota", "code": "insufficient_quota"}}),
    "rate": (429, {"error": {"message": "Rate limit reached", "type": "requests", "code": "rate_limit_exceeded"}}),
    "blocked": (400, {"error": {"message": "Your request was rejected", "type": "image_generation_user_error", "code": "moderation_blocked"}}),
    "verify": (403, {"error": {"message": "Your organization must be verified to use the model", "type": "invalid_request_error"}}),
    "empty": (200, {"created": 1, "data": []}),
}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, obj: dict) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _auth(self) -> bool:
        if self.headers.get("Authorization") != "Bearer sk-good":
            self._send(401, {"error": {"message": "Incorrect API key provided", "type": "invalid_request_error",
                                       "code": "invalid_api_key"}})
            return False
        return True

    def do_GET(self):
        if self._auth():
            self._send(200, {"object": "list", "data": [{"id": "gpt-image-2.6-sunburst", "object": "model"},
                                                        {"id": "gpt-image-2", "object": "model", "shutdown_date": "2027-02-10"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if not self._auth():
            return
        SEEN.append({"path": self.path, "body": body})
        if MODE["err"]:
            return self._send(*ERRORS[MODE["err"]])
        self._send(200, {"created": 1, "output_format": "png", "data": [{"b64_json": base64.b64encode(PNG).decode()}],
                         "usage": {"total_tokens": 10}})


def check(cond: bool, msg: str) -> None:
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        sys.exit(1)


def wait(p: OpenAIImageProvider, job: str):
    for _ in range(200):
        try:
            st = p.get_status(job)
        except ProviderError as e:
            return e
        if st.state == "completed":
            return st
        time.sleep(0.02)
    return None


def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/v1"
    tmp = Path(tempfile.mkdtemp(prefix="flowkit_oai_"))
    cfg = {"api_base": base, "image_model": "gpt-image-2.6-sunburst", "image_size": "표준 (긴 변 1536)",
           "quality": "high", "moderation": "auto"}

    # 크기 계산
    check(size_for("16:9", 1536) == "1536x864", "16:9 → 1536x864")
    check(size_for("9:16", 1536) == "864x1536", "9:16 → 864x1536")
    check(size_for("1:1", 2048) == "2048x2048", "1:1 고해상도 → 2048x2048")
    check(size_for("16:9", 3840) == "3840x2160" and size_for("9:16", 3840) == "2160x3840", "4K 최대 3840x2160")
    check(size_for("21:9", 1536) == "1536x656", "21:9 → 16의 배수")
    check(size_for("8:1", 1536) == "1536x512", "비율 3:1 로 제한")

    # 키 없음
    try:
        OpenAIImageProvider("p0", cfg, None, tmp / "w0").submit_image("x", {})
        check(False, "키 없음 거부")
    except ProviderError as e:
        check(e.kind == "auth", "키 없음 → auth 오류")

    bad = OpenAIImageProvider("p1", cfg, "sk-bad", tmp / "w1")
    r = bad.test_connection()
    check(not r["ok"] and "올바르지" in r["message"], "잘못된 키 연결 테스트 실패")
    p = OpenAIImageProvider("p2", cfg, "sk-good", tmp / "w2")
    r = p.test_connection()
    check(r["ok"], f"연결 테스트 성공: {r['message']}")
    r = OpenAIImageProvider("p3", {**cfg, "image_model": "gpt-image-2.5-flare"}, "sk-good", tmp / "w3").test_connection()
    check(not r["ok"] and "쓸 수 없습니다" in r["message"], "목록에 없는 모델 경고")

    # 참조 이미지 없음 → generations
    st = wait(p, p.submit_image("A cat on a sofa", {"ratio": "16:9", "negative_prompt": "blurry"}))
    req = SEEN[-1]
    check(req["path"] == "/v1/images/generations", "참조 없음 → /images/generations")
    b = req["body"]
    check(b["model"] == "gpt-image-2.6-sunburst" and b["size"] == "1536x864" and b["quality"] == "high"
          and "response_format" not in b and "Avoid: blurry" in b["prompt"] and "images" not in b,
          "요청 본문 (모델·크기·품질·부정 프롬프트, response_format 없음)")
    check(st is not None and not isinstance(st, ProviderError) and Path(st.results[0]).read_bytes() == PNG, "base64 이미지 저장")

    # 참조 이미지 있음 → edits
    ref = tmp / "ref.png"
    ref.write_bytes(PNG)
    job = p.submit_image("Same girl in a park", {"ratio": "9:16"}, [ref, tmp / "missing.png"])
    st = wait(p, job)
    req = SEEN[-1]
    imgs = req["body"].get("images") or []
    check(req["path"] == "/v1/images/edits" and len(imgs) == 1 and imgs[0]["image_url"].startswith("data:image/png;base64,")
          and req["body"]["size"] == "864x1536", "참조 이미지 → /images/edits (data URL, 없는 파일 제외)")
    saved = p.download_result(job, tmp / "out" / "shot_01.png")
    check(saved[0].read_bytes() == PNG and saved[0].name == "shot_01.png", "결과 다운로드")

    # 오류 분류
    for mode, kind, word in (("quota", "quota", "한도"), ("rate", "service", ""), ("blocked", "invalid", "안전 정책"),
                             ("verify", "auth", "조직 인증"), ("empty", "invalid", "생성되지")):
        MODE["err"] = mode
        e = wait(p, p.submit_image("x", {}))
        check(isinstance(e, ProviderError) and e.kind == kind and word in str(e), f"오류 분류: {mode} → {kind}")
    MODE["err"] = None

    # 영상 미지원
    try:
        p.submit_video("x", None, {})
        check(False, "영상 미지원")
    except ProviderError as e:
        check(e.kind == "unsupported" and "종료" in str(e), "영상 요청 → unsupported (Sora 종료 안내)")

    # 재시작 후 진행 중 작업
    job = "oai_image_lost"
    p.save_job(job, {"kind": "image", "done": False, "started": time.time(), "results": [], "error": None})
    e = wait(p, job)
    check(isinstance(e, ProviderError) and e.kind == "interrupted", "재시작으로 끊긴 요청 → interrupted")
    print("\n모든 OpenAI Provider 테스트 통과")


if __name__ == "__main__":
    main()
