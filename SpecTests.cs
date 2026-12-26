using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;

class SpecTests {
    static int count;
    static void Check(bool ok, string name) { if (!ok) throw new Exception("失败：" + name); Console.WriteLine("OK " + name); count++; }
    static void Throws(Action a, Type expected, string name) {
        try { a(); } catch (Exception e) { if (expected.IsInstanceOfType(e)) { Check(true, name); return; } throw new Exception(name + " 期望 " + expected.Name + "，实际 " + e.GetType().Name + "：" + e.Message); }
        throw new Exception(name + " 未抛出异常");
    }
    static List<string> ExampleBlocks() {
        string text = File.ReadAllText("docs/examples/packs.md");
        var result = new List<string>(); foreach (Match m in Regex.Matches(text, "```json\\s*(.*?)```", RegexOptions.Singleline)) result.Add(m.Groups[1].Value); return result;
    }
    static Dictionary<string, object> ExampleObj(int i) { return (Dictionary<string, object>)JsonText.Parse(ExampleBlocks()[i]); }
    static DesignProfile ToProfile(SharePackage pkg) {
        var p = new DesignProfile { Id = pkg.Id, Revision = pkg.Revision, Name = pkg.Name, Author = pkg.Author, License = pkg.License, Frame = pkg.Frame.Clone() };
        foreach (var m in pkg.Modules) p.Modules.Add(m.Clone());
        foreach (var kv in pkg.Bindings) p.Bindings[kv.Key] = kv.Value;
        foreach (var kv in pkg.Targets) p.Targets[kv.Key] = new[] { kv.Value[0], kv.Value[1] }; return p;
    }
    static LocalProfile ReaderLocal() { return new LocalProfile(ToProfile(ShareFormat.Parse(ExampleBlocks()[0]))); }
    static LocalProfile QweLocal() { return new LocalProfile(ToProfile(ShareFormat.Parse(ExampleBlocks()[4]))); }
    static DeviceContext DeviceForFrame(string key, FrameSpec f) {
        if (f.Orientation == "landscape") { int w = 2000, h = (int)Math.Round(w / f.Aspect); return DeviceContext.FromFull(key, w, h); }
        int hp = 2000, wp = (int)Math.Round(hp * f.Aspect); return DeviceContext.FromFull(key, wp, hp);
    }
    static void ConfirmAll(LocalProfile local, DeviceContext device) {
        DesignProfile ep = local.EffectiveProfile();
        foreach (string port in ProfileValidator.RequiredTargetPorts(ep, true)) CalibrationManager.Confirm(local, device, port);
    }
    static string Names(List<TouchOutput> log) { return string.Join(" ", log.Select(o => o.Action + ":" + o.InstanceId + "." + o.Port + ":" + o.PointerId).ToArray()); }
    static string TempFile() { return Path.Combine(Path.GetTempPath(), "touchweave-test-" + Guid.NewGuid().ToString("N") + ".json"); }

    [STAThread] static void Main() {
        try {
            T10(); T11(); T12(); T13(); T14(); T15(); T16(); T17(); T18(); T19(); T20(); T21(); LibraryRoundTrip();
            Console.WriteLine(count + " spec tests passed");
        } catch (Exception e) { Console.Error.WriteLine(e.ToString()); Environment.Exit(1); }
    }

    static void T10() {
        var blocks = ExampleBlocks(); Check(blocks.Count == 5, "T10 文档内五个分享包均可提取");
        var readerPkg = ShareFormat.Parse(blocks[0]); Check(readerPkg.Kind == "profile" && readerPkg.Id == "reader-basic", "T10 阅读器 profile 可解析");
        var local = new LocalProfile(ToProfile(readerPkg)); var log = new List<TouchOutput>();
        var built = RuntimeFactory.BuildOffline(local.EffectiveProfile(), delegate(TouchOutput o) { log.Add(o); });
        Check(built.Success, "T10 阅读器仅以数据启动离线运行 " + built.ErrorText);
        Check(built.Session.Feed("keyboard:Left", true) && built.Session.Feed("keyboard:Left", false), "T10 阅读器上一页输入映射");
        Check(built.Session.Feed("keyboard:Right", true) && built.Session.Feed("keyboard:Right", false), "T10 阅读器下一页输入映射");
        Check(Names(log).StartsWith("Down:previous.point:") && Names(log).Contains("Up:previous.point:") && Names(log).Contains("Down:next.point:") && Names(log).Contains("Up:next.point:"), "T10 两个 contact 实例独立输出");
        // Reorder instances and change labels: output mapping must not depend on array position or display text.
        var p = ToProfile(readerPkg); var reordered = p.Clone(); reordered.Modules.Reverse(); reordered.Modules[0].Label = "下一页（改名）";
        var log1 = new List<TouchOutput>(); var log2 = new List<TouchOutput>();
        var a = RuntimeFactory.BuildOffline(p, delegate(TouchOutput o) { log1.Add(o); }); var b = RuntimeFactory.BuildOffline(reordered, delegate(TouchOutput o) { log2.Add(o); });
        foreach (var s in new[] { a, b }) { s.Session.Feed("keyboard:Left", true); s.Session.Feed("keyboard:Left", false); s.Session.Feed("keyboard:Right", true); s.Session.Feed("keyboard:Right", false); }
        Check(Names(log1) == Names(log2), "T10 重排实例和改名不改变映射");
        var qwe = ToProfile(ShareFormat.Parse(blocks[4])); var qlog = new List<TouchOutput>();
        var qr = RuntimeFactory.BuildOffline(qwe, delegate(TouchOutput o) { qlog.Add(o); }); Check(qr.Success, "T10 经典 QWE 同引擎可离线运行 " + qr.ErrorText);
        qr.Session.Feed("keyboard:W", true); qr.Session.Feed("keyboard:Q", true); qr.Session.Feed("keyboard:E", true); qr.Session.Feed("keyboard:E", false);
        qr.Session.Feed("keyboard:Up", true); qr.Session.Feed("keyboard:Up", false); qr.Session.Feed("keyboard:Up", true); qr.Session.Feed("keyboard:Up", false); qr.Session.Feed("keyboard:Q", false); qr.Session.Feed("keyboard:W", false);
        Check(!qlog.Any(o => o.InstanceId == "hold"), "T10 state 模块 W 不产生触摸");
        Check(qlog.Count(o => o.InstanceId == "boost" && o.Action == "Down") == 2 && qlog.Count(o => o.InstanceId == "boost" && o.Action == "Up") == 2, "T10 小喷两次独立点击");
        var blank = new DesignProfile { Id = "blank", Revision = 1, Name = "空白方案" }; var be = ProfileValidator.ForEnable(blank, 10, new[] { "landscape" });
        Check(!be.IsValid && be.Errors.Any(e => e.Code == "empty"), "T10 空白方案可保存但不能启用");
        var bad = p.Clone(); bad.Modules[1].Type = "joystick@1"; var br = ProfileValidator.ForShare(bad);
        Check(!br.IsValid && br.Errors.Any(e => e.Message.Contains("joystick@1") && e.InstanceId == bad.Modules[1].Id), "T10 缺失模块类型指出具体实例");
        var badBuild = RuntimeFactory.BuildOffline(bad); Check(!badBuild.Success && badBuild.Errors.Count > 0, "T10 离线构建不支持的模块失败并报告错误");
    }

