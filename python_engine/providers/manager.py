"""provider_manager — Provider 등록·선택·인스턴스 생성 (엔진 교체 가능 구조)."""
from __future__ import annotations

from dataclasses import asdict

from config import paths
from providers import dreamina_cli, gemini, mock, modelark, openai_compat, openai_images
from providers.base import BaseProvider, ProviderError
from storage import secrets
from storage.database import db, new_id, now

REGISTRY = {
    "mock": (mock.MockProvider, mock.INFO),
    "dreamina_cli": (dreamina_cli.DreaminaCliProvider, dreamina_cli.INFO),
    "openai_compat": (openai_compat.OpenAICompatProvider, openai_compat.INFO),
    "gemini": (gemini.GeminiProvider, gemini.INFO),
    "openai": (openai_images.OpenAIImageProvider, openai_images.INFO),
    "modelark": (modelark.ModelArkProvider, modelark.INFO),
}

_instances: dict[str, tuple[str, BaseProvider]] = {}


def provider_types() -> list[dict]:
    return [asdict(info) for _, info in REGISTRY.values()]


def default_config(kind: str) -> dict:
    return {f["key"]: f.get("default") for f in REGISTRY[kind][1].config_schema}


def seed_defaults() -> None:
    if db().scalar("SELECT COUNT(*) FROM providers") == 0:
        pid = new_id("prov_")
        db().insert("providers", {"id": pid, "kind": "mock", "name": "Mock (로컬 테스트)",
                                  "capabilities": "image,video", "config": default_config("mock"),
                                  "enabled": 1, "created_at": now(), "updated_at": now()})
        db().set_setting("default_image_provider", pid)
        db().set_setting("default_video_provider", pid)


def list_providers() -> list[dict]:
    rows = db().all("SELECT * FROM providers ORDER BY created_at")
    for r in rows:
        r["has_secret"] = bool(secrets.get_secret(r.get("secret_ref")))
    return rows


def get_row(provider_id: str) -> dict:
    row = db().one("SELECT * FROM providers WHERE id = ?", (provider_id,))
    if not row:
        raise ProviderError(f"Provider를 찾을 수 없습니다: {provider_id}", "invalid")
    return row


def instance(provider_id: str) -> BaseProvider:
    row = get_row(provider_id)
    stamp = row["updated_at"] or ""
    cached = _instances.get(provider_id)
    if cached and cached[0] == stamp:
        return cached[1]
    cls, _ = REGISTRY[row["kind"]]
    inst = cls(provider_id, row.get("config") or {}, secrets.get_secret(row.get("secret_ref")),
               paths().cache / "providers" / provider_id)
    _instances[provider_id] = (stamp, inst)
    return inst


def resolve(kind: str, provider_id: str | None) -> str:
    """요청에 Provider 지정이 없으면 기본 Provider를 사용한다."""
    pid = provider_id or db().get_setting(f"default_{kind}_provider")
    if not pid:
        raise ProviderError(f"기본 {kind} Provider가 설정되지 않았습니다", "invalid")
    row = get_row(pid)
    if not row["enabled"]:
        raise ProviderError(f"비활성화된 Provider입니다: {row['name']}", "invalid")
    if kind not in (row.get("capabilities") or ""):
        raise ProviderError(f"{row['name']}은(는) {kind} 생성을 지원하지 않습니다", "invalid")
    return pid
