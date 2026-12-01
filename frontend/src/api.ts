// Python Workflow Engine API 클라이언트.
// Wails 앱에서는 Go 브리지가 /engine/* 요청에 세션 토큰을 붙여 로컬 엔진으로 프록시한다.

export const ENGINE = "/engine";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(method: string, path: string, body?: unknown, form?: FormData): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (form) init.body = form;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
  }
  let res: Response;
  try {
    res = await fetch(ENGINE + path, init);
  } catch (e) {
    throw new ApiError("엔진에 연결할 수 없습니다", 0);
  }
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data?.detail;
    const msg = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map((d: any) => d.msg).join(", ") : `HTTP ${res.status}`;
    throw new ApiError(msg, res.status);
  }
  return data as T;
}

export const api = {
  get: <T = any>(p: string) => request<T>("GET", p),
  post: <T = any>(p: string, b?: unknown) => request<T>("POST", p, b ?? {}),
  put: <T = any>(p: string, b?: unknown) => request<T>("PUT", p, b ?? {}),
  patch: <T = any>(p: string, b?: unknown) => request<T>("PATCH", p, b ?? {}),
  del: <T = any>(p: string) => request<T>("DELETE", p),
  upload: <T = any>(p: string, file: File) => {
    const f = new FormData();
    f.append("file", file);
    return request<T>("POST", p, undefined, f);
  },
};

export function mediaUrl(rel?: string | null, bust?: string | number | null): string {
  if (!rel) return "";
  return `${ENGINE}/media?path=${encodeURIComponent(rel)}${bust ? `&v=${encodeURIComponent(String(bust))}` : ""}`;
}

export async function nativeEngine(): Promise<EngineState | null> {
  try {
    const r = await fetch("/native/engine");
    if (!r.ok) return null;
    return (await r.json()) as EngineState;
  } catch {
    return null;
  }
}

export async function restartEngine(): Promise<EngineState | null> {
  const r = await fetch("/native/engine/restart", { method: "POST" });
  const j = await r.json();
  if (!r.ok) throw new ApiError(j.detail || "재시작 실패", r.status);
  return j as EngineState;
}

// ---------------------------------------------------------------- 타입
export interface EngineState {
  status: string;
  port: number;
  data_root: string;
  engine_dir: string;
  python: string;
  pid: number;
  restarts: number;
  error?: string;
  log_tail: string[];
}

export interface Project {
  id: string;
  name: string;
  description: string;
  folder: string;
  aspect_ratio: string;
  status: string;
  created_at: string;
  updated_at: string;
  path: string;
  counts: Record<string, number>;
}

export interface Character {
  id: string;
  project_id: string;
  code: string;
  name: string;
  age: string;
  gender: string;
  face: string;
  hair: string;
  outfit: string;
  body: string;
  personality: string;
  extra: string;
  fixed_prompt: string;
  reference_path: string | null;
  approved: number;
  updated_at: string;
  assets: { id: string; path: string; created_at: string }[];
}

export interface Shot {
  id: string;
  scene_id: string;
  project_id: string;
  shot_number: number;
  duration: number;
  camera: string;
  composition: string;
  lighting: string;
  action: string;
  dialogue: string;
  characters: string[];
  image_prompt: string;
  video_prompt: string;
  negative_prompt: string;
  image_path: string | null;
  video_path: string | null;
  image_approved: number;
  video_approved: number;
  status: string;
  updated_at: string;
}

export interface Scene {
  id: string;
  project_id: string;
  scene_number: number;
  folder: string;
  title: string;
  location: string;
  time_of_day: string;
  summary: string;
  source_text: string;
  duration: number;
  characters: string[];
  status: string;
  shots: Shot[];
}

export interface Task {
  id: string;
  generation_id: string;
  project_id: string;
  shot_id: string | null;
  kind: string;
  status: string;
  phase: string;
  progress: number;
  attempts: number;
  max_attempts: number;
  error: string | null;
  error_kind: string | null;
  created_at: string;
  updated_at: string;
  prompt?: string;
  provider_kind?: string;
  model?: string;
  external_job_id?: string;
  result_paths?: string[];
  project_name?: string;
  shot_number?: number;
  scene_number?: number;
}

export interface PromptVersion {
  id: string;
  shot_id: string;
  kind: string;
  version: number;
  source: string;
  body: string;
  negative: string;
  approved: number;
  note: string;
  rating: number | null;
  created_at: string;
  generations: { id: string; kind: string; result_paths: string; status: string; created_at: string }[];
}

export interface ProviderRow {
  id: string;
  kind: string;
  name: string;
  capabilities: string;
  config: Record<string, any>;
  enabled: number;
  has_secret: boolean;
  usage: { total: number; completed: number; failed: number };
}

export interface ProviderType {
  kind: string;
  label: string;
  capabilities: string[];
  description: string;
  needs_secret: boolean;
  config_schema: { key: string; label: string; type: string; default: any; options?: string[]; hint?: string }[];
}

export interface Check {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}
