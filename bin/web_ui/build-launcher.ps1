$ErrorActionPreference = 'Stop'
$runtime = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$compiler = Join-Path $runtime 'csc.exe'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$icon = Join-Path $PSScriptRoot 'aprxrd.ico'
$output = Join-Path $root 'AprXRD.exe'
& $compiler /nologo /target:winexe /optimize+ /utf8output /codepage:65001 /reference:System.Windows.Forms.dll "/win32icon:$icon" "/out:$output" (Join-Path $PSScriptRoot 'Launcher.cs')
exit $LASTEXITCODE