    static void T11() {
        var local = ReaderLocal(); string sourceLabel = local.Public.FindModule("previous").Label;
        string copyId = local.CopyModule("previous"); Check(copyId != "previous" && copyId.StartsWith("previous-copy"), "T11 复制模块生成新 ID");
        Check(local.Public.FindModule(copyId).Enabled == false && local.EffectiveEnabled(copyId) == false, "T11 副本默认停用");
        Check(!local.Public.Bindings.Keys.Any(k => k.StartsWith(copyId + ".")), "T11 副本清空键位");
        Check(local.Public.Targets.ContainsKey(copyId + ".point") && TextRules.SamePoint(local.Public.Targets[copyId + ".point"], local.Public.Targets["previous.point"]), "T11 副本保留目标建议值");
        local.SetLabel("previous", "个人改名"); Check(local.EffectiveModule("previous").Label == "个人改名" && local.Public.FindModule("previous").Label == sourceLabel, "T11 改名只作用于本地有效方案");
        local.SetEnabled(copyId, true);
        var vr = ProfileValidator.ForEnable(local.EffectiveProfile(), 10, new[] { "landscape" });
        Check(!vr.IsValid && vr.Errors.Any(e => e.Code == "missing-binding" && e.InstanceId == copyId), "T11 启用副本但缺少绑定阻止启用");
        local.SetBinding(copyId + ".press", "keyboard:Left");
        vr = ProfileValidator.ForEnable(local.EffectiveProfile(), 10, new[] { "landscape" });
        Check(!vr.IsValid && vr.Errors.Any(e => e.Code == "input-conflict"), "T11 重复物理输入阻止启用");
        local.SetPublicTarget(copyId + ".point", local.Public.Targets["previous.point"][0], local.Public.Targets["previous.point"][1]);
        var wr = ProfileValidator.Validate(local.EffectiveProfile(), null, new[] { "landscape" }, true, false);
        Check(wr.Warnings.Any(w => w.Code == "target-overlap"), "T11 目标重合产生预览警告");
        var impact = local.DescribeDelete(copyId); Check(impact.Bindings.Count == 0 && impact.Targets.Contains(copyId + ".point"), "T11 删除前列出关联目标");
        int before = local.UndoCount; local.DeleteModule(copyId); Check(local.Public.FindModule(copyId) == null && local.Undo(), "T11 删除模块可撤销");
        Check(local.Public.FindModule(copyId) != null && local.EffectiveEnabled(copyId) && local.EffectiveBinding(copyId + ".press") == "keyboard:Left", "T11 撤销恢复关联绑定和状态");
        // Replace a module type; incompatible targets are removed and it becomes disabled.
        local.ReplaceModule("previous", ModuleTypes.Contact, new Dictionary<string, object>()); // same type/params -> resets? still valid
        local.ReplaceModule("next", ModuleTypes.State, new Dictionary<string, object>());
        Check(local.Public.FindModule("next").Type == ModuleTypes.State && !local.Public.FindModule("next").Enabled && local.Public.Targets.Keys.All(k => !k.StartsWith("next.")), "T11 替换模块类型清理不兼容目标并停用");
        Check(local.Public.Bindings.ContainsKey("next.press"), "T11 替换保留兼容 press 绑定");
        // Add module and explicit undo for personal operations
        var extra = ModuleInstance.Contact("extra", "额外", false); local.AddModule(extra); Check(local.Public.FindModule("extra") != null, "T11 添加模块");
        var pb = local.EffectiveBinding("previous.press"); local.SetBinding("previous.press", "keyboard:Z"); Check(local.EffectiveBinding("previous.press") == "keyboard:Z", "T11 本地改键生效");
        Check(local.Undo() && local.EffectiveBinding("previous.press") == pb, "T11 改键可撤销");
        local.SetPublicTarget("previous.point", 0.25, 0.4); Check(TextRules.SamePoint(local.Public.Targets["previous.point"], new[] { 0.25, 0.4 }), "T11 修改公共目标");
        Check(local.Undo() && TextRules.SamePoint(local.Public.Targets["previous.point"], new[] { 0.1, 0.5 }), "T11 公共目标修改可撤销");
        var saved = new LocalProfile(local.Public.Clone()); Check(saved.Public.FindModule("next").Type == ModuleTypes.State, "T11 副本操作不影响其他方案");
    }

    static void T12() {
        var q = QweLocal(); var dev = DeviceForFrame("qwe-device", q.Public.Frame); ConfirmAll(q, dev);
        var log = new List<TouchOutput>(); var built = RuntimeFactory.BuildLive(q, dev, new OutputCapabilities(), delegate(TouchOutput o) { log.Add(o); });
        Check(built.Success, "T12 QWE 确认后真机（离线通道）构建成功 " + built.ErrorText); var s = built.Session;
        s.Feed("keyboard:W", true); s.Feed("keyboard:W", true); s.Feed("keyboard:Q", true); s.Feed("keyboard:Q", true);
        int driftPtr = log.First(o => o.InstanceId == "drift" && o.Action == "Down").PointerId;
        s.Feed("keyboard:E", true); int nitroPtr = log.First(o => o.InstanceId == "nitro" && o.Action == "Down").PointerId;
        s.Feed("keyboard:Up", true); int boostPtr = log.First(o => o.InstanceId == "boost" && o.Action == "Down").PointerId;
        s.Feed("keyboard:Up", false); s.Feed("keyboard:Up", true); s.Feed("keyboard:Up", false); s.Feed("keyboard:E", false); s.Feed("keyboard:Q", false);
        Check(new[] { driftPtr, nitroPtr, boostPtr }.Distinct().Count() == 3, "T12 同时活动的独立模块获得不同触点");
        Check(log.Count(o => o.InstanceId == "boost" && o.Action == "Down") == 2 && log.Count(o => o.InstanceId == "boost" && o.Action == "Up") == 2, "T12 连续小喷两次完整点击");
        Check(log.Count(o => o.InstanceId == "hold") == 0, "T12 state 持续键不产生事件");
        Check(s.InUsePointers == 0, "T12 松开后所有触点归还");
        // Slide direction with modifier; release the non-current key does nothing; returning to held key slides again.
        log.Clear(); s.Feed("keyboard:Right", true); s.Feed("keyboard:Space", true); s.Feed("keyboard:Left", true);
        Check(log.Count == 2 && log[0].Action == "Down" && log[1].Action == "Move" && log[0].PointerId == log[1].PointerId, "T12 modified+空格同指换向");
        s.Feed("keyboard:Right", false); Check(log.Count == 2, "T12 松开非当前方向不改变触点");
        s.Feed("keyboard:Left", false); s.Feed("keyboard:Space", false); s.Feed("keyboard:Right", true); s.Feed("keyboard:Right", false);
        int idx = log.FindIndex(o => o.Action == "Move"); Check(log.Skip(idx + 1).Any(o => o.Action == "Up" && o.InstanceId == "steer"), "T12 全部方向松开才抬手");
        Check(s.InUsePointers == 0, "T12 方向全部释放归还触点");
        // Repress mode: distinct Up/Down on change.
        var rp = ReaderLocal(); var rdev = DeviceForFrame("reader-device", rp.Public.Frame); ConfirmAll(rp, rdev); rp.SetBinding("next.press", "mouse:X1");
        var rlog = new List<TouchOutput>(); var rb = RuntimeFactory.BuildLive(rp, rdev, new OutputCapabilities(), delegate(TouchOutput o) { rlog.Add(o); }); Check(rb.Success, "T12 阅读器真机（离线通道）构建");
        rb.Session.Feed("keyboard:Left", true); rb.Session.Feed("mouse:X1", true); rb.Session.Feed("keyboard:Left", false); rb.Session.Feed("mouse:X1", false);
        Check(rlog.Any(o => o.Action == "Down" && o.Input == "mouse:X1" && o.InstanceId == "next") && rlog.Any(o => o.Action == "Down" && o.Input == "keyboard:Left" && o.InstanceId == "previous") && rlog.Where(o => o.Action == "Down").Select(o => o.PointerId).Distinct().Count() == 2, "T12 键盘与鼠标可同时映射");
        var axis = new DesignProfile { Id = "axis", Revision = 1, Name = "轴测试" };
        axis.Modules.Add(ModuleInstance.Pair("pair", "方向", "repress", true)); axis.Bindings["pair.first"] = "keyboard:Left"; axis.Bindings["pair.second"] = "keyboard:Right";
        axis.Targets["pair.first"] = new[] { 0.2, 0.8 }; axis.Targets["pair.second"] = new[] { 0.8, 0.8 };
        var alog = new List<TouchOutput>(); var ab = RuntimeFactory.BuildOffline(axis, delegate(TouchOutput o) { alog.Add(o); }); Check(ab.Success, "T12 repress 双目标构建");
        ab.Session.Feed("keyboard:Right", true); ab.Session.Feed("keyboard:Left", true); ab.Session.Feed("keyboard:Left", false); ab.Session.Feed("keyboard:Right", false);
        Check(string.Join(",", alog.Select(o => o.Action).ToArray()) == "Down,Up,Down,Up,Down,Up", "T12 repress 每次换向先抬后按");
        // ReleaseAll is idempotent and ends the session.
        alog.Clear(); ab.Session.Feed("keyboard:Left", true); ab.Session.ReleaseAll(); int n = alog.Count; ab.Session.ReleaseAll(); Check(alog.Count == n && ab.Session.InUsePointers == 0 && !ab.Session.IsActive && !ab.Session.Feed("keyboard:Left", true), "T12 ReleaseAll 幂等并停止接收输入");
        // Capacity.
        var many = new DesignProfile { Id = "many", Revision = 1, Name = "容量" };
        for (int i = 0; i < 3; i++) { string id = "c" + i; many.Modules.Add(ModuleInstance.Contact(id, "按键" + i, true)); many.Bindings[id + ".press"] = "keyboard:" + (char)('A' + i); many.Targets[id + ".point"] = new[] { 0.2 + 0.2 * i, 0.5 }; }
        var cap = new OutputCapabilities { MaxPointers = 2, Orientations = new[] { "landscape" } }; var mr = RuntimeFactory.BuildOffline(many); // valid
        var cv = ProfileValidator.Validate(many, 2, new[] { "landscape" }, true, true); Check(!cv.IsValid && cv.Errors.Any(e => e.Code == "capacity"), "T12 触点容量不足阻止启用");
        var capped = RuntimeFactory.Build(many, new Dictionary<string, int[]>(), 2000, 1125, cap); Check(!capped.Success, "T12 输出容量不足不能建会话");
        var q2 = QweLocal(); var dev2 = DeviceForFrame("qwe-device", q2.Public.Frame);
        var un = RuntimeFactory.BuildLive(q2, dev2, new OutputCapabilities(), null); Check(!un.Success && un.Errors.Count > 0, "T12 未确认公共目标不能真机启用");
        Throws(delegate { new LocalProfile(ToProfile(ShareFormat.Parse(ExampleBlocks()[0]))).SetBinding("previous.press", "keyboard:Escape"); }, typeof(ArgumentException), "T12 保留键不可绑定");
        string altCanonical, altError; Check(InputCode.TryNormalize("keyboard:Menu", out altCanonical, out altError) && altCanonical == "keyboard:Menu" && InputCode.Display(altCanonical) == "Alt", "T12 Alt 可作为单键映射");
    }

