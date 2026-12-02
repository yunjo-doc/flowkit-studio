import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useApp, useLoad } from "../store";
import { Busy, Field } from "../ui";

export interface YouTubeChannel { id: string; title: string; thumbnail?: string | null; custom_url?: string | null; connected: boolean }

export interface YouTubeStatus {
  client_configured: boolean;
  client_id: string;
  connected: boolean;
  channels: YouTubeChannel[];
  default_channel: string | null;
  channel: YouTubeChannel | null;
  auth: { status: "idle" | "waiting" | "connected" | "error"; error: string | null; url: string | null; channel?: YouTubeChannel | null };
  secure_store: boolean;
  categories: Record<string, string>;
  privacy: string[];
}

export interface YouTubeMeta {
  title: string;
  description: string;
  tags: string[] | string;
  privacy: string;
  category_id: string;
  made_for_kids: boolean;
  synthetic_media: boolean;
  notify_subscribers: boolean;
  publish_at: string | null;
  thumbnail?: string | null;
  channel_id?: string | null;
}

export const PRIVACY_LABEL: Record<string, string> = { private: "비공개", unlisted: "일부 공개", public: "공개" };

/** 앱 웹뷰 대신 기본 브라우저로 연다 (엔진이 허용한 YouTube/Google 주소만). */
export const openExternal = (url: string) => api.post(`/youtube/open?url=${encodeURIComponent(url)}`).catch(() => undefined);

export function useYouTubeStatus(): [YouTubeStatus | undefined, () => void] {
  const [st, reload] = useLoad(() => api.get<YouTubeStatus>("/youtube/status"), []);
  // 브라우저 로그인 대기 중에는 상태를 자주 확인한다
  useEffect(() => {
    if (st?.auth.status !== "waiting") return;
    const t = setInterval(reload, 1500);
    return () => clearInterval(t);
  }, [st?.auth.status]); // eslint-disable-line react-hooks/exhaustive-deps
  return [st, reload];
}

