import { useEffect, useState } from "react";
import { api, Character, Check, Shot, Task } from "../api";
import { useApp, useLoad } from "../store";
import { Badge, Busy, Field, Progress, Thumb } from "../ui";

interface ShotDetail extends Shot {
  scene?: { scene_number: number };
  candidates: { id: string; kind: string; path: string; version: number; created_at: string }[];
  tasks: Task[];
}

export function useSettingsPresets() {
  const [s] = useLoad(() => api.get<any>("/settings"), [], false);
  return s?.presets as { compositions: string[]; camera_moves: string[]; durations: number[] } | undefined;
}

/** 컷 하나의 생성·승인 동작 버튼 묶음 (스토리보드·이미지·영상 화면 공용) */
export function ShotActions({ shot, compact }: { shot: Shot; compact?: boolean }) {
  const { run, toast } = useApp();
  const gen = (kind: "image" | "video") => run(() => api.post<{ duplicate: boolean }>(`/shots/${shot.id}/generate/${kind}`, {}))
    .then((r) => r && toast(r.duplicate ? "이미 진행 중인 작업이 있습니다" : `${kind === "image" ? "이미지" : "영상"} 생성을 대기열에 등록했습니다`, r.duplicate ? "info" : "ok"));
  const approve = (kind: string, approved: boolean) => run(() => api.post(`/shots/${shot.id}/approve`, { kind, approved }));
  const c = compact ? "small" : "";
  return (
    <div className="shot-actions">
      <Busy className={c} onClick={() => gen("image")}>{shot.image_path ? "이미지 재생성" : "이미지 생성"}</Busy>
      {shot.image_path && (shot.image_approved
        ? <button className={`${c} ok`} onClick={() => approve("image", false)}>✓ 이미지 승인됨</button>
        : <button className={`${c} primary`} onClick={() => approve("image", true)}>이미지 승인</button>)}
      <Busy className={c} disabled={!shot.image_approved} title={!shot.image_approved ? "이미지 승인 후 영상 제작" : ""}
        onClick={() => gen("video")}>{shot.video_path ? "영상 재생성" : "영상 제작"}</Busy>
      {shot.video_path && (shot.video_approved
        ? <button className={`${c} ok`} onClick={() => approve("video", false)}>✓ 영상 승인됨</button>
        : <button className={`${c} primary`} onClick={() => approve("video", true)}>영상 승인</button>)}
    </div>
  );
}

