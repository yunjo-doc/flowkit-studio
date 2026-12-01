import { useState } from "react";
import { api, Scene, Task } from "../api";
import GenerateBar from "../components/GenerateBar";
import { ShotActions } from "../components/ShotInspector";
import { useApp, useLoad } from "../store";
import { Badge, Empty, NeedProject, PageHead, Progress, Thumb } from "../ui";
import EngineNotice from "../components/EngineNotice";

const FILTERS = [["all", "전체"], ["waiting", "대기"], ["running", "진행"], ["done", "완료"], ["failed", "실패"], ["approved", "승인"]] as const;

export default function VideoStudio() {
  const { projectId, run, go } = useApp();
  const [scenes] = useLoad(projectId ? () => api.get<Scene[]>(`/projects/${projectId}/storyboard`) : null, [projectId]);
  const [tasks] = useLoad(projectId ? () => api.get<Task[]>(`/tasks?project_id=${projectId}&kind=video&limit=500`) : null, [projectId]);
  const [filter, setFilter] = useState<string>("all");

  if (!projectId) return <NeedProject />;
  const latest = new Map<string, Task>();
  tasks?.forEach((t) => { if (t.shot_id && !latest.has(t.shot_id)) latest.set(t.shot_id, t); });
  const all = (scenes || []).flatMap((s) => s.shots.map((x) => ({ ...x, sceneNo: s.scene_number, task: latest.get(x.id) })));
  const bucket = (s: typeof all[number]) => {
    if (s.video_approved) return "approved";
    const st = s.task?.status;
    if (st === "queued") return "waiting";
    if (st === "submitted" || st === "processing") return "running";
    if (st === "failed") return "failed";
    if (s.video_path) return "done";
    return "none";
  };
  const counts: Record<string, number> = { all: all.length };
  all.forEach((s) => { const b = bucket(s); counts[b] = (counts[b] || 0) + 1; });
  const shown = filter === "all" ? all : all.filter((s) => bucket(s) === filter);
  const ready = all.filter((s) => s.image_approved && !s.video_path).length;

  return (
    <div>
      <PageHead title="영상 생성" sub="승인된 컷 이미지 + 영상 지시문 → Seedance 영상 · 진행률 · 결과 검수">
        <button onClick={() => go("export")}>편집 및 출력 →</button>
      </PageHead>
      <EngineNotice kinds={["video"]} />
      <GenerateBar kind="video" count={ready || all.filter((s) => !s.video_approved).length} />
      <div className="seg filter">
        {FILTERS.map(([k, l]) => <button key={k} className={filter === k ? "on" : ""} onClick={() => setFilter(k)}>{l} {counts[k] || 0}</button>)}
        {(counts.failed || 0) > 0 && <button className="ghost" onClick={() => run(() => api.post(`/projects/${projectId}/generate`, { kind: "video", only_failed: true }), "실패한 컷을 다시 등록했습니다")}>실패 컷만 재생성</button>}
      </div>
      {!shown.length ? <Empty title="해당하는 컷이 없습니다"><p>영상 생성에는 승인된 컷 이미지가 필요합니다.</p></Empty> : (
        <div className="media-grid video">
          {shown.map((s) => (
            <div key={s.id} className={`media-card${s.video_approved ? " approved" : ""}`}>
              <div className="mc-media">
                {s.video_path ? <Thumb path={s.video_path} bust={s.updated_at} kind="video" /> : <Thumb path={s.image_path} bust={s.updated_at} />}
              </div>
              <div className="mc-body">
                <div className="row between"><b>S{s.sceneNo}-{s.shot_number} · {s.duration}s</b>{s.task ? <Badge status={s.task.status} /> : <Badge>미생성</Badge>}</div>
                {s.task && ["submitted", "processing", "queued"].includes(s.task.status) && <Progress value={s.task.progress} />}
                {s.task?.status === "failed" && <div className="error-box small">{s.task.error}</div>}
                <small className="clamp2 muted" title={s.video_prompt}>{s.camera} · {s.video_prompt || "영상 프롬프트 없음"}</small>
                <ShotActions shot={s} compact />
                {s.task?.status === "failed" && <button className="small" onClick={() => run(() => api.post(`/tasks/${s.task!.id}/retry`), "재시도를 등록했습니다")}>같은 조건으로 재시도</button>}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
