using System;
using System.Collections.Generic;
using System.Linq;

public class ImportOptions {
    public bool SaveAsCopy = false;
    public bool OverwritePersonalBindings = false;
    public Dictionary<string, string> Redirects = new Dictionary<string, string>(StringComparer.Ordinal);
    public string PreferredNewId = null;
}
public class ImportApplyResult {
    public LocalProfile Profile;
    public bool Added;
    public bool Rollback(TouchWeaveLibrary library) {
        if (Profile == null) return false;
        if (Added) return library.Remove(Profile.LocalId);
        return Profile.Undo();
    }
}
public class ImportPlan {
    public SharePackage Package;
    public string Kind { get { return Package == null ? null : Package.Kind; } }
    public ImportOptions Options = new ImportOptions();
    public bool IsNoOp, IsNewProfile, IsUpdate, IsCopy;
    public string TargetLocalId, NewLocalId, NewPublicId, ImportedModuleId;
    public DesignProfile IncomingProfile;
    public ModuleInstance ImportedModule;
    public Dictionary<string, string> Mapping = new Dictionary<string, string>(StringComparer.Ordinal);
    public Dictionary<string, string> MappedBindings = new Dictionary<string, string>(StringComparer.Ordinal);
    public FrameSpec MappedFrame;
    public Dictionary<string, double[]> MappedTargets = new Dictionary<string, double[]>(StringComparer.Ordinal);
    public List<string> BlockingErrors = new List<string>();
    public List<string> Conflicts = new List<string>();
    public List<string> Warnings = new List<string>();
    public List<string> MaskedByPersonal = new List<string>();
    public List<string> InvalidatedCalibrations = new List<string>();
    public List<string> DroppedPersonal = new List<string>();
    public List<string> PersonalConflicts = new List<string>();
    public List<string> Summary = new List<string>();
    public bool CanApply { get { return !IsNoOp && BlockingErrors.Count == 0; } }
    public string FullText() {
        var s = new List<string>();
        s.Add("操作：" + Describe());
        if (Summary.Count > 0) { s.Add(""); s.Add("内容："); foreach (var x in Summary) s.Add("  " + x); }
        if (BlockingErrors.Count > 0) { s.Add(""); s.Add("阻止应用："); foreach (var x in BlockingErrors) s.Add("  " + x); }
        if (Conflicts.Count > 0) { s.Add(""); s.Add("键位冲突（应用后须重绑或停用）："); foreach (var x in Conflicts) s.Add("  " + x); }
        if (MaskedByPersonal.Count > 0) { s.Add(""); s.Add("被本机个人改键遮盖："); foreach (var x in MaskedByPersonal) s.Add("  " + x); }
        if (InvalidatedCalibrations.Count > 0) { s.Add(""); s.Add("将失效的本机校准："); foreach (var x in InvalidatedCalibrations) s.Add("  " + x); }
        if (DroppedPersonal.Count > 0) { s.Add(""); s.Add("将清理的已不存在个人设置："); foreach (var x in DroppedPersonal) s.Add("  " + x); }
        if (PersonalConflicts.Count > 0) { s.Add(""); s.Add("个人修改被保留并遮盖新公共值："); foreach (var x in PersonalConflicts) s.Add("  " + x); }
        if (Warnings.Count > 0) { s.Add(""); s.Add("提示："); foreach (var x in Warnings) s.Add("  " + x); }
        s.Add(""); s.Add(CanApply ? "无阻止项，确认后才会写入本地方案，不会自动启用输入。" : (IsNoOp ? "无变更，将跳过写入。" : "当前存在阻止项，不能应用。"));
        return string.Join("\n", s.ToArray());
    }
    public string Describe() {
        if (IsNoOp) return "重复导入相同内容，跳过";
        if (IsCopy) return "另存为本地副本";
        if (Kind == "profile" && IsNewProfile) return "导入为新本地方案";
        if (Kind == "profile" && IsUpdate) return "更新已有本地方案";
        if (Kind == "module") return "向目标方案添加停用模块副本";
        if (Kind == "bindings") return "向目标方案合并按键绑定";
        if (Kind == "layout") return "向目标方案合并屏幕布局";
        return "导入";
    }
    public ImportApplyResult Apply(TouchWeaveLibrary library) {
        if (!CanApply) throw new InvalidOperationException(BlockingErrors.Count > 0 ? string.Join("；", BlockingErrors.ToArray()) : "无可应用变更");
        if (Kind == "profile") {
            if (IsUpdate) {
                LocalProfile existing = library.Find(TargetLocalId); if (existing == null) throw new InvalidOperationException("目标方案不存在或已删除");
                existing.ApplyPublicProfile(IncomingProfile);
                return new ImportApplyResult { Profile = existing, Added = false };
            }
            var lp = new LocalProfile(IncomingProfile); lp.LocalId = NewLocalId; lp.Public.Id = NewPublicId;
            library.Add(lp); return new ImportApplyResult { Profile = lp, Added = true };
        }
        LocalProfile target = library.Find(TargetLocalId); if (target == null) throw new InvalidOperationException("目标方案不存在或已删除");
        if (Kind == "module") {
            ModuleInstance m = ImportedModule.Clone(); m.Id = ImportedModuleId; m.Enabled = false;
            target.AddModule(m); return new ImportApplyResult { Profile = target, Added = false };
        }
        if (Kind == "bindings") { target.ApplyPublicBindings(MappedBindings, Options.OverwritePersonalBindings); return new ImportApplyResult { Profile = target, Added = false }; }
        if (Kind == "layout") { target.ApplyPublicLayout(MappedFrame, MappedTargets); return new ImportApplyResult { Profile = target, Added = false }; }
        throw new InvalidOperationException("未知分享包类型");
    }
    public ImportApplyResult ApplyAndSave(TouchWeaveLibrary library, string libraryPath) {
        ImportApplyResult result = Apply(library);
        try { library.Save(libraryPath); return result; }
        catch { result.Rollback(library); throw; }
    }
}

