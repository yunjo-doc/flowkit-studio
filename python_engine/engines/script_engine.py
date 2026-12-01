"""script_engine — 대본 분석: 원문 보존, 장면 분할, 등장인물·대사 추출 (규칙 기반).

지원하는 장면 머리말 예:
  S#1. 마을 입구 / 아침      씬 3 - 카페 (밤)       #2 학교 복도
  INT. CAFE - NIGHT          EXT. VILLAGE ROAD - DAY  [장면 4] 옥상, 저녁
머리말이 없으면 빈 줄로 구분된 문단 묶음을 장면 후보로 사용한다.
"""
from __future__ import annotations

import re
from collections import Counter, OrderedDict

HEADING = re.compile(
    r"^\s*(?:"
    r"(?:S\s*#|씬|신|장면|scene|SCENE|Scene)\s*\.?\s*(?P<n1>\d+)(?![\d초분])"
    r"|#\s*(?P<n2>\d+)(?![\d초분년월일시%~])"
    r"|\[\s*(?:장면|씬|S#)?\s*(?P<n3>\d+)\s*\]"
    r"|(?P<intext>INT\.|EXT\.|INT/EXT\.|I/E\.)"
    r")\s*[.:)\-–]?\s*(?P<rest>.*)$"
)

TIME_WORDS = OrderedDict([
    ("새벽", "dawn"), ("아침", "morning"), ("오전", "morning"), ("낮", "day"), ("오후", "afternoon"),
    ("해질녘", "sunset"), ("석양", "sunset"), ("저녁", "evening"), ("밤", "night"), ("심야", "late night"),
    ("DAWN", "dawn"), ("MORNING", "morning"), ("DAY", "day"), ("AFTERNOON", "afternoon"),
    ("SUNSET", "sunset"), ("DUSK", "dusk"), ("EVENING", "evening"), ("NIGHT", "night"),
])

# 시간 구간 머리말: "0~5초 | 오프닝", "**5\~12초 | 문제 제기**", "[00:00-00:05] 오프닝"
TIMECODE_SEC = re.compile(r"^\[?\s*(?P<a>\d{1,3})\s*초?\s*[~\-–〜]\s*(?P<b>\d{1,3})\s*초\s*\]?\s*[|｜:\-–/]?\s*(?P<rest>.*)$")
TIMECODE_MMSS = re.compile(r"^\[?\s*(?P<am>\d{1,2}):(?P<as>\d{2})\s*[~\-–〜]\s*(?P<bm>\d{1,2}):(?P<bs>\d{2})\s*\]?\s*[|｜:\-–/]?\s*(?P<rest>.*)$")

# "민수: 대사", "민수 : 대사", "민수(V.O.): 대사", "MINSU: line"
DIALOGUE = re.compile(r"^\s*(?P<name>[가-힣A-Za-z][가-힣A-Za-z0-9 ]{0,11}?)\s*(?:\((?P<note>[^)]{1,20})\))?\s*[:：]\s*(?P<line>.+)$")
# "내레이션:" 처럼 라벨만 있고 내용이 다음 줄에 오는 경우
LABEL_ONLY = re.compile(r"^\s*(?P<name>[가-힣A-Za-z][가-힣A-Za-z0-9 ]{0,11}?)\s*(?:\((?P<note>[^)]{1,20})\))?\s*[:：]\s*$")
NOT_NAMES = {"장소", "시간", "배경", "지문", "효과음", "SFX", "BGM", "음악", "참고", "메모", "NOTE", "BG", "구성", "분위기",
             "스타일", "톤", "길이", "목적", "타깃", "대상", "장면", "화면", "영상", "컷", "http", "https"}
NARRATION_NAMES = {"내레이션", "나레이션", "NARRATION", "NA", "N", "VO", "V.O.", "성우", "해설"}
CAPTION_NAMES = {"화면 자막", "화면자막", "자막", "캡션", "텍스트", "타이틀", "CG", "슈퍼", "SUPER", "CAPTION", "TITLE", "온스크린"}

# 링크 텍스트 안의 이스케이프된 대괄호(\[포토\])도 허용
MD_LINK = re.compile(r"!?\[(?P<text>(?:\\.|[^\]\\])*)\]\((?P<url>[^)\s]+)[^)]*\)")
URL = re.compile(r"https?://\S+")
MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!~|>])")


def clean_line(line: str) -> str:
    """마크다운 기호·이스케이프·URL 을 걷어 낸 본문."""
    s = MD_LINK.sub(lambda m: m.group("text"), line.strip())
    s = MD_ESCAPE.sub(r"\1", s)
    s = URL.sub("", s)
    s = re.sub(r"^#{1,6}\s*", "", s)
    s = re.sub(r"^(?:>\s*|[-*•]\s+|\d+\.\s+)", "", s)
    s = s.replace("**", "").replace("__", "")
    return re.sub(r"\s{2,}", " ", s).strip()


