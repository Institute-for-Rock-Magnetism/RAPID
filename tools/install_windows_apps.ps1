#Requires -Version 5.1
<#
.SYNOPSIS
    Installs or removes compiled RapidPy apps for the current Windows user.
.DESCRIPTION
    Install the full suite. -App limits new shortcuts, existing shortcuts
    and pins migrate together. -Uninstall removes the suite as one unit.
    -FilesOnly requires an explicit -InstallRoot and bypasses all shell,
    policy and registry integration for isolated installations.

    -PinTaskbar opts into the Windows 11 Start Layout policy. It appends
    installed Start menu links, preserves existing personal and default pins,
    and backs up StartLayoutFile and LockedStartLayout under HKCU.
    Microsoft documents that a taskbar-only Start Layout GPO locks the
    default Start layout. Users can still manage their taskbar pins unless
    another policy prevents it. The GPO applies at sign-in and checks the
    XML timestamp at each sign-in. Policy refresh can restore removed
    policy pins. Newer Windows builds can apply pins during policy refresh
    without restarting Explorer. Windows 11 24H2 with KB5060829 supports
    PinGeneration to honor user removals. This installer uses the default
    repinning behavior.
    See https://learn.microsoft.com/en-us/windows/configuration/taskbar/pinned-apps

    -Uninstall -PinTaskbar restores the two original policy values for this
    user, independently of which apps are being removed.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string[]]$App,
    [string]$DistDir,
    [string]$InstallRoot,
    [switch]$NoDesktop,
    [switch]$PinTaskbar,
    [switch]$FilesOnly,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
if ($FilesOnly -and ([string]::IsNullOrWhiteSpace($InstallRoot) -or $PinTaskbar)) {
    throw '-FilesOnly requires -InstallRoot and cannot be combined with -PinTaskbar.'
}
$apps = Import-PowerShellDataFile (Join-Path $PSScriptRoot 'windows_apps.psd1')
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $DistDir) { $DistDir = Join-Path $repoRoot 'dist' }

function Get-DefaultInstallRoot {
    if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA) -or $env:LOCALAPPDATA -notmatch '^(?:[A-Za-z]:[\\/]|\\\\)') {
        throw 'LOCALAPPDATA must be an absolute path. Supply -InstallRoot explicitly.'
    }
    Join-Path $env:LOCALAPPDATA 'Programs\RapidPy'
}

