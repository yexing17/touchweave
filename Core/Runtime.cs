using System;
using System.Collections.Generic;
using System.Linq;

public class TouchOutput {
    public string Action, InstanceId, Port, Input;
    public int PointerId, X, Y, W, H;
    public override string ToString() {
        return "触点 " + PointerId + " " + Action + " @(" + X + "," + Y + ")  [" + InstanceId + "." + Port + "]";
    }
}

public class OutputCapabilities {
    public int MaxPointers = 10;
    public string[] Orientations = new[] { "landscape" };
    public OutputCapabilities Clone() { return new OutputCapabilities { MaxPointers = MaxPointers, Orientations = (string[])Orientations.Clone() }; }
}

public class RuntimeBuildResult {
    public RuntimeSession Session;
    public ValidationResult Validation;
    public List<string> Errors = new List<string>();
    public List<string> Warnings = new List<string>();
    public bool Success { get { return Session != null && Errors.Count == 0; } }
    public string ErrorText { get { return string.Join("；", Errors.ToArray()); } }
}

public class InputBinding {
    public int ModuleIndex;
    public string Port, Input;
}

public class RuntimeModule {
    public ModuleInstance Def;
    public string Mode;
    public int? Pointer;
    public int Current = -1;
    public bool[] DirectionHeld = new bool[2];
    public bool ModifierHeld;
    public Dictionary<string, int[]> Targets = new Dictionary<string, int[]>(StringComparer.Ordinal);
}

class PointerPool {
    readonly bool[] used;
    public PointerPool(int capacity) { if (capacity < 1) throw new ArgumentException("触点池容量无效"); used = new bool[capacity]; }
    public int Capacity { get { return used.Length; } }
    public int InUse { get { int n = 0; foreach (bool b in used) if (b) n++; return n; } }
    public int Allocate() {
        for (int i = 0; i < used.Length; i++) if (!used[i]) { used[i] = true; return i + 1; }
        throw new InvalidOperationException("没有空闲触点");
    }
    public void Free(int id) { if (id >= 1 && id <= used.Length) used[id - 1] = false; }
}

public class RuntimeSession {
    readonly RuntimeModule[] modules;
    readonly Dictionary<string, InputBinding> byInput = new Dictionary<string, InputBinding>(StringComparer.Ordinal);
    readonly PointerPool pool;
    readonly HashSet<string> heldInputs = new HashSet<string>(StringComparer.Ordinal);
    readonly Action<TouchOutput> emit;
    readonly int W, H;
    public bool IsActive { get; private set; }
    public int InUsePointers { get { return pool.InUse; } }

