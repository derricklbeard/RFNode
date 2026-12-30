// Offline browser lifecycle and data-saver tests. No network or modem needed.
const assert=require('node:assert/strict');
const test=require('node:test');
const vm=require('node:vm');
const src=require('node:fs').readFileSync(__dirname+'/private/coto-stream.js','utf8');
const normal={low:false,stamp:1000},saver={low:true,stamp:1000};
const settle=()=>new Promise(resolve=>setImmediate(resolve));

test('logout leaves related tabs and handles failed requests',async()=>{
 const source=require('node:fs').readFileSync(__dirname+'/private/session.js','utf8');
 const events={},button={},result={},departures=[];
 let token=null,status=503;
 const listen=(name,fn)=>{events[name]=fn};
 const document={documentElement:{},addEventListener:listen,getElementById:id=>id==='sign-out'?button:result};
 vm.runInNewContext(source,{document,Event,window:{addEventListener:listen,dispatchEvent(e){assert.equal(e.type,"coto-signout")}},confirm:()=>true,AbortSignal,
   localStorage:{getItem:()=>token,setItem:(k,v)=>{assert.equal(k,'coto.signout');token=v}},
   location:{replace:url=>departures.push(url)},
   fetch:async(url,options)=>{
    assert.equal(url,'/logout');assert.equal(options.method,'POST');
    assert.equal(options.headers['X-COTO-Action'],'logout');return {status};
   }});
 events.DOMContentLoaded();
 await button.onclick();
 assert.equal(token,null);assert.equal(button.disabled,false);assert.match(result.textContent,/unconfirmed/);
 events.storage({key:'coto.dashboard.theme'});events.pageshow({persisted:true});
 assert.equal(departures.length,0);
 status=204;await button.onclick();assert.ok(token);
 events.storage({key:'coto.signout'});events.pageshow({persisted:true});
 assert.deepEqual(departures,['/','/','/']);
});

async function viewer(initial){
 const button={},label={},events={},calls=[],timers=new Map(),requests=[];
 const listen=(name,fn)=>{events[name]=fn};
 const document={hidden:false,addEventListener:listen,createElement:()=>button,
  querySelector:()=>({append(){}}),getElementById:()=>label};
 const window={addEventListener:listen};
 let reply=initial,key=0;
 vm.runInNewContext(src,{
  window,document,Date:{now:()=>1000000},AbortController,AbortSignal,
  setTimeout(fn,ms){timers.set(++key,{fn,ms});return key},
  clearTimeout(id){timers.delete(id)},
  async fetch(url,{signal}){
   requests.push({url,signal});
   if(typeof reply==='function')return reply(signal);
   if(reply==='offline')throw Error();
   const data=reply;
   return {ok:data!=='http',async json(){if(data==='invalid')throw SyntaxError();return data}};
  }
 });
 window.cotoStream(()=>calls.push('start'),()=>calls.push('stop'));
 await settle();
 async function tick(ms=30000){
  assert.equal(timers.size,1);
  const [[id,{fn,ms:delay}]]=timers;
  assert.equal(delay,ms);timers.delete(id);fn();await settle();
 }
 return {button,label,calls,events,document,requests,timers,tick,
  set(data){reply=data},poll(data){reply=data;return tick()}};
}

test('usage failure cancels an earlier manual start',async()=>{
 for(const bad of ['offline','http','invalid',null,{}, {low:false},{stamp:1000},
  {low:0,stamp:1000},{low:false,stamp:'1000'},{low:false,stamp:965},{low:false,stamp:1036}]){
  const v=await viewer(normal);
  v.button.onclick();v.button.onclick();
  await v.poll(bad);
  assert.deepEqual(v.calls,['start','stop','start','stop']);
  assert.equal(v.button.textContent,'Start stream');
  assert.equal(v.label.textContent,'paused');
  await v.poll(saver);
  assert.equal(v.calls.length,4);
  await v.poll(normal);
  assert.equal(v.calls.at(-1),'start');
 }
});

test('manual pause survives data saver, outages and recovery',async()=>{
 const v=await viewer(normal);
 v.button.onclick();
 for(const m of [saver,'offline',normal])await v.poll(m);
 assert.deepEqual(v.calls,['start','stop']);
 v.button.onclick();
 await v.poll(saver);
 assert.deepEqual(v.calls,['start','stop','start','stop']);
});

test('explicit starts persist within one restricted mode only',async()=>{
 for(const [first,second] of [[saver,'offline'],['offline',saver]]){
  const v=await viewer(first);
  assert.equal(v.button.disabled,false);
  assert.deepEqual(v.calls,[]);
  v.button.onclick();
  await v.poll(first);
  assert.deepEqual(v.calls,['start']);
  await v.poll(second);
  assert.deepEqual(v.calls,['start','stop']);
 }
});

test('timeout stops streaming and schedules a single retry',async()=>{
 const v=await viewer(normal);
 await v.poll(signal=>new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error()))));
 await v.tick(5000);
 assert.deepEqual(v.calls,['start','stop']);
 await v.poll(normal);
 assert.deepEqual(v.calls,['start','stop','start']);
});

test('hidden and restored pages ignore late responses and cancel polling',async()=>{
 const v=await viewer(normal);
 let finish;
 await v.poll(()=>new Promise(resolve=>{finish=resolve}));
 v.document.hidden=true;
 await v.events.visibilitychange();
 assert.ok(v.requests.at(-1).signal.aborted);
 v.set(saver);v.document.hidden=false;
 await v.events.visibilitychange();
 finish({ok:true,json:async()=>normal});await settle();
 assert.deepEqual(v.calls,['start','stop']);
 await v.poll(normal);
 v.events.pagehide();
 assert.equal(v.timers.size,0);
 v.events.pageshow({persisted:true});await settle();
 assert.deepEqual(v.calls,['start','stop','start','stop','start']);
 assert.equal(v.timers.size,1);
 assert.ok(v.requests.every(r=>r.url==='/usage.json'));
});

test('closing during initial check cannot start the monitor',async()=>{
 let finish;
 const v=await viewer(()=>new Promise(resolve=>{finish=resolve}));
 v.events.pagehide();
 finish({ok:true,json:async()=>normal});await settle();
 assert.deepEqual(v.calls,[]);
 assert.equal(v.timers.size,0);
});
