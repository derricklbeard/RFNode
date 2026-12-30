// No radio, browser session or live network required.
const {test}=require('node:test'),assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs');
const source=fs.readFileSync(__dirname+'/private/scope.js','utf8');
const functions=source.slice(source.indexOf('function receiveAdvice('),source.indexOf('function profile()'));
const advice=vm.runInNewContext(functions+'receiveAdvice');
const hf={mode:'audio',model:'FTX-1',interface:'internal',band:'HF',baud:300};
test('Packet and APRS use the waveform, never the profile name or port number',()=>{
 const s=advice({...hf,name:'HF Packet',rf_port:5});
 assert.equal(advice({...hf,name:'HF APRS',rf_port:11}),s);
 assert.match(s,/DATA-U.*DATA SHIFT \(SSB\) at 1,500 Hz.*DSP SHIFT centered.*3,200 Hz.*1,600 and 1,800 Hz/);
 for(const band of ['VHF','UHF']){
  const fm=advice({...hf,band,baud:1200,name:'HF Packet'});
  assert.match(fm,/D-FM.*1,200 and 2,200 Hz/);
  assert.doesNotMatch(fm,/SSB|SHIFT|DATA-U/);
  for(const bandwidth of ['narrow','wide']){
   const x=advice({...hf,band,modem:'xarafm',bandwidth});
   assert.ok(x.includes(bandwidth));assert.doesNotMatch(x,/SHIFT|1,500|DATA-U/);
  }
 }
});
test('All supported HF modem spans and a model-neutral fallback',()=>{
 for(const [modem,widths] of Object.entries({ardop:[200,500,1000,2000],xara500:[500,2300,2750],mercury:[500,2300,2750]})){
  for(const bandwidth of widths){
   const p={...hf,modem,bandwidth};
   assert.ok(advice(p).replaceAll(',','').includes((1500-bandwidth/2)+'–'+(1500+bandwidth/2)+' Hz'));
   assert.doesNotMatch(advice({...p,model:'generic'}),/SHIFT|DATA-U|3,200/);
  }
 }
 for(const p of [null,{...hf,mode:'kiss'},{...hf,baud:9600},{...hf,band:'VHF'},{...hf,modem:'ardop'}, {...hf,modem:'unknown'}])
  assert.equal(advice(p),'');
});
test('One advisory above each plot, replaced on switch and removed when inactive',()=>{
 for(const dw of [true,false]){
  let row,count=0;
  const plot={before(p){row=p;count++}};
  const make=(tag,textContent)=>({tag,textContent,dataset:{},remove(){row=null},replaceChildren(){this.parts=[]},append(p){this.parts.push(p.textContent??p)}});
  const el=id=>id==='receiveAdvice'?row:id===(dw?'plot':'wf-wrap')?plot:null;
  const show=vm.runInNewContext(functions+'showReceiveAdvice',{dw,el,make});
  show(hf);show(hf);show({...hf,band:'VHF',baud:1200});
  assert.equal(count,1);assert.ok(row.parts.join('').includes('D-FM'));
  assert.ok(!row.parts.join('').includes('SSB'));show(null);assert.equal(row,null);
 }
});
