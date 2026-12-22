using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

class Installer {
    const string AppVersion = "0.9.0";

    static void Shortcut(string folder, string name, string target, string args, string cwd) {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(Path.Combine(folder, name + ".lnk"));
        link.TargetPath = target;
        link.Arguments = args;
        link.WorkingDirectory = cwd;
        link.Save();
    }

    static void Check(string folder) {
        var info = new ProcessStartInfo(Path.Combine(folder, "python.exe"), "-B -X utf8 scripts\\check.py");
        info.WorkingDirectory = folder;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        using (var proc = Process.Start(info)) {
            var output = proc.StandardOutput.ReadToEndAsync();
            string error = proc.StandardError.ReadToEnd();
            proc.WaitForExit();
            if (proc.ExitCode != 0)
                throw new Exception("运行环境自检失败\n" + error.Substring(Math.Max(0, error.Length - 1200)) + "\n" + output.Result);
        }
    }

    static void LaunchStudio(string folder) {
        var info = new ProcessStartInfo(Path.Combine(folder, "pythonw.exe"), "-B -X utf8 scripts\\studio.py");
        info.WorkingDirectory = folder;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        Process.Start(info);
    }

    static void RegisterUninstall(string folder) {
        string pythonw = Path.Combine(folder, "pythonw.exe");
        string dialog = Path.Combine(folder, "scripts\\uninstall_dialog.py");
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\TennisCoach")) {
            key.SetValue("DisplayName", "网球训练复盘");
            key.SetValue("DisplayVersion", AppVersion);
            key.SetValue("Publisher", "Tennis Coach Local");
            key.SetValue("InstallLocation", folder);
            key.SetValue("DisplayIcon", pythonw);
            key.SetValue("UninstallString", "\"" + pythonw + "\" -B -X utf8 \"" + dialog + "\"");
            key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }

    static bool IsDefaultStudioAlive() {
        try {
            var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:8765/api/health");
            req.Timeout = 350;
            req.ReadWriteTimeout = 350;
            req.Proxy = null;
            using (var resp = (HttpWebResponse)req.GetResponse()) {
                return (int)resp.StatusCode == 200;
            }
        } catch {
            return false;
        }
    }

