using System.Collections.Generic;

// Built-in starting data for new users; pure configuration, no application-specific engine branches.
public static class SampleProfiles {
    public static DesignProfile Reader() {
        var p = new DesignProfile { Id = "reader-basic", Revision = 1, Name = "横屏阅读器", Frame = new FrameSpec { Orientation = "landscape", Aspect = 1.777778 } };
        p.Modules.Add(ModuleInstance.Contact("previous", "上一页", true));
        p.Modules.Add(ModuleInstance.Contact("next", "下一页", true));
        p.Bindings["previous.press"] = "keyboard:Left"; p.Bindings["next.press"] = "keyboard:Right";
        p.Targets["previous.point"] = new[] { 0.1, 0.5 }; p.Targets["next.point"] = new[] { 0.9, 0.5 };
        return p;
    }
    public static DesignProfile Classic() {
        var p = new DesignProfile { Id = "qqspeed-classic", Revision = 1, Name = "经典 QWE", Frame = new FrameSpec { Orientation = "landscape", Aspect = 2.222222 } };
        p.Modules.Add(ModuleInstance.Pair("steer", "转向", "modified", true));
        p.Modules.Add(ModuleInstance.Contact("drift", "漂移", true));
        p.Modules.Add(ModuleInstance.Contact("nitro", "氮气", true));
        p.Modules.Add(ModuleInstance.Contact("boost", "小喷", true));
        p.Modules.Add(ModuleInstance.Contact("brake", "刹车", true));
        p.Modules.Add(ModuleInstance.Contact("reset", "复位", true));
        p.Modules.Add(ModuleInstance.Contact("skill", "技能", true));
        p.Modules.Add(ModuleInstance.State("hold", "持续按住", true));
        p.Bindings["steer.first"] = "keyboard:Left"; p.Bindings["steer.second"] = "keyboard:Right"; p.Bindings["steer.modifier"] = "keyboard:Space";
        p.Bindings["drift.press"] = "keyboard:Q"; p.Bindings["nitro.press"] = "keyboard:E"; p.Bindings["boost.press"] = "keyboard:Up"; p.Bindings["brake.press"] = "keyboard:Down"; p.Bindings["hold.press"] = "keyboard:W";
        p.Bindings["reset.press"] = "keyboard:R"; p.Bindings["skill.press"] = "keyboard:Menu";
        p.Targets["steer.first"] = new[] { 0.09, 0.82 }; p.Targets["steer.second"] = new[] { 0.21, 0.82 }; p.Targets["drift.point"] = new[] { 0.89, 0.8 };
        p.Targets["nitro.point"] = new[] { 0.72, 0.5 }; p.Targets["boost.point"] = new[] { 0.8, 0.65 }; p.Targets["brake.point"] = new[] { 0.32, 0.82 };
        p.Targets["reset.point"] = new[] { 0.1, 0.49 }; p.Targets["skill.point"] = new[] { 0.69, 0.76 };
        return p;
    }
}
