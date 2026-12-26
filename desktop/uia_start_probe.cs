// Windows-only UI Automation sampler for TouchWeave M0 one-file startup.
// Compile with .NET Framework csc.exe (C# 5 compatible). No phone/ADB calls.
// It launches only the given outer EXE, targets only the child process it
// created (via Toolhelp parent PID), and closes/kills only those PIDs.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;

[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
internal struct PROCESSENTRY32W {
    public uint dwSize;
    public uint cntUsage;
    public uint th32ProcessID;
    public IntPtr th32DefaultHeapID;
    public uint th32ModuleID;
    public uint cntThreads;
    public uint th32ParentProcessID;
    public int pcPriClassBase;
    public uint dwFlags;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
    public string szExeFile;
}

internal static class Program {
    const uint TH32CS_SNAPPROCESS = 0x2;
    const uint WM_NULL = 0x0000;
    const uint WM_CLOSE = 0x0010;
    const uint SMTO_BLOCK = 0x0001;
    const uint SMTO_ABORTIFHUNG = 0x0002;
    const string HelperSchema = "touchweave.startup.helper.v1";

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr CreateToolhelp32Snapshot(uint dwFlags, uint th32ProcessID);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool Process32FirstW(IntPtr hSnapshot, ref PROCESSENTRY32W lppe);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool Process32NextW(IntPtr hSnapshot, ref PROCESSENTRY32W lppe);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr hObject);
    [DllImport("user32.dll", SetLastError = true)]
    static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessageTimeoutW(
        IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam,
        uint fuFlags, uint uTimeout, out IntPtr lpdwResult);
    [DllImport("user32.dll")]
    static extern IntPtr GetDC(IntPtr hWnd);
    [DllImport("user32.dll")]
    static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);
    [DllImport("gdi32.dll")]
    static extern int GetDeviceCaps(IntPtr hdc, int nIndex);

    sealed class Options {
        public string Exe = "";
        public string CacheDir = "";
        public string Out = "";
        public int Samples = 20;
        public int MaxAttempts = 25;
        public int Warmup = 1;
        public int TimeoutMs = 10000;
        public int ResponseTimeoutMs = 300;
        public int ExitTimeoutMs = 5000;
        public int SettleMs = 150;
        public string PrimaryName = "\u6253\u5F00\u6F14\u793A";   // 打开演示
        public string SecondaryName = "\u4EC5\u79BB\u7EBF";     // 仅离线
    }

    sealed class AttemptResult {
        public bool Ok;
        public double Ms = Double.NaN;
        public double WindowFoundMs = Double.NaN;
        public double ControlsReadyMs = Double.NaN;
        public double ResponseCheckMs = Double.NaN;
        public bool CleanupForced;
        public string Error = "";
    }

    sealed class State {
        public bool Interactive;
        public double DisplayHz = 0;
        public int ScreenWidth = 0;
        public int ScreenHeight = 0;
        public string Os = "";
        public int Preexisting = 0;
        public List<KeyValuePair<int, AttemptResult>> Warmup =
            new List<KeyValuePair<int, AttemptResult>>();
        public List<KeyValuePair<int, AttemptResult>> Samples =
            new List<KeyValuePair<int, AttemptResult>>();
        public string Aborted = "";
    }

    static int Main(string[] args) {
        Options opt;
        string parseError;
        if (!ParseOptions(args, out opt, out parseError)) {
            if (parseError == "HELP") {
                PrintUsage();
                return 0;
            }
            Console.Error.WriteLine("argument error: " + parseError);
            return 2;
        }
        State state = new State();
        state.Interactive = Environment.UserInteractive;
        int w, h, hz;
        DetectDisplay(out w, out h, out hz);
        state.ScreenWidth = w;
        state.ScreenHeight = h;
        state.DisplayHz = hz > 0 ? hz : 0;
        state.Os = "Windows " + Environment.OSVersion.Version.ToString()
            + (Environment.Is64BitOperatingSystem ? " x64" : " x86");
        List<int> initialPids;
        state.Preexisting = SnapshotExisting(opt, out initialPids);
        if (!state.Interactive) {
            state.Aborted = "non-interactive desktop session";
            WriteState(opt.Out, state);
            Console.Error.WriteLine(state.Aborted);
            return 2;
        }
        try {
            if (!File.Exists(opt.Exe)) {
                state.Aborted = "target executable not found";
                WriteState(opt.Out, state);
                Console.Error.WriteLine(state.Aborted);
                return 2;
            }
            int warmupDone = 0;
            for (int i = 1; i <= opt.Warmup; i++) {
                AttemptResult res = RunAttempt(opt, initialPids);
                state.Warmup.Add(new KeyValuePair<int, AttemptResult>(i, res));
                WriteState(opt.Out, state);
                if (!res.Ok) {
                    state.Aborted = "warmup failed: " + Clean(res.Error);
                    WriteState(opt.Out, state);
                    break;
                }
                warmupDone++;
                if (opt.SettleMs > 0) Thread.Sleep(opt.SettleMs);
            }
            int valid = 0;
            int attempts = 0;
            if (warmupDone == opt.Warmup) {
                while (attempts < opt.MaxAttempts && valid < opt.Samples) {
                    attempts++;
                    AttemptResult res = RunAttempt(opt, initialPids);
                    state.Samples.Add(new KeyValuePair<int, AttemptResult>(attempts, res));
                    WriteState(opt.Out, state);
                    if (res.Ok) valid++;
                    if (opt.SettleMs > 0) Thread.Sleep(opt.SettleMs);
                }
            }
            WriteState(opt.Out, state);
            bool clean = state.Aborted.Length == 0 && valid >= opt.Samples;
            for (int i = 0; i < state.Warmup.Count; i++) {
                if (!state.Warmup[i].Value.Ok) clean = false;
            }
            for (int i = 0; i < state.Samples.Count; i++) {
                if (!state.Samples[i].Value.Ok) clean = false;
            }
            return clean ? 0 : 1;
        } catch (Exception ex) {
            state.Aborted = "helper error: " + ex.GetType().Name;
            try { WriteState(opt.Out, state); } catch { }
            Console.Error.WriteLine(state.Aborted);
            return 2;
        }
    }

    static string Clean(string text) {
        if (String.IsNullOrEmpty(text)) return "unknown failure";
        return text.Replace("\r", " ").Replace("\n", " ").Trim();
    }

    static void PrintUsage() {
        Console.WriteLine("TouchWeave UIA startup probe (Windows only, no phone access)");
        Console.WriteLine("  --exe PATH                 outer one-file EXE to launch");
        Console.WriteLine("  --cache-dir PATH           expected extracted package directory");
        Console.WriteLine("  --out PATH                 helper JSON output path");
        Console.WriteLine("  --samples N                valid warm samples required (default 20)");
        Console.WriteLine("  --max-attempts N           maximum measured attempts (default 25)");
        Console.WriteLine("  --warmup N                 untimed warm-up launches (default 1)");
        Console.WriteLine("  --timeout-ms N             per-attempt readiness timeout (default 10000)");
        Console.WriteLine("  --response-timeout-ms N    non-blocking response budget (default 300)");
        Console.WriteLine("  --exit-timeout-ms N        graceful close wait (default 5000)");
        Console.WriteLine("  --settle-ms N              delay between attempts (default 150)");
        Console.WriteLine("  --primary-name NAME        primary home control label");
        Console.WriteLine("  --secondary-name NAME      secondary home control label");
    }

    static bool ParseOptions(string[] args, out Options opt, out string error) {
        opt = new Options();
        error = "";
        if (args.Length == 1 && (args[0] == "--help" || args[0] == "-h")) {
            error = "HELP";
            return false;
        }
        for (int i = 0; i < args.Length; i++) {
            string key = args[i];
            if (!key.StartsWith("--") || i + 1 >= args.Length) {
                error = "missing value for " + key;
                return false;
            }
            string val = args[++i];
            int number;
            switch (key) {
                case "--exe": opt.Exe = val; break;
                case "--cache-dir": opt.CacheDir = val; break;
                case "--out": opt.Out = val; break;
                case "--samples":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 1) {
                        error = "--samples must be a positive integer"; return false;
                    }
                    opt.Samples = number; break;
                case "--max-attempts":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 1) {
                        error = "--max-attempts must be a positive integer"; return false;
                    }
                    opt.MaxAttempts = number; break;
                case "--warmup":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 0) {
                        error = "--warmup must be non-negative"; return false;
                    }
                    opt.Warmup = number; break;
                case "--timeout-ms":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 1) {
                        error = "--timeout-ms must be positive"; return false;
                    }
                    opt.TimeoutMs = number; break;
                case "--response-timeout-ms":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 1) {
                        error = "--response-timeout-ms must be positive"; return false;
                    }
                    opt.ResponseTimeoutMs = number; break;
                case "--exit-timeout-ms":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 1) {
                        error = "--exit-timeout-ms must be positive"; return false;
                    }
                    opt.ExitTimeoutMs = number; break;
                case "--settle-ms":
                    if (!Int32.TryParse(val, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) || number < 0) {
                        error = "--settle-ms must be non-negative"; return false;
                    }
                    opt.SettleMs = number; break;
                case "--primary-name": opt.PrimaryName = val; break;
                case "--secondary-name": opt.SecondaryName = val; break;
                default: error = "unknown argument " + key; return false;
            }
        }
        if (opt.Exe.Length == 0 || opt.Out.Length == 0 || opt.CacheDir.Length == 0) {
            error = "--exe, --cache-dir and --out are required";
            return false;
        }
        if (opt.MaxAttempts < opt.Samples) {
            error = "--max-attempts must be at least --samples";
            return false;
        }
        return true;
    }

    static void DetectDisplay(out int width, out int height, out int hz) {
        width = 0; height = 0; hz = 0;
        try {
            IntPtr dc = GetDC(IntPtr.Zero);
            if (dc != IntPtr.Zero) {
                try {
                    width = GetDeviceCaps(dc, 8);   // HORZRES
                    height = GetDeviceCaps(dc, 10); // VERTRES
                    hz = GetDeviceCaps(dc, 116);    // VREFRESH
                } finally {
                    ReleaseDC(IntPtr.Zero, dc);
                }
            }
        } catch { }
        if (hz > 1000) hz = 0;
    }

    static List<KeyValuePair<int, string>> ProcessTable() {
        List<KeyValuePair<int, string>> rows =
            new List<KeyValuePair<int, string>>();
        IntPtr snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if (snap == new IntPtr(-1)) return rows;
        try {
            PROCESSENTRY32W entry = new PROCESSENTRY32W();
            entry.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
            if (Process32FirstW(snap, ref entry)) {
                do {
                    rows.Add(new KeyValuePair<int, string>(
                        (int)entry.th32ProcessID, entry.szExeFile ?? ""));
                } while (Process32NextW(snap, ref entry));
            }
        } finally {
            CloseHandle(snap);
        }
        return rows;
    }

    static List<int> DirectChildren(int parentPid) {
        List<int> pids = new List<int>();
        List<KeyValuePair<int, int>> pairs = DirectChildPairs(parentPid);
        foreach (KeyValuePair<int, int> pair in pairs) pids.Add(pair.Key);
        return pids;
    }

    static List<KeyValuePair<int, int>> DirectChildPairs(int parentPid) {
        // Returns pid -> parent; uses a separate scan because ProcessTable only
        // carries pid/name, so read parent via Toolhelp directly here.
        List<KeyValuePair<int, int>> found = new List<KeyValuePair<int, int>>();
        IntPtr snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if (snap == new IntPtr(-1)) return found;
        try {
            PROCESSENTRY32W entry = new PROCESSENTRY32W();
            entry.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
            if (Process32FirstW(snap, ref entry)) {
                do {
                    if ((int)entry.th32ParentProcessID == parentPid) {
                        found.Add(new KeyValuePair<int, int>(
                            (int)entry.th32ProcessID, parentPid));
                    }
                } while (Process32NextW(snap, ref entry));
            }
        } finally {
            CloseHandle(snap);
        }
        return found;
    }

    static int SnapshotExisting(Options opt, out List<int> pids) {
        pids = new List<int>();
        int count = 0;
        string outer = Path.GetFileNameWithoutExtension(opt.Exe);
        string[] names = new string[] { outer, "touchweave-m0" };
        int self = Process.GetCurrentProcess().Id;
        for (int i = 0; i < names.Length; i++) {
            Process[] list;
            try { list = Process.GetProcessesByName(names[i]); }
            catch { continue; }
            foreach (Process p in list) {
                try {
                    if (p.Id != self) {
                        pids.Add(p.Id);
                        count++;
                    }
                } catch { }
                try { p.Dispose(); } catch { }
            }
        }
        return count;
    }

    static bool TryGetProcess(int pid, out Process process) {
        process = null;
        try {
            process = Process.GetProcessById(pid);
            return true;
        } catch {
            return false;
        }
    }

    static int FindTouchWeaveChild(int launcherPid, List<int> initialPids) {
        IntPtr snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if (snap == new IntPtr(-1)) return 0;
        try {
            PROCESSENTRY32W entry = new PROCESSENTRY32W();
            entry.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
            if (Process32FirstW(snap, ref entry)) {
                do {
                    int pid = (int)entry.th32ProcessID;
                    if ((int)entry.th32ParentProcessID != launcherPid) continue;
                    if (initialPids.Contains(pid)) continue;
                    string name = entry.szExeFile ?? "";
                    if (String.Equals(name, "touchweave-m0.exe",
                            StringComparison.OrdinalIgnoreCase)) {
                        return pid;
                    }
                } while (Process32NextW(snap, ref entry));
            }
        } finally {
            CloseHandle(snap);
        }
        return 0;
    }

    static AutomationElement FindOwnedWindow(int childPid, Process child, out IntPtr hwnd) {
        hwnd = IntPtr.Zero;
        if (child != null) {
            try {
                child.Refresh();
                hwnd = child.MainWindowHandle;
            } catch { hwnd = IntPtr.Zero; }
            if (hwnd != IntPtr.Zero) {
                try {
                    AutomationElement fromHandle = AutomationElement.FromHandle(hwnd);
                    if (fromHandle != null) return fromHandle;
                } catch { }
            }
        }
        try {
            Condition cond = new AndCondition(
                new PropertyCondition(AutomationElement.ProcessIdProperty, childPid),
                new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Window));
            AutomationElement win = AutomationElement.RootElement.FindFirst(
                TreeScope.Children, cond);
            if (win != null) {
                try {
                    hwnd = new IntPtr(win.Current.NativeWindowHandle);
                } catch { hwnd = IntPtr.Zero; }
                if (hwnd == IntPtr.Zero && child != null) {
                    try { child.Refresh(); hwnd = child.MainWindowHandle; } catch { }
                }
                return win;
            }
        } catch { }
        return null;
    }

    static AutomationElement FindControl(
            AutomationElement window, ControlType type, string name,
            bool needsInvoke, out string observed) {
        observed = "";
        List<string> names = new List<string>();
        int total = -1;
        try {
            Condition cond = new PropertyCondition(
                AutomationElement.ControlTypeProperty, type);
            AutomationElementCollection all = window.FindAll(TreeScope.Descendants, cond);
            total = all == null ? -1 : all.Count;
            if (all != null) {
                foreach (AutomationElement el in all) {
                    string label = "";
                    try { label = el.Current.Name ?? ""; } catch { }
                    if (label.Length > 0 && names.Count < 8 && !names.Contains(label)) {
                        names.Add(label);
                    }
                    if (label != name) continue;
                    try {
                        if (!el.Current.IsEnabled) continue;
                        if (el.Current.IsOffscreen) continue;
                        System.Windows.Rect rect = el.Current.BoundingRectangle;
                        if (rect.IsEmpty || rect.Width <= 0 || rect.Height <= 0) continue;
                        if (needsInvoke) {
                            object pattern;
                            if (!el.TryGetCurrentPattern(InvokePattern.Pattern, out pattern)) {
                                continue;
                            }
                        }
                        return el;
                    } catch { }
                }
            }
        } catch (Exception ex) {
            observed = "count=" + total + " " + ex.GetType().Name;
            return null;
        }
        observed = "count=" + total + " names=[" + String.Join(",", names.ToArray()) + "]";
        return null;
    }

    static AttemptResult RunAttempt(Options opt, List<int> initialPids) {
        AttemptResult res = new AttemptResult();
        Stopwatch sw = Stopwatch.StartNew();
        Process launcher = null;
        int launcherPid = 0;
        int childPid = 0;
        long childStartTicks = 0;
        IntPtr windowHandle = IntPtr.Zero;
        AutomationElement window = null;
        AutomationElement primary = null;
        AutomationElement secondary = null;
        string primaryObserved = "";
        string secondaryObserved = "";
        string stage = "start";
        string error = "";
        bool windowFound = false;
        try {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = opt.Exe;
            psi.WorkingDirectory = Path.GetDirectoryName(opt.Exe);
            psi.UseShellExecute = false;
            sw = Stopwatch.StartNew();
            launcher = Process.Start(psi);
            if (launcher == null) {
                stage = "start";
                res.Error = "process start returned no process";
                return res;
            }
            launcherPid = launcher.Id;
            stage = "child";
            double deadline = opt.TimeoutMs;
            while (sw.Elapsed.TotalMilliseconds < deadline) {
                if (childPid == 0) childPid = FindTouchWeaveChild(launcherPid, initialPids);
                if (childPid != 0) {
                    Process child;
                    if (TryGetProcess(childPid, out child)) {
                        try {
                            if (childStartTicks == 0) {
                                childStartTicks = child.StartTime.ToUniversalTime().Ticks;
                            }
                        } catch { }
                        bool childExited = false;
                        try { childExited = child.HasExited; } catch { }
                        if (childExited) {
                            error = "child window process exited early";
                            stage = "window";
                            try { child.Dispose(); } catch { }
                            break;
                        }
                        // winit replaces its initial top-level window handle while
                        // preparing the GPU surface, so always track the current
                        // MainWindowHandle instead of caching the first handle.
                        IntPtr currentHandle = IntPtr.Zero;
                        try {
                            child.Refresh();
                            currentHandle = child.MainWindowHandle;
                        } catch { }
                        if (currentHandle != IntPtr.Zero && currentHandle != windowHandle) {
                            try {
                                AutomationElement fresh = AutomationElement.FromHandle(currentHandle);
                                if (fresh != null) {
                                    window = fresh;
                                    windowHandle = currentHandle;
                                    windowFound = true;
                                    if (Double.IsNaN(res.WindowFoundMs)) {
                                        res.WindowFoundMs = sw.Elapsed.TotalMilliseconds;
                                    }
                                    primary = null;
                                    secondary = null;
                                    primaryObserved = "";
                                    secondaryObserved = "";
                                }
                            } catch { }
                        }
                        try { child.Dispose(); } catch { }
                    }
                }
                if (window != null) {
                    if (primary == null) {
                        primary = FindControl(window, ControlType.Button,
                            opt.PrimaryName, true, out primaryObserved);
                    }
                    if (secondary == null) {
                        secondary = FindControl(window, ControlType.CheckBox,
                            opt.SecondaryName, false, out secondaryObserved);
                    }
                    if (primary != null && secondary != null) {
                        res.ControlsReadyMs = sw.Elapsed.TotalMilliseconds;
                        Stopwatch rs = Stopwatch.StartNew();
                        IntPtr ignored;
                        bool msgOk = windowHandle != IntPtr.Zero && SendMessageTimeoutW(
                            windowHandle, WM_NULL, IntPtr.Zero, IntPtr.Zero,
                            SMTO_BLOCK | SMTO_ABORTIFHUNG,
                            (uint)opt.ResponseTimeoutMs, out ignored) != IntPtr.Zero;
                        bool uiaOk = false;
                        try {
                            System.Windows.Rect r1 = primary.Current.BoundingRectangle;
                            bool e1 = primary.Current.IsEnabled;
                            bool e2 = secondary.Current.IsEnabled;
                            System.Windows.Rect r2 = secondary.Current.BoundingRectangle;
                            uiaOk = e1 && e2 && !r1.IsEmpty && !r2.IsEmpty;
                        } catch { uiaOk = false; }
                        double respMs = rs.Elapsed.TotalMilliseconds;
                        res.ResponseCheckMs = respMs;
                        if (msgOk && uiaOk && respMs <= opt.ResponseTimeoutMs) {
                            res.Ok = true;
                            res.Ms = sw.Elapsed.TotalMilliseconds;
                            stage = "done";
                            break;
                        }
                        error = String.Format(CultureInfo.InvariantCulture,
                            "non-blocking response check failed (message={0}, uia={1}, {2:0.0} ms > {3} ms)",
                            msgOk, uiaOk, respMs, opt.ResponseTimeoutMs);
                        stage = "response";
                    } else {
                        stage = "controls";
                    }
                }
                if (launcher != null) {
                    try {
                        if (launcher.HasExited) {
                            error = "launcher exited before home controls were ready (exit "
                                + launcher.ExitCode.ToString(CultureInfo.InvariantCulture) + ")";
                            stage = "launcher";
                            break;
                        }
                    } catch { }
                }
                Thread.Sleep(8);
            }
            if (!res.Ok && error.Length == 0) {
                if (stage == "controls" || stage == "response") {
                    string winInfo = "";
                    try {
                        if (window != null) {
                            int allCount = -1;
                            try {
                                AutomationElementCollection every = window.FindAll(
                                    TreeScope.Descendants, Condition.TrueCondition);
                                allCount = every == null ? -1 : every.Count;
                            } catch { }
                            winInfo = String.Format(CultureInfo.InvariantCulture,
                                ", window_name=[{0}], window_pid={1}, child_pid={2}, hwnd={3}, native={4}, descendants={5}",
                                Trim(window.Current.Name), window.Current.ProcessId,
                                childPid, windowHandle.ToInt64(),
                                window.Current.NativeWindowHandle, allCount);
                        }
                    } catch { winInfo = ", window_info=unavailable"; }
                    error = String.Format(CultureInfo.InvariantCulture,
                        "timeout waiting for UIA home controls (window={0}, primary={1}, secondary={2}, buttons=[{3}], checkboxes=[{4}]{5})",
                        windowFound ? "yes" : "no",
                        primary != null ? "yes" : "no",
                        secondary != null ? "yes" : "no",
                        Trim(primaryObserved), Trim(secondaryObserved), winInfo);
                } else {
                    error = "timeout waiting for launched window (" + stage + ")";
                }
            }
            if (!res.Ok) res.Error = Clean(error);
            return res;
        } catch (Exception ex) {
            res.Ok = false;
            res.Error = Clean(stage + " failure: " + ex.GetType().Name
                + (ex.InnerException != null ? "/" + ex.InnerException.GetType().Name : ""));
            return res;
        } finally {
            Cleanup(ref res, ref launcher, launcherPid, ref childPid,
                childStartTicks, windowHandle, initialPids, opt);
        }
    }

    static string Trim(string text) {
        if (text == null) return "";
        if (text.Length <= 160) return text;
        return text.Substring(0, 157) + "...";
    }

    static bool MatchesStart(Process process, long startTicks) {
        if (startTicks == 0) return true;
        try {
            long actual = process.StartTime.ToUniversalTime().Ticks;
            return Math.Abs(actual - startTicks) <= TimeSpan.TicksPerSecond * 2;
        } catch {
            return false;
        }
    }

    static bool LauncherAlive(Process launcher) {
        if (launcher == null) return false;
        try { return !launcher.HasExited; }
        catch { return false; }
    }

    static Process OwnedChild(int childPid, long childStartTicks, List<int> initialPids) {
        if (childPid == 0 || initialPids.Contains(childPid)) return null;
        Process child;
        if (!TryGetProcess(childPid, out child)) return null;
        if (!MatchesStart(child, childStartTicks)) {
            try { child.Dispose(); } catch { }
            return null;
        }
        return child;
    }

    static void Cleanup(
            ref AttemptResult res, ref Process launcher, int launcherPid,
            ref int childPid, long childStartTicks, IntPtr windowHandle,
            List<int> initialPids, Options opt) {
        // Close only this attempt's window.
        if (windowHandle != IntPtr.Zero) {
            try { PostMessage(windowHandle, WM_CLOSE, IntPtr.Zero, IntPtr.Zero); }
            catch { }
        }
        // Find a direct child only while our launcher process is still alive,
        // so its PID cannot have been reused by an unrelated process.
        if (childPid == 0 && launcherPid != 0 && LauncherAlive(launcher)) {
            List<int> children = DirectChildren(launcherPid);
            foreach (int pid in children) {
                if (!initialPids.Contains(pid)) { childPid = pid; break; }
            }
        }
        bool exited = false;
        Stopwatch close = Stopwatch.StartNew();
        if (launcher != null) {
            try { exited = launcher.WaitForExit(opt.ExitTimeoutMs); }
            catch { exited = false; }
        } else {
            exited = true;
        }
        if (exited && childPid != 0) {
            int remaining = opt.ExitTimeoutMs - (int)close.ElapsedMilliseconds;
            if (remaining < 0) remaining = 0;
            Process child = OwnedChild(childPid, childStartTicks, initialPids);
            if (child != null) {
                try {
                    if (!child.HasExited) child.WaitForExit(remaining);
                } catch { }
                try { child.Dispose(); } catch { }
            }
        }
        // Forced cleanup is restricted to our launcher, its direct children and
        // the discovered child PID. Never touch pre-existing PIDs.
        bool launcherAlive = LauncherAlive(launcher);
        Process childProc = OwnedChild(childPid, childStartTicks, initialPids);
        bool childAlive = false;
        if (childProc != null) {
            try { childAlive = !childProc.HasExited; } catch { childAlive = false; }
        }
        if (launcherAlive || childAlive) {
            res.CleanupForced = true;
            if (childProc != null) {
                try { if (!childProc.HasExited) childProc.Kill(); } catch { }
            }
            if (launcherAlive) {
                List<int> children = DirectChildren(launcherPid);
                foreach (int pid in children) {
                    if (initialPids.Contains(pid)) continue;
                    Process p;
                    if (TryGetProcess(pid, out p)) {
                        try { if (!p.HasExited) p.Kill(); } catch { }
                        try { p.Dispose(); } catch { }
                    }
                }
                try { if (!launcher.HasExited) launcher.Kill(); } catch { }
            }
            Stopwatch killWait = Stopwatch.StartNew();
            while (killWait.ElapsedMilliseconds < 3000) {
                bool alive = false;
                try { if (launcher != null && !launcher.HasExited) alive = true; }
                catch { }
                if (childProc != null) {
                    try { if (!childProc.HasExited) alive = true; } catch { }
                }
                if (!alive) break;
                Thread.Sleep(20);
            }
        }
        if (childProc != null) { try { childProc.Dispose(); } catch { } }
        if (launcher != null) { try { launcher.Dispose(); } catch { } }
    }

    static void WriteState(string outPath, State state) {
        if (String.IsNullOrEmpty(outPath)) return;
        string directory = Path.GetDirectoryName(outPath);
        if (!String.IsNullOrEmpty(directory) && !Directory.Exists(directory)) {
            Directory.CreateDirectory(directory);
        }
        StringBuilder sb = new StringBuilder();
        sb.Append("{\n");
        sb.Append("  \"schema\": ").Append(Quote(HelperSchema)).Append(",\n");
        sb.Append("  \"interactive\": ").Append(state.Interactive ? "true" : "false").Append(",\n");
        sb.Append("  \"display_hz\": ").Append(Num(state.DisplayHz)).Append(",\n");
        sb.Append("  \"screen\": [")
          .Append(state.ScreenWidth.ToString(CultureInfo.InvariantCulture)).Append(", ")
          .Append(state.ScreenHeight.ToString(CultureInfo.InvariantCulture)).Append("],\n");
        sb.Append("  \"os\": ").Append(Quote(state.Os)).Append(",\n");
        sb.Append("  \"preexisting_instances\": ")
          .Append(state.Preexisting.ToString(CultureInfo.InvariantCulture)).Append(",\n");
        sb.Append("  \"warmup\": [");
        for (int i = 0; i < state.Warmup.Count; i++) {
            if (i > 0) sb.Append(",");
            sb.Append("\n    ");
            AppendAttempt(sb, state.Warmup[i].Key, state.Warmup[i].Key, state.Warmup[i].Value);
        }
        if (state.Warmup.Count > 0) sb.Append("\n  ");
        sb.Append("],\n");
        sb.Append("  \"samples\": [");
        int valid = 0, failures = 0;
        for (int i = 0; i < state.Samples.Count; i++) {
            if (i > 0) sb.Append(",");
            sb.Append("\n    ");
            AttemptResult r = state.Samples[i].Value;
            if (r.Ok) valid++; else failures++;
            AppendAttempt(sb, state.Samples[i].Key, state.Samples[i].Key, r);
        }
        if (state.Samples.Count > 0) sb.Append("\n  ");
        sb.Append("],\n");
        sb.Append("  \"counts\": {\"valid\": ")
          .Append(valid.ToString(CultureInfo.InvariantCulture))
          .Append(", \"failures\": ").Append(failures.ToString(CultureInfo.InvariantCulture))
          .Append(", \"attempts\": ").Append(state.Samples.Count.ToString(CultureInfo.InvariantCulture))
          .Append("},\n");
        sb.Append("  \"aborted\": ").Append(Quote(state.Aborted ?? "")).Append("\n");
        sb.Append("}\n");
        string temp = outPath + ".tmp";
        File.WriteAllText(temp, sb.ToString(), new UTF8Encoding(false));
        if (File.Exists(outPath)) File.Delete(outPath);
        File.Move(temp, outPath);
    }

    static void AppendAttempt(StringBuilder sb, int index, int attempt, AttemptResult r) {
        sb.Append("{\"index\": ").Append(index.ToString(CultureInfo.InvariantCulture));
        sb.Append(", \"attempt\": ").Append(attempt.ToString(CultureInfo.InvariantCulture));
        sb.Append(", \"ok\": ").Append(r.Ok ? "true" : "false");
        sb.Append(", \"ms\": ").Append(Num(r.Ms));
        if (!Double.IsNaN(r.WindowFoundMs)) {
            sb.Append(", \"window_found_ms\": ").Append(Num(r.WindowFoundMs));
        }
        if (!Double.IsNaN(r.ControlsReadyMs)) {
            sb.Append(", \"controls_ready_ms\": ").Append(Num(r.ControlsReadyMs));
        }
        if (!Double.IsNaN(r.ResponseCheckMs)) {
            sb.Append(", \"response_check_ms\": ").Append(Num(r.ResponseCheckMs));
        }
        if (r.CleanupForced) sb.Append(", \"cleanup_forced\": true");
        if (!r.Ok) sb.Append(", \"error\": ").Append(Quote(Clean(r.Error)));
        sb.Append("}");
    }

    static string Num(double value) {
        if (Double.IsNaN(value) || Double.IsInfinity(value)) return "null";
        return Math.Round(value, 2).ToString("0.##", CultureInfo.InvariantCulture);
    }

    static string Quote(string value) {
        if (value == null) return "null";
        StringBuilder sb = new StringBuilder();
        sb.Append('"');
        for (int i = 0; i < value.Length; i++) {
            char c = value[i];
            switch (c) {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
                case '\b': sb.Append("\\b"); break;
                case '\f': sb.Append("\\f"); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': sb.Append("\\r"); break;
                case '\t': sb.Append("\\t"); break;
                default:
                    if (c < 32) {
                        sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                    } else {
                        sb.Append(c);
                    }
                    break;
            }
        }
        sb.Append('"');
        return sb.ToString();
    }
}
