using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

public class ContentRect {
    public int X, Y, Width, Height;
    public ContentRect() { Width = 2; Height = 2; }
    public ContentRect(int x, int y, int w, int h) { X = x; Y = y; Width = w; Height = h; }
    public ContentRect Clone() { return new ContentRect(X, Y, Width, Height); }
    public bool Same(ContentRect o) { return o != null && X == o.X && Y == o.Y && Width == o.Width && Height == o.Height; }
    public bool Valid(out string error) {
        error = null;
        if (X < 0 || Y < 0 || Width < 2 || Height < 2) { error = "内容区域必须满足 x,y≥0 且宽高均至少为 2"; return false; }
        return true;
    }
    public bool Fits(int deviceWidth, int deviceHeight, out string error) {
        if (!Valid(out error)) return false;
        if ((long)X + Width > deviceWidth || (long)Y + Height > deviceHeight) { error = "内容区域超出设备画面"; return false; }
        return true;
    }
    public override string ToString() { return X + "," + Y + " " + Width + "×" + Height; }
}

public class DeviceContext {
    public string DeviceKey = "local-device";
    public int Width, Height;
    public string Orientation;
    public ContentRect Content = new ContentRect();
    public static DeviceContext FromFull(string key, int width, int height) {
        if (width <= 0 || height <= 0 || width == height) throw new ArgumentException("设备宽高必须为正且不相等");
        return new DeviceContext { DeviceKey = string.IsNullOrEmpty(key) ? "local-device" : key, Width = width, Height = height, Orientation = width > height ? "landscape" : "portrait", Content = new ContentRect(0, 0, width, height) };
    }
    public string Validate() {
        if (Width <= 0 || Height <= 0 || Width == Height) return "设备宽高必须为正且不相等";
        if (Orientation != "landscape" && Orientation != "portrait") return "设备方向无效";
        if ((Orientation == "landscape") != (Width > Height)) return "设备方向与宽高不一致";
        string ce; if (!Content.Fits(Width, Height, out ce)) return ce;
        if ((Content.Width > Content.Height) != (Orientation == "landscape")) return "内容区域尺寸与设备方向不一致";
        return null;
    }
}

public class CalibrationTarget {
    public double? U, V;
    public int X, Y;
    public bool Confirmed;
    public CalibrationTarget Clone() { return new CalibrationTarget { U = U, V = V, X = X, Y = Y, Confirmed = Confirmed }; }
}

public class CalibrationSet {
    public string DeviceKey = "", Orientation = "";
    public ContentRect Content = new ContentRect();
    public double ReferenceAspect;
    public Dictionary<string, CalibrationTarget> Targets = new Dictionary<string, CalibrationTarget>(StringComparer.Ordinal);
    public CalibrationSet Clone() {
        var c = new CalibrationSet { DeviceKey = DeviceKey, Orientation = Orientation, Content = Content == null ? null : Content.Clone(), ReferenceAspect = ReferenceAspect };
        if (Targets != null) foreach (var kv in Targets) c.Targets.Add(kv.Key, kv.Value == null ? null : kv.Value.Clone());
        return c;
    }
}

public class TargetEvaluation {
    public string Port, Source, Message;
    public bool Resolved, NeedsConfirm, NeedsManual;
    public int X, Y;
    public override string ToString() {
        if (Resolved) return Port + " → (" + X + ", " + Y + ")";
        if (NeedsConfirm) return Port + " 待确认 (" + X + ", " + Y + ")";
        return Port + " 需标定：" + Message;
    }
}

public class CalibrationEvaluation {
    public List<TargetEvaluation> Targets = new List<TargetEvaluation>();
    public Dictionary<string, int[]> Points = new Dictionary<string, int[]>(StringComparer.Ordinal);
    public List<string> Errors = new List<string>();
    public bool Ready { get { return Errors.Count == 0 && Targets.Count > 0 && Targets.All(t => t.Resolved); } }
}

