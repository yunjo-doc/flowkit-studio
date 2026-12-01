package main

import (
	"os"
	"strings"
	"testing"
)

func TestEngineEnvPrependsToolsDir(t *testing.T) {
	base := []string{"Path=C:\\Windows", "FOO=1"}
	env := engineEnv(base, `C:\app\tools`, "X=2")
	var paths []string
	for _, kv := range env {
		if strings.HasPrefix(strings.ToUpper(kv), "PATH=") {
			paths = append(paths, kv)
		}
	}
	want := "PATH=" + `C:\app\tools` + string(os.PathListSeparator) + `C:\Windows`
	if len(paths) != 1 || paths[0] != want {
		t.Fatalf("PATH 항목 = %v, want [%s]", paths, want)
	}
	if env[len(env)-1] != "X=2" {
		t.Fatalf("추가 환경변수 누락: %v", env)
	}
}
