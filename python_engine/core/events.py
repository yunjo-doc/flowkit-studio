"""events — 상태 변경 이벤트 버스. UI는 /events?since=N 으로 폴링한다 (Go 브리지가 중계)."""
from __future__ import annotations

import threading
import time
from collections import deque

_lock = threading.Lock()
_seq = 0
_buf: deque[dict] = deque(maxlen=500)


def emit(etype: str, /, **data) -> None:
    global _seq
    with _lock:
        _seq += 1
        _buf.append({**data, "seq": _seq, "type": etype, "ts": time.time()})


def since(seq: int) -> dict:
    with _lock:
        events = [e for e in _buf if e["seq"] > seq]
        return {"seq": _seq, "events": events}
