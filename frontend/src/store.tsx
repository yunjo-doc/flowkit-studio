import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, EngineState, nativeEngine, Project } from "./api";

export type PageId =
  | "dashboard" | "projects" | "script" | "characters" | "storyboard" | "prompts"
  | "images" | "videos" | "export" | "providers" | "queue" | "settings";

interface Toast { id: number; kind: "ok" | "err" | "info"; text: string }

interface Ctx {
  page: PageId;
  go: (p: PageId, opts?: { shotId?: string }) => void;
  projectId: string | null;
  project: Project | null;
  setProjectId: (id: string | null) => void;
  refreshProject: () => void;
  focusShotId: string | null;
  setFocusShotId: (id: string | null) => void;
  tick: number;              // 엔진 이벤트가 오면 증가 → 화면이 다시 불러온다
  engine: EngineState | null;
  engineOnline: boolean;
  toast: (text: string, kind?: Toast["kind"]) => void;
  toasts: Toast[];
  run: <T>(fn: () => Promise<T>, okText?: string) => Promise<T | undefined>;
}

const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

const LS_PROJECT = "flowkit.projectId";

export function AppProvider({ children }: { children: ReactNode }) {
  // 주소 해시(#/storyboard/프로젝트ID)로 화면과 프로젝트를 복원한다
  const initial = location.hash.replace(/^#\/?/, "").split("/");
  const [page, setPage] = useState<PageId>((initial[0] as PageId) || "dashboard");
  const [projectId, setPid] = useState<string | null>(() => {
    if (initial[1]) return initial[1];
    try { return localStorage.getItem(LS_PROJECT); } catch { return null; }
  });
  const [project, setProject] = useState<Project | null>(null);
  const [focusShotId, setFocusShotId] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [engine, setEngine] = useState<EngineState | null>(null);
  const [engineOnline, setOnline] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seq = useRef(0);
  const toastId = useRef(0);

  const toast = useCallback((text: string, kind: Toast["kind"] = "ok") => {
    const id = ++toastId.current;
    setToasts((t) => [...t.slice(-3), { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "err" ? 7000 : 3500);
  }, []);

  const run = useCallback(async <T,>(fn: () => Promise<T>, okText?: string) => {
    try {
      const r = await fn();
      if (okText) toast(okText);
      return r;
    } catch (e: any) {
      toast(e?.message || String(e), "err");
      return undefined;
    }
  }, [toast]);

  const setProjectId = useCallback((id: string | null) => {
    setPid(id);
    try { id ? localStorage.setItem(LS_PROJECT, id) : localStorage.removeItem(LS_PROJECT); } catch { /* 무시 */ }
  }, []);

  const refreshProject = useCallback(() => {
    if (!projectId) { setProject(null); return; }
    api.get<Project>(`/projects/${projectId}`).then(setProject).catch((e) => {
      if (e.status === 404) setProjectId(null);
    });
  }, [projectId, setProjectId]);

  useEffect(() => { refreshProject(); }, [refreshProject, tick]);

  // 엔진 상태(Go 브리지) + 이벤트 폴링
  useEffect(() => {
    let alive = true;
    let timer: number;
    const loop = async () => {
      try {
        const r = await api.get<{ seq: number; events: any[] }>(`/events?since=${seq.current}`);
        if (!alive) return;
        setOnline(true);
        if (seq.current === 0 || r.seq < seq.current) {
          seq.current = r.seq; // 첫 연결 또는 엔진 재시작
          setTick((t) => t + 1);
        } else if (r.events.length) {
          seq.current = r.seq;
          setTick((t) => t + 1);
        }
      } catch {
        if (alive) setOnline(false);
        const st = await nativeEngine();
        if (alive) setEngine(st);
      }
      if (alive) timer = window.setTimeout(loop, 1500);
    };
    loop();
    const engTimer = window.setInterval(async () => { const st = await nativeEngine(); if (alive) setEngine(st); }, 10000);
    nativeEngine().then((s) => alive && setEngine(s));
    return () => { alive = false; clearTimeout(timer); clearInterval(engTimer); };
  }, []);

  useEffect(() => {
    const h = `#/${page}${projectId ? `/${projectId}` : ""}`;
    if (location.hash !== h) history.replaceState(null, "", h);
  }, [page, projectId]);

  const go = useCallback((p: PageId, opts?: { shotId?: string }) => {
    if (opts?.shotId) setFocusShotId(opts.shotId);
    setPage(p);
  }, []);

  return (
    <AppCtx.Provider value={{ page, go, projectId, project, setProjectId, refreshProject, focusShotId, setFocusShotId,
      tick, engine, engineOnline, toast, toasts, run }}>
      {children}
    </AppCtx.Provider>
  );
}

/** 엔진 이벤트(tick)가 바뀔 때마다 다시 불러오는 데이터 훅 */
export function useLoad<T>(fn: (() => Promise<T>) | null, deps: unknown[], live = true): [T | undefined, () => void, boolean] {
  const { tick } = useApp();
  const [data, setData] = useState<T>();
  const [loading, setLoading] = useState(false);
  const [n, setN] = useState(0);
  const reload = useCallback(() => setN((x) => x + 1), []);
  useEffect(() => {
    if (!fn) { setData(undefined); return; }
    let alive = true;
    setLoading(true);
    fn().then((d) => alive && setData(d)).catch(() => { /* 화면별로 표시 */ }).finally(() => alive && setLoading(false));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n, live ? tick : 0]);
  return [data, reload, loading];
}
