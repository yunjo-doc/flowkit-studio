"""consistency_engine — 캐릭터·의상·배경 일관성 규칙 (설계서 7장).

프롬프트와 참조 이미지는 일관성을 높이는 수단일 뿐 완전한 동일성을 보장하지 않으므로
결과는 항상 사람이 확인·승인한다.
"""
from __future__ import annotations

import re

CLOTHING_WORDS = ["코트", "셔츠", "바지", "치마", "원피스", "재킷", "자켓", "정장", "교복", "모자", "후드", "드레스",
                  "티셔츠", "니트", "스웨터", "jacket", "coat", "shirt", "dress", "suit", "hoodie", "hat"]
HAIR_WORDS = ["머리", "헤어", "단발", "장발", "hair"]


def fixed_prompt(c: dict) -> str:
    """캐릭터 고정 프롬프트 — 모든 장면에서 같은 외모·의상을 유지하도록 지시한다."""
    who = " ".join(x for x in [c.get("age", ""), c.get("gender", "")] if x).strip()
    lines = [f"CHARACTER ID: {c['code']}",
             f"{c['name']}" + (f", {who}" if who else "") + "."]
    if c.get("face"):
        lines.append(f"Face: {c['face']}.")
    if c.get("hair"):
        lines.append(f"Hair: {c['hair']}.")
    if c.get("body"):
        lines.append(f"Body: {c['body']}.")
    if c.get("outfit"):
        lines.append(f"Wearing the same {c['outfit']} in every scene.")
    if c.get("extra"):
        lines.append(c["extra"].rstrip(".") + ".")
    lines.append("Maintain the same facial identity, hairstyle, body proportions and wardrobe throughout all scenes. "
                 "Do not redesign the character.")
    return "\n".join(lines)


def short_descriptor(c: dict) -> str:
    """이미지 프롬프트 안에 넣는 짧은 인물 묘사."""
    parts = [c["name"]]
    for k in ("age", "gender"):
        if c.get(k):
            parts.append(c[k])
    desc = ", ".join(parts)
    details = "; ".join(x for x in [c.get("face"), c.get("hair"), c.get("outfit")] if x)
    return f"[{c['code']}] {desc}" + (f" — {details}" if details else "")


def match_characters(names: list[str], characters: list[dict]) -> tuple[list[dict], list[str]]:
    by_name = {c["name"]: c for c in characters}
    found, missing = [], []
    for n in names:
        c = by_name.get(n) or next((x for x in characters if x["code"] == n), None)
        if c:
            found.append(c)
        else:
            missing.append(n)
    return found, missing


def check_shot(shot: dict, characters: list[dict]) -> list[dict]:
    issues = []
    names = shot.get("characters") or []
    found, missing = match_characters(names, characters)
    for n in missing:
        issues.append({"level": "warn", "code": "char_unregistered",
                       "message": f"'{n}'은(는) 등록되지 않은 캐릭터입니다. 캐릭터 관리에서 프로필을 등록하세요."})
    for c in found:
        if not c.get("reference_path"):
            issues.append({"level": "warn", "code": "char_no_reference",
                           "message": f"{c['code']} {c['name']}: 참조 이미지가 없습니다."})
        if not c.get("approved"):
            issues.append({"level": "info", "code": "char_unapproved",
                           "message": f"{c['code']} {c['name']}: 프로필이 아직 승인되지 않았습니다."})
    text = " ".join([shot.get("action", ""), shot.get("image_prompt", ""), shot.get("video_prompt", "")])
    for c in found:
        outfit = (c.get("outfit") or "").lower()
        for w in CLOTHING_WORDS:
            if w.lower() in text.lower() and w.lower() not in outfit and outfit:
                issues.append({"level": "warn", "code": "outfit_conflict",
                               "message": f"'{w}' 언급이 {c['name']}의 고정 의상({c['outfit']})과 다를 수 있습니다."})
                break
        hair = (c.get("hair") or "").lower()
        if hair and re.search(r"(머리(를|가)?\s*(자르|묶|풀|염색))|haircut|dyed", text):
            issues.append({"level": "warn", "code": "hair_change",
                           "message": f"헤어 변화 지시가 있습니다. {c['name']}의 고정 헤어({c['hair']})와 확인하세요."})
    return issues
