import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import wails from "@wailsio/runtime/plugins/vite";

// Wails 앱 안에서는 Go 브리지가 /engine, /native 요청을 처리한다.
// 브라우저 단독 개발(npm run dev) 시에는 아래 프록시가 수동 실행한 Python 엔진으로 연결한다:
//   cd python_engine && .venv\Scripts\python main.py --port 8765 --token devtoken
const ENGINE_URL = process.env.FLOWKIT_ENGINE_URL || "http://127.0.0.1:8765";
const ENGINE_TOKEN = process.env.FLOWKIT_ENGINE_TOKEN || "devtoken";

export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: Number(process.env.WAILS_VITE_PORT) || 9245,
    strictPort: true,
    proxy: {
      "/engine": {
        target: ENGINE_URL,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/engine/, ""),
        headers: { "X-FlowKit-Token": ENGINE_TOKEN },
      },
    },
  },
  plugins: [react(), wails("./bindings")],
});
