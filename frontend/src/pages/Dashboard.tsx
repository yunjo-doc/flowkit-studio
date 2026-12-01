import { api, Project, Task } from "../api";
import { useApp, useLoad } from "../store";
import { Badge, Empty, fmtBytes, fmtTime, PageHead, Progress } from "../ui";

interface Dash {
  recent_projects: Project[];
  task_counts: Record<string, number>;
  recent_tasks: Task[];
  storage: { root: string; total: number; used: number; free: number; data_size: number };
  data_root: string;
}

const FLOW = [
  { n: 1, t: "대본 입력 및 분석", p: "script" },
  { n: 2, t: "캐릭터 등록·참조 이미지", p: "characters" },
  { n: 3, t: "스토리보드 및 컷 구성", p: "storyboard" },
  { n: 4, t: "연출·프롬프트 개선", p: "prompts" },
  { n: 5, t: "이미지·영상 생성", p: "images" },
  { n: 6, t: "검수·편집·출력", p: "export" },
] as const;

export default function Dashboard() {
  const { go, setProjectId, project } = useApp();
  const [d] = useLoad(() => api.get<Dash>("/dashboard"), []);
  const c = d?.task_counts || {};
  const active = (c.queued || 0) + (c.submitted || 0) + (c.processing || 0);
  const usedPct = d ? d.storage.used / d.storage.total : 0;

  return (
    <div>
      <PageHead title="대시보드" sub="최근 프로젝트, 생성 작업, 저장공간 현황" />
      <div className="grid4">
        <div className="stat"><span>진행 중 작업</span><b>{active}</b><small>대기 {c.queued || 0} · 진행 {(c.submitted || 0) + (c.processing || 0)}</small></div>
        <div className="stat"><span>완료</span><b>{c.completed || 0}</b><small>누적 생성 작업</small></div>
        <div className="stat"><span>실패</span><b className={c.failed ? "err-text" : ""}>{c.failed || 0}</b>
          <small>{c.failed ? <a onClick={() => go("queue")}>대기열에서 재시도 →</a> : "문제 없음"}</small></div>
        <div className="stat"><span>저장공간 ({d?.storage.root || "-"})</span><b>{fmtBytes(d?.storage.free)}</b>
          <Progress value={usedPct} /><small>여유 / 전체 {fmtBytes(d?.storage.total)} · 데이터 {fmtBytes(d?.storage.data_size)}</small></div>
      </div>

      <section className="card">
        <h3>제작 흐름 {project && <span className="muted">— {project.name}</span>}</h3>
        <div className="flow">
          {FLOW.map((f) => (
            <button key={f.n} className="flow-step" onClick={() => go(f.p)}>
              <span className="flow-n">{f.n}</span>{f.t}
            </button>
          ))}
        </div>
        {project && (
          <div className="counts">
            <span>장면 <b>{project.counts.scenes}</b></span>
            <span>컷 <b>{project.counts.shots}</b></span>
            <span>이미지 <b>{project.counts.images_approved}/{project.counts.shots}</b> 승인</span>
            <span>영상 <b>{project.counts.videos_approved}/{project.counts.shots}</b> 승인</span>
            <span>캐릭터 <b>{project.counts.characters}</b></span>
            <span>출력 <b>{project.counts.exports}</b></span>
          </div>
        )}
      </section>

      <div className="grid2">
        <section className="card">
          <h3>최근 프로젝트</h3>
          {!d?.recent_projects.length ? (
            <Empty title="프로젝트가 없습니다"><button className="primary" onClick={() => go("projects")}>새 프로젝트 만들기</button></Empty>
          ) : (
            <div className="list">
              {d.recent_projects.map((p) => (
                <button key={p.id} className="list-row" onClick={() => { setProjectId(p.id); go("storyboard"); }}>
                  <div><b>{p.name}</b><small>{p.folder} · {p.aspect_ratio} · 수정 {fmtTime(p.updated_at)}</small></div>
                  <div className="row-meta">컷 {p.counts.shots} · 영상 {p.counts.videos_approved}/{p.counts.shots}</div>
                </button>
              ))}
            </div>
          )}
        </section>
        <section className="card">
          <h3>최근 생성 작업</h3>
          {!d?.recent_tasks.length ? <Empty title="생성 작업이 없습니다" /> : (
            <table className="table">
              <tbody>
                {d.recent_tasks.map((t) => (
                  <tr key={t.id}>
                    <td>{t.kind === "image" ? "이미지" : t.kind === "video" ? "영상" : "출력"}</td>
                    <td className="muted">{t.provider_kind}</td>
                    <td><Badge status={t.status} /></td>
                    <td style={{ width: 120 }}>{t.status === "processing" ? <Progress value={t.progress} /> : <small className="muted">{fmtTime(t.updated_at)}</small>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <button className="ghost small" onClick={() => go("queue")}>작업 대기열 열기 →</button>
        </section>
      </div>
    </div>
  );
}
