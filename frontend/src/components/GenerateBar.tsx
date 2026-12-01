import { useState } from "react";
import { api, ProviderRow } from "../api";
import { useApp, useLoad } from "../store";
import { Busy } from "../ui";

/** 이미지/영상 일괄 생성 설정 + 예상 비용 표시 */
export default function GenerateBar({ kind, sceneId, count }: { kind: "image" | "video"; sceneId?: string; count: number }) {
  const { projectId, project, run, toast } = useApp();
  const [prov] = useLoad(() => api.get<{ providers: ProviderRow[]; defaults: Record<string, string> }>("/providers"), [], false);
  const [providerId, setProviderId] = useState("");
  const [model, setModel] = useState("");
  const [ratio, setRatio] = useState("");
  const [mode, setMode] = useState<"missing" | "failed" | "all">("missing");
  const pid = providerId || prov?.defaults[kind] || "";
  const [est] = useLoad(projectId && pid ? () => api.get<any>(`/projects/${projectId}/estimate?kind=${kind}&count=${count}&provider_id=${pid}`) : null, [projectId, pid, count, kind], false);
  const usable = prov?.providers.filter((p) => p.enabled && p.capabilities.includes(kind)) || [];

  const go = () => run(() => api.post<{ queued: any[]; skipped: any[] }>(`/projects/${projectId}/generate`, {
    kind, scene_id: sceneId || undefined, provider_id: pid || undefined, model: model || undefined, ratio: ratio || undefined,
    only_missing: mode === "missing", only_failed: mode === "failed",
  })).then((r) => r && toast(`${kind === "image" ? "이미지" : "영상"} ${r.queued.length}건 등록 · 건너뜀 ${r.skipped.length}건`));

  return (
    <div className="card gen-bar">
      <label className="inline">엔진
        <select value={pid} onChange={(e) => setProviderId(e.target.value)}>
          {usable.map((p) => <option key={p.id} value={p.id}>{p.name}{prov?.defaults[kind] === p.id ? " (기본)" : ""}</option>)}
        </select>
      </label>
      <label className="inline">모델 <input placeholder="Provider 기본값" value={model} onChange={(e) => setModel(e.target.value)} style={{ width: 140 }} /></label>
      {kind === "image" && (
        <label className="inline">비율
          <select value={ratio} onChange={(e) => setRatio(e.target.value)}>
            <option value="">프로젝트 ({project?.aspect_ratio})</option>
            {["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"].map((r) => <option key={r}>{r}</option>)}
          </select>
        </label>
      )}
      <label className="inline">대상
        <select value={mode} onChange={(e) => setMode(e.target.value as any)}>
          <option value="missing">결과 없는 컷</option>
          <option value="failed">실패한 컷만</option>
          <option value="all">승인 안 된 모든 컷</option>
        </select>
      </label>
      <div className="grow" />
      <div className="est">
        {est?.ok ? <>예상: <b>{est.total ?? "?"}</b> 크레딧 <small className="muted">({est.note})</small></> : <small className="muted">{est?.message}</small>}
      </div>
      <Busy className="primary" onClick={go}>{kind === "image" ? "이미지" : "영상"} 일괄 생성</Busy>
    </div>
  );
}
