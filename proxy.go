package main

import (
	"encoding/json"
	"net/http"
	"net/http/httputil"
	"net/url"
	"strings"
)

// EngineMiddleware 는 Wails AssetServer 앞단에서 다음 경로를 처리한다.
//
//	/engine/*  → 로컬 Python 엔진으로 프록시 (세션 토큰을 Go에서 주입하므로 프런트엔드에 토큰이 노출되지 않음)
//	/native/*  → Go 브리지 기능 (엔진 상태 조회·재시작)
//
// 그 밖의 요청은 기본 에셋 핸들러(React 빌드 또는 Vite 개발 서버)로 넘긴다.
func EngineMiddleware(pm *PythonManager) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			switch {
			case strings.HasPrefix(r.URL.Path, "/engine/"):
				proxyEngine(pm, w, r)
			case strings.HasPrefix(r.URL.Path, "/native/"):
				handleNative(pm, w, r)
			default:
				next.ServeHTTP(w, r)
			}
		})
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func proxyEngine(pm *PythonManager, w http.ResponseWriter, r *http.Request) {
	base, token, ok := pm.target()
	if !ok {
		st := pm.State()
		writeJSON(w, http.StatusServiceUnavailable, map[string]any{
			"detail": "Python 엔진이 준비되지 않았습니다 (" + st.Status + ")", "engine": st,
		})
		return
	}
	u, _ := url.Parse(base)
	proxy := &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.SetURL(u)
			pr.Out.URL.Path = strings.TrimPrefix(r.URL.Path, "/engine")
			pr.Out.URL.RawPath = ""
			pr.Out.Host = u.Host
			pr.Out.Header.Set("X-FlowKit-Token", token)
		},
		FlushInterval: -1,
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, err error) {
			writeJSON(w, http.StatusBadGateway, map[string]any{"detail": "엔진 연결 오류: " + err.Error()})
		},
	}
	proxy.ServeHTTP(w, r)
}

func handleNative(pm *PythonManager, w http.ResponseWriter, r *http.Request) {
	switch {
	case r.URL.Path == "/native/engine" && r.Method == http.MethodGet:
		writeJSON(w, 200, pm.State())
	case r.URL.Path == "/native/engine/restart" && r.Method == http.MethodPost:
		err := pm.Restart()
		st := pm.State()
		if err != nil {
			writeJSON(w, 500, map[string]any{"detail": err.Error(), "engine": st})
			return
		}
		writeJSON(w, 200, st)
	default:
		writeJSON(w, 404, map[string]any{"detail": "not found"})
	}
}
