"""엔진 전역 설정 및 경로 관리.

데이터 루트(기본 D:\\FlowKitStudio)는 부트스트랩 파일(%APPDATA%/FlowKitStudio/bootstrap.json)에
기록되어, 데이터 루트 자체를 옮겨도 다음 실행 때 찾을 수 있다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
REPO_ROOT = ENGINE_DIR.parent
RESOURCES_DIR = REPO_ROOT / "resources"

APP_NAME = "FlowKitStudio"
ENGINE_VERSION = "1.0.0"


def _bootstrap_file() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / APP_NAME / "bootstrap.json"


def default_data_root() -> Path:
    if os.name == "nt" and Path("D:/").exists():
        return Path("D:/FlowKitStudio")
    return Path.home() / "FlowKitStudio"


def load_bootstrap() -> dict:
    f = _bootstrap_file()
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def save_bootstrap(data: dict) -> None:
    f = _bootstrap_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@dataclass
class Paths:
    root: Path
    config: Path = field(init=False)
    logs: Path = field(init=False)
    projects: Path = field(init=False)
    database_dir: Path = field(init=False)
    db_file: Path = field(init=False)
    cache: Path = field(init=False)
    backups: Path = field(init=False)
    temp: Path = field(init=False)

    def __post_init__(self) -> None:
        self.config = self.root / "app" / "config"
        self.logs = self.root / "app" / "logs"
        self.projects = self.root / "projects"
        self.database_dir = self.root / "database"
        self.db_file = self.database_dir / "flowkit.db"
        self.cache = self.root / "cache"
        self.backups = self.root / "backups"
        self.temp = self.root / "temp"

    def ensure(self) -> None:
        for p in (self.config, self.logs, self.projects, self.database_dir,
                  self.cache, self.backups, self.temp):
            p.mkdir(parents=True, exist_ok=True)

    # 프로젝트 내부 경로는 데이터 루트 기준 상대 경로로 DB에 저장한다.
    def rel(self, p: Path | str) -> str:
        p = Path(p).resolve()
        try:
            return p.relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return p.as_posix()

    def abs(self, rel: str | None) -> Path | None:
        if not rel:
            return None
        p = Path(rel)
        return p if p.is_absolute() else (self.root / p)


_paths: Paths | None = None


def init_paths(data_root: str | None = None) -> Paths:
    global _paths
    root = data_root or os.environ.get("FLOWKIT_DATA_ROOT") or load_bootstrap().get("data_root")
    _paths = Paths(Path(root) if root else default_data_root())
    _paths.ensure()
    return _paths


def paths() -> Paths:
    if _paths is None:
        return init_paths()
    return _paths
