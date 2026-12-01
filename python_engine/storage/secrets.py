"""비밀정보 저장소. Windows 자격 증명 관리자(keyring)를 사용하며 DB에는 참조 키만 저장한다."""
from __future__ import annotations

SERVICE = "FlowKitStudio"

try:
    import keyring  # type: ignore
    from keyring.errors import KeyringError  # type: ignore
except Exception:  # pragma: no cover
    keyring = None
    KeyringError = Exception


def available() -> bool:
    if keyring is None:
        return False
    try:
        kr = keyring.get_keyring()
        return "fail" not in type(kr).__module__.lower()
    except Exception:
        return False


def set_secret(ref: str, value: str) -> None:
    if not available():
        raise RuntimeError("안전한 자격 증명 저장소를 사용할 수 없습니다 (keyring 미설치 또는 백엔드 없음)")
    keyring.set_password(SERVICE, ref, value)


def get_secret(ref: str | None) -> str | None:
    if not ref or not available():
        return None
    try:
        return keyring.get_password(SERVICE, ref)
    except KeyringError:
        return None


def delete_secret(ref: str | None) -> None:
    if not ref or not available():
        return
    try:
        keyring.delete_password(SERVICE, ref)
    except Exception:
        pass


def mask(value: str | None) -> str:
    if not value:
        return ""
    return value[:3] + "•" * 6 + value[-2:] if len(value) > 8 else "•" * 8
