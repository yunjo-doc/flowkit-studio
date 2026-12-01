import { api, ProviderRow } from "../api";
import { useApp, useLoad } from "../store";

/** 기본 생성 엔진이 테스트용 Mock 이거나 API 키가 없으면 경고한다 (그라데이션 이미지만 나오는 이유를 알려 줌). */
export default function EngineNotice({ kinds }: { kinds: ("image" | "video")[] }) {
  const { go } = useApp();
  const [data] = useLoad(() => api.get<{ providers: ProviderRow[]; defaults: Record<string, string> }>("/providers"), [], false);
  if (!data) return null;
  const msgs: string[] = [];
  for (const k of kinds) {
    const p = data.providers.find((x) => x.id === data.defaults[k]);
    const label = k === "image" ? "이미지" : "영상";
    if (!p) msgs.push(`기본 ${label} 엔진이 지정되지 않았습니다.`);
    else if (p.kind === "mock") msgs.push(`기본 ${label} 엔진이 테스트용 Mock 입니다 — 프롬프트와 관계없이 단색 그라데이션 ${label}만 만들어집니다.`);
    else if (p.kind !== "dreamina_cli" && !p.has_secret) msgs.push(`기본 ${label} 엔진 '${p.name}'에 API 키가 저장되지 않았습니다.`);
  }
  if (!msgs.length) return null;
  return (
    <div className="banner warn row between gap">
      <div>{msgs.map((m) => <div key={m}>{m}</div>)}</div>
      <button className="small primary" onClick={() => go("providers")}>AI 엔진 관리에서 Gemini 연결 →</button>
    </div>
  );
}
