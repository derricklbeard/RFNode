// Exercise browser polling with a virtual clock and synthetic responses.
const assert=require('node:assert/strict');
const vm=require('node:vm');
const src=require('node:fs').readFileSync(__dirname+'/private/scope.js','utf8');
const polling=src.slice(src.indexOf('const pollInterval='),src.indexOf("el('clear').onclick"));

async function check(modem,fastRate){
 const step=fastRate?60:100, timers=new Map(), draws=[], requests=[], levels=[];
 let now=0,key=0,seq=0,bytes=0,count=300/step;
 const ctx={
  fastRate,mercury:modem==='mercury',ardop:modem==='ardop',arqMonitor:modem!=='direwolf',
  run:true,version:0,session:'s',lastPort:'4',seq:0,frame:0,lastStatusPoll:-Infinity,
  performance:{now:()=>now},document:{hidden:false},AbortController,TextDecoder,atob,
  setTimeout(fn,delay){timers.set(++key,{at:now+delay,fn});return key},
  clearTimeout(id){timers.delete(id)},
  el:()=>({style:{}}),clip:db=>levels.push(db),paint:v=>draws.push([now,v[0]]),
  renderTelemetry(){},clearSpectrum(){},
  async fetch(url){
   const p=new URL(url,'https://example.invalid').searchParams;
   requests.push([now,p.get('after'),p.get('rate'),p.get('raw'),p.has('status')]);
   const rows=Array.from({length:count},()=>[++seq,16384,512]);
   const meta={session:'s',modem,live:true,rows,frames:[],telemetry:p.has('status')?{}:null};
   const body=Buffer.concat([Buffer.from(JSON.stringify(meta)+'\n'),...rows.map(([n])=>Buffer.alloc(512,n))]);
   bytes+=body.length;
   return new Response(body,{headers:{'Content-Type':'application/octet-stream'}});
  }
 };
 vm.runInNewContext(polling,ctx);
 async function until(end){
  while(timers.size){
   const [id,{at,fn}]=[...timers].sort((a,b)=>a[1].at-b[1].at)[0];
   if(at>=end)break;
   timers.delete(id);now=at;await fn();
  }
 }
 await ctx.poll(0);
 await until(60000);
 assert.equal(requests.length,200);
 assert.equal(draws.length,60000/step);
 requests.forEach((r,i)=>assert.deepEqual(r,[i*300,'s-'+i*300/step+'-0',fastRate?'fast':null,'1',i%3===0]));
 draws.forEach((r,i)=>assert.deepEqual(r,[i*step,(i+1)%256]));
 assert.equal(levels.length,draws.length);
 assert.ok(levels.every(db=>Math.abs(db+6.02)<.001));
 let baseline=0;
 for(const [t] of draws){
  const rows=[[1+t/step,16384,Buffer.alloc(512).toString('base64')]];
  const telemetry=t%(Math.ceil(800/step)*step)===0?{}:null;
  baseline+=Buffer.byteLength(JSON.stringify({session:'s',modem,live:true,rows,frames:[],telemetry}));
 }
 assert.ok(bytes<baseline*.75);
 console.log(modem,step+'ms',requests.length,'requests',draws.length,'rows',baseline,'->',bytes,'body bytes/min');

 // After a stall, keep two batches. Pausing must cancel polling and playback.
 count=25;
 await until(60001);
 assert.deepEqual(draws.at(-1),[60000,(seq-600/step+1)%256]);
 ctx.halt();
 await until(63000);
 assert.equal(draws.length,60000/step+1);
 assert.equal(requests.length,201);
 // Losing the stream invalidates the last readings and forces a status refresh.
 let cleared=0;
 const fields={},node=id=>fields[id]??={style:{}};
 Object.assign(ctx,{el:node,fetch:async()=>{throw Error('offline')},lastClip:now,
  renderTelemetry:data=>{assert.equal(Object.keys(data).length,0);cleared++},
  clearSpectrum:()=>{cleared++}});
 await ctx.poll(ctx.version);
 assert.equal(cleared,2);
 assert.equal(node('conn').textContent,'Offline');
 assert.equal(ctx.lastStatusPoll,-Infinity);
 assert.equal(ctx.lastClip,-5000);
 assert.equal(levels.at(-1),-120);
 ctx.halt();
 const old=await ctx.readBatch(Response.json({rows:[[1,0,'AP8=']]}));
 assert.deepEqual([...old.rows[0][2]],[0,255]);
 for(const body of ['{}','{"rows":[[1,0,512]]}\nabc','{"rows":[]}\nx','{"rows":[[1,0,1]]}\nx']){
  await assert.rejects(ctx.readBatch(new Response(body,{headers:{'Content-Type':'application/octet-stream'}})));
 }
}
function checkBands(){
 const select=src.slice(src.indexOf('function select(){'),src.indexOf('const pollInterval='));
 const preview=src.slice(src.indexOf('function renderTxSpectrum('),src.indexOf('function renderTelemetry('));
 for(const [baud,width,expected,tones] of [
  [300,0,[1339,1700,2061],[1600,1700,1800]],
  [1200,0,[1014,1700,2386],[1200,1700,2200]],
  [9600,0,[],null],
  [0,500,[1250,1500,1750],null],
  [0,2000,[500,1500,2500],null],
  [0,2300,[350,1500,2650],null]
 ]){
  let rx,tx;
  const ctx={ports:{value:'5',selectedOptions:[{dataset:{baud,width}}]},
   arqMonitor:!!width,ardop:width===2000,mercury:width===2300,run:false,
   halt(){},reset(){},el:()=>({}),document:{querySelector:()=>({})},
   graph:(_,max,marks)=>rx=[...marks],sample:(_,max,marks)=>tx=[...marks],
   txPreview:null,clearSpectrum(){},atob,baud};
  vm.runInNewContext(select+'\nselect()',ctx);
  assert.deepEqual(rx,expected);
  if(tones){
   vm.runInNewContext(preview+'\nrenderTxSpectrum({id:1,baud,bins:"AA=="})',ctx);
   assert.deepEqual(tx,tones);
  }
 }
}
function checkTelemetry(){
 const nodes={},el=id=>nodes[id]??={style:{},clientWidth:0,hidden:false};
 const ctx={el,ardop:false,arqMonitor:true};
 vm.runInNewContext(src.slice(src.indexOf('let telemetry='),src.indexOf("el('logMode').onchange")),ctx);
 ctx.renderTelemetry({stamp:1000,snr:[[700,8],[970,-2.5],[1010,11]],tx_peak:0,events:[[970,'decoded']]});
 assert.equal(el('snrReading').textContent,'-2.5 dB · Last decode');
 assert.equal(el('txLevel').textContent,'0.0 dBFS · Bench audio');
 assert.equal(el('modemLog').textContent,'00:16:10  decoded');
 ctx.renderTelemetry({});
 assert.match(el('snrReading').textContent,/Waiting/);
 assert.equal(el('txLevel').textContent,'—');
 assert.equal(el('txPeak').style.width,'0%');
 assert.equal(el('modemLog').textContent,'Waiting for modem events');
}
function checkGuidesAndHold(){
 const pattern=[],g={setTransform(){},clearRect(){},beginPath(){},moveTo(){},lineTo(){},
  stroke(){},save(){},restore(){},setLineDash:d=>pattern.push([...d])};
 const canvas={clientWidth:600,clientHeight:150,getContext:()=>g};
 let now=0;
 const ctx={dw:false,devicePixelRatio:1,document:{},getComputedStyle:()=>({getPropertyValue:()=>''}),
  performance:{now:()=>now},frequencyAxis(){},el:()=>({}),queueDraw(){}};
 vm.runInNewContext(src.slice(src.indexOf('function modeGuides'),src.indexOf('function holdSelect'))+
   src.slice(src.indexOf('function sample('),src.indexOf('function spectrumPlot(')),ctx);
 ctx.graph(canvas,3000,ctx.modeGuides([1250,1750]));
 assert.deepEqual(pattern,[[],[6,6],[]]);
 for(const seconds of [1,2,3,4,5]){
  vm.runInContext('trace=null;HOLD='+seconds*1000,ctx);
  now=0;
  ctx.sample([200],3000,[],-130,.5,-100);
  // Feed continuous rows. A four-second gap resets a stalled stream.
  while(now<seconds*1000){
   now+=100;
   ctx.sample([100],3000,[],-130,.5,-100);
  }
  assert.equal(vm.runInContext('trace.hold[0]',ctx),-30);
  now+=100;
  ctx.sample([100],3000,[],-130,.5,-100);
  assert.equal(vm.runInContext('trace.hold[0]',ctx),-31.5);
 }
}
async function test(){
 checkTelemetry();
 checkGuidesAndHold();
 checkBands();
 for(const modem of ['direwolf','mercury','ardop'])for(const fast of [false,true])await check(modem,fast);
}
test().catch(e=>{console.error(e);process.exitCode=1});
