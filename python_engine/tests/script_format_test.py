"""대본 형식 테스트: 시간 구간(0~5초 | 오프닝) + 마크다운 + 내레이션/화면 자막 라벨 + 참고 링크.

사용법: .venv\\Scripts\\python.exe tests\\script_format_test.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engines import director_engine as de  # noqa: E402
from engines import prompt_engine as pe  # noqa: E402
from engines import script_engine as se  # noqa: E402

PROMO = r"""행사 취지가 잘 전달되도록 **30초 홍보 영상**으로 구성했습니다.

# **30초 홍보 영상 대본**

[Lightwalk, Gangnam Transit Center - Some Studio](https://images.example.com/a?purpose=inline)

**0\~5초 | 오프닝**

내레이션:

"우리가 살아가는 도시, 그 안전은 땅속에서부터 시작됩니다."

화면 자막: 시민의 안전, 지하에서부터!

[‘정책 동향’ 패널토론 \[포토\] - 이투데이](https://images.example.com/b)

**5\~15초 | 행사 소개**

내레이션:

"전문가와 시민이 함께하는 포럼에 여러분을 초대합니다."

화면 자막: ESG서울포럼 | 지하안전포럼

## **전체 내레이션 (성우 녹음용)**

우리가 살아가는 도시, 그 안전은 땅속에서부터 시작됩니다.

# **ESG서울포럼**
"""


def main() -> None:
    a = se.analyze(PROMO)
    assert [s["title"] for s in a["scenes"]] == ["오프닝", "행사 소개"], [s["title"] for s in a["scenes"]]
    assert a["characters"] == [], a["characters"]           # 내레이션·화면 자막·https 는 인물이 아님
    assert any("부록" in w for w in a["warnings"]), a["warnings"]
    s1, s2 = a["scenes"]
    assert s1["visual_refs"] == ["Lightwalk, Gangnam Transit Center"], s1["visual_refs"]
    assert s2["visual_refs"] == ["정책 동향 패널토론"], s2["visual_refs"]
    assert s1["duration_hint"] == 5 and s2["duration_hint"] == 10

    shots = de.plan_shots(s1) + de.plan_shots(s2)
    assert [s["duration"] for s in shots] == [5, 10], [s["duration"] for s in shots]
    assert "자막: 시민의 안전, 지하에서부터!" in shots[0]["dialogue"]
    assert "내레이션: 우리가 살아가는 도시" in shots[0]["dialogue"]
    img = pe.compose(shots[0], s1, [])["image_prompt"]
    assert "땅속에서부터" in img and "no specific character" not in img and ".." not in img, img
    assert "**" not in img and "http" not in img, img
    print("✅ 대본 형식 테스트 통과 — 시간 구간·마크다운·내레이션/자막 라벨·참고 링크 처리")


if __name__ == "__main__":
    main()