def link_only(line: str) -> str | None:
    """줄 전체가 링크(참고 이미지)이면 참고 제목을 돌려준다."""
    s = line.strip()
    m = MD_LINK.fullmatch(s)
    if not m and not URL.fullmatch(s):
        return None
    title = MD_ESCAPE.sub(r"\1", m.group("text") if m else "").strip()
    title = re.sub(r"\[[^\]]*\]", "", title)                      # [포토]
    title = re.split(r"\s+[|｜]\s+|\s+[-–—]\s+", title)[0]           # 출처 꼬리 제거
    title = re.sub(r"[‘’“”«»]", "", title).strip(" '\"")
    if not title or re.fullmatch(r"[\w.-]+\.(?:com|net|org|kr|co\.kr|io)", title, re.I):
        return ""
    return title


def _timecode(cleaned: str) -> tuple[float, float, str] | None:
    if len(cleaned) > 60:
        return None
    m = TIMECODE_SEC.match(cleaned)
    if m:
        return float(m.group("a")), float(m.group("b")), m.group("rest").strip()
    m = TIMECODE_MMSS.match(cleaned)
    if m:
        a = int(m.group("am")) * 60 + int(m.group("as"))
        b = int(m.group("bm")) * 60 + int(m.group("bs"))
        return float(a), float(b), m.group("rest").strip()
    return None


def _parse_heading(rest: str) -> tuple[str, str, str]:
    """머리말 나머지 부분에서 (제목/장소, 시간대, 원문)를 뽑는다."""
    text = rest.strip()
    time_of_day = ""
    for word, en in TIME_WORDS.items():
        if re.search(rf"(?<![가-힣A-Za-z]){re.escape(word)}(?![가-힣A-Za-z])", text, re.I if word.isascii() else 0):
            time_of_day = word if not word.isascii() else en
            break
    location = re.split(r"\s*[/\-–|,(]\s*", text)[0].strip(" .") if text else ""
    return location, time_of_day, text


def _new_scene(heading: str, location: str = "", tod: str = "", title: str = "", duration: float = 0) -> dict:
    return {"heading": heading, "location": location, "time_of_day": tod, "title": title,
            "duration_hint": duration, "lines": []}


