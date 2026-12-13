param([switch]$Uninstall)
$ErrorActionPreference = "Stop"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinDir = Join-Path $env:LOCALAPPDATA "Programs\AgyApps"
$VenvDir = Join-Path $AppDir ".venv"
$Launcher = Join-Path $BinDir "agemacs.bat"
$StartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\AgyEditor.lnk"
$LegacyStartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Agemacs.lnk"
$DesktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "AgyEditor.lnk"

if ($Uninstall) {
    Remove-Item -Force -ErrorAction SilentlyContinue $Launcher, $StartMenu, $LegacyStartMenu, $DesktopShortcut
    Write-Host "Uninstalled AgyEditor (agemacs) launchers."
    exit 0
}

Set-Location $AppDir
if (Get-Command uv -ErrorAction SilentlyContinue) {
    Write-Host "[OK] uv detected - provisioning standalone Python 3.11 runtime..."
    if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
        uv python install 3.11
        uv venv --python 3.11 $VenvDir
    }
    uv pip install --python (Join-Path $VenvDir "Scripts\python.exe") -r requirements.txt
    try {
        uv pip install --python (Join-Path $VenvDir "Scripts\python.exe") --only-binary=:all: pywinpty | Out-Null
    } catch {
        Write-Host "[--] Optional pywinpty skipped."
    }
} else {
    $PyCmd = $null
    foreach ($cand in @("py", "python")) {
        if (Get-Command $cand -ErrorAction SilentlyContinue) {
            $PyCmd = $cand
            break
        }
    }
    if (-not $PyCmd) {
        throw "Python 3.10+ or 'uv' is required. Install Python from https://www.python.org/downloads/windows/ or uv from https://astral.sh/uv."
    }
    if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
        if ($PyCmd -eq "py") {
            & py -3 -m venv $VenvDir
        } else {
            & python -m venv $VenvDir
        }
    }
    $VenvPy = Join-Path $VenvDir "Scripts\python.exe"
    & $VenvPy -m pip install --upgrade pip | Out-Null
    & $VenvPy -m pip install -r requirements.txt
    try {
        & $VenvPy -m pip install --only-binary=:all: pywinpty | Out-Null
    } catch {
        Write-Host "[--] Optional pywinpty skipped."
    }
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$PyW = Join-Path $VenvDir "Scripts\pythonw.exe"
$Editor = Join-Path $AppDir "editor.py"

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
"@echo off`r`nstart `"`" `"$PyW`" `"$Editor`" %*" | Set-Content -Encoding ASCII $Launcher

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) {
    [Environment]::SetEnvironmentVariable("Path", $BinDir, "User")
} elseif ($UserPath -notlike "*$BinDir*") {
    [Environment]::SetEnvironmentVariable("Path", "$UserPath;$BinDir", "User")
}

$Wsh = New-Object -ComObject WScript.Shell
foreach ($LnkPath in @($StartMenu, $DesktopShortcut)) {
    $Shortcut = $Wsh.CreateShortcut($LnkPath)
    $Shortcut.TargetPath = $PyW
    $Shortcut.Arguments = "`"$Editor`""
    $Shortcut.WorkingDirectory = $AppDir
    $Shortcut.Description = "AgyEditor (agemacs) Scientific LaTeX, Typst, Markdown and QM Editor"
    $Shortcut.Save()
}

& $VenvPy (Join-Path $AppDir "doctor.py")
Write-Host "Installed AgyEditor (agemacs) to $BinDir and added Start Menu + Desktop shortcuts."