export default function ShotInspector({ shotId, characters, onChanged }: {
  shotId: string; characters: Character[]; onChanged?: () => void;
}) {
  const { run, go } = useApp();
  const presets = useSettingsPresets();
  const [shot, reload] = useLoad(() => api.get<ShotDetail>(`/shots/${shotId}`), [shotId]);
  const [checks, reloadChecks] = useLoad(() => api.get<{ checks: Check[]; consistency: any[] }>(`/shots/${shotId}/validate`), [shotId]);
  const [form, setForm] = useState<Partial<Shot>>({});
  const [tab, setTab] = useState<"direct" | "prompt" | "result">("direct");

  useEffect(() => { if (shot) setForm({ ...shot }); }, [shot?.id, shot?.updated_at]);
  if (!shot) return <div className="card inspector"><div className="spinner" /></div>;

  const dirtyKeys = (["duration", "camera", "composition", "lighting", "action", "dialogue", "characters", "image_prompt", "video_prompt", "negative_prompt"] as (keyof Shot)[])
    .filter((k) => JSON.stringify(form[k]) !== JSON.stringify(shot[k]));
  const save = () => run(async () => {
    const body: Record<string, unknown> = {};
    dirtyKeys.forEach((k) => (body[k] = form[k]));
    await api.patch(`/shots/${shot.id}`, body);
    reload(); reloadChecks(); onChanged?.();
  }, "컷을 저장했습니다");
  const compose = () => run(async () => {
    if (dirtyKeys.length) await api.patch(`/shots/${shot.id}`, Object.fromEntries(dirtyKeys.map((k) => [k, form[k]])));
    await api.post(`/shots/${shot.id}/compose`, {});
    reload(); reloadChecks(); onChanged?.(); setTab("prompt");
  }, "연출 정보로 프롬프트를 생성했습니다 (새 버전 저장)");
  const toggleChar = (name: string) => {
    const cur = form.characters || [];
    setForm({ ...form, characters: cur.includes(name) ? cur.filter((x) => x !== name) : [...cur, name] });
  };
  const active = shot.tasks.find((t) => ["queued", "submitted", "processing"].includes(t.status));
  const lastFail = shot.tasks.find((t) => t.status === "failed");

  return (
    <div className="card inspector">
      <div className="row between">
        <h3>{shot.scene ? `S${shot.scene.scene_number}-` : ""}{shot.shot_number} 컷</h3>
        <Badge status={shot.status} />
      </div>
      {active && <div className="info-box"><b>{active.kind === "image" ? "이미지" : "영상"} 생성 중</b> <Badge status={active.status} /><Progress value={active.progress} /></div>}
      {lastFail && !active && shot.status === "failed" && <div className="error-box">최근 실패: {lastFail.error}</div>}

      <div className="tabs">
        <button className={tab === "direct" ? "on" : ""} onClick={() => setTab("direct")}>연출</button>
        <button className={tab === "prompt" ? "on" : ""} onClick={() => setTab("prompt")}>프롬프트</button>
        <button className={tab === "result" ? "on" : ""} onClick={() => setTab("result")}>결과·후보</button>
      </div>

      {tab === "direct" && (
        <div className="col">
          <div className="form-grid">
            <Field label="구도">
              <input list="dl-comp" value={form.composition || ""} onChange={(e) => setForm({ ...form, composition: e.target.value })} />
            </Field>
            <Field label="카메라 움직임">
              <input list="dl-cam" value={form.camera || ""} onChange={(e) => setForm({ ...form, camera: e.target.value })} />
            </Field>
            <Field label="길이(초)">
              <select value={form.duration || 5} onChange={(e) => setForm({ ...form, duration: +e.target.value })}>
                {(presets?.durations || [5, 10]).map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            </Field>
          </div>
          <datalist id="dl-comp">{presets?.compositions.map((c) => <option key={c} value={c} />)}</datalist>
          <datalist id="dl-cam">{presets?.camera_moves.map((c) => <option key={c} value={c} />)}</datalist>
          <Field label="조명"><input value={form.lighting || ""} onChange={(e) => setForm({ ...form, lighting: e.target.value })} /></Field>
          <Field label="동작 / 사건"><textarea rows={3} value={form.action || ""} onChange={(e) => setForm({ ...form, action: e.target.value })} /></Field>
          <Field label="대사 (자막으로 출력)"><textarea rows={2} value={form.dialogue || ""} onChange={(e) => setForm({ ...form, dialogue: e.target.value })} /></Field>
          <Field label="등장 캐릭터">
            <div className="chips">
              {characters.map((c) => (
                <button key={c.id} className={`chip toggle${(form.characters || []).includes(c.name) ? " on" : ""}`} onClick={() => toggleChar(c.name)}>
                  {c.name} <small>{c.code}</small>
                </button>
              ))}
              {(form.characters || []).filter((n) => !characters.some((c) => c.name === n)).map((n) => (
                <button key={n} className="chip toggle on warn" title="미등록 캐릭터" onClick={() => toggleChar(n)}>{n} ⚠</button>
              ))}
            </div>
          </Field>
        </div>
      )}

      {tab === "prompt" && (
        <div className="col">
          <Field label="이미지 프롬프트"><textarea rows={6} className="mono" value={form.image_prompt || ""} onChange={(e) => setForm({ ...form, image_prompt: e.target.value })} /></Field>
          <Field label="영상 프롬프트 (Seedance)"><textarea rows={5} className="mono" value={form.video_prompt || ""} onChange={(e) => setForm({ ...form, video_prompt: e.target.value })} /></Field>
          <Field label="네거티브"><textarea rows={2} className="mono" value={form.negative_prompt || ""} onChange={(e) => setForm({ ...form, negative_prompt: e.target.value })} /></Field>
          <button className="ghost small" onClick={() => go("prompts", { shotId: shot.id })}>프롬프트 연구소에서 버전 비교 →</button>
        </div>
      )}

      {tab === "result" && (
        <div className="col">
          <div className="grid2 tight">
            <div><h4>현재 이미지 {shot.image_approved ? <span className="badge ok">승인</span> : null}</h4><Thumb path={shot.image_path} bust={shot.updated_at} /></div>
            <div><h4>현재 영상 {shot.video_approved ? <span className="badge ok">승인</span> : null}</h4><Thumb path={shot.video_path} bust={shot.updated_at} kind="video" /></div>
          </div>
          {shot.candidates.length > 0 && <>
            <h4>생성 이력 ({shot.candidates.length}) <small className="muted">— 클릭해 현재 결과로 지정</small></h4>
            <div className="thumb-grid">
              {shot.candidates.map((a) => (
                <div key={a.id} className={`cand${a.path === shot.image_path || a.path === shot.video_path ? " on" : ""}`}
                  onClick={() => run(() => api.post(`/shots/${shot.id}/select-candidate`, { asset_id: a.id }), "현재 결과로 지정했습니다").then(() => { reload(); onChanged?.(); })}>
                  {a.kind === "image" ? <Thumb path={a.path} /> : <div className="thumb video-badge">▶ 영상</div>}
                  <small>{a.kind === "image" ? "이미지" : "영상"} v{a.version}</small>
                </div>
              ))}
            </div>
          </>}
        </div>
      )}

      <div className="row gap wrap">
        <button className="primary" disabled={!dirtyKeys.length} onClick={save}>저장{dirtyKeys.length ? ` (${dirtyKeys.length})` : ""}</button>
        <button onClick={compose}>✦ 프롬프트 자동 생성</button>
      </div>
      <ShotActions shot={shot} />

      <div className="checks">
        <h4>자동 검증</h4>
        {checks?.checks.map((c) => (
          <div key={c.id} className={`check-row ${c.ok ? "ok" : "bad"}`}>
            <span>{c.ok ? "✓" : "!"}</span><div><b>{c.label}</b><small>{c.detail}</small></div>
          </div>
        ))}
        {checks?.consistency.filter((i) => i.code !== "outfit_conflict" && i.code !== "hair_change").map((i, k) => (
          <div key={k} className={`check-row ${i.level === "info" ? "info" : "bad"}`}><span>i</span><div><small>{i.message}</small></div></div>
        ))}
      </div>
    </div>
  );
}
