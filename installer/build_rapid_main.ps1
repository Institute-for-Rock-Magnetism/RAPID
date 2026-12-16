param(
    [string]$Python = $env:RAPIDPY_BUILD_PYTHON,
    [string[]]$App,
    [switch]$IncludeDriver,
    [switch]$NoDesktop,
    # Build one module's app on its own, for that module's release. Never installs.
    [string]$Module = '',
    [ValidatePattern('^(\d+\.\d+\.\d+)?$')][string]$ModuleVersion = '',
    [ValidatePattern('^([0-9a-f]{40}|[0-9a-f]{64})?$')][string]$SourceRevision = ""
)
# Native tools (pip, PyInstaller) log to stderr; Windows PowerShell 5.1 turns that into
# terminating errors under "Stop". Failures are detected through $LASTEXITCODE instead.
$ErrorActionPreference = "Continue"
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $Python) {
    $venv = Join-Path $repoRoot '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $venv) { $venv } else { 'python.exe' }
}
$Python = (Get-Command $Python -CommandType Application -ErrorAction Stop).Source
if ($IncludeDriver) {
    & $Python -m PyInstaller --noconfirm --clean --distpath (Join-Path $repoRoot 'dist') --workpath (Join-Path $repoRoot 'build') (Join-Path $PSScriptRoot 'install_fwbell_drivers.spec')
    if ($LASTEXITCODE) { throw 'Driver installer build failed.' }
}
$stage = Join-Path $repoRoot ('.tmp\portable-build-' + [guid]::NewGuid().ToString('N'))
$wheelDir = Join-Path $stage 'wheel'
$packageDir = Join-Path $stage 'packages'
& $Python -m pip --disable-pip-version-check wheel --no-index --no-deps --no-build-isolation --wheel-dir $wheelDir (Join-Path $repoRoot 'RapidPy')
if ($LASTEXITCODE -ne 0) { throw 'Release wheel build failed.' }
$wheels = @(Get-ChildItem -LiteralPath $wheelDir -Filter 'berkeley_rapidpy-*.whl')
if ($wheels.Count -ne 1) { throw 'Expected one RapidPy wheel from this build.' }
$wheel = $wheels[0]
& $Python -m pip --disable-pip-version-check install --no-index --no-deps --no-compile --upgrade --target $packageDir $wheel.FullName
if ($LASTEXITCODE -ne 0) { throw 'Release package staging failed.' }
$savedPackageDir = $env:RAPIDPY_RELEASE_PACKAGES
$savedAppVersion = $env:RAPIDPY_APP_VERSION
try {
    $env:RAPIDPY_RELEASE_PACKAGES = $packageDir
    $apps = Import-PowerShellDataFile (Join-Path $repoRoot 'tools\windows_apps.psd1') -ErrorAction Stop
    $apps.Remove('install_fwbell_drivers')
    # Keep shared Python packages in the wheel. Only active apps get launchers.
    foreach ($name in @($apps.Keys)) {
        if ($apps[$name].Retired) { $apps.Remove($name) }
        elseif ($Module -and $name -ne $Module) { $apps.Remove($name) }
    }
    if (-not $apps.Count) { throw "$Module has no app to build." }
    $env:RAPIDPY_APP_VERSION = $ModuleVersion
    $apps | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $packageDir 'launchers.json') -Encoding UTF8 -ErrorAction Stop
    & $Python -m PyInstaller --noconfirm --distpath (Join-Path $repoRoot 'dist') --workpath (Join-Path $stage 'build') (Join-Path $PSScriptRoot 'rapidpy_suite.spec')
    if ($LASTEXITCODE -ne 0) { throw 'Portable app build failed.' }
} finally {
    $env:RAPIDPY_RELEASE_PACKAGES = $savedPackageDir
    $env:RAPIDPY_APP_VERSION = $savedAppVersion
}
$ErrorActionPreference = 'Stop'
$bundleDir = Join-Path $repoRoot 'dist\RapidPy'
if ($Module) {
    & $Python (Join-Path $PSScriptRoot 'check_suite.py') $bundleDir
    if ($LASTEXITCODE -ne 0) { throw 'App self-check failed.' }
    Write-Output "Module app: $bundleDir"
    return
}
Copy-Item -LiteralPath (Join-Path $repoRoot 'docs\rapid-main-portable-release.md') -Destination (Join-Path $bundleDir 'OperatorGuide.md') -Force
Copy-Item -LiteralPath (Join-Path $repoRoot 'docs\rapid_hardware_acceptance_procedure_2026-08-29.md') -Destination (Join-Path $bundleDir 'StationAcceptance.md') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'verify_rapid_main.ps1') -Destination (Join-Path $bundleDir 'Verify-RapidPy.ps1')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'portable_bundle.psm1') -Destination $bundleDir
Import-Module (Join-Path $PSScriptRoot 'portable_bundle.psm1') -Force
$manifest = [ordered]@{
    schema = 'rapidpy.portable_build.v2'
    built_at_utc = [DateTimeOffset]::UtcNow.ToString('o')
    source_revision = $SourceRevision.ToLowerInvariant()
    wheel = $wheel.Name
    wheel_sha256 = Get-RapidPyFileHash -Path $wheel.FullName
    files = @(Get-RapidPyBundleInventory -Bundle $bundleDir)
}
# Publish the installable manifest only after all launchers pass, even for artifacts.
& $Python (Join-Path $PSScriptRoot 'check_suite.py') $bundleDir
if ($LASTEXITCODE -ne 0) { throw 'Suite launcher self-check failed. Installation stopped.' }
$manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $bundleDir 'build_manifest.json') -Encoding utf8
Write-Output "Portable app: $(Join-Path $repoRoot 'dist\RapidPy\RapidPyMain.exe')"
if ($env:RAPIDPY_SKIP_INSTALL -ne '1') {
    $DistDir = if ($IncludeDriver) { Join-Path $repoRoot 'dist' } else { $bundleDir }
    & (Join-Path $repoRoot 'tools\install_windows_apps.ps1') -App $App -NoDesktop:$NoDesktop -DistDir $DistDir
}
