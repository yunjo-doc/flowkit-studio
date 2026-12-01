"""Mock Provider — 외부 계정 없이 전체 워크플로를 검증하기 위한 로컬 생성기.

FFmpeg로 프롬프트 해시 기반 그라디언트 이미지와 줌인 영상을 만든다.
외부 서비스처럼 비동기(제출 → 처리 중 → 완료)로 동작하며 재시작 후에도 상태가 복구된다.
"""
from __future__ import annotations

import hashlib
import random
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from providers.base import BaseProvider, JobStatus, ProviderError, ProviderInfo

RATIO_SIZES = {
    "16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1024, 1024),
    "4:3": (1024, 768), "3:4": (768, 1024), "21:9": (1680, 720),
}

INFO = ProviderInfo(
    kind="mock",
    label="Mock (로컬 테스트)",
    capabilities=["image", "video"],
    description="FFmpeg로 가짜 이미지·영상을 만들어 외부 계정 없이 전체 제작 흐름을 테스트합니다.",
    config_schema=[
        {"key": "delay_seconds", "label": "처리 지연(초)", "type": "number", "default": 4},
        {"key": "fail_rate", "label": "실패 확률(0~1)", "type": "number", "default": 0},
    ],
)

NO_WINDOW = 0x08000000 if hasattr(subprocess, "STARTUPINFO") else 0


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ProviderError("FFmpeg를 찾을 수 없습니다. PATH에 ffmpeg를 추가하세요.", "invalid")
    return exe


def run_ffmpeg(args: list[str], timeout: int = 300) -> None:
    proc = subprocess.run([ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        raise ProviderError(f"FFmpeg 실패: {proc.stderr.strip()[-500:]}", "service")


def _colors(seed: str) -> tuple[str, str]:
    h = hashlib.sha1(seed.encode("utf-8")).hexdigest()
    return "0x" + h[:6], "0x" + h[6:12]


class MockProvider(BaseProvider):
    kind = "mock"

    def _submit(self, kind: str, prompt: str, options: dict, image: Path | None) -> str:
        if random.random() < float(self.config.get("fail_rate", 0) or 0):
            raise ProviderError("Mock: 일시적 서비스 오류(시뮬레이션)", "service")
        job_id = "mock_" + uuid.uuid4().hex[:10]
        self.save_job(job_id, {"kind": kind, "prompt": prompt, "options": options,
                               "image": str(image) if image else None, "created": time.time()})
        return job_id

    def submit_image(self, prompt, options, references=None):
        return self._submit("image", prompt, options, None)

    def submit_video(self, prompt, image, options):
        return self._submit("video", prompt, options, image)

    def get_status(self, job_id):
        job = self.load_job(job_id)
        delay = float(self.config.get("delay_seconds", 4) or 0)
        elapsed = time.time() - job["created"]
        if elapsed < delay:
            return JobStatus("processing", progress=min(0.95, elapsed / max(delay, 0.1)), message="생성 중")
        return JobStatus("completed", progress=1.0, results=[job_id])

    def download_result(self, job_id, destination):
        job = self.load_job(job_id)
        w, h = RATIO_SIZES.get(job["options"].get("ratio", "16:9"), (1280, 720))
        c0, c1 = _colors(job["prompt"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        if job["kind"] == "image":
            out = destination.with_suffix(".png")
            run_ffmpeg(["-f", "lavfi", "-i", f"gradients=s={w}x{h}:c0={c0}:c1={c1}:speed=0:seed=7",
                        "-frames:v", "1", str(out)])
        else:
            out = destination.with_suffix(".mp4")
            dur = float(job["options"].get("duration", 5) or 5)
            fps = 24
            frames = int(dur * fps)
            zoom = f"zoompan=z='min(zoom+0.0012,1.25)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
            if job.get("image") and Path(job["image"]).exists():
                src = ["-loop", "1", "-i", job["image"]]
                vf = f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},{zoom}"
            else:
                src = ["-f", "lavfi", "-i", f"gradients=s={w}x{h}:c0={c0}:c1={c1}:speed=0.02:r={fps}"]
                vf = "format=yuv420p"
            run_ffmpeg([*src, "-vf", vf, "-t", f"{dur}", "-r", str(fps), "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-preset", "veryfast", str(out)], timeout=600)
        return [out]

    def test_connection(self):
        ffmpeg_bin()
        return {"ok": True, "message": "FFmpeg 사용 가능 — Mock Provider 준비 완료"}

    def estimate_cost(self, kind, options):
        return {"credits": 0, "note": "Mock은 비용이 발생하지 않습니다"}
