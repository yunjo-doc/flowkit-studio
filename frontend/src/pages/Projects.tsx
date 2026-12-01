import { useState } from "react";
import { api, Project } from "../api";
import { useApp, useLoad } from "../store";
import { Empty, Field, fmtTime, Modal, PageHead } from "../ui";

const RATIOS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"];

export default function Projects() {
  const { setProjectId, projectId, go, run } = useApp();
  const [archived, setArchived] = useState(false);
  const [list, reload] = useLoad(() => api.get<Project[]>(`/projects?include_archived=${archived}`), [archived]);
  const [edit, setEdit] = useState<Partial<Project> | null>(null);

  const save = async () => {
    if (!edit?.name?.trim()) return;
    const body = { name: edit.name, description: edit.description || "", aspect_ratio: edit.aspect_ratio || "16:9" };
    const p = await run(() => (edit.id ? api.patch<Project>(`/projects/${edit.id}`, body) : api.post<Project>("/projects", body)),
      edit.id ? "저장했습니다" : "프로젝트를 만들었습니다");
    if (p) {
      setEdit(null);
      if (!edit.id) { setProjectId(p.id); go("script"); }
      reload();
    }
  };

  return (
    <div>
      <PageHead title="프로젝트 관리" sub="프로젝트 생성 · 복제 · 보관 · 열기">
        <label className="check"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> 보관함 포함</label>
        <button className="primary" onClick={() => setEdit({ aspect_ratio: "16:9" })}>+ 새 프로젝트</button>
      </PageHead>

      {!list?.length ? <Empty title="프로젝트가 없습니다"><button className="primary" onClick={() => setEdit({ aspect_ratio: "16:9" })}>새 프로젝트 만들기</button></Empty> : (
        <div className="cards">
          {list.map((p) => (
            <div key={p.id} className={`card project-card${p.id === projectId ? " selected" : ""}${p.status === "archived" ? " archived" : ""}`}>
              <div className="pc-head">
                <b>{p.name}</b>
                <span className="badge muted">{p.aspect_ratio}</span>
                {p.status === "archived" && <span className="badge warn">보관됨</span>}
              </div>
              <p className="muted clamp2">{p.description || "설명 없음"}</p>
              <div className="counts small">
                <span>장면 <b>{p.counts.scenes}</b></span><span>컷 <b>{p.counts.shots}</b></span>
                <span>이미지 <b>{p.counts.images_approved}</b></span><span>영상 <b>{p.counts.videos_approved}</b></span>
                <span>출력 <b>{p.counts.exports}</b></span>
              </div>
              <small className="muted path">{p.path}</small>
              <small className="muted">수정 {fmtTime(p.updated_at)}</small>
              <div className="row gap">
                <button className="primary small" onClick={() => { setProjectId(p.id); go("storyboard"); }}>열기</button>
                <button className="small" onClick={() => setEdit(p)}>편집</button>
                <button className="small" onClick={() => run(() => api.post(`/projects/${p.id}/duplicate`), "복제했습니다").then(reload)}>복제</button>
                <button className="small" onClick={() => run(() => api.post(`/projects/${p.id}/open-folder`))}>폴더</button>
                <button className="small" onClick={() => run(() => api.patch(`/projects/${p.id}`, { status: p.status === "archived" ? "active" : "archived" }),
                  p.status === "archived" ? "보관 해제했습니다" : "보관했습니다").then(reload)}>{p.status === "archived" ? "보관 해제" : "보관"}</button>
                <button className="small danger" onClick={() => {
                  if (!confirm(`'${p.name}' 프로젝트를 DB에서 삭제할까요?\n(미디어 파일은 D: 폴더에 그대로 남습니다)`)) return;
                  run(() => api.del(`/projects/${p.id}`), "삭제했습니다").then(() => { if (p.id === projectId) setProjectId(null); reload(); });
                }}>삭제</button>
              </div>
            </div>
          ))}
        </div>
      )}

      {edit && (
        <Modal title={edit.id ? "프로젝트 편집" : "새 프로젝트"} onClose={() => setEdit(null)}
          footer={<><button onClick={() => setEdit(null)}>취소</button><button className="primary" onClick={save}>저장</button></>}>
          <Field label="프로젝트 이름"><input autoFocus value={edit.name || ""} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
          <Field label="설명"><textarea rows={3} value={edit.description || ""} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field>
          <Field label="화면 비율" hint="이미지·영상 생성과 최종 출력 해상도의 기준이 됩니다">
            <div className="seg">
              {RATIOS.map((r) => <button key={r} className={edit.aspect_ratio === r ? "on" : ""} onClick={() => setEdit({ ...edit, aspect_ratio: r })}>{r}</button>)}
            </div>
          </Field>
        </Modal>
      )}
    </div>
  );
}
