using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

public class SharePackage {
    public string Format = "touchweave", Kind = "", Id = "", Name = "", Author = null, License = null;
    public int Schema = 1, Revision = 1;
    public List<ModuleInstance> Modules = null;
    public Dictionary<string, string> Requires = null;
    public Dictionary<string, string> Bindings = null;
    public FrameSpec Frame = null;
    public Dictionary<string, double[]> Targets = null;
    public bool HasModule(string id) { return Modules != null && Modules.Any(m => m.Id == id); }
    public ModuleInstance FindModule(string id) { if (Modules == null) return null; foreach (var m in Modules) if (m.Id == id) return m; return null; }
}

public static class ShareFormat {
    public const int MaxBytes = 1024 * 1024;
    static readonly UTF8Encoding StrictUtf8 = new UTF8Encoding(false, true);
    static readonly string[] Kinds = { "module", "bindings", "layout", "profile" };

    static void Bad(string message) { throw new FormatException(message); }
    static Dictionary<string, object> Obj(object o, string where) {
        var d = o as Dictionary<string, object>; if (d == null) Bad(where + " 必须是 JSON 对象"); return d;
    }
    static List<object> Arr(object o, string where) {
        var l = o as List<object>; if (l == null) Bad(where + " 必须是 JSON 数组"); return l;
    }
    static string Str(object o, string where, bool text) {
        string s = o as string; if (s == null) Bad(where + " 必须是字符串"); if (text && !TextRules.ValidText(s)) Bad(where + " 必须为 1–100 个可见字符"); return s;
    }
    static double Num(object o, string where) { if (!(o is double) || !TextRules.Finite((double)o)) Bad(where + " 必须是有限数"); return (double)o; }
    static bool Bool(object o, string where) { if (!(o is bool)) Bad(where + " 必须是布尔值"); return (bool)o; }
    static int Int(object o, string where) {
        if (!JsonText.IsInteger(o)) Bad(where + " 必须是整数");
        double d = (double)o; int v = (int)d; if ((double)v != d) Bad(where + " 超出整数范围"); return v;
    }
    static void Exact(Dictionary<string, object> d, string[] required, string[] optional, string where) {
        var allowed = new HashSet<string>(required.Concat(optional), StringComparer.Ordinal);
        foreach (var k in d.Keys) if (!allowed.Contains(k)) Bad(where + " 含未知字段 '" + k + "'");
        foreach (var k in required) if (!d.ContainsKey(k)) Bad(where + " 缺少字段 '" + k + "'");
    }
    static string RequiredText(Dictionary<string, object> d, string key, string where) { object v; if (!d.TryGetValue(key, out v)) Bad(where + " 缺少字段 " + key); return Str(v, where + "." + key, true); }

