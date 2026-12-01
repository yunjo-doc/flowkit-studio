"""엔드투엔드 스모크 테스트 (Mock Provider 사용, 외부 계정 불필요).

사용법:
    .venv\\Scripts\\python.exe tests\\smoke_test.py [임시 데이터 폴더]

임시 데이터 루트에서 엔진을 띄우고 대본 → 장면/컷 → 프롬프트 → 이미지 → 영상 → MP4 출력까지 확인한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1]
TOKEN = "smoke-token"

SCRIPT = """봄날의 약속

S#1. 마을 입구 / 아침
민수가 짐가방을 들고 버스에서 내린다. 오랜만에 보는 마을 풍경을 바라본다.
민수: 하나도 안 변했네.
지은이 자전거를 타고 다가온다.
지은: 민수야! 정말 왔구나!

S#2. 동네 카페 / 밤
두 사람이 창가 자리에 마주 앉아 있다.
지은: 그때 약속, 기억해?
민수: 당연하지. 그래서 돌아온 거야.
민수가 미소를 짓는다.
"""


def call(port: int, method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-FlowKit-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def wait_tasks(port: int, project_id: str, timeout: float = 240) -> list[dict]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        tasks = call(port, "GET", f"/tasks?project_id={project_id}")
        if all(t["status"] in ("completed", "failed", "cancelled") for t in tasks):
            return tasks
        time.sleep(1)
    raise TimeoutError("작업 대기 시간 초과")


def main() -> None:
    data_root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="flowkit_smoke_"))
    env = {**os.environ, "FLOWKIT_ENGINE_TOKEN": TOKEN, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, "-u", "main.py", "--port", "0", "--data-root", str(data_root),
                             "--watch-stdin"], cwd=ENGINE, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    port = 0
    try:
        for line in proc.stdout:
            if line.startswith("FLOWKIT_READY"):
                port = json.loads(line.split(" ", 1)[1])["port"]
                break
            print("  engine>", line.rstrip())
        assert port, "엔진 준비 실패"
        print(f"[1] 엔진 준비: 포트 {port}, 데이터 {data_root}")

        req = urllib.request.Request(f"http://127.0.0.1:{port}/health")
        try:
            urllib.request.urlopen(req)
            raise AssertionError("토큰 없이 접근이 허용됨")
        except urllib.error.HTTPError as e:
            assert e.code == 401
        print("[2] 토큰 없는 요청 차단 확인 (401)")

        # Mock 지연 단축
        prov = call(port, "GET", "/providers")["providers"][0]
        call(port, "PATCH", f"/providers/{prov['id']}", {"config": {"delay_seconds": 1}})

        p = call(port, "POST", "/projects", {"name": "스모크 테스트", "aspect_ratio": "16:9"})
        assert Path(p["path"]).joinpath("characters", "references").is_dir()
        print(f"[3] 프로젝트 생성: {p['folder']}")

        sc = call(port, "POST", f"/projects/{p['id']}/scripts", {"raw_text": SCRIPT})
        a = sc["analysis"]
        print(f"[4] 대본 분석: 장면 {a['stats']['scenes']} / 인물 {[c['name'] for c in a['characters']]}")
        assert a["stats"]["scenes"] == 2 and {"민수", "지은"} <= {c["name"] for c in a["characters"]}

        r = call(port, "POST", f"/projects/{p['id']}/apply-analysis", {"script_id": sc["id"]})
        board = call(port, "GET", f"/projects/{p['id']}/storyboard")
        shots = [s for scene in board for s in scene["shots"]]
        print(f"[5] 스토리보드 반영: 장면 {len(board)}, 컷 {len(shots)}, 신규 캐릭터 {r['characters_created']}")
        for scene in board:
            for s in scene["shots"]:
                print(f"     S{scene['scene_number']}-{s['shot_number']} {s['composition']} / {s['camera']} / {s['action'][:40]}")

        chars = call(port, "GET", f"/projects/{p['id']}/characters")
        call(port, "PATCH", f"/characters/{chars[0]['id']}", {"age": "30대 초반", "hair": "짧은 검은 머리",
                                                               "outfit": "베이지색 코트, 흰 셔츠"})
        call(port, "POST", f"/projects/{p['id']}/compose-all", {})
        shot = call(port, "GET", f"/shots/{shots[0]['id']}")
        assert shot["image_prompt"] and shot["video_prompt"]
        print(f"[6] 프롬프트 생성: {shot['image_prompt'][:110]}…")
        v = call(port, "GET", f"/shots/{shots[0]['id']}/validate")
        print("     검증:", ", ".join(f"{c['id']}={'OK' if c['ok'] else 'X'}" for c in v["checks"]))

        res = call(port, "POST", f"/projects/{p['id']}/generate", {"kind": "image"})
        dup = call(port, "POST", f"/projects/{p['id']}/generate", {"kind": "image"})
        assert not dup["queued"], "중복 제출 방지 실패"
        print(f"[7] 이미지 생성 등록 {len(res['queued'])}건 (중복 요청은 모두 건너뜀)")
        tasks = wait_tasks(port, p["id"])
        assert all(t["status"] == "completed" for t in tasks), [t["error"] for t in tasks]
        for s in shots:
            call(port, "POST", f"/shots/{s['id']}/approve", {"kind": "image", "approved": True})
        print("[8] 이미지 생성 완료 및 승인")

        call(port, "POST", f"/shots/{shots[0]['id']}/generate/image", {})
        wait_tasks(port, p["id"])
        s0 = call(port, "GET", f"/shots/{shots[0]['id']}")
        assert s0["image_path"].endswith("_v1.png") and len([c for c in s0["candidates"] if c["kind"] == "image"]) == 2
        print("[9] 승인된 컷 재생성 → 기존 결과 유지, 새 결과는 후보(v2)로 저장")

        res = call(port, "POST", f"/projects/{p['id']}/generate", {"kind": "video"})
        print(f"[10] 영상 생성 등록 {len(res['queued'])}건")
        tasks = wait_tasks(port, p["id"])
        assert all(t["status"] == "completed" for t in tasks), [t["error"] for t in tasks if t["error"]]
        print("[11] 영상 생성 완료")

        ex = call(port, "POST", f"/projects/{p['id']}/export", {"options": {"transition": "fade", "subtitles": "burn",
                                                                            "resolution": "1280x720"}})
        tasks = wait_tasks(port, p["id"], timeout=600)
        et = next(t for t in tasks if t["id"] == ex["task"]["id"])
        assert et["status"] == "completed", et["error"]
        out = data_root / et["result_paths"][0]
        print(f"[12] 최종 MP4 출력: {out} ({out.stat().st_size // 1024} KB)")

        proc.stdin.close()  # stdin 종료 → 엔진 정상 종료
        proc.wait(timeout=20)
        print("[13] 엔진 정상 종료, 백업:", [f.name for f in (data_root / "backups").glob("*.db")])
        print("\n✅ 스모크 테스트 통과")
    finally:
        if proc.poll() is None:
            proc.kill()


if __name__ == "__main__":
    main()
