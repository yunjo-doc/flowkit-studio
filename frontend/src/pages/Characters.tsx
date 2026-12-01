import { useEffect, useRef, useState } from "react";
import { api, Character } from "../api";
import { useApp, useLoad } from "../store";
import { Busy, Empty, Field, NeedProject, PageHead, Thumb } from "../ui";

const FIELDS: { key: keyof Character; label: string; ph: string }[] = [
  { key: "age", label: "연령대", ph: "30대 초반" },
  { key: "gender", label: "성별", ph: "남성" },
  { key: "face", label: "얼굴 특징", ph: "갸름한 얼굴, 짙은 눈썹" },
  { key: "hair", label: "헤어스타일", ph: "짧은 검은 머리" },
  { key: "outfit", label: "의상", ph: "베이지색 코트, 흰 셔츠, 어두운 바지" },
  { key: "body", label: "체형", ph: "보통 체형" },
  { key: "personality", label: "성격", ph: "차분하고 다정함" },
  { key: "extra", label: "추가 특징", ph: "왼쪽 손목에 은색 시계" },
];

export default function Characters() {
  const { projectId, run } = useApp();
  const [list, reload] = useLoad(projectId ? () => api.get<Character[]>(`/projects/${projectId}/characters`) : null, [projectId]);
  const [selId, setSelId] = useState<string | null>(null);
  const [form, setForm] = useState<Partial<Character> | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const sel = list?.find((c) => c.id === selId) || null;
  useEffect(() => { if (!selId && list?.length) setSelId(list[0].id); }, [list, selId]);
  useEffect(() => { setForm(sel ? { ...sel } : null); }, [sel?.id, sel?.updated_at]);

  if (!projectId) return <NeedProject />;

  const add = () => run(async () => {
    const name = prompt("캐릭터 이름");
    if (!name) return;
    const c = await api.post<Character>(`/projects/${projectId}/characters`, { name });
    setSelId(c.id); reload();
  });
  const save = (extra: Record<string, unknown> = {}, regen = false) => run(async () => {
    if (!form || !sel) return;
    const body: Record<string, unknown> = { ...extra };
    for (const f of [...FIELDS.map((x) => x.key), "name", "fixed_prompt"] as (keyof Character)[]) {
      if (form[f] !== sel[f]) body[f] = form[f];
    }
    await api.patch(`/characters/${sel.id}${regen ? "?regenerate_prompt=true" : ""}`, body);
    reload();
  }, "저장했습니다");

  return (
    <div>
      <PageHead title="캐릭터 관리" sub="캐릭터 프로필 · 참조 이미지 · 고정 프롬프트로 장면 간 일관성 유지">
        <button className="primary" onClick={add}>+ 캐릭터</button>
      </PageHead>
      {!list?.length ? <Empty title="등록된 캐릭터가 없습니다"><p>대본 분석 결과를 반영하면 등장인물이 자동 등록됩니다.</p><button className="primary" onClick={add}>직접 추가</button></Empty> : (
        <div className="three-col">
          <section className="card list-panel">
            {list.map((c) => (
              <button key={c.id} className={`char-row${c.id === selId ? " active" : ""}`} onClick={() => setSelId(c.id)}>
                <Thumb path={c.reference_path} bust={c.updated_at} className="avatar" />
                <div><b>{c.name}</b><small>{c.code}{c.age ? ` · ${c.age}` : ""}</small></div>
                {c.approved ? <span className="badge ok">승인</span> : <span className="badge muted">초안</span>}
              </button>
            ))}
          </section>

          {sel && form && (
            <section className="card col">
              <div className="row between">
                <h3>{sel.code} 프로필</h3>
                <div className="row gap">
                  <button className="small danger" onClick={() => confirm(`${sel.name} 캐릭터를 삭제할까요?`) && run(() => api.del(`/characters/${sel.id}`), "삭제했습니다").then(() => { setSelId(null); reload(); })}>삭제</button>
                  <button className="small" onClick={() => save({}, true)}>고정 프롬프트 다시 생성</button>
                  <button className="primary small" onClick={() => save()}>저장</button>
                </div>
              </div>
              <div className="form-grid">
                <Field label="이름"><input value={form.name || ""} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
                {FIELDS.map((f) => (
                  <Field key={f.key} label={f.label}>
                    <input value={(form[f.key] as string) || ""} placeholder={f.ph} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                  </Field>
                ))}
              </div>
              <Field label="고정 프롬프트" hint="모든 장면의 이미지 프롬프트에 캐릭터 ID와 함께 반영됩니다. 외모 필드를 바꾸면 자동으로 다시 만들어집니다." wide>
                <textarea rows={8} className="mono" value={form.fixed_prompt || ""} onChange={(e) => setForm({ ...form, fixed_prompt: e.target.value })} />
              </Field>
            </section>
          )}

          {sel && (
            <section className="card col">
              <h3>참조 이미지</h3>
              <Thumb path={sel.reference_path} bust={sel.updated_at} className="ref-main" />
              <div className="row gap wrap">
                <button className="small" onClick={() => fileRef.current?.click()}>이미지 업로드</button>
                <Busy className="small" onClick={() => run(() => api.post(`/characters/${sel.id}/generate-reference`, {}), "기준 이미지 생성을 대기열에 등록했습니다")}>AI로 기준 이미지 생성</Busy>
                <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) run(() => api.upload(`/characters/${sel.id}/references`, f), "참조 이미지를 등록했습니다").then(reload);
                  e.target.value = "";
                }} />
              </div>
              {sel.assets.length > 1 && <>
                <h4>후보 ({sel.assets.length})</h4>
                <div className="thumb-grid">
                  {sel.assets.map((a) => (
                    <div key={a.id} className={`cand${a.path === sel.reference_path ? " on" : ""}`}
                      onClick={() => run(() => api.post(`/characters/${sel.id}/references/select?asset_id=${a.id}`), "기준 이미지로 지정했습니다").then(reload)}>
                      <Thumb path={a.path} />
                    </div>
                  ))}
                </div>
              </>}
              <div className="approve-box">
                {sel.approved
                  ? <button onClick={() => run(() => api.patch(`/characters/${sel.id}`, { approved: false })).then(reload)}>승인 해제</button>
                  : <button className="primary" disabled={!sel.reference_path} onClick={() => run(() => api.patch(`/characters/${sel.id}`, { approved: true }), "프로필을 승인했습니다").then(reload)}>프로필 승인</button>}
                <small className="muted">프롬프트와 참조 이미지는 일관성을 높이는 수단이며 완전한 동일성을 보장하지 않습니다. 생성 결과를 확인하고 승인하세요.</small>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
