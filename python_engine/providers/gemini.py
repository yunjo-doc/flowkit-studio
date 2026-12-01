"""Google Gemini API Provider — 이미지: Nano Banana 계열, 영상: Gemini Omni Flash.

공식 Gemini API 의 Interactions 엔드포인트(POST {base}/interactions)를 사용한다 (2026-11 문서 기준).
- 요청: {"model", "input": [ {type:text,text}, {type:image,mime_type,data(base64)} ... ],
         "response_format": {"type": "image"|"video", "aspect_ratio", "image_size" | "resolution", "duration"}}
- 응답: steps[] 중 type=model_output 의 content[] 에 {type:image|video, mime_type, data(base64)} 또는 uri
Imagen·Veo 3.1 은 서비스가 종료되어 지원하지 않는다. 모델 ID·필드가 바뀌면 설정에서 조정한다.
API 키는 Windows 자격 증명 관리자에 저장되며 요청 헤더(x-goog-api-key)로만 전송한다.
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

from providers.base import BaseProvider, JobStatus, ProviderError, ProviderInfo, fetch_to

IMAGE_MODELS = ["gemini-nano-banana-2.1", "gemini-3.1-flash-image", "gemini-3.1-flash-lite-image", "gemini-3-pro-image"]
VIDEO_MODELS = ["gemini-omni-1.2-flash"]
IMAGE_RATIOS = {"1:1", "1:4", "1:8", "2:3", "3:2", "3:4", "4:1", "4:3", "4:5", "5:4", "8:1", "9:16", "16:9", "21:9"}

INFO = ProviderInfo(
    kind="gemini",
    label="Google Gemini API",
    capabilities=["image", "video"],
    description="Google AI Studio API 키로 Nano Banana(이미지)와 Gemini Omni Flash(영상)를 호출합니다. "
                "캐릭터 참조 이미지와 컷 이미지를 함께 보내 일관성을 유지합니다. 사용량에 따라 요금이 부과됩니다.",
    needs_secret=True,
    config_schema=[
        {"key": "image_model", "label": "이미지 모델", "type": "select", "options": IMAGE_MODELS,
         "default": IMAGE_MODELS[0], "hint": "2.1 권장 · lite 는 빠르고 저렴하지만 참조 이미지 여러 장에 약함 · pro 는 고품질"},
        {"key": "image_size", "label": "이미지 해상도", "type": "select", "options": ["1K", "2K", "4K"], "default": "2K"},
        {"key": "video_model", "label": "영상 모델", "type": "select", "options": VIDEO_MODELS, "default": VIDEO_MODELS[0]},
        {"key": "video_resolution", "label": "영상 해상도", "type": "select", "options": ["360p", "720p", "1080p", "4k"],
         "default": "720p", "hint": "1080p·4k 는 업스케일 결과"},
        {"key": "video_audio_hint", "label": "영상 지시 추가 문구", "type": "text", "default": "",
         "hint": "모든 영상 프롬프트 끝에 붙습니다. 예: No dialogue, ambient sound only."},
        {"key": "api_base", "label": "API 주소", "type": "text",
         "default": "https://generativelanguage.googleapis.com/v1beta"},
        {"key": "api_revision", "label": "Api-Revision 헤더 (선택)", "type": "text", "default": ""},
        {"key": "timeout_seconds", "label": "요청 제한 시간(초)", "type": "number", "default": 900},
    ],
)


def _b64(p: Path) -> dict:
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return {"type": "image", "mime_type": mime, "data": base64.b64encode(p.read_bytes()).decode()}


def _ext(mime: str, default: str) -> str:
    return {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "video/mp4": ".mp4",
            "video/webm": ".webm", "video/quicktime": ".mov"}.get((mime or "").lower(), default)


def _media_blocks(resp: object, want: str) -> list[dict]:
    """응답에서 want(image|video) 미디어 블록을 찾는다. model_output 단계를 우선한다.
    구 generateContent 형식(candidates[].content.parts[].inlineData)도 함께 처리한다."""
    found: list[tuple[bool, dict]] = []

    def walk(o: object, in_output: bool) -> None:
        if isinstance(o, dict):
            if o.get("type") == "model_output":
                in_output = True
            elif o.get("type") == "thought":
                in_output = False
            inline = o.get("inlineData") or o.get("inline_data")
            if isinstance(inline, dict) and str(inline.get("mimeType") or inline.get("mime_type", "")).startswith(want):
                found.append((True, {"mime_type": inline.get("mimeType") or inline.get("mime_type"),
                                     "data": inline.get("data")}))
            mime = str(o.get("mime_type") or o.get("mimeType") or "")
            if (o.get("type") == want or mime.startswith(want + "/")) and (o.get("data") or o.get("uri")):
                found.append((in_output, {"mime_type": mime, "data": o.get("data"), "uri": o.get("uri")}))
            for k, v in o.items():
                if k not in ("data",):
                    walk(v, in_output)
        elif isinstance(o, list):
            for v in o:
                walk(v, in_output)

    walk(resp, False)
    out = [b for ok, b in found if ok] or [b for _, b in found]
    if not out and isinstance(resp, dict):
        uri = (resp.get("output_video") or {}).get("uri") if want == "video" else None
        if uri:
            out = [{"mime_type": "video/mp4", "uri": uri}]
    return out


def _texts(resp: object) -> str:
    acc: list[str] = []

    def walk(o: object) -> None:
        if isinstance(o, dict):
            if o.get("type") == "text" and isinstance(o.get("text"), str):
                acc.append(o["text"])
            for k in ("finishReason", "blockReason", "finish_reason"):
                if isinstance(o.get(k), str):
                    acc.append(f"{k}={o[k]}")
            for k, v in o.items():
                if k != "data":
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(resp)
    return " ".join(acc)[:400]


class GeminiProvider(BaseProvider):
    kind = "gemini"
    _threads: dict[str, threading.Thread] = {}

    # ------------------------------------------------------------ HTTP
    def _headers(self) -> dict:
        if not self.secret:
            raise ProviderError("Gemini API 키가 저장되지 않았습니다. AI 엔진 관리에서 키를 저장하세요.", "auth")
        h = {"Content-Type": "application/json", "x-goog-api-key": self.secret, "User-Agent": "FlowKitStudio/1.0"}
        if (self.config.get("api_revision") or "").strip():
            h["Api-Revision"] = self.config["api_revision"].strip()
        return h

    def _base(self) -> str:
        return (self.config.get("api_base") or INFO.config_schema[5]["default"]).rstrip("/")

    def _request(self, method: str, url: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        timeout = timeout or float(self.config.get("timeout_seconds") or 900)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(raw).get("error", {})
                msg = f"{err.get('status') or e.code}: {err.get('message') or raw[:300]}"
            except (ValueError, AttributeError):
                msg = f"HTTP {e.code}: {raw[:300]}"
            kind = ("auth" if e.code in (401, 403) else "quota" if e.code == 429 else
                    "service" if e.code >= 500 else "invalid")
            if e.code == 400 and "API key" in msg:
                kind = "auth"
            raise ProviderError(f"Gemini API 오류 — {msg}", kind) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ProviderError(f"Gemini API 연결 실패: {e}", "network") from e

    # ------------------------------------------------------------ 작업
    def _run(self, kind: str, body: dict) -> str:
        job_id = f"gem_{kind}_{uuid.uuid4().hex[:10]}"
        self._headers()  # 키 확인 — 없으면 즉시 실패
        self.save_job(job_id, {"kind": kind, "model": body.get("model"), "done": False, "started": time.time(),
                               "results": [], "error": None})

        def worker() -> None:
            job = self.load_job(job_id)
            try:
                resp = self._request("POST", f"{self._base()}/interactions", body)
                blocks = _media_blocks(resp, kind)
                if not blocks:
                    why = _texts(resp)
                    raise ProviderError(f"{'이미지' if kind == 'image' else '영상'}가 생성되지 않았습니다"
                                        + (f" — 모델 응답: {why}" if why else " (안전 필터로 차단되었을 수 있습니다)"),
                                        "invalid")
                default = ".png" if kind == "image" else ".mp4"
                for i, b in enumerate(blocks[-1:] if kind == "image" else blocks[:1]):
                    out = self.workdir / f"{job_id}_{i}{_ext(b.get('mime_type', ''), default)}"
                    if b.get("data"):
                        out.write_bytes(base64.b64decode(b["data"]))
                    else:
                        out = self._download_uri(b["uri"], out)
                    job["results"].append(str(out))
            except ProviderError as e:
                job["error"] = {"msg": str(e), "kind": e.kind}
            except Exception as e:  # noqa: BLE001 — 예기치 못한 응답 형식
                job["error"] = {"msg": f"Gemini 응답 처리 실패: {e}", "kind": "service"}
            job["done"] = True
            self.save_job(job_id, job)

        t = threading.Thread(target=worker, daemon=True, name=job_id)
        self._threads[job_id] = t
        t.start()
        return job_id

    def _download_uri(self, uri: str, out: Path) -> Path:
        if not uri.startswith("http"):
            uri = f"{self._base()}/{uri.lstrip('/')}"
        if "/files/" in uri and ":download" not in uri and "alt=media" not in uri:
            uri = uri.split("?")[0] + ":download?alt=media"
        req = urllib.request.Request(uri, headers={k: v for k, v in self._headers().items() if k != "Content-Type"})
        tmp = out.with_suffix(out.suffix + ".part")
        try:
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            tmp.replace(out)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise ProviderError(f"영상 다운로드 실패: {e}", "network") from e
        return out

    def submit_image(self, prompt, options, references=None):
        text = prompt
        if options.get("negative_prompt"):
            text += f"\nAvoid: {options['negative_prompt']}"
        if references:
            text += "\nUse the attached reference image(s) to keep the same characters' face, hair and outfit."
        inputs: list[dict] = [{"type": "text", "text": text}]
        inputs += [_b64(p) for p in (references or [])[:14] if p.exists()]
        ratio = options.get("ratio") or "16:9"
        fmt = {"type": "image", "aspect_ratio": ratio if ratio in IMAGE_RATIOS else "16:9"}
        model = options.get("model") or self.config.get("image_model") or IMAGE_MODELS[0]
        if self.config.get("image_size"):
            fmt["image_size"] = str(self.config["image_size"]).upper()
        return self._run("image", {"model": model, "input": inputs, "response_format": fmt})

    def submit_video(self, prompt, image, options):
        text = prompt + (f" {self.config['video_audio_hint']}" if self.config.get("video_audio_hint") else "")
        ratio = options.get("ratio") or "16:9"
        try:
            w, h = (float(x) for x in ratio.split(":"))
            ratio = "9:16" if h > w else "16:9"
        except ValueError:
            ratio = "16:9"
        dur = max(3, min(15, int(round(float(options.get("duration") or 5)))))
        fmt = {"type": "video", "aspect_ratio": ratio, "duration": f"{dur}s",
               "resolution": options.get("resolution") or self.config.get("video_resolution") or "720p"}
        inputs: list[dict] = []
        if image is not None and image.exists():
            inputs.append(_b64(image))
        inputs.append({"type": "text", "text": text})
        model = options.get("model") or self.config.get("video_model") or VIDEO_MODELS[0]
        return self._run("video", {"model": model, "input": inputs, "response_format": fmt})

    def get_status(self, job_id):
        job = self.load_job(job_id)
        if not job["done"]:
            if job_id not in self._threads:
                raise ProviderError("앱 재시작으로 Gemini 요청이 중단되었습니다. 다시 생성하세요.", "interrupted")
            elapsed = time.time() - job.get("started", time.time())
            expect = 40 if job["kind"] == "image" else 180
            return JobStatus("processing", min(0.95, elapsed / expect), message=f"Gemini 생성 중 ({int(elapsed)}초)")
        if job.get("error"):
            raise ProviderError(job["error"]["msg"], job["error"]["kind"])
        return JobStatus("completed", 1.0, results=job["results"])

    def download_result(self, job_id, destination):
        job = self.load_job(job_id)
        saved = []
        for i, src in enumerate(job["results"]):
            ext = Path(src).suffix or (".png" if job["kind"] == "image" else ".mp4")
            dest = destination.with_suffix(ext) if i == 0 else destination.with_name(f"{destination.stem}_{i + 1}{ext}")
            saved.append(fetch_to(src, dest))
            Path(src).unlink(missing_ok=True)
        return saved

    def test_connection(self):
        try:
            resp = self._request("GET", f"{self._base()}/models?pageSize=1000", timeout=20)
        except ProviderError as e:
            return {"ok": False, "message": str(e)}
        names = {str(m.get("name", "")).removeprefix("models/") for m in resp.get("models", [])}
        want = [self.config.get("image_model") or IMAGE_MODELS[0], self.config.get("video_model") or VIDEO_MODELS[0]]
        missing = [m for m in want if names and m not in names]
        msg = f"API 키 확인 완료 · 사용 가능 모델 {len(names)}개"
        if missing:
            msg += f" · 목록에 없는 모델: {', '.join(missing)} (이름을 확인하세요)"
        return {"ok": not missing, "message": msg}

    def estimate_cost(self, kind, options):
        return {"credits": None, "note": "Gemini API 는 사용량 기반 과금입니다. Google AI Studio 의 요금 페이지를 확인하세요."}
