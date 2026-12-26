using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// Entry point only for build.cmd portable. Leave the normal and legacy builds independent.
static class Portable {
    const string MaskVersion = "mask-0.9.0";
    static readonly string Home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TouchWeave");

    [STAThread] static void Main() {
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        bool first;
        using (var instance = new Mutex(true, @"Local\TouchWeave.Portable", out first)) {
            if (!first) { MessageBox.Show("单文件版已打开，请切换到现有窗口。", "TouchWeave"); return; }
            try {
                Directory.CreateDirectory(Home);
                string library = Path.Combine(Home, "touchweave-library.json");
                if (!File.Exists(library)) {
                    var seed = new TouchWeaveLibrary();
                    seed.Add(new LocalProfile(SampleProfiles.Classic()));
                    seed.Save(library);
                }
                using (var window = new TouchWeaveWindow(library, PrepareMask)) {
                    Application.AddMessageFilter(window);
                    Application.Run(window);
                }
            } catch (Exception e) { MessageBox.Show(e.Message, "TouchWeave 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error); }
        }
    }

    static Stream Resource(string name) {
        Stream stream = typeof(Portable).Assembly.GetManifestResourceStream(name);
        if (stream == null) throw new InvalidDataException("缺少内置资源 " + name);
        return stream;
    }

    static Dictionary<string, string> Manifest() {
        var files = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        using (var reader = new StreamReader(Resource("files.sha256"))) {
            string line;
            while ((line = reader.ReadLine()) != null) {
                string name = line.Substring(66);
                if (name.Split('/').Any(part => part.Length == 0 || part == "." || part == ".." || part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0))
                    throw new InvalidDataException("内置文件名无效");
                files.Add(name, line.Substring(0, 64));
            }
        }
        return files;
    }

    static bool ValidCache(string root, Dictionary<string, string> files) {
        if (!Directory.Exists(root)) return false;
        var dirs = new Stack<string>(); dirs.Push(root);
        int count = 0;
        using (var hash = SHA256.Create()) {
            while (dirs.Count != 0) {
                var dir = dirs.Pop();
                if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0) return false;
                foreach (var child in Directory.GetDirectories(dir)) dirs.Push(child);
                foreach (var path in Directory.GetFiles(dir)) {
                    string expected;
                    if (!files.TryGetValue(path.Substring(root.Length + 1).Replace('\\', '/'), out expected) ||
                        (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return false;
                    using (var input = File.OpenRead(path))
                        if (BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "") != expected) return false;
                    count++;
                }
            }
        }
        return count == files.Count;
    }

    internal static string PrepareFiles(string home) {
        string root = Path.Combine(home, MaskVersion);
        var files = Manifest();
        if (ValidCache(root, files)) return root;
        string stage = root + ".tmp-" + Guid.NewGuid().ToString("N");
        Directory.CreateDirectory(stage);
        try {
            using (var zip = new ZipArchive(Resource("payload.zip"), ZipArchiveMode.Read)) {
                foreach (string name in files.Keys) {
                    var entry = zip.GetEntry(name);
                    if (entry == null) throw new InvalidDataException("缺少内置文件 " + name);
                    string path = Path.Combine(stage, name);
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                    using (var input = entry.Open()) input.CopyTo(output);
                }
            }
            if (!ValidCache(stage, files)) throw new InvalidDataException("内置组件校验失败，请重新复制完整 EXE。");
            // Keep unexpected files for inspection. The library lives outside this directory.
            if (Directory.Exists(root)) Directory.Move(root, root + ".old-" + Guid.NewGuid().ToString("N"));
            Directory.Move(stage, root);
            return root;
        } finally { if (Directory.Exists(stage)) Directory.Delete(stage, true); }
    }

    static bool Listening(int port) {
        return IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(ep =>
            ep.Port == port && (ep.Address.Equals(IPAddress.Loopback) || ep.Address.Equals(IPAddress.Any) || ep.Address.Equals(IPAddress.IPv6Any)));
    }

    static async Task CheckService(int port) {
        using (var mask = new Mask(port)) {
            var list = await mask.List();
            if (list == null || list.adb_devices == null || list.controlled_devices == null)
                throw new InvalidDataException("设备列表无效");
        }
    }

    static async Task PrepareMask(int port) {
        if (Listening(port)) {
            try { await CheckService(port); return; }
            catch (Exception ex) { throw new IOException("本机端口 " + port + " 未返回 Mask 设备列表，请检查端口和 ADB 路径。" + ex.Message); }
        }
        int webPort = 27799, controlPort = 27798;
        string config = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "com.akichase.scrcpy-mask", "config.json");
        string adb = null;
        if (File.Exists(config)) {
            var settings = (Dictionary<string, object>)JsonText.Parse(File.ReadAllText(config));
            object value;
            if (settings.TryGetValue("web_bind_addr", out value) && (string)value != "127.0.0.1")
                throw new IOException("请先将 Mask 的 Web 监听地址改为 127.0.0.1。");
            if (settings.TryGetValue("web_port", out value)) webPort = Convert.ToInt32(value);
            if (settings.TryGetValue("controller_port", out value)) controlPort = Convert.ToInt32(value);
            if (settings.TryGetValue("adb_path", out value)) adb = value as string;
        }
        if (webPort != port) throw new IOException("请将「本机端口」设为 " + webPort + " 后重试。");
        if (Listening(controlPort)) throw new IOException("Mask 控制端口 " + controlPort + " 已占用，请检查现有投屏服务。");
        string dir = await Task.Run(() => PrepareFiles(Home));
        string bundledAdb = Path.Combine(dir, @"assets\platform-tools\adb.exe");
        if (!String.IsNullOrEmpty(adb) && adb != "adb" && !File.Exists(adb))
            throw new IOException("原 Mask 的 ADB 路径已失效。请将 " + config + " 中的 adb_path 改为 adb 后重试。内置路径为 " + bundledAdb);
        if (Listening(port)) { await CheckService(port); return; }
        var start = new ProcessStartInfo(Path.Combine(dir, "scrcpy-mask.exe")) { UseShellExecute = false, WorkingDirectory = dir };
        using (var process = Process.Start(start)) {
            for (int i = 0; i < 75; i++) {
                await Task.Delay(200);
                if (process.HasExited) throw new IOException("内置 Mask 已退出，请检查显卡驱动和 Mask 日志。退出码 " + process.ExitCode);
                if (Listening(port) && Listening(controlPort)) { await CheckService(port); return; }
            }
        }
        throw new TimeoutException("等待 Mask 启动超时。请检查本机端口，稍后再点「刷新设备」。");
    }
}
