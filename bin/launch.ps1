param([string]$Action, [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$rootDir = Split-Path -Parent $PSScriptRoot
$entry = Join-Path $PSScriptRoot 'start.py'
$cache = Join-Path $rootDir 'local_env.json'
Set-Location -LiteralPath $rootDir
$env:PYTHONNOUSERSITE='1'
$env:OPENBLAS_NUM_THREADS='1'
$env:MKL_NUM_THREADS='1'
$env:OMP_NUM_THREADS='1'
$env:PATH = (($env:PATH -split ';') | Where-Object { $_ -notmatch 'xrd_xerus' }) -join ';'
foreach ($v in 'PYTHONPATH','PYTHONHOME','CONDA_PREFIX','CONDA_DEFAULT_ENV') { [Environment]::SetEnvironmentVariable($v,$null,'Process') }
function AsPython([string]$item) {
    if (-not $item) {return}
    $item=$item.Trim().Trim('"')
    if (Test-Path -LiteralPath $item -PathType Container) {$item=Join-Path $item 'python.exe'}
    if ((Split-Path $item -Leaf) -ieq 'python.exe' -and (Test-Path -LiteralPath $item -PathType Leaf)) {
        return (Get-Item -LiteralPath $item).FullName
    }
}
function Probe([string]$item) {
    $candidate=AsPython $item
    if (-not $candidate -or $candidate -match 'xrd_xerus|\\WindowsApps\\') {return $false}
    $savedPath=$env:PATH
    try {
        $prefix=Split-Path $candidate
        $env:PATH="$prefix;$prefix\Library\bin;$savedPath"
        & $candidate -I -B $entry --probe | Out-Host
        return ($LASTEXITCODE -eq 0)
    } finally { $env:PATH=$savedPath }
}
if ($Action -eq 'probe') {
    $silent=$Options -contains '--silent'
    $explicit=@($Options | Where-Object { $_ -and $_ -ne '--silent' })
    if ($explicit.Count) {
        if ($explicit.Count -ne 1 -or -not (Probe $explicit[0])) {exit 2}
        exit 0
    }
    $items=@($env:GSASII_PYTHON)
    if (Test-Path -LiteralPath $cache) {
        try {$items+=((Get-Content $cache -Raw -Encoding UTF8 | ConvertFrom-Json).python)} catch {}
    }
    $bases=@($env:USERPROFILE,$env:LOCALAPPDATA,$env:ProgramFiles,(Join-Path $env:LOCALAPPDATA 'Programs'))
    $bases+=@(Get-PSDrive -PSProvider FileSystem | ForEach-Object {$_.Root})
    foreach ($base in $bases) {
        foreach ($leaf in 'gsas2main','GSAS-II','GSASII','g2conda','miniconda3\envs\gsasii','anaconda3\envs\gsasii') {
            $items+=Join-Path $base $leaf
        }
    }
    $items+=@(Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object {$_.Source})
    foreach ($item in ($items | Select-Object -Unique)) {if (Probe $item) {exit 0}}
    if (-not $silent) {
        while ($guess=Read-Host '请输入 GSAS-II 安装目录或 python.exe 路径，回车退出') {
            if (Probe $guess) {exit 0}
        }
    }
    Write-Host '未找到可用的 GSAS-II 环境。'
    exit 2
}
if (-not (Test-Path -LiteralPath $cache)) {Write-Host '请先运行 0_首次使用_环境自检.bat'; exit 2}
$exe=AsPython ((Get-Content $cache -Raw -Encoding UTF8 | ConvertFrom-Json).python)
if (-not $exe) {Write-Host '原安装路径已失效，请重新自检。'; exit 2}
$prefix=Split-Path $exe
$env:PATH="$prefix;$prefix\Library\bin;$env:PATH"
& $exe -I -B $entry @Options
exit $LASTEXITCODE