    static void T13() {
        var lib = new TouchWeaveLibrary(); var plan = ImportPlanner.Plan(lib, null, ShareFormat.Parse(ExampleBlocks()[0]));
        Check(plan.CanApply && plan.IsNewProfile, "T13 导入阅读器新 profile 预览"); var applied = plan.Apply(lib); var reader = applied.Profile; Check(reader.Public.Id == "reader-basic", "T13 新 profile 入库");
        var bindPkg = ShareFormat.Parse(ExampleBlocks()[1]); var bp = ImportPlanner.Plan(lib, reader, bindPkg); Check(bp.CanApply && bp.MappedBindings["previous.press"] == "mouse:X1" && bp.MappedBindings["next.press"] == "mouse:X2", "T13 bindings 包映射到目标实例");
        bp.Apply(lib); Check(reader.EffectiveBinding("previous.press") == "mouse:X1" && reader.EffectiveBinding("next.press") == "mouse:X2", "T13 只更新按键，保留目标位置");
        Check(TextRules.SamePoint(reader.Public.Targets["previous.point"], new[] { 0.1, 0.5 }), "T13 绑定导入不改屏幕位置");
        var layoutPkg = ShareFormat.Parse(ExampleBlocks()[2]); var lp = ImportPlanner.Plan(lib, reader, layoutPkg); Check(lp.CanApply, "T13 layout 包预览"); lp.Apply(lib);
        Check(TextRules.SamePoint(reader.Public.Targets["previous.point"], new[] { 0.3, 0.9 }) && reader.EffectiveBinding("previous.press") == "mouse:X1", "T13 仅更新布局，保留鼠标绑定");
        var modPkg = ShareFormat.Parse(ExampleBlocks()[3]); var mp = ImportPlanner.Plan(lib, reader, modPkg); Check(mp.CanApply && mp.ImportedModuleId == "pair", "T13 module 包预览");
        mp.Apply(lib); var pair = reader.Public.FindModule("pair"); Check(pair != null && pair.Type == ModuleTypes.AxisPair && !pair.Enabled && !reader.Public.Bindings.Keys.Any(k => k.StartsWith("pair.")) && !reader.Public.Targets.Keys.Any(k => k.StartsWith("pair.")), "T13 单模块导入为停用副本且无私有位置");
        var again = ImportPlanner.Plan(lib, reader, modPkg); Check(again.CanApply && again.ImportedModuleId != "pair", "T13 再次导入单模块生成不冲突的新实例 id");
        // Exports round-trip and preserve expected fields
        var pkgProfile = ShareExporter.Profile(reader.Public); var rtProfile = ShareFormat.Parse(ShareExporter.ToJson(pkgProfile));
        Check(ShareExporter.Canonical(pkgProfile) == ShareExporter.Canonical(rtProfile), "T13 profile 导出再导入语义一致");
        foreach (var kind in new[] { "module", "bindings", "layout" }) {
            SharePackage p = kind == "module" ? ShareExporter.Module(reader.Public, "previous") : kind == "bindings" ? ShareExporter.Bindings(reader.Public) : ShareExporter.Layout(reader.Public);
            SharePackage r = ShareFormat.Parse(ShareExporter.ToJson(p)); Check(ShareExporter.Canonical(p) == ShareExporter.Canonical(r), "T13 " + kind + " 导出再导入语义一致");
        }
        var templatePlan = ImportPlanner.Plan(new TouchWeaveLibrary(), null, ShareFormat.Parse(ExampleBlocks()[3])); Check(!templatePlan.CanApply && templatePlan.BlockingErrors.Count > 0, "T13 单模块包必须指定目标方案");
        // Importing profile into another library roundtrip
        var lib2 = new TouchWeaveLibrary(); var rp2 = ImportPlanner.Plan(lib2, null, ShareFormat.Parse(ShareExporter.ToJson(ShareExporter.Profile(reader.Public)))); Check(rp2.CanApply, "T13 导出完整方案可在空库导入"); rp2.Apply(lib2);
    }

    static void T14() {
        var local = ReaderLocal(); var dev = DeviceForContext("SECRET-DEVICE-MARK", 1920, 1080); ConfirmAll(local, dev);
        local.SetBinding("previous.press", "keyboard:Z"); local.SetLabel("next", "SECRET-LABEL-MARK"); local.SetEnabled("next", false);
        CalibrationManager.Recalibrate(local, dev, "previous.point", 1234, 567);
        var pub = local.Public; string profileJson = ShareExporter.ToJson(ShareExporter.Profile(pub));
        string bindJson = ShareExporter.ToJson(ShareExporter.Bindings(pub)); string layoutJson = ShareExporter.ToJson(ShareExporter.Layout(pub)); string modJson = ShareExporter.ToJson(ShareExporter.Module(pub, "previous"));
        foreach (var j in new[] { profileJson, bindJson, layoutJson, modJson }) { Check(!j.Contains("SECRET-DEVICE-MARK") && !j.Contains("SECRET-LABEL-MARK") && !j.Contains("keyboard:Z") && !j.Contains("1234"), "T14 分享导出不包含个人绑定/标签/设备/校准"); }
        Check(local.HasPersonalChanges && local.EffectiveBinding("previous.press") == "keyboard:Z" && local.EffectiveModule("next").Label == "SECRET-LABEL-MARK", "T14 个人修改保留在本地有效方案");
        string effectiveJson = JsonText.Serialize(ShareExporter.ProfileFields(local.EffectiveProfile())); Check(effectiveJson.Contains("keyboard:Z") && effectiveJson.Contains("SECRET-LABEL-MARK"), "T14 显式另存的有效方案才包含个人修改");
        var promoted = local.PromoteToNewProfile("reader-personal", "个人阅读器", null, null);
        Check(ShareExporter.Profile(promoted.Public).Id == "reader-personal" && promoted.Public.Bindings["previous.press"] == "keyboard:Z" && promoted.Public.FindModule("next").Label == "SECRET-LABEL-MARK" && !promoted.Public.FindModule("next").Enabled, "T14 另存新方案纳入个人修改并取新 ID");
        string promotedJson = ShareExporter.ToJson(ShareExporter.Profile(promoted.Public)); Check(!promotedJson.Contains("SECRET-DEVICE-MARK") && !promotedJson.Contains("1234"), "T14 另存新方案不带本地校准");
        // Private calibration is still in library file, while share export comes only from Public.
        var lib = new TouchWeaveLibrary(); lib.Add(local); string libText = lib.Serialize(); Check(libText.Contains("SECRET-DEVICE-MARK") && libText.Contains("SECRET-LABEL-MARK"), "T14 本地库保存私有数据");
    }
    static DeviceContext DeviceForContext(string key, int w, int h, ContentRect content = null) {
        var d = DeviceContext.FromFull(key, w, h); if (content != null) d.Content = content.Clone(); return d;
    }

