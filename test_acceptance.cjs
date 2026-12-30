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
   if(url==='/link.json')return {ok:true,json:()=>ctx.link};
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

test('fresh supervisor generation confirms ARDOP without waiting for dashboard sampler',async()=>{
 const t=page(8);t.ctx.portData.generation='new';
 t.ctx.link={generation:'old',ports:t.ctx.status.ports};
 await t.save();await t.advance(1);assert.match(t.note(),/Waiting/);assert.equal(t.delay(),750);
 t.ctx.link={generation:'new',ports:{8:'Test / adapter running / Waiting for BPQ'}};
 await t.advance(1);assert.match(t.note(),/Waiting for LinBPQ/);
 t.ctx.link.ports=t.ctx.status.ports;
 await t.advance(1);assert.match(t.note(),/BPQ linked/);assert.equal(t.posts(),1);
});

const dashboard=read('private/dashboard.html');
test('rendered scripts parse and hostname limit is visible',()=>{
 for(const file of ['dashboard','signin','ports','radio','network','telnet','direwolf','ardop','mercury','xara-select']){
  for(const m of read('private/'+file+'.html').matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)){
   new vm.Script(m[1],{filename:file});
  }
 }
 assert.match(dashboard,/Hostname \(max 63 characters\)<input id="local-host" maxlength="63"/);
});
test('44Net import, manual entry, cancellation and validation use private local requests',async()=>{
 const start=dashboard.indexOf(';(()=>{',dashboard.indexOf("el('change-login').addEventListener"));
 const code=dashboard.slice(start,dashboard.indexOf('// Software inventory'));
 const controls={},jobs=[],events={};
 const el=id=>controls[id]??={value:'',files:[],addEventListener(){},querySelectorAll:()=>[]};
 el('station').open=true;el('wg-method').value='file';
 const state={trusted:true,hostname:'test',lan:'192.168.1.4',version:'1',address:'',admin:false};
 vm.runInNewContext(code,{document:{getElementById:el},window:{addEventListener:(k,f)=>events[k]=f},
  confirm:()=>true,fetch:async(url,options)=>{
   assert.equal(url,'/provision');
   if(options.body)jobs.push(JSON.parse(options.body));
   return {ok:true,json:async()=>state};
  }});
 await new Promise(r=>setImmediate(r));
 const body='[Interface]\nAddress = fe80::1/64, 44.1.1.2/24\nPrivateKey = synthetic\n[Peer]\nPublicKey = public\nEndpoint = 44.1.1.1:42\nAllowedIPs = 0.0.0.0/0';
 async function choose(text){
  el('peer-file').files=[{size:text.length,text:async()=>text}];
  await el('peer-file').onchange();
 }
 await choose(body);
 assert.equal(el('public-ip').value,'44.1.1.2');
 assert.equal(el('wg-private').value,'synthetic');
 assert.equal(jobs.length,0);
 await el('validate-44').onclick();
 assert.equal(jobs[0].action,'validate');
 assert.equal(jobs[0].fields.PrivateKey,'synthetic');
 assert.equal(el('wg-private').value,'');
 for(const extra of ['\n[Peer]','\nPostUp = forbidden','\nEndpoint = 44.1.1.1:42']){
  await choose(body+extra);assert.equal(el('wg-private').value,'');
 }
 await choose(body);el('wg-method').value='manual';el('wg-method').onchange();
 assert.equal(el('wg-private').value,'');
 el('public-ip').value='44.1.1.2';el('wg-private').value='manual';
 await el('connect-44').onclick();
 assert.equal(jobs[1].fields.PrivateKey,'manual');assert.equal(jobs[1].admin,false);
 assert.equal(el('wg-private').value,'');
 for(const event of ['coto-signout','pagehide']){
  el('wg-private').value='test';events[event]();assert.equal(el('wg-private').value,'');
 }
 assert.doesNotMatch(code,/localStorage|sessionStorage|clipboard\./);
});
