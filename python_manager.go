package main

import (
	"bufio"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os/exec"
	"strings"
	"sync"
	"time"
)

// EngineState 는 UI에 전달되는 Python 엔진 상태다.
type EngineState struct {
	Status    string   `json:"status"` // stopped | starting | ready | crashed | missing
	Port      int      `json:"port"`
	DataRoot  string   `json:"data_root"`
	EngineDir string   `json:"engine_dir"`
	Python    string   `json:"python"`
	PID       int      `json:"pid"`
	Restarts  int      `json:"restarts"`
	Error     string   `json:"error,omitempty"`
	StartedAt string   `json:"started_at,omitempty"`
	LogTail   []string `json:"log_tail"`
}

// PythonManager 는 로컬 Python Workflow Engine 프로세스를 실행·감시·종료한다.
// 엔진은 127.0.0.1 임의 포트에 바인딩되고, 매 실행마다 새로 만든 세션 토큰으로 보호된다.
type PythonManager struct {
	cfg BridgeConfig

	mu       sync.RWMutex
	cmd      *exec.Cmd
	stdin    io.WriteCloser
	token    string
	state    EngineState
	logTail  []string
	stopping bool
	readyCh  chan struct{}
}

func NewPythonManager(cfg BridgeConfig) *PythonManager {
	return &PythonManager{
		cfg:   cfg,
		state: EngineState{Status: "stopped", EngineDir: cfg.EngineDir, Python: cfg.Python},
	}
}

