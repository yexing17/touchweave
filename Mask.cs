using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.WebSockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

public class DeviceInfo {
    public string device_id, scid, id, status;
    public int[] device_size;
    public string[] socket_ids;
}
public class DeviceList {
    public DeviceInfo[] adb_devices, controlled_devices;
}
public class Response {
    public int code;
    public string message;
    public DeviceList data;
}
public class Notice {
    public string type, scid;
    public DeviceInfo[] devices;
}
public class Mask : IDisposable {
    static readonly HttpClient http = new HttpClient(new HttpClientHandler { UseProxy=false, AllowAutoRedirect=false }) { Timeout=TimeSpan.FromSeconds(12) };
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly string origin;
    readonly ClientWebSocket ws = new ClientWebSocket();
    readonly Queue<byte[]> pending = new Queue<byte[]>();
    Task writer = Task.FromResult(0);
    bool writing, closed, failed;
    public Action<string> Lost;
    public Action Rotated;
    string session;
    public Mask(int port) { origin="127.0.0.1:"+port; }
    public static void CheckAddress(string address) {
        var parts=address.Split(':');
        int port;
        if (parts.Length!=2 || !Regex.IsMatch(parts[0],@"^([0-9]{1,3}\.){3}[0-9]{1,3}$") || parts[0].Split('.').Any(x=>int.Parse(x)>255 || (x.Length>1 && x[0]=='0')) || !Regex.IsMatch(parts[1],@"^[1-9][0-9]{0,4}$") || !int.TryParse(parts[1],out port) || port>65535)
            throw new Exception("请输入无线调试的 IPv4:端口，或勾选「已有/USB」使用已连接的 USB/ADB 设备");
    }
    async Task<byte[]> Request(string route, object body) {
        string url="http://"+origin+"/api/device/"+route;
        using (var content=body==null ? null : new StringContent(json.Serialize(body),Encoding.UTF8,"application/json"))
        using (var r=await (body==null ? http.GetAsync(url) : http.PostAsync(url,content))) {
            r.EnsureSuccessStatusCode(); return await r.Content.ReadAsByteArrayAsync();
        }
    }
    async Task<DeviceList> Api(string route, object body) {
        var r=json.Deserialize<Response>(Encoding.UTF8.GetString(await Request(route,body)));
        if (r.code!=200) throw new Exception(r.message ?? "Scrcpy Mask 请求失败");
        return r.data;
    }
    public Task<DeviceList> List() { return Api("device_list",null); }
    public async Task Pair(string address,string code) {
        CheckAddress(address);
        if(!Regex.IsMatch(code,@"^[0-9]{6}$")) throw new Exception("需要六位配对码");
        try { await Api("adb_pair",new { address,code }); }
        catch { throw new Exception("配对失败，请核对配对端口、配对码和本机 Mask 服务"); }
    }
    public static DeviceInfo Only(DeviceInfo[] devices, string id) {
        if (devices==null || devices.Length!=1 || devices[0].device_id!=id || String.IsNullOrEmpty(devices[0].scid)) throw new Exception("请在 Mask 中只投屏指定的这一台设备");
        return devices[0];
    }
    public async Task Mirror(string id,bool existing) {
        await StartMirror(id,existing);
        for(int i=0;i<20;i++) {
            await Task.Delay(400);
            var devices=(await List()).controlled_devices;
            if(devices.Length==0) continue;
            var d=Only(devices,id);
            if(d.socket_ids!=null && d.socket_ids.Contains("main_video") && d.socket_ids.Contains("main_control") && d.device_size!=null && d.device_size.Length==2 && d.device_size.All(x=>x>0)) return;
        }
        throw new Exception("尚未确认投屏就绪，请检查 Mask 视频、设备授权和回传端口");
    }
    async Task StartMirror(string id,bool existing) {
        if (String.IsNullOrWhiteSpace(id)) throw new Exception("请先选择设备");
        if(!existing) CheckAddress(id);
        var list=await List();
        if (list.controlled_devices.Length>0) { Only(list.controlled_devices,id); return; }
        if(!existing) await Api("adb_connect",new { address=id });
        for(int i=0;i<12;i++) {
            list=await List();
            if(list.controlled_devices.Length>0) { Only(list.controlled_devices,id); return; }
            if(list.adb_devices.Any(d=>d.id==id && String.Equals(d.status,"device",StringComparison.OrdinalIgnoreCase))) {
                await Api("control_device",new { device_id=id,video=true,audio=false });
                return;
            }
            await Task.Delay(250);
        }
        throw new Exception("设备未就绪，检查 USB 授权或无线连接。请刷新设备列表并选择目标；USB 序列号会走「已有设备」路径");
    }
    public async Task<Bitmap> Screenshot(string id) {
        Only((await List()).controlled_devices,id);
        using(var data=new MemoryStream(await Request("adb_screenshot",new { id })))
        using(var image=Image.FromStream(data)) return new Bitmap(image);
    }
    async Task<Notice> Receive(CancellationToken token) {
        var buffer=new byte[65536]; int n=0;
        while(n<buffer.Length) {
            var r=await ws.ReceiveAsync(new ArraySegment<byte>(buffer,n,buffer.Length-n),token);
            if(r.MessageType!=WebSocketMessageType.Text) throw new Exception("控制连接已关闭");
            n+=r.Count;
            if(r.EndOfMessage) return json.Deserialize<Notice>(Encoding.UTF8.GetString(buffer,0,n));
        }
        throw new Exception("设备通知过大");
    }
    public Task Open(Profile p) { return Open(p.Address, p.Width, p.Height); }
    public async Task Open(string address, int width, int height) {
        using(var timeout=new CancellationTokenSource(5000)) {
            await ws.ConnectAsync(new Uri("ws://"+origin+"/api/ws/connect"),timeout.Token);
            var first=await Receive(timeout.Token);
            var d=Only(first.devices,address);
            session=d.scid;
            if (d.socket_ids==null || !d.socket_ids.Contains("main_video") || d.device_size==null || d.device_size.Length!=2 || d.device_size[0]<=d.device_size[1] || d.device_size[1]<=0 || width<=0 || height<=0 || Math.Abs((double)d.device_size[0]*height/(d.device_size[1]*width)-1)>0.02)
                throw new Exception("屏幕方向或比例不匹配，请确认主屏横屏投屏并重新截图");
        }
    }
    public async Task Watch() {
        try {
            while(!closed) {
                var n=await Receive(CancellationToken.None);
                if(n.type=="ScrcpyDeviceRotation" && n.scid==session && Rotated!=null) {
                    Rotated(); return;
                }
                if(n.type=="ScrcpyDeviceConnection" || n.type=="ScrcpyDeviceRotation" || n.type=="ScrcpyDeviceList") {
                    Fail("设备、连接或分辨率变化，已暂停，请检查手机触点并重新启用"); return;
                }
            }
        } catch { Fail("控制通道断开，请确认手机触点已释放"); }
    }
    // All callbacks resume on the UI thread. Never overlap two WebSocket sends.
    public void Send(TouchEvent e) {
        if(closed || failed) return;
        if(pending.Count>=64) { Fail("操作积压，已停发，请检查手机触点"); return; }
        pending.Enqueue(Encoding.UTF8.GetBytes(json.Serialize(e)));
        if(!writing) writer=Drain();
    }
    async Task Drain() {
        writing=true;
        try {
            while(pending.Count>0 && !failed) {
                var bytes=pending.Dequeue();
                using(var timeout=new CancellationTokenSource(1000))
                    await ws.SendAsync(new ArraySegment<byte>(bytes),WebSocketMessageType.Text,true,timeout.Token);
            }
        } catch { Fail("发送失败，确认手机是否有残留触点"); }
        finally { writing=false; }
    }
    void Fail(string message) {
        if (closed || failed) return;
        failed=true; pending.Clear(); if(Lost!=null) Lost(message);
    }
    public async Task Finish() { await writer; Dispose(); }
    public void Dispose() { if(!closed) { closed=true; ws.Dispose(); } }
}