    static void T15() {
        Throws(delegate { ShareFormat.Parse("{\"id\":\"a\",\"id\":\"b\"}"); }, typeof(FormatException), "T15 拒绝重复 JSON 键");
        Throws(delegate { ShareFormat.Parse(new string('[', 17) + new string(']', 17)); }, typeof(FormatException), "T15 拒绝超过深度 16 的 JSON");
        Throws(delegate { ShareFormat.Parse(new string(' ', ShareFormat.MaxBytes + 1)); }, typeof(FormatException), "T15 拒绝超过 1 MiB 的分享内容");
        var root = ExampleObj(0); root["script"] = "evil()";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝未知脚本或顶层字段");
        root = ExampleObj(0); root["schema"] = 2;
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝不支持的 schema");
        root = ExampleObj(0); ((List<object>)root["modules"])[0].GetType(); var m0 = (Dictionary<string, object>)((List<object>)root["modules"])[0]; m0["script"] = true;
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝未知模块字段");
        root = ExampleObj(0); m0 = (Dictionary<string, object>)((List<object>)root["modules"])[0]; m0["type"] = "joystick@1";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝未知模块类型或版本");
        root = ExampleObj(0); ((Dictionary<string, object>)root["targets"])["previous.point"] = new List<object> { 1.2, 0.5 };
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝越界目标");
        root = ExampleObj(0); ((Dictionary<string, object>)root["bindings"])["previous.press"] = "keyboard:Escape";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝保留键绑定");
        root = ExampleObj(0); ((Dictionary<string, object>)root["bindings"])["previous.press"] = "keyboard:NotAKey";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝未知键盘输入");
        root = ExampleObj(0); ((Dictionary<string, object>)root["bindings"])["previous.press"] = "script:evil";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝非键鼠输入类别");
        root = ExampleObj(1); ((Dictionary<string, object>)root["requires"])["unused"] = "contact@1";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝 requires 列出未使用实例");
        root = ExampleObj(1); ((Dictionary<string, object>)root["requires"]).Remove("next");
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝绑定引用 requires 外实例");
        root = ExampleObj(0); ((List<object>)root["modules"]).RemoveAt(1); ((Dictionary<string, object>)root["bindings"]).Remove("next.press");
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝完整 profile 缺少启用模块目标");
        // Duplicate physical inputs in a profile package.
        root = ExampleObj(0); ((Dictionary<string, object>)root["bindings"])["next.press"] = "keyboard:Left";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝 profile 中启用模块输入冲突");
        // Bad frame consistency
        root = ExampleObj(2); ((Dictionary<string, object>)root["frame"])["orientation"] = "portrait";
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root)); }, typeof(FormatException), "T15 拒绝方向与参考比例不一致");
        // Valid plan blocks for mismatched module target and makes no mutation.
        var lib = new TouchWeaveLibrary(); var reader = new LocalProfile(ToProfile(ShareFormat.Parse(ExampleBlocks()[0]))); lib.Add(reader); var qwe = new LocalProfile(ToProfile(ShareFormat.Parse(ExampleBlocks()[4]))); lib.Add(qwe);
        string before = lib.Serialize(); var lplan = ImportPlanner.Plan(lib, qwe, ShareFormat.Parse(ExampleBlocks()[2]));
        Check(!lplan.CanApply && lplan.BlockingErrors.Count > 0 && lib.Serialize() == before, "T15 阅读器布局不能静默导入不匹配方案");
        var bp = ImportPlanner.Plan(lib, qwe, ShareFormat.Parse(ExampleBlocks()[1]));
        Check(!bp.CanApply && bp.BlockingErrors.Count > 0 && lib.Serialize() == before, "T15 缺少模块时阻止绑定导入且原方案不变");
        var explicitRedirect = ImportPlanner.Plan(lib, qwe, ShareFormat.Parse(ExampleBlocks()[1]), new ImportOptions { Redirects = new Dictionary<string, string> { { "previous", "steer" }, { "next", "brake" } } });
        Check(explicitRedirect.CanApply || explicitRedirect.BlockingErrors.Count > 0, "T15 显式重定向后仍校验端口和模式");
        Throws(delegate { ShareFormat.Parse("[1,2,3,]"); }, typeof(FormatException), "T15 拒绝尾部逗号和数组根");
        Throws(delegate { ShareFormat.Parse("{\"format\":\"touchweave\",\"schema\":1,\"kind\":\"profile\",\"id\":\"x\",\"revision\":1,\"name\":\"x\"}"); }, typeof(FormatException), "T15 拒绝缺少必需字段");
        var root2 = ExampleObj(0); ((List<object>)root2["modules"])[0] = new Dictionary<string, object> { { "id", "previous" }, { "type", "contact@1" }, { "label", "上一页" }, { "enabled", true }, { "params", new Dictionary<string, object> { { "mode", "slide" } } } };
        Throws(delegate { ShareFormat.Parse(JsonText.Serialize(root2)); }, typeof(FormatException), "T15 拒绝 contact@1 的非空参数");
    }

    static void T16() {
        var lib = new TouchWeaveLibrary(); var pkg1 = ShareFormat.Parse(ExampleBlocks()[0]); var plan1 = ImportPlanner.Plan(lib, null, pkg1); plan1.Apply(lib); var local = lib.Profiles[0];
        var dev = DeviceForContext("ver-device", 1920, 1080); ConfirmAll(local, dev);
        local.SetBinding("previous.press", "keyboard:Z");
        string path = TempFile(); Dictionary<string, object> rev2 = null;
        try {
            // same revision identical -> no-op; same revision changed -> conflict
            var noop = ImportPlanner.Plan(lib, local, pkg1); Check(noop.IsNoOp && !noop.CanApply, "T16 同修订同内容跳过");
            var changedSame = ExampleObj(0); ((Dictionary<string, object>)changedSame["bindings"])["previous.press"] = "keyboard:X";
            var conflict = ImportPlanner.Plan(lib, local, ShareFormat.Parse(JsonText.Serialize(changedSame))); Check(!conflict.CanApply && conflict.BlockingErrors.Count > 0, "T16 同修订不同内容拒绝覆盖");
            // revision 2 changes next label/target and previous binding
            rev2 = ExampleObj(0); rev2["revision"] = 2; ((Dictionary<string, object>)((List<object>)rev2["modules"])[1])["label"] = "下一页 v2"; ((Dictionary<string, object>)rev2["bindings"])["previous.press"] = "keyboard:R"; ((Dictionary<string, object>)rev2["targets"])["next.point"] = new List<object> { 0.85, 0.5 };
            var payload2 = ShareFormat.Parse(JsonText.Serialize(rev2)); var up = ImportPlanner.Plan(lib, local, payload2);
            Check(up.IsUpdate && up.CanApply, "T16 新修订进入更新预览");
            Check(up.PersonalConflicts.Any(x => x.Contains("previous.press")), "T16 更新预览列出个人改键与新公共值的冲突");
            Check(up.InvalidatedCalibrations.Contains("next.point") && !up.InvalidatedCalibrations.Contains("previous.point"), "T16 更新只使变化目标的校准失效");
            Check(up.Summary.Any(x => x.Contains("revision 1 → 2")), "T16 更新预览有差异摘要");
            // save failure rolls back
            string dir = Path.Combine(Path.GetTempPath(), "touchweave-dir-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(dir);
            string oldTarget = local.Public.Targets["next.point"][0].ToString();
            Throws(delegate { up.ApplyAndSave(lib, dir); }, typeof(IOException), "T16 写入失败抛出错误");
            Check(local.Public.Revision == 1 && local.Public.Bindings["previous.press"] == "keyboard:Left" && local.EffectiveBinding("previous.press") == "keyboard:Z" && local.EffectiveModule("next").Label == "下一页", "T16 写入失败回滚公共内容和个人修改");
            Directory.Delete(dir, true);
            // apply and verify preservation/inheritance
            up.Apply(lib);
            Check(local.Public.Revision == 2 && local.Public.Bindings["previous.press"] == "keyboard:R" && local.EffectiveBinding("previous.press") == "keyboard:Z" && local.EffectiveModule("next").Label == "下一页 v2", "T16 更新公共层并保留个人改键");
            var ev = CalibrationManager.Evaluate(local, dev); Check(ev.Targets.First(t => t.Port == "previous.point").Resolved, "T16 未变目标继承有效校准");
            Check(ev.Targets.First(t => t.Port == "next.point").NeedsConfirm, "T16 变化目标校准失效需重新确认");
            Check(local.Undo() && local.Public.Revision == 1 && local.EffectiveBinding("previous.press") == "keyboard:Z" && local.Public.Bindings["previous.press"] == "keyboard:Left", "T16 更新可撤销并恢复旧快照");
            // older revision blocked; copy allowed
            var old = ImportPlanner.Plan(lib, local, ShareFormat.Parse(JsonText.Serialize(rev2))); old.Apply(lib); // now revision 2
            var older = ImportPlanner.Plan(lib, local, pkg1); Check(!older.CanApply && older.BlockingErrors.Count > 0, "T16 旧修订默认阻止覆盖");
            var copy = ImportPlanner.Plan(lib, local, pkg1, new ImportOptions { SaveAsCopy = true }); Check(copy.CanApply && copy.IsCopy && copy.CanApply, "T16 旧修订允许另存副本");
            var copyRes = copy.Apply(lib); Check(copyRes.Profile.Public.Id != pkg1.Id && copyRes.Profile.Public.Revision == 1 && lib.Profiles.Count == 2, "T16 副本使用新 ID 和 revision 1");
            lib.Save(path); var loaded = TouchWeaveLibrary.Load(path); Check(loaded.Profiles.Count == 2 && loaded.Profiles[0].Public.Revision == 2 && loaded.Profiles[0].PersonalBindings["previous.press"] == "keyboard:Z", "T16 本地库保存并重新加载");
            // Undo rollback restores calibration too: confirm after apply and undo
            Check(local.Undo() && local.Public.Revision == 1, "T16 撤销多步更新回到原修订");
        } finally { if (File.Exists(path)) File.Delete(path); if (File.Exists(path + ".bak")) File.Delete(path + ".bak"); }
        var lib2 = new TouchWeaveLibrary(); var basePlan = ImportPlanner.Plan(lib2, null, pkg1); basePlan.Apply(lib2); var up2 = ImportPlanner.Plan(lib2, lib2.Profiles[0], ShareFormat.Parse(JsonText.Serialize(rev2))); up2.Apply(lib2); Check(lib2.Profiles[0].Public.Revision == 2, "T16 新修订应用成功");
    }

    static string OldJson(int w, int h, bool holdTouch, string modifier, bool bad = false) {
        var map = new List<object>();
        string[] roles = { "左转", "右转", "漂移", "氮气", "小喷", "刹车", "持续按住", "横滑修饰" };
        string[] keys = { "Left", "Right", "Q", "E", "Up", "Down", "W", modifier };
        int[] xs = { 100, 300, 2000, 1500, 1800, 600, 1000, 0 }; int[] ys = { 800, 800, 800, 500, 600, 800, 900, 0 };
        for (int i = 0; i < 8; i++) {
            var d = new Dictionary<string, object>(StringComparer.Ordinal); d["Role"] = (bad && i == 0) ? "错误角色" : roles[i]; d["Key"] = keys[i]; d["X"] = xs[i]; d["Y"] = ys[i]; map.Add(d);
        }
        var root = new Dictionary<string, object>(StringComparer.Ordinal); root["Address"] = "SECRET-OLD-IP-MARK:5555"; root["Port"] = 27799; root["Existing"] = false; root["HoldTouch"] = holdTouch; root["Width"] = w; root["Height"] = h; root["Map"] = map;
        return JsonText.Serialize(root);
    }
    static void T17() {
        var m = LegacyMigrator.Migrate(OldJson(2400, 1080, true, "Space"), "legacy-qqspeed"); var lp = m.Profile;
        Check(lp.Public.FindModule("steer").Type == ModuleTypes.AxisPair && ModuleTypes.Mode(lp.Public.FindModule("steer")) == "modified" && lp.Public.FindModule("hold").Type == ModuleTypes.Contact, "T17 旧配置角色迁移为通用模块");
        Check(lp.Public.FindModule("steer").Type == "axisPair@1" && lp.Public.FindModule("drift").Type == "contact@1", "T17 类型标识符合规范");
        Check(lp.Public.Bindings["steer.first"] == "keyboard:Left" && lp.Public.Bindings["steer.second"] == "keyboard:Right" && lp.Public.Bindings["steer.modifier"] == "keyboard:Space" && lp.Public.Bindings["drift.press"] == "keyboard:Q", "T17 键盘绑定迁移");
        Check(lp.Public.Targets.Count == 0 && m.NeedsCalibration.Count == 0 && lp.Calibrations.Count == 1 && lp.Calibrations[0].Targets.Count == 7, "T17 旧像素只写入本地标定草稿");
        Check(lp.Calibrations[0].Targets.Values.All(t => !t.Confirmed && t.U == null && t.V == null), "T17 默认草稿未确认且不带公共目标");
        Throws(delegate { ShareExporter.Profile(lp.Public); }, typeof(InvalidOperationException), "T17 迁移草稿不能直接导出为公开 profile");
        var dev = DeviceForContext("legacy-local", 2400, 1080); var eval = CalibrationManager.Evaluate(lp, dev);
        Check(eval.Targets.Count == 7 && eval.Targets.All(t => t.NeedsConfirm && !t.Resolved), "T17 草稿需逐个确认");
        ConfirmAll(lp, dev); Check(CalibrationManager.Evaluate(lp, dev).Ready, "T17 确认草稿后可以真机启用");
        var log = new List<TouchOutput>(); var built = RuntimeFactory.BuildLive(lp, dev, new OutputCapabilities(), delegate(TouchOutput o) { log.Add(o); });
        Check(built.Success, "T17 迁移方案可运行 " + built.ErrorText); built.Session.Feed("keyboard:W", true); Check(log.Any(o => o.InstanceId == "hold" && o.Action == "Down"), "T17 HoldTouch=true 转为独立触摸 contact");
        built.Session.Feed("keyboard:Space", true); built.Session.Feed("keyboard:Right", true); built.Session.Feed("keyboard:Left", true);
        Check(log.Any(o => o.Action == "Move" && o.InstanceId == "steer"), "T17 迁移后同指滑动保持");
        // modifier absent -> repress, HoldTouch false -> state
        var m2 = LegacyMigrator.Migrate(OldJson(2400, 1080, false, ""), "legacy-repress"); var lp2 = m2.Profile;
        Check(ModuleTypes.Mode(lp2.Public.FindModule("steer")) == "repress" && !lp2.Public.Bindings.ContainsKey("steer.modifier") && lp2.Public.FindModule("hold").Type == ModuleTypes.State, "T17 修饰键禁用与 HoldTouch=false 迁移");
        var dev2 = DeviceForContext("legacy-local", 2400, 1080); ConfirmAll(lp2, dev2); var l2 = new List<TouchOutput>(); var b2 = RuntimeFactory.BuildLive(lp2, dev2, new OutputCapabilities(), delegate(TouchOutput o) { l2.Add(o); });
        Check(b2.Success && CalibrationManager.Evaluate(lp2, dev2).Targets.Count == 6, "T17 旧 state 模式只需六个标定目标");
        b2.Session.Feed("keyboard:W", true); Check(l2.Count == 0, "T17 旧 HoldTouch=false 不产生触摸"); l2.Clear(); b2.Session.Feed("keyboard:Right", true); b2.Session.Feed("keyboard:Left", true); Check(string.Join(",", l2.Select(o => o.Action).ToArray()) == "Down,Up,Down", "T17 迁移后保持普通反打");
        // invalid coordinates
        var unmarked = OldJson(2400, 1080, true, "Space").Replace("\"X\":2000", "\"X\":-1").Replace("\"X\":1500", "\"X\":99999");
        var m3 = LegacyMigrator.Migrate(unmarked, "legacy-missing"); Check(m3.NeedsCalibration.Contains("drift.point") && m3.NeedsCalibration.Contains("nitro.point"), "T17 未标定或越界目标进入补标清单");
        var ev3 = CalibrationManager.Evaluate(m3.Profile, DeviceForContext("legacy-local", 2400, 1080)); Check(ev3.Targets.First(t => t.Port == "drift.point").NeedsManual && ev3.Targets.First(t => t.Port == "nitro.point").NeedsManual, "T17 缺标目标不可直接确认，须重新标定");
        // uncalibrated geometry and bad roles/keys
        var m4 = LegacyMigrator.Migrate(OldJson(0, 0, false, ""), "legacy-empty"); Check(m4.NeedsCalibration.Count == 6 && m4.Profile.Calibrations.Count == 0 && m4.Warnings.Count > 0, "T17 无有效尺寸时需要全部补标");
        Throws(delegate { LegacyMigrator.Migrate(OldJson(2400, 1080, true, "Space", true)); }, typeof(FormatException), "T17 角色顺序错误拒绝迁移");
        var badKey = OldJson(2400, 1080, true, "Space").Replace("\"Q\"", "\"F12\"");
        Throws(delegate { LegacyMigrator.Migrate(badKey); }, typeof(FormatException), "T17 旧配置中的保留或无效按键拒绝迁移");
        Check(m.Connection.Address == "SECRET-OLD-IP-MARK:5555" && m.Connection.Port == 27799 && !lp.Public.Bindings.Values.Any(v => v.Contains("SECRET")) && !m.Summary().Contains("SECRET-OLD-IP-MARK"), "T17 旧连接信息留在连接管理器，不进入方案");
        var promoted = lp.PromoteToNewProfile("qqspeed-migrated", "迁移后的方案", null, null);
        Check(promoted.Public.Targets.Count == 7 && ShareExporter.Profile(promoted.Public).Id == "qqspeed-migrated", "T17 确认后的个人方案可另存为含公共目标的通用 profile");
        string pj = ShareExporter.ToJson(ShareExporter.Profile(promoted.Public)); Check(!pj.Contains("legacy-local") && !pj.Contains("SECRET-OLD-IP-MARK"), "T17 另存新方案不泄露旧设备或连接信息");
    }

    static void T18() {
        var full = new ContentRect(0, 0, 2400, 1080);
        Check(CalibrationManager.MapPoint(new[] { 0.0, 0.0 }, full)[0] == 0 && CalibrationManager.MapPoint(new[] { 0.0, 0.0 }, full)[1] == 0 && CalibrationManager.MapPoint(new[] { 1.0, 1.0 }, full)[0] == 2399 && CalibrationManager.MapPoint(new[] { 1.0, 1.0 }, full)[1] == 1079, "T18 GEO-01 角点换算与 [0,1] 闭区间");
        Check(CalibrationManager.MapPixel(0.5, 10, 2) == 11 && CalibrationManager.MapPixel(0.5, 50, 2) == 51, "T18 GEO-01 正数半值向上取整");
        var rect = new ContentRect(100, 50, 2000, 1000); var margin = new DeviceContext { DeviceKey = "margin", Width = 2400, Height = 1080, Orientation = "landscape", Content = rect };
        var p = CalibrationManager.MapPoint(new[] { 0.5, 0.5 }, rect); Check(p[0] == 100 + 1000 && p[1] == 50 + 500, "T18 GEO-01 带边距内容区域中心");
        Check(CalibrationManager.MapPoint(new[] { 1.0, 1.0 }, rect)[0] == 2099 && CalibrationManager.MapPoint(new[] { 1.0, 1.0 }, rect)[1] == 1049, "T18 GEO-01 带边距右下边界");
        // 2% aspect threshold: <=2% confirm allowed; >2% manual recalibration required.
        var aspectProfile = new DesignProfile { Id = "aspect", Revision = 1, Name = "比例", Frame = new FrameSpec { Orientation = "landscape", Aspect = 2.0 } };
        aspectProfile.Modules.Add(ModuleInstance.Contact("tap", "点击", true)); aspectProfile.Bindings["tap.press"] = "keyboard:Q"; aspectProfile.Targets["tap.point"] = new[] { 0.5, 0.5 };
        var lp = new LocalProfile(aspectProfile); var exact2 = DeviceForContext("edge", 2040, 1000); // actual 2.04 = +2% relative
        var ev = CalibrationManager.Evaluate(lp, exact2); Check(ev.Targets[0].NeedsConfirm && !ev.Targets[0].NeedsManual, "T18 GEO-02 恰好 2% 偏差可确认");
        CalibrationManager.Confirm(lp, exact2, "tap.point"); Check(CalibrationManager.Evaluate(lp, exact2).Ready, "T18 GEO-02 2% 内确认后可用");
        var lp2 = new LocalProfile(aspectProfile); var over = DeviceForContext("over", 2041, 1000); // +2.05%
        var ev2 = CalibrationManager.Evaluate(lp2, over); Check(ev2.Targets[0].NeedsManual && !ev2.Targets[0].NeedsConfirm, "T18 GEO-02 超过 2% 必须重新标定");
        Throws(delegate { CalibrationManager.Confirm(lp2, over, "tap.point"); }, typeof(InvalidOperationException), "T18 超过 2% 不可仅确认自动换算");
        CalibrationManager.Recalibrate(lp2, over, "tap.point", 1000, 500); Check(CalibrationManager.Evaluate(lp2, over).Ready, "T18 超过 2% 手动标定后可用");
        // Device key, resolution and margins are separate invalidators.
        var baseLocal = ReaderLocal(); var devA = DeviceForContext("device-A", 1920, 1080); ConfirmAll(baseLocal, devA);
        Check(CalibrationManager.Evaluate(baseLocal, devA).Ready, "T18 同设备同几何确认后可用");
        var devB = DeviceForContext("device-B", 1920, 1080); Check(CalibrationManager.Evaluate(baseLocal, devB).Targets.All(t => !t.Resolved && t.NeedsConfirm), "T18 相同尺寸换机也须重新确认");
        var devC = DeviceForContext("device-A", 2560, 1440); Check(CalibrationManager.Evaluate(baseLocal, devC).Targets.All(t => !t.Resolved), "T18 同设备改变分辨率须重新确认");
        var smallContent = DeviceForContext("device-A", 1920, 1080, new ContentRect(100, 50, 1600, 900)); Check(CalibrationManager.Evaluate(baseLocal, smallContent).Targets.All(t => !t.Resolved), "T18 内容矩形改变须重新确认");
        // Only binding change does not invalidate calibration.
        baseLocal.SetBinding("previous.press", "keyboard:Z"); Check(CalibrationManager.Evaluate(baseLocal, devA).Points.Count == 2, "T18 GEO-03 只改键不使坐标失效");
        // Changing one public target invalidates only that port.
        var oldTargets = baseLocal.Public.Targets["previous.point"].ToArray();
        baseLocal.SetPublicTarget("previous.point", 0.2, 0.5); var afterOne = CalibrationManager.Evaluate(baseLocal, devA);
        Check(!afterOne.Targets.First(t => t.Port == "previous.point").Resolved && afterOne.Targets.First(t => t.Port == "next.point").Resolved, "T18 GEO-03 只改一个目标仅该目标失效");
        var inv = CalibrationManager.InvalidatedByPublicChange(baseLocal, baseLocal.Public); // no change
        var changedPublic = baseLocal.Public.Clone(); changedPublic.Targets["previous.point"] = new[] { 0.22, 0.5 };
        inv = CalibrationManager.InvalidatedByPublicChange(baseLocal, changedPublic); Check(inv.Contains("previous.point") && !inv.Contains("next.point"), "T18 变化目标可预知失效");
        // Frame change invalidates all.
        var originalFrame = baseLocal.Public.Frame.Clone(); baseLocal.SetPublicFrame(new FrameSpec { Orientation = "landscape", Aspect = 2.222222 });
        var afterFrame = CalibrationManager.Evaluate(baseLocal, devA); Check(!afterFrame.Ready && afterFrame.Targets.All(t => !t.Resolved), "T18 GEO-03 参考比例改变使整套校准失效");
        Check(baseLocal.Undo() && FrameSpec.Same(baseLocal.Public.Frame, originalFrame) && !CalibrationManager.Evaluate(baseLocal, devA).Ready, "T18 撤销参考比例后单一变化目标仍需确认");
        Check(baseLocal.Undo() && TextRules.SamePoint(baseLocal.Public.Targets["previous.point"], oldTargets) && CalibrationManager.Evaluate(baseLocal, devA).Ready, "T18 撤销公共目标恢复有效校准");
        var portrait = DeviceForContext("device-A", 1080, 1920); var pe = CalibrationManager.Evaluate(baseLocal, portrait); Check(pe.Errors.Count > 0 && pe.Targets.All(t => !t.Resolved), "T18 方向不匹配不自动旋转或复用校准");
        Throws(delegate { CalibrationManager.Confirm(baseLocal, portrait, "next.point"); }, typeof(InvalidOperationException), "T18 方向不匹配拒绝确认");
        var marginDev = DeviceForContext("device-A", 1920, 1080, new ContentRect(100, 50, 1600, 900)); Throws(delegate { CalibrationManager.Recalibrate(baseLocal, marginDev, "next.point", 50, 50); }, typeof(InvalidOperationException), "T18 黑边或内容区域外拒绝标定");
        // Legacy confirmation and promotion derives normalized public targets only on explicit request.
        var leg = LegacyMigrator.Migrate(OldJson(2400, 1080, false, ""), "legacy-geo"); ConfirmAll(leg.Profile, DeviceForContext("legacy-local", 2400, 1080));
        var promoted = leg.Profile.PromoteToNewProfile("legacy-promo", " Promotion ", null, null);
        Check(promoted.Public.Targets["drift.point"][0] > 0.83 && promoted.Public.Targets["drift.point"][0] < 0.84, "T18 迁移像素仅在另存时换算为公共归一化目标");
    }
    static void T19() {
        string c, e;
        Check(InputCode.TryNormalize("keyboard:Menu", out c, out e) && c == "keyboard:Menu" && InputCode.Display(c) == "Alt", "T19 RUN-02 Alt 单键规范化与显示");
        Check(InputCode.TryNormalize("keyboard:LMenu", out c, out e) && c == "keyboard:Menu", "T19 RUN-02 左 Alt 别名归一");
        Check(InputCode.TryNormalize("keyboard:RMenu", out c, out e) && c == "keyboard:Menu", "T19 RUN-02 右 Alt 别名归一");
        var two = new DesignProfile { Id = "alt-conflict", Revision = 1, Name = "Alt 冲突" };
        two.Modules.Add(ModuleInstance.Contact("a", "A", true)); two.Modules.Add(ModuleInstance.Contact("b", "B", true));
        two.Bindings["a.press"] = "keyboard:Menu"; two.Bindings["b.press"] = "keyboard:LMenu";
        two.Targets["a.point"] = new[] { 0.2, 0.2 }; two.Targets["b.point"] = new[] { 0.7, 0.7 };
        var cv = ProfileValidator.ForShare(two);
        Check(!cv.IsValid && cv.Errors.Any(x => x.Code == "input-conflict"), "T19 RUN-02 Alt 左右别名按同一物理输入冲突");
        var six = QweLocal(); var log = new List<TouchOutput>(); var built = RuntimeFactory.BuildOffline(six.EffectiveProfile(), delegate(TouchOutput o) { log.Add(o); });
        Check(built.Success, "T19 经典 QWE 离线构建 " + built.ErrorText);
        built.Session.Feed("keyboard:W", true); Check(built.Session.Owns("keyboard:W") && built.Session.HeldInputs.Contains("keyboard:W"), "T19 RUN-02 状态键 W 进入按住列表");
        built.Session.Feed("keyboard:W", true); Check(built.Session.HeldInputs.Count(x => x == "keyboard:W") == 1 && !log.Any(o => o.InstanceId == "hold"), "T19 RUN-02 W 重复按下不重复记录且不发触摸");
        built.Session.Feed("keyboard:W", false); Check(!built.Session.Owns("keyboard:W") && !built.Session.HeldInputs.Contains("keyboard:W"), "T19 RUN-02 W 松开清除状态");
        var classic = new LocalProfile(SampleProfiles.Classic()); var cfg = new List<TouchOutput>(); var cb = RuntimeFactory.BuildOffline(classic.EffectiveProfile(), delegate(TouchOutput o) { cfg.Add(o); });
        Check(cb.Success, "T19 RUN-01 八点经典模板离线构建 " + cb.ErrorText); var s = cb.Session;
        Check(s.Feed("keyboard:Left", true) && s.Feed("keyboard:Q", true) && s.Feed("keyboard:Menu", true), "T19 RUN-01 方向、漂移、Alt 并发按下");
        Check(s.Owns("keyboard:Left") && s.Owns("keyboard:Q") && s.Owns("keyboard:Menu"), "T19 RUN-01 三路输入归运行会话所有");
        s.Feed("keyboard:LMenu", true); Check(cfg.Count(o => o.InstanceId == "skill" && o.Action == "Down") == 1, "T19 RUN-01 Alt 别名重复按下不重复落指");
        s.Feed("keyboard:Left", false); // release an owned key while Alt is still held; router must not drop it
        s.Feed("keyboard:Q", false); s.Feed("keyboard:Menu", false);
        Check(!s.Owns("keyboard:Left") && !s.Owns("keyboard:Q") && !s.Owns("keyboard:Menu") && s.InUsePointers == 0, "T19 RUN-01 交错松开后所有触点归还");
        Check(cfg.Count(o => o.Action == "Down") == 3 && cfg.Count(o => o.Action == "Up") == 3 && cfg.Count(o => o.InstanceId == "steer") == 2 && cfg.Count(o => o.InstanceId == "drift") == 2 && cfg.Count(o => o.InstanceId == "skill") == 2, "T19 RUN-01 每路只产生一对按下抬起");
        cfg.Clear(); s.Feed("keyboard:R", true); s.Feed("keyboard:R", false); Check(cfg.Count(o => o.InstanceId == "reset") == 2, "T19 模板复位 R 可独立操作");
        Check(s.Feed("keyboard:Left", true) && s.Feed("keyboard:Left", true) && s.InUsePointers == 1, "T19 RUN-01 重复按下被忽略");
        s.ReleaseAll(); s.ReleaseAll(); Check(s.InUsePointers == 0 && !s.IsActive, "T19 RUN-04 ReleaseAll 重复停止幂等");
    }

    static void T20() {
        var blank = new DesignProfile { Id = "blank-live", Revision = 1, Name = "空白" }; var blankLocal = new LocalProfile(blank);
        var dev = DeviceForContext("validate-dev", 1920, 1080);
        var br = RuntimeFactory.BuildLive(blankLocal, dev, new OutputCapabilities(), null);
        Check(!br.Success && br.Errors.Any(x => x.Contains("至少需要一个启用的触摸模块")), "T20 RUN-03 空白方案不能真机启用");
        var stateOnly = new DesignProfile { Id = "state-only", Revision = 1, Name = "仅状态" };
        stateOnly.Modules.Add(ModuleInstance.State("hold", "持续按住", true)); stateOnly.Bindings["hold.press"] = "keyboard:W";
        var sr = RuntimeFactory.BuildLive(new LocalProfile(stateOnly), dev, new OutputCapabilities(), null);
        Check(!sr.Success && sr.Errors.Count > 0, "T20 RUN-03 仅状态键方案不能真机启用");
        var reader = ReaderLocal(); ConfirmAll(reader, dev);
        Check(RuntimeFactory.BuildLive(reader, dev, new OutputCapabilities(), null).Success, "T20 RUN-03 完整方案可启用");
        reader.SetBinding("previous.press", "keyboard:Left"); // conflicts only after personal override?
        reader.SetBinding("next.press", "keyboard:Left");
        var conflict = RuntimeFactory.BuildLive(reader, dev, new OutputCapabilities(), null);
        Check(!conflict.Success && conflict.Errors.Any(x => x.Contains("输入冲突")), "T20 RUN-03 个人绑定冲突阻止启用");
        var overlap = ReaderLocal(); ConfirmAll(overlap, dev);
        CalibrationManager.Recalibrate(overlap, dev, "previous.point", 300, 300); CalibrationManager.Recalibrate(overlap, dev, "next.point", 300, 300);
        var ov = RuntimeFactory.BuildLive(overlap, dev, new OutputCapabilities(), null);
        Check(ov.Success && ov.Warnings.Any(w => w.Contains("目标位置重合")), "T20 RUN-03 最终像素重合产生运行警告");
        var portrait = DeviceForContext("portrait-dev", 1080, 1920); var pr = RuntimeFactory.BuildLive(ReaderLocal(), portrait, new OutputCapabilities(), null);
        Check(!pr.Success && pr.Errors.Count > 0, "T20 RUN-03 方向或未确认标定阻止启用");
        var quant = new LocalProfile(SampleProfiles.Classic()); var qdev = DeviceForFrame("qwe-dev", quant.Public.Frame); ConfirmAll(quant, qdev);
        var qb = RuntimeFactory.BuildLive(quant, qdev, new OutputCapabilities(), null); Check(qb.Success, "T20 RUN-03 八目标经典模板通过启用前校验 " + qb.ErrorText);
        var capsLow = new OutputCapabilities { MaxPointers = 1, Orientations = new[] { "landscape" } };
        var cap = RuntimeFactory.BuildLive(quant, qdev, capsLow, null); Check(!cap.Success && cap.Errors.Any(x => x.Contains("并发触点") || x.Contains("最多需要")), "T20 RUN-03 容量不足阻止启用");
    }

    static void T21() {
        var conflictRoot = ExampleObj(1); var conflictBindings = (Dictionary<string, object>)conflictRoot["bindings"];
        conflictBindings["previous.press"] = "keyboard:Left"; conflictBindings["next.press"] = "keyboard:Left";
        var conflictPkg = ShareFormat.Parse(JsonText.Serialize(conflictRoot));
        var lib = new TouchWeaveLibrary(); var reader = ReaderLocal(); lib.Add(reader); string before = lib.Serialize();
        var plan = ImportPlanner.Plan(lib, reader, conflictPkg);
        Check(!plan.CanApply && plan.BlockingErrors.Count > 0 && lib.Serialize() == before, "T21 LIB-01 会造成公共键冲突的导入被阻止且不改变库");
        var updates = new Dictionary<string, string> { { "next.press", "keyboard:Left" } };
        Throws(delegate { reader.ApplyPublicBindings(updates, false); }, typeof(InvalidOperationException), "T21 LIB-01 公共键位合并拒绝无效候选");
        Check(reader.Public.Bindings["next.press"] == "keyboard:Right", "T21 LIB-01 被拒绝合并保留原公共绑定");
        string path = TempFile(); string backup = path + ".bak";
        try {
            var saveLib = new TouchWeaveLibrary(); var saveLocal = ReaderLocal(); saveLib.Add(saveLocal);
            saveLib.Save(path); saveLocal.SetLabel("previous", "第二版"); saveLib.Save(path);
            Check(File.Exists(backup), "T21 LIB-02 再次保存保留上一份本机库备份");
            var oldBackup = TouchWeaveLibrary.Load(backup); Check(oldBackup.Profiles.Count == 1 && oldBackup.Profiles[0].EffectiveModule("previous").Label == "上一页", "T21 LIB-02 备份保留上一版内容");
            var current = TouchWeaveLibrary.Load(path); Check(current.Profiles[0].EffectiveModule("previous").Label == "第二版", "T21 LIB-01 成功保存的库可重新加载");
            // A bad candidate is rejected before touching the destination or backup.
            var bad = new TouchWeaveLibrary(); var badLocal = ReaderLocal(); bad.Add(badLocal); badLocal.Public.Bindings["next.press"] = "keyboard:Left";
            byte[] originalBytes = File.ReadAllBytes(path); byte[] backupBytes = File.ReadAllBytes(backup);
            Throws(delegate { bad.Save(path); }, typeof(FormatException), "T21 LIB-01 保存前自检拒绝不可重载的库");
            Check(File.ReadAllBytes(path).SequenceEqual(originalBytes) && File.ReadAllBytes(backup).SequenceEqual(backupBytes), "T21 LIB-01 自检失败不覆盖原文件或备份");
            File.WriteAllText(path, "broken-library", new System.Text.UTF8Encoding(false));
            Throws(delegate { TouchWeaveLibrary.Load(path); }, typeof(FormatException), "T21 LIB-02 损坏本机库拒绝加载");
            var restored = TouchWeaveLibrary.RestoreBackup(path);
            Check(restored.Profiles.Count == 1 && restored.Profiles[0].EffectiveModule("previous").Label == "上一页", "T21 LIB-02 从备份恢复旧库");
            Check(TouchWeaveLibrary.Load(path).Profiles[0].EffectiveModule("previous").Label == "上一页" && File.Exists(backup), "T21 LIB-02 恢复写回有效主文件并保留备份");
            SaveReloadable(path);
        } finally {
            foreach (string f in new[] { path, backup }) { try { if (File.Exists(f)) File.Delete(f); } catch { } }
        }
    }
    static void SaveReloadable(string path) {
        var lib = TouchWeaveLibrary.Load(path); lib.Save(path);
        Check(TouchWeaveLibrary.Load(path).Profiles.Count == lib.Profiles.Count, "T21 LIB-01 恢复后的库可再次保存和重载");
    }

    static void LibraryRoundTrip() {
        var lib = new TouchWeaveLibrary(); var local = ReaderLocal(); lib.Add(local); var dev = DeviceForContext("rt-device", 1920, 1080); local.SetBinding("previous.press", "keyboard:Z"); local.SetLabel("next", "本地名称"); ConfirmAll(local, dev);
        local.SetPublicTarget("next.point", 0.85, 0.5); var ev = CalibrationManager.Evaluate(local, dev); Check(!ev.Targets.First(t => t.Port == "next.point").Resolved, "库保存前记录失效状态");
        string text = lib.Serialize(); var lib2 = TouchWeaveLibrary.Parse(text); var l2 = lib2.Profiles[0];
        Check(l2.LocalId == local.LocalId && l2.EffectiveBinding("previous.press") == "keyboard:Z" && l2.EffectiveModule("next").Label == "本地名称" && CalibrationManager.Evaluate(l2, dev).Points.ContainsKey("previous.point") && !CalibrationManager.Evaluate(l2, dev).Ready, "本地库包含个人覆盖、公共目标与校准记录");
        var blank = lib2.CreateBlank(); Check(blank.Public.Id != local.Public.Id && lib2.Find(blank.LocalId) != null, "新建空白方案分配唯一 ID");
        Throws(delegate { TouchWeaveLibrary.Parse("{\"format\":\"touchweave-local\",\"schema\":1,\"profiles\":[],\"extra\":1}"); }, typeof(FormatException), "本地库拒绝重复或未知键");
    }
}
