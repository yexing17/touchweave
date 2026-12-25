// Local fake of the Scrcpy Mask subset used by Tests.cs. No real device traffic.
import http from 'node:http';
import {createHash} from 'node:crypto';
import {spawn} from 'node:child_process';
import assert from 'node:assert/strict';
const id='192.0.2.1:32000';
const device={device_id:id,scid:'10123456',device_size:[2400,1080],socket_ids:['main_video','main_control']};
let paired=false,connected=false,started=false;
const actions=[];
const server=http.createServer(async(req,res)=>{
  let raw=''; for await(const chunk of req)raw+=chunk;
  const body=raw?JSON.parse(raw):null;
  let data=null;
  switch(req.url){
    case '/api/device/adb_pair': assert.deepEqual(body,{address:'192.0.2.1:31000',code:'123456'});paired=true;break;
    case '/api/device/device_list': data={controlled_devices:started?[device]:[],adb_devices:connected?[{id,status:'device'}]:[]};break;
    case '/api/device/adb_connect': assert.ok(paired);assert.equal(body.address,id);connected=true;break;
    case '/api/device/control_device': assert.ok(connected);assert.deepEqual(body,{device_id:id,video:true,audio:false});data={scid:device.scid,device_id:id};started=true;break;
    default: assert.fail(req.url);
  }
  res.end(JSON.stringify({code:200,message:'ok',data}));
});
server.on('upgrade',(req,s)=>{
  assert.ok(started);assert.equal(req.url,'/api/ws/connect');
  const accept=createHash('sha1').update(req.headers['sec-websocket-key']+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
  s.write(`HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
  const payload=Buffer.from(JSON.stringify({type:'ScrcpyDeviceList',devices:[device]}));
  assert.ok(payload.length>125 && payload.length<256);
  s.write(Buffer.concat([Buffer.from([129,126,0,payload.length]),payload]));
  let buf=Buffer.alloc(0);
  s.on('data',chunk=>{
    buf=Buffer.concat([buf,chunk]);
    while(buf.length>=6){
      const len=buf[1]&127;assert.ok(len<126);
      if(buf.length<len+6)return;
      const frame=buf.subarray(6,6+len);
      for(let i=0;i<len;i++)frame[i]^=buf[2+i%4];
      const msg=JSON.parse(frame.toString());
      assert.deepEqual(msg,{type:'InjectTouchEvent',pointer_id:2,action:msg.action,x:320,y:280,w:2400,h:1080});
      actions.push(msg.action);buf=buf.subarray(len+6);
    }
  });
  s.on('end',()=>s.end());
});
server.listen(0,'127.0.0.1',()=>{
  const child=spawn('bin/Tests.exe',[String(server.address().port)],{stdio:'inherit',timeout:15000});
  child.on('exit',code=>{server.close();assert.equal(code,0);assert.deepEqual(actions,['Down','Up']);console.log('OK mock ADB pair, connect, mirror and WebSocket touches');});
});
