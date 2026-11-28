param(
    [string]$Python
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Python) {
    $Python = Join-Path $repository '.venv-research\Scripts\python.exe'
}
$benchmark = Join-Path $PSScriptRoot 'run_benchmark.py'
$results = Join-Path $repository 'research\results'

& $Python -u $benchmark --out (Join-Path $results 'raw')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

foreach ($repeat in 1..3) {
    & $Python -u $benchmark --pilot 201 --out (Join-Path $results "repeats\r$repeat")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

& $Python (Join-Path $PSScriptRoot 'verify_results.py') --require-complete --out (Join-Path $results 'verification.json')
exit $LASTEXITCODE
