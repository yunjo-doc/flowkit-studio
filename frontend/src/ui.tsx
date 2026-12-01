import { ReactNode, useState } from "react";
import { mediaUrl } from "./api";
import { useApp } from "./store";

export const STATUS_LABEL: Record<string, string> = {
  queued: "대기", submitted: "접수", processing: "진행 중", completed: "완료", failed: "실패", cancelled: "취소",
  pending: "준비", image_queued: "이미지 대기", image_ready: "이미지 검수", image_approved: "이미지 승인",
  video_queued: "영상 대기", video_ready: "영상 검수", video_approved: "영상 승인", draft: "초안", approved: "승인",
};

const STATUS_TONE: Record<string, string> = {
  queued: "muted", submitted: "info", processing: "info", completed: "ok", failed: "err", cancelled: "muted",
  image_queued: "info", video_queued: "info", image_ready: "warn", video_ready: "warn",
  image_approved: "ok", video_approved: "ok", approved: "ok",
};

export function Badge({ status, children, onClick, title }: { status?: string; children?: ReactNode; onClick?: () => void; title?: string }) {
  const tone = STATUS_TONE[status || ""] || "muted";
  const label = children ?? STATUS_LABEL[status || ""] ?? status;
  if (onClick) {
    return <button type="button" className={`badge clickable ${tone}`} title={title}
      onClick={(e) => { e.stopPropagation(); onClick(); }}>{label} ›</button>;
  }
  return <span className={`badge ${tone}`} title={title}>{label}</span>;
}

export function Progress({ value }: { value: number }) {
  return <div className="progress"><div style={{ width: `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%` }} /></div>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><div className="empty-title">{title}</div>{children}</div>;
}

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      <div className="actions">{children}</div>
    </div>
  );
}

export function Field({ label, hint, children, wide }: { label: string; hint?: string; children: ReactNode; wide?: boolean }) {
  return (
    <label className={`field${wide ? " wide" : ""}`}>
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

export function Modal({ title, onClose, children, footer, width }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; width?: number;
}) {
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" style={width ? { width } : undefined}>
        <div className="modal-head"><b>{title}</b><button className="ghost icon" onClick={onClose}>✕</button></div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Thumb({ path, bust, kind = "image", className, onClick }: {
  path?: string | null; bust?: string | null; kind?: "image" | "video"; className?: string; onClick?: () => void;
}) {
  if (!path) return <div className={`thumb empty-thumb ${className || ""}`} onClick={onClick}>{kind === "image" ? "이미지 없음" : "영상 없음"}</div>;
  const url = mediaUrl(path, bust);
  return kind === "video"
    ? <video className={`thumb ${className || ""}`} src={url} controls preload="metadata" onClick={onClick} />
    : <img className={`thumb ${className || ""}`} src={url} loading="lazy" onClick={onClick} alt="" />;
}

export function Busy({ onClick, children, className, disabled, title }: {
  onClick: () => Promise<unknown>; children: ReactNode; className?: string; disabled?: boolean; title?: string;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <button className={className} disabled={disabled || busy} title={title}
      onClick={async () => { setBusy(true); try { await onClick(); } finally { setBusy(false); } }}>
      {busy ? <span className="spinner" /> : null}{children}
    </button>
  );
}

export function NeedProject() {
  const { go } = useApp();
  return (
    <Empty title="프로젝트를 먼저 선택하세요">
      <p>상단의 프로젝트 선택 메뉴에서 프로젝트를 열거나 새로 만드세요.</p>
      <button className="primary" onClick={() => go("projects")}>프로젝트 관리로 이동</button>
    </Empty>
  );
}

export function fmtBytes(n?: number) {
  if (!n && n !== 0) return "-";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`;
}

export function fmtTime(iso?: string | null) {
  if (!iso) return "-";
  const d = new Date(iso);
  return d.toLocaleString("ko-KR", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function shotLabel(sceneNo?: number, shotNo?: number) {
  return sceneNo ? `S${sceneNo}-${shotNo}` : "-";
}
