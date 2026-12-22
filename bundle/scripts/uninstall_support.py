"""Remove only verified home installations after the launcher exits."""
import json
import os
from pathlib import Path
import subprocess


def default_data_home():
    return Path(os.environ.get("TENNIS_COACH_HOME") or Path(os.environ["LOCALAPPDATA"]) / "TennisCoach")


def configured_records_dir(data_home=None):
    home = data_home or default_data_home()
    try:
        return Path(json.loads((home / "config.json").read_text(encoding="utf8"))["records_dir"])
    except (OSError, KeyError, TypeError, ValueError):
        return home / "Results"


CLEANUP = r"""
$ErrorActionPreference = 'Stop'
$base = $env:TC_BASE
$library = $env:TC_LIBRARY
$testMode = $env:TC_ISOLATED -eq '1'
function Assert-PlainTree($folder) {
    if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw $folder.FullName }
    foreach ($entry in $folder.GetFileSystemInfos()) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw $entry.FullName }
        if ($entry -is [IO.DirectoryInfo]) { Assert-PlainTree $entry }
    }
}
function Remove-VerifiedFolder($folder) {
    Assert-PlainTree $folder
    [IO.Directory]::Delete($folder.FullName, $true)
}
function Find-BusyProcesses($appFolders) {
    $prefixes = @($appFolders | ForEach-Object { $_.FullName.TrimEnd('\') + '\' })
    $found = @()
    foreach ($proc in Get-Process -ErrorAction SilentlyContinue) {
        try {
            $p = $proc.Path
            if (!$p) { continue }
            foreach ($prefix in $prefixes) {
                if ($p.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
                    $found += $proc
                    break
                }
            }
        } catch {
            # System/elevated processes may deny Path inspection.
        }
    }
    return $found
}
try {
    $launcher = Get-Process -Id ([int]$env:TC_LAUNCHER) -ErrorAction SilentlyContinue
    if ($launcher -and !$launcher.WaitForExit(15000)) { throw '请关闭卸载窗口后重试' }
    $apps = @(Get-ChildItem -LiteralPath $base -Directory | Where-Object {
        $_.Name -match '^(App-\d+\.\d+\.\d+|stage)-[0-9a-f]{32}$' -and
        (Test-Path -LiteralPath (Join-Path $_.FullName 'scripts\analyze_video.py')) -and
        (Test-Path -LiteralPath (Join-Path $_.FullName 'python.exe'))
    })
    if (!$apps.Count) { throw '未找到有效安装目录' }
    $exitFile = Join-Path $base 'close-studio.request'
    try {
        [IO.File]::WriteAllText($exitFile, 'exit')
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 250
            if (-not (Find-BusyProcesses $apps).Count) { break }
        }
    } finally {
        if (Test-Path -LiteralPath $exitFile) { [IO.File]::Delete($exitFile) }
    }
    foreach ($app in $apps) {
        $prefix = $app.FullName.TrimEnd('\') + '\'
        if (($library.TrimEnd('\') + '\').StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw '请先将训练库移出程序目录'
        }
    }
    if ((Find-BusyProcesses $apps).Count) {
        throw '工作台仍在运行。请等待分析完成，重启电脑后直接从桌面卸载。'
    }
    if ($env:TC_PURGE -eq '1') {
        if (!(Test-Path -LiteralPath $library -PathType Container)) { throw '请连接记录磁盘后重试' }
        foreach ($dir in Get-ChildItem -LiteralPath $library -Directory) {
            if ($dir.Name -notmatch '^\d{8}-\d{6}-[a-z0-9_]{6,8}$') { continue }
            $analysis = Join-Path $dir.FullName 'analysis.json'
            $metaFile = Join-Path $dir.FullName 'session_meta.json'
            $verified = $false
            if (Test-Path -LiteralPath $analysis) {
                try {
                    $info = Get-Content -Raw -Encoding UTF8 -LiteralPath $analysis | ConvertFrom-Json
                    if ($info.tool -eq 'rate-my-tennis/analyze_video') { $verified = $true }
                } catch {
                    # Corrupted analysis.json: fall back to session_meta.json check below.
                }
            }
            if (!$verified -and (Test-Path -LiteralPath $metaFile)) {
                try {
                    $meta = Get-Content -Raw -Encoding UTF8 -LiteralPath $metaFile | ConvertFrom-Json
                    if ($meta.id -eq $dir.Name) { $verified = $true }
                } catch { }
            }
            if ($verified) { Remove-VerifiedFolder $dir }
        }
        $inbox = Join-Path $library '.inbox'
        if (Test-Path -LiteralPath $inbox -PathType Container) {
            $drafts = Get-Item -Force -LiteralPath $inbox
            if ($drafts.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw $inbox }
            foreach ($draft in $drafts.GetDirectories()) {
                if ($draft.Name -match '^[a-f0-9]{32}$' -and (Test-Path -LiteralPath (Join-Path $draft.FullName 'draft.json'))) {
                    Remove-VerifiedFolder $draft
                }
            }
            if (!$drafts.GetFileSystemInfos().Length) { $drafts.Delete() }
        }
        foreach ($dataFile in 'config.json', 'deleted_records.json', 'coach_profile.json') {
            $fp = Join-Path $base $dataFile
            if (Test-Path -LiteralPath $fp) { [IO.File]::Delete($fp) }
        }
    }
    foreach ($app in $apps) { Remove-VerifiedFolder $app }
    foreach ($trash in Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^\.trash-[0-9a-f]{32}$' }) {
        try { Remove-VerifiedFolder $trash } catch { }
    }
    foreach ($log in Get-ChildItem -LiteralPath $base -File -Filter 'studio.log*' -ErrorAction SilentlyContinue) {
        try { [IO.File]::Delete($log.FullName) } catch { }
    }
    if (!$testMode) {
        $desktop = [Environment]::GetFolderPath('DesktopDirectory')
        foreach ($name in '网球训练复盘 · 家用版', '网球复盘记录', '卸载网球教练') {
            $lnk = Join-Path $desktop ($name + '.lnk')
            if (Test-Path -LiteralPath $lnk) { [IO.File]::Delete($lnk) }
        }
        [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKey('Software\Microsoft\Windows\CurrentVersion\Uninstall\TennisCoach', $false)
    }
    foreach ($folder in (Join-Path $base 'Results'), $base) {
        if ([IO.Directory]::Exists($folder) -and ![IO.Directory]::GetFileSystemEntries($folder).Length) {
            [IO.Directory]::Delete($folder)
        }
    }
    $message = '卸载完成。训练目录 ' + $library
} catch {
    $message = '卸载未完成。' + $_.Exception.Message
    if ($testMode) { throw }
}
if (!$testMode) {
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show($message, '网球训练复盘')
}
"""


def schedule_uninstall(delete_records=False):
    home = default_data_home()
    app = Path(__file__).resolve().parents[1]
    isolated = os.environ.get("TENNIS_COACH_NO_SHORTCUT") == "1"
    if home.resolve() != app.parent or home.is_junction() or home.is_symlink() or not (app / "installed.ok").is_file():
        raise ValueError("请从已安装的家用版启动卸载。")
    library = configured_records_dir(home)
    if not library.is_absolute() or library.resolve() == Path(library.anchor) or library.is_junction() or library.is_symlink():
        raise ValueError("请先检查训练目录。")
    env = dict(
        os.environ,
        TC_BASE=str(home.resolve()),
        TC_LIBRARY=str(library.resolve()),
        TC_PURGE=str(int(delete_records)),
        TC_ISOLATED=str(int(isolated)),
        TC_LAUNCHER=str(os.getpid()),
    )
    return subprocess.Popen(
        [
            os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            CLEANUP,
        ],
        env=env,
        cwd=os.environ["TEMP"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
