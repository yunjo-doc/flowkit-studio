"""작업 복구 테스트: 생성 처리 중 엔진을 강제 종료한 뒤 재시작하면 외부 job_id 로 상태 조회를 재개해야 한다.

사용법: .venv\\Scripts\\python.exe tests\\recovery_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from smoke_test import ENGINE, SCRIPT, TOKEN, call  # noqa: E402


def start(data_root: Path):
    env = {**os.environ, "FLOWKIT_ENGINE_TOKEN": TOKEN, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, "-u", "main.py", "--port", "0", "--data-root", str(data_root)],
                            cwd=ENGINE, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    for line in proc.stdout:
        if line.startswith("FLOWKIT_READY"):
            return proc, json.loads(line.split(" ", 1)[1])["port"]
    raise RuntimeError("엔진 시작 실패")


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="flowkit_recovery_"))
    proc, port = start(root)
    prov = call(port, "GET", "/providers")["providers"][0]
    call(port, "PATCH", f"/providers/{prov['id']}", {"config": {"delay_seconds": 8}})
    p = call(port, "POST", "/projects", {"name": "복구 테스트"})
    sc = call(port, "POST", f"/projects/{p['id']}/scripts", {"raw_text": SCRIPT})
    call(port, "POST", f"/projects/{p['id']}/apply-analysis", {"script_id": sc["id"]})
    call(port, "POST", f"/projects/{p['id']}/compose-all", {})
    r = call(port, "POST", f"/projects/{p['id']}/generate", {"kind": "image"})
    print(f"[1] 이미지 {len(r['queued'])}건 등록 (Mock 지연 8초)")
    time.sleep(4)
    states = [t["status"] for t in call(port, "GET", "/tasks")]
    print(f"[2] 강제 종료 직전 상태: {states}")
    proc.kill()
    proc.wait()
    print("[3] 엔진 강제 종료")

    proc, port = start(root)
    print("[4] 엔진 재시작 — 복구 대기")
    t0 = time.time()
    while time.time() - t0 < 120:
        tasks = call(port, "GET", "/tasks")
        if all(t["status"] in ("completed", "failed") for t in tasks):
            break
        time.sleep(1)
    result = {t["status"] for t in tasks}
    print(f"[5] 복구 후 상태: {[t['status'] for t in tasks]}")
    proc.kill()
    assert result == {"completed"}, result
    print("\n✅ 복구 테스트 통과 — 재시작 후 외부 작업 ID로 상태 조회를 재개해 결과를 반영했습니다")


if __name__ == "__main__":
    main()
