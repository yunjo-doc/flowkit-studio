"""prompt_engine — 7요소(Subject·Environment·Action·Camera·Lighting·Continuity·Negative) 기반
프롬프트 작성, 모델 최적화, 자동 검증 (설계서 8장)."""
from __future__ import annotations

from engines import consistency_engine as ce
from engines import director_engine as de

DEFAULT_NEGATIVE = ("extra people, duplicate characters, deformed hands, extra fingers, distorted face, "
                    "inconsistent outfit, changing hairstyle, text, watermark, logo, blurry, low quality")


def elements(shot: dict, scene: dict, characters: list[dict], prev_shot: dict | None, style: str) -> dict:
    found, _ = ce.match_characters(shot.get("characters") or [], characters)
    subject = "; ".join(ce.short_descriptor(c) for c in found) or "no specific character"
    env_parts = [scene.get("location") or "", scene.get("time_of_day") or ""]
    environment = ", ".join(p for p in env_parts if p) or "unspecified location"
    style_text = de.presets()["styles"].get(style, style or "")
    continuity = de.transition_note(prev_shot, shot)
    if found:
        continuity += " Keep " + ", ".join(f"{c['code']}'s face, hair and outfit" for c in found) + " identical to reference."
    return {
        "subject": subject,
        "environment": environment,
        "action": shot.get("action", ""),
        "camera": f"{shot.get('composition', '')}, {shot.get('camera', '')}".strip(", "),
        "lighting": shot.get("lighting") or de.lighting_for(scene.get("time_of_day", "")),
        "continuity": continuity,
        "negative": DEFAULT_NEGATIVE,
        "style": ", ".join(x for x in [style_text, shot.get("style_hint", "")] if x),
    }


def compose(shot: dict, scene: dict, characters: list[dict], prev_shot: dict | None = None,
            style: str = "cinematic", aspect_ratio: str = "16:9") -> dict:
    e = elements(shot, scene, characters, prev_shot, style)
    has_subject = e["subject"] != "no specific character"
    has_env = e["environment"] != "unspecified location"
    image_prompt = ". ".join(x for x in [
        f"{e['camera'].split(',')[0]} of {e['subject']}" if has_subject else e["camera"].split(",")[0],
        f"Setting: {e['environment']}" if has_env else "",
        f"Moment: {e['action'].rstrip('. ')}",
        f"Lighting: {e['lighting']}",
        e["style"],
        f"Aspect ratio {aspect_ratio}, highly detailed" + (", consistent character design" if has_subject else ""),
    ] if x) + "."
    video_prompt = " ".join(x for x in [
        f"Camera: {shot.get('camera') or 'Static'}, {shot.get('composition') or 'Medium Shot'}.",
        f"Action: {e['action'].rstrip('. ')}.",
        f"Subject: {e['subject']}." if has_subject else "",
        f"Setting: {e['environment']}." if has_env else "",
        f"Lighting: {e['lighting']}.",
        f"Continuity: {e['continuity']}",
        f"Duration about {int(shot.get('duration') or 5)} seconds, smooth natural motion, no sudden cuts.",
    ] if x)
    return {"image_prompt": image_prompt, "video_prompt": video_prompt, "negative_prompt": e["negative"],
            "elements": e}


def optimize(prompt: str, target: str = "seedance", kind: str = "video", max_len: int = 800) -> str:
    """모델별 최적화: 중복 문장 제거, 핵심 요소 우선 배치, 길이 제한."""
    sentences, seen = [], set()
    for s in [x.strip() for x in prompt.replace("\n", " ").split(".") if x.strip()]:
        key = s.lower()
        if key not in seen:
            seen.add(key)
            sentences.append(s)
    order = (["camera", "action", "subject", "lighting", "continuity", "duration"] if kind == "video"
             else ["shot", "of", "setting", "moment", "lighting"])

    def rank(s: str) -> int:
        low = s.lower()
        for i, k in enumerate(order):
            if low.startswith(k) or f" {k} " in low[:30]:
                return i
        return len(order)

    sentences.sort(key=rank)
    out = ". ".join(sentences) + "."
    if target == "seedance" and kind == "video":
        out = out.replace("Continuity:", "Keep consistent:")
    if len(out) > max_len:
        out = out[:max_len].rsplit(".", 1)[0] + "."
    return out


def validate(shot: dict, scene: dict, characters: list[dict], prev_shot: dict | None,
             prompt_versions: int, linked_generations: int) -> list[dict]:
    """설계서 8장 자동 검증 항목."""
    checks = []
    names = shot.get("characters") or []
    found, missing = ce.match_characters(names, characters)
    has_ref = all(c.get("reference_path") for c in found) and not missing
    checks.append({"id": "character", "label": "캐릭터 ID 및 참조 이미지가 지정되어 있는가?",
                   "ok": (not names) or (has_ref and all(c["code"] in (shot.get("image_prompt") or "") for c in found)),
                   "detail": "인물 없음" if not names else
                   ", ".join(f"{c['code']}{'' if c.get('reference_path') else '(참조 없음)'}" for c in found)
                   + (f" / 미등록: {', '.join(missing)}" if missing else "")})
    action_ok = len((shot.get("action") or "").strip()) >= 8
    camera_ok = bool(shot.get("camera")) and bool(shot.get("composition"))
    checks.append({"id": "specific", "label": "행동과 카메라 움직임이 구체적인가?", "ok": action_ok and camera_ok,
                   "detail": f"동작 {len(shot.get('action') or '')}자 / 카메라: {shot.get('camera') or '없음'} / "
                             f"구도: {shot.get('composition') or '없음'}"})
    cont_ok = True
    detail = "첫 컷"
    if prev_shot:
        same = prev_shot.get("composition") == shot.get("composition") and prev_shot.get("camera") == shot.get("camera")
        lost = set(prev_shot.get("characters") or []) - set(names)
        cont_ok = not same
        detail = ("이전 컷과 구도·카메라가 동일 (점프컷 위험)" if same else "구도 변화 있음") + \
                 (f" / 이전 컷 인물 퇴장: {', '.join(lost)}" if lost else "")
    checks.append({"id": "continuity", "label": "장면의 시작·끝과 이전 장면의 연결이 자연스러운가?", "ok": cont_ok,
                   "detail": detail})
    issues = [i for i in ce.check_shot(shot, characters) if i["code"] in ("outfit_conflict", "hair_change")]
    checks.append({"id": "contradiction", "label": "의상·헤어스타일·배경에 모순되는 지시가 없는가?", "ok": not issues,
                   "detail": " / ".join(i["message"] for i in issues) or "모순 없음"})
    checks.append({"id": "versioned", "label": "프롬프트 버전과 생성 결과가 연결되어 있는가?",
                   "ok": prompt_versions > 0 and (linked_generations > 0 or not shot.get("image_path")),
                   "detail": f"저장된 프롬프트 버전 {prompt_versions}개 / 연결된 생성 {linked_generations}건"})
    return checks
