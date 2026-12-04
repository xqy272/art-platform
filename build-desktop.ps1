param([switch]$SkipDependencies)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv-art/Scripts/python.exe'
    if (!(Test-Path -LiteralPath $python)) {
        py -3 -m venv .venv-art
        if ($LASTEXITCODE) { throw '无法创建 Python 虚拟环境。' }
    }
    if (!$SkipDependencies) {
        & $python -m pip install --disable-pip-version-check -r art_workbench/requirements.txt -r art_workbench/desktop/requirements-build.txt
        if ($LASTEXITCODE) { throw '桌面打包依赖安装失败。' }
    }
    $buildRoot = Join-Path $PSScriptRoot ('.desktop-build/' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss-fff'))
    New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
    $iconPath = Join-Path $buildRoot 'ArtWorkbench.ico'
    $bundledData = Join-Path $PSScriptRoot 'art_workbench/data'
    & $python -X utf8 -m art_workbench.desktop.build_icon $iconPath
    if ($LASTEXITCODE) { throw '桌面图标生成失败。' }
    & $python -m PyInstaller --onedir --windowed --name ArtWorkbench --icon $iconPath `
        --distpath (Join-Path $buildRoot 'dist') --workpath (Join-Path $buildRoot 'objects') --specpath $buildRoot `
        --add-data "$bundledData;art_workbench/data" --collect-submodules tiktoken_ext `
        --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets `
        --exclude-module tkinter --exclude-module unittest art_workbench/desktop/__main__.py
    if ($LASTEXITCODE) { throw '桌面程序构建失败。' }
    $bundle = Join-Path $buildRoot 'dist/ArtWorkbench'
    Copy-Item -LiteralPath 'art_workbench/desktop/NOTICES.md' -Destination $bundle
    Write-Output $bundle
} finally { Pop-Location }
