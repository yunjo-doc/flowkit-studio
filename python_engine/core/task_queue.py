"""task_queue — 대기열, 동시성 제한, 재시도, 재시작 후 복구 (설계서 10장).

상태: queued → submitted → processing → completed | failed | cancelled
요청 생성 → 작업 ID 저장 → 상태 조회 → 완료 시 다운로드 → 파일 검증 → 프로젝트 반영.
"""
from __future__ import annotations

import asyncio
import logging
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import paths
from core import events
from providers import manager
from providers.base import ProviderError
from storage import file_manager as fm
from storage.database import db, now

log = logging.getLogger("flowkit.queue")

ACTIVE = ("queued", "submitted", "processing")
POLL_INTERVAL = 3.0


def _later(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


class TaskQueue:
    def __init__(self) -> None:
        self._inflight: set[str] = set()
        self._last_poll: dict[str, float] = {}
        self._stop = asyncio.Event()
        self._local_handlers: dict = {}

    def register_local(self, kind: str, fn) -> None:
        """Provider 없이 로컬에서 실행되는 작업(예: export) 처리기 등록. fn(task, generation) -> None"""
        self._local_handlers[kind] = fn

    # ---- 상태 변경 ----
    def set_status(self, task_id: str, status: str, **fields) -> None:
        db().update("tasks", task_id, {"status": status, "updated_at": now(), **fields})
        t = db().one("SELECT id, kind, status, progress, shot_id, project_id, error FROM tasks WHERE id=?", (task_id,))
        events.emit("task", **(t or {"id": task_id}))
        msg = f"상태 → {status}" + (f" ({fields['error']})" if fields.get("error") else "")
        db().log(task_id, msg, "error" if status == "failed" else "info")

    # ---- 복구 ----
    def recover(self) -> None:
        rows = db().all("SELECT t.*, g.external_job_id FROM tasks t LEFT JOIN generations g ON g.id=t.generation_id "
                        "WHERE t.status IN ('queued','submitted','processing')")
        for t in rows:
            if t["kind"] in self._local_handlers:
                self.set_status(t["id"], "queued", phase="", progress=0)
                db().log(t["id"], "재시작 후 로컬 작업을 다시 대기열에 등록했습니다")
            elif t["phase"] == "submitting" and not t["external_job_id"]:
                # 제출 도중 종료 → 외부에 요청이 접수됐는지 알 수 없으므로 자동 재제출하지 않는다 (중복 방지)
                self.set_status(t["id"], "failed", phase="", error_kind="interrupted",
                                error="제출 중 프로그램이 종료되었습니다. 외부 서비스에서 결과를 확인한 뒤 재시도하세요.")
            elif t["external_job_id"]:
                db().log(t["id"], f"재시작 후 상태 조회를 재개합니다 (job {t['external_job_id']})")
        log.info("복구 완료: 활성 작업 %d건", len(rows))

    # ---- 메인 루프 ----
    async def run(self) -> None:
        self.recover()
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception:  # noqa: BLE001
                log.error("queue tick 오류\n%s", traceback.format_exc())
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()

    async def _tick(self) -> None:
        limit = int(db().get_setting("max_concurrency", 2) or 2)
        loop = asyncio.get_running_loop()
        active = db().all("SELECT t.*, g.external_job_id FROM tasks t LEFT JOIN generations g ON g.id=t.generation_id "
                          "WHERE t.status IN ('queued','submitted','processing') ORDER BY t.created_at")
        running = sum(1 for t in active if t["status"] in ("submitted", "processing") or t["id"] in self._inflight)
        stamp = now()
        for t in active:
            if t["id"] in self._inflight:
                continue
            if t["status"] == "queued":
                if running >= limit or (t["next_run_at"] and t["next_run_at"] > stamp):
                    continue
                running += 1
                self._inflight.add(t["id"])
                loop.create_task(self._guard(t["id"], self._submit, t))
            elif t["external_job_id"]:
                if loop.time() - self._last_poll.get(t["id"], 0) < POLL_INTERVAL:
                    continue
                self._last_poll[t["id"]] = loop.time()
                self._inflight.add(t["id"])
                loop.create_task(self._guard(t["id"], self._poll, t))

    async def _guard(self, task_id: str, fn, t: dict) -> None:
        try:
            await asyncio.to_thread(fn, t)
        except ProviderError as e:
            self._handle_error(task_id, e)
        except fm.FileValidationError as e:
            self._handle_error(task_id, ProviderError(str(e), "service"))
        except Exception as e:  # noqa: BLE001
            log.error("작업 %s 처리 오류\n%s", task_id, traceback.format_exc())
            self._handle_error(task_id, ProviderError(f"내부 오류: {e}", "service"))
        finally:
            self._inflight.discard(task_id)

    def _is_cancelled(self, task_id: str) -> bool:
        return db().scalar("SELECT status FROM tasks WHERE id=?", (task_id,)) == "cancelled"

    # ---- 제출 ----
    def _submit(self, t: dict) -> None:
        gen = db().one("SELECT * FROM generations WHERE id=?", (t["generation_id"],))
        attempts = t["attempts"] + 1
        if t["kind"] in self._local_handlers:
            db().update("tasks", t["id"], {"attempts": attempts})
            self.set_status(t["id"], "processing", phase="running", progress=0)
            self._local_handlers[t["kind"]](t, gen, lambda p: self._progress(t["id"], p))
            if not self._is_cancelled(t["id"]):
                self.set_status(t["id"], "completed", phase="", progress=1.0, error=None, error_kind=None)
            return

        db().update("tasks", t["id"], {"phase": "submitting", "attempts": attempts, "updated_at": now()})
        provider = manager.instance(gen["provider_id"])
        opts = gen.get("options") or {}
        if gen["kind"] == "image":
            refs = [p for p in (paths().abs(r) for r in opts.get("references", [])) if p and p.exists()]
            job_id = provider.submit_image(gen["prompt"], opts, refs or None)
        else:
            img = paths().abs(opts.get("image")) if opts.get("image") else None
            job_id = provider.submit_video(gen["prompt"], img, opts)
        db().update("generations", gen["id"], {"external_job_id": job_id})
        db().log(t["id"], f"외부 작업 접수: {job_id} (provider={gen['provider_kind']}, 시도 {attempts})")
        if self._is_cancelled(t["id"]):
            return
        self.set_status(t["id"], "submitted", phase="", progress=0.05)

    def _progress(self, task_id: str, p: float) -> None:
        db().update("tasks", task_id, {"progress": round(p, 3), "updated_at": now()})
        events.emit("task_progress", id=task_id, progress=p)

    # ---- 상태 조회 / 완료 처리 ----
    def _poll(self, t: dict) -> None:
        gen = db().one("SELECT * FROM generations WHERE id=?", (t["generation_id"],))
        provider = manager.instance(gen["provider_id"])
        st = provider.get_status(gen["external_job_id"])
        if self._is_cancelled(t["id"]):
            return
        if st.state in ("submitted", "processing"):
            if t["status"] != "processing" or abs((t["progress"] or 0) - st.progress) > 0.04:
                self.set_status(t["id"], "processing", progress=round(st.progress, 3))
            return
        if st.state == "failed":
            raise ProviderError(st.message or "생성 실패", st.error_kind or "service")
        # completed → 다운로드 → 검증 → 프로젝트 반영
        self._finalize(t, gen, provider)

    def _finalize(self, t: dict, gen: dict, provider) -> None:
        shot = db().one("SELECT * FROM shots WHERE id=?", (gen["shot_id"],)) if gen["shot_id"] else None
        project = db().one("SELECT * FROM projects WHERE id=?", (gen["project_id"],))
        kind = gen["kind"]
        if shot:
            scene = db().one("SELECT * FROM scenes WHERE id=?", (shot["scene_id"],))
            folder = fm.scene_dir(project, scene, "images" if kind == "image" else "videos")
            dest, version = fm.next_version_path(folder, f"shot_{shot['shot_number']:02d}",
                                                 ".png" if kind == "image" else ".mp4")
        else:  # 캐릭터 참조 이미지 등
            folder = fm.project_dir(project) / "characters" / "references"
            folder.mkdir(parents=True, exist_ok=True)
            stem = (gen.get("options") or {}).get("file_stem", "generated")
            dest, version = fm.next_version_path(folder, stem, ".png")
        self.set_status(t["id"], "processing", phase="downloading", progress=0.97)
        files = provider.download_result(gen["external_job_id"], dest)
        rels = []
        for f in files:
            fm.validate_media(f, kind)
            fm.register_asset(project["id"], f, kind, shot["id"] if shot else None, gen["id"], version)
            rels.append(paths().rel(f))
        db().update("generations", gen["id"], {"result_paths": rels})
        if shot and rels:
            col, approved_col = ("image_path", "image_approved") if kind == "image" else ("video_path", "video_approved")
            # 승인된 결과는 덮어쓰지 않는다: 새 결과는 후보(media_assets)로만 남는다.
            if not shot[approved_col]:
                db().update("shots", shot["id"], {col: rels[0], "status": f"{kind}_ready", "updated_at": now()})
            else:
                db().log(t["id"], "승인된 결과가 있어 새 결과는 후보로만 저장했습니다")
            events.emit("shot", id=shot["id"], scene_id=shot["scene_id"])
        opts = gen.get("options") or {}
        if opts.get("character_id") and rels:
            from api.characters import attach_reference  # 순환 import 방지
            attach_reference(opts["character_id"], rels[0])
        self.set_status(t["id"], "completed", phase="", progress=1.0, error=None, error_kind=None)

    # ---- 오류 처리 ----
    def _handle_error(self, task_id: str, e: ProviderError) -> None:
        t = db().one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not t or t["status"] == "cancelled":
            return
        if e.retryable and t["attempts"] < t["max_attempts"]:
            delay = 10 * (2 ** (t["attempts"] - 1))
            db().update("generations", t["generation_id"], {"external_job_id": None})
            self.set_status(task_id, "queued", phase="", error=str(e)[:1000], error_kind=e.kind,
                            next_run_at=_later(delay))
            db().log(task_id, f"{delay}초 후 재시도 예정 ({t['attempts']}/{t['max_attempts']})", "warn")
        else:
            self.set_status(task_id, "failed", phase="", error=str(e)[:1000], error_kind=e.kind)
            if t["shot_id"]:
                db().update("shots", t["shot_id"], {"status": "failed", "updated_at": now()})
                events.emit("shot", id=t["shot_id"])

    # ---- 사용자 조작 ----
    def cancel(self, task_id: str) -> None:
        t = db().one("SELECT status FROM tasks WHERE id=?", (task_id,))
        if t and t["status"] in ACTIVE:
            self.set_status(task_id, "cancelled", phase="")

    def retry(self, task_id: str) -> None:
        t = db().one("SELECT status FROM tasks WHERE id=?", (task_id,))
        if t and t["status"] in ("failed", "cancelled"):
            db().update("generations", db().scalar("SELECT generation_id FROM tasks WHERE id=?", (task_id,)),
                        {"external_job_id": None})
            self.set_status(task_id, "queued", phase="", attempts=0, error=None, error_kind=None,
                            next_run_at=None, progress=0)


queue = TaskQueue()