def split_scenes(text: str, skipped: list[str] | None = None) -> list[dict]:
    """장면 머리말(S#·INT.·시간 구간)로 나눈다. 머리말 뒤에 나오는 마크다운 제목(## 전체 내레이션 등)은
    부록으로 보고 장면에서 제외한다. 머리말 직전의 참고 이미지 링크는 다음 장면의 참고로 붙인다."""
    lines = text.replace("\r\n", "\n").split("\n")
    scenes: list[dict] = []
    current: dict | None = None
    pending_refs: list[str] = []
    in_appendix = False
    for line in lines:
        raw = line.strip()
        cleaned = clean_line(raw)
        tc = _timecode(cleaned) if cleaned else None
        m = None if tc else HEADING.match(re.sub(r"\*\*|__", "", raw).replace("\\", ""))
        if tc or (m and len(raw) <= 80):
            if current:
                scenes.append(current)
            if tc:
                a, b, rest = tc
                location, tod, _ = _parse_heading(rest) if rest else ("", "", "")
                current = _new_scene(cleaned, "", tod, rest or f"{int(a)}~{int(b)}초", max(0.0, b - a))
            else:
                location, tod, title = _parse_heading(m.group("rest") or "")
                current = _new_scene(cleaned, location, tod, title or location)
            current["lines"].extend(pending_refs)
            pending_refs = []
            in_appendix = False
            continue
        if link_only(raw) is not None:
            pending_refs.append(raw)
            continue
        if raw.startswith("#") and cleaned and any(s["heading"] for s in scenes + ([current] if current else [])):
            # 장면 뒤의 마크다운 제목 → 부록 (전체 내레이션, 마지막 화면 정보 등)
            if current:
                scenes.append(current)
                current = None
            in_appendix = True
            pending_refs = []
            if skipped is not None:
                skipped.append(cleaned)
            continue
        if in_appendix:
            continue
        if current is None:
            current = _new_scene("")
        if raw:
            current["lines"].extend(pending_refs)
            pending_refs = []
        current["lines"].append(line)
    if current:
        scenes.append(current)

    has_headings = any(s["heading"] for s in scenes)
    if not has_headings:
        # 머리말이 없으면 빈 줄(문단)을 기준으로 나눈다.
        blocks = [b.strip() for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
        scenes = [{**_new_scene(""), "lines": b.split("\n")} for b in blocks]
    else:
        # 첫 머리말 이전의 서문(제목·로그라인 등)은 장면에서 제외
        scenes = [s for s in scenes if s["heading"]]
    return scenes


def parse_lines(lines: list[str]) -> tuple[list[dict], list[str]]:
    """장면 본문을 (비트 목록, 등장인물)로 변환.
    비트: {type: action|dialogue|narration|caption|ref, ...}"""
    beats, names = [], []
    label: tuple[str, str] | None = None   # 라벨만 있는 줄 다음에 오는 내용용

    def add(name: str, note: str, text: str) -> None:
        text = text.strip().strip("\"'“”‘’「」『』 ").strip()
        if not text:
            return
        key = name.strip()
        if key.upper() in NARRATION_NAMES or key in NARRATION_NAMES:
            beats.append({"type": "narration", "text": text})
        elif key in CAPTION_NAMES or key.upper() in CAPTION_NAMES:
            beats.append({"type": "caption", "text": text})
        elif key in NOT_NAMES or key.lower() in NOT_NAMES:
            beats.append({"type": "action", "text": f"{key}: {text}"})
        else:
            beats.append({"type": "dialogue", "character": key, "note": note, "text": text})
            names.append(key)

    for raw in lines:
        if not raw.strip():
            continue
        ref = link_only(raw)
        if ref is not None:
            if ref:
                beats.append({"type": "ref", "text": ref})
            continue
        line = clean_line(raw)
        if not line:
            continue
        lm = LABEL_ONLY.match(line)
        if lm:
            label = (lm.group("name").strip(), lm.group("note") or "")
            continue
        if label:
            add(label[0], label[1], line)
            label = None
            continue
        m = DIALOGUE.match(line)
        if m:
            add(m.group("name"), m.group("note") or "", m.group("line"))
        else:
            beats.append({"type": "action", "text": line.strip("()（） ")})
    return beats, names


def _summary(beats: list[dict], limit: int = 120) -> str:
    actions = [b["text"] for b in beats if b["type"] == "action"]
    base = " ".join(actions) if actions else " ".join(b["text"] for b in beats if b["type"] != "ref")
    return base[:limit] + ("…" if len(base) > limit else "")


def analyze(text: str) -> dict:
    skipped: list[str] = []
    raw_scenes = split_scenes(text, skipped)
    scenes, all_names = [], Counter()
    first_seen: dict[str, int] = {}
    for i, s in enumerate(raw_scenes, start=1):
        beats, names = parse_lines(s["lines"])
        if not [b for b in beats if b["type"] != "ref"] and not s["heading"]:
            continue
        # 지문에 등장하는 기존 인물 이름도 장면 인물로 포함
        for n in names:
            all_names[n] += 1
            first_seen.setdefault(n, i)
        refs = [b["text"] for b in beats if b["type"] == "ref"]
        scenes.append({
            "number": len(scenes) + 1, "heading": s["heading"], "title": s["title"] or f"장면 {len(scenes) + 1}",
            "location": s["location"], "time_of_day": s["time_of_day"],
            "beats": beats, "visual_refs": refs, "duration_hint": s.get("duration_hint", 0),
            "characters": list(OrderedDict.fromkeys(names)),
            "source_text": "\n".join(l for l in s["lines"]).strip(),
            # 참고 이미지 제목은 웹 페이지 제목이라 장소로 쓰지 않고 요약에 힌트로만 남긴다
            "summary": _summary(beats) + (f" [참고 이미지: {' / '.join(refs)}]" if refs else ""),
        })
    if skipped:
        _skipped_note = f"장면 뒤의 부록 섹션은 장면에서 제외했습니다: {', '.join(skipped[:5])}"
    else:
        _skipped_note = ""

    known = list(all_names.keys())
    for sc in scenes:
        for b in sc["beats"]:
            if b["type"] == "action":
                for n in known:
                    if n in b["text"] and n not in sc["characters"]:
                        sc["characters"].append(n)
                        all_names[n] += 1

    characters = [{"name": n, "appearances": c, "first_scene": first_seen.get(n, 0),
                   "lines": sum(1 for sc in scenes for b in sc["beats"]
                                if b["type"] == "dialogue" and b.get("character") == n)}
                  for n, c in all_names.most_common()]
    total_chars = len(text)
    return {
        "stats": {"length": total_chars, "scenes": len(scenes), "characters": len(characters),
                  "dialogue_lines": sum(1 for sc in scenes for b in sc["beats"] if b["type"] == "dialogue")},
        "summary": " / ".join(sc["summary"] for sc in scenes[:3])[:300],
        "characters": characters,
        "scenes": scenes,
        "warnings": ([_skipped_note] if _skipped_note else []) + _warnings(scenes),
    }


def _warnings(scenes: list[dict]) -> list[str]:
    w = []
    if not scenes:
        w.append("장면을 찾지 못했습니다. 'S#1. 장소 / 시간' 형식의 머리말을 사용하면 정확도가 높아집니다.")
    for sc in scenes:
        if not sc["location"] and not sc.get("duration_hint"):
            w.append(f"장면 {sc['number']}: 장소 정보가 없습니다.")
        if len(sc["beats"]) > 25:
            w.append(f"장면 {sc['number']}: 비트가 {len(sc['beats'])}개로 많습니다. 장면 분할을 검토하세요.")
    return w[:20]
