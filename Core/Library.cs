using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;

public class TouchWeaveLibrary {
    public List<LocalProfile> Profiles = new List<LocalProfile>();
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    public LocalProfile Find(string localId) { foreach (var p in Profiles) if (p.LocalId == localId) return p; return null; }
    public List<LocalProfile> FindByPublicId(string publicId) { return Profiles.Where(p => p.Public.Id == publicId).ToList(); }
    public void Add(LocalProfile p) {
        if (p == null || p.Public == null) throw new ArgumentException("方案为空");
        if (!TextRules.ValidId(p.LocalId)) throw new ArgumentException("本地方案标识不合法");
        if (Find(p.LocalId) != null) throw new ArgumentException("本地方案已存在 " + p.LocalId);
        Profiles.Add(p);
    }
    public bool Remove(string localId) { LocalProfile p = Find(localId); return p != null && Profiles.Remove(p); }
    public string NewProfileId() {
        var used = new HashSet<string>(StringComparer.Ordinal);
        foreach (var p in Profiles) { used.Add(p.LocalId); used.Add(p.Public.Id); }
        return LocalProfile.UniqueId("profile", used);
    }
    public string NewLocalId(string seed) {
        var used = new HashSet<string>(Profiles.Select(p => p.LocalId), StringComparer.Ordinal);
        return LocalProfile.UniqueId(TextRules.ValidId(seed) ? seed : "profile", used);
    }
    public string NewPublicId(string seed) {
        var used = new HashSet<string>(StringComparer.Ordinal);
        foreach (var p in Profiles) { used.Add(p.LocalId); used.Add(p.Public.Id); }
        return LocalProfile.UniqueId(TextRules.ValidId(seed) ? seed : "profile", used);
    }
    public LocalProfile CreateBlank(string name = null) {
        string id = NewProfileId(); string n = name ?? "新方案";
        var d = new DesignProfile { Id = id, Revision = 1, Name = n, Frame = new FrameSpec() };
        var lp = new LocalProfile(d); Add(lp); return lp;
    }

