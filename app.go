package main

import (
	"context"
	"log"

	"github.com/wailsapp/wails/v3/pkg/application"
)

// AppService 는 Wails 서비스로 등록되어 앱 수명주기에 맞춰 Python 엔진을 시작·종료하고,
// 프런트엔드에서 바인딩으로 호출할 수 있는 브리지 메서드를 제공한다.
type AppService struct {
	pm *PythonManager
}

func NewAppService(pm *PythonManager) *AppService { return &AppService{pm: pm} }

// ServiceStartup 은 앱 시작 시 엔진을 비동기로 실행한다 (UI가 먼저 뜨고 진행 상태를 표시).
func (a *AppService) ServiceStartup(ctx context.Context, _ application.ServiceOptions) error {
	go func() {
		if err := a.pm.Start(); err != nil {
			log.Printf("[engine] start failed: %v", err)
		}
	}()
	return nil
}

// ServiceShutdown 은 앱 종료 시 엔진이 작업 상태를 DB에 저장하고 종료하도록 한다.
func (a *AppService) ServiceShutdown() error {
	a.pm.Stop()
	return nil
}

// EngineState 는 현재 엔진 상태를 돌려준다.
func (a *AppService) EngineState() EngineState { return a.pm.State() }

// RestartEngine 은 엔진을 재시작한다.
func (a *AppService) RestartEngine() (EngineState, error) {
	err := a.pm.Restart()
	return a.pm.State(), err
}
