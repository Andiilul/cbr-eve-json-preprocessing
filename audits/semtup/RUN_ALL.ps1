param(
    [string]$ProjectRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
    [ValidateSet('http','tls','all')][string]$App = 'all',
    [string]$Python = 'python',
    [switch]$VerifyExport,
    [switch]$FullCorrelation
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path $ProjectRoot).Path
$OutDir = Join-Path $ProjectRoot 'audit_results'
$Common = @('--project-root', $ProjectRoot, '--app', $App, '--out-dir', $OutDir)
& $Python (Join-Path $PSScriptRoot '01_profile_raw_features.py') @Common --resume
if ($LASTEXITCODE -ne 0) { throw 'Profiling gagal; periksa pesan di atas.' }
$CorrSource = 'sample'
if ($FullCorrelation) { $CorrSource = 'full' }
& $Python (Join-Path $PSScriptRoot '02_audit_correlation.py') @Common --source $CorrSource
if ($LASTEXITCODE -ne 0) { throw 'Correlation gagal; periksa pesan di atas.' }
& $Python (Join-Path $PSScriptRoot '03_audit_feature_flow.py') @Common
if ($LASTEXITCODE -ne 0) { throw 'Feature flow gagal; periksa pesan di atas.' }
$Extra = @()
if ($VerifyExport) { $Extra += '--verify-export' }
& $Python (Join-Path $PSScriptRoot '04_audit_probing.py') @Common @Extra
if ($LASTEXITCODE -ne 0) { throw 'Audit probing gagal; periksa pesan di atas.' }
Write-Host "Selesai. Baca status dan consistency_checks pada $OutDir."
