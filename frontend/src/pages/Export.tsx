import { useEffect, useRef, useState } from "react";
import { api, ApiError, mediaUrl, Shot, Task } from "../api";
import { openExternal, PRIVACY_LABEL, useYouTubeStatus, YouTubeMeta, YouTubeMetaForm } from "../components/YouTube";
import { useApp, useLoad } from "../store";
import { Badge, Busy, Empty, Field, fmtBytes, fmtTime, Modal, NeedProject, PageHead, Progress } from "../ui";

interface YtUpload {
  task_id: string; status: string; progress: number; error: string | null; created_at: string;
  path: string; title: string; privacy: string; video_url: string | null; channel_title?: string | null;
}

interface Timeline {
  clips: (Shot & { scene_number: number })[];
  total_duration: number;
  missing: { id: string; shot_number: number; scene_number: number }[];
  defaults: Record<string, any>;
}

export default function ExportPage() {
  const { projectId, run, toast } = useApp();
  const [approvedOnly, setApprovedOnly] = useState(false);
  const [tl] = useLoad(projectId ? () => api.get<Timeline>(`/projects/${projectId}/timeline?approved_only=${approvedOnly}`) : null, [projectId, approvedOnly]);
  const [exports] = useLoad(projectId ? () => api.get<any[]>(`/projects/${projectId}/assets?kind=export`) : null, [projectId]);
  const [audio, reloadAudio] = useLoad(projectId ? () => api.get<any[]>(`/projects/${projectId}/assets?kind=audio`) : null, [projectId]);
  const [tasks] = useLoad(projectId ? () => api.get<Task[]>(`/tasks?project_id=${projectId}&kind=export&limit=5`) : null, [projectId]);
  const [opts, setOpts] = useState<Record<string, any>>({});
  const [playing, setPlaying] = useState<string | null>(null);
  const audioRef = useRef<HTMLInputElement>(null);
  const [yt] = useYouTubeStatus();
  const [ytData] = useLoad(projectId ? () => api.get<{ uploads: YtUpload[]; defaults: YouTubeMeta; auto: boolean }>(`/projects/${projectId}/youtube`) : null, [projectId]);
  const [images] = useLoad(projectId ? () => api.get<any[]>(`/projects/${projectId}/assets?kind=image`) : null, [projectId], false);
  const [ytMeta, setYtMeta] = useState<YouTubeMeta | null>(null);
  const [autoUpload, setAutoUpload] = useState(false);
  const [uploadFor, setUploadFor] = useState<string | null>(null);

  useEffect(() => { if (tl && !Object.keys(opts).length) setOpts({ ...tl.defaults }); }, [tl]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setYtMeta(null); setAutoUpload(false); }, [projectId]);
  useEffect(() => { if (ytData && !ytMeta) { setYtMeta({ ...ytData.defaults }); setAutoUpload(ytData.auto); } }, [ytData]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!projectId) return <NeedProject />;
  const ytReady = !!yt?.connected;
  const thumbs = (images || []).slice(0, 40).map((a) => ({ path: a.path as string, label: (a.path as string).split("/").slice(-3).join("/") }));
  const uploadsOf = (path: string) => (ytData?.uploads || []).filter((u) => u.path === path);
  const startUpload = async (path: string, force = false): Promise<boolean> => {
    try {
      const r = await api.post<{ duplicate: boolean }>(`/projects/${projectId}/youtube-upload`, { path, meta: ytMeta, force });
      toast(r.duplicate ? "이미 업로드 중인 영상입니다" : "YouTube 업로드를 시작했습니다");
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && confirm(`${e.message}\n\n같은 영상을 한 번 더 올릴까요?`)) return startUpload(path, true);
      if (!(e instanceof ApiError && e.status === 409)) toast(e instanceof Error ? e.message : String(e), "err");
      return false;
    }
  };
  const chName = (id?: string | null) => (yt?.channels || []).find((c) => c.id === (id || yt?.default_channel))?.title || "";
  const saveAuto = (enabled: boolean) => api.put(`/projects/${projectId}/youtube-auto`, { enabled, meta: ytMeta || {} });
  const set = (k: string, v: any) => setOpts({ ...opts, [k]: v });
  const running = tasks?.find((t) => ["queued", "submitted", "processing"].includes(t.status));
  const lastFailed = tasks?.[0]?.status === "failed" ? tasks[0] : null;

  return (
    <div>
      <PageHead title="영상 편집 및 출력" sub="FFmpeg로 컷 연결 · 전환 · 오디오 · 자막 → MP4">
        <label className="check"><input type="checkbox" checked={approvedOnly} onChange={(e) => { setApprovedOnly(e.target.checked); set("approved_only", e.target.checked); }} /> 승인된 컷만</label>
      </PageHead>
      <div className="split">
        <section className="card col">
          <h3>타임라인 <span className="muted">— 클립 {tl?.clips.length || 0}개 · {tl?.total_duration.toFixed(1)}초</span></h3>
          {tl?.missing.length ? <div className="warn-box">영상이 없는 컷 {tl.missing.length}개: {tl.missing.slice(0, 12).map((m) => `S${m.scene_number}-${m.shot_number}`).join(", ")}{tl.missing.length > 12 ? " …" : ""}</div> : null}
          {!tl?.clips.length ? <Empty title="출력할 영상 컷이 없습니다" /> : (
            <div className="timeline">
              {tl.clips.map((c) => (
                <div key={c.id} className={`tl-clip${c.video_approved ? " ok" : ""}`} style={{ flexGrow: c.duration }} title={c.action}>
                  <b>S{c.scene_number}-{c.shot_number}</b><small>{c.duration}s</small>
                  {c.dialogue && <small className="clamp1">💬 {c.dialogue.split("\n")[0]}</small>}
                </div>
              ))}
            </div>
          )}
          <h3>출력 이력</h3>
          {!exports?.length ? <Empty title="출력한 영상이 없습니다" /> : (
            <div className="list">
              {exports.map((e) => {
                const ups = uploadsOf(e.path);
                const active = ups.find((u) => ["queued", "submitted", "processing"].includes(u.status));
                const done = ups.filter((u) => u.status === "completed" && u.video_url);
                const failed = !active && ups[0]?.status === "failed" ? ups[0] : null;
                return (
                  <div key={e.id} className="list-row static">
                    <div>
                      <b>{e.path.split("/").pop()}</b><small>{fmtTime(e.created_at)} · {fmtBytes(e.size)}</small>
                      {active && <div className="row gap"><Badge status={active.status}>YouTube {Math.round(active.progress * 100)}%</Badge><Progress value={active.progress} /></div>}
                      {done.map((u) => <small key={u.task_id}>▶ <a onClick={() => openExternal(u.video_url!)}>{u.video_url}</a> · {PRIVACY_LABEL[u.privacy] || u.privacy}{u.channel_title ? ` · ${u.channel_title}` : ""}</small>)}
                      {failed && <small className="err-text">YouTube 업로드 실패: {failed.error}</small>}
                    </div>
                    <div className="row gap">
                      <button className="small" onClick={() => setPlaying(playing === e.path ? null : e.path)}>{playing === e.path ? "닫기" : "재생"}</button>
                      <button className="small" onClick={() => run(() => api.post(`/open-path?path=${encodeURIComponent(e.path)}`))}>폴더 열기</button>
                      <button className="small" disabled={!!active} title={ytReady ? "" : "환경 설정에서 YouTube 계정을 먼저 연결하세요"}
                        onClick={() => ytReady ? setUploadFor(e.path) : toast("환경 설정 → YouTube 업로드에서 계정을 먼저 연결하세요", "err")}>YouTube 업로드</button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
          {playing && <video className="player" src={mediaUrl(playing)} controls autoPlay />}
        </section>

        <section className="card col">
          <h3>출력 설정</h3>
          <div className="form-grid">
            <Field label="해상도" hint="비우면 프로젝트 비율 기준 (16:9 → 1920x1080)"><input placeholder="예: 1920x1080" value={opts.resolution || ""} onChange={(e) => set("resolution", e.target.value)} /></Field>
            <Field label="프레임레이트"><select value={opts.fps || 30} onChange={(e) => set("fps", +e.target.value)}>{[24, 25, 30, 60].map((f) => <option key={f}>{f}</option>)}</select></Field>
            <Field label="화질 (CRF, 낮을수록 고화질)"><input type="number" min={14} max={32} value={opts.crf || 20} onChange={(e) => set("crf", +e.target.value)} /></Field>
            <Field label="전환 효과"><select value={opts.transition || "cut"} onChange={(e) => set("transition", e.target.value)}><option value="cut">컷</option><option value="fade">페이드</option></select></Field>
            {opts.transition === "fade" && <Field label="페이드 길이(초)"><input type="number" step={0.1} min={0.1} max={2} value={opts.fade_duration} onChange={(e) => set("fade_duration", +e.target.value)} /></Field>}
            <Field label="자막 (컷 대사 → SRT)">
              <select value={opts.subtitles || "sidecar"} onChange={(e) => set("subtitles", e.target.value)}>
                <option value="none">사용 안 함</option><option value="sidecar">SRT 파일 별도 저장</option><option value="burn">영상에 새기기</option>
              </select>
            </Field>
          </div>
          <h4>오디오</h4>
          <label className="check"><input type="checkbox" checked={!!opts.keep_clip_audio} onChange={(e) => set("keep_clip_audio", e.target.checked)} /> 클립 원본 오디오 유지</label>
          <div className="form-grid">
            <Field label="배경음악"><select value={opts.bgm_path || ""} onChange={(e) => set("bgm_path", e.target.value)}><option value="">없음</option>{audio?.map((a) => <option key={a.id} value={a.path}>{a.path.split("/").pop()}</option>)}</select></Field>
            <Field label="배경음악 볼륨"><input type="number" step={0.05} min={0} max={2} value={opts.bgm_volume ?? 0.25} onChange={(e) => set("bgm_volume", +e.target.value)} /></Field>
            <Field label="내레이션"><select value={opts.narration_path || ""} onChange={(e) => set("narration_path", e.target.value)}><option value="">없음</option>{audio?.map((a) => <option key={a.id} value={a.path}>{a.path.split("/").pop()}</option>)}</select></Field>
            <Field label="내레이션 볼륨"><input type="number" step={0.05} min={0} max={2} value={opts.narration_volume ?? 1} onChange={(e) => set("narration_volume", +e.target.value)} /></Field>
          </div>
          <button className="small" onClick={() => audioRef.current?.click()}>오디오 파일 추가</button>
          <input ref={audioRef} type="file" accept="audio/*" hidden onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) run(() => api.upload(`/projects/${projectId}/audio`, f), "오디오를 추가했습니다").then(reloadAudio);
            e.target.value = "";
          }} />

          <h4>YouTube</h4>
          {!ytReady ? (
            <small className="muted">환경 설정 → YouTube 업로드에서 채널을 연결하면 출력 후 자동으로 올릴 수 있습니다.</small>
          ) : (
            <>
              <label className="check"><input type="checkbox" checked={autoUpload} onChange={(e) => {
                const on = e.target.checked;
                run(() => saveAuto(on), on ? "이 프로젝트는 출력이 끝나면 YouTube에 자동으로 올립니다" : "자동 업로드를 껐습니다").then((r) => r && setAutoUpload(on));
              }} /> 출력이 끝나면 YouTube에 자동 업로드 → <b>{chName(ytMeta?.channel_id)}</b></label>
              {autoUpload && ytMeta && <>
                <YouTubeMetaForm value={ytMeta} onChange={setYtMeta} categories={yt?.categories} thumbnails={thumbs} channels={yt?.channels} defaultChannel={yt?.default_channel} />
                <small className="muted">이 설정은 프로젝트에 저장되며 MP4 출력을 누를 때 함께 저장됩니다.</small>
              </>}
            </>
          )}

          {running && <div className="info-box"><b>출력 중</b> <Badge status={running.status} /><Progress value={running.progress} /></div>}
          {lastFailed && !running && <div className="error-box">최근 출력 실패: {lastFailed.error}</div>}
          <Busy className="primary big" disabled={!tl?.clips.length || !!running}
            onClick={() => run(async () => {
              if (ytReady && autoUpload) await saveAuto(true);   // 최신 제목·채널 등을 저장 → 출력 완료 시 엔진이 자동 업로드
              return api.post(`/projects/${projectId}/export`, { options: { ...opts, approved_only: approvedOnly } });
            }).then((r) => r && toast(autoUpload && ytReady ? "출력을 시작했습니다. 끝나면 YouTube에 자동으로 올립니다" : "출력 작업을 시작했습니다"))}>
            {autoUpload && ytReady ? "MP4 출력 + YouTube 업로드" : "MP4 출력"}</Busy>
          <small className="muted">출력 설정은 프로젝트 metadata/export_settings.json 에 저장되어 같은 조건으로 재출력할 수 있습니다.</small>
        </section>
      </div>
      {uploadFor && ytMeta && (
        <Modal title={`YouTube 업로드 — ${uploadFor.split("/").pop()}`} width={620} onClose={() => setUploadFor(null)}
          footer={<>
            <button onClick={() => setUploadFor(null)}>취소</button>
            <Busy className="primary" disabled={!ytMeta.title.trim()}
              onClick={() => startUpload(uploadFor).then((ok) => ok && setUploadFor(null))}>업로드 → {chName(ytMeta.channel_id)}</Busy>
          </>}>
          <YouTubeMetaForm value={ytMeta} onChange={setYtMeta} categories={yt?.categories} thumbnails={thumbs} channels={yt?.channels} defaultChannel={yt?.default_channel} />
        </Modal>
      )}
    </div>
  );
}
