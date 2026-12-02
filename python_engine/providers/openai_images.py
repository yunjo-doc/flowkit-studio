"""OpenAI (ChatGPT) API Provider — 이미지: GPT Image 계열.

공식 OpenAI Images API 를 사용한다 (2026-12 문서 기준).
- 참조 이미지 없음: POST {base}/images/generations  (JSON: model, prompt, size, quality, output_format, n)
- 참조 이미지 있음: POST {base}/images/edits        (JSON: images=[{image_url: data URL}] 최대 16장)
- 응답: data[].b64_json (GPT Image 모델은 항상 base64 로 돌려준다. response_format 은 보내지 않는다)
OpenAI 영상 API(Sora)는 2026-09-24 에 종료되어 영상은 지원하지 않는다.
API 키는 Windows 자격 증명 관리자에 저장되며 Authorization 헤더로만 전송한다.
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

IMAGE_MODELS = ["gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "gpt-image-2.5-sunburst", "gpt-image-2.5-flare",
                "gpt-image-2"]
# 긴 변 기준 해상도 (16의 배수로 맞추고, 최대 3840x2160)
SIZE_PRESETS = {"표준 (긴 변 1536)": 1536, "고해상도 (긴 변 2048)": 2048, "4K (긴 변 3840)": 3840}
QUALITIES = ["auto", "low", "medium", "high"]
QUOTA_CODES = {"insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded",
               "project_spend_limit_exceeded", "organization_usage_limit_exceeded", "billing_hard_limit_reached"}

INFO = ProviderInfo(
    kind="openai",
    label="OpenAI (ChatGPT) API",
    capabilities=["image"],
    description="OpenAI API 키로 GPT Image(이미지)를 호출합니다. 캐릭터 참조 이미지를 함께 보내 일관성을 유지합니다. "
                "OpenAI 영상 API(Sora)는 2026년 9월 종료되어 영상은 Gemini·Dreamina 등 다른 엔진을 쓰세요. "
                "사용량에 따라 요금이 부과되며, 조직 인증(Organization Verification)이 필요할 수 있습니다.",
    needs_secret=True,
    config_schema=[
        {"key": "image_model", "label": "이미지 모델", "type": "select", "options": IMAGE_MODELS,
         "default": IMAGE_MODELS[0], "hint": "sunburst 고품질 · flare 빠르고 저렴 · gpt-image-2 는 2027-02 종료 예정"},
        {"key": "image_size", "label": "이미지 해상도", "type": "select", "options": list(SIZE_PRESETS),
         "default": "표준 (긴 변 1536)", "hint": "프로젝트 화면 비율에 맞춰 크기를 계산합니다"},
        {"key": "quality", "label": "품질", "type": "select", "options": QUALITIES, "default": "auto",
         "hint": "high 는 느리고 비용이 큽니다"},
        {"key": "moderation", "label": "검열 강도", "type": "select", "options": ["auto", "low"], "default": "auto"},
        {"key": "api_base", "label": "API 주소", "type": "text", "default": "https://api.openai.com/v1"},
        {"key": "organization", "label": "조직 ID (선택)", "type": "text", "default": "",
         "hint": "여러 조직에 속한 경우만 입력 (org-…)"},
        {"key": "timeout_seconds", "label": "요청 제한 시간(초)", "type": "number", "default": 300},
    ],
)


def size_for(ratio: str, long_edge: int) -> str:
    """화면 비율 → WIDTHxHEIGHT (각 변 16의 배수, 비율 1:3~3:1, 최대 3840x2160)."""
    try:
        w, h = (float(x) for x in (ratio or "16:9").split(":"))
        if w <= 0 or h <= 0:
            raise ValueError
    except ValueError:
        w, h = 16.0, 9.0
    r = max(1 / 3, min(3.0, w / h))
    if r >= 1:
        W = long_edge
        H = W / r
    else:
        H = long_edge
        W = H * r
    # 최대 3840x2160 (세로형은 2160x3840 으로 간주)
    scale = min(1.0, (3840 if r >= 1 else 2160) / W, (2160 if r >= 1 else 3840) / H)
    W, H = W * scale, H * scale
    return f"{max(16, int(W) // 16 * 16)}x{max(16, int(H) // 16 * 16)}"


def _data_url(p: Path) -> str:
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


class OpenAIImageProvider(BaseProvider):
    kind = "openai"
    _threads: dict[str, threading.Thread] = {}

    # ------------------------------------------------------------ HTTP
    def _headers(self) -> dict:
        if not self.secret:
            raise ProviderError("OpenAI API 키가 저장되지 않았습니다. AI 엔진 관리에서 키를 저장하세요.", "auth")
        h = {"Content-Type": "application/json", "Authorization": f"Bearer {self.secret}",
             "User-Agent": "FlowKitStudio/1.0"}
        if (self.config.get("organization") or "").strip():
            h["OpenAI-Organization"] = self.config["organization"].strip()
        return h

    def _base(self) -> str:
        return (self.config.get("api_base") or "https://api.openai.com/v1").rstrip("/")

    def _request(self, method: str, url: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        timeout = timeout or float(self.config.get("timeout_seconds") or 300)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(raw).get("error") or {}
            except (ValueError, AttributeError):
                err = {}
            code, etype = str(err.get("code") or ""), str(err.get("type") or "")
            msg = err.get("message") or raw[:300] or f"HTTP {e.code}"
            if e.code == 401:
                kind, msg = "auth", f"API 키가 올바르지 않습니다 — {msg}"
            elif e.code == 403:
                kind = "auth"
                if "verif" in msg.lower():
                    msg = f"조직 인증(Organization Verification)이 필요합니다 — {msg}"
            elif code in QUOTA_CODES or etype in QUOTA_CODES:
                kind, msg = "quota", f"크레딧·사용 한도를 초과했습니다 — {msg}"
            elif e.code == 429:
                kind = "service"     # 요청 속도 제한: 잠시 후 재시도
            elif code == "moderation_blocked" or etype == "image_generation_user_error":
                kind, msg = "invalid", f"OpenAI 안전 정책에 의해 차단되었습니다. 프롬프트를 수정하세요 — {msg}"
            elif e.code >= 500:
                kind = "service"
            else:
                kind = "invalid"
            raise ProviderError(f"OpenAI API 오류 ({e.code}{', ' + code if code else ''}): {msg}", kind) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ProviderError(f"OpenAI API 연결 실패: {e}", "network") from e

    # ------------------------------------------------------------ 작업
    def _run(self, endpoint: str, body: dict) -> str:
        job_id = f"oai_image_{uuid.uuid4().hex[:10]}"
        self._headers()  # 키 확인 — 없으면 즉시 실패
        self.save_job(job_id, {"kind": "image", "model": body.get("model"), "done": False, "started": time.time(),
                               "results": [], "error": None})

        def worker() -> None:
            job = self.load_job(job_id)
            try:
                resp = self._request("POST", f"{self._base()}/{endpoint}", body)
                items = [d for d in (resp.get("data") or []) if d.get("b64_json") or d.get("url")]
                if not items:
                    raise ProviderError("이미지가 생성되지 않았습니다 (안전 필터로 차단되었을 수 있습니다)", "invalid")
                ext = "." + str(resp.get("output_format") or body.get("output_format") or "png").replace("jpeg", "jpg")
                for i, d in enumerate(items[:1]):
                    out = self.workdir / f"{job_id}_{i}{ext}"
                    if d.get("b64_json"):
                        out.write_bytes(base64.b64decode(d["b64_json"]))
                    else:
                        fetch_to(d["url"], out)
                    job["results"].append(str(out))
                job["usage"] = resp.get("usage")
            except ProviderError as e:
                job["error"] = {"msg": str(e), "kind": e.kind}
            except Exception as e:  # noqa: BLE001 — 예기치 못한 응답 형식
                job["error"] = {"msg": f"OpenAI 응답 처리 실패: {e}", "kind": "service"}
            job["done"] = True
            self.save_job(job_id, job)

        t = threading.Thread(target=worker, daemon=True, name=job_id)
        self._threads[job_id] = t
        t.start()
        return job_id

    def submit_image(self, prompt, options, references=None):
        text = prompt
        if options.get("negative_prompt"):
            text += f"\nAvoid: {options['negative_prompt']}"
        refs = [p for p in (references or []) if p.exists()][:16]
        if refs:
            text += "\nUse the reference image(s) to keep the same characters' face, hair and outfit."
        long_edge = SIZE_PRESETS.get(self.config.get("image_size") or "", 1536)
        body = {"model": options.get("model") or self.config.get("image_model") or IMAGE_MODELS[0],
                "prompt": text[:32000], "size": size_for(options.get("ratio") or "16:9", long_edge),
                "quality": self.config.get("quality") or "auto", "output_format": "png", "n": 1}
        if (self.config.get("moderation") or "auto") != "auto":
            body["moderation"] = self.config["moderation"]
        if refs:
            body["images"] = [{"image_url": _data_url(p)} for p in refs]
            return self._run("images/edits", body)
        return self._run("images/generations", body)

    def submit_video(self, prompt, image, options):
        raise ProviderError("OpenAI 영상 API(Sora)는 2026년 9월 24일 종료되었습니다. 영상은 다른 엔진을 사용하세요.",
                            "unsupported")

    def get_status(self, job_id):
        job = self.load_job(job_id)
        if not job["done"]:
            if job_id not in self._threads:
                raise ProviderError("앱 재시작으로 OpenAI 요청이 중단되었습니다. 다시 생성하세요.", "interrupted")
            elapsed = time.time() - job.get("started", time.time())
            return JobStatus("processing", min(0.95, elapsed / 60), message=f"OpenAI 이미지 생성 중 ({int(elapsed)}초)")
        if job.get("error"):
            raise ProviderError(job["error"]["msg"], job["error"]["kind"])
        return JobStatus("completed", 1.0, results=job["results"])

    def download_result(self, job_id, destination):
        job = self.load_job(job_id)
        saved = []
        for i, src in enumerate(job["results"]):
            ext = Path(src).suffix or ".png"
            dest = destination.with_suffix(ext) if i == 0 else destination.with_name(f"{destination.stem}_{i + 1}{ext}")
            saved.append(fetch_to(src, dest))
            Path(src).unlink(missing_ok=True)
        return saved

    def test_connection(self):
        try:
            resp = self._request("GET", f"{self._base()}/models", timeout=20)
        except ProviderError as e:
            return {"ok": False, "message": str(e)}
        models = {m.get("id"): m for m in resp.get("data", []) if isinstance(m, dict)}
        want = self.config.get("image_model") or IMAGE_MODELS[0]
        msg = f"API 키 확인 완료 · 사용 가능 모델 {len(models)}개"
        if models and want not in models:
            return {"ok": False, "message": msg + f" · '{want}' 모델을 이 키로 쓸 수 없습니다 (조직 인증 또는 모델 이름 확인)"}
        if (models.get(want) or {}).get("shutdown_date"):
            msg += f" · '{want}' 종료 예정일 {models[want]['shutdown_date']}"
        return {"ok": True, "message": msg}

    def estimate_cost(self, kind, options):
        return {"credits": None, "note": "OpenAI API 는 토큰(사용량) 기반 과금입니다. OpenAI 요금 페이지를 확인하세요."}
