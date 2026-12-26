using System;
using System.Collections.Generic;
using System.Linq;

public class ProfileSnapshot {
    public DesignProfile Public;
    public Dictionary<string, string> PersonalBindings;
    public Dictionary<string, bool> PersonalEnabled;
    public Dictionary<string, string> PersonalLabels;
    public Dictionary<string, Dictionary<string, object>> PersonalParams;
    public List<CalibrationSet> Calibrations;
}

public class DeleteImpact {
    public List<string> Bindings = new List<string>();
    public List<string> PersonalBindings = new List<string>();
    public List<string> Targets = new List<string>();
    public List<string> CalibrationTargets = new List<string>();
}

// Public is the shareable baseline. Personal* are local overlays. Starting a new profile
// from Personal modifications is an explicit PromoteToNewProfile operation.
public class LocalProfile {
    public string LocalId;
    public DesignProfile Public;
    public Dictionary<string, string> PersonalBindings = new Dictionary<string, string>(StringComparer.Ordinal);
    public Dictionary<string, bool> PersonalEnabled = new Dictionary<string, bool>(StringComparer.Ordinal);
    public Dictionary<string, string> PersonalLabels = new Dictionary<string, string>(StringComparer.Ordinal);
    public Dictionary<string, Dictionary<string, object>> PersonalParams = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
    public List<CalibrationSet> Calibrations = new List<CalibrationSet>();
    readonly List<ProfileSnapshot> history = new List<ProfileSnapshot>();
    public Action OnChanged;

