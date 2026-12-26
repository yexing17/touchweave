using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.RegularExpressions;
using System.Windows.Forms;

public static class TextRules {
    public static bool ValidId(string id) {
        return id != null && Regex.IsMatch(id, "^[a-z][a-z0-9_-]{0,63}$", RegexOptions.CultureInvariant);
    }
    public static bool ValidText(string text) {
        if (string.IsNullOrWhiteSpace(text) || text.Length > 100) return false;
        for (int i = 0; i < text.Length; i++) if (char.IsControl(text[i])) return false;
        return true;
    }
    public static bool ValidPoint(double[] p) {
        return p != null && p.Length == 2 && Finite(p[0]) && Finite(p[1]) && p[0] >= 0 && p[0] <= 1 && p[1] >= 0 && p[1] <= 1;
    }
    public static bool Finite(double d) { return !double.IsNaN(d) && !double.IsInfinity(d); }
    public static bool SamePoint(double[] a, double[] b) {
        if (a == null || b == null) return a == b;
        return a.Length == b.Length && a.Length == 2 && Math.Abs(a[0] - b[0]) <= 1e-12 && Math.Abs(a[1] - b[1]) <= 1e-12;
    }
}

public class InputCode {
    public static bool TryNormalize(string raw, out string canonical, out string error) {
        canonical = null; error = null;
        if (string.IsNullOrEmpty(raw)) { error = "输入为空"; return false; }
        int split = raw.IndexOf(':');
        if (split <= 0) { error = "输入格式应为 keyboard:键名 或 mouse:按钮"; return false; }
        string kind = raw.Substring(0, split); string name = raw.Substring(split + 1);
        if (kind == "keyboard") {
            Keys key;
            if (!Regex.IsMatch(name, "^[A-Za-z][A-Za-z0-9]*$", RegexOptions.CultureInvariant) || !Enum.TryParse<Keys>(name, true, out key) || !Enum.IsDefined(typeof(Keys), key) || (int)key < 8 || (int)key > 254) {
                error = "无法识别的键盘按键 '" + raw + "'"; return false;
            }
            string actual = Enum.GetName(typeof(Keys), key);
            if (!string.Equals(actual, name, StringComparison.OrdinalIgnoreCase)) { error = "未定义的键盘按键 '" + raw + "'"; return false; }
            if (key == Keys.Escape || key == Keys.F12 || key == Keys.LWin || key == Keys.RWin) {
                error = "保留键不可映射：" + actual; return false;
            }
            if (key == Keys.Menu || key == Keys.LMenu || key == Keys.RMenu) canonical = "keyboard:Menu";
            else canonical = "keyboard:" + actual;
            return true;
        }
        if (kind == "mouse") {
            string[] allowed = { "Left", "Right", "Middle", "X1", "X2" };
            foreach (string a in allowed) if (string.Equals(a, name, StringComparison.OrdinalIgnoreCase)) { canonical = "mouse:" + a; return true; }
            error = "无法识别的鼠标按钮 '" + raw + "'"; return false;
        }
        error = "未知输入类别 '" + kind + "'"; return false;
    }
    public static bool TryNormalize(string raw, out string canonical) { string error; return TryNormalize(raw, out canonical, out error); }
    public static bool IsMouse(string canonical) { return canonical != null && canonical.StartsWith("mouse:", StringComparison.Ordinal); }
    public static string Display(string canonical) { return canonical == "keyboard:Menu" ? "Alt" : canonical; }
    public static Keys ToKeys(string canonical) {
        if (canonical == null || !canonical.StartsWith("keyboard:", StringComparison.Ordinal)) return Keys.None;
        Keys k; Enum.TryParse<Keys>(canonical.Substring(9), true, out k); return k;
    }
}

public class ModuleTypeInfo {
    public string Type;
    public string[] InputPorts; // union for packages whose mode is unknown
    public string[] TargetPorts;
    public int MaxTouches;
}

