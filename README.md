# FlowKit Studio AI

Dreamina + Seedance 기반 AI 영상 자동 제작 데스크톱 앱 (Wails v3 + React + Python).
대본 입력 → 스토리보드 → 이미지 생성 → 영상 생성 → 편집 및 MP4 출력.

## 구조

```
FlowKit-Studio/
├─ main.go / app.go          Wails 앱, 수명주기 서비스 (엔진 시작·종료)
├─ python_manager.go         Python 엔진 실행·감시·자동 재시작, 127.0.0.1 임의 포트 + 세션 토큰
├─ proxy.go                  /engine/* → Python 엔진 프록시 (토큰 주입), /native/* 엔진 상태·재시작
├─ config.go                 python_engine 폴더·venv Python 탐색
├─ frontend/                 React + TypeScript (12개 화면)
│  └─ src/pages/             Dashboard, Projects, Script, Characters, Storyboard, PromptLab,
│                            ImageStudio, VideoStudio, Export, Providers, Queue, Settings
├─ python_engine/            FastAPI Workflow Engine
│  ├─ main.py                엔진 진입점 (FLOWKIT_READY 신호, stdin 종료 감지)
│  ├─ api/                   projects, scripts, characters, storyboard, prompts, tasks, providers, system
│  ├─ core/                  orchestrator, task_queue(복구·재시도), events, exporter(FFmpeg)
│  ├─ engines/               script, director, prompt, consistency
│  ├─ providers/             base, mock, dreamina_cli, openai_compat, manager
│  ├─ schemas/ storage/      요청 스키마, SQLite·파일 관리·자격 증명(keyring)
│  └─ tests/                 smoke_test.py, recovery_test.py
└─ resources/presets/        director.json (구도·카메라·조명·스타일 프리셋)
```

> 설계서는 `backend/` 폴더를 제안했지만 Wails v3는 Go `main` 패키지가 프로젝트 루트에 있어야
> `frontend/dist`를 임베드할 수 있어 Go 파일을 루트에 두었습니다.

## 사전 준비

- Go 1.26+, Node.js 20+, Wails v3 CLI (`go install github.com/wailsapp/wails/v3/cmd/wails3@latest`)
- Python 3.11+ , FFmpeg/FFprobe (PATH)

```powershell
cd python_engine
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## 실행

```powershell
wails3 dev          # 개발 모드 (핫 리로드)
wails3 build        # bin\FlowKitStudio.exe 생성
```

exe는 `bin\..\python_engine`을 자동으로 찾습니다. 다른 위치라면 `FLOWKIT_ENGINE_DIR`, `FLOWKIT_PYTHON`,
`FLOWKIT_DATA_ROOT` 환경변수로 지정합니다.

브라우저만으로 UI 개발:

```powershell
cd python_engine; .venv\Scripts\python main.py --port 8765 --token devtoken
cd frontend; npx vite          # http://127.0.0.1:9245  (/engine 프록시가 토큰을 붙임)
```

## 설치 파일 만들기

```powershell
winget install NSIS.NSIS            # 최초 1회
powershell -ExecutionPolicy Bypass -File build\package.ps1 -Version 0.1.0
# → bin\FlowKitStudio-amd64-installer.exe
```

설치 파일에는 앱 + Python 엔진(임베디드 Python과 패키지 포함) + 연출 프리셋 + FFmpeg가 들어 있어
설치할 PC에 Python·FFmpeg가 없어도 됩니다. 설치 위치는 `%LOCALAPPDATA%\Programs\FlowKit Studio AI`(관리자 권한 불필요)이며,
제거해도 제작 데이터(`D:\FlowKitStudio`)와 저장된 API 키는 남습니다. 코드 서명은 하지 않으므로 처음 실행 시
SmartScreen 경고가 뜰 수 있습니다. 동봉한 FFmpeg는 GPL 빌드이므로 외부 배포 시 라이선스(`tools\FFMPEG_LICENSE.txt`)를 확인하세요.

## 데이터 저장 위치

기본 `D:\FlowKitStudio` (D: 드라이브가 없으면 사용자 폴더). 환경 설정 화면에서 바꿀 수 있으며 재시작 후 적용됩니다.

```
D:\FlowKitStudio\
  app\logs\engine.log   database\flowkit.db   backups\   cache\   temp\
  projects\project_001\ project.json, script\, characters\references\,
                         storyboard\scene_001\images|videos\, audio\, subtitles\, exports\, metadata\
