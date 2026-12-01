"""OpenAI 호환 HTTP Provider — 로컬/원격에서 실행 중인 생성 API 서버(예: jimeng-api 계열)를 호출한다.

엔드포인트·필드명은 서버 구현마다 다르므로 설정에서 변경할 수 있다.
비공식 API는 서비스 약관과 라이선스(GPL-3.0 등)를 확인한 뒤 사용해야 한다.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from providers.base import (BaseProvider, JobStatus, ProviderError, ProviderInfo, extract_results, fetch_to,
                            find_key, guess_ext)

INFO = ProviderInfo(
    kind="openai_compat",
    label="OpenAI 호환 HTTP API",
    capabilities=["image", "video"],
    description="'/v1/images/generations', '/v1/videos/generations' 형식의 생성 API 서버에 연결합니다. "
                "필드명은 사용하는 서버 문서에 맞게 조정하세요.",
    needs_secret=True,
    config_schema=[
        {"key": "base_url", "label": "서버 주소", "type": "text", "default": "http://127.0.0.1:8000"},
        {"key": "image_endpoint", "label": "이미지 엔드포인트", "type": "text", "default": "/v1/images/generations"},
        {"key": "video_endpoint", "label": "영상 엔드포인트", "type": "text", "default": "/v1/videos/generations"},
        {"key": "image_model", "label": "이미지 모델", "type": "text", "default": ""},
        {"key": "video_model", "label": "영상 모델", "type": "text", "default": ""},
        {"key": "image_field", "label": "참조 이미지 필드명", "type": "text", "default": "file_paths"},
        {"key": "timeout_seconds", "label": "요청 제한 시간(초)", "type": "number", "default": 900},
    ],
)


def _data_url(p: Path) -> str:
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


class OpenAICompatProvider(BaseProvider):
    kind = "openai_compat"
    _threads: dict[str, threading.Thread] = {}

    def _url(self, endpoint_key: str) -> str:
        base = (self.config.get("base_url") or "").rstrip("/")
        if not base:
            raise ProviderError("서버 주소가 설정되지 않았습니다", "invalid")
        return base + (self.config.get(endpoint_key) or "")

    def _post(self, url: str, body: dict) -> object:
        data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        timeout = float(self.config.get("timeout_seconds", 900) or 900)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")[:500]
            kind = "auth" if e.code in (401, 403) else "quota" if e.code == 429 else \
                "invalid" if 400 <= e.code < 500 else "service"
            raise ProviderError(f"HTTP {e.code}: {text}", kind) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ProviderError(f"서버 연결 실패: {e}", "network") from e

    def _run_async(self, kind: str, url: str, body: dict) -> str:
        job_id = f"http_{kind}_{uuid.uuid4().hex[:10]}"
        self.save_job(job_id, {"kind": kind, "done": False, "started": time.time(), "results": [], "error": None})

        def worker():
            job = self.load_job(job_id)
            try:
                resp = self._post(url, body)
                job["results"] = extract_results(resp)
                if not job["results"]:
                    err = find_key(resp, ("message", "error", "errmsg"))
                    job["error"] = {"msg": f"응답에 결과가 없습니다: {err or json.dumps(resp)[:300]}",
                                    "kind": "service"}
            except ProviderError as e:
                job["error"] = {"msg": str(e), "kind": e.kind}
            job["done"] = True
            self.save_job(job_id, job)

        t = threading.Thread(target=worker, daemon=True)
        self._threads[job_id] = t
        t.start()
        return job_id

    def submit_image(self, prompt, options, references=None):
        body = {"model": options.get("model") or self.config.get("image_model") or None, "prompt": prompt,
                "ratio": options.get("ratio", "16:9"), "n": 1}
        if options.get("negative_prompt"):
            body["negative_prompt"] = options["negative_prompt"]
        if references:
            body[self.config.get("image_field") or "file_paths"] = [_data_url(p) for p in references if p.exists()]
        return self._run_async("image", self._url("image_endpoint"), {k: v for k, v in body.items() if v is not None})

    def submit_video(self, prompt, image, options):
        body = {"model": options.get("model") or self.config.get("video_model") or None, "prompt": prompt,
                "ratio": options.get("ratio", "16:9"), "duration": options.get("duration", 5)}
        if image is not None and image.exists():
            body[self.config.get("image_field") or "file_paths"] = [_data_url(image)]
        return self._run_async("video", self._url("video_endpoint"), {k: v for k, v in body.items() if v is not None})

    def get_status(self, job_id):
        job = self.load_job(job_id)
        if not job["done"]:
            if job_id not in self._threads:
                raise ProviderError("앱 재시작으로 요청이 중단되었습니다. 결과를 확인 후 재시도하세요.", "interrupted")
            return JobStatus("processing", 0.5, message="서버 응답 대기 중")
        if job.get("error"):
            raise ProviderError(job["error"]["msg"], job["error"]["kind"])
        return JobStatus("completed", 1.0, results=job["results"])

    def download_result(self, job_id, destination):
        job = self.load_job(job_id)
        default_ext = ".png" if job["kind"] == "image" else ".mp4"
        saved = []
        for i, src in enumerate(job["results"]):
            ext = guess_ext(src, default_ext)
            dest = destination.with_suffix(ext) if i == 0 else \
                destination.with_name(f"{destination.stem}_{i + 1}{ext}")
            saved.append(fetch_to(src, dest))
        return saved

    def test_connection(self):
        base = (self.config.get("base_url") or "").rstrip("/")
        try:
            with urllib.request.urlopen(base + "/", timeout=10) as r:
                return {"ok": True, "message": f"서버 응답 HTTP {r.status}"}
        except urllib.error.HTTPError as e:
            return {"ok": True, "message": f"서버 응답 HTTP {e.code} (서버는 실행 중)"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"연결 실패: {e}"}