if ([string]::IsNullOrWhiteSpace($InstallRoot)) { $InstallRoot = Get-DefaultInstallRoot }
$DistDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DistDir)
$InstallRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($InstallRoot)
$InstallRoot = $InstallRoot.TrimEnd('\')
if ($InstallRoot.Length -le 3) { throw 'Specify an application folder, not a drive root.' }
$versions = Join-Path $InstallRoot 'versions'
$current = Join-Path $InstallRoot 'current'
$historyPath = Join-Path $InstallRoot 'activation.json'
$installerDir = Join-Path $InstallRoot 'installer'
$uninstallScript = Join-Path $installerDir 'install_windows_apps.ps1'
$installerSources = @(
    (Join-Path $PSScriptRoot 'windows_apps.psd1')
    (Join-Path $repoRoot 'installer\portable_bundle.psm1')
    $PSCommandPath
)
$versionPattern = '^\d{17}-[0-9a-f]{8}$'
$driver = 'install_fwbell_drivers'
$uninstallRoot = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall'
$appPathsRoot = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths'
$policyKey = 'Software\Policies\Microsoft\Windows\Explorer'
$policyNames = @('StartLayoutFile', 'LockedStartLayout')
$policyFolder = $InstallRoot
$layoutPath = Join-Path $policyFolder 'LayoutModification.xml'
$backupPath = Join-Path $policyFolder 'StartLayoutPolicyBackup.clixml'

function Initialize-NativeSupport {
    if ('RapidPy.WindowsInstall' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

namespace RapidPy {
    public static class WindowsInstall {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool MoveFileEx(string source, string target, int flags);

        public static void ReplaceFile(string source, string target) {
            // Same-volume rename, with replacement and write-through.
            if (!MoveFileEx(source, target, 0x1 | 0x8))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateFile(
            string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool DeviceIoControl(Microsoft.Win32.SafeHandles.SafeFileHandle handle,
            uint code, byte[] input, int size, IntPtr output, int capacity, out int count, IntPtr overlapped);

        // Replace the mount point data in one filesystem operation. Renaming two
        // directories separately would leave a gap at "current" between renames.
        public static void SetJunction(string path, string target) {
            var substitute = System.Text.Encoding.Unicode.GetBytes(@"\??\" + target);
            var display = System.Text.Encoding.Unicode.GetBytes(target);
            using (var stream = new System.IO.MemoryStream())
            using (var writer = new System.IO.BinaryWriter(stream)) {
                writer.Write(0xA0000003u); // IO_REPARSE_TAG_MOUNT_POINT
                writer.Write(checked((ushort)(12 + substitute.Length + display.Length)));
                writer.Write((ushort)0);
                writer.Write((ushort)0);
                writer.Write((ushort)substitute.Length);
                writer.Write((ushort)(substitute.Length + 2));
                writer.Write((ushort)display.Length);
                writer.Write(substitute);
                writer.Write((ushort)0);
                writer.Write(display);
                writer.Write((ushort)0);
                // GENERIC_WRITE, OPEN_EXISTING, OPEN_REPARSE_POINT | BACKUP_SEMANTICS
                using (var handle = CreateFile(path, 0x40000000, 7, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero)) {
                    int count;
                    if (handle.IsInvalid || !DeviceIoControl(handle, 0x900A4, stream.ToArray(),
                            (int)stream.Length, IntPtr.Zero, 0, out count, IntPtr.Zero))
                        throw new Win32Exception(Marshal.GetLastWin32Error());
                }
            }
        }

        [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
        private class ShellLink {}

        [StructLayout(LayoutKind.Sequential)]
        private struct PropertyKey {
            public Guid Format;
            public uint Id;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct CountedPointer {
            public uint Count;
            public IntPtr Pointer;
        }

        [StructLayout(LayoutKind.Explicit)]
        private struct PropVariant {
            [FieldOffset(0)] public ushort Type;
            [FieldOffset(8)] public IntPtr String;
            // Give the native union its full size on both 32- and 64-bit Windows.
            [FieldOffset(8)] private CountedPointer vector;
        }

        [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"),
         InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IPropertyStore {
            void GetCount(out uint count);
            void GetAt(uint index, out PropertyKey key);
            void GetValue(ref PropertyKey key, out PropVariant value);
            void SetValue(ref PropertyKey key, ref PropVariant value);
            void Commit();
        }

        public static void SetShortcutAppId(string path, string appId) {
            object link = new ShellLink();
            PropVariant value = new PropVariant {
                Type = 31, // VT_LPWSTR
                String = Marshal.StringToCoTaskMemUni(appId)
            };
            try {
                var file = (IPersistFile)link;
                file.Load(path, 2); // STGM_READWRITE
                var store = (IPropertyStore)link;
                PropertyKey key = new PropertyKey {
                    Format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"),
                    Id = 5 // PKEY_AppUserModel_ID
                };
                store.SetValue(ref key, ref value);
                store.Commit();
                file.Save(path, true);
            } finally {
                Marshal.FreeCoTaskMem(value.String);
                Marshal.FinalReleaseComObject(link);
            }
        }
    }
}
'@
}

function Test-BusyExecutable($Path) {
    $name = [IO.Path]::GetFileNameWithoutExtension($Path)
    foreach ($process in Get-Process -Name $name -ErrorAction SilentlyContinue) {
        # A matching elevated process may hide its path from this user.
        if (-not $process.Path -or $process.Path -eq $Path) { return $true }
    }
    if ([IO.File]::Exists($Path)) {
        try {
            # MoveFileEx can report access denied for a file held without delete sharing.
            $probe = [IO.File]::Open($Path, 'Open', 'Read', 'None')
            $probe.Dispose()
        } catch {
            if (Test-FileLockError $_) { return $true }
        }
    }
    return $false
}

function Test-FileLockError($Failure) {
    $exception = $Failure.Exception.GetBaseException()
    if ($exception -is [ComponentModel.Win32Exception]) { return $exception.NativeErrorCode -in @(32, 33, 1224) }
    return ($exception.HResult -band 0xffff) -in @(32, 33, 1224)
}

function New-AppShortcut($Path, $Target, $Metadata, $Arguments = '') {
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
    $temporary = Join-Path ([IO.Path]::GetDirectoryName($Path)) ([guid]::NewGuid().ToString('N') + '.lnk')
    $link = $shell.CreateShortcut($temporary)
    try {
        $link.TargetPath = $Target
        $link.Arguments = $Arguments
        $link.WorkingDirectory = [IO.Path]::GetDirectoryName($Target)
        $link.IconLocation = "$Target,0"
        $link.Description = $Metadata.Name
        $link.Save()
        [RapidPy.WindowsInstall]::SetShortcutAppId($temporary, $Metadata.Aumid)
        [RapidPy.WindowsInstall]::ReplaceFile($temporary, $Path)
    } finally {
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($link)
        [IO.File]::Delete($temporary)
    }
}

function Install-Uninstaller {
    [void][IO.Directory]::CreateDirectory($installerDir)
    Assert-OrdinaryDirectory $installerDir
    foreach ($source in $installerSources) {
        $target = Join-Path $installerDir ([IO.Path]::GetFileName($source))
        if ($source -eq $target) { continue }
        $temporary = "$target.$([guid]::NewGuid()).tmp"
        try {
            [IO.File]::Copy($source, $temporary)
            [RapidPy.WindowsInstall]::ReplaceFile($temporary, $target)
        } finally { [IO.File]::Delete($temporary) }
    }
}

function Remove-Uninstaller {
    # The suite and separate driver share this copy.
    if ($null -ne (Get-CurrentVersion) -or [IO.File]::Exists($driverTarget) -or
        -not [IO.File]::Exists($uninstallScript)) { return }
    Assert-OrdinaryDirectory $installerDir
    foreach ($source in $installerSources) {
        [IO.File]::Delete((Join-Path $installerDir ([IO.Path]::GetFileName($source))))
    }
    if (-not (Get-ChildItem -LiteralPath $installerDir -Force)) { [IO.Directory]::Delete($installerDir) }
}

function Set-AppRegistration($Key, $AppName, $Location, $Metadata, $Version, $Executables) {
    # Escape a trailing backslash when the caller supplies a drive root.
    $commandRoot = $InstallRoot -replace '(\\+)$', '$1$1'
    $uninstallCommand = '"{0}" -NoProfile -ExecutionPolicy Bypass -File "{1}" -Uninstall -App "{2}" -InstallRoot "{3}"' -f
        (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'), $uninstallScript, $AppName, $commandRoot
    $properties = @{
        DisplayName = $Metadata.Name
        DisplayIcon = (Join-Path $Location ($Metadata.Exe + '.exe')) + ',0'
        DisplayVersion = $Version
        Publisher = 'Institute for Rock Magnetism'
        InstallLocation = $Location
        UninstallString = $uninstallCommand
    }
    $registration = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($Key.Substring('HKCU:\'.Length))
    try {
        foreach ($property in $properties.GetEnumerator()) {
            $registration.SetValue($property.Key, $property.Value)
        }
    } finally {
        $registration.Dispose()
    }
    foreach ($exeName in $Executables) {
        $path = Join-Path $appPathsRoot $exeName
        $registration = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($path.Substring('HKCU:\'.Length))
        try {
            $registration.SetValue('', (Join-Path $Location $exeName))
            $registration.SetValue('Path', $Location)
        } finally {
            $registration.Dispose()
        }
    }
}

function Update-TaskbarPolicy($Links) {
    [void][IO.Directory]::CreateDirectory($policyFolder)
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($policyKey)
    try {
        if (-not [IO.File]::Exists($backupPath)) {
            $values = @(foreach ($name in $policyNames) {
                if ($key.GetValueNames() -contains $name) {
                    @{
                        Name = $name
                        Kind = $key.GetValueKind($name).ToString()
                        Value = $key.GetValue($name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
                    }
                }
            })
            $temporary = $backupPath + '.tmp'
            Export-Clixml -LiteralPath $temporary -InputObject @($values)
            [RapidPy.WindowsInstall]::ReplaceFile($temporary, $backupPath)
        }

        $layoutNs = 'http://schemas.microsoft.com/Start/2014/LayoutModification'
        $defaultNs = 'http://schemas.microsoft.com/Start/2014/FullDefaultLayout'
        $taskbarNs = 'http://schemas.microsoft.com/Start/2014/TaskbarLayout'
        if ([IO.File]::Exists($layoutPath)) {
            $previous = [xml][IO.File]::ReadAllText($layoutPath)
            $Links = @($Links) + @(
                foreach ($pin in $previous.GetElementsByTagName('DesktopApp', $taskbarNs)) {
                    $linkPath = $pin.GetAttribute('DesktopApplicationLinkPath')
                    if ([IO.File]::Exists($linkPath)) { $linkPath }
                }
            )
        }
        $layout = New-Object System.Xml.XmlDocument
        $root = $layout.AppendChild($layout.CreateElement('LayoutModificationTemplate', $layoutNs))
        $root.SetAttribute('Version', '1')
        $collection = $root.AppendChild($layout.CreateElement('CustomTaskbarLayoutCollection', $layoutNs))
        $collection.SetAttribute('PinListPlacement', 'Append')
        $taskbar = $collection.AppendChild($layout.CreateElement('defaultlayout', 'TaskbarLayout', $defaultNs))
        $pinList = $taskbar.AppendChild($layout.CreateElement('taskbar', 'TaskbarPinList', $taskbarNs))
        foreach ($linkPath in $Links | Sort-Object -Unique) {
            $pin = $pinList.AppendChild($layout.CreateElement('taskbar', 'DesktopApp', $taskbarNs))
            $pin.SetAttribute('DesktopApplicationLinkPath', $linkPath)
        }
        if (-not [IO.File]::Exists($layoutPath) -or [IO.File]::ReadAllText($layoutPath) -cne $layout.OuterXml) {
            [IO.File]::WriteAllText($layoutPath + '.tmp', $layout.OuterXml)
            [RapidPy.WindowsInstall]::ReplaceFile($layoutPath + '.tmp', $layoutPath)
        }
        $key.SetValue('StartLayoutFile', $layoutPath, [Microsoft.Win32.RegistryValueKind]::String)
        $key.SetValue('LockedStartLayout', 1, [Microsoft.Win32.RegistryValueKind]::DWord)
    } finally {
        $key.Dispose()
    }
}

function Restore-TaskbarPolicy {
    if (-not [IO.File]::Exists($backupPath)) { return }
    $backup = Import-Clixml -LiteralPath $backupPath
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($policyKey)
    try {
        foreach ($name in $policyNames) {
            $saved = $backup | Where-Object { $_.Name -eq $name }
            if ($saved) {
                $value = $saved.Value
                if ($saved.Kind -eq 'MultiString') { $value = [string[]]$value }
                if ($saved.Kind -in @('Binary', 'None')) { $value = [byte[]]$value }
                $key.SetValue($name, $value, [Microsoft.Win32.RegistryValueKind]$saved.Kind)
            } else {
                $key.DeleteValue($name, $false)
            }
        }
    } finally {
        $key.Dispose()
    }
    [IO.File]::Delete($layoutPath)
    [IO.File]::Delete($backupPath)
}

function Install-OneFile($Source, $Target) {
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Target))
    $pending = $Target + '.new'
    if ($Source -and (-not [IO.File]::Exists($pending) -or
        [IO.File]::GetLastWriteTimeUtc($Source) -ge [IO.File]::GetLastWriteTimeUtc($pending))) {
        $temporary = $pending + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
        try {
            [IO.File]::Copy($Source, $temporary)
            [RapidPy.WindowsInstall]::ReplaceFile($temporary, $pending)
        } finally {
            [IO.File]::Delete($temporary)
        }
    }
    if (Test-BusyExecutable $Target) { return $false }
    try {
        [RapidPy.WindowsInstall]::ReplaceFile($pending, $Target)
    } catch {
        if ((Test-FileLockError $_) -or (Test-BusyExecutable $Target)) { return $false }
        throw
    }
    return $true
}

$retiredNames = @($apps.Keys | Where-Object { $apps[$_].Retired } | Sort-Object)
$activeNames = @($apps.Keys | Where-Object { -not $apps[$_].Retired } | Sort-Object)
$requested = if ($App) {
    foreach ($selector in ($App -split ',')) {
        $name = $selector.Trim()
        if ($apps.ContainsKey($name)) { $name.ToLowerInvariant(); continue }
        $match = $apps.Keys | Where-Object {
            $apps[$_].Exe -eq $name -or $apps[$_].Console -eq $name
        }
        if (-not $match) { throw "Unknown RapidPy app '$name'. Choose from: $($activeNames -join ', ')" }
        $match
    }
} else {
    $activeNames
}
foreach ($name in $requested) {
    if ($apps[$name].Retired -and -not $Uninstall) {
        throw "$($apps[$name].Name) has retired. Select -App xyz_control instead."
    }
}


function Assert-OrdinaryDirectory($Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an ordinary directory: $Path"
    }
}

function Get-CurrentVersion {
    if (-not [IO.Directory]::Exists($InstallRoot)) { return }
    Assert-OrdinaryDirectory $InstallRoot
    if ([IO.Directory]::Exists($versions)) { Assert-OrdinaryDirectory $versions }
    $link = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
    if (-not $link) { return }
    $target = [string]$link.Target
    if ($link.LinkType -ne 'Junction' -or [IO.Path]::GetDirectoryName($target) -ne $versions -or
        [IO.Path]::GetFileName($target) -notmatch $versionPattern) {
        throw "Refusing to replace an unmanaged path: $current"
    }
    return $target
}

function Save-Activation($Id, $PreviousId) {
    $history = [ordered]@{ active = $Id; previous = $PreviousId }
    $temporary = "$historyPath.$([guid]::NewGuid()).tmp"
    try {
        [IO.File]::WriteAllText($temporary, ($history | ConvertTo-Json))
        [RapidPy.WindowsInstall]::ReplaceFile($temporary, $historyPath)
    } finally { [IO.File]::Delete($temporary) }
}

function Install-Suite($Source) {
    if ($versions.StartsWith("$Source\", [StringComparison]::OrdinalIgnoreCase) -or $versions -eq $Source) {
        throw 'InstallRoot must be outside the source bundle.'
    }
    $before = Test-RapidPyBundle -Bundle $Source -RequireFullInventory
    foreach ($name in $suiteExes + @('_internal\launchers.json')) {
        if (-not [IO.File]::Exists((Join-Path $Source $name))) { throw "Missing suite executable: $name" }
    }
    foreach ($name in $retiredNames) {
        $exe = $apps[$name].Exe + '.exe'
        if ([IO.File]::Exists((Join-Path $Source $exe))) {
            throw "Suite contains retired launcher $exe. Rebuild the suite before installing."
        }
    }
    # Trust the live junction even if the previous installer stopped just
    # after switching it. Recover a lost junction from recorded activations.
    $previousId = [IO.Path]::GetFileName($previous)
    if (-not $previousId -and [IO.File]::Exists($historyPath)) {
        $record = [IO.File]::ReadAllText($historyPath) | ConvertFrom-Json
        if ($record.active -match $versionPattern) { $previousId = $record.active }
    }
    [void][IO.Directory]::CreateDirectory($versions)
    Assert-OrdinaryDirectory $versions
    $id = [DateTime]::UtcNow.ToString('yyyyMMddHHmmssfff') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
    $target = Join-Path $versions $id
    $stage = "$target.tmp"
    if ([IO.Directory]::Exists($stage)) { throw "Staging folder exists: $stage" }
    try {
        Copy-Item -LiteralPath $Source -Destination $stage -Recurse -Force
        $after = Test-RapidPyBundle -Bundle $stage -RequireFullInventory
        if ($before.manifest_sha256 -ne $after.manifest_sha256) { throw 'Build changed during copy.' }
        Install-Uninstaller
        [IO.Directory]::Move($stage, $target)
        if ($previous) {
            [RapidPy.WindowsInstall]::SetJunction($current, $target)
        } else {
            # Publish the initial junction only once it has a valid target.
            [void][IO.Directory]::CreateDirectory($stage)
            [RapidPy.WindowsInstall]::SetJunction($stage, $target)
            [IO.Directory]::Move($stage, $current)
        }
        Save-Activation $id $previousId
        Write-Host "Verified $($after.files_checked) files. $current -> $target"
    } finally {
        if ([IO.Directory]::Exists($stage)) {
            # A junction must always be unlinked non-recursively.
            $junction = [IO.File]::GetAttributes($stage) -band [IO.FileAttributes]::ReparsePoint
            if ($junction) { [IO.Directory]::Delete($stage) }
            else { Remove-IdleStage $stage }
        }
    }
}

function Test-IdleTree($Path) {
    # Probe the entire tree before deleting ANY file. A mapped image (even
    # when launched through current) rejects write access. Fail closed on
    # access errors, unexpected links, and handles without exclusive access.
    try {
        $todo = [Collections.Generic.Stack[string]]::new()
        $todo.Push($Path)
        while ($todo.Count) {
            $dir = $todo.Pop()
            Assert-OrdinaryDirectory $dir
            foreach ($item in [IO.DirectoryInfo]::new($dir).EnumerateFileSystemInfos()) {
                if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
                if ($item -is [IO.DirectoryInfo]) { $todo.Push($item.FullName); continue }
                $probe = [IO.File]::Open($item.FullName, 'Open', 'ReadWrite', 'None')
                $probe.Dispose()
            }
        }
        return $true
    } catch { return $false }
}

function Remove-IdleStage($Path) {
    if (Test-IdleTree $Path) { [IO.Directory]::Delete($Path, $true) }
    else { Write-Warning "Keeping busy or inaccessible staging folder $Path" }
}

function Remove-StaleStages {
    if (-not [IO.Directory]::Exists($versions)) { return }
    foreach ($folder in Get-ChildItem -LiteralPath $versions -Directory -Filter '*.tmp' -Force) {
        if ($folder.Extension -eq '.tmp' -and [IO.Path]::GetFileNameWithoutExtension($folder.Name) -match $versionPattern) {
            Remove-IdleStage $folder.FullName
        }
    }
}

function Remove-OldVersions {
    if (-not [IO.Directory]::Exists($versions)) { return }
    $active = Get-CurrentVersion
    $rollback = $null
    if (-not $Uninstall) {
        $history = [IO.File]::ReadAllText($historyPath) | ConvertFrom-Json
        if ($history.active -ne [IO.Path]::GetFileName($active)) {
            throw 'Activation history disagrees with current. Skipping version cleanup.'
        }
        $rollback = $history.previous
    }
    $candidates = Get-ChildItem -LiteralPath $versions -Directory -Force |
        Where-Object { $_.Name -match $versionPattern -and $_.FullName -ne $active -and $_.Name -ne $rollback }
    foreach ($folder in $candidates) {
        $path = $folder.FullName
        if ($folder.Parent.FullName -ne $versions -or -not (Test-IdleTree $path)) {
            Write-Warning "Keeping busy or inaccessible version $path"
            continue
        }
        try {
            $null = Test-RapidPyBundle -Bundle $path -RequireFullInventory
        } catch {
            Write-Warning "Keeping version $path. $($_.Exception.Message)"
            continue
        }
        [IO.Directory]::Delete($path, $true)
    }
    if (-not (Get-ChildItem -LiteralPath $versions -Force)) { [IO.Directory]::Delete($versions) }
}

function Remove-LegacyApp($Name) {
    $meta = $apps[$Name]
    $exe = $meta.Exe + '.exe'
    $allowed = @($exe, "$exe.new")
    if ($Name -in @('rapid_main', 'usb234_output_test')) {
        $allowed += @('_internal','build_manifest.json','OperatorGuide.md','StationAcceptance.md',
                      'Verify-RapidPy.ps1','portable_bundle.psm1','RapidPyUSB234Test.exe')
        if ($meta.Console) { $allowed += $meta.Console + '.exe' }
    }
    foreach ($suffix in @('', '.old', '.new')) {
        $path = Join-Path $InstallRoot ($Name + $suffix)
        if (-not [IO.Directory]::Exists($path)) { continue }
        if (-not (Test-IdleTree $path) -or (Test-BusyExecutable (Join-Path $path $exe))) {
            Write-Warning "Keeping busy legacy app $path. Rerun after normal shutdown."
            continue
        }
        $other = Get-ChildItem -LiteralPath $path -Force | Where-Object {
            $_.Name -notin $allowed -or ($_.PSIsContainer -and $_.Name -ne '_internal')
        }
        if ($other -or -not ([IO.File]::Exists((Join-Path $path $exe)) -or
                              [IO.File]::Exists((Join-Path $path "$exe.new")))) {
            Write-Warning "Keeping unrecognized legacy contents in $path"
            continue
        }
        [IO.Directory]::Delete($path, $true)
    }
}

function Test-InstalledTarget([string]$Target) {
    # Links can outlive the executable or junction. Compare normalized paths
    # without resolving the junction or requiring the target to still exist.
    if ($Target -notmatch '^(?:[A-Za-z]:[\\/]|\\\\)') { return $false }
    try {
        return [IO.Path]::GetFullPath($Target).StartsWith("$InstallRoot\", [StringComparison]::OrdinalIgnoreCase)
    } catch { return $false }
}

function Get-Registration($Key) {
    $registered = Get-Item -LiteralPath $Key
    try {
        return @{
            Location = $registered.GetValue('InstallLocation', $registered.GetValue('Path', ''))
            Target = $registered.GetValue('', '')
        }
    } finally { $registered.Dispose() }
}

function Remove-Registration($Key, $Location, $RetiredExe) {
    if (-not (Test-Path -LiteralPath $Key)) { return }
    $registered = Get-Registration $Key
    if ($RetiredExe) {
        # App Paths is shared across installations. Check the actual executable,
        # including older per-app and versioned paths, before removing the key.
        if (-not (Test-InstalledTarget $registered.Target) -or
            [IO.Path]::GetFileName($registered.Target) -ne $RetiredExe) { return }
    } elseif ($registered.Location -ne $Location) { return }
    Remove-Item -LiteralPath $Key
}

function Remove-TaskbarPin($File) {
    # Ask Explorer to update the pin and its Taskband state together. Never
    # delete a pinned .lnk by itself or guess at a localized/different verb.
    try {
        $explorer = New-Object -ComObject Shell.Application
        $item = $explorer.NameSpace($File.DirectoryName).ParseName($File.Name)
        foreach ($verb in $item.Verbs()) {
            if ($verb.Name.Replace('&', '').Trim() -eq 'Unpin from taskbar') {
                $verb.DoIt()
                for ($i = 0; $i -lt 20; $i++) {
                    if (-not [IO.File]::Exists($File.FullName)) { return }
                    Start-Sleep -Milliseconds 100
                }
                break
            }
        }
    } catch {
        Write-Warning "Explorer could not unpin $($File.FullName). $($_.Exception.Message)"
    } finally {
        if ($explorer) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($explorer) }
    }
    # Keep the target usable if the shell cannot confirm unpinning.
    throw "Keeping taskbar pin and installation. Unpin '$($File.FullName)' manually, then retry uninstall."
}

function Get-ShortcutInfo($File) {
    $link = $shell.CreateShortcut($File.FullName)
    try { return @{ Target = $link.TargetPath; Arguments = $link.Arguments } }
    finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($link) }
}

function Update-ShellLinks($Names, $Location) {
    $byExe = @{}
    $updated = @{}
    foreach ($name in $Names) {
        $meta = $apps[$name]
        $byExe[$meta.Exe + '.exe'] = $meta
        if ($meta.Console) { $byExe[$meta.Console + '.exe'] = $meta }
    }
    $pinFolder = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'
    # Match by target, including renamed links and pins. Leave unrelated
    # shortcuts and other installations alone. Never create a pin here.
    foreach ($folder in @($pinFolder, $startMenu, $desktop)) {
        if (-not [IO.Directory]::Exists($folder)) { continue }
        foreach ($file in Get-ChildItem -LiteralPath $folder -Filter '*.lnk' -File) {
            $link = Get-ShortcutInfo $file
            $old = $link.Target
            if (-not $old) { continue }
            $exe = [IO.Path]::GetFileName($old)
            $meta = $byExe[$exe]
            if (-not $meta) { continue }
            $installed = Test-InstalledTarget $old
            if ($meta.Retired) {
                if (-not $installed -or ($NoDesktop -and $folder -eq $desktop)) { continue }
                if ($folder -eq $pinFolder) {
                    try { Remove-TaskbarPin $file }
                    catch { Write-Warning "Could not remove retired pin '$($file.FullName)'. Unpin it manually." }
                } else {
                    [IO.File]::Delete($file.FullName)
                }
                continue
            }
            $fromDist = [IO.Path]::GetDirectoryName($old) -in @($DistDir, $bundle)
            if (-not $installed -and ($Uninstall -or -not $fromDist)) { continue }
            if ($Uninstall -and $folder -eq $pinFolder) {
                Remove-TaskbarPin $file
            } elseif ($Uninstall) {
                [IO.File]::Delete($file.FullName)
            } else {
                New-AppShortcut $file.FullName (Join-Path $Location $exe) $meta $link.Arguments
                $updated[$file.FullName] = $exe
            }
        }
    }
    if ($Uninstall) { return }
    foreach ($name in $Names) {
        if ($apps[$name].Retired -or $name -notin $requested) { continue }
        $meta = $apps[$name]
        $label = if ($meta.Link) { $meta.Link } else { $meta.Name }
        $target = Join-Path $Location ($meta.Exe + '.exe')
        foreach ($folder in @($startMenu, $desktop)) {
            if ($NoDesktop -and $folder -eq $desktop) { continue }
            $path = Join-Path $folder "$label.lnk"
            if ($updated[$path] -ne ($meta.Exe + '.exe')) {
                # Preserve a matching label that points to a different app or installation.
                if ([IO.File]::Exists($path)) {
                    Write-Warning "Keeping unrelated shortcut '$path'."
                    continue
                }
                New-AppShortcut $path $target $meta
            }
            if ($folder -eq $startMenu) { $pins.Add($path) }
        }
    }
}

function Update-SuiteIntegration {
    Update-ShellLinks ($suiteNames + $retiredNames) $current
    foreach ($name in $retiredNames) {
        $exe = $apps[$name].Exe + '.exe'
        Remove-Registration (Join-Path $appPathsRoot $exe) -RetiredExe $exe
    }
    $entry = Join-Path $uninstallRoot 'RapidPy'
    if ($Uninstall) {
        Remove-Registration $entry $current
        foreach ($exe in $suiteExes) { Remove-Registration (Join-Path $appPathsRoot $exe) $current }
    } else {
        $version = [Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $current 'RapidPyMain.exe')).ProductVersion
        Set-AppRegistration $entry 'rapid_main' $current @{ Name='RapidPy'; Exe='RapidPyMain' } $version $suiteExes
    }
}

$suiteNames = @($activeNames | Where-Object { $_ -ne $driver })
$suiteExes = @(foreach ($name in $suiteNames) {
    $apps[$name].Exe + '.exe'
    if ($apps[$name].Console) { $apps[$name].Console + '.exe' }
})
$bundle = Join-Path $DistDir 'RapidPy'
if ([IO.Directory]::Exists((Join-Path $DistDir '_internal'))) { $bundle = $DistDir }
$driverSource = Join-Path $DistDir 'install_fwbell_drivers.exe'
$driverFolder = Join-Path $InstallRoot $driver
$driverTarget = Join-Path $driverFolder 'install_fwbell_drivers.exe'
$doSuite = @($requested | Where-Object { $_ -ne $driver }).Count -gt 0
$doDriver = $driver -in $requested -and ($Uninstall -or $App -or [IO.File]::Exists($driverSource))
if (-not $doDriver) { $requested = @($requested | Where-Object { $_ -ne $driver }) }
$action = if ($Uninstall) { 'Uninstall' } else { 'Install' }
$plan = @()
if ($doSuite) { $plan += "suite ($bundle, verified versions, junction $current, legacy cleanup)" }
if ($doDriver) { $plan += "separate driver utility $driverTarget" }
if (-not $FilesOnly) {
    $linkNames = if ($doSuite -and $Uninstall) { $suiteNames } else { $requested }
    $plan += "Start links ($($linkNames -join ', ')), existing desktop links and taskbar pins, App Paths and Installed apps"
    if (-not $NoDesktop) { $plan += 'desktop shortcuts' }
    if ($doSuite -and $retiredNames.Count) {
        $links = if ($NoDesktop) { 'Start links' } else { 'Start and desktop links' }
        $retirement = "Remove retired $links and App Paths, attempt to unpin ($($retiredNames -join ', '))"
        $plan += $retirement
    }
    if ($PinTaskbar) { $plan += 'taskbar policy' }
}
if (-not $PSCmdlet.ShouldProcess($InstallRoot, "$action $($plan -join '; ')")) { return }

$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$mutex = [Threading.Mutex]::new($false, "Local\RapidPy.WindowsInstall.$sid")
$ownsMutex = $false
$shell = $null
$pins = [Collections.Generic.List[string]]::new()
try {
    try { $ownsMutex = $mutex.WaitOne([TimeSpan]::FromSeconds(30)) }
    catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { throw 'Another RapidPy installer is running.' }
    Initialize-NativeSupport
    $previous = Get-CurrentVersion
    if (-not $FilesOnly) {
        $startMenu = Join-Path ([Environment]::GetFolderPath('Programs', 'DoNotVerify')) 'RapidPy'
        $desktop = [Environment]::GetFolderPath('DesktopDirectory', 'DoNotVerify')
        $shell = New-Object -ComObject WScript.Shell
        if ($Uninstall -and $PinTaskbar) { Restore-TaskbarPolicy }
    }

    if ($doSuite) {
        Import-Module (Join-Path $repoRoot 'installer\portable_bundle.psm1') -Force
        Remove-StaleStages
        if (-not $Uninstall) { Install-Suite $bundle }
        if (-not $FilesOnly) {
            if ($retiredNames.Count) { Write-Host $retirement }
            Update-SuiteIntegration
        }
        if ($Uninstall) {
            if ($previous) { [IO.Directory]::Delete($current) }
            if ([IO.File]::Exists($historyPath)) { [IO.File]::Delete($historyPath) }
        }
        foreach ($name in $suiteNames + $retiredNames) {
            if (-not $FilesOnly) {
                $legacy = Join-Path $InstallRoot $name
                Remove-Registration (Join-Path $uninstallRoot "RapidPy.$name") $legacy
                if ($Uninstall -and -not $apps[$name].Retired) {
                    foreach ($stem in @($apps[$name].Exe, $apps[$name].Console)) {
                        if ($stem) { Remove-Registration (Join-Path $appPathsRoot "$stem.exe") $legacy }
                    }
                }
            }
            Remove-LegacyApp $name
        }
        Remove-OldVersions
    }

    if ($doDriver) {
        $key = Join-Path $uninstallRoot "RapidPy.$driver"
        $file = 'install_fwbell_drivers.exe'
        if ([IO.Directory]::Exists($driverFolder)) { Assert-OrdinaryDirectory $driverFolder }
        if ($Uninstall) {
            if (-not $FilesOnly) {
                Update-ShellLinks @($driver) $driverFolder
                Remove-Registration $key $driverFolder
                Remove-Registration (Join-Path $appPathsRoot $file) $driverFolder
            }
            Remove-LegacyApp $driver
        } else {
            if (-not [IO.File]::Exists($driverSource)) { throw "Missing $driverSource" }
            if (-not $doSuite) { Install-Uninstaller }
            if (-not (Install-OneFile $driverSource $driverTarget)) {
                Write-Warning 'Driver utility in use. Rerun the installer after it exits.'
            } elseif (-not $FilesOnly) {
                Update-ShellLinks @($driver) $driverFolder
                $project = [IO.File]::ReadAllText((Join-Path $repoRoot 'RapidPy\pyproject.toml'))
                $version = [regex]::Match($project, '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
                Set-AppRegistration $key $driver $driverFolder $apps[$driver] $version @($file)
            }
        }
    }
    if ($PinTaskbar -and $pins.Count) { Update-TaskbarPolicy $pins }
    if ($Uninstall) { Remove-Uninstaller }
    if ($Uninstall -and [IO.Directory]::Exists($InstallRoot) -and -not (Get-ChildItem -LiteralPath $InstallRoot -Force)) {
        [IO.Directory]::Delete($InstallRoot)
    }
} finally {
    if ($shell) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell) }
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
