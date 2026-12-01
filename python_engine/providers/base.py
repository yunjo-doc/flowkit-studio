"""Provider 공통 인터페이스 (설계서 9장).

모든 Provider는 '요청 제출 → 상태 조회 → 결과 다운로드' 세 단계로 분리된다.
메서드는 동기(blocking) 함수이며 task_queue 가 스레드에서 호출한다.
"""
from __future__ import annotations

import json
import shutil
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ProviderError(Exception):
    """kind: auth | quota | network | service | invalid | unsupported | interrupted"""

    RETRYABLE = {"network", "service"}

    def __init__(self, message: str, kind: str = "service"):
        super().__init__(message)
        self.kind = kind

    @property
    def retryable(self) -> bool:
        return self.kind in self.RETRYABLE


@dataclass
class JobStatus:
    state: str                      # submitted | processing | completed | failed
    progress: float = 0.0           # 0.0 ~ 1.0
    message: str = ""
    error_kind: str | None = None
    results: list[str] = field(default_factory=list)   # URL 또는 로컬 파일 경로


@dataclass
class ProviderInfo:
    kind: str
    label: str
    capabilities: list[str]
    description: str
    config_schema: list[dict]       # UI 폼 생성을 위한 필드 정의
    needs_secret: bool = False


class BaseProvider:
    kind = "base"

    def __init__(self, provider_id: str, config: dict, secret: str | None, workdir: Path):
        self.id = provider_id
        self.config = config or {}
        self.secret = secret
        self.workdir = workdir          # Provider 전용 작업 폴더 (재시작 후 복구용 상태 저장)
        self.workdir.mkdir(parents=True, exist_ok=True)

    # ---- 이미지 ----
    def submit_image(self, prompt: str, options: dict, references: list[Path] | None = None) -> str:
        raise ProviderError("이미지 생성을 지원하지 않는 Provider입니다", "unsupported")

    # ---- 영상 ----
    def submit_video(self, prompt: str, image: Path | None, options: dict) -> str:
        raise ProviderError("영상 생성을 지원하지 않는 Provider입니다", "unsupported")

    # ---- 공통 ----
    def get_status(self, job_id: str) -> JobStatus:
        raise NotImplementedError

    def download_result(self, job_id: str, destination: Path) -> list[Path]:
        """결과를 destination(확장자 포함 기본 경로)에 저장하고 저장된 파일 목록을 돌려준다."""
        raise NotImplementedError

    def test_connection(self) -> dict:
        return {"ok": True, "message": "테스트 항목이 없습니다"}

    def estimate_cost(self, kind: str, options: dict) -> dict:
        return {"credits": None, "note": "이 Provider는 비용 추정을 제공하지 않습니다"}

    # ---- 작업 상태 저장 헬퍼 (앱 재시작 후 복구) ----
    def _job_file(self, job_id: str) -> Path:
        return self.workdir / f"{job_id}.json"

    def save_job(self, job_id: str, data: dict) -> None:
        self._job_file(job_id).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def load_job(self, job_id: str) -> dict:
        f = self._job_file(job_id)
        if not f.exists():
            raise ProviderError(f"작업 정보를 찾을 수 없습니다: {job_id}", "invalid")
        return json.loads(f.read_text(encoding="utf-8"))


def fetch_to(src: str, dest: Path, timeout: int = 300) -> Path:
    """URL 또는 로컬 경로를 dest 로 복사/다운로드한다 (임시 파일 → 이동으로 부분 파일 방지)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        if src.startswith(("http://", "https://")):
            req = urllib.request.Request(src, headers={"User-Agent": "FlowKitStudio/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as out:
                shutil.copyfileobj(r, out)
        else:
            shutil.copyfile(src, tmp)
        tmp.replace(dest)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise ProviderError(f"결과 다운로드 실패: {e}", "network") from e
    return dest


def guess_ext(src: str, default: str) -> str:
    tail = src.split("?")[0].rsplit(".", 1)
    if len(tail) == 2 and 2 <= len(tail[1]) <= 4 and tail[1].isalnum():
        return "." + tail[1].lower()
    return default


def extract_results(obj: Any) -> list[str]:
    """임의의 JSON 응답에서 URL/파일 경로로 보이는 값을 재귀적으로 수집한다."""
    found: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str):
            s = o.strip()
            low = s.lower().split("?")[0]
            if s.startswith(("http://", "https://")) and any(
                    low.endswith(e) for e in (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm")):
                found.append(s)
            elif s.startswith(("http://", "https://")) and ("image" in low or "video" in low or "tos" in low):
                found.append(s)
            elif len(s) < 400 and Path(s).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov") \
                    and Path(s).exists():
                found.append(s)

    walk(obj)
    seen, out = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def find_key(obj: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k] not in (None, ""):
                return obj[k]
        for v in obj.values():
            r = find_key(v, keys)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, keys)
            if r is not None:
                return r
    return None
