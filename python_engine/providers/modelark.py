"""BytePlus ModelArk Provider — 이미지: Seedream, 영상: Seedance (공식 API).

요청 형식은 BytePlus 공식 Python SDK(byteplussdk-arkruntime 3.0.69) 소스 기준이다.
- 기본 주소: https://ark.ap-southeast.bytepluses.com/api/v3 , 인증: Authorization: Bearer <API 키>
- 이미지: POST /images/generations  {model, prompt, image(참조: URL 또는 data URL, 여러 장), size, response_format,
          watermark, seed}  → data[].b64_json | url , 실패 시 error{code,message}
- 영상:   POST /contents/generations/tasks {model, content:[{type:text,text},{type:image_url,image_url:{url},role}],
          ratio, duration, resolution, watermark, camera_fixed, generate_audio, seed} → {id}
          GET  /contents/generations/tasks/{id} → status(queued|running|succeeded|failed|cancelled),
          content.video_url, error{code,message}
영상 작업은 ModelArk 서버에서 비동기로 진행되므로 앱을 다시 시작해도 작업 ID로 이어서 결과를 받는다.
모델 ID 는 ModelArk 콘솔의 모델 목록(또는 엔드포인트 ID ep-…)을 입력한다. API 키는 자격 증명 관리자에 저장한다.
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

DEFAULT_BASE = "https://ark.ap-southeast.bytepluses.com/api/v3"
VIDEO_RATIOS = {"16:9", "4:3", "1:1", "3:4", "9:16", "21:9"}
# 이미지 크기: 화면 비율을 유지하며 대략 이 면적(픽셀 수)에 맞춘다
SIZE_AREA = {"1K": 1024 * 1024, "2K": 2048 * 2048, "4K": 4096 * 4096}

INFO = ProviderInfo(
    kind="modelark",
    label="BytePlus ModelArk (Seedream·Seedance)",
    capabilities=["image", "video"],
    description="BytePlus ModelArk API 키로 Seedream(이미지)과 Seedance(영상)를 공식 API로 호출합니다. "
                "캐릭터 참조 이미지와 컷 이미지를 함께 보내 일관성을 유지합니다. "
                "모델 ID는 ModelArk 콘솔에서 사용 설정(활성화)한 모델의 ID를 입력하세요. 사용량에 따라 요금이 부과됩니다.",
    needs_secret=True,
    config_schema=[
        {"key": "image_model", "label": "이미지 모델 ID", "type": "text", "default": "",
         "hint": "콘솔 → 모델 목록의 Seedream 모델 ID (또는 엔드포인트 ID ep-…). '연결 테스트'로 사용 가능한 ID를 볼 수 있습니다"},
        {"key": "video_model", "label": "영상 모델 ID", "type": "text", "default": "",
         "hint": "Seedance 모델 ID. 이미지→영상(i2v)을 지원하는 모델이어야 합니다"},
        {"key": "image_size", "label": "이미지 해상도", "type": "select", "options": ["1K", "2K", "4K"], "default": "2K",
         "hint": "프로젝트 화면 비율에 맞춰 가로×세로를 계산합니다"},
        {"key": "video_resolution", "label": "영상 해상도", "type": "select", "options": ["480p", "720p", "1080p"],
         "default": "720p"},
        {"key": "generate_audio", "label": "영상 소리 생성", "type": "bool", "default": False,
         "hint": "지원하는 Seedance 모델만 적용됩니다"},
        {"key": "camera_fixed", "label": "카메라 고정", "type": "bool", "default": False},
        {"key": "watermark", "label": "워터마크", "type": "bool", "default": False},
        {"key": "api_base", "label": "API 주소", "type": "text", "default": DEFAULT_BASE,
         "hint": "리전에 따라 다를 수 있습니다 (콘솔의 API 주소 확인)"},
        {"key": "timeout_seconds", "label": "요청 제한 시간(초)", "type": "number", "default": 300},
    ],
)


def size_for(ratio: str, preset: str) -> str:
    """화면 비율 + 1K/2K/4K → 'WxH' (각 변 16의 배수, 한 변 최대 4096)."""
    try:
        w, h = (float(x) for x in (ratio or "16:9").split(":"))
        if w <= 0 or h <= 0:
            raise ValueError
    except ValueError:
        w, h = 16.0, 9.0
    area = SIZE_AREA.get(preset, SIZE_AREA["2K"])
    r = w / h
    W, H = (area * r) ** 0.5, (area / r) ** 0.5
    scale = min(1.0, 4096 / W, 4096 / H)
    W, H = W * scale, H * scale
    return f"{max(16, int(W) // 16 * 16)}x{max(16, int(H) // 16 * 16)}"


def _data_url(p: Path) -> str:
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def _classify(status: int, code: str, msg: str) -> tuple[str, str]:
    """(kind, 안내 문구) — HTTP 상태와 ModelArk 오류 코드로 분류."""
    c = code or ""
    low = (c + " " + msg).lower()
    if status == 401 or "authentication" in low or "invalidapikey" in low or "api key" in low and status in (400, 403):
        return "auth", "API 키가 올바르지 않습니다"
    if "sensitive" in low or "moderation" in low or "risk" in c.lower():
        return "invalid", "ModelArk 안전 정책에 의해 차단되었습니다. 프롬프트나 이미지를 수정하세요"
    if "overdue" in low or "balance" in low or "quotaexceeded" in low or "insufficient" in low:
        return "quota", "잔액·사용 한도를 초과했습니다. ModelArk 콘솔에서 결제·한도를 확인하세요"
    if "modelnotopen" in low or "not activated" in low or "notopen" in low:
        return "auth", "이 모델이 계정에서 활성화되지 않았습니다. ModelArk 콘솔에서 모델을 사용 설정하세요"
    if "invalidendpointormodel" in low or (status == 404 and "model" in low):
        return "invalid", "모델 ID를 찾을 수 없습니다. 콘솔의 모델 ID(또는 엔드포인트 ID)를 확인하세요"
    if status == 429 or "ratelimit" in low or "overload" in low or status >= 500:
        return "service", "ModelArk 서버가 바쁘거나 요청 속도 제한에 걸렸습니다 (자동 재시도)"
    if status == 403:
        return "auth", "권한이 없습니다"
    return "invalid", ""


class ModelArkProvider(BaseProvider):
    kind = "modelark"
    _threads: dict[str, threading.Thread] = {}

    # ------------------------------------------------------------ HTTP
    def _headers(self) -> dict:
        if not self.secret:
            raise ProviderError("ModelArk API 키가 저장되지 않았습니다. AI 엔진 관리에서 키를 저장하세요.", "auth")
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self.secret}",
                "User-Agent": "FlowKitStudio/1.0"}

    def _base(self) -> str:
        return (self.config.get("api_base") or DEFAULT_BASE).rstrip("/")

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = json.dumps({k: v for k, v in body.items() if v is not None}).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self._base() + path, data=data, headers=self._headers(), method=method)
        timeout = timeout or float(self.config.get("timeout_seconds") or 300)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                j = json.loads(raw)
                err = j.get("error") if isinstance(j.get("error"), dict) else j
            except (ValueError, AttributeError):
                err = {}
            code, msg = str(err.get("code") or ""), str(err.get("message") or raw[:300] or f"HTTP {e.code}")
            kind, hint = _classify(e.code, code, msg)
            text = f"ModelArk API 오류 ({e.code}{', ' + code if code else ''}): {msg}" + (f" — {hint}" if hint else "")
            raise ProviderError(text, kind) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ProviderError(f"ModelArk API 연결 실패: {e}", "network") from e

    def _model(self, options: dict, key: str, what: str) -> str:
        m = (options.get("model") or self.config.get(key) or "").strip()
        if not m:
            raise ProviderError(f"ModelArk {what} 모델 ID가 비어 있습니다. AI 엔진 관리 → 설정에서 콘솔의 모델 ID를 입력하세요",
                                "invalid")
        return m

    # ------------------------------------------------------------ 이미지 (동기 API → 백그라운드 스레드)
    def submit_image(self, prompt, options, references=None):
        text = prompt
        if options.get("negative_prompt"):
            text += f"\nAvoid: {options['negative_prompt']}"
        refs = [p for p in (references or []) if p.exists()][:10]
        if refs:
            text += "\nKeep the same characters' face, hair and outfit as in the reference image(s)."
        body = {"model": self._model(options, "image_model", "이미지"), "prompt": text,
                "size": size_for(options.get("ratio") or "16:9", self.config.get("image_size") or "2K"),
                "response_format": "b64_json", "watermark": bool(self.config.get("watermark", False))}
        if refs:
            urls = [_data_url(p) for p in refs]
            body["image"] = urls[0] if len(urls) == 1 else urls
        job_id = f"ark_image_{uuid.uuid4().hex[:10]}"
        self._headers()
        self.save_job(job_id, {"kind": "image", "done": False, "started": time.time(), "results": [], "error": None})

        def worker() -> None:
            job = self.load_job(job_id)
            try:
                resp = self._request("POST", "/images/generations", body)
                if isinstance(resp.get("error"), dict) and resp["error"].get("message"):
                    e = resp["error"]
                    kind, hint = _classify(400, str(e.get("code") or ""), str(e.get("message")))
                    raise ProviderError(f"ModelArk 이미지 생성 실패 ({e.get('code')}): {e.get('message')}"
                                        + (f" — {hint}" if hint else ""), kind)
                items = [d for d in (resp.get("data") or []) if d.get("b64_json") or d.get("url")]
                if not items:
                    raise ProviderError("이미지가 생성되지 않았습니다 (안전 정책으로 차단되었을 수 있습니다)", "invalid")
                d = items[0]
                ext = "." + str(d.get("output_format") or "png").replace("jpeg", "jpg")
                out = self.workdir / f"{job_id}_0{ext}"
                if d.get("b64_json"):
                    out.write_bytes(base64.b64decode(d["b64_json"]))
                else:
                    fetch_to(d["url"], out)
                job["results"].append(str(out))
            except ProviderError as e:
                job["error"] = {"msg": str(e), "kind": e.kind}
            except Exception as e:  # noqa: BLE001
                job["error"] = {"msg": f"ModelArk 응답 처리 실패: {e}", "kind": "service"}
            job["done"] = True
            self.save_job(job_id, job)

        t = threading.Thread(target=worker, daemon=True, name=job_id)
        self._threads[job_id] = t
        t.start()
        return job_id

    # ------------------------------------------------------------ 영상 (비동기 작업)
    def submit_video(self, prompt, image, options):
        model = self._model(options, "video_model", "영상")
        content: list[dict] = [{"type": "text", "text": prompt}]
        if image is not None and image.exists():
            content.append({"type": "image_url", "image_url": {"url": _data_url(image)}, "role": "first_frame"})
        ratio = options.get("ratio") or "16:9"
        if ratio not in VIDEO_RATIOS:
            ratio = "adaptive" if image is not None else "16:9"
        body = {"model": model, "content": content, "ratio": ratio,
                "duration": max(1, int(round(float(options.get("duration") or 5)))),
                "resolution": options.get("resolution") or self.config.get("video_resolution") or "720p",
                "watermark": bool(self.config.get("watermark", False)),
                "camera_fixed": bool(self.config.get("camera_fixed", False)) or None,
                "generate_audio": bool(self.config.get("generate_audio", False)) or None}
        resp = self._request("POST", "/contents/generations/tasks", body, timeout=60)
        task_id = resp.get("id")
        if not task_id:
            raise ProviderError(f"ModelArk 영상 작업 ID를 받지 못했습니다: {str(resp)[:200]}", "service")
        job_id = f"ark_video_{task_id}"
        self.save_job(job_id, {"kind": "video", "task_id": task_id, "started": time.time(), "results": []})
        return job_id

    def get_status(self, job_id):
        job = self.load_job(job_id)
        if job["kind"] == "image":
            if not job["done"]:
                if job_id not in self._threads:
                    raise ProviderError("앱 재시작으로 ModelArk 이미지 요청이 중단되었습니다. 다시 생성하세요.", "interrupted")
                el = time.time() - job.get("started", time.time())
                return JobStatus("processing", min(0.95, el / 40), message=f"Seedream 생성 중 ({int(el)}초)")
            if job.get("error"):
                raise ProviderError(job["error"]["msg"], job["error"]["kind"])
            return JobStatus("completed", 1.0, results=job["results"])

        t = self._request("GET", f"/contents/generations/tasks/{job['task_id']}", timeout=30)
        st = t.get("status")
        el = time.time() - job.get("started", time.time())
        if st == "queued":
            return JobStatus("submitted", 0.05, message="ModelArk 대기열")
        if st == "running":
            return JobStatus("processing", min(0.95, 0.1 + el / 200), message=f"Seedance 생성 중 ({int(el)}초)")
        if st == "succeeded":
            url = (t.get("content") or {}).get("video_url")
            if not url:
                raise ProviderError("작업은 끝났지만 영상 주소가 없습니다", "service")
            job["results"] = [url]
            self.save_job(job_id, job)
            return JobStatus("completed", 1.0, results=[url])
        err = t.get("error") or {}
        code, msg = str(err.get("code") or ""), str(err.get("message") or st or "알 수 없는 상태")
        kind, hint = _classify(400, code, msg)
        if st in ("cancelled", "expired"):
            kind = "service"
        raise ProviderError(f"ModelArk 영상 생성 {st} ({code}): {msg}" + (f" — {hint}" if hint else ""), kind)

    def download_result(self, job_id, destination):
        job = self.load_job(job_id)
        default = ".png" if job["kind"] == "image" else ".mp4"
        saved = []
        for i, src in enumerate(job["results"]):
            ext = Path(src.split("?")[0]).suffix if job["kind"] == "image" else default
            ext = ext if ext in (".png", ".jpg", ".jpeg", ".webp", ".mp4") else default
            dest = destination.with_suffix(ext) if i == 0 else destination.with_name(f"{destination.stem}_{i + 1}{ext}")
            saved.append(fetch_to(src, dest, timeout=600))   # 영상 주소는 일정 시간 뒤 만료되므로 바로 받는다
            if not src.startswith("http"):
                Path(src).unlink(missing_ok=True)
        return saved

    # ------------------------------------------------------------ 연결 테스트
    def test_connection(self):
        try:
            self._headers()
        except ProviderError as e:
            return {"ok": False, "message": str(e)}
        found: list[str] = []
        try:
            resp = self._request("GET", "/models", timeout=20)
            found = sorted({str(m.get("id")) for m in (resp.get("data") or []) if isinstance(m, dict)
                            and any(k in str(m.get("id", "")).lower() for k in ("seedream", "seedance"))})
        except ProviderError as e:
            if e.kind == "auth":
                return {"ok": False, "message": str(e)}
            try:   # 모델 목록 API 를 쓸 수 없으면 작업 목록 조회로 키만 확인한다
                self._request("GET", "/contents/generations/tasks?page_num=1&page_size=1", timeout=20)
            except ProviderError as e2:
                return {"ok": False, "message": str(e2)}
        msg = "API 키 확인 완료"
        if found:
            msg += f" · 사용 가능한 Seedream/Seedance 모델: {', '.join(found[:12])}" + (" …" if len(found) > 12 else "")
        missing = [k for k, label in (("image_model", "이미지"), ("video_model", "영상")) if not (self.config.get(k) or "").strip()]
        if missing:
            msg += " · 아직 입력하지 않은 모델 ID: " + ", ".join("이미지" if k == "image_model" else "영상" for k in missing)
        bad = [self.config[k] for k in ("image_model", "video_model")
               if found and (self.config.get(k) or "").strip() and not self.config[k].startswith("ep-")
               and self.config[k] not in found]
        if bad:
            msg += f" · 목록에 없는 모델 ID: {', '.join(bad)} (콘솔에서 활성화했는지 확인)"
        return {"ok": not bad, "message": msg}

    def estimate_cost(self, kind, options):
        return {"credits": None, "note": "ModelArk 는 사용량 기반 과금입니다. BytePlus 콘솔의 요금 정보를 확인하세요."}
