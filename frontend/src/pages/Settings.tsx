import { useEffect, useState } from "react";
import { api } from "../api";
import { YouTubeAccount } from "../components/YouTube";
import { useApp, useLoad } from "../store";
import { Busy, Field, fmtBytes, PageHead, Progress } from "../ui";

export default function Settings() {
  const { run, toast, engine } = useApp();
  const [s, reload] = useLoad(() => api.get<any>("/settings"), [], false);
  const [values, setValues] = useState<Record<string, any>>({});
  const [root, setRoot] = useState("");
  useEffect(() => { if (s) { setValues(s.values); setRoot(s.bootstrap_data_root || s.data_root); } }, [s]);
  if (!s) return <div className="spinner" />;
  const set = (k: string, v: any) => setValues({ ...values, [k]: v });
  const st = s.storage;

  return (
    <div>
      <PageHead title="환경 설정" sub="저장 경로 · 동시 실행 제한 · 기본 연출 스타일 · 유지보수">
        <button className="primary" onClick={() => run(() => api.put("/settings", { values }), "설정을 저장했습니다").then(reload)}>저장</button>
      </PageHead>
      <div className="grid2">
        <section className="card col">
          <h3>저장 경로</h3>
          <Field label="데이터 루트" hint="프로젝트·DB·캐시·백업이 저장됩니다. 변경은 엔진 재시작 후 적용되며 기존 데이터는 자동으로 옮기지 않습니다.">
            <div className="row gap"><input className="mono" value={root} onChange={(e) => setRoot(e.target.value)} />
              <button onClick={() => run(() => api.put("/settings/data-root", { path: root }), "저장했습니다. 엔진을 재시작하면 적용됩니다").then(reload)} disabled={root === s.data_root}>변경</button></div>
          </Field>
          <div className="kv"><span>현재 사용 중</span><b className="mono">{s.data_root}</b></div>
          <div className="kv"><span>DB</span><b className="mono">{s.data_root}\database\flowkit.db</b></div>
          <div className="kv"><span>디스크 여유</span><b>{fmtBytes(st.free)} / {fmtBytes(st.total)}</b></div>
          <Progress value={st.used / st.total} />
          <div className="kv"><span>데이터 크기</span><b>{fmtBytes(st.data_size)}</b></div>
          {st.free < 5 * 1024 ** 3 && <div className="warn-box">디스크 여유 공간이 5GB 미만입니다.</div>}
          <div className="row gap">
            <Busy onClick={() => run(() => api.post<{ removed: number }>("/maintenance/clean-temp")).then((r) => r && toast(`임시 파일 ${r.removed}개를 정리했습니다`)).then(reload)}>임시 파일 정리</Busy>
            <Busy onClick={() => run(() => api.post<{ path: string }>("/maintenance/backup")).then((r) => r && toast(`백업: ${r.path}`))}>DB 지금 백업</Busy>
          </div>
        </section>

        <YouTubeAccount />

        <section className="card col">
          <h3>생성 작업</h3>
          <div className="form-grid">
            <Field label="동시 실행 제한" hint="외부 생성 요청을 동시에 몇 개까지 처리할지"><input type="number" min={1} max={8} value={values.max_concurrency ?? 2} onChange={(e) => set("max_concurrency", +e.target.value)} /></Field>
            <Field label="최대 재시도 횟수" hint="네트워크·일시 장애만 재시도 (인증·사용량 오류는 즉시 실패)"><input type="number" min={1} max={10} value={values.max_attempts ?? 3} onChange={(e) => set("max_attempts", +e.target.value)} /></Field>
            <Field label="기본 연출 스타일"><select value={values.default_style} onChange={(e) => set("default_style", e.target.value)}>{s.styles.map((x: string) => <option key={x}>{x}</option>)}</select></Field>
            <Field label="기본 컷 길이(초)"><select value={values.default_duration} onChange={(e) => set("default_duration", +e.target.value)}><option>5</option><option>10</option></select></Field>
          </div>
          <label className="check"><input type="checkbox" checked={!!values.require_image_approval} onChange={(e) => set("require_image_approval", e.target.checked)} /> 영상 생성 전 이미지 승인 필수</label>
          <label className="check"><input type="checkbox" checked={!!values.auto_backup} onChange={(e) => set("auto_backup", e.target.checked)} /> 종료 시 DB 자동 백업 (최근 10개 보관)</label>

          <h3>시스템</h3>
          <div className="kv"><span>엔진 버전</span><b>{s.version}</b></div>
          <div className="kv"><span>FFmpeg</span><b className={s.ffmpeg ? "mono" : "err-text"}>{s.ffmpeg || "없음 — PATH에 ffmpeg를 추가하세요"}</b></div>
          <div className="kv"><span>FFprobe</span><b className="mono">{s.ffprobe || "없음"}</b></div>
          <div className="kv"><span>자격 증명 저장소</span><b>{s.secure_store ? "Windows 자격 증명 관리자" : "사용 불가"}</b></div>
          {engine && <>
            <div className="kv"><span>Python</span><b className="mono">{engine.python}</b></div>
            <div className="kv"><span>엔진 폴더</span><b className="mono">{engine.engine_dir}</b></div>
          </>}
        </section>
      </div>
    </div>
  );
}