    internal RuntimeSession(RuntimeModule[] modules, Dictionary<string, InputBinding> byInput, int capacity, int w, int h, Action<TouchOutput> emit) {
        this.modules = modules; this.byInput = byInput; pool = new PointerPool(capacity); W = w; H = h; this.emit = emit; IsActive = true;
    }
    public IList<string> HeldInputs { get { return heldInputs.OrderBy(x => x, StringComparer.Ordinal).ToList(); } }
    public bool Owns(string input) {
        string canonical; return InputCode.TryNormalize(input, out canonical) && heldInputs.Contains(canonical);
    }
    void Send(string action, RuntimeModule m, string port, string input, int pointer, int[] p) {
        var o = new TouchOutput { Action = action, InstanceId = m.Def.Id, Port = port, Input = input, PointerId = pointer, X = p[0], Y = p[1], W = W, H = H };
        if (emit != null) emit(o);
    }
    public bool Feed(string input, bool down) {
        if (!IsActive) return false;
        string canonical; if (!InputCode.TryNormalize(input, out canonical)) return false;
        InputBinding b; if (!byInput.TryGetValue(canonical, out b)) return false;
        if (down) { if (!heldInputs.Add(canonical)) return true; Dispatch(b, true, canonical); return true; }
        if (!heldInputs.Remove(canonical)) return false; Dispatch(b, false, canonical); return true;
    }
    void Dispatch(InputBinding b, bool down, string input) {
        RuntimeModule m = modules[b.ModuleIndex];
        if (m.Def.Type == ModuleTypes.Contact) {
            if (b.Port != "press") return;
            if (down) {
                if (m.Pointer.HasValue) return;
                m.Pointer = pool.Allocate(); Send("Down", m, "point", input, m.Pointer.Value, m.Targets["point"]);
            } else {
                if (!m.Pointer.HasValue) return;
                Send("Up", m, "point", input, m.Pointer.Value, m.Targets["point"]); pool.Free(m.Pointer.Value); m.Pointer = null;
            }
            return;
        }
        if (m.Def.Type == ModuleTypes.State) return;
        if (m.Def.Type != ModuleTypes.AxisPair) return;
        if (b.Port == "modifier") { m.ModifierHeld = down; return; }
        int dir = b.Port == "first" ? 0 : (b.Port == "second" ? 1 : -1); if (dir < 0) return;
        if (down) { m.DirectionHeld[dir] = true; SwitchAxis(m, dir, input); }
        else {
            m.DirectionHeld[dir] = false;
            if (m.Current == dir) SwitchAxis(m, m.DirectionHeld[1 - dir] ? 1 - dir : -1, input);
        }
    }
    string DirPort(int dir) { return dir == 0 ? "first" : "second"; }
    void SwitchAxis(RuntimeModule m, int next, string input) {
        int old = m.Current; if (old == next) return;
        bool slide = m.Mode == "slide" || (m.Mode == "modified" && m.ModifierHeld);
        if (old >= 0 && next >= 0) {
            if (slide) {
                if (!m.Pointer.HasValue) throw new InvalidOperationException("方向盘缺少活动触点");
                Send("Move", m, DirPort(next), input, m.Pointer.Value, m.Targets[DirPort(next)]);
            } else {
                if (m.Pointer.HasValue) {
                    Send("Up", m, DirPort(old), input, m.Pointer.Value, m.Targets[DirPort(old)]);
                    pool.Free(m.Pointer.Value); m.Pointer = null;
                }
                m.Pointer = pool.Allocate(); Send("Down", m, DirPort(next), input, m.Pointer.Value, m.Targets[DirPort(next)]);
            }
        } else if (old < 0 && next >= 0) {
            if (!m.Pointer.HasValue) m.Pointer = pool.Allocate();
            Send("Down", m, DirPort(next), input, m.Pointer.Value, m.Targets[DirPort(next)]);
        } else if (old >= 0 && next < 0) {
            if (m.Pointer.HasValue) { Send("Up", m, DirPort(old), input, m.Pointer.Value, m.Targets[DirPort(old)]); pool.Free(m.Pointer.Value); m.Pointer = null; }
        }
        m.Current = next;
    }
    // Ends the session. A second call is a no-op so no duplicate UP is emitted.
    public void ReleaseAll() {
        if (!IsActive) return;
        IsActive = false;
        foreach (var m in modules) {
            if (m.Def.Type == ModuleTypes.Contact && m.Pointer.HasValue) {
                Send("Up", m, "point", null, m.Pointer.Value, m.Targets["point"]); pool.Free(m.Pointer.Value); m.Pointer = null;
            } else if (m.Def.Type == ModuleTypes.AxisPair) {
                if (m.Pointer.HasValue && m.Current >= 0) {
                    Send("Up", m, DirPort(m.Current), null, m.Pointer.Value, m.Targets[DirPort(m.Current)]); pool.Free(m.Pointer.Value);
                }
                m.Pointer = null; m.Current = -1; m.DirectionHeld[0] = false; m.DirectionHeld[1] = false; m.ModifierHeld = false;
            }
        }
        heldInputs.Clear();
    }
}

