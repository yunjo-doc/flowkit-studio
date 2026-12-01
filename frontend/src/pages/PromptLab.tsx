import { useEffect, useState } from "react";
import { api, PromptVersion, Scene } from "../api";
import { useApp, useLoad } from "../store";
import { Busy, Empty, fmtTime, NeedProject, PageHead, Thumb } from "../ui";

const SOURCE_LABEL: Record<string, string> = { director: "연출 개선", optimized: "모델 최적화", manual: "수동", base: "기본" };

export default function PromptLab() {
  const { projectId, run, toast, focusShotId, setFocusShotId } = useApp();
  const [scenes] = useLoad(projectId ? () => api.get<Scene[]>(`/projects/${projectId}/storyboard`) : null, [projectId], false);
  const [shotId, setShotId] = useState<string | null>(null);
  const [kind, setKind] = useState<"image" | "video">("image");
  const [versions, reload] = useLoad(shotId ? () => api.get<PromptVersion[]>(`/shots/${shotId}/prompts?kind=${kind}`) : null, [shotId, kind]);
  const [draft, setDraft] = useState("");
  const [optimized, setOptimized] = useState<string | null>(null);
  const [compare, setCompare] = useState<string[]>([]);

  const allShots = scenes?.flatMap((s) => s.shots.map((x) => ({ ...x, sceneNo: s.scene_number }))) || [];
  const shot = allShots.find((s) => s.id === shotId);

  useEffect(() => {
    if (focusShotId) { setShotId(focusShotId); setFocusShotId(null); }
    else if (!shotId && allShots.length) setShotId(allShots[0].id);
  }, [scenes]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setDraft(shot ? (kind === "image" ? shot.image_prompt : shot.video_prompt) : ""); setOptimized(null); setCompare([]); }, [shotId, kind, shot?.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!projectId) return <NeedProject />;

  const director = versions?.find((v) => v.source === "director");
  const pinned = versions?.find((v) => v.approved);
  const saveVersion = (body: string, source: string) => run(async () => {
    await api.post(`/shots/${shotId}/prompts`, { kind, body, source, apply: true });
    reload();
  }, "새 버전으로 저장하고 컷에 적용했습니다");
  const cmp = (versions || []).filter((v) => compare.includes(v.id));

  return (
    <div>
      <PageHead title="AI 프롬프트 연구소" sub="기본 · 연출 개선 · 모델 최적화 프롬프트 비교와 버전 관리">
        <select value={shotId || ""} onChange={(e) => setShotId(e.target.value)}>
          {allShots.map((s) => <option key={s.id} value={s.id}>S{s.sceneNo}-{s.shot_number} · {s.action.slice(0, 30)}</option>)}
        </select>
        <div className="seg">
          <button className={kind === "image" ? "on" : ""} onClick={() => setKind("image")}>이미지</button>
          <button className={kind === "video" ? "on" : ""} onClick={() => setKind("video")}>영상</button>
        </div>
      </PageHead>
      {!allShots.length ? <Empty title="컷이 없습니다"><p>스토리보드에서 컷을 먼저 만드세요.</p></Empty> : !shot ? null : (
        <>
          <div className="grid3">
            <section className="card col">
              <h3>기본 (현재 적용)</h3>
              <textarea rows={10} className="mono" value={draft} onChange={(e) => setDraft(e.target.value)} />
              <div className="row gap">
                <button onClick={() => saveVersion(draft, "manual")} disabled={!draft.trim()}>수정본 저장</button>
                <button className="ghost" onClick={() => { navigator.clipboard?.writeText(draft); toast("복사했습니다", "info"); }}>복사</button>
              </div>
            </section>
            <section className="card col">
              <h3>연출 개선 <small className="muted">(Director)</small></h3>
              {director ? <pre className="prompt-box">{director.body}</pre> : <Empty title="연출 프롬프트 없음" />}
              <div className="row gap">
                <Busy onClick={() => run(() => api.post(`/shots/${shotId}/compose`, {}), "연출 정보로 다시 생성했습니다").then(reload)}>✦ 다시 생성</Busy>
                {director && <button onClick={() => run(() => api.post(`/prompts/${director.id}/apply`), "적용했습니다")}>적용</button>}
              </div>
            </section>
            <section className="card col">
              <h3>모델 최적화 <small className="muted">({kind === "video" ? "Seedance" : "Dreamina"})</small></h3>
              {optimized ? <pre className="prompt-box">{optimized}</pre> : <Empty title="최적화 전"><p>중복 제거 · 핵심 요소 우선 배치 · 길이 제한</p></Empty>}
              <div className="row gap">
                <Busy onClick={() => run(() => api.post<{ optimized: string }>(`/shots/${shotId}/optimize`, { kind, body: draft, target: kind === "video" ? "seedance" : "dreamina" }))
                  .then((r) => r && setOptimized(r.optimized))}>최적화</Busy>
                {optimized && <button className="primary" onClick={() => saveVersion(optimized, "optimized")}>버전 저장·적용</button>}
              </div>
            </section>
          </div>

          <section className="card">
            <div className="row between">
              <h3>버전 이력 ({versions?.length || 0}) {pinned && <span className="badge ok">v{pinned.version} 고정</span>}</h3>
              {compare.length === 2 && <button className="small" onClick={() => setCompare([])}>비교 닫기</button>}
            </div>
            {cmp.length === 2 && (
              <div className="grid2 compare">
                {cmp.map((v) => <div key={v.id}><b>v{v.version} · {SOURCE_LABEL[v.source] || v.source}</b><pre className="prompt-box">{v.body}</pre></div>)}
              </div>
            )}
            <table className="table">
              <thead><tr><th>비교</th><th>버전</th><th>출처</th><th>본문</th><th>생성 결과</th><th>평가·메모</th><th /></tr></thead>
              <tbody>
                {versions?.map((v) => (
                  <tr key={v.id} className={v.approved ? "pinned" : ""}>
                    <td><input type="checkbox" checked={compare.includes(v.id)} onChange={(e) => setCompare(e.target.checked ? [...compare.slice(-1), v.id] : compare.filter((x) => x !== v.id))} /></td>
                    <td><b>v{v.version}</b><br /><small className="muted">{fmtTime(v.created_at)}</small></td>
                    <td>{SOURCE_LABEL[v.source] || v.source}</td>
                    <td className="prompt-cell" title={v.body}>{v.body.slice(0, 160)}{v.body.length > 160 ? "…" : ""}</td>
                    <td>
                      <div className="mini-thumbs">
                        {v.generations.slice(0, 3).map((g) => {
                          const paths = typeof g.result_paths === "string" ? JSON.parse(g.result_paths || "[]") : g.result_paths;
                          return paths?.[0] && g.kind === "image" ? <Thumb key={g.id} path={paths[0]} /> : <span key={g.id} className="badge muted">{g.status}</span>;
                        })}
                        {!v.generations.length && <small className="muted">없음</small>}
                      </div>
                    </td>
                    <td>
                      <div className="stars">
                        {[1, 2, 3, 4, 5].map((n) => (
                          <span key={n} className={(v.rating || 0) >= n ? "on" : ""} onClick={() => run(() => api.patch(`/prompts/${v.id}`, { rating: n })).then(reload)}>★</span>
                        ))}
                      </div>
                      <input className="note" defaultValue={v.note} placeholder="메모"
                        onBlur={(e) => e.target.value !== v.note && run(() => api.patch(`/prompts/${v.id}`, { note: e.target.value })).then(reload)} />
                    </td>
                    <td className="nowrap">
                      <button className="small" onClick={() => run(() => api.post(`/prompts/${v.id}/apply`), "적용했습니다")}>적용</button>
                      <button className="small" onClick={() => run(() => api.patch(`/prompts/${v.id}`, { approved: !v.approved }), v.approved ? "고정 해제" : "승인·고정했습니다").then(reload)}>{v.approved ? "고정 해제" : "승인 고정"}</button>
                      {!v.approved && <button className="small ghost" onClick={() => run(() => api.del(`/prompts/${v.id}`)).then(reload)}>삭제</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}
    </div>
  );
}
