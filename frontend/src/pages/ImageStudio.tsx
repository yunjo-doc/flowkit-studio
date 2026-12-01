import { useState } from "react";
import { api, Scene } from "../api";
import GenerateBar from "../components/GenerateBar";
import { ShotActions } from "../components/ShotInspector";
import { useApp, useLoad } from "../store";
import { Badge, Empty, Modal, NeedProject, PageHead, Thumb } from "../ui";
import EngineNotice from "../components/EngineNotice";

export default function ImageStudio() {
  const { projectId, run, go } = useApp();
  const [scenes] = useLoad(projectId ? () => api.get<Scene[]>(`/projects/${projectId}/storyboard`) : null, [projectId]);
  const [sceneId, setSceneId] = useState("");
  const [filter, setFilter] = useState("all");
  const [zoom, setZoom] = useState<{ shotId: string; title: string } | null>(null);
  const [detail] = useLoad(zoom ? () => api.get<any>(`/shots/${zoom.shotId}`) : null, [zoom?.shotId]);

  if (!projectId) return <NeedProject />;
  let shots = (scenes || []).filter((s) => !sceneId || s.id === sceneId).flatMap((s) => s.shots.map((x) => ({ ...x, sceneNo: s.scene_number })));
  const counts = { all: shots.length, none: shots.filter((s) => !s.image_path).length, review: shots.filter((s) => s.image_path && !s.image_approved).length,
    approved: shots.filter((s) => s.image_approved).length, failed: shots.filter((s) => s.status === "failed").length };
  if (filter === "none") shots = shots.filter((s) => !s.image_path);
  if (filter === "review") shots = shots.filter((s) => s.image_path && !s.image_approved);
  if (filter === "approved") shots = shots.filter((s) => s.image_approved);
  if (filter === "failed") shots = shots.filter((s) => s.status === "failed");

  return (
    <div>
      <PageHead title="이미지 생성" sub="모델 · 비율 · 참조 이미지 · 후보 관리 — 승인된 이미지가 영상 생성의 기준이 됩니다">
        <select value={sceneId} onChange={(e) => setSceneId(e.target.value)}>
          <option value="">전체 장면</option>
          {scenes?.map((s) => <option key={s.id} value={s.id}>S{s.scene_number}. {s.title}</option>)}
        </select>
      </PageHead>
      <EngineNotice kinds={["image"]} />
      <GenerateBar kind="image" sceneId={sceneId} count={counts.none || counts.all} />
      <div className="seg filter">
        {([["all", "전체"], ["none", "미생성"], ["review", "검수 대기"], ["approved", "승인"], ["failed", "실패"]] as const).map(([k, l]) => (
          <button key={k} className={filter === k ? "on" : ""} onClick={() => setFilter(k)}>{l} {counts[k]}</button>
        ))}
        {counts.review > 0 && <button className="ghost" onClick={() => run(async () => {
          for (const s of shots.filter((x) => x.image_path && !x.image_approved)) await api.post(`/shots/${s.id}/approve`, { kind: "image", approved: true });
        }, "검수 대기 이미지를 모두 승인했습니다")}>검수 대기 전체 승인</button>}
      </div>
      {!shots.length ? <Empty title="해당하는 컷이 없습니다" /> : (
        <div className="media-grid">
          {shots.map((s) => (
            <div key={s.id} className={`media-card${s.image_approved ? " approved" : ""}`}>
              <div className="mc-media" onClick={() => setZoom({ shotId: s.id, title: `S${s.sceneNo}-${s.shot_number}` })}>
                <Thumb path={s.image_path} bust={s.updated_at} />
              </div>
              <div className="mc-body">
                <div className="row between"><b>S{s.sceneNo}-{s.shot_number}</b><Badge status={s.status} /></div>
                <small className="clamp2 muted" title={s.image_prompt}>{s.image_prompt || "프롬프트 없음"}</small>
                <ShotActions shot={s} compact />
                <button className="ghost small" onClick={() => go("storyboard", { shotId: s.id })}>스토리보드에서 편집 →</button>
              </div>
            </div>
          ))}
        </div>
      )}
      {zoom && (
        <Modal title={`${zoom.title} 이미지 후보`} onClose={() => setZoom(null)} width={980}>
          {detail && (
            <div className="col">
              <Thumb path={detail.image_path} bust={detail.updated_at} className="zoom" />
              <div className="thumb-grid">
                {detail.candidates.filter((a: any) => a.kind === "image").map((a: any) => (
                  <div key={a.id} className={`cand${a.path === detail.image_path ? " on" : ""}`}
                    onClick={() => run(() => api.post(`/shots/${zoom.shotId}/select-candidate`, { asset_id: a.id }), "현재 이미지로 지정했습니다")}>
                    <Thumb path={a.path} /><small>v{a.version}</small>
                  </div>
                ))}
              </div>
              <pre className="prompt-box">{detail.image_prompt}</pre>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
