using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

// Synthetic compatibility harness for the legacy C# core. It operates only on
// copies in temporary directories and verifies fixture files stay unchanged.
class LegacyCompat {
    static readonly List<string> Order = new List<string>();
    static readonly Dictionary<string, List<string>> Failures = new Dictionary<string, List<string>>(StringComparer.Ordinal);

    static void Check(string id, bool ok, string detail) {
        if (!Failures.ContainsKey(id)) { Failures[id] = new List<string>(); Order.Add(id); }
        if (!ok) Failures[id].Add(detail);
    }

    static byte[] Bytes(string path) { return File.ReadAllBytes(path); }
    static bool SameBytes(byte[] a, byte[] b) { return a.Length == b.Length && a.SequenceEqual(b); }
    static string TempDir(string name) {
        string dir = Path.Combine(Path.GetTempPath(), "touchweave-ci-" + name + "-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        return dir;
    }
    static void TryDelete(string dir) { try { if (Directory.Exists(dir)) Directory.Delete(dir, true); } catch { } }

    static DesignProfile ToProfile(SharePackage pkg) {
        var p = new DesignProfile { Id = pkg.Id, Revision = pkg.Revision, Name = pkg.Name, Author = pkg.Author, License = pkg.License, Frame = pkg.Frame.Clone() };
        foreach (var m in pkg.Modules) p.Modules.Add(m.Clone());
        foreach (var kv in pkg.Bindings) p.Bindings[kv.Key] = kv.Value;
        foreach (var kv in pkg.Targets) p.Targets[kv.Key] = new[] { kv.Value[0], kv.Value[1] };
        return p;
    }

    static void Main(string[] args) {
        if (args.Length != 1) { Console.Error.WriteLine("usage: LegacyCompat <fixtures-dir>"); Environment.Exit(2); }
        string fixtures = Path.GetFullPath(args[0]);
        string packs = Path.Combine(fixtures, "packs");
        string libs = Path.Combine(fixtures, "libraries");
        try {
            StandardAndPortable(fixtures, packs, libs);
            PersonalAndCalibration(packs, libs);
            ConflictReversible(packs);
            CorruptRecovery(libs);
            FourPacksAndPortrait(packs, libs);
            BadVersion(packs);
            ProfileMigration(fixtures);
            SharedKeyCombos(fixtures, packs);
        } catch (Exception e) {
            Check("legacy_harness", false, "unexpected exception: " + e.ToString().Replace('\n', ' ').Replace('\r', ' '));
        }
        for (int i = 0; i < Order.Count; i++) {
            string id = Order[i];
            var fails = Failures[id];
            if (fails.Count == 0) Console.WriteLine("PASS\t" + id + "\tok");
            else Console.WriteLine("FAIL\t" + id + "\t" + string.Join(" | ", fails.ToArray()));
        }
        Environment.Exit(Failures.Values.Any(f => f.Count > 0) ? 1 : 0);
    }

    static void StandardAndPortable(string fixtures, string packs, string libs) {
        string standard = Path.Combine(libs, "standard", "touchweave-library.json");
        string portable = Path.Combine(libs, "portable", "touchweave-library.json");
        byte[] stdBefore = Bytes(standard), portBefore = Bytes(portable);
        var std = TouchWeaveLibrary.Load(standard);
        var port = TouchWeaveLibrary.Load(portable);
        Check("legacy_library_standard_roundtrip",
            SameBytes(stdBefore, Bytes(standard)) && std.Profiles.Count == 2 &&
            std.Find("qqspeed-six-synth") != null && std.Find("qqspeed-eight-synth") != null &&
            std.Find("qqspeed-six-synth").Public.FindModule("hold") != null &&
            std.Find("qqspeed-eight-synth").Public.FindModule("skill") != null,
            "standard library structure/original bytes changed");
        Check("legacy_library_standard_roundtrip",
            SameBytes(stdBefore, Bytes(standard)) &&
            std.Find("qqspeed-six-synth").EffectiveBinding("drift.press") == "keyboard:Z" &&
            std.Find("qqspeed-six-synth").EffectiveMode("steer") == "slide" &&
            std.Find("qqspeed-six-synth").EffectiveModule("steer").Label == "转向（个人）" &&
            std.Find("qqspeed-eight-synth").EffectiveBinding("hold.press") == "keyboard:X" &&
            std.Find("qqspeed-eight-synth").EffectiveModule("skill").Label == "技能（个人）",
            "personal overrides not reusable");
        string tmp = TempDir("standard");
        try {
            string copy = Path.Combine(tmp, "touchweave-library.json");
            File.Copy(standard, copy);
            string text = std.Serialize();
            var reparsed = TouchWeaveLibrary.Parse(text);
            reparsed.Save(copy);
            var reloaded = TouchWeaveLibrary.Load(copy);
            Check("legacy_library_standard_roundtrip",
                reloaded.Profiles.Count == 2 &&
                reloaded.Find("qqspeed-six-synth").Calibrations.Count == 1 &&
                reloaded.Find("qqspeed-six-synth").Calibrations[0].Targets.Count == 6 &&
                reloaded.Find("qqspeed-eight-synth").Calibrations.Count == 1 &&
                reloaded.Find("qqspeed-eight-synth").Calibrations[0].Targets.Count == 8 &&
                SameBytes(stdBefore, Bytes(standard)),
                "standard save/reload changed data or original fixture");
        } finally { TryDelete(tmp); }

        Check("legacy_library_portable_roundtrip",
            SameBytes(portBefore, Bytes(portable)) && port.Profiles.Count == 1 &&
            port.Find("qqspeed-eight-synth") != null &&
            port.Find("qqspeed-eight-synth").EffectiveBinding("drift.press") == "keyboard:C" &&
            port.Find("qqspeed-eight-synth").EffectiveModule("drift").Label == "漂移（便携）" &&
            port.Find("qqspeed-eight-synth").Calibrations.Count == 1,
            "portable library structure/personal data/original bytes changed");
    }

    static void PersonalAndCalibration(string packs, string libs) {
        var std = TouchWeaveLibrary.Load(Path.Combine(libs, "standard", "touchweave-library.json"));
        var six = std.Find("qqspeed-six-synth");
        var eight = std.Find("qqspeed-eight-synth");
        var sixDev = DeviceContext.FromFull("SYNTHETIC-DEVICE-STANDARD-6", 2400, 1080);
        var eightDev = DeviceContext.FromFull("SYNTHETIC-DEVICE-STANDARD-8", 2400, 1080);
        var sixEval = CalibrationManager.Evaluate(six, sixDev);
        var eightEval = CalibrationManager.Evaluate(eight, eightDev);
        var sixLog = new List<TouchOutput>();
        var sixBuilt = RuntimeFactory.BuildLive(six, sixDev, new OutputCapabilities(), delegate(TouchOutput o) { sixLog.Add(o); });
        var eightLog = new List<TouchOutput>();
        var eightBuilt = RuntimeFactory.BuildLive(eight, eightDev, new OutputCapabilities(), delegate(TouchOutput o) { eightLog.Add(o); });
        bool calOk = sixEval.Ready && eightEval.Ready;
        bool runOk = sixBuilt.Success && eightBuilt.Success;
        if (runOk) {
            sixBuilt.Session.Feed("keyboard:Z", true); sixBuilt.Session.Feed("keyboard:Z", false);
            eightBuilt.Session.Feed("keyboard:X", true); eightBuilt.Session.Feed("keyboard:X", false);
        }
        bool inputOk = sixLog.Any(o => o.InstanceId == "drift" && o.Action == "Down") &&
                       eightLog.Any(o => o.InstanceId == "hold");
        Check("legacy_library_personal_and_calibration",
            calOk && runOk && sixLog.Any(o => o.InstanceId == "drift" && o.Action == "Down") &&
            sixLog.Any(o => o.InstanceId == "drift" && o.Action == "Up") &&
            sixLog.Count(o => o.InstanceId == "hold") == 0,
            "calibration ready=" + calOk + " run=" + runOk + " errors=" + sixBuilt.ErrorText + "/" + eightBuilt.ErrorText);
    }

    static void ConflictReversible(string packs) {
        var pkg = ShareFormat.ParseFile(Path.Combine(packs, "qqspeed-six-point.profile.json"));
        var local = new LocalProfile(ToProfile(pkg));
        string before = JsonText.Serialize(ShareExporter.ProfileFields(local.Public));
        bool threw = false;
        try { local.ApplyPublicBindings(new Dictionary<string, string> { { "drift.press", "keyboard:Left" } }, false); }
        catch (InvalidOperationException) { threw = true; }
        bool publicSame = JsonText.Serialize(ShareExporter.ProfileFields(local.Public)) == before;
        string original = local.EffectiveBinding("drift.press");
        local.SetBinding("drift.press", "keyboard:Left");
        var dev = DeviceContext.FromFull("SYNTHETIC-CONFLICT", 2400, 1080);
        // BuildLive needs calibration; just validate effective profile has conflict.
        var vr = ProfileValidator.ForEnable(local.EffectiveProfile(), 10, new[] { "landscape" });
        bool conflictDetected = !vr.IsValid && vr.Errors.Any(e => e.Code == "input-conflict");
        bool undone = local.Undo() && local.EffectiveBinding("drift.press") == original;
        Check("legacy_library_conflict_reversible",
            threw && publicSame && conflictDetected && undone,
            "threw=" + threw + " publicSame=" + publicSame + " conflict=" + conflictDetected + " undone=" + undone);
    }

    static void CorruptRecovery(string libs) {
        string src = Path.Combine(libs, "corrupt");
        string tmp = TempDir("corrupt");
        try {
            string path = Path.Combine(tmp, "touchweave-library.json");
            string bak = path + ".bak";
            File.Copy(Path.Combine(src, "touchweave-library.json"), path);
            File.Copy(Path.Combine(src, "touchweave-library.json.bak"), bak);
            byte[] broken = Bytes(path); byte[] backup = Bytes(bak);
            bool loadFailed = false;
            try { TouchWeaveLibrary.Load(path); } catch (FormatException) { loadFailed = true; }
            bool unchanged = SameBytes(broken, Bytes(path)) && SameBytes(backup, Bytes(bak));
            bool restoreThrew = false; TouchWeaveLibrary restored = null;
            try { restored = TouchWeaveLibrary.RestoreBackup(path); } catch (Exception) { restoreThrew = true; }
            bool restoredOk = !restoreThrew && restored != null && restored.Profiles.Count == 2 &&
                restored.Find("qqspeed-six-synth").EffectiveBinding("drift.press") == "keyboard:Z" &&
                SameBytes(backup, Bytes(path)) && File.Exists(bak) && SameBytes(backup, Bytes(bak)) &&
                TouchWeaveLibrary.Load(path).Profiles.Count == 2;
            Check("legacy_library_corrupt_recovery",
                loadFailed && unchanged && restoredOk,
                "loadFailed=" + loadFailed + " unchanged=" + unchanged + " restored=" + restoredOk + " threw=" + restoreThrew);
        } finally { TryDelete(tmp); }
    }

    static void FourPacksAndPortrait(string packs, string libs) {
        string profilePath = Path.Combine(packs, "reader-landscape.profile.json");
        string bindingsPath = Path.Combine(packs, "reader-bindings.bindings.json");
        string layoutPath = Path.Combine(packs, "reader-layout.layout.json");
        string modulePath = Path.Combine(packs, "paired-switch.module.json");
        string portraitPath = Path.Combine(packs, "reader-portrait.profile.json");
        byte[] allBefore = Bytes(profilePath).Concat(Bytes(bindingsPath)).Concat(Bytes(layoutPath)).Concat(Bytes(modulePath)).Concat(Bytes(portraitPath)).ToArray();
        var profilePkg = ShareFormat.ParseFile(profilePath);
        var bindingsPkg = ShareFormat.ParseFile(bindingsPath);
        var layoutPkg = ShareFormat.ParseFile(layoutPath);
        var modulePkg = ShareFormat.ParseFile(modulePath);
        var portraitPkg = ShareFormat.ParseFile(portraitPath);
        bool kinds = profilePkg.Kind == "profile" && bindingsPkg.Kind == "bindings" &&
                     layoutPkg.Kind == "layout" && modulePkg.Kind == "module" &&
                     modulePkg.Modules.Count == 1 && modulePkg.Modules[0].Enabled == false &&
                     bindingsPkg.Bindings["previous.press"] == "mouse:X1" &&
                     bindingsPkg.Bindings["next.press"] == "mouse:X2";
        Check("legacy_library_four_packs", kinds, "four fixture packs did not parse as expected");

        var lib = new TouchWeaveLibrary();
        var basePlan = ImportPlanner.Plan(lib, null, profilePkg);
        var baseResult = basePlan.Apply(lib);
        var reader = baseResult.Profile;
        bool addOnly = reader != null && lib.Profiles.Count == 1 && reader.Public.Id == "reader-landscape-synth";
        var bindPlan = ImportPlanner.Plan(lib, reader, bindingsPkg);
        bool bindOk = bindPlan.CanApply;
        if (bindOk) bindPlan.Apply(lib);
        bool bindEff = reader.EffectiveBinding("previous.press") == "mouse:X1" &&
                       reader.EffectiveBinding("next.press") == "mouse:X2" &&
                       TextRules.SamePoint(reader.Public.Targets["previous.point"], new[] { 0.1, 0.5 }) &&
                       reader.Public.FindModule("previous").Label == "上一页";
        var layoutPlan = ImportPlanner.Plan(lib, reader, layoutPkg);
        bool layoutOk = layoutPlan.CanApply;
        if (layoutOk) layoutPlan.Apply(lib);
        bool layoutEff = layoutOk && TextRules.SamePoint(reader.Public.Targets["previous.point"], new[] { 0.3, 0.9 }) &&
                         TextRules.SamePoint(reader.Public.Targets["next.point"], new[] { 0.7, 0.9 }) &&
                         reader.EffectiveBinding("previous.press") == "mouse:X1";
        var modulePlan = ImportPlanner.Plan(lib, reader, modulePkg);
        bool moduleOk = modulePlan.CanApply;
        if (moduleOk) modulePlan.Apply(lib);
        bool moduleEff = moduleOk && lib.Profiles.Count == 1 && reader.Public.FindModule("pair") != null;
        bool unchanged = SameBytes(allBefore, Bytes(profilePath).Concat(Bytes(bindingsPath)).Concat(Bytes(layoutPath)).Concat(Bytes(modulePath)).Concat(Bytes(portraitPath)).ToArray());
        Check("legacy_library_four_packs",
            addOnly && bindOk && bindEff && layoutOk && layoutEff && moduleOk && moduleEff && unchanged,
            "add=" + addOnly + " bind=" + bindOk + "/" + bindEff + " layout=" + layoutOk + "/" + layoutEff + " module=" + moduleOk + "/" + moduleEff + " unchanged=" + unchanged);

        var std = TouchWeaveLibrary.Load(Path.Combine(libs, "standard", "touchweave-library.json"));
        var beforeSix = JsonText.Serialize(ShareExporter.ProfileFields(std.Find("qqspeed-six-synth").Public));
        var beforeEight = JsonText.Serialize(ShareExporter.ProfileFields(std.Find("qqspeed-eight-synth").Public));
        var portraitPlan = ImportPlanner.Plan(std, null, portraitPkg);
        bool planOk = portraitPlan.CanApply && portraitPkg.Frame.Orientation == "portrait";
        ImportApplyResult applied = null;
        if (planOk) applied = portraitPlan.Apply(std);
        bool added = planOk && applied != null && std.Profiles.Count == 3 && applied.Added &&
                     applied.Profile.Public.Id == "reader-portrait-synth" &&
                     JsonText.Serialize(ShareExporter.ProfileFields(std.Find("qqspeed-six-synth").Public)) == beforeSix &&
                     JsonText.Serialize(ShareExporter.ProfileFields(std.Find("qqspeed-eight-synth").Public)) == beforeEight;
        var portraitLog = new List<TouchOutput>();
        var portraitBuild = added ? RuntimeFactory.BuildOffline(applied.Profile.EffectiveProfile(), delegate(TouchOutput o) { portraitLog.Add(o); }) : null;
        if (portraitBuild != null && portraitBuild.Success) {
            portraitBuild.Session.Feed("mouse:X1", true); portraitBuild.Session.Feed("mouse:X1", false);
        }
        bool portraitRun = portraitBuild != null && portraitBuild.Success &&
            portraitLog.Any(o => o.InstanceId == "previous" && o.Action == "Down") &&
            portraitLog.Any(o => o.InstanceId == "previous" && o.Action == "Up");
        Check("legacy_library_portrait_reader",
            planOk && added && portraitRun && SameBytes(allBefore, Bytes(profilePath).Concat(Bytes(bindingsPath)).Concat(Bytes(layoutPath)).Concat(Bytes(modulePath)).Concat(Bytes(portraitPath)).ToArray()),
            "plan=" + planOk + " added=" + added + " run=" + portraitRun);
    }

    static void BadVersion(string packs) {
        bool schemaRejected = false;
        try { ShareFormat.ParseFile(Path.Combine(packs, "reader-bad-version.profile.json")); }
        catch (FormatException e) { schemaRejected = e.Message.IndexOf("schema", StringComparison.OrdinalIgnoreCase) >= 0; }
        bool formatRejected = false;
        try { ShareFormat.Parse("{\"format\":\"touchweave-v2\"}"); }
        catch (FormatException) { formatRejected = true; }
        bool libSchemaRejected = false;
        try { TouchWeaveLibrary.Parse("{\"format\":\"touchweave-local\",\"schema\":2,\"profiles\":[]}"); }
        catch (FormatException) { libSchemaRejected = true; }
        Check("legacy_bad_version_rejected", schemaRejected && formatRejected && libSchemaRejected,
            "share schema=" + schemaRejected + " format=" + formatRejected + " local schema=" + libSchemaRejected);
    }

    static void ProfileMigration(string fixtures) {
        string src = Path.Combine(fixtures, "legacy", "profile-v1.json");
        string tmp = TempDir("migrate");
        try {
            string copy = Path.Combine(tmp, "profile.json");
            File.Copy(src, copy);
            byte[] before = Bytes(copy);
            var result = LegacyMigrator.MigrateFile(copy);
            var p = result.Profile;
            bool ok = SameBytes(before, Bytes(copy)) &&
                p.Public.FindModule("steer").Type == "axisPair@1" &&
                ModuleTypes.Mode(p.Public.FindModule("steer")) == "modified" &&
                p.Public.FindModule("hold").Type == "contact@1" &&
                p.Public.Bindings["steer.modifier"] == "keyboard:Space" &&
                p.Public.Targets.Count == 0 && p.Calibrations.Count == 1 &&
                p.Calibrations[0].Targets.Count == 7 &&
                result.Connection.Address.StartsWith("SYNTHETIC-LEGACY-ADDRESS") &&
                !p.Public.Bindings.Values.Any(v => v.Contains("SYNTHETIC"));
            Check("legacy_profile_migration_original_unchanged", ok, "migration result or original file changed");
        } finally { TryDelete(tmp); }
    }

    static Dictionary<string, double[]> ReadLayout(string path) {
        var map = new Dictionary<string, double[]>(StringComparer.Ordinal);
        foreach (string raw in File.ReadAllLines(path)) {
            string line = raw.Trim(); if (line.Length == 0 || line.StartsWith("#")) continue;
            string[] cols = line.Split('\t'); if (cols.Length != 4) continue;
            if (cols[2] == "-") continue;
            map[cols[0]] = new[] { double.Parse(cols[2], System.Globalization.CultureInfo.InvariantCulture), double.Parse(cols[3], System.Globalization.CultureInfo.InvariantCulture) };
        }
        return map;
    }

    static string KeyForToken(string token) {
        if (token == "Alt") return "keyboard:Menu";
        return "keyboard:" + token;
    }

    static void SharedKeyCombos(string fixtures, string packs) {
        var layout = ReadLayout(Path.Combine(fixtures, "key-combo-layout.tsv"));
        var pkg = ShareFormat.ParseFile(Path.Combine(packs, "qqspeed-eight-point.profile.json"));
        var profile = ToProfile(pkg);
        bool layoutMatches = layout.Count == 8;
        foreach (var kv in profile.Targets) {
            double[] uv;
            if (!layout.TryGetValue(kv.Key, out uv) || Math.Abs(uv[0] - kv.Value[0]) > 1e-9 || Math.Abs(uv[1] - kv.Value[1]) > 1e-9) layoutMatches = false;
        }
        Check("legacy_shared_key_combo_layout", layoutMatches, "eight-point pack targets differ from shared layout fixture");

        var sequences = new List<string[]>();
        foreach (string raw in File.ReadAllLines(Path.Combine(fixtures, "key-combos.tsv"))) {
            string line = raw.Trim(); if (line.Length == 0 || line.StartsWith("#")) continue;
            string[] cols = line.Split('\t'); if (cols.Length != 3) continue;
            sequences.Add(cols);
        }
        var failures = new List<string>();
        int count = 0;
        foreach (string[] seq in sequences) {
            string name = seq[0];
            string[] events = seq[1].Length == 0 ? new string[0] : seq[1].Split(',');
            string[] expected = seq[2].Length == 0 ? new string[0] : seq[2].Split(',');
            var log = new List<TouchOutput>();
            var built = RuntimeFactory.BuildOffline(profile, delegate(TouchOutput o) { log.Add(o); });
            if (!built.Success) { failures.Add(name + " build: " + built.ErrorText); continue; }
            var s = built.Session;
            foreach (string token in events) {
                if (token == "STOP") { s.ReleaseAll(); continue; }
                bool down = token.StartsWith("+");
                string key = token.Substring(1);
                s.Feed(KeyForToken(key), down);
            }
            var labels = log.Select(o => o.Action + ":" + o.InstanceId + "." + o.Port).ToList();
            if (!labels.SequenceEqual(expected)) {
                failures.Add(name + " expected=[" + string.Join(",", expected.ToArray()) + "] actual=[" + string.Join(",", labels.ToArray()) + "]");
                continue;
            }
            var active = new Dictionary<int, string>();
            bool continuityOk = true;
            foreach (var o in log) {
                string target = o.InstanceId + "." + o.Port;
                if (o.Action == "Down") {
                    if (active.ContainsKey(o.PointerId)) { continuityOk = false; failures.Add(name + " duplicate pointer " + o.PointerId); }
                    active[o.PointerId] = target;
                } else if (o.Action == "Move") {
                    if (!active.ContainsKey(o.PointerId)) { continuityOk = false; failures.Add(name + " move without active pointer"); }
                    else active[o.PointerId] = target;
                } else if (o.Action == "Up") {
                    string held;
                    if (!active.TryGetValue(o.PointerId, out held) || held != target) { continuityOk = false; failures.Add(name + " up mismatch pointer " + o.PointerId); }
                    else active.Remove(o.PointerId);
                }
            }
            if (active.Count != 0) { continuityOk = false; failures.Add(name + " active pointers remain: " + active.Count); }
            if (s.InUsePointers != 0) { continuityOk = false; failures.Add(name + " pool still in use: " + s.InUsePointers); }
            if (continuityOk) count++;
        }
        Check("legacy_shared_key_combos", failures.Count == 0 && count == sequences.Count && count >= 5,
            "matched " + count + "/" + sequences.Count + " " + string.Join(" | ", failures.ToArray()));
    }
}