    static void RequestClose(string home) {
        string request = Path.Combine(home, "close-studio.request");
        try {
            File.WriteAllText(request, "upgrade", new UTF8Encoding(false));
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < 5000) {
                if (!IsDefaultStudioAlive()) {
                    System.Threading.Thread.Sleep(250);
                    break;
                }
                System.Threading.Thread.Sleep(250);
            }
        } catch {
        } finally {
            try { File.Delete(request); } catch { }
        }
    }

    static bool HasRunningProcessUnder(string folderFull) {
        string prefix = folderFull.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        try {
            foreach (Process proc in Process.GetProcesses()) {
                try {
                    string exePath = proc.MainModule.FileName;
                    if (!string.IsNullOrEmpty(exePath) && exePath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) {
                        return true;
                    }
                } catch {
                    // System/elevated processes deny MainModule inspection; ignore safely.
                } finally {
                    try { proc.Dispose(); } catch { }
                }
            }
        } catch { }
        return false;
    }

    static void TryTrashDelete(string home, string full) {
        if ((File.GetAttributes(full) & FileAttributes.ReparsePoint) != 0) return;
        if (HasRunningProcessUnder(full)) {
            Console.WriteLine("旧版进程占用中，留待下次升级清理：" + Path.GetFileName(full));
            return;
        }
        try {
            foreach (string exe in new string[] { "python.exe", "pythonw.exe" }) {
                string path = Path.Combine(full, exe);
                if (File.Exists(path)) {
                    using (File.Open(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) { }
                }
            }
            string trash = Path.Combine(home, ".trash-" + Guid.NewGuid().ToString("N"));
            Directory.Move(full, trash);
            Directory.Delete(trash, true);
            Console.WriteLine("已清理旧版目录：" + Path.GetFileName(full));
        } catch (IOException) {
            Console.WriteLine("旧版占用中，留待下次升级清理。");
        } catch (UnauthorizedAccessException) {
            Console.WriteLine("旧版目录受保护。");
        }
    }

    static void CleanupOldVersions(string home, string current) {
        string currentFull = Path.GetFullPath(current).TrimEnd(Path.DirectorySeparatorChar);
        foreach (string folder in Directory.GetDirectories(home)) {
            string full = Path.GetFullPath(folder).TrimEnd(Path.DirectorySeparatorChar);
            if (full.Equals(currentFull, StringComparison.OrdinalIgnoreCase)) continue;
            string name = Path.GetFileName(full);
            if ((File.GetAttributes(full) & FileAttributes.ReparsePoint) != 0) continue;

            if (Regex.IsMatch(name, @"^\.trash-[a-f0-9]{32}$", RegexOptions.IgnoreCase)) {
                if (!HasRunningProcessUnder(full)) {
                    try { Directory.Delete(full, true); } catch { }
                }
                continue;
            }
            if (Regex.IsMatch(name, @"^stage-[a-f0-9]{32}$", RegexOptions.IgnoreCase)) {
                try {
                    if ((DateTime.UtcNow - Directory.GetLastWriteTimeUtc(full)).TotalHours >= 1.0) {
                        TryTrashDelete(home, full);
                    }
                } catch { }
                continue;
            }
            if (!Regex.IsMatch(name, @"^App-\d+\.\d+\.\d+-[a-f0-9]{32}$", RegexOptions.IgnoreCase)) continue;
            if (!File.Exists(Path.Combine(full, "installed.ok")) || !File.Exists(Path.Combine(full, "scripts", "analyze_video.py"))) continue;
            TryTrashDelete(home, full);
        }
    }

    static string RecordsDir(string home) {
        string fallback = Path.Combine(home, "Results");
        try {
            string config = Path.Combine(home, "config.json");
            if (!File.Exists(config)) return Directory.CreateDirectory(fallback).FullName;
            string text = File.ReadAllText(config, Encoding.UTF8);
            var serializer = new JavaScriptSerializer();
            var parsed = serializer.Deserialize<Dictionary<string, object>>(text);
            if (parsed == null || !parsed.ContainsKey("records_dir") || parsed["records_dir"] == null)
                return Directory.CreateDirectory(fallback).FullName;
            string raw = Convert.ToString(parsed["records_dir"]);
            raw = Environment.ExpandEnvironmentVariables(raw);
            if (string.IsNullOrWhiteSpace(raw) || !Path.IsPathRooted(raw))
                return Directory.CreateDirectory(fallback).FullName;
            return Directory.CreateDirectory(Path.GetFullPath(raw)).FullName;
        } catch {
            return Directory.CreateDirectory(fallback).FullName;
        }
    }

    [STAThread]
    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        bool test = args.Length == 1 && args[0] == "--verify";
        string stage = null;
        try {
            string home = test ? Path.Combine(Environment.CurrentDirectory, "独立 验证") :
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TennisCoach");
            string desktop = test ? home : Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            Directory.CreateDirectory(home);
            string results = RecordsDir(home);
            if (!test) RequestClose(home);
            Console.WriteLine("正在安装或覆盖升级网球训练复盘 " + AppVersion + "，请稍候…");

            stage = Directory.CreateDirectory(Path.Combine(home, "stage-" + Guid.NewGuid().ToString("N"))).FullName;
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read)) {
                int done = 0;
                foreach (var entry in zip.Entries) {
                    string file = Path.GetFullPath(Path.Combine(stage, entry.FullName));
                    if (!file.StartsWith(stage + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException();
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    using (var input = entry.Open())
                    using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write))
                        input.CopyTo(output);
                    if (++done % 1000 == 0) Console.WriteLine("{0} / {1}", done, zip.Entries.Count);
                }
            }
            Console.WriteLine("正在验证模型、视频解码、浏览器工作台和选片窗口…");
            Check(stage);
            File.WriteAllText(Path.Combine(stage, "installed.ok"), AppVersion, new UTF8Encoding(false));

            string app = Path.Combine(home, "App-" + AppVersion + "-" + Guid.NewGuid().ToString("N"));
            Directory.Move(stage, app);
            stage = null;

            Shortcut(desktop, "网球训练复盘 · 家用版", Path.Combine(app, "pythonw.exe"), "-B -X utf8 scripts\\studio.py", app);
            Shortcut(desktop, "网球复盘记录", results, "", home);
            Shortcut(desktop, "卸载网球教练", Path.Combine(app, "pythonw.exe"), "-B -X utf8 scripts\\uninstall_dialog.py", app);
            if (!test) RegisterUninstall(app);
            CleanupOldVersions(home, app);
            Console.WriteLine("安装完成 " + app);
            if (!test) {
                MessageBox.Show(
                    "已完成安装或覆盖升级，现在会打开浏览器工作台。\n\n" +
                    "配置、训练记录和个人档案会保留，无需先卸载旧版。\n" +
                    "以后收到新版安装包时，直接双击运行即可覆盖升级。\n" +
                    "如果旧版正在分析视频，不会被强行结束；等待完成后再刷新新版页面即可。\n\n" +
                    "以后双击桌面「网球训练复盘 · 家用版」即可启动，不会弹出黑色命令行窗口。\n" +
                    "在「设置」里可以把训练记录改到其他磁盘，也可以直接点击「卸载应用」。\n\n" + results,
                    "网球训练复盘 · 安装完成"
                );
                LaunchStudio(app);
                System.Threading.Thread.Sleep(1200);
                CleanupOldVersions(home, app);
            }
            return 0;
        } catch (Exception ex) {
            if (!string.IsNullOrEmpty(stage) && Directory.Exists(stage)) {
                try { Directory.Delete(stage, true); } catch { }
            }
            Console.Error.WriteLine(ex);
            if (!test) MessageBox.Show(ex.Message, "网球训练复盘 · 安装失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