public static class ModuleTypes {
    public const string Contact = "contact@1", State = "state@1", AxisPair = "axisPair@1";
    static readonly Dictionary<string, ModuleTypeInfo> All = Build();
    static Dictionary<string, ModuleTypeInfo> Build() {
        var d = new Dictionary<string, ModuleTypeInfo>(StringComparer.Ordinal);
        d.Add(Contact, new ModuleTypeInfo { Type = Contact, InputPorts = new[] { "press" }, TargetPorts = new[] { "point" }, MaxTouches = 1 });
        d.Add(State, new ModuleTypeInfo { Type = State, InputPorts = new[] { "press" }, TargetPorts = new string[0], MaxTouches = 0 });
        d.Add(AxisPair, new ModuleTypeInfo { Type = AxisPair, InputPorts = new[] { "first", "second", "modifier" }, TargetPorts = new[] { "first", "second" }, MaxTouches = 1 });
        return d;
    }
    public static ModuleTypeInfo Find(string type) { ModuleTypeInfo x; All.TryGetValue(type ?? "", out x); return x; }
    public static string Mode(ModuleInstance m) {
        object o; if (m != null && m.Type == AxisPair && m.Params != null && m.Params.TryGetValue("mode", out o)) return o as string; return null;
    }
    public static bool ValidMode(string mode) { return mode == "repress" || mode == "slide" || mode == "modified"; }
    public static bool ValidateInstance(ModuleInstance m, out string error) {
        error = null;
        if (m == null) { error = "模块为空"; return false; }
        if (!TextRules.ValidId(m.Id)) { error = "模块 id 必须为小写字母开头的 1–64 位标识"; return false; }
        if (!TextRules.ValidText(m.Label)) { error = "模块「" + m.Id + "」显示名必须为 1–100 个可见字符"; return false; }
        ModuleTypeInfo info = Find(m.Type);
        if (info == null) { error = "模块「" + m.Id + "」需要不支持的模块类型 " + (m.Type ?? "(空)") + "@1"; return false; }
        if (m.Params == null) { error = "模块「" + m.Id + "」缺少参数"; return false; }
        if (m.Type == AxisPair) {
            if (m.Params.Count != 1 || !m.Params.ContainsKey("mode") || !(m.Params["mode"] is string) || !ValidMode((string)m.Params["mode"])) {
                error = "模块「" + m.Id + "」的 axisPair@1 参数只允许 mode=repress|slide|modified"; return false;
            }
        } else if (m.Params.Count != 0) { error = "模块「" + m.Id + "」的 " + m.Type + " 参数必须是空对象"; return false; }
        return true;
    }
    public static string[] RequiredInputs(ModuleInstance m) {
        if (m.Type == Contact || m.Type == State) return new[] { "press" };
        if (m.Type == AxisPair) return Mode(m) == "modified" ? new[] { "first", "second", "modifier" } : new[] { "first", "second" };
        return new string[0];
    }
    public static bool PortValid(ModuleInstance m, string port, bool forInput) {
        if (m == null || m.Type == null) return false;
        if (forInput) {
            if (m.Type == AxisPair) return port == "first" || port == "second" || (port == "modifier" && Mode(m) == "modified");
            return port == "press";
        }
        if (m.Type == Contact) return port == "point";
        if (m.Type == AxisPair) return port == "first" || port == "second";
        return false;
    }
    public static bool StaticPortValid(ModuleTypeInfo info, string port, bool forInput) {
        if (info == null) return false;
        return (forInput ? info.InputPorts : info.TargetPorts).Contains(port);
    }
}

public class ModuleInstance {
    public string Id = "", Type = "", Label = "";
    public bool Enabled = true;
    public Dictionary<string, object> Params = new Dictionary<string, object>(StringComparer.Ordinal);
    public ModuleInstance Clone() {
        var c = new ModuleInstance { Id = Id, Type = Type, Label = Label, Enabled = Enabled, Params = new Dictionary<string, object>(StringComparer.Ordinal) };
        foreach (var kv in Params) c.Params.Add(kv.Key, kv.Value); return c;
    }
    public static ModuleInstance Contact(string id, string label, bool enabled) { return new ModuleInstance { Id = id, Type = ModuleTypes.Contact, Label = label, Enabled = enabled }; }
    public static ModuleInstance State(string id, string label, bool enabled) { return new ModuleInstance { Id = id, Type = ModuleTypes.State, Label = label, Enabled = enabled }; }
    public static ModuleInstance Pair(string id, string label, string mode, bool enabled) {
        var m = new ModuleInstance { Id = id, Type = ModuleTypes.AxisPair, Label = label, Enabled = enabled }; m.Params["mode"] = mode; return m;
    }
}