public static class ImportPlanner {
    static DesignProfile ProfileFromPackage(SharePackage pkg) {
        var p = new DesignProfile { Id = pkg.Id, Revision = pkg.Revision, Name = pkg.Name, Author = pkg.Author, License = pkg.License, Frame = pkg.Frame.Clone() };
        foreach (var m in pkg.Modules) p.Modules.Add(m.Clone());
        foreach (var kv in pkg.Bindings) p.Bindings[kv.Key] = kv.Value;
        foreach (var kv in pkg.Targets) p.Targets[kv.Key] = new[] { kv.Value[0], kv.Value[1] };
        return p;
    }
    static string CanonicalProfile(DesignProfile p) {
        var d = ShareExporter.ProfileFields(p);
        var mods = new List<object>(p.Modules.Select(m => (object)ModuleObjectForCanonical(m)));
        mods.Sort((a, b) => string.CompareOrdinal((string)((Dictionary<string, object>)a)["id"], (string)((Dictionary<string, object>)b)["id"]));
        d["modules"] = mods;
        return JsonText.Canonical(d);
    }
    static Dictionary<string, object> ModuleObjectForCanonical(ModuleInstance m) {
        var d = new Dictionary<string, object>(StringComparer.Ordinal); d["id"] = m.Id; d["type"] = m.Type; d["label"] = m.Label; d["enabled"] = m.Enabled;
        var pd = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in m.Params) pd[kv.Key] = kv.Value; d["params"] = pd; return d;
    }
    static string CopyName(string name) {
        string s = name + " 副本"; return s.Length > 100 ? name.Substring(0, Math.Max(1, 100 - 3)) + " 副本" : s;
    }
    static void DiffProfiles(DesignProfile a, DesignProfile b, List<string> lines) {
        if (a.Name != b.Name) lines.Add("名称：" + a.Name + " → " + b.Name);
        if (a.Author != b.Author) lines.Add("作者声明变更");
        if (a.License != b.License) lines.Add("许可声明变更");
        if (!FrameSpec.Same(a.Frame, b.Frame)) lines.Add("参考画面：" + a.Frame.Orientation + " " + a.Frame.Aspect + " → " + b.Frame.Orientation + " " + b.Frame.Aspect);
        var am = new Dictionary<string, ModuleInstance>(StringComparer.Ordinal); foreach (var m in a.Modules) am[m.Id] = m;
        var bm = new Dictionary<string, ModuleInstance>(StringComparer.Ordinal); foreach (var m in b.Modules) bm[m.Id] = m;
        foreach (var id in bm.Keys.Where(id => !am.ContainsKey(id))) lines.Add("新增模块：" + id + " (" + bm[id].Type + ")");
        foreach (var id in am.Keys.Where(id => !bm.ContainsKey(id))) lines.Add("移除模块：" + id);
        foreach (var id in am.Keys.Where(id => bm.ContainsKey(id))) {
            ModuleInstance x = am[id], y = bm[id];
            if (x.Type != y.Type) lines.Add("模块类型：" + id + " " + x.Type + " → " + y.Type);
            if (x.Label != y.Label) lines.Add("公共名称：" + id + " " + x.Label + " → " + y.Label);
            if (x.Enabled != y.Enabled) lines.Add("公共启用状态：" + id + " " + x.Enabled + " → " + y.Enabled);
            if (CanonicalProfileParams(x) != CanonicalProfileParams(y)) lines.Add("模块参数：" + id);
        }
        foreach (var k in b.Bindings.Keys.Union(a.Bindings.Keys).OrderBy(x => x, StringComparer.Ordinal)) {
            string av = null, bv = null; a.Bindings.TryGetValue(k, out av); b.Bindings.TryGetValue(k, out bv);
            if (av != bv) lines.Add("公共绑定：" + k + " " + (av ?? "(无)") + " → " + (bv ?? "(无)"));
        }
        foreach (var k in b.Targets.Keys.Union(a.Targets.Keys).OrderBy(x => x, StringComparer.Ordinal)) {
            double[] av = null, bv = null; a.Targets.TryGetValue(k, out av); b.Targets.TryGetValue(k, out bv);
            if (!TextRules.SamePoint(av, bv)) lines.Add("公共目标：" + k + " " + PointText(av) + " → " + PointText(bv));
        }
    }
    static string PointText(double[] p) { return p == null ? "(无)" : "[" + p[0].ToString("0.######", System.Globalization.CultureInfo.InvariantCulture) + "," + p[1].ToString("0.######", System.Globalization.CultureInfo.InvariantCulture) + "]"; }
    static string CanonicalProfileParams(ModuleInstance m) {
        var d = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in m.Params) d[kv.Key] = kv.Value; return JsonText.Canonical(d);
    }
    static void ListPersonalDifferences(LocalProfile existing, DesignProfile incoming, ImportPlan plan) {
        foreach (var kv in existing.PersonalBindings) {
            string id, port; if (!PortRef.Split(kv.Key, out id, out port)) continue;
            ModuleInstance before = existing.Public.FindModule(id), after = incoming.FindModule(id);
            if (after == null || ModuleTypes.Find(after.Type) == null || !ModuleTypes.Find(after.Type).InputPorts.Contains(port)) { plan.DroppedPersonal.Add("个人绑定 " + kv.Key); continue; }
            string oldPub = null, newPub = null; if (before != null) existing.Public.Bindings.TryGetValue(kv.Key, out oldPub); incoming.Bindings.TryGetValue(kv.Key, out newPub);
            if (oldPub != newPub) plan.PersonalConflicts.Add("个人绑定 " + kv.Key);
        }
        foreach (var id in existing.PersonalEnabled.Keys) {
            if (incoming.FindModule(id) == null) { plan.DroppedPersonal.Add("个人启停 " + id); continue; }
            ModuleInstance before = existing.Public.FindModule(id), after = incoming.FindModule(id);
            if (before != null && before.Enabled != after.Enabled) plan.PersonalConflicts.Add("个人启停 " + id);
        }
        foreach (var id in existing.PersonalLabels.Keys) {
            if (incoming.FindModule(id) == null) { plan.DroppedPersonal.Add("个人名称 " + id); continue; }
            ModuleInstance before = existing.Public.FindModule(id), after = incoming.FindModule(id);
            if (before != null && before.Label != after.Label) plan.PersonalConflicts.Add("个人名称 " + id);
        }
        foreach (var id in existing.PersonalParams.Keys) {
            ModuleInstance after = incoming.FindModule(id); if (after == null || after.Type != ModuleTypes.AxisPair) { plan.DroppedPersonal.Add("个人参数 " + id); continue; }
            ModuleInstance before = existing.Public.FindModule(id);
            if (before != null && CanonicalProfileParams(before) != CanonicalProfileParams(after)) plan.PersonalConflicts.Add("个人参数 " + id);
        }
    }
    static void PlanProfile(TouchWeaveLibrary lib, LocalProfile target, SharePackage pkg, ImportOptions options, ImportPlan plan) {
        DesignProfile incoming = ProfileFromPackage(pkg);
        LocalProfile existing = target != null && target.Public.Id == pkg.Id ? target : null;
        if (existing == null) { var list = lib.FindByPublicId(pkg.Id); if (list.Count == 1) existing = list[0]; else if (list.Count > 1) plan.BlockingErrors.Add("库中有多个相同 public id 的方案 " + pkg.Id + "，请选择目标或另存为副本"); }
        if (options.SaveAsCopy || (existing == null && lib.FindByPublicId(pkg.Id).Count > 1)) {
            plan.IsNewProfile = true; plan.IsCopy = options.SaveAsCopy;
            string newPub = options.PreferredNewId != null ? options.PreferredNewId : lib.NewPublicId(pkg.Id + "-copy");
            if (!TextRules.ValidId(newPub)) { plan.BlockingErrors.Add("新方案 id 不合法"); return; }
            if (lib.FindByPublicId(newPub).Count > 0) { plan.BlockingErrors.Add("新方案 id 已存在 " + newPub); return; }
            incoming.Id = newPub; incoming.Revision = 1; incoming.Name = CopyName(pkg.Name);
            plan.IncomingProfile = incoming; plan.NewPublicId = newPub; plan.NewLocalId = lib.NewLocalId(newPub);
            plan.Summary.Add("新建本地副本 " + newPub + "（新 ID，revision 1，不含任何本机连接或校准）");
            return;
        }
        if (existing == null) {
            plan.IsNewProfile = true; plan.IncomingProfile = incoming; plan.NewPublicId = pkg.Id; plan.NewLocalId = lib.NewLocalId(pkg.Id);
            plan.Summary.Add("添加新本地方案 " + pkg.Id + "，revision " + pkg.Revision);
            return;
        }
        plan.TargetLocalId = existing.LocalId;
        if (pkg.Revision == existing.Public.Revision) {
            bool same = CanonicalProfile(existing.Public) == CanonicalProfile(incoming);
            if (same) { plan.IsNoOp = true; plan.Summary.Add("同 id、同 revision、内容一致"); return; }
            plan.BlockingErrors.Add("同 id 与 revision (" + pkg.Revision + ") 但内容不同，不能覆盖；请另存为副本或由发布者递增 revision"); return;
        }
        if (pkg.Revision < existing.Public.Revision) {
            plan.BlockingErrors.Add("分享包 revision " + pkg.Revision + " 较旧（本地为 " + existing.Public.Revision + "），默认仅允许另存为副本"); return;
        }
        plan.IsUpdate = true; plan.IncomingProfile = incoming;
        plan.Summary.Add("更新 " + existing.LocalId + "：revision " + existing.Public.Revision + " → " + pkg.Revision);
        DiffProfiles(existing.Public, incoming, plan.Summary);
        ListPersonalDifferences(existing, incoming, plan);
        plan.InvalidatedCalibrations.AddRange(CalibrationManager.InvalidatedByPublicChange(existing, incoming));
        if (plan.PersonalConflicts.Count > 0) plan.Warnings.Add("个人修改仍保留，可在应用后编辑或撤销；更新不会自动启用输入");
    }
    static bool ResolveRequires(Dictionary<string, string> requires, LocalProfile target, Dictionary<string, string> redirects, ImportPlan plan) {
        var used = new HashSet<string>(StringComparer.Ordinal); bool ok = true;
        foreach (var kv in requires.OrderBy(x => x.Key, StringComparer.Ordinal)) {
            string reqId = kv.Key, type = kv.Value; string dest;
            if (redirects != null && redirects.TryGetValue(reqId, out dest)) { if (dest == null || !TextRules.ValidId(dest)) { plan.BlockingErrors.Add("重定向目标 id 不合法：" + reqId); ok = false; continue; } }
            else dest = reqId;
            ModuleInstance m = target.Public.FindModule(dest);
            if (m == null) { plan.BlockingErrors.Add("缺少模块 " + reqId + "（需要 " + type + "）；请先安装对应模块或显式重定向"); ok = false; continue; }
            if (m.Type != type) { plan.BlockingErrors.Add("模块 " + dest + " 类型为 " + m.Type + "，需要 " + type); ok = false; continue; }
            if (!used.Add(dest)) { plan.BlockingErrors.Add("多个 requires 实例不能重定向到同一个目标模块 " + dest); ok = false; continue; }
            plan.Mapping[reqId] = dest;
        }
        return ok;
    }
    static void PlanModule(LocalProfile target, SharePackage pkg, ImportPlan plan) {
        if (target == null) { plan.BlockingErrors.Add("请选择要导入模块的目标方案"); return; }
        ModuleInstance src = pkg.Modules[0]; ModuleInstance copy = src.Clone(); copy.Enabled = false;
        var ids = new HashSet<string>(target.Public.Modules.Where(x => x != null).Select(x => x.Id), StringComparer.Ordinal);
        plan.ImportedModule = copy; plan.ImportedModuleId = LocalProfile.UniqueId(copy.Id, ids);
        plan.TargetLocalId = target.LocalId;
        plan.Summary.Add("以新实例 id '" + plan.ImportedModuleId + "' 加入 " + target.LocalId + "，保留模块类型与参数，默认停用，不导入键位或坐标");
    }
    static void PlanBindings(LocalProfile target, SharePackage pkg, ImportOptions options, ImportPlan plan) {
        if (target == null) { plan.BlockingErrors.Add("请选择要合并按键绑定的目标方案"); return; }
        plan.TargetLocalId = target.LocalId;
        if (!ResolveRequires(pkg.Requires, target, options.Redirects, plan)) return;
        var candidate = target.EffectiveProfile();
        var publicCandidate = target.Public.Clone();
        foreach (var kv in pkg.Bindings) {
            string reqId, port; PortRef.Split(kv.Key, out reqId, out port); string dest = plan.Mapping[reqId]; string targetKey = PortRef.Make(dest, port);
            ModuleInstance baseMod = target.Public.FindModule(dest);
            if (!ModuleTypes.PortValid(baseMod, port, true)) { plan.BlockingErrors.Add("目标模块 " + dest + " 的当前模式不接受端口 " + port); continue; }
            plan.MappedBindings[targetKey] = kv.Value;
            publicCandidate.Bindings[targetKey] = kv.Value;
            bool personal = target.PersonalBindings.ContainsKey(targetKey);
            if (personal && !options.OverwritePersonalBindings) plan.MaskedByPersonal.Add(targetKey);
            if (!personal || options.OverwritePersonalBindings) candidate.Bindings[targetKey] = kv.Value;
            plan.Summary.Add("公共绑定 " + targetKey + " ← " + kv.Value);
        }
        if (plan.BlockingErrors.Count == 0) {
            ValidationResult publicVr = ProfileValidator.Validate(publicCandidate, null, null, false, false);
            foreach (var e in publicVr.Errors) {
                if (!plan.Conflicts.Contains(e.Message)) plan.Conflicts.Add(e.Message);
                if (!plan.BlockingErrors.Contains(e.Message)) plan.BlockingErrors.Add("公共键位合并后无效：" + e.Message);
            }
            ValidationResult vr = ProfileValidator.Validate(candidate, null, null, false, false);
            foreach (var e in vr.Errors) if (e.Code == "input-conflict" || e.Code == "binding-port" || e.Code == "modifier-mode" || e.Code == "input") {
                if (!plan.Conflicts.Contains(e.Message)) plan.Conflicts.Add(e.Message);
                if (!publicVr.Errors.Any(x => x.Message == e.Message) && !plan.BlockingErrors.Contains(e.Message)) plan.BlockingErrors.Add("合并后的有效键位无效：" + e.Message);
            }
        }
        if (plan.MaskedByPersonal.Count > 0) plan.Warnings.Add("个人改键会遮盖以上公共绑定；本次未覆盖个人修改");
        foreach (var k in options.Redirects.Keys) if (!pkg.Requires.ContainsKey(k)) plan.Warnings.Add("忽略未使用的重定向 " + k);
    }
    static void PlanLayout(LocalProfile target, SharePackage pkg, ImportOptions options, ImportPlan plan) {
        if (target == null) { plan.BlockingErrors.Add("请选择要合并屏幕布局的目标方案"); return; }
        plan.TargetLocalId = target.LocalId;
        if (!ResolveRequires(pkg.Requires, target, options.Redirects, plan)) return;
        plan.MappedFrame = pkg.Frame.Clone();
        foreach (var kv in pkg.Targets) {
            string reqId, port; PortRef.Split(kv.Key, out reqId, out port); string dest = plan.Mapping[reqId]; string targetKey = PortRef.Make(dest, port);
            ModuleInstance baseMod = target.Public.FindModule(dest);
            if (!ModuleTypes.PortValid(baseMod, port, false)) { plan.BlockingErrors.Add("目标模块 " + dest + " 没有目标端口 " + port); continue; }
            plan.MappedTargets[targetKey] = new[] { kv.Value[0], kv.Value[1] }; plan.Summary.Add("公共目标 " + targetKey + " ← [" + kv.Value[0] + ", " + kv.Value[1] + "]");
        }
        DesignProfile candidate = target.Public.Clone(); candidate.Frame = plan.MappedFrame.Clone();
        foreach (var kv in plan.MappedTargets) candidate.Targets[kv.Key] = new[] { kv.Value[0], kv.Value[1] };
        plan.InvalidatedCalibrations.AddRange(CalibrationManager.InvalidatedByPublicChange(target, candidate));
    }
    public static ImportPlan Plan(TouchWeaveLibrary library, LocalProfile target, SharePackage pkg, ImportOptions options = null) {
        if (library == null || pkg == null) throw new ArgumentNullException();
        var plan = new ImportPlan { Package = pkg, Options = options ?? new ImportOptions() };
        if (pkg.Kind == "profile") PlanProfile(library, target, pkg, plan.Options, plan);
        else if (pkg.Kind == "module") PlanModule(target, pkg, plan);
        else if (pkg.Kind == "bindings") PlanBindings(target, pkg, plan.Options, plan);
        else if (pkg.Kind == "layout") PlanLayout(target, pkg, plan.Options, plan);
        else plan.BlockingErrors.Add("未知的分享包类型");
        return plan;
    }
}
