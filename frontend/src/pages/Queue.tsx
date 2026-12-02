import { useState } from "react";
import { api, Task } from "../api";
import { useApp, useLoad } from "../store";
import { Badge, Empty, fmtTime, Modal, PageHead, Progress } from "../ui";

const KIND: Record<string, string> = { image: "이미지", video: "영상", export: "출력", youtube_upload: "YouTube" };
const ERR: Record<string, string> = { auth: "인증 오류", quota: "사용량 초과", network: "네트워크", service: "서비스 오류", invalid: "잘못된 요청",
  unsupported: "미지원", interrupted: "중단됨" };

export default function Queue() {
  const { run, projectId, go } = useApp();
  const [status, setStatus] = useState("");
  const [mine, setMine] = useState(true);
  const q = new URLSearchParams();
  if (status) q.set("status", status);
  if (mine && projectId) q.set("project_id", projectId);
  const [tasks, reload] = useLoad(() => api.get<Task[]>(`/tasks?${q.toString()}`), [status, mine, projectId]);
  const [logFor, setLogFor] = useState<Task | null>(null);
  const [logs] = useLoad(logFor ? () => api.get<any[]>(`/tasks/${logFor.id}/logs`) : null, [logFor?.id]);
  const failed = tasks?.filter((t) => t.status === "failed").length || 0;

  return (
    <div>
      <PageHead title="작업 대기열" sub="작업 상태 · 재시도 · 취소 · 복구 — 앱을 종료해도 작업 상태는 다음 실행 때 복구됩니다">
        {projectId && <label className="check"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> 현재 프로젝트만</label>}
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">전체 상태</option>
          <option value="queued,submitted,processing">활성 (대기·진행)</option>
          <option value="queued">대기</option><option value="processing">진행 중</option>
          <option value="completed">완료</option><option value="failed">실패</option><option value="cancelled">취소</option>
        </select>
        {failed > 0 && <button onClick={() => run(() => api.post(`/tasks/retry-failed${mine && projectId ? `?project_id=${projectId}` : ""}`), "실패 작업을 다시 등록했습니다").then(reload)}>실패 {failed}건 모두 재시도</button>}
        <button className="ghost" onClick={() => run(() => api.del("/tasks/finished"), "완료·취소 작업을 정리했습니다").then(reload)}>완료 작업 정리</button>
      </PageHead>
      {!tasks?.length ? <Empty title="작업이 없습니다" /> : (
        <section className="card">
          <table className="table">
            <thead><tr><th>종류</th><th>대상</th><th>엔진</th><th>상태</th><th>진행</th><th>시도</th><th>오류</th><th>갱신</th><th /></tr></thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id}>
                  <td>{KIND[t.kind] || t.kind}</td>
                  <td>
                    {t.shot_id ? <a onClick={() => go("storyboard", { shotId: t.shot_id! })}>S{t.scene_number}-{t.shot_number}</a> : <span className="muted">{t.kind === "export" || t.kind === "youtube_upload" ? "프로젝트" : "캐릭터"}</span>}
                    {!mine && <small className="muted"> · {t.project_name}</small>}
                  </td>
                  <td><small>{t.provider_kind}{t.model ? ` / ${t.model}` : ""}</small></td>
                  <td><Badge status={t.status} />{t.phase && <small className="muted"> {t.phase}</small>}</td>
                  <td style={{ width: 110 }}><Progress value={t.status === "completed" ? 1 : t.progress} /></td>
                  <td>{t.attempts}/{t.max_attempts}</td>
                  <td className="err-cell" title={t.error || ""}>{t.error_kind && <span className="badge err">{ERR[t.error_kind] || t.error_kind}</span>} <small>{t.error?.slice(0, 80)}</small></td>
                  <td><small className="muted">{fmtTime(t.updated_at)}</small></td>
                  <td className="nowrap">
                    <button className="small ghost" onClick={() => setLogFor(t)}>로그</button>
                    {["queued", "submitted", "processing"].includes(t.status) && <button className="small" onClick={() => run(() => api.post(`/tasks/${t.id}/cancel`), "취소했습니다").then(reload)}>취소</button>}
                    {["failed", "cancelled"].includes(t.status) && <button className="small" onClick={() => run(() => api.post(`/tasks/${t.id}/retry`), "재시도를 등록했습니다").then(reload)}>재시도</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {logFor && (
        <Modal title={`작업 로그 — ${KIND[logFor.kind]} ${logFor.id}`} onClose={() => setLogFor(null)} width={820}>
          <div className="kv"><span>외부 작업 ID</span><b className="mono">{logFor.external_job_id || "-"}</b></div>
          <div className="kv"><span>결과</span><b className="mono">{logFor.result_paths?.join(", ") || "-"}</b></div>
          {logFor.prompt && <pre className="prompt-box">{logFor.prompt}</pre>}
          <pre className="log">{logs?.map((l) => `${l.created_at}  [${l.level}] ${l.message}`).join("\n")}</pre>
        </Modal>
      )}
    </div>
  );
}