public class FrameSpec {
    public string Orientation = "landscape";
    public double Aspect = 16.0 / 9.0;
    public FrameSpec Clone() { return new FrameSpec { Orientation = Orientation, Aspect = Aspect }; }
    public static bool Valid(FrameSpec f, out string error) {
        error = null;
        if (f == null) { error = "缺少画面方向与参考比例 frame"; return false; }
        if (f.Orientation != "landscape" && f.Orientation != "portrait") { error = "frame.orientation 只能是 landscape 或 portrait"; return false; }
        if (!TextRules.Finite(f.Aspect) || f.Aspect <= 0) { error = "frame.aspect 必须是有限正数"; return false; }
        if (f.Orientation == "landscape" && f.Aspect <= 1) { error = "横屏参考比例应大于 1"; return false; }
        if (f.Orientation == "portrait" && f.Aspect >= 1) { error = "竖屏参考比例应小于 1"; return false; }
        return true;
    }
    public static bool Same(FrameSpec a, FrameSpec b) {
        return a != null && b != null && a.Orientation == b.Orientation && Math.Abs(a.Aspect - b.Aspect) <= 1e-12;
    }
}

public class DesignProfile {
    public string Id = "", Name = "", Author = null, License = null;
    public int Revision = 1;
    public List<ModuleInstance> Modules = new List<ModuleInstance>();
    public Dictionary<string, string> Bindings = new Dictionary<string, string>(StringComparer.Ordinal);
    public FrameSpec Frame = new FrameSpec();
    public Dictionary<string, double[]> Targets = new Dictionary<string, double[]>(StringComparer.Ordinal);
    public ModuleInstance FindModule(string id) { foreach (var m in Modules) if (m.Id == id) return m; return null; }
    public DesignProfile Clone() {
        var c = new DesignProfile { Id = Id, Name = Name, Author = Author, License = License, Revision = Revision, Frame = Frame == null ? null : Frame.Clone() };
        if (Modules != null) foreach (var m in Modules) c.Modules.Add(m.Clone());
        if (Bindings != null) foreach (var kv in Bindings) c.Bindings.Add(kv.Key, kv.Value);
        if (Targets != null) foreach (var kv in Targets) c.Targets.Add(kv.Key, kv.Value == null ? null : new[] { kv.Value[0], kv.Value[1] });
        return c;
    }
    public void ValidateMeta(out string error) {
        error = null;
        if (!TextRules.ValidId(Id)) { error = "方案 id 不合法"; return; }
        if (Revision < 1) { error = "方案 revision 必须为正整数"; return; }
        if (!TextRules.ValidText(Name)) { error = "方案名称必须为 1–100 个可见字符"; return; }
        if (Author != null && !TextRules.ValidText(Author)) { error = "作者字段必须为 1–100 个可见字符"; return; }
        if (License != null && !TextRules.ValidText(License)) { error = "许可声明字段必须为 1–100 个可见字符"; return; }
    }
}

public static class PortRef {
    public static bool Split(string key, out string instanceId, out string port) {
        instanceId = null; port = null;
        if (string.IsNullOrEmpty(key)) return false;
        int i = key.IndexOf('.'); if (i <= 0 || i == key.Length - 1 || key.IndexOf('.', i + 1) >= 0) return false;
        instanceId = key.Substring(0, i); port = key.Substring(i + 1); return true;
    }
    public static string Make(string instanceId, string port) { return instanceId + "." + port; }
}

public class Csv {
    public List<string> Values;
    public Csv(params string[] v) { Values = new List<string>(v); }
    public override string ToString() { return Values.Count == 0 ? "(空)" : string.Join("、", Values.ToArray()); }
}

