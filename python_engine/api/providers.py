"""AI 엔진 관리 — Provider 설정, 비밀정보, 연결 테스트, 사용량."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.common import get_or_404, patch_dict
from providers import manager
from providers.base import ProviderError
from schemas.models import DefaultsIn, ProviderIn, ProviderPatch, SecretIn
from storage import secrets
from storage.database import db, new_id, now

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("/types")
def types():
    return manager.provider_types()


@router.get("")
def list_all():
    rows = manager.list_providers()
    usage = {r["provider_id"]: r for r in db().all(
        "SELECT g.provider_id, COUNT(*) AS total, SUM(CASE WHEN t.status='completed' THEN 1 ELSE 0 END) AS completed, "
        "SUM(CASE WHEN t.status='failed' THEN 1 ELSE 0 END) AS failed FROM generations g "
        "LEFT JOIN tasks t ON t.generation_id=g.id GROUP BY g.provider_id")}
    for r in rows:
        r["usage"] = usage.get(r["id"], {"total": 0, "completed": 0, "failed": 0})
    return {"providers": rows, "defaults": {"image": db().get_setting("default_image_provider"),
                                            "video": db().get_setting("default_video_provider")},
            "secure_store": secrets.available()}


@router.post("")
def create(body: ProviderIn):
    if body.kind not in manager.REGISTRY:
        raise HTTPException(400, f"알 수 없는 Provider 종류: {body.kind}")
    pid = new_id("prov_")
    config = {**manager.default_config(body.kind), **body.config}
    supported = manager.REGISTRY[body.kind][1].capabilities
    caps = ",".join(c for c in (body.capabilities or "").split(",") if c in supported) or ",".join(supported)
    body.capabilities = caps
    db().insert("providers", {"id": pid, "kind": body.kind, "name": body.name, "capabilities": body.capabilities,
                              "config": config, "enabled": body.enabled, "created_at": now(), "updated_at": now()})
    # 기본 엔진이 테스트용 Mock 이면 새로 추가한 실제 Provider 를 기본으로 지정한다
    became_default = []
    if body.kind != "mock" and body.enabled:
        for cap in ("image", "video"):
            if cap not in (body.capabilities or ""):
                continue
            cur = db().get_setting(f"default_{cap}_provider")
            row = db().one("SELECT kind FROM providers WHERE id=?", (cur,)) if cur else None
            if not row or row["kind"] == "mock":
                db().set_setting(f"default_{cap}_provider", pid)
                became_default.append(cap)
    return {**get_or_404("providers", pid), "became_default": became_default}


@router.patch("/{provider_id}")
def update(provider_id: str, body: ProviderPatch):
    row = get_or_404("providers", provider_id, "Provider")
    data = patch_dict(body)
    if "config" in data:
        data["config"] = {**(row.get("config") or {}), **data["config"]}
    db().update("providers", provider_id, {**data, "updated_at": now()})
    return get_or_404("providers", provider_id)


@router.delete("/{provider_id}")
def delete(provider_id: str):
    row = get_or_404("providers", provider_id, "Provider")
    secrets.delete_secret(row.get("secret_ref"))
    db().execute("DELETE FROM providers WHERE id=?", (provider_id,))
    return {"ok": True}


@router.put("/{provider_id}/secret")
def set_secret(provider_id: str, body: SecretIn):
    """인증정보는 Windows 자격 증명 관리자에 저장하고 DB에는 참조 키만 남긴다. 로그에 기록하지 않는다."""
    get_or_404("providers", provider_id, "Provider")
    ref = f"provider:{provider_id}"
    try:
        secrets.set_secret(ref, body.value)
    except RuntimeError as e:
        raise HTTPException(500, str(e)) from e
    db().update("providers", provider_id, {"secret_ref": ref, "updated_at": now()})
    return {"ok": True, "masked": secrets.mask(body.value)}


@router.delete("/{provider_id}/secret")
def clear_secret(provider_id: str):
    row = get_or_404("providers", provider_id, "Provider")
    secrets.delete_secret(row.get("secret_ref"))
    db().update("providers", provider_id, {"secret_ref": None, "updated_at": now()})
    return {"ok": True}


@router.post("/{provider_id}/test")
def test(provider_id: str):
    try:
        return manager.instance(provider_id).test_connection()
    except ProviderError as e:
        return {"ok": False, "message": str(e)}


@router.put("/defaults")
def set_defaults(body: DefaultsIn):
    if body.image:
        manager.resolve("image", body.image)
        db().set_setting("default_image_provider", body.image)
    if body.video:
        manager.resolve("video", body.video)
        db().set_setting("default_video_provider", body.video)
    return {"image": db().get_setting("default_image_provider"), "video": db().get_setting("default_video_provider")}
