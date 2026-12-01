# FlowKit Studio 설치 파일 만들기 (Windows, NSIS)
#
#   powershell -ExecutionPolicy Bypass -File build\package.ps1 [-Version 0.1.0] [-SkipBuild]
#
# 결과: bin\FlowKitStudio-amd64-installer.exe
# 설치 파일 구성: FlowKitStudio.exe + python_engine(임베디드 Python·패키지 포함) + resources + tools(ffmpeg/ffprobe)
# 설치 위치: %LOCALAPPDATA%\Programs\FlowKit Studio AI (관리자 권한 불필요)
param(
    [string]$Version = "0.1.0",
    [switch]$SkipBuild
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Stage = Join-Path $Root "build\stage"
$Cache = Join-Path $Root "build\cache"
$Nsis = Join-Path $Root "build\windows\nsis"
$Venv = Join-Path $Root "python_engine\.venv\Scripts\python.exe"
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User") + ";$env:USERPROFILE\go\bin"

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }

# 1) 앱 빌드
if (-not $SkipBuild) {
    Step "앱 빌드 (wails3 build)"
    Push-Location $Root; wails3 build; $ok = $?; Pop-Location
    if (-not $ok) { throw "wails3 build 실패" }
}
$Exe = Join-Path $Root "bin\FlowKitStudio.exe"
if (-not (Test-Path $Exe)) { throw "bin\FlowKitStudio.exe 가 없습니다" }

# 2) 스테이징 폴더 준비
Step "동봉 파일 준비: $Stage"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force $Stage, $Cache | Out-Null
$EngineOut = Join-Path $Stage "python_engine"
robocopy (Join-Path $Root "python_engine") $EngineOut /E /NFL /NDL /NJH /NJS /NP `
    /XD .venv tests __pycache__ /XF *.pyc | Out-Null
robocopy (Join-Path $Root "resources") (Join-Path $Stage "resources") /E /NFL /NDL /NJH /NJS /NP | Out-Null

# 3) 임베디드 Python (개발용 venv 와 같은 버전)
$PyVer = & $Venv -c "import platform; print(platform.python_version())"
$PyTag = & $Venv -c "import sys; print(f'python{sys.version_info.major}{sys.version_info.minor}')"
Step "임베디드 Python $PyVer"
$Zip = Join-Path $Cache "python-$PyVer-embed-amd64.zip"
if (-not (Test-Path $Zip)) {
    $Url = "https://www.python.org/ftp/python/$PyVer/python-$PyVer-embed-amd64.zip"
    Write-Host "다운로드: $Url"
    Invoke-WebRequest -Uri $Url -OutFile "$Zip.part" -UseBasicParsing
    Move-Item "$Zip.part" $Zip -Force
}
$Runtime = Join-Path $EngineOut "runtime"
Expand-Archive -Path $Zip -DestinationPath $Runtime -Force
# ._pth: 패키지 폴더 추가 + site 활성화 (임베디드 Python 은 기본적으로 site-packages 를 보지 않는다)
$Pth = Join-Path $Runtime "$PyTag._pth"
$pthLines = @("$PyTag.zip", ".", "Lib\site-packages", "..", "import site")
[IO.File]::WriteAllLines($Pth, $pthLines)

Step "엔진 패키지 설치 (requirements.txt → runtime\Lib\site-packages)"
& $Venv -m pip install --disable-pip-version-check --no-compile --only-binary=:all: `
    --target (Join-Path $Runtime "Lib\site-packages") -r (Join-Path $Root "python_engine\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install 실패" }

Step "임베디드 Python 동작 확인"
Push-Location $EngineOut
& (Join-Path $Runtime "python.exe") -c "import fastapi, uvicorn, pydantic, keyring, multipart; import main; print('engine import OK')"
$ok = ($LASTEXITCODE -eq 0); Pop-Location
if (-not $ok) { throw "임베디드 Python 에서 엔진을 불러오지 못했습니다" }

# 4) FFmpeg / FFprobe
Step "FFmpeg 동봉"
$Tools = Join-Path $Stage "tools"
New-Item -ItemType Directory -Force $Tools | Out-Null
foreach ($t in "ffmpeg", "ffprobe") {
    $src = (Get-Command $t -ErrorAction SilentlyContinue).Source
    if (-not $src) { throw "$t 를 PATH 에서 찾을 수 없습니다 (winget install Gyan.FFmpeg)" }
    Copy-Item $src $Tools -Force
    $lic = Join-Path (Split-Path -Parent (Split-Path -Parent $src)) "LICENSE"
    if (Test-Path $lic) { Copy-Item $lic (Join-Path $Tools "FFMPEG_LICENSE.txt") -Force }
}

# 5) NSIS 설치 파일
Step "설치 파일 생성 (NSIS)"
$MakeNsis = (Get-Command makensis -ErrorAction SilentlyContinue).Source
if (-not $MakeNsis) { $MakeNsis = "${env:ProgramFiles(x86)}\NSIS\makensis.exe" }
if (-not (Test-Path $MakeNsis)) { throw "makensis 가 없습니다 (winget install NSIS.NSIS)" }
if (-not (Test-Path (Join-Path $Nsis "MicrosoftEdgeWebview2Setup.exe"))) {
    wails3 generate webview2bootstrapper -dir $Nsis
}
Push-Location $Nsis
& $MakeNsis /V2 -DWAILS_INSTALL_SCOPE=user -DREQUEST_EXECUTION_LEVEL=user `
    "-DINFO_PRODUCTVERSION=$Version" "-DARG_WAILS_AMD64_BINARY=$Exe" "-DSTAGE_DIR=$Stage" project.nsi
$ok = ($LASTEXITCODE -eq 0); Pop-Location
if (-not $ok) { throw "makensis 실패" }

$Out = Join-Path $Root "bin\FlowKitStudio-amd64-installer.exe"
$size = "{0:N1} MB" -f ((Get-Item $Out).Length / 1MB)
Step "완료: $Out ($size)"
