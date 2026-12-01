"""Gemini Provider 오프라인 테스트: 문서의 Interactions 응답 형식을 흉내 낸 로컬 가짜 서버로
요청 형식(키 헤더·모델·response_format·참조 이미지)과 응답 처리(base64 이미지/영상, 오류 분류)를 검증한다.
실제 Google API 는 호출하지 않는다.

사용법: .venv\\Scripts\\python.exe tests\\gemini_provider_test.py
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
from providers.gemini import GeminiProvider  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
SEEN: list[dict] = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):  # 조용히
        pass

    def _send(self, code: int, obj: dict) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("x-goog-api-key") != "good-key":
            return self._send(403, {"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "API key not valid"}})
        self._send(200, {"models": [{"name": "models/gemini-nano-banana-2.1"}, {"name": "models/gemini-omni-1.2-flash"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"key": self.headers.get("x-goog-api-key"), "path": self.path, "body": body})
        text = next(x["text"] for x in body["input"] if x["type"] == "text")
        if "QUOTA" in text:
            return self._send(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}})
        if "BLOCK" in text:
            return self._send(200, {"steps": [{"type": "model_output", "content": [
                {"type": "text", "text": "I can't generate that image."}]}]})
        if body["response_format"]["type"] == "image":
            return self._send(200, {"id": "int_1", "steps": [
                {"type": "thought", "content": [{"type": "image", "mime_type": "image/png", "data": "AAAA"}]},
                {"type": "model_output", "content": [{"type": "text", "text": "Here you go"},
                                                     {"type": "image", "mime_type": "image/png",
                                                      "data": base64.b64encode(PNG).decode()}]}]})
        return self._send(200, {"steps": [{"type": "model_output", "content": [
            {"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(MP4).decode()}]}]})


def wait(p: GeminiProvider, job: str):
    for _ in range(100):
        try:
            st = p.get_status(job)
        except ProviderError as e:
            return e
        if st.state == "completed":
            return st
        time.sleep(0.05)
    raise AssertionError("시간 초과")


def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}/v1beta"
    tmp = Path(tempfile.mkdtemp(prefix="flowkit_gemini_"))
    ref = tmp / "ref.png"
    ref.write_bytes(PNG)
    cfg = {"api_base": base, "image_model": "gemini-nano-banana-2.1", "image_size": "2k",
           "video_model": "gemini-omni-1.2-flash", "video_resolution": "720p"}

    # 키 없음 → 즉시 auth 오류
    try:
        GeminiProvider("p0", cfg, None, tmp / "w0").submit_image("x", {})
        raise AssertionError("키 없이 제출됨")
    except ProviderError as e:
        assert e.kind == "auth"

    p = GeminiProvider("p1", cfg, "good-key", tmp / "w1")
    assert p.test_connection()["ok"]
    bad = GeminiProvider("p2", cfg, "bad-key", tmp / "w2").test_connection()
    assert not bad["ok"] and "PERMISSION_DENIED" in bad["message"], bad

    job = p.submit_image("A forum hall", {"ratio": "16:9", "negative_prompt": "blurry"}, [ref])
    assert wait(p, job).state == "completed"
    req = SEEN[-1]
    assert req["path"] == "/v1beta/interactions" and req["key"] == "good-key"
    assert req["body"]["model"] == "gemini-nano-banana-2.1"
    assert req["body"]["response_format"] == {"type": "image", "aspect_ratio": "16:9", "image_size": "2K"}
    assert [x["type"] for x in req["body"]["input"]] == ["text", "image"] and "Avoid: blurry" in req["body"]["input"][0]["text"]
    out = p.download_result(job, tmp / "shot_01_v1.png")
    assert out[0].read_bytes() == PNG, "model_output 이미지(생각 단계 이미지 아님)를 저장해야 함"
    print("[1] 이미지: 요청 형식·참조 이미지·model_output 이미지 저장 확인")

    job = p.submit_video("Slow dolly in", ref, {"ratio": "9:16", "duration": 10})
    assert wait(p, job).state == "completed"
    fmt = SEEN[-1]["body"]["response_format"]
    assert fmt == {"type": "video", "aspect_ratio": "9:16", "duration": "10s", "resolution": "720p"}, fmt
    assert [x["type"] for x in SEEN[-1]["body"]["input"]] == ["image", "text"]
    vid = p.download_result(job, tmp / "shot_01_v1.mp4")
    assert vid[0].read_bytes() == MP4
    print("[2] 영상: 이미지→영상 요청(9:16, 10s) 및 mp4 저장 확인")

    e = wait(p, p.submit_image("QUOTA", {}))
    assert isinstance(e, ProviderError) and e.kind == "quota", e
    e = wait(p, p.submit_image("BLOCK", {}))
    assert isinstance(e, ProviderError) and e.kind == "invalid" and "can't generate" in str(e), e
    print("[3] 오류 분류: 429→quota(재시도 안 함), 결과 없음→모델 응답 문구 표시")
    srv.shutdown()
    print("\n✅ Gemini Provider 오프라인 테스트 통과")


if __name__ == "__main__":
    main()
