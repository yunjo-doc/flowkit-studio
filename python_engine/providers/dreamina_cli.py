"""Dreamina CLI Provider — 외부 CLI 래퍼(예: yuyou-dev/dreamina-cli-skill)를 서브프로세스로 실행한다.

설치한 CLI 버전마다 명령·옵션·출력 형식이 다를 수 있으므로 명령은 모두 템플릿으로 설정한다.
사용 가능한 치환자: {python} {prompt} {ratio} {duration} {image} {model} {resolution} {job_id} {output_dir}

CLI 출력(stdout)은 JSON이면 파싱하고, 아니면 텍스트에서 URL/파일 경로를 찾는다.
출력에 외부 작업 ID만 있고 결과가 없으면 status_command 로 상태를 조회한다.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path

from providers.base import (BaseProvider, JobStatus, ProviderError, ProviderInfo, extract_results, fetch_to,
                            find_key, guess_ext)

NO_WINDOW = 0x08000000 if os.name == "nt" else 0

INFO = ProviderInfo(
    kind="dreamina_cli",
    label="Dreamina CLI",
    capabilities=["image", "video"],
    description="설치한 Dreamina CLI 스크립트를 실행합니다. 명령 형식은 설치한 저장소 문서에 맞게 수정하세요. "
                "처음에는 '드라이런'을 켜고 소량으로 검증하세요.",
    needs_secret=True,
    config_schema=[
        {"key": "working_dir", "label": "CLI 저장소 폴더", "type": "path", "default": ""},
        {"key": "python", "label": "Python 실행 파일", "type": "text", "default": "python"},
        {"key": "image_command", "label": "이미지 명령 템플릿", "type": "textarea",
         "default": "{python} scripts/text2image.py --prompt {prompt} --ratio {ratio}"},
        {"key": "video_command", "label": "영상 명령 템플릿", "type": "textarea",
         "default": "{python} scripts/image2video.py --image {image} --prompt {prompt} --duration {duration}"},
        {"key": "status_command", "label": "상태 조회 명령 템플릿(선택)", "type": "textarea", "default": ""},
        {"key": "secret_env", "label": "인증정보 환경변수 이름", "type": "text", "default": "DREAMINA_SESSION_ID"},
        {"key": "image_model", "label": "이미지 모델(선택)", "type": "text", "default": ""},
        {"key": "video_model", "label": "영상 모델(선택)", "type": "text", "default": ""},
        {"key": "dry_run", "label": "드라이런(--dry-run 추가)", "type": "bool", "default": True},
        {"key": "timeout_seconds", "label": "명령 제한 시간(초)", "type": "number", "default": 900},
    ],
)

AUTH_PAT = re.compile(r"(401|403|unauthori[sz]ed|login|cookie|session.?id|token.*(invalid|expired)|未登录)", re.I)
QUOTA_PAT = re.compile(r"(quota|credit|insufficient|余额|积分|rate.?limit|429|too many)", re.I)
NET_PAT = re.compile(r"(timed? ?out|connection|network|ECONN|getaddrinfo|ssl)", re.I)


def classify(text: str) -> str:
    if AUTH_PAT.search(text):
        return "auth"
    if QUOTA_PAT.search(text):
        return "quota"
    if NET_PAT.search(text):
        return "network"
    return "service"


def parse_output(stdout: str) -> object:
    s = stdout.strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    for line in reversed(s.splitlines()):
        line = line.strip()
        if line.startswith(("{", "[")):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"text": s, "urls": re.findall(r"https?://[^\s\"'<>]+", s)}


class DreaminaCliProvider(BaseProvider):
    kind = "dreamina_cli"
    _procs: dict[str, subprocess.Popen] = {}
    _lock = threading.Lock()

    # ---- 명령 구성 ----
    def _build(self, template: str, values: dict) -> list[str]:
        if not template.strip():
            raise ProviderError("명령 템플릿이 비어 있습니다", "invalid")
        tokens = shlex.split(template, posix=True)
        out = []
        for t in tokens:
            for k, v in values.items():
                t = t.replace("{" + k + "}", str(v) if v is not None else "")
            out.append(t)
        if self.config.get("dry_run"):
            out.append("--dry-run")
        return out

    def _env(self) -> dict:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        if self.secret:
            env[self.config.get("secret_env") or "DREAMINA_SESSION_ID"] = self.secret
        return env

    def _cwd(self) -> str | None:
        wd = (self.config.get("working_dir") or "").strip()
        if wd and not Path(wd).is_dir():
            raise ProviderError(f"CLI 저장소 폴더가 없습니다: {wd}", "invalid")
        return wd or None

    def _start(self, kind: str, cmd: list[str]) -> str:
        job_id = f"cli_{kind}_{uuid.uuid4().hex[:10]}"
        out_f = self.workdir / f"{job_id}.out"
        err_f = self.workdir / f"{job_id}.err"
        cwd = self._cwd()
        with open(out_f, "wb") as fo, open(err_f, "wb") as fe:
            try:
                proc = subprocess.Popen(cmd, cwd=cwd, env=self._env(), stdin=subprocess.DEVNULL, stdout=fo, stderr=fe,
                                        creationflags=NO_WINDOW)
            except FileNotFoundError as e:
                raise ProviderError(f"CLI 실행 파일을 찾을 수 없습니다: {cmd[0]}", "invalid") from e
        self.save_job(job_id, {"kind": kind, "cmd": cmd, "pid": proc.pid, "started": time.time(),
                               "returncode": None, "external_id": None, "results": []})
        with self._lock:
            self._procs[job_id] = proc

        def waiter():
            rc = proc.wait()
            job = self.load_job(job_id)
            job["returncode"] = rc
            self.save_job(job_id, job)

        threading.Thread(target=waiter, daemon=True).start()
        return job_id

    def _values(self, prompt: str, options: dict, image: Path | None, model_key: str) -> dict:
        return {
            "python": self.config.get("python") or "python", "prompt": prompt,
            "ratio": options.get("ratio", "16:9"), "duration": options.get("duration", 5),
            "resolution": options.get("resolution", ""), "image": str(image) if image else "",
            "model": options.get("model") or self.config.get(model_key, ""), "output_dir": str(self.workdir),
            "job_id": "",
        }

    def submit_image(self, prompt, options, references=None):
        return self._start("image", self._build(self.config.get("image_command", ""),
                                                self._values(prompt, options, None, "image_model")))

    def submit_video(self, prompt, image, options):
        if image is None:
            raise ProviderError("영상 생성에는 참조 이미지가 필요합니다", "invalid")
        return self._start("video", self._build(self.config.get("video_command", ""),
                                                self._values(prompt, options, image, "video_model")))

    # ---- 상태 ----
    def get_status(self, job_id):
        job = self.load_job(job_id)
        timeout = float(self.config.get("timeout_seconds", 900) or 900)

        if job.get("returncode") is None:
            with self._lock:
                proc = self._procs.get(job_id)
            if proc is None:
                # 앱 재시작으로 프로세스 핸들을 잃었다. 중복 제출을 피하기 위해 자동 재실행하지 않는다.
                raise ProviderError("앱 재시작으로 CLI 실행이 중단되었습니다. 결과를 확인 후 재시도하세요.", "interrupted")
            if time.time() - job["started"] > timeout:
                proc.kill()
                raise ProviderError(f"CLI 실행이 {int(timeout)}초를 초과했습니다", "network")
            return JobStatus("processing", progress=min(0.9, (time.time() - job["started"]) / timeout),
                             message="CLI 실행 중")

        stdout = (self.workdir / f"{job_id}.out").read_text(encoding="utf-8", errors="replace")
        stderr = (self.workdir / f"{job_id}.err").read_text(encoding="utf-8", errors="replace")
        if job["returncode"] != 0:
            msg = (stderr or stdout).strip()[-600:] or f"종료 코드 {job['returncode']}"
            raise ProviderError(msg, classify(msg))

        if job.get("results"):
            return JobStatus("completed", 1.0, results=job["results"])

        data = parse_output(stdout)
        results = extract_results(data)
        if results:
            job["results"] = results
            self.save_job(job_id, job)
            return JobStatus("completed", 1.0, results=results)

        if self.config.get("dry_run"):
            return JobStatus("failed", 1.0, message="드라이런 완료 — 실제 생성은 수행되지 않았습니다. 출력: "
                             + stdout.strip()[-300:], error_kind="invalid")

        ext_id = find_key(data, ("submit_id", "task_id", "history_id", "job_id", "id"))
        status_cmd = (self.config.get("status_command") or "").strip()
        if ext_id and status_cmd:
            return self._remote_status(job_id, job, str(ext_id), status_cmd)
        raise ProviderError("CLI 출력에서 결과 URL이나 파일을 찾지 못했습니다: " + stdout.strip()[-300:], "service")

    def _remote_status(self, job_id: str, job: dict, ext_id: str, template: str) -> JobStatus:
        job["external_id"] = ext_id
        self.save_job(job_id, job)
        values = self._values("", {}, None, "image_model")
        values["job_id"] = ext_id
        cmd = [t for t in self._build(template, values) if t != "--dry-run"]
        proc = subprocess.run(cmd, cwd=self._cwd(), env=self._env(), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120, creationflags=NO_WINDOW)
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout).strip()[-600:]
            raise ProviderError(msg, classify(msg))
        data = parse_output(proc.stdout)
        results = extract_results(data)
        if results:
            job["results"] = results
            self.save_job(job_id, job)
            return JobStatus("completed", 1.0, results=results)
        state = str(find_key(data, ("status", "state")) or "").lower()
        if state in ("failed", "fail", "error"):
            raise ProviderError(f"외부 작업 실패: {json.dumps(data, ensure_ascii=False)[:300]}", "service")
        return JobStatus("processing", 0.5, message=f"외부 작업 {ext_id} 처리 중 ({state or '확인 중'})")

    def download_result(self, job_id, destination):
        job = self.load_job(job_id)
        saved = []
        default_ext = ".png" if job["kind"] == "image" else ".mp4"
        for i, src in enumerate(job.get("results", [])):
            ext = guess_ext(src, default_ext)
            dest = destination.with_suffix(ext) if i == 0 else \
                destination.with_name(f"{destination.stem}_{i + 1}{ext}")
            saved.append(fetch_to(src, dest))
        if not saved:
            raise ProviderError("다운로드할 결과가 없습니다", "service")
        return saved

    def test_connection(self):
        cwd = self._cwd()
        py = self.config.get("python") or "python"
        try:
            proc = subprocess.run([py, "--version"], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
                                  creationflags=NO_WINDOW)
        except FileNotFoundError:
            return {"ok": False, "message": f"Python 실행 파일을 찾을 수 없습니다: {py}"}
        scripts = []
        if cwd:
            scripts = sorted(p.relative_to(cwd).as_posix() for p in Path(cwd).glob("scripts/*.py"))[:20]
        return {"ok": proc.returncode == 0,
                "message": f"{(proc.stdout or proc.stderr).strip()} / 폴더: {cwd or '(미지정)'} / "
                           f"인증정보: {'설정됨' if self.secret else '없음'}",
                "scripts": scripts}
