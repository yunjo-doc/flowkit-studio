package main

import (
	"embed"
	"log"

	"github.com/wailsapp/wails/v3/pkg/application"
)

//go:embed all:frontend/dist
var assets embed.FS

func main() {
	cfg := LoadBridgeConfig()
	pm := NewPythonManager(cfg)

	app := application.New(application.Options{
		Name:        "FlowKit Studio AI",
		Description: "Dreamina + Seedance 기반 AI 영상 자동 제작 프로그램",
		Services: []application.Service{
			application.NewService(NewAppService(pm)),
		},
		Assets: application.AssetOptions{
			Handler:    application.AssetFileServerFS(assets),
			Middleware: EngineMiddleware(pm),
		},
		Mac: application.MacOptions{
			ApplicationShouldTerminateAfterLastWindowClosed: true,
		},
	})

	app.Window.NewWithOptions(application.WebviewWindowOptions{
		Title:            "FlowKit Studio AI",
		Width:            1480,
		Height:           920,
		MinWidth:         1100,
		MinHeight:        700,
		BackgroundColour: application.NewRGB(15, 17, 23),
		URL:              "/",
	})

	if err := app.Run(); err != nil {
		log.Fatal(err)
	}
	pm.Stop()
}