    public static SharePackage ParseFile(string path) {
        byte[] bytes;
        using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)) {
            if (fs.Length > MaxBytes) Bad("分享文件超过 1 MiB");
            bytes = new byte[fs.Length]; int read = 0; while (read < bytes.Length) { int n = fs.Read(bytes, read, bytes.Length - read); if (n <= 0) break; read += n; }
            if (read != bytes.Length) Bad("分享文件读取不完整");
        }
        string text;
        try { text = StrictUtf8.GetString(bytes); } catch (DecoderFallbackException) { Bad("分享文件不是有效的 UTF-8"); text = null; }
        return Parse(text);
    }
    public static SharePackage Parse(string text) {
        if (text == null) Bad("分享内容为空");
        if (StrictUtf8.GetByteCount(text) > MaxBytes) Bad("分享文件超过 1 MiB");
        object rootObj; try { rootObj = JsonText.Parse(text); } catch (FormatException e) { Bad("JSON 格式错误：" + e.Message); rootObj = null; }
        var root = Obj(rootObj, "分享包");
        object raw;
        if (!root.TryGetValue("format", out raw)) Bad("分享包缺少字段 'format'");
        string format = Str(raw, "format", false); if (format != "touchweave") Bad("format 必须为 touchweave，且该分享版本不可用");
        if (!root.TryGetValue("schema", out raw)) Bad("分享包缺少字段 'schema'");
        int schema = Int(raw, "schema"); if (schema != 1) Bad("不支持的 schema 版本 " + schema + "（需要 1）");
        if (!root.TryGetValue("kind", out raw)) Bad("分享包缺少字段 'kind'");
        string kind = Str(raw, "kind", false); if (!Kinds.Contains(kind)) Bad("未知的 kind '" + kind + "'");
        if (!root.TryGetValue("id", out raw)) Bad("分享包缺少字段 'id'");
        string id = Str(raw, "id", false); if (!TextRules.ValidId(id)) Bad("id 必须为小写字母开头的 1–64 位标识");
        if (!root.TryGetValue("revision", out raw)) Bad("分享包缺少字段 'revision'");
        int revision = Int(raw, "revision"); if (revision < 1) Bad("revision 必须为正整数");
        string name = RequiredText(root, "name", "分享包");
        string author = null, license = null; object tmp;
        if (root.TryGetValue("author", out tmp)) author = Str(tmp, "author", true);
        if (root.TryGetValue("license", out tmp)) license = Str(tmp, "license", true);
        var pkg = new SharePackage { Format = format, Schema = schema, Kind = kind, Id = id, Revision = revision, Name = name, Author = author, License = license };
        var common = new[] { "format", "schema", "kind", "id", "revision", "name" };
        var optional = new[] { "author", "license" };
        if (kind == "module") {
            Exact(root, common.Concat(new[] { "modules" }).ToArray(), optional, "module 包");
            pkg.Modules = ParseModules(root["modules"], true);
        } else if (kind == "bindings") {
            Exact(root, common.Concat(new[] { "requires", "bindings" }).ToArray(), optional, "bindings 包");
            pkg.Requires = ParseRequires(root["requires"]);
            pkg.Bindings = ParseBindings(root["bindings"], pkg.Requires, null);
            RequireExactUse(pkg.Requires, pkg.Bindings.Keys, "bindings");
        } else if (kind == "layout") {
            Exact(root, common.Concat(new[] { "requires", "frame", "targets" }).ToArray(), optional, "layout 包");
            pkg.Requires = ParseRequires(root["requires"]);
            pkg.Frame = ParseFrame(root["frame"]);
            pkg.Targets = ParseTargets(root["targets"], pkg.Requires, null);
            RequireExactUse(pkg.Requires, pkg.Targets.Keys, "layout");
        } else {
            Exact(root, common.Concat(new[] { "modules", "bindings", "frame", "targets" }).ToArray(), optional, "profile 包");
            pkg.Modules = ParseModules(root["modules"], false);
            var byId = ModuleMap(pkg.Modules);
            pkg.Frame = ParseFrame(root["frame"]);
            pkg.Bindings = ParseBindings(root["bindings"], null, byId);
            pkg.Targets = ParseTargets(root["targets"], null, byId);
            var profile = new DesignProfile { Id = pkg.Id, Revision = pkg.Revision, Name = pkg.Name, Author = pkg.Author, License = pkg.License, Frame = pkg.Frame, Modules = pkg.Modules.Select(m => m.Clone()).ToList(), Bindings = new Dictionary<string, string>(pkg.Bindings, StringComparer.Ordinal), Targets = pkg.Targets.ToDictionary(kv => kv.Key, kv => new[] { kv.Value[0], kv.Value[1] }, StringComparer.Ordinal) };
            ValidationResult vr = ProfileValidator.ForShare(profile);
            if (!vr.IsValid) Bad("profile 包不完整：" + string.Join("；", vr.Errors.Select(e => e.Message).ToArray()));
        }
        return pkg;
    }
    static Dictionary<string, ModuleInstance> ModuleMap(List<ModuleInstance> list) {
        var d = new Dictionary<string, ModuleInstance>(StringComparer.Ordinal); foreach (var m in list) d.Add(m.Id, m); return d;
    }
    static object ConvertRaw(object o) {
        var d = o as Dictionary<string, object>; if (d != null) { var rd = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in d) rd.Add(kv.Key, ConvertRaw(kv.Value)); return rd; }
        var l = o as List<object>; if (l != null) { var rl = new List<object>(); foreach (var x in l) rl.Add(ConvertRaw(x)); return rl; }
        return o;
    }
    static List<ModuleInstance> ParseModules(object o, bool single) {
        var array = Arr(o, "modules");
        if (single && array.Count != 1) Bad("module 包必须恰含一个模块");
        if (array.Count > 128) Bad("模块最多 128 个");
        var result = new List<ModuleInstance>(); var ids = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < array.Count; i++) {
            string where = "modules[" + i + "]";
            var d = Obj(array[i], where);
            Exact(d, new[] { "id", "type", "label", "enabled", "params" }, new string[0], where);
            var m = new ModuleInstance { Id = Str(d["id"], where + ".id", false), Type = Str(d["type"], where + ".type", false), Label = Str(d["label"], where + ".label", true), Enabled = Bool(d["enabled"], where + ".enabled") };
            var pd = Obj(d["params"], where + ".params");
            foreach (var kv in pd) m.Params.Add(kv.Key, ConvertRaw(kv.Value));
            string err; if (!ModuleTypes.ValidateInstance(m, out err)) Bad(where + "：" + err);
            if (ids.Contains(m.Id)) Bad("模块 id 重复：" + m.Id);
            ids.Add(m.Id); result.Add(m);
        }
        return result;
    }
    static Dictionary<string, string> ParseRequires(object o) {
        var d = Obj(o, "requires"); var r = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var kv in d) {
            if (!TextRules.ValidId(kv.Key)) Bad("requires 的实例 id 不合法：" + kv.Key);
            string type = Str(kv.Value, "requires." + kv.Key, false);
            if (ModuleTypes.Find(type) == null) Bad("requires 引用了不支持的模块类型 " + type + "（实例 " + kv.Key + "）");
            r.Add(kv.Key, type);
        }
        return r;
    }
    static FrameSpec ParseFrame(object o) {
        var d = Obj(o, "frame"); Exact(d, new[] { "orientation", "aspect" }, new string[0], "frame");
        var f = new FrameSpec { Orientation = Str(d["orientation"], "frame.orientation", false), Aspect = Num(d["aspect"], "frame.aspect") };
        string err; if (!FrameSpec.Valid(f, out err)) Bad("frame：" + err);
        return f;
    }
    static Dictionary<string, string> ParseBindings(object o, Dictionary<string, string> requires, Dictionary<string, ModuleInstance> modules) {
        var d = Obj(o, "bindings"); var r = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var kv in d) {
            string id, port; if (!PortRef.Split(kv.Key, out id, out port)) Bad("绑定键必须为 实例ID.输入端：" + kv.Key);
            bool staticOk;
            if (requires != null) { string type; if (!requires.TryGetValue(id, out type)) Bad("绑定引用了 requires 中不存在的实例 " + id); staticOk = ModuleTypes.StaticPortValid(ModuleTypes.Find(type), port, true); }
            else { ModuleInstance m; if (!modules.TryGetValue(id, out m)) Bad("绑定引用了不存在的模块 " + id); staticOk = ModuleTypes.PortValid(m, port, true); }
            if (!staticOk) Bad("绑定端口无效：" + kv.Key);
            string input = Str(kv.Value, "bindings." + kv.Key, false), canonical, ie;
            if (!InputCode.TryNormalize(input, out canonical, out ie)) Bad("bindings." + kv.Key + "：" + ie);
            r.Add(kv.Key, canonical);
        }
        return r;
    }
    static Dictionary<string, double[]> ParseTargets(object o, Dictionary<string, string> requires, Dictionary<string, ModuleInstance> modules) {
        var d = Obj(o, "targets"); var r = new Dictionary<string, double[]>(StringComparer.Ordinal);
        foreach (var kv in d) {
            string id, port; if (!PortRef.Split(kv.Key, out id, out port)) Bad("目标键必须为 实例ID.目标端：" + kv.Key);
            bool staticOk;
            if (requires != null) { string type; if (!requires.TryGetValue(id, out type)) Bad("目标引用了 requires 中不存在的实例 " + id); staticOk = ModuleTypes.StaticPortValid(ModuleTypes.Find(type), port, false); }
            else { ModuleInstance m; if (!modules.TryGetValue(id, out m)) Bad("目标引用了不存在的模块 " + id); staticOk = ModuleTypes.PortValid(m, port, false); }
            if (!staticOk) Bad("目标端口无效：" + kv.Key);
            var arr = Arr(kv.Value, "targets." + kv.Key); if (arr.Count != 2) Bad("目标位置必须是两个数的数组：" + kv.Key);
            double u = Num(arr[0], "targets." + kv.Key + "[0]"), v = Num(arr[1], "targets." + kv.Key + "[1]");
            if (u < 0 || u > 1 || v < 0 || v > 1) Bad("目标位置必须在 [0,1] 内：" + kv.Key);
            r.Add(kv.Key, new[] { u, v });
        }
        return r;
    }
    static void RequireExactUse(Dictionary<string, string> requires, IEnumerable<string> portKeys, string kind) {
        var used = new HashSet<string>(StringComparer.Ordinal);
        foreach (var k in portKeys) { string id, port; PortRef.Split(k, out id, out port); used.Add(id); }
        foreach (var id in requires.Keys) if (!used.Contains(id)) Bad(kind + " 包的 requires 列出了未使用的实例 " + id);
    }
    // Used by the private local library. Allows disabled/incomplete instances, but rejects structural errors.
    public static DesignProfile ParseProfileFields(object o, string where, bool requireComplete) {
        var d = Obj(o, where);
        Exact(d, new[] { "id", "revision", "name", "modules", "bindings", "frame", "targets" }, new[] { "author", "license" }, where);
        var p = new DesignProfile();
        p.Id = Str(d["id"], where + ".id", false); p.Revision = Int(d["revision"], where + ".revision"); p.Name = Str(d["name"], where + ".name", true);
        object tmp; if (d.TryGetValue("author", out tmp)) p.Author = Str(tmp, where + ".author", true);
        if (d.TryGetValue("license", out tmp)) p.License = Str(tmp, where + ".license", true);
        string me; p.ValidateMeta(out me); if (me != null) Bad(where + "：" + me);
        p.Modules = ParseModules(d["modules"], false);
        var byId = ModuleMap(p.Modules);
        p.Frame = ParseFrame(d["frame"]);
        p.Bindings = ParseBindings(d["bindings"], null, byId);
        p.Targets = ParseTargets(d["targets"], null, byId);
        ValidationResult vr = ProfileValidator.Validate(p, null, null, requireComplete, requireComplete);
        if (!vr.IsValid) Bad(where + " 结构无效：" + string.Join("；", vr.Errors.Select(e => e.Message).ToArray()));
        return p;
    }
}

