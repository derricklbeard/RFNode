// Browser logic only. No sockets, real timers, radio operations or credentials.
const {test}=require('node:test'),assert=require('node:assert/strict');
const vm=require('node:vm'),read=f=>require('node:fs').readFileSync(__dirname+'/'+f,'utf8');

function terminal(){
 const sockets=[],events={},form={},log={textContent:''};
 let binds=0,timer,closed=0,opened=0;
 const ctx={location:{pathname:'/Node/WebSockTerm.html'},
  document:{getElementById:id=>id==='form'?{addEventListener:(k,f)=>form[k]=f}:log},
  addEventListener:(k,fn)=>events[k]=fn,clearTimeout:()=>timer=null,setTimeout:fn=>timer=fn,
  WebSocket:class{constructor(url){this.url=url;this.readyState=0;sockets.push(this)}},
  OpenWebSocket(){
   binds++;
   const s=ctx.ws=new ctx.WebSocket('fixture');
   s.onopen=()=>opened++;s.onclose=()=>closed++;s.onmessage=()=>{};
  }};
 ctx.window=ctx;
 const code=read('bpq-appearance.js');
 vm.runInNewContext(code.slice(code.indexOf('// LinBPQ binds')),ctx);
 ctx.OpenWebSocket();
 return {ctx,events,form,sockets,counts:()=>[binds,opened,closed],tick:()=>timer?.(),
  close(){ctx.ws.readyState=3;ctx.ws.onclose({})}};
}
test('terminal retries handshake only and binds once',()=>{
 const t=terminal();
 t.ctx.OpenWebSocket();assert.equal(t.sockets.length,1);
 t.close();t.tick();assert.equal(t.sockets.length,2);
 t.ctx.ws.readyState=1;t.ctx.ws.onopen({});
 t.close();t.tick();assert.deepEqual(t.counts(),[1,1,1]);
 assert.equal(t.sockets.length,2);
 t.ctx.OpenWebSocket();assert.equal(t.sockets.length,3);
 assert.deepEqual(t.counts(),[1,1,1]);
 let blocked=false;
 t.form.submit({preventDefault(){},stopImmediatePropagation(){blocked=true}});
 assert.ok(blocked);
});
test('terminal retries are bounded and cancelled when leaving',()=>{
 const t=terminal();
 for(let i=0;i<3;i++){t.close();t.tick()}
 assert.equal(t.sockets.length,3);assert.deepEqual(t.counts(),[1,0,1]);
 const u=terminal();u.close();u.events.pagehide();u.tick();assert.equal(u.sockets.length,1);
});

const ports=read('private/ports.html');
function page(n){
 const state={profiles:{Test:{rf_port:n}},enabled:['Test']};
 let now=100000,delay,posts=0;
 const messages={},ctx={checks:0,portData:state,requestPending:false,refreshTimer:null,document:{hidden:false},
  Date:{now:()=>now,parse:Date.parse},AbortSignal,portPanel:{},el:()=>true,put:(k,v)=>messages[k]=v,
  render:data=>ctx.portData=data,notifyRadios(){},clearTimeout(){},setTimeout:(fn,d)=>delay=d,
  status:{stamp:100,ports:{[n]:'Test / adapter running / Port '+n+' / BPQ linked'}},
  async fetch(url,opts){
   if(url==='/status.json')return {ok:true,json:()=>ctx.status};
   if(!opts.method){ctx.checks++;return {ok:true,json:()=>({...state})}}
   posts++;assert.equal(opts.keepalive,true);
   if(ctx.drop)throw Error();
   return {ok:!ctx.reject,json:()=>ctx.reject?{error:'Settings changed. Reload first.'}:{...state}};
  }};
 vm.runInNewContext(ports.slice(ports.indexOf('let statusVersion'),ports.indexOf("document.addEventListener('visibilitychange'")),ctx);
 return {ctx,note:()=>messages['feedback-'+n],posts:()=>posts,delay:()=>delay,
  async save(){await ctx.portRequest({name:'Test',action:'activate'});await Promise.resolve()},
  async advance(seconds){now+=seconds*1000;ctx.status.stamp=now/1000;await ctx.liveStatus()}};
}
for(const n of [1,5,7,8])test('saved state precedes fresh runtime confirmation on '+n,async()=>{
 const t=page(n);await t.save();assert.match(t.note(),/Waiting/);assert.equal(t.delay(),2000);
 await t.advance(2);assert.match(t.note(),/BPQ linked/);assert.equal(t.delay(),15000);assert.equal(t.posts(),1);
});
test('timeout, missing device, stale token and dropped response never replay activation',async()=>{
 const t=page(7);t.ctx.status.ports[7]='Other / adapter running / BPQ linked';
 await t.save();await t.advance(21);assert.match(t.note(),/unconfirmed/);
 t.ctx.status.ports[7]='Test / device absent / Port 7';
 await t.save();await t.advance(2);assert.match(t.note(),/Device absent/);
 t.ctx.reject=true;await t.save();assert.match(t.note(),/Settings changed/);
 t.ctx.drop=true;await t.save();assert.match(t.note(),/Save unconfirmed/);assert.equal(t.posts(),4);assert.equal(t.ctx.checks,2);
});
