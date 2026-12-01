"""director_engine — 장면을 컷(shot)으로 나누고 카메라·구도·조명·동작 지시를 설계한다.

연출 규칙은 resources/presets/director.json 과 resources/skills/seedance-director/SKILL.md 를 따른다.
Director 는 연출안만 만들며 실제 생성 API 호출은 Provider 가 담당한다 (설계서 8장).
"""
from __future__ import annotations

import json
from functools import lru_cache

from config import RESOURCES_DIR


@lru_cache(maxsize=1)
def presets() -> dict:
    return json.loads((RESOURCES_DIR / "presets" / "director.json").read_text(encoding="utf-8"))


def normalize_time(tod: str) -> str:
    p = presets()
    return p["time_aliases"].get(tod, tod.lower() if tod else "")


def lighting_for(tod: str) -> str:
    lt = presets()["lighting_by_time"]
    return lt.get(normalize_time(tod), lt[""])


def detect_mood(text: str) -> dict | None:
    for m in presets()["moods"]:
        if any(k in text for k in m["keywords"]):
            return m
    return None


def _group_beats(beats: list[dict], max_shots: int) -> list[list[dict]]:
    """연속된 같은 인물의 대사와 지문+짧은 대사를 하나의 컷으로 묶는다."""
    groups: list[list[dict]] = []
    for b in beats:
        if b["type"] == "ref":
            continue
        if groups:
            last = groups[-1]
            prev = last[-1]
            same_speaker = b["type"] == "dialogue" and prev["type"] == "dialogue" \
                and prev.get("character") == b.get("character")
            reaction = b["type"] == "dialogue" and prev["type"] == "action" and len(last) == 1
            if same_speaker or reaction or b["type"] in ("narration", "caption"):
                last.append(b)
                continue
        groups.append([b])
    # 컷 수 제한: 가장 짧은 인접 그룹부터 병합
    while len(groups) > max_shots and len(groups) > 1:
        sizes = [sum(len(x["text"]) for x in g) for g in groups]
        i = min(range(len(groups) - 1), key=lambda k: sizes[k] + sizes[k + 1])
        groups[i:i + 2] = [groups[i] + groups[i + 1]]
    return groups


def _nearest_duration(sec: float, fallback: int) -> int:
    allowed = presets()["durations"]
    if sec <= 0:
        return fallback
    return min(allowed, key=lambda d: (abs(d - sec), -d))


def plan_shots(scene: dict, *, max_shots: int = 6, default_duration: int = 5, style: str = "cinematic") -> list[dict]:
    beats = [b for b in (scene.get("beats") or []) if b["type"] != "ref"] \
        or [{"type": "action", "text": scene.get("summary") or scene.get("title", "")}]
    groups = _group_beats(beats, max_shots)
    lighting = lighting_for(scene.get("time_of_day", ""))
    hint = float(scene.get("duration_hint") or 0)   # 시간 구간 대본(0~5초)의 길이
    shots = []
    for idx, g in enumerate(groups):
        text = " ".join(b["text"] for b in g)
        speakers = [b["character"] for b in g if b["type"] == "dialogue"]
        actions = [b["text"] for b in g if b["type"] == "action"]
        narration = " ".join(b["text"] for b in g if b["type"] == "narration")
        captions = [b["text"] for b in g if b["type"] == "caption"]
        # 자막 트랙: 화면 자막 → 내레이션 → 대사 순
        dialogue = "\n".join([f"자막: {c}" for c in captions] + ([f"내레이션: {narration}"] if narration else [])
                             + [f"{b['character']}: {b['text']}" for b in g if b["type"] == "dialogue"])
        mood = detect_mood(text)

        if idx == 0:
            composition, camera = "Wide Shot", "Slow Dolly In"
            if mood and mood["mood"] == "establishing":
                composition, camera = mood["composition"], mood["camera"]
        elif mood:
            composition, camera = mood["composition"], mood["camera"]
        elif speakers:
            composition = "Over-the-Shoulder" if len(set(speakers)) > 1 or idx % 2 == 0 else "Medium Close-Up"
            camera = "Static"
        else:
            composition, camera = "Medium Shot", "Slow Push In"
        if idx == len(groups) - 1 and len(groups) > 2 and not speakers:
            composition, camera = "Wide Shot", "Slow Pull Out"

        chars = list(dict.fromkeys(speakers + [c for c in scene.get("characters", []) if c in text]))
        talk_len = sum(len(b["text"]) for b in g if b["type"] == "dialogue")
        if hint:
            duration = _nearest_duration(hint / len(groups), default_duration)
        else:
            duration = 10 if talk_len > 60 and 10 in presets()["durations"] else default_duration
        if actions:
            action = " ".join(actions)
            if narration:
                action += f" (내레이션: {narration})"
        elif speakers:
            action = f"{', '.join(dict.fromkeys(speakers))} — 대사를 말하며 감정을 표현한다"
        else:
            # 지문이 없는 홍보·캠페인 대본: 장면 제목 + 내레이션/자막이 전하는 장면을 시각화
            purpose = scene.get("title") or ""
            body = narration or " ".join(captions) or text
            action = f"{purpose} — {body}" if purpose and purpose not in body else body
        shots.append({
            "shot_number": idx + 1, "duration": duration, "composition": composition, "camera": camera,
            "lighting": lighting, "action": action[:500], "dialogue": dialogue, "characters": chars,
            "mood": mood["mood"] if mood else "", "style_hint": mood["style"] if mood else "",
        })
    return shots


def transition_note(prev_shot: dict | None, shot: dict) -> str:
    """이전 컷과의 연결 지시 (연속성 검증에 사용)."""
    if not prev_shot:
        return "Opening shot of the scene."
    if prev_shot.get("composition") == shot.get("composition"):
        return "Vary framing from previous shot to avoid a jump cut."
    return f"Continues directly from previous {prev_shot.get('composition', 'shot').lower()}; keep screen direction consistent."
