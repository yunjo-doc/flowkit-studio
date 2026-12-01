import { useEffect, useState } from "react";
import { api, Character, Scene, Task } from "../api";
import ShotInspector, { ShotActions } from "../components/ShotInspector";
import EngineNotice from "../components/EngineNotice";
import { useApp, useLoad } from "../store";
import { Badge, Busy, Empty, Field, Modal, NeedProject, PageHead, Progress, Thumb } from "../ui";

const REVIEWABLE = new Set(["image_ready", "video_ready"]);

export default function Storyboard() {
  const { projectId, project, run, toast, go, focusShotId, setFocusShotId } = useApp();
  const [scenes, reload] = useLoad(projectId ? () => api.get<Scene[]>(`/projects/${projectId}/storyboard`) : null, [projectId]);
  const [chars] = useLoad(projectId ? () => api.get<Character[]>(`/projects/${projectId}/characters`) : null, [projectId]);
  const [tasks] = useLoad(projectId ? () => api.get<Task[]>(`/tasks?project_id=${projectId}&status=queued,submitted,processing,failed&limit=30`) : null, [projectId]);
  const [sceneId, setSceneId] = useState<string | null>(null);
  const [shotId, setShotId] = useState<string | null>(null);
  const [editScene, setEditScene] = useState<Partial<Scene> | null>(null);
  const [reviewId, setReviewId] = useState<string | null>(null);

  useEffect(() => {
    if (!scenes?.length) return;
    if (focusShotId) {
      const sc = scenes.find((s) => s.shots.some((x) => x.id === focusShotId));
      if (sc) { setSceneId(sc.id); setShotId(focusShotId); }
      setFocusShotId(null);
      return;
    }
    if (!sceneId || !scenes.some((s) => s.id === sceneId)) setSceneId(scenes[0].id);
  }, [scenes]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!projectId) return <NeedProject />;
  const scene = scenes?.find((s) => s.id === sceneId) || null;
  const shot = scene?.shots.find((s) => s.id === shotId) || null;
  const reviewShot = reviewId ? scenes?.flatMap((s) => s.shots).find((s) => s.id === reviewId) || null : null;
  const reviewScene = reviewShot ? scenes?.find((s) => s.shots.some((x) => x.id === reviewShot.id)) : null;
  const reviewVideo = !!reviewShot && reviewShot.status.startsWith("video") && !!reviewShot.video_path;

  const move = (idx: number, dir: -1 | 1) => {
    if (!scenes) return;
    const ids = scenes.map((s) => s.id);
    const j = idx + dir;
    if (j < 0 || j >= ids.length) return;
    [ids[idx], ids[j]] = [ids[j], ids[idx]];
    run(() => api.post(`/projects/${projectId}/scenes/reorder`, { ids })).then(reload);
  };
  const moveShot = (idx: number, dir: -1 | 1) => {
    if (!scene) return;
    const ids = scene.shots.map((s) => s.id);
    const j = idx + dir;
    if (j < 0 || j >= ids.length) return;
    [ids[idx], ids[j]] = [ids[j], ids[idx]];
    run(() => api.post(`/scenes/${scene.id}/shots/reorder`, { ids })).then(reload);
  };
  const saveScene = () => run(async () => {
    if (!editScene) return;
    const body = { title: editScene.title, location: editScene.location, time_of_day: editScene.time_of_day, summary: editScene.summary };
    const s = editScene.id ? await api.patch<Scene>(`/scenes/${editScene.id}`, body) : await api.post<Scene>(`/projects/${projectId}/scenes`, body);
    setEditScene(null); setSceneId(s.id); reload();
  }, "장면을 저장했습니다");

  const totalShots = scenes?.reduce((a, s) => a + s.shots.length, 0) || 0;
  const activeTasks = tasks?.filter((t) => t.status !== "failed") || [];
  const failed = tasks?.filter((t) => t.status === "failed") || [];

  return (
    <div className="storyboard-page">
      <PageHead title="스토리보드 제작" sub={<>{project?.name} · 장면 {scenes?.length || 0} · 컷 {totalShots}</>}>
        <Busy title="프롬프트가 비어 있는 컷만 채웁니다. 모두 채워져 있으면 전체를 다시 생성할지 묻습니다."
          onClick={async () => {
            const r = await run(() => api.post<{ composed: number; skipped: number }>(`/projects/${projectId}/compose-all?only_empty=true`, {}));
            if (!r) return;
            if (r.composed > 0) {
              toast(`빈 프롬프트 ${r.composed}개를 생성했습니다${r.skipped ? ` (이미 있는 ${r.skipped}개는 유지)` : ""}`);
            } else if (r.skipped > 0) {
              if (confirm(`모든 컷(${r.skipped}개)에 이미 프롬프트가 있습니다.\n현재 연출 설정으로 전체 프롬프트를 다시 생성할까요?\n(기존 프롬프트는 버전으로 보관되어 프롬프트 연구소에서 되돌릴 수 있습니다)`)) {
                const all = await run(() => api.post<{ composed: number }>(`/projects/${projectId}/compose-all?only_empty=false`, {}));
                if (all) toast(`프롬프트 ${all.composed}개를 다시 생성했습니다`);
              }
            } else {
              toast("프롬프트를 만들 컷이 없습니다", "info");
            }
            reload();
          }}>✦ 빈 프롬프트 일괄 생성</Busy>
        <Busy onClick={() => run(() => api.post<{ queued: any[]; skipped: any[] }>(`/projects/${projectId}/generate`, { kind: "image" }))
          .then((r) => { if (r) toast(`이미지 ${r.queued.length}건 등록 · 건너뜀 ${r.skipped.length}`); })}>전체 이미지 생성</Busy>
        <button onClick={() => go("videos")}>영상 생성 관리 →</button>
      </PageHead>

      <EngineNotice kinds={["image", "video"]} />
      {!scenes?.length ? (
        <Empty title="장면이 없습니다">
          <p>대본을 분석해 장면과 컷을 자동으로 만들거나 장면을 직접 추가하세요.</p>
          <div className="row gap center"><button className="primary" onClick={() => go("script")}>대본 제작으로 이동</button><button onClick={() => setEditScene({})}>장면 직접 추가</button></div>
        </Empty>
      ) : (
        <div className="sb-layout">
          {/* 왼쪽: 장면 목록 */}
          <section className="card sb-scenes">
            <div className="row between"><h3>장면</h3><button className="small" onClick={() => setEditScene({})}>+ 장면</button></div>
            {scenes.map((s, i) => {
              const done = s.shots.filter((x) => x.video_approved).length;
              return (
                <div key={s.id} className={`scene-item${s.id === sceneId ? " active" : ""}`} onClick={() => { setSceneId(s.id); setShotId(null); }}>
                  <div className="row between">
                    <b>S{s.scene_number}. {s.title || "제목 없음"}</b>
                    <span className="reorder">
                      <button className="ghost icon" onClick={(e) => { e.stopPropagation(); move(i, -1); }}>▲</button>
                      <button className="ghost icon" onClick={(e) => { e.stopPropagation(); move(i, 1); }}>▼</button>
                    </span>
                  </div>
                  <small className="muted">{s.location || "장소 미상"}{s.time_of_day ? ` · ${s.time_of_day}` : ""} · 컷 {s.shots.length} · {s.duration}초</small>
                  <Progress value={s.shots.length ? done / s.shots.length : 0} />
                </div>
              );
            })}
          </section>

          {/* 중앙: 컷 미리보기 */}
          <section className="sb-center">
            {scene && (
              <div className="card scene-bar">
                <div>
                  <b>S{scene.scene_number}. {scene.title}</b>
                  <div className="muted small">{scene.summary}</div>
                </div>
                <div className="row gap">
                  <button className="small" onClick={() => setEditScene(scene)}>장면 편집</button>
                  <Busy className="small" onClick={() => {
                    if (!confirm("Director 엔진으로 이 장면의 컷 구성을 다시 만들까요? (기존 컷은 교체됩니다)")) return Promise.resolve();
                    return run(() => api.post(`/scenes/${scene.id}/plan-shots`, { replace: true }), "컷을 다시 구성했습니다").then(reload);
                  }}>컷 재구성</Busy>
                  <button className="small" onClick={() => run(() => api.post(`/scenes/${scene.id}/shots`, {}), "컷을 추가했습니다").then(reload)}>+ 컷</button>
                  <Busy className="small" onClick={() => run(() => api.post<{ queued: any[] }>(`/projects/${projectId}/generate`, { kind: "image", scene_id: scene.id }))
                    .then((r) => { if (r) toast(`이미지 ${r.queued.length}건 등록`); })}>장면 이미지 생성</Busy>
                  <button className="small danger" onClick={() => confirm(`S${scene.scene_number} 장면과 컷을 삭제할까요?`) && run(() => api.del(`/scenes/${scene.id}`), "삭제했습니다").then(reload)}>삭제</button>
                </div>
              </div>
            )}
            {scene && !scene.shots.length && <Empty title="컷이 없습니다"><p>'컷 재구성' 또는 '+ 컷'으로 컷을 만드세요.</p></Empty>}
            <div className="shot-grid">
              {scene?.shots.map((s, i) => (
                <div key={s.id} className={`shot-card${s.id === shotId ? " active" : ""}`} onClick={() => setShotId(s.id)}>
                  <div className="shot-media">
                    {s.video_path ? <Thumb path={s.video_path} bust={s.updated_at} kind="video" /> : <Thumb path={s.image_path} bust={s.updated_at} />}
                    <span className="shot-no">#{s.shot_number}</span>
                    <span className="shot-dur">{s.duration}s</span>
                  </div>
                  <div className="shot-body">
                    <div className="row between">
                      <small className="muted">{s.composition} · {s.camera}</small>
                      <Badge status={s.status} title={REVIEWABLE.has(s.status) ? "클릭해 결과를 크게 보고 승인합니다" : undefined}
                        onClick={REVIEWABLE.has(s.status) ? () => { setShotId(s.id); setReviewId(s.id); } : undefined} />
                    </div>
                    <div className="clamp2 small">{s.action || <span className="muted">동작 없음</span>}</div>
                    {s.dialogue && <div className="clamp1 small dialogue">“{s.dialogue.split("\n")[0]}”</div>}
                    <div className="row between">
                      <span className="flags">
                        <span className={s.image_prompt ? "on" : ""} title="프롬프트">P</span>
                        <span className={s.image_approved ? "on" : s.image_path ? "half" : ""} title="이미지">I</span>
                        <span className={s.video_approved ? "on" : s.video_path ? "half" : ""} title="영상">V</span>
                      </span>
                      <span className="reorder" onClick={(e) => e.stopPropagation()}>
                        <button className="ghost icon" onClick={() => moveShot(i, -1)}>◀</button>
                        <button className="ghost icon" onClick={() => moveShot(i, 1)}>▶</button>
                        <button className="ghost icon" onClick={() => confirm("컷을 삭제할까요?") && run(() => api.del(`/shots/${s.id}`)).then(reload)}>✕</button>
                      </span>
                    </div>
                    <div onClick={(e) => e.stopPropagation()}><ShotActions shot={s} compact /></div>
                  </div>
                </div>
              ))}
            </div>
          </section>

          {/* 오른쪽: 컷 속성 */}
          <aside className="sb-right">
            {shot ? <ShotInspector key={shot.id} shotId={shot.id} characters={chars || []} onChanged={reload} />
              : <div className="card"><Empty title="컷을 선택하세요"><p>캐릭터 · 프롬프트 · 카메라 · 생성 설정을 편집합니다.</p></Empty></div>}
          </aside>
        </div>
      )}

      {/* 하단: 생성 대기열 */}
      {(activeTasks.length > 0 || failed.length > 0) && (
        <div className="queue-strip">
          <b>생성 대기열</b>
          {activeTasks.slice(0, 8).map((t) => (
            <div key={t.id} className="qs-item" onClick={() => t.shot_id && setShotId(t.shot_id)}>
              <span>S{t.scene_number}-{t.shot_number} {t.kind === "image" ? "이미지" : t.kind === "video" ? "영상" : "출력"}</span>
              <Badge status={t.status} />
              <Progress value={t.progress} />
            </div>
          ))}
          {failed.length > 0 && <button className="small danger" onClick={() => go("queue")}>실패 {failed.length}건 →</button>}
        </div>
      )}

      {reviewShot && (
        <Modal width={860} onClose={() => setReviewId(null)}
          title={`S${reviewScene?.scene_number ?? "?"}-${reviewShot.shot_number} ${reviewVideo ? "영상" : "이미지"} 검수`}
          footer={<><ShotActions shot={reviewShot} /><button onClick={() => setReviewId(null)}>닫기</button></>}>
          <div className="review-media">
            {reviewVideo ? <Thumb path={reviewShot.video_path} bust={reviewShot.updated_at} kind="video" />
              : <Thumb path={reviewShot.image_path} bust={reviewShot.updated_at} />}
          </div>
          <div className="row between"><small className="muted">{reviewShot.composition} · {reviewShot.camera} · {reviewShot.duration}초</small><Badge status={reviewShot.status} /></div>
          <div className="small">{reviewShot.action}</div>
          {reviewShot.dialogue && <div className="small dialogue">“{reviewShot.dialogue}”</div>}
          <p className="muted small">다른 후보 버전은 오른쪽 '결과·후보' 탭에서 비교·선택할 수 있습니다.</p>
        </Modal>
      )}

      {editScene && (
        <Modal title={editScene.id ? "장면 편집" : "장면 추가"} onClose={() => setEditScene(null)}
          footer={<><button onClick={() => setEditScene(null)}>취소</button><button className="primary" onClick={saveScene}>저장</button></>}>
          <Field label="제목"><input value={editScene.title || ""} onChange={(e) => setEditScene({ ...editScene, title: e.target.value })} /></Field>
          <div className="form-grid">
            <Field label="장소"><input value={editScene.location || ""} onChange={(e) => setEditScene({ ...editScene, location: e.target.value })} /></Field>
            <Field label="시간대" hint="새벽·아침·낮·오후·저녁·밤 등 — 조명 연출에 반영"><input value={editScene.time_of_day || ""} onChange={(e) => setEditScene({ ...editScene, time_of_day: e.target.value })} /></Field>
          </div>
          <Field label="요약"><textarea rows={3} value={editScene.summary || ""} onChange={(e) => setEditScene({ ...editScene, summary: e.target.value })} /></Field>
        </Modal>
      )}
    </div>
  );
}