public static class RuntimeFactory {
    public static OutputCapabilities DefaultCapabilities() { return new OutputCapabilities(); }
    public static DeviceContext PreviewDevice(FrameSpec frame) {
        string e; if (!FrameSpec.Valid(frame, out e)) throw new ArgumentException(e);
        const int longEdge = 2000; int w, h;
        if (frame.Orientation == "landscape") { w = longEdge; h = Math.Max(2, (int)Math.Round(longEdge / frame.Aspect)); }
        else { h = longEdge; w = Math.Max(2, (int)Math.Round(longEdge * frame.Aspect)); }
        if (w == h) throw new ArgumentException("预览比例不能得到方形画面");
        return DeviceContext.FromFull("__preview__", w, h);
    }
    public static RuntimeBuildResult Build(DesignProfile profile, Dictionary<string, int[]> points, int width, int height, OutputCapabilities caps, Action<TouchOutput> emit = null) {
        var result = new RuntimeBuildResult();
        if (caps == null) caps = DefaultCapabilities();
        ValidationResult vr = ProfileValidator.Validate(profile, caps.MaxPointers, caps.Orientations, true, false);
        result.Validation = vr;
        foreach (var issue in vr.Issues) { if (issue.IsWarning) result.Warnings.Add(issue.Message); else result.Errors.Add(issue.Message); }
        if (profile == null || profile.Modules == null) return result;
        var runtimeModules = new List<RuntimeModule>(); var indexById = new Dictionary<string, int>(StringComparer.Ordinal);
        foreach (var m in profile.Modules) {
            if (m == null || !m.Enabled) continue;
            string me; if (!ModuleTypes.ValidateInstance(m, out me)) continue;
            if (indexById.ContainsKey(m.Id)) continue;
            var rm = new RuntimeModule { Def = m.Clone(), Mode = ModuleTypes.Mode(m) };
            indexById.Add(m.Id, runtimeModules.Count); runtimeModules.Add(rm);
        }
        foreach (var rm in runtimeModules) {
            foreach (string port in ModuleTypes.Find(rm.Def.Type).TargetPorts) {
                string key = PortRef.Make(rm.Def.Id, port); int[] p;
                if (points == null || !points.TryGetValue(key, out p) || p == null || p.Length != 2 || p[0] < 0 || p[0] >= width || p[1] < 0 || p[1] >= height) {
                    result.Errors.Add("目标端口 " + key + " 缺少有效的本机位置"); continue;
                }
                rm.Targets[port] = new[] { p[0], p[1] };
            }
        }
        var byInput = new Dictionary<string, InputBinding>(StringComparer.Ordinal);
        foreach (var m in runtimeModules) {
            foreach (string port in ModuleTypes.RequiredInputs(m.Def)) {
                string key = PortRef.Make(m.Def.Id, port); string raw;
                if (!profile.Bindings.TryGetValue(key, out raw)) continue;
                string canonical; if (!InputCode.TryNormalize(raw, out canonical)) continue;
                if (byInput.ContainsKey(canonical)) { result.Errors.Add("输入冲突 " + canonical); continue; }
                byInput.Add(canonical, new InputBinding { ModuleIndex = indexById[m.Def.Id], Port = port, Input = canonical });
            }
        }
        if (result.Errors.Count > 0) return result;
        result.Session = new RuntimeSession(runtimeModules.ToArray(), byInput, caps.MaxPointers, width, height, emit);
        return result;
    }
    public static RuntimeBuildResult BuildOffline(DesignProfile profile, Action<TouchOutput> emit = null) {
        var result = new RuntimeBuildResult();
        string fe = null; if (profile == null || !FrameSpec.Valid(profile.Frame, out fe)) { result.Errors.Add(fe ?? "方案为空"); return result; }
        var caps = new OutputCapabilities { MaxPointers = 10, Orientations = new[] { "landscape", "portrait" } };
        ValidationResult vr = ProfileValidator.Validate(profile, caps.MaxPointers, caps.Orientations, true, true);
        result.Validation = vr;
        foreach (var issue in vr.Issues) { if (issue.IsWarning) result.Warnings.Add(issue.Message); else result.Errors.Add(issue.Message); }
        if (result.Errors.Count > 0) return result;
        DeviceContext d;
        try { d = PreviewDevice(profile.Frame); } catch (Exception ex) { result.Errors.Add(ex.Message); return result; }
        var points = new Dictionary<string, int[]>(StringComparer.Ordinal);
        foreach (var port in ProfileValidator.RequiredTargetPorts(profile, true)) {
            double[] uvp; if (!profile.Targets.TryGetValue(port, out uvp)) { result.Errors.Add("缺少目标 " + port); continue; }
            points[port] = CalibrationManager.MapPoint(uvp, d.Content);
        }
        if (result.Errors.Count > 0) return result;
        var built = Build(profile, points, d.Width, d.Height, caps, emit);
        return built;
    }
    public static RuntimeBuildResult BuildLive(LocalProfile local, DeviceContext device, OutputCapabilities caps, Action<TouchOutput> emit) {
        var result = new RuntimeBuildResult();
        if (caps == null) caps = DefaultCapabilities();
        DesignProfile ep = local.EffectiveProfile();
        ValidationResult vr = ProfileValidator.ForEnable(ep, caps.MaxPointers, caps.Orientations);
        result.Validation = vr;
        foreach (var issue in vr.Issues) { if (issue.IsWarning) AddUnique(result.Warnings, issue.Message); else AddUnique(result.Errors, issue.Message); }
        if (result.Errors.Count > 0) return result;
        CalibrationEvaluation ce = CalibrationManager.Evaluate(local, device);
        foreach (var e in ce.Errors) AddUnique(result.Errors, e);
        foreach (var te in ce.Targets) if (!te.Resolved) AddUnique(result.Errors, te.ToString());
        if (result.Errors.Count > 0) return result;
        var seen = new List<KeyValuePair<string, int[]>>();
        foreach (string port in ProfileValidator.RequiredTargetPorts(ep, true)) {
            int[] px; if (!ce.Points.TryGetValue(port, out px)) continue;
            foreach (var prior in seen) if (prior.Value[0] == px[0] && prior.Value[1] == px[1]) AddUnique(result.Warnings, "目标位置重合：" + prior.Key + " 与 " + port);
            seen.Add(new KeyValuePair<string, int[]>(port, px));
        }
        var built = Build(ep, ce.Points, device.Width, device.Height, caps, emit);
        if (!built.Success) return built;
        built.Validation = result.Validation;
        foreach (var w in result.Warnings) AddUnique(built.Warnings, w);
        return built;
    }
    static void AddUnique(List<string> list, string text) { if (!string.IsNullOrEmpty(text) && !list.Contains(text)) list.Add(text); }
}
