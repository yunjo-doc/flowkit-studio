import { useEffect, useState } from "react";
import { api } from "../api";
import { useApp, useLoad } from "../store";
import { Badge, Empty, fmtTime, NeedProject, PageHead } from "../ui";

interface Analysis {
  stats: { length: number; scenes: number; characters: number; dialogue_lines: number };
  summary: string;
  characters: { name: string; appearances: number; lines: number; first_scene: number }[];
  scenes: { number: number; title: string; location: string; time_of_day: string; characters: string[]; summary: string;
    beats: { type: string; text: string; character?: string }[] }[];
  warnings: string[];
}
interface ScriptRow { id: string; version: number; raw_text: string; analysis: Analysis; approved: number; created_at: string }

const SAMPLE = `S#1. 마을 입구 / 아침
민수가 짐가방을 들고 버스에서 내린다. 오랜만에 보는 마을 풍경을 바라본다.
민수: 하나도 안 변했네.
지은이 자전거를 타고 다가온다.
지은: 민수야! 정말 왔구나!

S#2. 동네 카페 / 밤
두 사람이 창가 자리에 마주 앉아 있다.
지은: 그때 약속, 기억해?
민수: 당연하지. 그래서 돌아온 거야.
민수가 미소를 짓는다.`;

export default function ScriptPage() {
  const { projectId, project, run, go } = useApp();
  const [latest, reload] = useLoad(projectId ? () => api.get<ScriptRow | null>(`/projects/${projectId}/script`) : null, [projectId], false);
  const [versions] = useLoad(projectId ? () => api.get<any[]>(`/projects/${projectId}/scripts`) : null, [projectId, latest?.id], false);
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<Analysis | null>(null);
  const [current, setCurrent] = useState<ScriptRow | null>(null);
  const [opts, setOpts] = useState({ replace_existing: false, create_characters: true, auto_shots: true, max_shots: 6, default_duration: 5 });

  useEffect(() => { setText(latest?.raw_text || ""); setCurrent(latest || null); setPreview(latest?.analysis || null); }, [latest]);

  if (!projectId) return <NeedProject />;
  const dirty = text !== (current?.raw_text || "");
  const analysis = preview;

  const analyze = () => run(async () => setPreview(await api.post<Analysis>("/scripts/analyze", { raw_text: text })));
  const save = () => run(async () => {
    const s = await api.post<ScriptRow>(`/projects/${projectId}/scripts`, { raw_text: text });
    setCurrent(s); setPreview(s.analysis); reload();
  }, "새 버전으로 저장하고 분석했습니다");
  const apply = () => run(async () => {
    let sid = current?.id;
    if (dirty || !sid) { const s = await api.post<ScriptRow>(`/projects/${projectId}/scripts`, { raw_text: text }); sid = s.id; setCurrent(s); }
    const r = await api.post<{ scenes: number; characters_created: string[] }>(`/projects/${projectId}/apply-analysis`, { script_id: sid, ...opts });
    return r;
  }).then((r) => { if (r) { go("storyboard"); } });

  return (
    <div>
      <PageHead title="대본 제작" sub={<>대본 입력 → 분석 → 장면 분할 · {project?.name}</>}>
        {!text && <button className="ghost" onClick={() => setText(SAMPLE)}>예시 대본 넣기</button>}
        <button onClick={analyze} disabled={!text.trim()}>미리 분석</button>
        <button onClick={save} disabled={!text.trim() || !dirty}>버전 저장</button>
      </PageHead>
      <div className="split">
        <section className="card col">
          <div className="row between">
            <h3>원문 {current && <span className="muted">v{current.version}{dirty ? " (수정됨)" : ""}</span>}</h3>
            {versions && versions.length > 1 && (
              <select onChange={(e) => api.get<ScriptRow>(`/scripts/${e.target.value}`).then((s) => { setText(s.raw_text); setCurrent(s); setPreview(s.analysis); })}
                value={current?.id || ""}>
                {versions.map((v) => <option key={v.id} value={v.id}>v{v.version} · {fmtTime(v.created_at)} · {v.length}자</option>)}
              </select>
            )}
          </div>
          <textarea className="script-editor" value={text} onChange={(e) => setText(e.target.value)}
            placeholder={"장면 머리말 예: S#1. 마을 입구 / 아침, 씬 2 - 카페 (밤), INT. CAFE - NIGHT\n대사 형식: 이름: 대사"} />
          <small className="muted">원문은 저장할 때마다 새 버전으로 보존되며 프로젝트의 script 폴더에도 기록됩니다.</small>
        </section>

        <section className="card col">
          <h3>분석 결과</h3>
          {!analysis ? <Empty title="아직 분석하지 않았습니다"><p>대본을 입력하고 '미리 분석'을 누르세요.</p></Empty> : (
            <>
              <div className="counts">
                <span>장면 <b>{analysis.stats.scenes}</b></span><span>등장인물 <b>{analysis.stats.characters}</b></span>
                <span>대사 <b>{analysis.stats.dialogue_lines}</b></span><span>글자 <b>{analysis.stats.length}</b></span>
              </div>
              {analysis.warnings.length > 0 && <div className="warn-box">{analysis.warnings.map((w, i) => <div key={i}>⚠ {w}</div>)}</div>}
              <h4>등장인물</h4>
              <div className="chips">{analysis.characters.map((c) => <span key={c.name} className="chip">{c.name} <small>대사 {c.lines} · 장면 {c.appearances}</small></span>)}</div>
              <h4>장면 목록</h4>
              <div className="scene-preview">
                {analysis.scenes.map((s) => (
                  <div key={s.number} className="sp-row">
                    <div className="sp-head"><b>S{s.number}</b> {s.title} {s.time_of_day && <Badge>{s.time_of_day}</Badge>}</div>
                    <div className="muted small">{s.location || "장소 미상"} · {s.characters.join(", ") || "인물 없음"} · 비트 {s.beats.length}</div>
                    <div className="small">{s.summary}</div>
                  </div>
                ))}
              </div>
              <div className="apply-box">
                <h4>스토리보드에 반영</h4>
                <label className="check"><input type="checkbox" checked={opts.create_characters} onChange={(e) => setOpts({ ...opts, create_characters: e.target.checked })} /> 등장인물을 캐릭터로 등록</label>
                <label className="check"><input type="checkbox" checked={opts.auto_shots} onChange={(e) => setOpts({ ...opts, auto_shots: e.target.checked })} /> Director 엔진으로 컷 자동 구성</label>
                <label className="check"><input type="checkbox" checked={opts.replace_existing} onChange={(e) => setOpts({ ...opts, replace_existing: e.target.checked })} /> 기존 장면 교체 (승인된 컷이 있으면 거부)</label>
                <div className="row gap">
                  <label className="inline">장면당 최대 컷 <input type="number" min={1} max={20} value={opts.max_shots} onChange={(e) => setOpts({ ...opts, max_shots: +e.target.value })} /></label>
                  <label className="inline">기본 컷 길이(초) <select value={opts.default_duration} onChange={(e) => setOpts({ ...opts, default_duration: +e.target.value })}><option>5</option><option>10</option></select></label>
                </div>
                <button className="primary" onClick={apply} disabled={!analysis.scenes.length}>분석 승인 → 장면·컷 생성</button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
