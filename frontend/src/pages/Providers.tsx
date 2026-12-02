import { useState } from "react";
import { api, ProviderRow, ProviderType } from "../api";
import { useApp, useLoad } from "../store";
import { Busy, Field, Modal, PageHead } from "../ui";

function ConfigForm({ type, value, onChange }: { type: ProviderType; value: Record<string, any>; onChange: (v: Record<string, any>) => void }) {
  return (
    <div className="form-grid">
      {type.config_schema.map((f) => (
        <Field key={f.key} label={f.label} wide={f.type === "textarea"} hint={f.hint}>
          {f.type === "select" ? (
            <select value={value[f.key] ?? ""} onChange={(e) => onChange({ ...value, [f.key]: e.target.value })}>
              {!f.options?.includes(value[f.key]) && value[f.key] ? <option value={value[f.key]}>{value[f.key]}</option> : null}
              {f.options?.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          ) : f.type === "bool" ? (
            <label className="check"><input type="checkbox" checked={!!value[f.key]} onChange={(e) => onChange({ ...value, [f.key]: e.target.checked })} /> 사용</label>
          ) : f.type === "textarea" ? (
            <textarea rows={2} className="mono" value={value[f.key] ?? ""} onChange={(e) => onChange({ ...value, [f.key]: e.target.value })} />
          ) : (
            <input type={f.type === "number" ? "number" : "text"} className={f.type === "path" ? "mono" : ""} value={value[f.key] ?? ""}
              onChange={(e) => onChange({ ...value, [f.key]: f.type === "number" ? +e.target.value : e.target.value })} />
          )}
        </Field>
      ))}
    </div>
  );
}

export default function Providers() {
  const { run, toast } = useApp();
  const [data, reload] = useLoad(() => api.get<{ providers: ProviderRow[]; defaults: Record<string, string>; secure_store: boolean }>("/providers"), []);
  const [types] = useLoad(() => api.get<ProviderType[]>("/providers/types"), [], false);
  const [edit, setEdit] = useState<{ row?: ProviderRow; kind: string; name: string; caps: string; config: Record<string, any>; key?: string } | null>(null);
  const [secret, setSecret] = useState<Record<string, string>>({});
  const [tests, setTests] = useState<Record<string, any>>({});
  const typeOf = (k: string) => types?.find((t) => t.kind === k);

  const save = () => run(async () => {
    if (!edit) return;
    const key = (edit.key || "").trim();
    const needsKey = !!typeOf(edit.kind)?.needs_secret;
    if (edit.row) {
      await api.patch(`/providers/${edit.row.id}`, { name: edit.name, capabilities: edit.caps, config: edit.config });
      if (key) await api.put(`/providers/${edit.row.id}/secret`, { value: key });
      toast(key ? "설정과 API 키를 저장했습니다" : "저장했습니다");
    } else {
      const r = await api.post<{ id: string; became_default?: string[] }>("/providers", { kind: edit.kind, name: edit.name, capabilities: edit.caps, config: edit.config });
      if (key) await api.put(`/providers/${r.id}/secret`, { value: key });
      const d = (r.became_default || []).map((c) => (c === "image" ? "이미지" : "영상"));
      const tail = needsKey && !key ? " 카드에서 API 키를 저장하세요." : key ? " API 키도 저장했습니다. '연결 테스트'로 확인하세요." : "";
      toast((d.length ? `추가했습니다 — 기본 ${d.join("·")} 엔진으로 지정됨.` : "추가했습니다.") + tail);
    }
    setEdit(null); reload();
  });

  return (
    <div>
      <PageHead title="AI 엔진 관리" sub="Provider 설정 · 연결 테스트 · 사용량 — 엔진을 교체해도 제작 데이터는 그대로 재사용됩니다">
        <select onChange={(e) => {
          const t = typeOf(e.target.value);
          if (t) setEdit({ kind: t.kind, name: t.label, caps: t.capabilities.join(","), config: Object.fromEntries(t.config_schema.map((f) => [f.key, f.default])) });
          e.target.value = "";
        }} value="">
          <option value="">+ Provider 추가…</option>
          {types?.map((t) => <option key={t.kind} value={t.kind}>{t.label}</option>)}
        </select>
      </PageHead>
      {data && !data.secure_store && <div className="banner warn">Windows 자격 증명 저장소를 사용할 수 없어 인증정보를 저장할 수 없습니다.</div>}
      <div className="banner info">비공식 API와 자동 로그인·다중 계정 자동화는 서비스 약관과 계정 보안에 영향을 줄 수 있습니다. 공식 인증 경로를 우선하고, 처음에는 드라이런과 소량 테스트로 검증하세요.</div>

      <div className="cards">
        {data?.providers.map((p) => {
          const t = typeOf(p.kind);
          const test = tests[p.id];
          return (
            <div key={p.id} className={`card provider-card${p.enabled ? "" : " disabled"}`}>
              <div className="row between">
                <div><b>{p.name}</b> <span className="badge muted">{t?.label || p.kind}</span></div>
                <label className="check"><input type="checkbox" checked={!!p.enabled} onChange={(e) => run(() => api.patch(`/providers/${p.id}`, { enabled: e.target.checked })).then(reload)} /> 사용</label>
              </div>
              <small className="muted">{t?.description}</small>
              <div className="row gap wrap">
                {p.capabilities.split(",").map((c) => (
                  <label key={c} className="check">
                    <input type="radio" name={`def-${c}`} checked={data.defaults[c] === p.id}
                      onChange={() => run(() => api.put("/providers/defaults", { [c]: p.id }), `기본 ${c === "image" ? "이미지" : "영상"} 엔진으로 지정했습니다`).then(reload)} />
                    기본 {c === "image" ? "이미지" : "영상"} 엔진
                  </label>
                ))}
              </div>
              <div className="counts small"><span>요청 <b>{p.usage.total}</b></span><span>완료 <b>{p.usage.completed}</b></span><span>실패 <b>{p.usage.failed}</b></span></div>
              {t?.needs_secret && (
                <div className="row gap">
                  <input type="password" placeholder={p.has_secret ? "API 키 저장됨 (변경하려면 입력)" : "API 키를 입력하고 저장 →"} value={secret[p.id] || ""}
                    onChange={(e) => setSecret({ ...secret, [p.id]: e.target.value })} autoComplete="off" />
                  <button className="small" disabled={!secret[p.id]} onClick={() => run(() => api.put(`/providers/${p.id}/secret`, { value: secret[p.id] }), "자격 증명 저장소에 저장했습니다")
                    .then(() => { setSecret({ ...secret, [p.id]: "" }); reload(); })}>저장</button>
                  {p.has_secret && <button className="small ghost" onClick={() => run(() => api.del(`/providers/${p.id}/secret`), "삭제했습니다").then(reload)}>삭제</button>}
                </div>
              )}
              {test && <div className={test.ok ? "info-box" : "error-box"}>{test.message}{test.scripts?.length ? <div className="small">scripts: {test.scripts.join(", ")}</div> : null}</div>}
              <div className="row gap">
                <Busy className="small" onClick={() => api.post(`/providers/${p.id}/test`).then((r) => setTests({ ...tests, [p.id]: r })).catch((e) => toast(e.message, "err"))}>연결 테스트</Busy>
                <button className="small" onClick={() => setEdit({ row: p, kind: p.kind, name: p.name, caps: p.capabilities, config: { ...p.config } })}>설정</button>
                <button className="small danger" onClick={() => confirm(`${p.name} Provider를 삭제할까요?`) && run(() => api.del(`/providers/${p.id}`), "삭제했습니다").then(reload)}>삭제</button>
              </div>
            </div>
          );
        })}
      </div>

      {edit && typeOf(edit.kind) && (
        <Modal title={edit.row ? `${edit.name} 설정` : "Provider 추가"} onClose={() => setEdit(null)} width={760}
          footer={<><button onClick={() => setEdit(null)}>취소</button><button className="primary" onClick={save}>저장</button></>}>
          <p className="muted">{typeOf(edit.kind)!.description}</p>
          <div className="form-grid">
            <Field label="이름"><input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            {typeOf(edit.kind)!.needs_secret && (
              <Field label={edit.kind === "dreamina_cli" ? "세션 ID" : "API 키"}
                hint={edit.row?.has_secret ? "이미 저장됨 — 바꿀 때만 입력하세요. Windows 자격 증명 관리자에 저장됩니다" : "Windows 자격 증명 관리자에 저장됩니다"}>
                <input type="password" autoComplete="off" className="mono"
                  placeholder={edit.kind === "openai" ? "sk-…" : edit.kind === "gemini" ? "AIza…" : ""}
                  value={edit.key || ""} onChange={(e) => setEdit({ ...edit, key: e.target.value })} />
              </Field>
            )}
            <Field label="지원 기능">
              <div className="row gap">
                {["image", "video"].filter((c) => typeOf(edit.kind)!.capabilities.includes(c)).map((c) => (
                  <label key={c} className="check"><input type="checkbox" checked={edit.caps.split(",").includes(c)}
                    onChange={(e) => { const s = new Set(edit.caps.split(",").filter(Boolean)); e.target.checked ? s.add(c) : s.delete(c); setEdit({ ...edit, caps: [...s].join(",") }); }} />
                    {c === "image" ? "이미지" : "영상"}</label>
                ))}
              </div>
            </Field>
          </div>
          <ConfigForm type={typeOf(edit.kind)!} value={edit.config} onChange={(config) => setEdit({ ...edit, config })} />
          {edit.kind === "dreamina_cli" && (
            <div className="info-box small">치환자: {"{python} {prompt} {ratio} {duration} {image} {model} {resolution} {job_id} {output_dir}"}<br />
              CLI 출력(JSON 또는 텍스트)에서 결과 URL·파일 경로를 자동으로 찾습니다. 작업 ID만 반환하는 CLI는 상태 조회 명령을 설정하세요.</div>
          )}
        </Modal>
      )}
    </div>
  );
}