    public static TouchWeaveLibrary Load(string path) {
        if (!File.Exists(path)) return new TouchWeaveLibrary();
        byte[] bytes = File.ReadAllBytes(path); if (bytes.Length > 4 * 1024 * 1024) throw new FormatException("本地库超过 4 MiB");
        string text; try { text = Utf8.GetString(bytes); } catch (DecoderFallbackException) { throw new FormatException("本地库不是有效的 UTF-8"); }
        return Parse(text);
    }
    public static TouchWeaveLibrary Parse(string text) {
        var lib = new TouchWeaveLibrary();
        var root = Obj(JsonText.Parse(text), "本地库");
        Exact(root, new[] { "format", "schema", "profiles" }, "本地库");
        if (Str(root["format"], "format") != "touchweave-local") throw new FormatException("不是 TouchWeave 本地库文件");
        if (Int(root["schema"], "schema") != 1) throw new FormatException("本地库 schema 版本不支持");
        int index = 0;
        foreach (object item in Arr(root["profiles"], "profiles")) {
            string where = "profiles[" + index++ + "]"; var d = Obj(item, where); Exact(d, new[] { "localId", "public", "personal", "calibrations" }, where);
            DesignProfile pub = ShareFormat.ParseProfileFields(d["public"], where + ".public", false);
            var lp = new LocalProfile(pub); lp.LocalId = Str(d["localId"], where + ".localId");
            if (!TextRules.ValidId(lp.LocalId)) throw new FormatException(where + ".localId 不合法");
            if (lib.Find(lp.LocalId) != null) throw new FormatException("本地方案标识重复 " + lp.LocalId);
            var personal = Obj(d["personal"], where + ".personal"); Exact(personal, new[] { "bindings", "enabled", "labels", "params" }, where + ".personal");
            foreach (var kv in Obj(personal["bindings"], where + ".personal.bindings")) {
                string id, port; if (!PortRef.Split(kv.Key, out id, out port) || pub.FindModule(id) == null) throw new FormatException(where + " 个人绑定引用无效 " + kv.Key);
                if (kv.Value == null) lp.PersonalBindings[kv.Key] = null;
                else { string c, ie; if (!InputCode.TryNormalize(Str(kv.Value, kv.Key), out c, out ie)) throw new FormatException(ie); lp.PersonalBindings[kv.Key] = c; }
            }
            foreach (var kv in Obj(personal["enabled"], where + ".personal.enabled")) {
                if (pub.FindModule(kv.Key) == null || !(kv.Value is bool)) throw new FormatException(where + " 个人启用覆盖无效 " + kv.Key);
                lp.PersonalEnabled[kv.Key] = (bool)kv.Value;
            }
            foreach (var kv in Obj(personal["labels"], where + ".personal.labels")) {
                string label = Str(kv.Value, kv.Key); if (pub.FindModule(kv.Key) == null || !TextRules.ValidText(label)) throw new FormatException(where + " 个人标签覆盖无效 " + kv.Key);
                lp.PersonalLabels[kv.Key] = label;
            }
            foreach (var kv in Obj(personal["params"], where + ".personal.params")) {
                ModuleInstance m = pub.FindModule(kv.Key); var pd = Obj(kv.Value, kv.Key);
                if (m == null || m.Type != ModuleTypes.AxisPair || pd.Count != 1 || !pd.ContainsKey("mode") || !(pd["mode"] is string) || !ModuleTypes.ValidMode((string)pd["mode"])) throw new FormatException(where + " 个人参数覆盖无效 " + kv.Key);
                var mode = new Dictionary<string, object>(StringComparer.Ordinal); mode["mode"] = (string)pd["mode"]; lp.PersonalParams[kv.Key] = mode;
            }
            foreach (object co in Arr(d["calibrations"], where + ".calibrations")) lp.Calibrations.Add(ParseCalibration(co, where + ".calibrations"));
            lib.Profiles.Add(lp);
        }
        return lib;
    }
    static CalibrationSet ParseCalibration(object o, string where) {
        var d = Obj(o, where); Exact(d, new[] { "deviceKey", "orientation", "content", "referenceAspect", "targets" }, where);
        var set = new CalibrationSet { DeviceKey = Str(d["deviceKey"], where + ".deviceKey"), Orientation = Str(d["orientation"], where + ".orientation"), ReferenceAspect = Num(d["referenceAspect"], where + ".referenceAspect") };
        if (string.IsNullOrEmpty(set.DeviceKey) || set.DeviceKey.Length > 200) throw new FormatException(where + ".deviceKey 无效");
        if (set.Orientation != "landscape" && set.Orientation != "portrait") throw new FormatException(where + ".orientation 无效");
        if (!TextRules.Finite(set.ReferenceAspect) || set.ReferenceAspect <= 0) throw new FormatException(where + ".referenceAspect 无效");
        var c = Arr(d["content"], where + ".content"); if (c.Count != 4) throw new FormatException(where + ".content 必须含四个整数");
        set.Content = new ContentRect(Int(c[0], where + ".x"), Int(c[1], where + ".y"), Int(c[2], where + ".w"), Int(c[3], where + ".h")); string ce; if (!set.Content.Valid(out ce)) throw new FormatException(where + "：" + ce);
        foreach (var kv in Obj(d["targets"], where + ".targets")) {
            var td = Obj(kv.Value, where + ".targets." + kv.Key); Exact(td, new[] { "u", "v", "x", "y", "confirmed" }, where + ".targets." + kv.Key);
            var ct = new CalibrationTarget();
            if (td["u"] != null || td["v"] != null) {
                if (td["u"] == null || td["v"] == null) throw new FormatException(where + " 标定目标的 u/v 必须同时为空或同时为数字");
                ct.U = Num(td["u"], "u"); ct.V = Num(td["v"], "v"); if (ct.U < 0 || ct.U > 1 || ct.V < 0 || ct.V > 1) throw new FormatException(where + " 标定 u/v 超出 [0,1]");
            }
            ct.X = Int(td["x"], "x"); ct.Y = Int(td["y"], "y"); if (ct.X < 0 || ct.Y < 0) throw new FormatException(where + " 标定坐标不能为负");
            if (!(td["confirmed"] is bool)) throw new FormatException(where + " confirmed 必须是布尔值"); ct.Confirmed = (bool)td["confirmed"];
            set.Targets[kv.Key] = ct;
        }
        return set;
    }
    static Dictionary<string, object> CalibrationObject(CalibrationSet s) {
        var d = new Dictionary<string, object>(StringComparer.Ordinal);
        d["deviceKey"] = s.DeviceKey; d["orientation"] = s.Orientation; d["content"] = new List<object> { s.Content.X, s.Content.Y, s.Content.Width, s.Content.Height }; d["referenceAspect"] = s.ReferenceAspect;
        var ts = new Dictionary<string, object>(StringComparer.Ordinal);
        foreach (var kv in s.Targets.OrderBy(x => x.Key, StringComparer.Ordinal)) {
            var t = kv.Value; var td = new Dictionary<string, object>(StringComparer.Ordinal);
            td["u"] = t.U.HasValue ? (object)t.U.Value : null; td["v"] = t.V.HasValue ? (object)t.V.Value : null; td["x"] = t.X; td["y"] = t.Y; td["confirmed"] = t.Confirmed; ts[kv.Key] = td;
        }
        d["targets"] = ts; return d;
    }
    public string Serialize() {
        var root = new Dictionary<string, object>(StringComparer.Ordinal);
        root["format"] = "touchweave-local"; root["schema"] = 1; var list = new List<object>();
        foreach (var p in Profiles) {
            var d = new Dictionary<string, object>(StringComparer.Ordinal); d["localId"] = p.LocalId; d["public"] = ShareExporter.ProfileFields(p.Public);
            var personal = new Dictionary<string, object>(StringComparer.Ordinal);
            var pb = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in p.PersonalBindings.OrderBy(x => x.Key, StringComparer.Ordinal)) pb[kv.Key] = kv.Value; personal["bindings"] = pb;
            var pe = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in p.PersonalEnabled.OrderBy(x => x.Key, StringComparer.Ordinal)) pe[kv.Key] = kv.Value; personal["enabled"] = pe;
            var pl = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in p.PersonalLabels.OrderBy(x => x.Key, StringComparer.Ordinal)) pl[kv.Key] = kv.Value; personal["labels"] = pl;
            var pp = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in p.PersonalParams.OrderBy(x => x.Key, StringComparer.Ordinal)) { var md = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var q in kv.Value) md[q.Key] = q.Value; pp[kv.Key] = md; } personal["params"] = pp;
            d["personal"] = personal; var cals = new List<object>(); foreach (var c in p.Calibrations) if (c != null) cals.Add(CalibrationObject(c)); d["calibrations"] = cals; list.Add(d);
        }
        root["profiles"] = list; return JsonText.Pretty(root);
    }
    public void Save(string path) {
        string text = Serialize();
        // Never replace a readable library with data that cannot be loaded again.
        Parse(text);
        string dir = Path.GetDirectoryName(Path.GetFullPath(path)); if (!Directory.Exists(dir)) Directory.CreateDirectory(dir);
        string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp"; string backup = path + ".bak";
        try {
            using (var fs = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { byte[] b = Utf8.GetBytes(text); fs.Write(b, 0, b.Length); fs.Flush(true); }
            if (File.Exists(path)) File.Replace(tmp, path, backup, true);
            else File.Move(tmp, path);
        } catch { try { if (File.Exists(tmp)) File.Delete(tmp); } catch { } throw; }
    }
    public static TouchWeaveLibrary RestoreBackup(string path) {
        string backup = path + ".bak";
        if (!File.Exists(backup)) throw new FileNotFoundException("没有可用的本地库备份", backup);
        TouchWeaveLibrary recovered = Load(backup);
        byte[] bytes = File.ReadAllBytes(backup);
        string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try {
            using (var fs = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { fs.Write(bytes, 0, bytes.Length); fs.Flush(true); }
            if (File.Exists(path)) File.Replace(tmp, path, null, true);
            else File.Move(tmp, path);
        } catch { try { if (File.Exists(tmp)) File.Delete(tmp); } catch { } throw; }
        return recovered;
    }
    static Dictionary<string, object> Obj(object o, string where) { var d = o as Dictionary<string, object>; if (d == null) throw new FormatException(where + " 必须是对象"); return d; }
    static List<object> Arr(object o, string where) { var l = o as List<object>; if (l == null) throw new FormatException(where + " 必须是数组"); return l; }
    static string Str(object o, string where) { string s = o as string; if (s == null) throw new FormatException(where + " 必须是字符串"); return s; }
    static int Int(object o, string where) { if (!JsonText.IsInteger(o)) throw new FormatException(where + " 必须是整数"); return (int)(double)o; }
    static double Num(object o, string where) { if (!(o is double) || !TextRules.Finite((double)o)) throw new FormatException(where + " 必须是有限数"); return (double)o; }
    static void Exact(Dictionary<string, object> d, string[] keys, string where) {
        var set = new HashSet<string>(keys, StringComparer.Ordinal);
        foreach (var k in d.Keys) if (!set.Contains(k)) throw new FormatException(where + " 含未知字段 " + k);
        foreach (var k in keys) if (!d.ContainsKey(k)) throw new FormatException(where + " 缺少字段 " + k);
    }
}
