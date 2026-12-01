package main

import (
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

// BridgeConfig 는 Go 브리지가 Python 엔진을 찾고 실행하는 데 필요한 경로 정보다.
type BridgeConfig struct {
	EngineDir string // python_engine 폴더
	Python    string // python 실행 파일
	DataRoot  string // 비어 있으면 엔진이 부트스트랩 설정/기본값(D:\FlowKitStudio)을 사용
	ToolsDir  string // 동봉한 ffmpeg/ffprobe 폴더 (설치본)
}

func fileExists(p string) bool {
	st, err := os.Stat(p)
	return err == nil && !st.IsDir()
}

func dirExists(p string) bool {
	st, err := os.Stat(p)
	return err == nil && st.IsDir()
}

// LoadBridgeConfig 는 개발 모드(프로젝트 루트에서 실행)와 배포 모드(bin/ 안의 exe) 모두에서
// python_engine 폴더를 찾는다. 환경변수로 덮어쓸 수 있다.
func LoadBridgeConfig() BridgeConfig {
	cfg := BridgeConfig{DataRoot: os.Getenv("FLOWKIT_DATA_ROOT")}

	candidates := []string{}
	if env := os.Getenv("FLOWKIT_ENGINE_DIR"); env != "" {
		candidates = append(candidates, env)
	}
	if exe, err := os.Executable(); err == nil {
		dir := filepath.Dir(exe)
		candidates = append(candidates,
			filepath.Join(dir, "python_engine"),
			filepath.Join(dir, "..", "python_engine"))
	}
	if wd, err := os.Getwd(); err == nil {
		candidates = append(candidates, filepath.Join(wd, "python_engine"))
	}
	for _, c := range candidates {
		if fileExists(filepath.Join(c, "main.py")) {
			cfg.EngineDir, _ = filepath.Abs(c)
			break
		}
	}

	cfg.Python = os.Getenv("FLOWKIT_PYTHON")
	if cfg.Python == "" && cfg.EngineDir != "" {
		venv := filepath.Join(cfg.EngineDir, ".venv", "bin", "python")
		if runtime.GOOS == "windows" {
			venv = filepath.Join(cfg.EngineDir, ".venv", "Scripts", "python.exe")
		}
		if fileExists(venv) {
			cfg.Python = venv
		}
	}
	// 설치본: 설치 파일이 동봉한 임베디드 Python (python_engine\runtime\python.exe)
	if cfg.Python == "" && cfg.EngineDir != "" {
		bundled := filepath.Join(cfg.EngineDir, "runtime", "python.exe")
		if runtime.GOOS != "windows" {
			bundled = filepath.Join(cfg.EngineDir, "runtime", "bin", "python3")
		}
		if fileExists(bundled) {
			cfg.Python = bundled
		}
	}
	if cfg.Python == "" {
		cfg.Python = "python"
	}
	// 설치본: 동봉한 FFmpeg/FFprobe (설치 폴더\tools)
	if cfg.EngineDir != "" {
		if t := filepath.Join(filepath.Dir(cfg.EngineDir), "tools"); dirExists(t) {
			cfg.ToolsDir = t
		}
	}
	return cfg
}

// engineEnv 는 엔진 프로세스 환경변수를 만든다. 동봉 도구 폴더를 PATH 맨 앞에 둔다.
func engineEnv(base []string, toolsDir string, extra ...string) []string {
	out := make([]string, 0, len(base)+len(extra)+1)
	path := ""
	for _, kv := range base {
		if len(kv) >= 5 && strings.EqualFold(kv[:5], "PATH=") {
			path = kv[5:]
			continue
		}
		out = append(out, kv)
	}
	if toolsDir != "" {
		path = toolsDir + string(os.PathListSeparator) + path
	}
	out = append(out, "PATH="+path)
	return append(out, extra...)
}