/** 날짜·시간 입력값(로컬) ↔ ISO(UTC) */
const toLocalInput = (iso: string | null) => {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

export function YouTubeMetaForm({ value, onChange, categories, thumbnails, channels, defaultChannel }: {
  value: YouTubeMeta; onChange: (v: YouTubeMeta) => void; categories?: Record<string, string>;
  thumbnails?: { path: string; label: string }[]; channels?: YouTubeChannel[]; defaultChannel?: string | null;
}) {
  const set = <K extends keyof YouTubeMeta>(k: K, v: YouTubeMeta[K]) => onChange({ ...value, [k]: v });
  const tags = Array.isArray(value.tags) ? value.tags.join(", ") : value.tags;
  const live = (channels || []).filter((c) => c.connected);
  const def = live.find((c) => c.id === defaultChannel);
  return (
    <div className="col">
      {live.length > 0 && (
        <Field label="업로드 채널" hint={live.length > 1 ? "채널은 환경 설정 → YouTube 업로드에서 추가합니다" : undefined}>
          <select value={value.channel_id || ""} onChange={(e) => set("channel_id", e.target.value || null)}>
            <option value="">기본 채널{def ? ` (${def.title})` : ""}</option>
            {live.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
          </select>
        </Field>
      )}
      <Field label={`제목 (${value.title.length}/100)`}><input value={value.title} maxLength={100} onChange={(e) => set("title", e.target.value)} /></Field>
      <Field label="설명"><textarea rows={4} value={value.description} onChange={(e) => set("description", e.target.value)} /></Field>
      <Field label="태그" hint="쉼표로 구분 (예: AI, 숏폼, 여행)"><input value={tags} onChange={(e) => set("tags", e.target.value)} /></Field>
      <div className="form-grid">
        <Field label="공개 범위" hint={value.publish_at ? "예약 공개는 비공개로 올린 뒤 지정 시각에 공개됩니다" : undefined}>
          <select value={value.privacy} disabled={!!value.publish_at} onChange={(e) => set("privacy", e.target.value)}>
            {Object.entries(PRIVACY_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </Field>
        <Field label="카테고리">
          <select value={value.category_id} onChange={(e) => set("category_id", e.target.value)}>
            {Object.entries(categories || {}).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </Field>
        <Field label="예약 공개 (선택)">
          <input type="datetime-local" value={toLocalInput(value.publish_at)}
            onChange={(e) => set("publish_at", e.target.value ? new Date(e.target.value).toISOString() : null)} />
        </Field>
        {thumbnails && (
          <Field label="썸네일 (선택)" hint="PNG/JPG 2MB 이하 · 맞춤 썸네일은 채널 인증 필요">
            <select value={value.thumbnail || ""} onChange={(e) => set("thumbnail", e.target.value || null)}>
              <option value="">자동 (YouTube 선택)</option>
              {thumbnails.map((t) => <option key={t.path} value={t.path}>{t.label}</option>)}
            </select>
          </Field>
        )}
      </div>
      <label className="check"><input type="checkbox" checked={value.synthetic_media} onChange={(e) => set("synthetic_media", e.target.checked)} /> AI로 생성·변형한 사실적인 콘텐츠로 표시 (YouTube 공개 의무 항목)</label>
      <label className="check"><input type="checkbox" checked={value.made_for_kids} onChange={(e) => set("made_for_kids", e.target.checked)} /> 아동용 콘텐츠</label>
      <label className="check"><input type="checkbox" checked={value.notify_subscribers} onChange={(e) => set("notify_subscribers", e.target.checked)} /> 구독자에게 알림</label>
    </div>
  );
}

/** 환경 설정의 YouTube 연결 카드: 클라이언트(JSON) 등록 · 채널 목록 · 기본 채널 */
export function YouTubeAccount() {
  const { run, toast } = useApp();
  const [st, reload] = useYouTubeStatus();
  const [cid, setCid] = useState("");
  const [sec, setSec] = useState("");
  const [editing, setEditing] = useState(false);
  const [manual, setManual] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const prev = useRef<string | undefined>(undefined);

  // 연결 완료/실패를 알린다
  useEffect(() => {
    const s = st?.auth.status;
    if (prev.current === "waiting" && s === "connected") toast(`YouTube 채널 '${st?.auth.channel?.title || ""}'을(를) 연결했습니다`);
    if (prev.current === "waiting" && s === "error") toast(st?.auth.error || "YouTube 연결 실패", "err");
    prev.current = s;
  }, [st?.auth.status]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!st) return <section className="card col"><h3>YouTube 업로드</h3><div className="spinner" /></section>;
  const showForm = !st.client_configured || editing;
  const connect = () => run(() => api.post("/youtube/connect")).then(reload);
  const importJson = async (f: File) => {
    const text = await f.text();
    const r = await run(() => api.put("/youtube/client-json", { json_text: text }), "OAuth 클라이언트를 등록했습니다");
    if (r) { setEditing(false); reload(); }
  };

  return (
    <section className="card col">
      <h3>YouTube 업로드</h3>
      <input ref={fileRef} type="file" accept=".json,application/json" hidden
        onChange={(e) => { const f = e.target.files?.[0]; if (f) importJson(f); e.target.value = ""; }} />
      {showForm ? (
        <>
          <div className="info-box">
            Google Cloud 콘솔에서 <b>YouTube Data API v3</b>를 사용 설정하고, OAuth 동의 화면에 본인 계정을 테스트 사용자로 추가한 뒤
            <b> OAuth 클라이언트 ID → 데스크톱 앱</b>을 만들어 <b>JSON 다운로드</b>한 파일을 불러오세요.
            <div><a onClick={() => openExternal("https://console.cloud.google.com/apis/credentials")}>Google Cloud 콘솔 열기 ↗</a></div>
          </div>
          <div className="row gap">
            <button className="primary" onClick={() => fileRef.current?.click()}>client_secret JSON 파일 불러오기</button>
            <button className="ghost" onClick={() => setManual(!manual)}>{manual ? "직접 입력 닫기" : "직접 입력"}</button>
            {editing && <button onClick={() => setEditing(false)}>취소</button>}
          </div>
          {manual && <>
            <Field label="클라이언트 ID"><input className="mono" placeholder="…apps.googleusercontent.com" value={cid} onChange={(e) => setCid(e.target.value)} /></Field>
            <Field label="클라이언트 보안 비밀" hint="Windows 자격 증명 관리자에만 저장됩니다"><input className="mono" type="password" value={sec} onChange={(e) => setSec(e.target.value)} /></Field>
            <Busy disabled={!cid.trim() || !sec.trim()}
              onClick={() => run(() => api.put("/youtube/client", { client_id: cid, client_secret: sec }), "OAuth 클라이언트를 저장했습니다")
                .then((r) => { if (r) { setCid(""); setSec(""); setEditing(false); reload(); } })}>저장</Busy>
          </>}
        </>
      ) : (
        <>
          <div className="kv"><span>OAuth 클라이언트</span><b className="mono">{st.client_id}</b></div>
          <h4>연결된 채널</h4>
          {!st.channels.length && <small className="muted">아직 연결된 채널이 없습니다. 아래 버튼을 누르고 브라우저에서 로그인하세요.</small>}
          <div className="list">
            {st.channels.map((c) => (
              <div key={c.id} className="list-row static">
                <div className="row gap">
                  {c.thumbnail && <img src={c.thumbnail} alt="" width={28} height={28} style={{ borderRadius: "50%" }} />}
                  <div>
                    <b>{c.title}</b>{st.default_channel === c.id && <span className="badge ok">기본</span>}
                    {!c.connected && <span className="badge err">연결 끊김</span>}
                    <small className="muted"><a onClick={() => openExternal(`https://studio.youtube.com/channel/${c.id}`)}>YouTube 스튜디오 ↗</a></small>
                  </div>
                </div>
                <div className="row gap">
                  {c.connected && st.default_channel !== c.id &&
                    <Busy className="small" onClick={() => run(() => api.post(`/youtube/channels/${c.id}/default`), `기본 채널을 '${c.title}'(으)로 바꿨습니다`).then(reload)}>기본으로</Busy>}
                  {c.connected
                    ? <Busy className="small" onClick={() => run(() => api.post(`/youtube/channels/${c.id}/refresh`), "채널 정보를 갱신했습니다").then(reload)}>새로고침</Busy>
                    : <Busy className="small primary" onClick={connect}>다시 연결</Busy>}
                  <Busy className="small danger" onClick={async () => {
                    if (!confirm(`'${c.title}' 채널 연결을 해제할까요? 저장된 토큰이 삭제되고 Google 쪽 권한도 취소됩니다.`)) return;
                    await run(() => api.del(`/youtube/channels/${c.id}`), "연결을 해제했습니다");
                    reload();
                  }}>해제</Busy>
                </div>
              </div>
            ))}
          </div>
          {st.auth.status === "waiting" && (
            <div className="info-box">
              브라우저에서 Google 로그인 → <b>올릴 채널(계정) 선택</b> → 권한 허용을 마치세요 (5분 안에).{" "}
              {st.auth.url && <a onClick={() => openExternal(st.auth.url!)}>브라우저 다시 열기 ↗</a>}
            </div>
          )}
          {st.auth.status === "error" && <div className="error-box">{st.auth.error}</div>}
          <div className="row gap">
            <Busy className="primary" disabled={st.auth.status === "waiting"} onClick={connect}>{st.channels.length ? "+ 채널 추가" : "YouTube 채널 연결"}</Busy>
            <button className="ghost" onClick={() => setEditing(true)}>클라이언트 변경</button>
          </div>
          <small className="muted">한 Google 계정에 채널(브랜드 계정)이 여러 개면 로그인 화면에서 올릴 채널을 고르세요. 채널마다 한 번씩 추가하면 업로드할 때 채널을 선택할 수 있습니다.</small>
        </>
      )}
      <small className="muted">
        Google 감사(audit)를 받지 않은 API 프로젝트로 올린 영상은 공개 범위와 관계없이 <b>비공개로 잠깁니다</b>. 공개·일부 공개로
        올리려면 Google Cloud 프로젝트에 대해 YouTube API 감사를 신청해야 합니다. OAuth 동의 화면이 '테스트' 상태이면 7일마다 다시 연결해야 합니다.
      </small>
    </section>
  );
}
