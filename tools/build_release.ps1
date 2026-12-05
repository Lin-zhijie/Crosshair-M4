param(
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Venv = Join-Path $Root ".build-venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$PyInstaller = Join-Path $Venv "Scripts\pyinstaller.exe"

if (-not $PythonExe) {
    $recorded = Join-Path $Root "pythonw.path"
    if (Test-Path -LiteralPath $recorded) {
        $PythonExe = (Get-Content -LiteralPath $recorded | Select-Object -First 1).Trim()
        $PythonExe = $PythonExe -replace "pythonw\.exe$", "python.exe"
    } else {
        $PythonExe = (Get-Command python.exe -ErrorAction Stop).Source
    }
}

if (-not (Test-Path -LiteralPath $VenvPython)) {
    & $PythonExe -m venv $Venv
}

& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r (Join-Path $Root "requirements-build.txt")

$Csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $Csc)) {
    $Csc = Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe"
}
& $Csc /nologo /target:exe /optimize+ `
    "/out:$(Join-Path $Root 'tools\shortcut_tool.exe')" `
    (Join-Path $Root "tools\shortcut_tool.cs")
if ($LASTEXITCODE -ne 0) {
    throw "shortcut_tool.exe compilation failed"
}

Push-Location $Root
try {
    & $PyInstaller --noconfirm --clean "Crosshair-M4.spec"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed"
    }

    $Built = Join-Path $Root "dist\Crosshair-M4"
    if (-not (Test-Path -LiteralPath (Join-Path $Built "Crosshair-M4.exe"))) {
        throw "Built executable was not found"
    }
    Copy-Item -LiteralPath (Join-Path $Built "Crosshair-M4.exe") `
        -Destination (Join-Path $Root "Crosshair-M4.exe") -Force
    $BuiltInternal = (Resolve-Path -LiteralPath (Join-Path $Built "_internal")).Path
    $DestInternal = [System.IO.Path]::GetFullPath((Join-Path $Root "_internal"))
    if (-not $DestInternal.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to update runtime files outside the project"
    }
    & robocopy $BuiltInternal $DestInternal /MIR /NFL /NDL /NJH /NJS /NP
    if ($LASTEXITCODE -gt 7) {
        throw "Copying runtime files failed"
    }
} finally {
    Pop-Location
}

Write-Host "Release ready: $(Join-Path $Root 'Crosshair-M4.exe')"