public static class ShareExporter {
    static Dictionary<string, object> Common(SharePackage p) {
        var d = new Dictionary<string, object>(StringComparer.Ordinal);
        d["format"] = "touchweave"; d["schema"] = 1; d["kind"] = p.Kind; d["id"] = p.Id; d["revision"] = p.Revision; d["name"] = p.Name;
        if (p.Author != null) d["author"] = p.Author; if (p.License != null) d["license"] = p.License; return d;
    }
    static Dictionary<string, object> ModuleObject(ModuleInstance m) {
        var d = new Dictionary<string, object>(StringComparer.Ordinal); d["id"] = m.Id; d["type"] = m.Type; d["label"] = m.Label; d["enabled"] = m.Enabled;
        var p = new Dictionary<string, object>(StringComparer.Ordinal); if (m.Params != null) foreach (var kv in m.Params) p.Add(kv.Key, kv.Value); d["params"] = p; return d;
    }
    static Dictionary<string, object> MapObject(Dictionary<string, string> map) { var d = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in map.OrderBy(x => x.Key, StringComparer.Ordinal)) d[kv.Key] = kv.Value; return d; }
    static Dictionary<string, object> TargetsObject(Dictionary<string, double[]> map) { var d = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in map.OrderBy(x => x.Key, StringComparer.Ordinal)) d[kv.Key] = kv.Value; return d; }
    static Dictionary<string, object> FrameObject(FrameSpec f) { var d = new Dictionary<string, object>(StringComparer.Ordinal); d["orientation"] = f.Orientation; d["aspect"] = f.Aspect; return d; }
    static Dictionary<string, string> RequiresFor(IEnumerable<string> portKeys, DesignProfile p) {
        var r = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var k in portKeys) {
            string id, port; if (!PortRef.Split(k, out id, out port)) throw new InvalidOperationException("端口键无效：" + k);
            ModuleInstance m = p.FindModule(id); if (m == null) throw new InvalidOperationException("绑定或目标引用了不存在的模块 " + id);
            if (!r.ContainsKey(id)) r[id] = m.Type;
        }
        return r;
    }
    public static SharePackage Module(DesignProfile p, string instanceId) {
        string me; p.ValidateMeta(out me); if (me != null) throw new InvalidOperationException(me);
        ModuleInstance m = p.FindModule(instanceId); if (m == null) throw new InvalidOperationException("不存在模块 " + instanceId);
        string err; if (!ModuleTypes.ValidateInstance(m, out err)) throw new InvalidOperationException(err);
        if (p.Bindings == null || p.Targets == null) throw new InvalidOperationException("方案缺少绑定或目标表");
        return new SharePackage { Kind = "module", Id = p.Id, Revision = p.Revision, Name = p.Name, Author = p.Author, License = p.License, Modules = new List<ModuleInstance> { m.Clone() } };
    }
    public static SharePackage Bindings(DesignProfile p) {
        string me; p.ValidateMeta(out me); if (me != null) throw new InvalidOperationException(me);
        if (p.Bindings == null || p.Targets == null) throw new InvalidOperationException("方案缺少绑定或目标表");
        var bindings = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var kv in p.Bindings) { string canonical, ie; if (!InputCode.TryNormalize(kv.Value, out canonical, out ie)) throw new InvalidOperationException(ie); bindings[kv.Key] = canonical; }
        return new SharePackage { Kind = "bindings", Id = p.Id, Revision = p.Revision, Name = p.Name, Author = p.Author, License = p.License, Requires = RequiresFor(bindings.Keys, p), Bindings = bindings };
    }
    public static SharePackage Layout(DesignProfile p) {
        string me; p.ValidateMeta(out me); if (me != null) throw new InvalidOperationException(me);
        string fe; FrameSpec.Valid(p.Frame, out fe); if (fe != null) throw new InvalidOperationException(fe);
        var targets = new Dictionary<string, double[]>(StringComparer.Ordinal);
        foreach (var kv in p.Targets) { if (!TextRules.ValidPoint(kv.Value)) throw new InvalidOperationException("目标位置无效：" + kv.Key); targets[kv.Key] = new[] { kv.Value[0], kv.Value[1] }; }
        return new SharePackage { Kind = "layout", Id = p.Id, Revision = p.Revision, Name = p.Name, Author = p.Author, License = p.License, Requires = RequiresFor(targets.Keys, p), Frame = p.Frame.Clone(), Targets = targets };
    }
    public static SharePackage Profile(DesignProfile p) {
        string me; p.ValidateMeta(out me); if (me != null) throw new InvalidOperationException(me);
        ValidationResult vr = ProfileValidator.ForShare(p); if (!vr.IsValid) throw new InvalidOperationException("方案尚不能作为完整 profile 导出：" + string.Join("；", vr.Errors.Select(e => e.Message).ToArray()));
        var clone = p.Clone();
        return new SharePackage { Kind = "profile", Id = clone.Id, Revision = clone.Revision, Name = clone.Name, Author = clone.Author, License = clone.License, Modules = clone.Modules, Bindings = clone.Bindings, Frame = clone.Frame, Targets = clone.Targets };
    }
    public static Dictionary<string, object> ProfileFields(DesignProfile p) {
        var d = new Dictionary<string, object>(StringComparer.Ordinal);
        d["id"] = p.Id; d["revision"] = p.Revision; d["name"] = p.Name;
        if (p.Author != null) d["author"] = p.Author; if (p.License != null) d["license"] = p.License;
        var ml = new List<object>(); foreach (var m in p.Modules) ml.Add(ModuleObject(m)); d["modules"] = ml;
        d["bindings"] = MapObject(p.Bindings); d["frame"] = FrameObject(p.Frame); d["targets"] = TargetsObject(p.Targets);
        return d;
    }
    public static Dictionary<string, object> ToObject(SharePackage p) {
        var d = Common(p);
        if (p.Kind == "module") {
            var l = new List<object>(); foreach (var m in p.Modules) l.Add(ModuleObject(m)); d["modules"] = l;
        } else if (p.Kind == "bindings") {
            d["requires"] = MapObject(p.Requires); d["bindings"] = MapObject(p.Bindings);
        } else if (p.Kind == "layout") {
            d["requires"] = MapObject(p.Requires); d["frame"] = FrameObject(p.Frame); d["targets"] = TargetsObject(p.Targets);
        } else {
            var mods = new List<ModuleInstance>(p.Modules); mods.Sort((a, b) => string.CompareOrdinal(a.Id, b.Id));
            var ml = new List<object>(); foreach (var m in mods) ml.Add(ModuleObject(m)); d["modules"] = ml;
            d["bindings"] = MapObject(p.Bindings); d["frame"] = FrameObject(p.Frame); d["targets"] = TargetsObject(p.Targets);
        }
        return d;
    }
    public static string ToJson(SharePackage pkg) { return JsonText.Pretty(ToObject(pkg)); }
    public static string Canonical(SharePackage pkg) { return JsonText.Canonical(ToObject(pkg)); }
}
