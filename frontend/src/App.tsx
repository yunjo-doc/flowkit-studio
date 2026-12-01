import { useEffect, useState } from "react";
import { api, Project, restartEngine } from "./api";
import { PageId, useApp, useLoad } from "./store";
import Dashboard from "./pages/Dashboard";
import Projects from "./pages/Projects";
import ScriptPage from "./pages/Script";
import Characters from "./pages/Characters";
import Storyboard from "./pages/Storyboard";
import PromptLab from "./pages/PromptLab";
import ImageStudio from "./pages/ImageStudio";
import VideoStudio from "./pages/VideoStudio";
import ExportPage from "./pages/Export";
import Providers from "./pages/Providers";
import Queue from "./pages/Queue";
import Settings from "./pages/Settings";

const NAV: { id: PageId; label: string; icon: string; group: string }[] = [
  { id: "dashboard", label: "대시보드", icon: "◧", group: "작업" },
  { id: "projects", label: "프로젝트 관리", icon: "▤", group: "작업" },
  { id: "script", label: "대본 제작", icon: "✎", group: "제작" },
  { id: "characters", label: "캐릭터 관리", icon: "☺", group: "제작" },
  { id: "storyboard", label: "스토리보드 제작", icon: "▦", group: "제작" },
  { id: "prompts", label: "AI 프롬프트 연구소", icon: "✦", group: "제작" },
  { id: "images", label: "이미지 생성", icon: "▣", group: "생성" },
  { id: "videos", label: "영상 생성", icon: "▶", group: "생성" },
  { id: "export", label: "영상 편집 및 출력", icon: "⇪", group: "생성" },
  { id: "providers", label: "AI 엔진 관리", icon: "⚙", group: "시스템" },
  { id: "queue", label: "작업 대기열", icon: "☰", group: "시스템" },
  { id: "settings", label: "환경 설정", icon: "⚒", group: "시스템" },
];

function ProjectPicker() {
  const { projectId, setProjectId, project, go } = useApp();
  const [list] = useLoad(() => api.get<Project[]>("/projects"), []);
  return (
    <div className="picker">
      <span className="picker-label">프로젝트</span>
      <select value={projectId || ""} onChange={(e) => setProjectId(e.target.value || null)}>
        <option value="">— 선택 —</option>
        {list?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        {project && !list?.some((p) => p.id === project.id) && <option value={project.id}>{project.name}</option>}
      </select>
      <button className="ghost small" onClick={() => go("projects")}>관리</button>
    </div>
  );
}

function EngineIndicator() {
  const { engine, engineOnline, run } = useApp();
  const [open, setOpen] = useState(false);
  const status = engineOnline ? "ready" : engine?.status || "offline";
  const label: Record<string, string> = { ready: "엔진 연결됨", starting: "엔진 시작 중", crashed: "엔진 오류",
    stopped: "엔진 중지", missing: "엔진 없음", offline: "엔진 연결 안 됨" };
  return (
    <div className="engine-ind">
      <button className={`ghost small dot-${status}`} onClick={() => setOpen(!open)}>
        <span className="dot" /> {label[status] || status}
      </button>
      {open && (
        <div className="popover">
          {engine ? (
            <>
              <div className="kv"><span>상태</span><b>{engine.status}</b></div>
              <div className="kv"><span>포트</span><b>127.0.0.1:{engine.port || "-"}</b></div>
              <div className="kv"><span>데이터</span><b>{engine.data_root || "-"}</b></div>
              <div className="kv"><span>Python</span><b>{engine.python}</b></div>
              {engine.error && <div className="error-box">{engine.error}</div>}
              {engine.log_tail?.length > 0 && <pre className="log">{engine.log_tail.slice(-12).join("\n")}</pre>}
              <button className="small" onClick={() => run(restartEngine, "엔진을 재시작했습니다")}>엔진 재시작</button>
            </>
          ) : <div className="muted">Go 브리지 정보를 가져올 수 없습니다 (브라우저 개발 모드).</div>}
        </div>
      )}
    </div>
  );
}

export default function App() {
  const { page, go, toasts, engineOnline } = useApp();
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "F5") e.preventDefault(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  let content;
  switch (page) {
    case "dashboard": content = <Dashboard />; break;
    case "projects": content = <Projects />; break;
    case "script": content = <ScriptPage />; break;
    case "characters": content = <Characters />; break;
    case "storyboard": content = <Storyboard />; break;
    case "prompts": content = <PromptLab />; break;
    case "images": content = <ImageStudio />; break;
    case "videos": content = <VideoStudio />; break;
    case "export": content = <ExportPage />; break;
    case "providers": content = <Providers />; break;
    case "queue": content = <Queue />; break;
    case "settings": content = <Settings />; break;
  }

  let lastGroup = "";
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><span className="logo">F</span><div><b>FlowKit Studio</b><small>AI · Dreamina + Seedance</small></div></div>
        <nav>
          {NAV.map((n) => {
            const head = n.group !== lastGroup ? <div className="nav-group" key={`g-${n.group}`}>{n.group}</div> : null;
            lastGroup = n.group;
            return [head, (
              <button key={n.id} className={`nav-item${page === n.id ? " active" : ""}`} onClick={() => go(n.id)}>
                <span className="nav-icon">{n.icon}</span>{n.label}
              </button>
            )];
          })}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <ProjectPicker />
          <div className="grow" />
          <EngineIndicator />
        </header>
        <main className="content">
          {!engineOnline && <div className="banner warn">Python 엔진에 연결 중입니다… 계속 연결되지 않으면 우측 상단에서 엔진 상태를 확인하세요.</div>}
          {content}
        </main>
      </div>
      <div className="toasts">
        {toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>)}
      </div>
    </div>
  );
}
