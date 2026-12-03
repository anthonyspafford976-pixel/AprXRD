param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference='Stop'
$bin=Split-Path -Parent $PSScriptRoot
$kit=Split-Path -Parent $bin
$cache=Join-Path $kit 'local_env.json'
Set-Location -LiteralPath $kit
function Test-AnalysisPython([string]$candidate) {
    if (-not $candidate -or $candidate -match 'xrd_xerus|\\WindowsApps\\') {return}
    if (Test-Path -LiteralPath $candidate -PathType Container) {$candidate=Join-Path $candidate 'python.exe'}
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {return}
    if ((Split-Path $candidate -Leaf) -ine 'python.exe') {return}
    $oldPath=$env:PATH
    $prefix=Split-Path -Parent $candidate
    try {
        $env:PATH="$prefix;$prefix\Library\bin;$oldPath"
        & $candidate -I -B -c 'import sys,numpy,scipy;sys.exit(sys.version_info < (3,10))'
        if ($LASTEXITCODE -eq 0) {return $candidate}
    } finally { $env:PATH=$oldPath }
}
$candidates=@($env:APRXRD_PYTHON,$env:GSASII_PYTHON)
if(Test-Path -LiteralPath $cache) {
    try { $candidates+=((Get-Content -Raw -Encoding UTF8 -LiteralPath $cache | ConvertFrom-Json).python) } catch {}
}
$bases=@($env:USERPROFILE,$env:LOCALAPPDATA,$env:ProgramFiles,(Join-Path $env:LOCALAPPDATA 'Programs'))
$bases+=@(Get-PSDrive -PSProvider FileSystem | ForEach-Object {$_.Root})
foreach ($base in $bases) {
    foreach ($leaf in 'gsas2main','GSAS-II','GSASII','g2conda','miniconda3\envs\gsasii','anaconda3\envs\gsasii') {
        $candidates+=Join-Path $base $leaf
    }
}
$candidates+=@(Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object {$_.Source})
$pythonPath=$null
foreach($candidate in ($candidates | Select-Object -Unique)) {
    $pythonPath=Test-AnalysisPython $candidate
    if($pythonPath){break}
}
if(-not $pythonPath){
    if ($Options -contains '--no-browser') { exit 2 }
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object Windows.Forms.OpenFileDialog
    try {
        $picker.Title = 'AprXRD · 选择装有 NumPy 和 SciPy 的 Python 3.10+'
        $picker.Filter = 'Python (python.exe)|python.exe'
        $picker.CheckFileExists = $true
        if ($picker.ShowDialog() -ne [Windows.Forms.DialogResult]::OK) { exit 2 }
        $pythonPath = Test-AnalysisPython $picker.FileName
        if (-not $pythonPath) {
            [Windows.Forms.MessageBox]::Show('请使用已安装 NumPy、SciPy 的 Python 3.10 或更高版本；精修可选择 GSAS-II 自带的 Python。','AprXRD') | Out-Null
            exit 2
        }
    } finally { $picker.Dispose() }
}
$prefix=Split-Path -Parent $pythonPath
$env:PATH="$prefix;$prefix\Library\bin;"+(($env:PATH -split ';' | Where-Object {$_ -notmatch 'xrd_xerus'}) -join ';')
foreach($v in 'PYTHONPATH','PYTHONHOME','CONDA_PREFIX','CONDA_DEFAULT_ENV'){[Environment]::SetEnvironmentVariable($v,$null,'Process')}
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='1'
$env:MKL_NUM_THREADS='1'
$env:PYTHONNOUSERSITE='1'
$pythonw = Join-Path $prefix 'pythonw.exe'
$entry = 'desktop.py'
if ($Options) { $entry = 'server.py' }
$serviceArgs = @('-I','-B','-u',('"'+(Join-Path $PSScriptRoot $entry)+'"'))
if ($Options) { $serviceArgs += $Options }
if(Test-Path -LiteralPath $pythonw -PathType Leaf){
    Start-Process -FilePath $pythonw -ArgumentList $serviceArgs -WorkingDirectory $kit -WindowStyle Hidden
} else {
    Start-Process -FilePath $pythonPath -ArgumentList $serviceArgs -WorkingDirectory $kit -WindowStyle Minimized
}