public class ValidationIssue {
    public bool IsWarning; public string Code, InstanceId, Port, Message;
    public override string ToString() { return Message; }
}

public class ValidationResult {
    public List<ValidationIssue> Issues = new List<ValidationIssue>();
    public void Error(string code, string instance, string port, string message) { Issues.Add(new ValidationIssue { Code = code, InstanceId = instance, Port = port, Message = message }); }
    public void Warn(string code, string instance, string port, string message) { Issues.Add(new ValidationIssue { IsWarning = true, Code = code, InstanceId = instance, Port = port, Message = message }); }
    public List<ValidationIssue> Errors { get { return Issues.Where(x => !x.IsWarning).ToList(); } }
    public List<ValidationIssue> Warnings { get { return Issues.Where(x => x.IsWarning).ToList(); } }
    public bool IsValid { get { return !Issues.Any(x => !x.IsWarning); } }
}

public static class ProfileValidator {
    // For a shareable profile, requireEnabled=true and requirePublicTargets=true.
    // For runtime, public targets may be absent because confirmed local calibrations supply pixels.
    public static ValidationResult Validate(DesignProfile p, int? maxPointers, string[] supportedOrientations, bool requireEnabledComplete, bool requirePublicTargets) {
        var r = new ValidationResult();
        if (p == null) { r.Error("profile", null, null, "方案为空"); return r; }
        string meta; p.ValidateMeta(out meta); if (meta != null) r.Error("meta", null, null, meta);
        string fe; if (!FrameSpec.Valid(p.Frame, out fe)) r.Error("frame", null, null, fe);
        else if (supportedOrientations != null && !supportedOrientations.Contains(p.Frame.Orientation)) r.Error("orientation", null, null, "当前输出适配器不支持" + (p.Frame.Orientation == "portrait" ? "竖屏" : "横屏") + "方案");
        if (p.Modules == null) { r.Error("modules", null, null, "缺少模块列表"); return r; }
        if (p.Modules.Count > 128) r.Error("limit", null, null, "模块最多 128 个");
        var byId = new Dictionary<string, ModuleInstance>(StringComparer.Ordinal);
        foreach (var m in p.Modules) {
            string me; if (!ModuleTypes.ValidateInstance(m, out me)) { r.Error("module", m == null ? null : m.Id, null, me); continue; }
            if (byId.ContainsKey(m.Id)) { r.Error("module-id", m.Id, null, "模块 id 重复：" + m.Id); continue; }
            byId.Add(m.Id, m);
        }
        if (p.Frame == null) { /* orientation check may fail safely below */ }
        var targetKeys = new HashSet<string>(StringComparer.Ordinal);
        if (p.Targets == null) r.Error("targets", null, null, "缺少目标位置表");
        else foreach (var kv in p.Targets) {
            string id, port; if (!PortRef.Split(kv.Key, out id, out port)) { r.Error("target-ref", null, kv.Key, "目标键必须为 实例ID.目标端"); continue; }
            ModuleInstance m; if (!byId.TryGetValue(id, out m)) { r.Error("target-ref", id, port, "目标引用了不存在的模块 " + id); continue; }
            if (!ModuleTypes.PortValid(m, port, false)) { r.Error("target-port", id, port, "模块 " + id + " 没有可用的目标端 " + port); continue; }
            if (!TextRules.ValidPoint(kv.Value)) { r.Error("target-value", id, port, "目标位置必须为 [0,1] 内的两个有限数"); continue; }
            targetKeys.Add(kv.Key);
        }
        var seenInputs = new Dictionary<string, string>(StringComparer.Ordinal);
        if (p.Bindings == null) r.Error("bindings", null, null, "缺少按键绑定表");
        else foreach (var kv in p.Bindings) {
            string id, port; if (!PortRef.Split(kv.Key, out id, out port)) { r.Error("binding-ref", null, kv.Key, "绑定键必须为 实例ID.输入端"); continue; }
            ModuleInstance m; if (!byId.TryGetValue(id, out m)) { r.Error("binding-ref", id, port, "绑定引用了不存在的模块 " + id); continue; }
            if (!ModuleTypes.PortValid(m, port, true)) {
                if (m.Type == ModuleTypes.AxisPair && port == "modifier" && ModuleTypes.Mode(m) != "modified")
                    r.Error("modifier-mode", id, port, "模块 " + id + " 不是 modified 模式，不允许绑定 modifier");
                else r.Error("binding-port", id, port, "模块 " + id + " 没有输入端口 " + port);
                continue;
            }
            string canonical, ie; if (!InputCode.TryNormalize(kv.Value, out canonical, out ie)) { r.Error("input", id, port, ie); continue; }
            if (m.Enabled) {
                string prior; if (seenInputs.TryGetValue(canonical, out prior)) r.Error("input-conflict", id, port, "启用模块的输入冲突：" + canonical + " 同时绑定 " + prior + " 与 " + kv.Key);
                else seenInputs.Add(canonical, kv.Key);
            }
        }
        int touches = 0; int enabledTouchModules = 0;
        var activePoints = new List<KeyValuePair<string, double[]>>();
        foreach (var m in p.Modules) {
            if (m == null || !byId.ContainsKey(m.Id) || byId[m.Id] != m) continue;
            ModuleTypeInfo info = ModuleTypes.Find(m.Type); if (info == null) continue;
            if (!m.Enabled) continue;
            bool needsInputs = info.InputPorts.Length > 0;
            if (requireEnabledComplete && needsInputs) {
                foreach (var port in ModuleTypes.RequiredInputs(m)) {
                    string key = PortRef.Make(m.Id, port);
                    if (p.Bindings == null || !p.Bindings.ContainsKey(key)) r.Error("missing-binding", m.Id, port, "启用模块 " + m.Id + " 缺少输入绑定 " + port);
                }
            }
            if (requirePublicTargets) {
                foreach (var port in info.TargetPorts) {
                    string key = PortRef.Make(m.Id, port);
                    if (p.Targets == null || !p.Targets.ContainsKey(key)) r.Error("missing-target", m.Id, port, "启用模块 " + m.Id + " 缺少目标位置 " + port);
                }
            }
            foreach (var port in info.TargetPorts) {
                double[] pt; if (p.Targets != null && p.Targets.TryGetValue(PortRef.Make(m.Id, port), out pt) && TextRules.ValidPoint(pt)) {
                    foreach (var prior in activePoints) if (TextRules.SamePoint(prior.Value, pt)) r.Warn("target-overlap", m.Id, port, "目标位置重合：" + prior.Key + " 与 " + PortRef.Make(m.Id, port));
                    activePoints.Add(new KeyValuePair<string, double[]>(PortRef.Make(m.Id, port), pt));
                }
            }
            touches += info.MaxTouches;
            if (info.MaxTouches > 0) enabledTouchModules++;
        }
        if (maxPointers.HasValue && touches > maxPointers.Value) r.Error("capacity", null, null, "启用的模块最多需要 " + touches + " 个并发触点，输出适配器只有 " + maxPointers.Value + " 个");
        return r;
    }
    public static ValidationResult ForShare(DesignProfile p) { return Validate(p, null, null, true, true); }
    public static ValidationResult ForEnable(DesignProfile p, int maxPointers, string[] orientations) {
        var r = Validate(p, maxPointers, orientations, true, false);
        bool anyTouch = p != null && p.Modules != null && p.Modules.Any(m => m != null && m.Enabled && ModuleTypes.Find(m.Type) != null && ModuleTypes.Find(m.Type).MaxTouches > 0);
        if (!anyTouch) r.Error("empty", null, null, "至少需要一个启用的触摸模块才能启用");
        return r;
    }
    public static List<string> RequiredTargetPorts(DesignProfile p, bool onlyEnabled) {
        var list = new List<string>();
        if (p == null || p.Modules == null) return list;
        foreach (var m in p.Modules) {
            if (m == null || (onlyEnabled && !m.Enabled)) continue;
            ModuleTypeInfo info = ModuleTypes.Find(m.Type); if (info == null) continue;
            foreach (var port in info.TargetPorts) list.Add(PortRef.Make(m.Id, port));
        }
        return list;
    }
}