    public LocalProfile(DesignProfile publicProfile) {
        Public = publicProfile.Clone();
        LocalId = publicProfile.Id;
    }
    public bool CanUndo { get { return history.Count > 0; } }
    public int UndoCount { get { return history.Count; } }
    ProfileSnapshot Snapshot() {
        var s = new ProfileSnapshot { Public = Public.Clone(), PersonalBindings = new Dictionary<string, string>(PersonalBindings, StringComparer.Ordinal), PersonalEnabled = new Dictionary<string, bool>(PersonalEnabled), PersonalLabels = new Dictionary<string, string>(PersonalLabels, StringComparer.Ordinal), PersonalParams = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal), Calibrations = new List<CalibrationSet>() };
        foreach (var kv in PersonalParams) s.PersonalParams[kv.Key] = kv.Value == null ? null : new Dictionary<string, object>(kv.Value, StringComparer.Ordinal);
        foreach (var c in Calibrations) s.Calibrations.Add(c == null ? null : c.Clone());
        return s;
    }
    public void RecordUndo() {
        history.Add(Snapshot());
        if (history.Count > 100) history.RemoveAt(0);
    }
    public void NotifyChanged() { Notify(); }
    void Notify() { if (OnChanged != null) OnChanged(); }
    public bool Undo() {
        if (history.Count == 0) return false;
        ProfileSnapshot s = history[history.Count - 1]; history.RemoveAt(history.Count - 1);
        Public = s.Public; PersonalBindings = s.PersonalBindings; PersonalEnabled = s.PersonalEnabled; PersonalLabels = s.PersonalLabels; PersonalParams = s.PersonalParams; Calibrations = s.Calibrations;
        Notify(); return true;
    }
    public void ClearUndo() { history.Clear(); }

    public bool HasPersonalChanges {
        get { return PersonalBindings.Count > 0 || PersonalEnabled.Count > 0 || PersonalLabels.Count > 0 || PersonalParams.Count > 0; }
    }
    Dictionary<string, object> EffectiveParams(ModuleInstance m) {
        Dictionary<string, object> p; if (PersonalParams.TryGetValue(m.Id, out p) && p != null) return new Dictionary<string, object>(p, StringComparer.Ordinal);
        return m.Params == null ? new Dictionary<string, object>() : new Dictionary<string, object>(m.Params, StringComparer.Ordinal);
    }
    public ModuleInstance EffectiveModule(string id) {
        ModuleInstance m = Public.FindModule(id); if (m == null) return null;
        var c = m.Clone(); string label; if (PersonalLabels.TryGetValue(id, out label)) c.Label = label;
        bool en; if (PersonalEnabled.TryGetValue(id, out en)) c.Enabled = en;
        c.Params = EffectiveParams(m); return c;
    }
    public string EffectiveMode(string id) {
        ModuleInstance m = EffectiveModule(id); return m == null ? null : ModuleTypes.Mode(m);
    }
    public bool EffectiveEnabled(string id) {
        ModuleInstance m = Public.FindModule(id); if (m == null) return false;
        bool v; return PersonalEnabled.TryGetValue(id, out v) ? v : m.Enabled;
    }
    public string EffectiveBinding(string port) {
        string v; if (PersonalBindings.TryGetValue(port, out v)) { if (v == null) return null; } else Public.Bindings.TryGetValue(port, out v);
        if (v == null) return null;
        string id, name; if (PortRef.Split(port, out id, out name) && name == "modifier") {
            ModuleInstance m = EffectiveModule(id); if (m == null || m.Type != ModuleTypes.AxisPair || ModuleTypes.Mode(m) != "modified") return null;
        }
        return v;
    }
    public DesignProfile EffectiveProfile() {
        var p = new DesignProfile { Id = Public.Id, Revision = Public.Revision, Name = Public.Name, Author = Public.Author, License = Public.License, Frame = Public.Frame == null ? null : Public.Frame.Clone() };
        if (Public.Modules != null) foreach (var m in Public.Modules) p.Modules.Add(EffectiveModuleFrom(m));
        if (Public.Bindings != null) {
            foreach (var port in Public.Bindings.Keys) { string v = EffectiveBinding(port); if (v != null) p.Bindings.Add(port, v); }
            foreach (var port in PersonalBindings.Keys) { if (Public.Bindings.ContainsKey(port)) continue; string v = EffectiveBinding(port); if (v != null) p.Bindings.Add(port, v); }
        }
        if (Public.Targets != null) foreach (var kv in Public.Targets) p.Targets.Add(kv.Key, kv.Value == null ? null : new[] { kv.Value[0], kv.Value[1] });
        return p;
    }
    ModuleInstance EffectiveModuleFrom(ModuleInstance m) {
        if (m == null) return null;
        var c = m.Clone(); string label; if (PersonalLabels.TryGetValue(m.Id, out label)) c.Label = label;
        bool en; if (PersonalEnabled.TryGetValue(m.Id, out en)) c.Enabled = en;
        c.Params = EffectiveParams(m); return c;
    }
    public void SetBinding(string port, string inputOrNull) {
        string id, name; if (!PortRef.Split(port, out id, out name)) throw new ArgumentException("绑定键必须为 实例ID.输入端");
        ModuleInstance m = Public.FindModule(id); if (m == null) throw new ArgumentException("不存在模块 " + id);
        string canonical = null;
        if (inputOrNull != null) {
            string ie; if (!InputCode.TryNormalize(inputOrNull, out canonical, out ie)) throw new ArgumentException(ie);
            if (!ModuleTypes.PortValid(EffectiveModule(id), name, true)) throw new ArgumentException("模块 " + id + " 当前模式不接受输入端口 " + name);
        } else {
            ModuleTypeInfo info = ModuleTypes.Find(m.Type);
            if (info == null || !info.InputPorts.Contains(name)) throw new ArgumentException("模块 " + id + " 没有输入端口 " + name);
        }
        string baseValue = null; Public.Bindings.TryGetValue(port, out baseValue);
        bool changed;
        if (canonical == baseValue) { if (!PersonalBindings.ContainsKey(port)) return; RecordUndo(); PersonalBindings.Remove(port); Notify(); return; }
        string old; bool has = PersonalBindings.TryGetValue(port, out old); changed = !has || old != canonical; if (!changed) return;
        RecordUndo(); PersonalBindings[port] = canonical; Notify();
    }
    public void SetEnabled(string id, bool enabled) {
        ModuleInstance m = Public.FindModule(id); if (m == null) throw new ArgumentException("不存在模块 " + id);
        if (enabled == m.Enabled) { if (PersonalEnabled.ContainsKey(id)) { RecordUndo(); PersonalEnabled.Remove(id); Notify(); } return; }
        bool old; if (PersonalEnabled.TryGetValue(id, out old) && old == enabled) return;
        RecordUndo(); PersonalEnabled[id] = enabled; Notify();
    }
    public void SetLabel(string id, string label) {
        ModuleInstance m = Public.FindModule(id); if (m == null) throw new ArgumentException("不存在模块 " + id);
        if (!TextRules.ValidText(label)) throw new ArgumentException("显示名必须为 1–100 个可见字符");
        if (label == m.Label) { if (PersonalLabels.ContainsKey(id)) { RecordUndo(); PersonalLabels.Remove(id); Notify(); } return; }
        string old; if (PersonalLabels.TryGetValue(id, out old) && old == label) return;
        RecordUndo(); PersonalLabels[id] = label; Notify();
    }
    public void SetMode(string id, string mode) {
        ModuleInstance m = Public.FindModule(id); if (m == null || m.Type != ModuleTypes.AxisPair) throw new ArgumentException("只有 axisPair 模块可以设置 mode");
        if (!ModuleTypes.ValidMode(mode)) throw new ArgumentException("mode 必须是 repress、slide 或 modified");
        string baseMode = ModuleTypes.Mode(m);
        if (mode == baseMode) { if (PersonalParams.ContainsKey(id)) { RecordUndo(); PersonalParams.Remove(id); Notify(); } return; }
        Dictionary<string, object> oldParams; if (PersonalParams.TryGetValue(id, out oldParams) && oldParams != null && oldParams.Count == 1 && oldParams.ContainsKey("mode") && (string)oldParams["mode"] == mode) return;
        RecordUndo(); var d = new Dictionary<string, object>(StringComparer.Ordinal); d["mode"] = mode; PersonalParams[id] = d; Notify();
    }
    static string TrimLabel(string label) { return label.Length > 97 ? label.Substring(0, 97) + " 副本" : label + " 副本"; }
    public string CopyModule(string sourceId, string preferredNewId = null) {
        ModuleInstance source = EffectiveModule(sourceId); if (source == null) throw new ArgumentException("不存在模块 " + sourceId);
        var ids = new HashSet<string>(Public.Modules.Where(x => x != null).Select(x => x.Id), StringComparer.Ordinal);
        string newId = preferredNewId ?? UniqueId(sourceId + "-copy", ids);
        if (!TextRules.ValidId(newId)) throw new ArgumentException("新模块 id 不合法");
        if (ids.Contains(newId)) throw new ArgumentException("模块 id 已存在 " + newId);
        RecordUndo();
        var copy = source.Clone(); copy.Id = newId; copy.Label = TrimLabel(source.Label); copy.Enabled = false;
        Public.Modules.Add(copy);
        ModuleTypeInfo info = ModuleTypes.Find(copy.Type);
        if (info != null) foreach (var port in info.TargetPorts) {
            double[] v; if (Public.Targets.TryGetValue(PortRef.Make(sourceId, port), out v)) Public.Targets[PortRef.Make(newId, port)] = new[] { v[0], v[1] };
        }
        Notify(); return newId;
    }
    public static string UniqueId(string seed, HashSet<string> existing) {
        string b = seed; if (b.Length > 58) b = b.Substring(0, 58); if (!TextRules.ValidId(b)) b = "item";
        if (!existing.Contains(b) && TextRules.ValidId(b)) return b;
        for (int i = 2; i < 10000; i++) { string c = b + "-" + i; if (TextRules.ValidId(c) && !existing.Contains(c)) return c; }
        throw new InvalidOperationException("无法生成唯一 id");
    }
    public void AddModule(ModuleInstance instance) {
        string err; if (!ModuleTypes.ValidateInstance(instance, out err)) throw new ArgumentException(err);
        if (Public.FindModule(instance.Id) != null) throw new ArgumentException("模块 id 已存在 " + instance.Id);
        RecordUndo(); Public.Modules.Add(instance.Clone()); Notify();
    }
    public DeleteImpact DescribeDelete(string id) {
        var d = new DeleteImpact(); ModuleInstance m = Public.FindModule(id); if (m == null) return d;
        string prefix = id + ".";
        foreach (var k in Public.Bindings.Keys) if (k.StartsWith(prefix, StringComparison.Ordinal)) d.Bindings.Add(k);
        foreach (var k in PersonalBindings.Keys) if (k.StartsWith(prefix, StringComparison.Ordinal)) d.PersonalBindings.Add(k);
        foreach (var k in Public.Targets.Keys) if (k.StartsWith(prefix, StringComparison.Ordinal)) d.Targets.Add(k);
        foreach (var c in Calibrations) if (c != null && c.Targets != null) foreach (var k in c.Targets.Keys) if (k.StartsWith(prefix, StringComparison.Ordinal)) d.CalibrationTargets.Add(k);
        return d;
    }
    public void DeleteModule(string id) {
        ModuleInstance m = Public.FindModule(id); if (m == null) throw new ArgumentException("不存在模块 " + id);
        RecordUndo(); string prefix = id + ".";
        Public.Modules.Remove(m);
        foreach (var k in Public.Bindings.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) Public.Bindings.Remove(k);
        foreach (var k in PersonalBindings.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) PersonalBindings.Remove(k);
        foreach (var k in Public.Targets.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) Public.Targets.Remove(k);
        PersonalEnabled.Remove(id); PersonalLabels.Remove(id); PersonalParams.Remove(id);
        foreach (var c in Calibrations) if (c != null && c.Targets != null) foreach (var k in c.Targets.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) c.Targets.Remove(k);
        Notify();
    }
    public void ReplaceModule(string id, string newType, Dictionary<string, object> newParams) {
        ModuleInstance m = Public.FindModule(id); if (m == null) throw new ArgumentException("不存在模块 " + id);
        ModuleInstance candidate = m.Clone(); candidate.Type = newType; candidate.Params = newParams == null ? new Dictionary<string, object>() : new Dictionary<string, object>(newParams, StringComparer.Ordinal);
        candidate.Enabled = false; string err; if (!ModuleTypes.ValidateInstance(candidate, out err)) throw new ArgumentException(err);
        RecordUndo();
        string prefix = id + ".";
        foreach (var k in Public.Bindings.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) { string port = k.Substring(prefix.Length); if (!ModuleTypes.PortValid(candidate, port, true)) Public.Bindings.Remove(k); }
        foreach (var k in PersonalBindings.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) { string port = k.Substring(prefix.Length); if (!ModuleTypes.PortValid(candidate, port, true)) PersonalBindings.Remove(k); }
        foreach (var k in Public.Targets.Keys.Where(k => k.StartsWith(prefix, StringComparison.Ordinal)).ToList()) { string port = k.Substring(prefix.Length); if (!ModuleTypes.PortValid(candidate, port, false)) Public.Targets.Remove(k); }
        m.Type = candidate.Type; m.Params = candidate.Params; m.Enabled = false; PersonalEnabled.Remove(id); PersonalParams.Remove(id); Notify();
    }
    public void SetPublicTarget(string port, double u, double v) {
        string id, name; if (!PortRef.Split(port, out id, out name)) throw new ArgumentException("目标键必须为 实例ID.目标端");
        ModuleInstance m = Public.FindModule(id); if (m == null || !ModuleTypes.PortValid(m, name, false)) throw new ArgumentException("未知目标端口 " + port);
        double[] pt = new[] { u, v }; if (!TextRules.ValidPoint(pt)) throw new ArgumentException("目标位置必须为 [0,1] 内的两个有限数");
        double[] old; if (Public.Targets.TryGetValue(port, out old) && TextRules.SamePoint(old, pt)) return;
        RecordUndo(); Public.Targets[port] = pt; Notify();
    }
    public void SetPublicFrame(FrameSpec frame) {
        string e; if (!FrameSpec.Valid(frame, out e)) throw new ArgumentException(e);
        if (FrameSpec.Same(Public.Frame, frame)) return;
        RecordUndo(); Public.Frame = frame.Clone(); Notify();
    }
    public void ApplyPublicProfile(DesignProfile incoming) {
        string me; incoming.ValidateMeta(out me); if (me != null) throw new ArgumentException(me);
        RecordUndo(); Public = incoming.Clone();
        var ids = new HashSet<string>(Public.Modules.Where(x => x != null).Select(x => x.Id), StringComparer.Ordinal);
        foreach (var k in PersonalBindings.Keys.ToList()) {
            string id, port; if (!PortRef.Split(k, out id, out port) || !ids.Contains(id)) { PersonalBindings.Remove(k); continue; }
            ModuleInstance m = Public.FindModule(id); ModuleTypeInfo info = ModuleTypes.Find(m.Type);
            if (info == null || !info.InputPorts.Contains(port)) PersonalBindings.Remove(k);
        }
        foreach (var k in PersonalEnabled.Keys.Where(k => !ids.Contains(k)).ToList()) PersonalEnabled.Remove(k);
        foreach (var k in PersonalLabels.Keys.Where(k => !ids.Contains(k)).ToList()) PersonalLabels.Remove(k);
        foreach (var k in PersonalParams.Keys.ToList()) {
            ModuleInstance m = Public.FindModule(k); if (m == null || m.Type != ModuleTypes.AxisPair) PersonalParams.Remove(k);
        }
        Notify();
    }
    public void ApplyPublicBindings(Dictionary<string, string> updates, bool overwritePersonal) {
        var candidate = Public.Clone();
        foreach (var kv in updates) candidate.Bindings[kv.Key] = kv.Value;
        ValidationResult vr = ProfileValidator.Validate(candidate, null, null, false, false);
        if (!vr.IsValid) throw new InvalidOperationException("合并后的公共键位无效：" + string.Join("；", vr.Errors.Select(e => e.Message).ToArray()));
        RecordUndo();
        foreach (var kv in updates) { Public.Bindings[kv.Key] = kv.Value; if (overwritePersonal) PersonalBindings.Remove(kv.Key); }
        Notify();
    }
    public void ApplyPublicLayout(FrameSpec frame, Dictionary<string, double[]> updates) {
        string e; if (!FrameSpec.Valid(frame, out e)) throw new ArgumentException(e);
        RecordUndo(); Public.Frame = frame.Clone();
        foreach (var kv in updates) Public.Targets[kv.Key] = new[] { kv.Value[0], kv.Value[1] };
        Notify();
    }
    public LocalProfile PromoteToNewProfile(string newId, string newName, string author, string license) {
        DesignProfile p = EffectiveProfile(); p.Id = newId; p.Revision = 1; p.Name = newName; p.Author = author; p.License = license;
        foreach (string port in ProfileValidator.RequiredTargetPorts(p, true)) {
            if (p.Targets.ContainsKey(port)) continue;
            foreach (var set in Calibrations) {
                if (set == null || set.Targets == null || set.Content == null) continue;
                CalibrationTarget ct; if (!set.Targets.TryGetValue(port, out ct) || ct == null || !ct.Confirmed) continue;
                double u = (ct.X - set.Content.X) / (double)(set.Content.Width - 1); double v = (ct.Y - set.Content.Y) / (double)(set.Content.Height - 1);
                p.Targets[port] = new[] { Math.Max(0, Math.Min(1, Math.Round(u, 12))), Math.Max(0, Math.Min(1, Math.Round(v, 12))) };
                break;
            }
        }
        return new LocalProfile(p);
    }
}
