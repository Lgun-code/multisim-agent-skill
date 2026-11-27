[CmdletBinding()]
param(
    [string]$RootDir = "",
    [string]$MultisimDir = "",
    [string]$Python32 = "",
    [switch]$InstallAntigravityPlugin,
    [switch]$SkipBootstrap
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $RootDir) {
    $RootDir = $RepoRoot
}
$RootDir = [System.IO.Path]::GetFullPath($RootDir)
New-Item -ItemType Directory -Force -Path $RootDir, (Join-Path $RootDir "cache"), (Join-Path $RootDir "tools"), (Join-Path $RootDir "projects"), (Join-Path $RootDir "archive"), (Join-Path $RootDir "upstream") | Out-Null

Write-Host "==> [1/6] Discovering local NI Multisim installation..."
function Find-MultisimInstall {
    param([string]$Override)
    $candidates = @()
    if ($Override -and (Test-Path $Override)) {
        $candidates += (Resolve-Path $Override).Path
    }
    foreach ($regPath in @(
        "HKLM:\SOFTWARE\WOW6432Node\National Instruments\Circuit Design Suite",
        "HKLM:\SOFTWARE\National Instruments\Circuit Design Suite"
    )) {
        if (Test-Path $regPath) {
            Get-ChildItem $regPath -ErrorAction SilentlyContinue | ForEach-Object {
                $props = Get-ItemProperty $_.PsPath -ErrorAction SilentlyContinue
                foreach ($propName in @("Path", "InstallDir", "InstallPath")) {
                    $val = $props.$propName
                    if ($val -and (Test-Path $val)) {
                        $candidates += (Resolve-Path $val).Path
                    }
                }
            }
        }
    }
    foreach ($pf in @(${env:ProgramFiles(x86)}, $env:ProgramFiles)) {
        if ($pf) {
            $niDir = Join-Path $pf "National Instruments"
            if (Test-Path $niDir) {
                Get-ChildItem $niDir -Directory -Filter "Circuit Design Suite*" -ErrorAction SilentlyContinue | ForEach-Object {
                    $candidates += $_.FullName
                }
            }
        }
    }
    $valid = $candidates | Select-Object -Unique | Where-Object {
        (Test-Path (Join-Path $_ "Multisim.exe")) -or (Test-Path (Join-Path $_ "MSInterface.dll"))
    } | Sort-Object -Descending
    return $valid | Select-Object -First 1
}

$DetectedMultisim = Find-MultisimInstall -Override $MultisimDir
if (-not $DetectedMultisim) {
    throw "No NI Multisim installation found. Install NI Circuit Design Suite or pass -MultisimDir <path>."
}
$env:MULTISIM_INSTALL_DIR = $DetectedMultisim
$env:MULTISIM_AI_ROOT = $RootDir
Write-Host "    Found Multisim at: $DetectedMultisim"

Write-Host "==> [2/6] Locating 32-bit Python for Multisim COM..."
function Find-Python32Exe {
    param([string]$Explicit)
    if ($Explicit -and (Test-Path $Explicit)) { return (Resolve-Path $Explicit).Path }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $py32 = & py -3-32 -c "import sys, struct; print(sys.executable) if struct.calcsize('P')*8 == 32 else sys.exit(1)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $py32 -and (Test-Path $py32.Trim())) {
                return $py32.Trim()
            }
        } catch {}
    }
    foreach ($glob in @(
        "$env:LOCALAPPDATA\Programs\Python\Python*-32\python.exe",
        "C:\Python*-32\python.exe"
    )) {
        $hit = Get-Item $glob -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        try {
            $pyCur = & python -c "import sys, struct; print(sys.executable) if struct.calcsize('P')*8 == 32 else sys.exit(1)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $pyCur) { return $pyCur.Trim() }
        } catch {}
    }
    return $null
}

$VenvDir = Join-Path $RootDir ".venv32"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    $Py32Exe = Find-Python32Exe -Explicit $Python32
    if (-not $Py32Exe) {
        throw "32-bit Python (win32) not found. Install Python 3.10-3.12 (32-bit) or pass -Python32 <path\to\python.exe>."
    }
    Write-Host "    Creating 32-bit venv with: $Py32Exe"
    & $Py32Exe -m venv $VenvDir
}
if (-not (Test-Path $VenvPy)) {
    throw "Failed to create 32-bit venv at $VenvDir"
}

Write-Host "==> [3/6] Installing multisim-compat and upstream multisim-mcp..."
& $VenvPy -m pip install --upgrade pip
& $VenvPy -m pip install -e $RepoRoot

$UpstreamDir = Join-Path $RootDir "upstream\multisim-mcp"
if (-not (Test-Path $UpstreamDir)) {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "git is required to clone upstream multisim-mcp."
    }
    git clone --depth 1 "https://github.com/yxy050208/multisim-mcp.git" $UpstreamDir
}
$UpstreamPkgDir = Join-Path $UpstreamDir "mcp_server"
if (-not (Test-Path $UpstreamPkgDir)) {
    throw "Upstream mcp_server directory not found at $UpstreamPkgDir"
}
& $VenvPy -m pip install -e $UpstreamPkgDir

Write-Host "==> [4/6] Checking Node.js and electronics-workbench-decoder..."
$EwdDir = Join-Path $RootDir "tools\ewd"
$EwdJs = Join-Path $EwdDir "node_modules\electronics-workbench-decoder\dist\ewd.js"
if (-not (Test-Path $EwdJs)) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "Node.js / npm is required to install electronics-workbench-decoder."
    }
    New-Item -ItemType Directory -Force -Path $EwdDir | Out-Null
    npm install --prefix $EwdDir electronics-workbench-decoder
}

Write-Host "==> [5/6] Checking offline ngspice..."
$NgLocal = @(
    (Join-Path $RootDir "tools\ngspice\Spice64\bin\ngspice_con.exe"),
    (Join-Path $RootDir "tools\ngspice\bin\ngspice_con.exe")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
$NgPath = Get-Command ngspice_con -ErrorAction SilentlyContinue
if ($NgLocal) {
    Write-Host "    Found local ngspice: $NgLocal"
} elseif ($NgPath) {
    Write-Host "    Found PATH ngspice: $($NgPath.Source)"
} else {
    Write-Warning "ngspice_con.exe not found yet. Offline pre-verification needs ngspice installed on PATH or under '$RootDir\tools\ngspice\Spice64\bin\ngspice_con.exe' (download from https://sourceforge.net/projects/ngspice/files/ng-spice-rework/)."
}

if ($InstallAntigravityPlugin) {
    $PluginDest = Join-Path $env:USERPROFILE ".gemini\config\plugins\multisim"
    New-Item -ItemType Directory -Force -Path $PluginDest | Out-Null
    Copy-Item (Join-Path $RepoRoot "plugin.json") $PluginDest -Force
    Copy-Item (Join-Path $RepoRoot "skills") $PluginDest -Recurse -Force
    Write-Host "    Installed Antigravity plugin to: $PluginDest"
}

Write-Host "==> [6/6] Bootstrapping local Multisim component templates and SQLite index..."
if (-not $SkipBootstrap) {
    $ProbeScript = Join-Path $RepoRoot "skills\multisim-analog\scripts\probe.py"
    & $VenvPy -X utf8 $ProbeScript --bootstrap --rebuild-index --check-com
} else {
    Write-Host "    Skipped bootstrap (-SkipBootstrap)."
}

Write-Host "Done. Next run probe/sim_verify/finalize_ms14 with '$VenvPy -X utf8'."
