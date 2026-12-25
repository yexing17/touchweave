using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

public class LegacyConnection {
    public string Address = "";
    public int Port = 27799;
    public bool Existing;
}
public class LegacyMigrationResult {
    public LocalProfile Profile;
    public LegacyConnection Connection = new LegacyConnection();
    public List<string> NeedsCalibration = new List<string>();
    public List<string> Warnings = new List<string>();
    public string Summary() {
        var s = new List<string>();
        s.Add("旧配置已迁移为本地草稿，原文件保持不变。连接地址仅保存在连接管理器中，不写入公共方案。");
        s.Add("已配置模块：" + string.Join("、", Profile.Public.Modules.Select(m => m.Id + "(" + m.Type + ")").ToArray()));
        if (NeedsCalibration.Count > 0) s.Add("需要确认或补标定：" + string.Join("、", NeedsCalibration.ToArray()));
        s.Add("旧像素位置只写入本地标定草稿（待确认），公共目标为空，因此不能直接作为公开 profile 包导出。");
        foreach (var w in Warnings) s.Add("提示：" + w);
        return string.Join("\n", s.ToArray());
    }
}
public static class LegacyMigrator {
    static Dictionary<string, object> Obj(object o, string where) { var d = o as Dictionary<string, object>; if (d == null) throw new FormatException(where + " 必须是对象"); return d; }
    static List<object> Arr(object o, string where) { var l = o as List<object>; if (l == null) throw new FormatException(where + " 必须是数组"); return l; }
    static int Int(object o, string where) { if (!JsonText.IsInteger(o)) throw new FormatException(where + " 必须是整数"); return (int)(double)o; }
    static string Str(object o, string where) { string s = o as string; if (s == null) throw new FormatException(where + " 必须是字符串"); return s; }
    static object Req(Dictionary<string, object> d, string key) { object v; if (!d.TryGetValue(key, out v)) throw new FormatException("旧配置缺少字段 " + key); return v; }
    static string Key(Dictionary<string, object> map, string field, out string canonical) {
        string raw = Str(Req(map, "Key"), "Map.Key"); canonical = null;
        if (raw.Length == 0) return null;
        string err; if (!InputCode.TryNormalize("keyboard:" + raw, out canonical, out err)) throw new FormatException("旧配置按键无效：" + err);
        return canonical;
    }
    public static LegacyMigrationResult MigrateFile(string path, string newLocalId = null) {
        byte[] bytes = File.ReadAllBytes(path); if (bytes.Length > 1024 * 1024) throw new FormatException("旧配置文件超过 1 MiB");
        string text;
        try { text = new System.Text.UTF8Encoding(false, true).GetString(bytes); } catch (DecoderFallbackException) { throw new FormatException("旧配置不是有效的 UTF-8"); }
        return Migrate(text, newLocalId);
    }
    public static LegacyMigrationResult Migrate(string json, string newLocalId = null) {
        object rootObj; try { rootObj = JsonText.Parse(json); } catch (FormatException e) { throw new FormatException("旧配置 JSON 无效：" + e.Message); }
        var root = Obj(rootObj, "旧配置");
        object tmp; int width = 0, height = 0; bool holdTouch = false;
        if (root.TryGetValue("Width", out tmp)) width = Int(tmp, "Width");
        if (root.TryGetValue("Height", out tmp)) height = Int(tmp, "Height");
        if (root.TryGetValue("HoldTouch", out tmp)) { if (!(tmp is bool)) throw new FormatException("HoldTouch 必须是布尔值"); holdTouch = (bool)tmp; }
        var map = Arr(Req(root, "Map"), "Map"); if (map.Count != 8) throw new FormatException("旧配置 Map 必须恰好包含旧原型的 8 个角色");
        string[] roles = { "左转", "右转", "漂移", "氮气", "小喷", "刹车", "持续按住", "横滑修饰" };
        var items = new Dictionary<string, object>[8];
        for (int i = 0; i < 8; i++) {
            var m = Obj(map[i], "Map[" + i + "]"); string role = Str(Req(m, "Role"), "Role");
            if (role != roles[i]) throw new FormatException("旧配置角色顺序不匹配：位置 " + i + " 应为 '" + roles[i] + "'，实际 '" + role + "'");
            items[i] = m;
        }
        string[] key = new string[8];
        for (int i = 0; i < 8; i++) {
            string canon; Key(items[i], "Key", out canon);
            if (i == 7 && canon == null) { key[i] = null; continue; }
            if (canon == null) throw new FormatException("旧配置 " + roles[i] + " 的按键为空，无法迁移为启用模块");
            key[i] = canon;
        }
        string mode = key[7] == null ? "repress" : "modified";
        var result = new LegacyMigrationResult();
        var p = new DesignProfile { Id = TextRules.ValidId(newLocalId) ? newLocalId : "legacy-proto1", Revision = 1, Name = "旧原型迁移", Frame = new FrameSpec() };
        bool geometry = width >= 2 && height >= 2 && width > height;
        if (geometry) p.Frame = new FrameSpec { Orientation = "landscape", Aspect = width / (double)height };
        else { p.Frame = new FrameSpec { Orientation = "landscape", Aspect = 16.0 / 9.0 }; result.Warnings.Add("旧配置没有有效的横屏画面尺寸，已使用 16:9 参考比例，所有触摸目标需重新标定"); }
        p.Modules.Add(ModuleInstance.Pair("steer", "转向", mode, true));
        p.Modules.Add(ModuleInstance.Contact("drift", "漂移", true));
        p.Modules.Add(ModuleInstance.Contact("nitro", "氮气", true));
        p.Modules.Add(ModuleInstance.Contact("boost", "小喷", true));
        p.Modules.Add(ModuleInstance.Contact("brake", "刹车", true));
        p.Modules.Add(holdTouch ? ModuleInstance.Contact("hold", "持续按住", true) : ModuleInstance.State("hold", "持续按住", true));
        p.Bindings["steer.first"] = key[0]; p.Bindings["steer.second"] = key[1];
        if (mode == "modified") p.Bindings["steer.modifier"] = key[7];
        p.Bindings["drift.press"] = key[2]; p.Bindings["nitro.press"] = key[3]; p.Bindings["boost.press"] = key[4]; p.Bindings["brake.press"] = key[5]; p.Bindings["hold.press"] = key[6];
        CalibrationSet set = null;
        if (geometry) { set = new CalibrationSet { DeviceKey = "legacy-local", Orientation = "landscape", Content = new ContentRect(0, 0, width, height), ReferenceAspect = width / (double)height }; }
        var targets = new List<KeyValuePair<string, int>>();
        targets.Add(new KeyValuePair<string, int>("steer.first", 0)); targets.Add(new KeyValuePair<string, int>("steer.second", 1));
        targets.Add(new KeyValuePair<string, int>("drift.point", 2)); targets.Add(new KeyValuePair<string, int>("nitro.point", 3)); targets.Add(new KeyValuePair<string, int>("boost.point", 4)); targets.Add(new KeyValuePair<string, int>("brake.point", 5));
        if (holdTouch) targets.Add(new KeyValuePair<string, int>("hold.point", 6));
        foreach (var pair in targets) {
            var m = items[pair.Value]; int x = Int(Req(m, "X"), "X"), y = Int(Req(m, "Y"), "Y");
            bool valid = geometry && x >= 0 && y >= 0 && x < width && y < height;
            if (!valid) { result.NeedsCalibration.Add(pair.Key); continue; }
            set.Targets[pair.Key] = new CalibrationTarget { U = null, V = null, X = x, Y = y, Confirmed = false };
        }
        var lp = new LocalProfile(p); lp.LocalId = p.Id;
        if (set != null && set.Targets.Count > 0) lp.Calibrations.Add(set);
        result.Profile = lp;
        if (root.TryGetValue("Address", out tmp) && tmp is string) result.Connection.Address = (string)tmp;
        if (root.TryGetValue("Port", out tmp) && JsonText.IsInteger(tmp)) { int port = (int)(double)tmp; if (port >= 1 && port <= 65535) result.Connection.Port = port; else result.Warnings.Add("旧配置的本机端口无效，已使用 27799"); }
        if (root.TryGetValue("Existing", out tmp) && tmp is bool) result.Connection.Existing = (bool)tmp;
        result.Warnings.Add("W / 持续键保持旧 HoldTouch 模式：本次为 " + (holdTouch ? "contact@1 独立触摸" : "state@1 仅显示按住") + "；可在新方案中显式替换类型");
        return result;
    }
}