```

DB에는 데이터 루트 기준 상대 경로만 저장합니다. 재생성 결과는 `shot_01_v2.png`처럼 버전으로 쌓이고,
승인된 결과는 덮어쓰지 않습니다.

## Provider (생성 엔진)

| 종류 | 설명 |
|---|---|
| Mock | FFmpeg로 가짜 이미지·영상 생성. 계정 없이 전체 흐름 테스트 (기본값) |
| Dreamina CLI | 설치한 CLI 저장소를 명령 템플릿으로 실행. **기본 템플릿은 설계서의 개념 예시이므로 실제 저장소의 명령·옵션에 맞게 수정해야 합니다.** 드라이런 기본 ON |
| Google Gemini API | AI Studio API 키로 Nano Banana(이미지, 참조 이미지 최대 14장)·Gemini Omni Flash(영상 3~15초, 16:9/9:16) 호출. `POST /v1beta/interactions` (2026-11 문서 기준 — Imagen·Veo 3.1은 종료되어 미지원) |
| BytePlus ModelArk | ModelArk API 키로 공식 Seedream(이미지)·Seedance(영상)를 호출합니다. 2026-12 공식 Python SDK(byteplussdk-arkruntime 3.0.69) 소스를 기준으로 만들었습니다.<br>- 이미지: `POST /images/generations`. 참조 이미지는 data URL로 보냅니다.<br>- 영상: `POST /contents/generations/tasks`로 작업을 만들고 `GET …/tasks/{id}`로 조회합니다. 컷 이미지를 첫 프레임으로 씁니다.<br>- 앱을 다시 켜도 영상 작업을 이어서 받습니다.<br>- 모델 ID는 콘솔에서 활성화한 ID를 입력합니다. 연결 테스트를 누르면 사용 가능한 Seedream/Seedance 모델 ID를 보여 줍니다. |
| OpenAI (ChatGPT) API | OpenAI API 키로 GPT Image(`gpt-image-2.6-sunburst` 기본, flare·2.5·2)를 호출해 이미지만 생성. 참조 이미지가 있으면 `/v1/images/edits`(최대 16장), 없으면 `/v1/images/generations`. 크기는 프로젝트 비율에 맞춰 계산(16의 배수, 최대 3840x2160). OpenAI 영상 API(Sora)는 2026-09-24 종료되어 영상은 미지원. 조직 인증이 필요할 수 있음 (2026-12 문서 기준) |
| OpenAI 호환 HTTP | `/v1/images/generations`, `/v1/videos/generations` 형식 서버 연결 (jimeng-api 계열 등). 필드명 검증 필요 |

인증정보는 Windows 자격 증명 관리자에 저장되고 DB에는 참조 키만 남습니다.
비공식 API·자동 로그인은 서비스 약관과 라이선스(GPL-3.0 등)를 확인한 뒤 사용하세요.

## YouTube 업로드

출력한 MP4를 YouTube Data API v3로 올립니다. 출력 화면에서 파일별로 올리거나, **출력이 끝나면 자동 업로드**를 켜 둘 수 있습니다.

1. Google Cloud 콘솔에서 프로젝트를 만들고 **YouTube Data API v3**를 사용 설정합니다.
2. OAuth 동의 화면을 만들고 본인 Google 계정을 테스트 사용자로 추가합니다.
3. 사용자 인증 정보 → OAuth 클라이언트 ID → **데스크톱 앱**을 만들고 JSON을 내려받습니다. 환경 설정 → YouTube 업로드에서 **client_secret JSON 파일 불러오기**로 등록합니다. 직접 입력도 됩니다.
4. "YouTube 채널 연결"을 누르고 브라우저에서 로그인합니다. 채널을 선택하고 권한을 허용합니다. 루프백 주소와 PKCE를 쓰는 데스크톱 OAuth 흐름입니다.
5. **+ 채널 추가**로 채널을 여러 개 연결할 수 있습니다. 브랜드 계정이나 다른 Google 계정의 채널도 됩니다.
   - 채널마다 갱신 토큰을 따로 저장합니다.
   - 기본 채널을 지정할 수 있습니다.
   - 업로드할 때나 자동 업로드 설정에서 채널을 고릅니다.

"출력이 끝나면 YouTube에 자동 업로드"는 프로젝트별로 저장됩니다. 켜 두면 이후 MP4 출력이 끝날 때마다 지정한 채널로 자동으로 올라갑니다.

- 클라이언트 정보와 갱신 토큰은 Windows 자격 증명 관리자에만 저장됩니다.
- 업로드는 이어 올리기(resumable) 방식입니다. 네트워크 오류가 나거나 앱을 다시 시작해도 받은 위치부터 이어서 올립니다.
- 같은 파일을 다시 올리려 하면 확인을 받습니다.
- AI 생성 콘텐츠 표시(`containsSyntheticMedia`)는 기본으로 켜져 있습니다. 썸네일과 예약 공개도 설정할 수 있습니다.

주의할 점:
- Google 감사(audit)를 받지 않은 API 프로젝트로 올린 영상은 **비공개로 잠깁니다**. 공개로 올리려면 YouTube API 감사를 신청해야 합니다.
- OAuth 동의 화면이 '테스트' 상태이면 7일마다 다시 연결해야 합니다.
- 업로드는 프로젝트의 일일 API 할당량을 소모합니다.

## 테스트

```powershell
cd python_engine
.venv\Scripts\python tests\smoke_test.py      # 대본→컷→프롬프트→이미지→영상→MP4 전체 흐름
.venv\Scripts\python tests\recovery_test.py   # 처리 중 강제 종료 후 재시작 시 작업 복구
.venv\Scripts\python tests\modelark_provider_test.py  # 가짜 서버로 ModelArk 이미지·영상 작업 형식·오류 분류 검증
.venv\Scripts\python tests\openai_provider_test.py  # 가짜 서버로 OpenAI 이미지 요청 형식·오류 분류 검증
.venv\Scripts\python tests\youtube_test.py    # 가짜 Google 서버로 OAuth·이어 올리기·썸네일·오류 분류 검증
```