public static class CalibrationManager {
    public static int MapPixel(double normalized, int origin, int length) {
        int offset = (int)Math.Round(normalized * (length - 1), MidpointRounding.AwayFromZero);
        return origin + offset;
    }
    public static int[] MapPoint(double[] p, ContentRect c) {
        if (c == null || c.Width < 2 || c.Height < 2) throw new ArgumentException("内容区域无效");
        if (!TextRules.ValidPoint(p)) throw new ArgumentException("公共目标位置无效");
        int x = MapPixel(p[0], c.X, c.Width), y = MapPixel(p[1], c.Y, c.Height);
        if (x < c.X || x >= c.X + c.Width || y < c.Y || y >= c.Y + c.Height) throw new ArgumentException("换算坐标超出内容区域");
        return new[] { x, y };
    }
    static CalibrationSet FindSet(LocalProfile local, DeviceContext device, FrameSpec frame) {
        if (local.Calibrations == null || device.Content == null) return null;
        CalibrationSet found = null;
        foreach (var s in local.Calibrations) {
            if (s == null || s.DeviceKey != device.DeviceKey || s.Orientation != device.Orientation || !s.Content.Same(device.Content)) continue;
            if (Math.Abs(s.ReferenceAspect - frame.Aspect) > 1e-12) continue;
            found = s;
        }
        return found;
    }
    static CalibrationSet FindOrCreate(LocalProfile local, DeviceContext device, FrameSpec frame) {
        CalibrationSet s = FindSet(local, device, frame);
        if (s != null) return s;
        s = new CalibrationSet { DeviceKey = device.DeviceKey, Orientation = device.Orientation, Content = device.Content.Clone(), ReferenceAspect = frame.Aspect };
        local.Calibrations.Add(s); return s;
    }
    static bool SamePublicPoint(CalibrationTarget ct, double[] pub) {
        if (pub == null) return !ct.U.HasValue && !ct.V.HasValue;
        return ct.U.HasValue && ct.V.HasValue && Math.Abs(ct.U.Value - pub[0]) <= 1e-12 && Math.Abs(ct.V.Value - pub[1]) <= 1e-12;
    }
    public static double AspectDeviation(double actualAspect, double referenceAspect) {
        return Math.Abs(actualAspect / referenceAspect - 1.0);
    }
    public static bool AspectAcceptableWithoutManualCalibration(double actualAspect, double referenceAspect) {
        return AspectDeviation(actualAspect, referenceAspect) <= 0.02 + 1e-9;
    }
    static bool IsKnownTargetPort(DesignProfile p, string port) {
        string id, name; if (!PortRef.Split(port, out id, out name)) return false;
        ModuleInstance m = p.FindModule(id); return m != null && ModuleTypes.PortValid(m, name, false);
    }
    public static CalibrationEvaluation Evaluate(LocalProfile local, DeviceContext device) {
        var result = new CalibrationEvaluation();
        string de = device.Validate(); if (de != null) { result.Errors.Add(de); return result; }
        DesignProfile p = local.EffectiveProfile();
        string fe; if (!FrameSpec.Valid(p.Frame, out fe)) { result.Errors.Add(fe); return result; }
        if (p.Frame.Orientation != device.Orientation) { result.Errors.Add("方案方向(" + p.Frame.Orientation + ")与设备内容方向(" + device.Orientation + ")不一致，请旋转或重标"); }
        CalibrationSet set = FindSet(local, device, p.Frame);
        double actualAspect = device.Content.Width / (double)device.Content.Height;
        foreach (string port in ProfileValidator.RequiredTargetPorts(p, true)) {
            var te = new TargetEvaluation { Port = port };
            result.Targets.Add(te);
            string id, name; PortRef.Split(port, out id, out name);
            double[] pub = null; p.Targets.TryGetValue(port, out pub);
            if (p.Frame.Orientation != device.Orientation) { te.NeedsManual = true; te.Message = "画面方向不一致"; continue; }
            CalibrationTarget ct = null;
            if (set != null) set.Targets.TryGetValue(port, out ct);
            if (ct != null && SamePublicPoint(ct, pub)) {
                if (ct.Confirmed) { te.Resolved = true; te.X = ct.X; te.Y = ct.Y; te.Source = "calibrated"; continue; }
                te.NeedsConfirm = true; te.X = ct.X; te.Y = ct.Y; te.Source = "draft"; te.Message = "旧配置或标定草稿仍待确认";
                continue;
            }
            if (pub != null) {
                if (!TextRules.ValidPoint(pub)) { te.NeedsManual = true; te.Message = "公共目标位置无效"; continue; }
                if (!AspectAcceptableWithoutManualCalibration(actualAspect, p.Frame.Aspect)) { te.NeedsManual = true; te.Message = "宽高比相对参考偏差超过 2%，须重新标定"; continue; }
                int[] px = MapPoint(pub, device.Content);
                te.NeedsConfirm = true; te.X = px[0]; te.Y = px[1]; te.Source = "public"; te.Message = "请确认公共目标映射到本机的位置";
            } else { te.NeedsManual = true; te.Message = "缺少公共目标，且没有可用的本机标定"; }
        }
        foreach (var te in result.Targets) if (te.Resolved) result.Points.Add(te.Port, new[] { te.X, te.Y });
        return result;
    }
    static void RequireOrientation(DesignProfile p, DeviceContext d) {
        if (p.Frame.Orientation != d.Orientation) throw new InvalidOperationException("方案方向与设备方向不一致，请先调整方向或重新标定");
        string de = d.Validate(); if (de != null) throw new InvalidOperationException(de);
    }
    public static void Confirm(LocalProfile local, DeviceContext device, string port) {
        string de = device.Validate(); if (de != null) throw new InvalidOperationException(de);
        DesignProfile p = local.EffectiveProfile(); RequireOrientation(p, device);
        if (!IsKnownTargetPort(p, port)) throw new InvalidOperationException("未知目标端口 " + port);
        double[] pub = null; p.Targets.TryGetValue(port, out pub);
        CalibrationSet existing = FindSet(local, device, p.Frame);
        CalibrationTarget ct = null; if (existing != null) existing.Targets.TryGetValue(port, out ct);
        if (ct != null && SamePublicPoint(ct, pub)) {
            if (ct.Confirmed) return;
            if (ct.X < device.Content.X || ct.X >= device.Content.X + device.Content.Width || ct.Y < device.Content.Y || ct.Y >= device.Content.Y + device.Content.Height)
                throw new InvalidOperationException("标定草稿位置超出内容区域，请重新标定");
            local.RecordUndo(); ct.Confirmed = true; local.NotifyChanged(); return;
        }
        if (pub == null) throw new InvalidOperationException("没有公共目标可供确认，请使用本机重新标定");
        if (!AspectAcceptableWithoutManualCalibration(device.Content.Width / (double)device.Content.Height, p.Frame.Aspect))
            throw new InvalidOperationException("宽高比相对参考偏差超过 2%，请重新标定");
        int[] px = MapPoint(pub, device.Content);
        local.RecordUndo();
        CalibrationSet set = FindOrCreate(local, device, p.Frame);
        set.Targets[port] = new CalibrationTarget { U = pub[0], V = pub[1], X = px[0], Y = px[1], Confirmed = true };
        local.NotifyChanged();
    }
    public static void Recalibrate(LocalProfile local, DeviceContext device, string port, int x, int y) {
        string de = device.Validate(); if (de != null) throw new InvalidOperationException(de);
        DesignProfile p = local.EffectiveProfile(); RequireOrientation(p, device);
        if (!IsKnownTargetPort(p, port)) throw new InvalidOperationException("未知目标端口 " + port);
        if (x < device.Content.X || x >= device.Content.X + device.Content.Width || y < device.Content.Y || y >= device.Content.Y + device.Content.Height)
            throw new InvalidOperationException("标定点必须位于有效内容区域内");
        double[] pub = null; p.Targets.TryGetValue(port, out pub);
        local.RecordUndo();
        CalibrationSet set = FindOrCreate(local, device, p.Frame);
        set.Targets[port] = new CalibrationTarget { U = pub == null ? (double?)null : pub[0], V = pub == null ? (double?)null : pub[1], X = x, Y = y, Confirmed = true };
        local.NotifyChanged();
    }
    public static void ClearTarget(LocalProfile local, DeviceContext device, string port) {
        DesignProfile p = local.EffectiveProfile();
        CalibrationSet set = FindSet(local, device, p.Frame);
        if (set == null || !set.Targets.ContainsKey(port)) return;
        local.RecordUndo(); set.Targets.Remove(port); local.NotifyChanged();
    }
    // Loosely matches replacing public content; used in import previews and the UI.
    public static List<string> InvalidatedByPublicChange(LocalProfile local, DesignProfile incoming) {
        var affected = new List<string>();
        if (local.Public == null || incoming == null) return affected;
        bool geometryChanged = !FrameSpec.Same(local.Public.Frame, incoming.Frame);
        var calibrated = new HashSet<string>(StringComparer.Ordinal);
        foreach (var s in local.Calibrations) if (s != null && s.Targets != null) foreach (var k in s.Targets.Keys) calibrated.Add(k);
        if (geometryChanged) {
            foreach (var k in calibrated) affected.Add(k);
            affected.Add("全部（方向或参考比例改变）");
            return affected;
        }
        var ports = new HashSet<string>(calibrated, StringComparer.Ordinal);
        foreach (var k in local.Public.Targets.Keys) ports.Add(k);
        foreach (var k in incoming.Targets.Keys) ports.Add(k);
        foreach (var port in ports) {
            double[] a = null, b = null;
            local.Public.Targets.TryGetValue(port, out a); incoming.Targets.TryGetValue(port, out b);
            if (!TextRules.SamePoint(a, b)) affected.Add(port);
        }
        affected.Sort(StringComparer.Ordinal);
        return affected;
    }
}
