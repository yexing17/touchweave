using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows.Forms;

public class Binding {
    public string Role, Key;
    public int X = -1, Y = -1;
    public Binding() {}
    public Binding(string role, string key) { Role = role; Key = key; }
}

public class Profile {
    public string Address = "";
    public int Port = 27799;
    public bool Existing, HoldTouch;
    public int Width, Height;
    public Binding[] Map = Classic();
    public static Binding[] Classic() {
        return new [] { new Binding("左转", "Left"), new Binding("右转", "Right"),
            new Binding("漂移", "Q"), new Binding("氮气", "E"), new Binding("小喷", "Up"),
            new Binding("刹车", "Down"), new Binding("持续按住", "W"), new Binding("横滑修饰", "Space") };
    }
    public bool Touch(int i) { return i < 6 || (i == 6 && HoldTouch); }
    public Dictionary<Keys,int> Validate(bool live) {
        if (Map == null || Map.Length != 8 || Port < 1 || Port > 65535) throw new Exception("配置格式不正确");
        if (live && (Width <= Height || Height <= 0 || Width > 16384)) throw new Exception("请先读取横屏赛道截图并标定按钮");
        var keys = new Dictionary<Keys,int>();
        var roles = Classic();
        for (int i=0; i<Map.Length; i++) {
            Binding b = Map[i]; Keys k;
            if (b == null || b.Role != roles[i].Role) throw new Exception("键位配置不完整");
            if (i == 7 && String.IsNullOrWhiteSpace(b.Key)) continue;
            if (!Enum.TryParse(b.Key, true, out k) || !Enum.IsDefined(typeof(Keys),k) || (int)k<8 || (int)k>254 || k==Keys.F12 || k==Keys.Escape || k==Keys.Menu || k==Keys.LWin || k==Keys.RWin || keys.ContainsKey(k))
                throw new Exception(b.Role+" 的键位重复或不可用，Esc 与 F12 保留为停止键");
            keys.Add(k,i);
            if (live && Touch(i) && (b.X<0 || b.Y<0 || b.X>=Width || b.Y>=Height)) throw new Exception("请标定「"+b.Role+"」");
        }
        return keys;
    }
}

public class TouchEvent {
    public string type = "InjectTouchEvent", action;
    public int pointer_id, x, y, w, h;
}

public class Driver {
    readonly Dictionary<Keys,int> keys;
    readonly HashSet<int> held = new HashSet<int>();
    readonly Profile profile;
    readonly Action<TouchEvent,string> emit;
    int direction = -1;
    public Driver(Profile p, bool live, Action<TouchEvent,string> send) {
        profile=p; keys=p.Validate(live); emit=send;
    }
    void Send(int i, string action) {
        Binding b=profile.Map[i];
        emit(new TouchEvent { action=action, pointer_id=Math.Max(1,i), x=b.X, y=b.Y, w=profile.Width, h=profile.Height }, b.Role);
    }
    public bool Change(Keys key, bool down) {
        int i;
        if (!keys.TryGetValue(key,out i)) return false;
        if (!(down ? held.Add(i) : held.Remove(i))) return true;
        if (i<2) {
            int next = down ? i : (held.Contains(1-i) ? 1-i : -1);
            if (direction == next) return true;
            if (direction>=0 && next>=0 && held.Contains(7)) Send(next,"Move");
            else {
                if (direction>=0) Send(direction,"Up");
                if (next>=0) Send(next,"Down");
            }
            direction=next;
        } else if (profile.Touch(i)) Send(i,down ? "Down" : "Up");
        return true;
    }
    public string Held { get { return String.Join("  ",held.Select(i=>profile.Map[i].Key)); } }
    public void Release() {
        if (direction>=0) Send(direction,"Up");
        foreach (int i in held) if(i>=2 && profile.Touch(i)) Send(i,"Up");
        direction=-1; held.Clear();
    }
}
