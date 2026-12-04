param([switch]$WithEffekseer, [switch]$DesktopOnly)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv-art/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        py -3 -m venv .venv-art
        if ($LASTEXITCODE) { throw 'Python environment creation failed.' }
    }
    & $python -m pip install --disable-pip-version-check -r art_workbench/requirements.txt
    if ($LASTEXITCODE) { throw 'Python dependency installation failed.' }
    if ($DesktopOnly) {
        & $python -m pip install --disable-pip-version-check -r art_workbench/desktop/requirements.txt
        if ($LASTEXITCODE) { throw 'Desktop dependency installation failed.' }
    } else {
        npm.cmd --prefix art_workbench/web ci --ignore-scripts --no-audit
        if ($LASTEXITCODE) { throw 'Frontend dependency installation failed.' }
        npm.cmd --prefix art_workbench/web run build
        if ($LASTEXITCODE) { throw 'Frontend build failed.' }
    }
    if ($WithEffekseer) {
        npm.cmd --prefix effect_worker ci --ignore-scripts --no-audit
        if ($LASTEXITCODE) { throw 'Effekseer worker dependency installation failed.' }
        & $python -X utf8 effect_worker/setup_runtime.py
        if ($LASTEXITCODE) { throw 'Effekseer runtime installation failed.' }
    }
} finally {
    Pop-Location
}