func newToken() string {
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

func (m *PythonManager) appendLog(line string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.logTail = append(m.logTail, line)
	if len(m.logTail) > 200 {
		m.logTail = m.logTail[len(m.logTail)-200:]
	}
}

// Start 는 엔진을 실행하고 준비 신호(FLOWKIT_READY)를 기다린다.
func (m *PythonManager) Start() error {
	m.mu.Lock()
	if m.cmd != nil {
		m.mu.Unlock()
		return nil
	}
	if m.cfg.EngineDir == "" {
		m.state.Status = "missing"
		m.state.Error = "python_engine 폴더를 찾을 수 없습니다 (FLOWKIT_ENGINE_DIR 환경변수로 지정 가능)"
		m.mu.Unlock()
		return errors.New(m.state.Error)
	}
	m.token = newToken()
	args := []string{"-u", "main.py", "--host", "127.0.0.1", "--port", "0", "--watch-stdin"}
	if m.cfg.DataRoot != "" {
		args = append(args, "--data-root", m.cfg.DataRoot)
	}
	cmd := exec.Command(m.cfg.Python, args...)
	cmd.Dir = m.cfg.EngineDir
	// 토큰은 명령줄이 아닌 환경변수로 전달해 프로세스 목록에 노출되지 않게 한다.
	cmd.Env = engineEnv(cmdEnv(), m.cfg.ToolsDir, "FLOWKIT_ENGINE_TOKEN="+m.token, "PYTHONIOENCODING=utf-8")
	hideWindow(cmd)

	stdout, err := cmd.StdoutPipe()
	if err != nil {
		m.mu.Unlock()
		return err
	}
	cmd.Stderr = cmd.Stdout
	stdin, err := cmd.StdinPipe()
	if err != nil {
		m.mu.Unlock()
		return err
	}
	if err := cmd.Start(); err != nil {
		m.state.Status = "crashed"
		m.state.Error = fmt.Sprintf("Python 실행 실패 (%s): %v", m.cfg.Python, err)
		m.mu.Unlock()
		return errors.New(m.state.Error)
	}
	m.cmd, m.stdin, m.stopping = cmd, stdin, false
	m.readyCh = make(chan struct{})
	m.state.Status, m.state.Error, m.state.Port = "starting", "", 0
	m.state.PID = cmd.Process.Pid
	m.state.StartedAt = time.Now().Format(time.RFC3339)
	readyCh := m.readyCh
	m.mu.Unlock()

	go m.readOutput(stdout, readyCh)
	go m.wait(cmd)

	select {
	case <-readyCh:
		return nil
	case <-time.After(60 * time.Second):
		return errors.New("Python 엔진 준비 시간 초과 (60초)")
	}
}

func (m *PythonManager) readOutput(r io.Reader, readyCh chan struct{}) {
	sc := bufio.NewScanner(r)
	sc.Buffer(make([]byte, 64*1024), 1024*1024)
	for sc.Scan() {
		line := sc.Text()
		if strings.HasPrefix(line, "FLOWKIT_READY ") {
			var info struct {
				Port     int    `json:"port"`
				DataRoot string `json:"data_root"`
			}
			if err := json.Unmarshal([]byte(strings.TrimPrefix(line, "FLOWKIT_READY ")), &info); err == nil {
				m.mu.Lock()
				m.state.Port, m.state.DataRoot, m.state.Status = info.Port, info.DataRoot, "ready"
				m.mu.Unlock()
				close(readyCh)
				log.Printf("[engine] ready on 127.0.0.1:%d (data root %s)", info.Port, info.DataRoot)
			}
			continue
		}
		m.appendLog(line)
	}
}

func (m *PythonManager) wait(cmd *exec.Cmd) {
	err := cmd.Wait()
	m.mu.Lock()
	if m.cmd != cmd {
		m.mu.Unlock()
		return
	}
	m.cmd, m.stdin = nil, nil
	stopping := m.stopping
	if stopping {
		m.state.Status = "stopped"
	} else {
		m.state.Status = "crashed"
		m.state.Error = fmt.Sprintf("엔진이 예기치 않게 종료되었습니다: %v", err)
	}
	m.state.Port, m.state.PID = 0, 0
	restarts := m.state.Restarts
	m.mu.Unlock()

	// 비정상 종료 시 최대 3회 자동 재시작
	if !stopping && restarts < 3 {
		time.Sleep(time.Duration(restarts+1) * 2 * time.Second)
		m.mu.Lock()
		m.state.Restarts++
		m.mu.Unlock()
		log.Printf("[engine] 자동 재시작 시도 %d", restarts+1)
		_ = m.Start()
	}
}

// Stop 은 stdin 을 닫아 엔진이 스스로 종료하도록 하고(마지막 상태 DB 저장), 응답이 없으면 강제 종료한다.
func (m *PythonManager) Stop() {
	m.mu.Lock()
	cmd, stdin := m.cmd, m.stdin
	m.stopping = true
	m.mu.Unlock()
	if cmd == nil {
		return
	}
	if stdin != nil {
		_ = stdin.Close()
	}
	done := make(chan struct{})
	go func() {
		for i := 0; i < 50; i++ {
			m.mu.RLock()
			running := m.cmd == cmd
			m.mu.RUnlock()
			if !running {
				break
			}
			time.Sleep(100 * time.Millisecond)
		}
		close(done)
	}()
	<-done
	m.mu.RLock()
	still := m.cmd == cmd
	m.mu.RUnlock()
	if still && cmd.Process != nil {
		_ = cmd.Process.Kill()
	}
}

func (m *PythonManager) Restart() error {
	m.Stop()
	m.mu.Lock()
	m.state.Restarts = 0
	m.mu.Unlock()
	return m.Start()
}

func (m *PythonManager) State() EngineState {
	m.mu.RLock()
	defer m.mu.RUnlock()
	s := m.state
	s.LogTail = append([]string(nil), m.logTail...)
	return s
}

// target 은 프록시 대상 주소와 토큰을 돌려준다.
func (m *PythonManager) target() (string, string, bool) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	if m.state.Status != "ready" || m.state.Port == 0 {
		return "", "", false
	}
	return fmt.Sprintf("http://127.0.0.1:%d", m.state.Port), m.token, true
}

// Healthy 는 엔진 /health 응답을 확인한다.
func (m *PythonManager) Healthy() bool {
	base, token, ok := m.target()
	if !ok {
		return false
	}
	req, _ := http.NewRequest("GET", base+"/health", nil)
	req.Header.Set("X-FlowKit-Token", token)
	c := http.Client{Timeout: 3 * time.Second}
	resp, err := c.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == 200
}
