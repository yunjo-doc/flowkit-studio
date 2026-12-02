"""FlowKit Studio AI — Python Workflow Engine.

Go 브리지가 실행하며 127.0.0.1 임의 포트에 바인딩된다. 모든 요청은 세션 토큰(X-FlowKit-Token)을 요구한다.
준비가 끝나면 stdout 으로 `FLOWKIT_READY {"port": ..., "data_root": ...}` 한 줄을 출력한다.

개발용 단독 실행:
    python main.py --port 8765 --token devtoken
"""
from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import logging
import os
import socket
import sys
import threading
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import config
from storage.database import init_db

STATE: dict = {"port": 0, "token": "", "server": None}


class RedactFilter(logging.Filter):
    """로그에 토큰·비밀정보가 남지 않도록 마스킹한다."""

    def filter(self, record: logging.LogRecord) -> bool:
        tok = STATE.get("token")
        if tok:
            msg = record.getMessage()
            if tok in msg:
                record.msg, record.args = msg.replace(tok, "***"), ()
        return True


def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(config.paths().logs / "engine.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    for h in (fh, sh):
        h.addFilter(RedactFilter())
        root.addHandler(h)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from core.exporter import run_export
    from core.task_queue import queue
    from providers import manager
    from storage import file_manager as fm

    manager.seed_defaults()
    queue.register_local("export", run_export)
    from core.youtube import run_upload
    queue.register_local("youtube_upload", run_upload)
    worker = asyncio.create_task(queue.run())
    print("FLOWKIT_READY " + json.dumps({"port": STATE["port"], "data_root": str(config.paths().root)}), flush=True)
    logging.info("엔진 시작: 127.0.0.1:%s, 데이터 루트 %s", STATE["port"], config.paths().root)
    try:
        yield
    finally:
        queue.stop()
        try:
            await asyncio.wait_for(worker, timeout=5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        from storage.database import db
        if db().get_setting("auto_backup", True):
            try:
                fm.backup_database()
            except Exception:  # noqa: BLE001
                logging.exception("종료 시 백업 실패")
        logging.info("엔진 종료 — 작업 상태는 DB에 저장되어 다음 실행 때 복구됩니다")


def create_app() -> FastAPI:
    from api import characters, projects, prompts, providers, scripts, storyboard, system, tasks, youtube
    from core.orchestrator import PipelineError
    from providers.base import ProviderError

    app = FastAPI(title="FlowKit Studio Engine", version=config.ENGINE_VERSION, lifespan=lifespan,
                  docs_url="/docs" if os.environ.get("FLOWKIT_DOCS") else None, redoc_url=None)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        token = STATE["token"]
        if token and request.method != "OPTIONS":
            given = request.headers.get("x-flowkit-token", "")
            if not hmac.compare_digest(given, token):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(ProviderError)
    async def provider_error(_: Request, e: ProviderError):
        return JSONResponse({"detail": str(e), "kind": e.kind}, status_code=400)

    @app.exception_handler(PipelineError)
    async def pipeline_error(_: Request, e: PipelineError):
        return JSONResponse({"detail": str(e)}, status_code=e.code)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, e: Exception):
        logging.getLogger("flowkit.api").exception("처리되지 않은 오류: %s %s", request.method, request.url.path)
        return JSONResponse({"detail": f"내부 오류: {type(e).__name__}: {e}"}, status_code=500)

    for r in (projects.router, projects.dash, scripts.router, characters.router, storyboard.router, prompts.router,
              tasks.router, providers.router, system.router, youtube.router):
        app.include_router(r)
    return app


def watch_stdin() -> None:
    """부모(Go) 프로세스가 종료되어 stdin 이 닫히면 엔진도 정상 종료한다."""
    try:
        while sys.stdin.read(1):
            pass
    except Exception:  # noqa: BLE001
        pass
    srv = STATE.get("server")
    if srv:
        srv.should_exit = True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", default=None)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--watch-stdin", action="store_true")
    ap.add_argument("--no-auth", action="store_true", help="개발용: 토큰 검사 비활성화")
    args = ap.parse_args()

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        sys.exit("보안 정책: 엔진은 루프백 주소에만 바인딩할 수 있습니다")
    STATE["token"] = args.token or os.environ.pop("FLOWKIT_ENGINE_TOKEN", "")
    if not STATE["token"] and not args.no_auth:
        sys.exit("세션 토큰이 필요합니다 (--token 또는 FLOWKIT_ENGINE_TOKEN, 개발 시 --no-auth)")

    p = config.init_paths(args.data_root)
    setup_logging()
    init_db(p.db_file)

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) if os.name != "nt" else None
    sock.bind(("127.0.0.1", args.port))
    STATE["port"] = sock.getsockname()[1]

    server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning", lifespan="on"))
    STATE["server"] = server
    if args.watch_stdin:
        threading.Thread(target=watch_stdin, daemon=True).start()
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
