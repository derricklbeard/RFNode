(()=>{
'use strict';
const el=id=>document.getElementById(id), dw=!!el('packets'), mercury=document.body.hasAttribute('data-mercury'), current=Number(location.pathname.split('/')[2]);
const ardop=document.body.hasAttribute('data-ardop'),arqMonitor=mercury||ardop;
const make=(tag,text='')=>{const n=document.createElement(tag);n.textContent=text;return n};
let marks=[], lastPort='', run=false,timer,version=0,session='',seq=0,frame=0,request;
// Position every label using the same frequency-to-pixel scale as the grid.
function frequencyAxis(axis,span){
 if(Number(axis.dataset.span)===span)return;
 axis.dataset.span=span;
 axis.replaceChildren();
 const step=span>4000?1000:500;
 for(let hz=0;hz<=span;hz+=step){
  const tick=make('span',String(hz));
  tick.style.left=100*hz/span+'%';
  axis.append(tick);
 }
}
let manualFloor=null;
let waterfallScale;
function scaleWaterfall(autoFloor){
 const floor=manualFloor??Math.max(-130,Math.min(-50,Math.round(autoFloor)));
 const ceiling=floor+50;
 if(waterfallScale&&waterfallScale.dataset.floor!==String(floor)){
  waterfallScale.dataset.floor=floor;
  waterfallScale.firstElementChild.textContent=floor+' dBFS';
  waterfallScale.lastElementChild.textContent=ceiling+' dBFS';
 }
 return floor;
}
window.cotoWaterfallFloor=scaleWaterfall;
function waterfallControls(axis){
 const controls=make('div'),label=make('label','Waterfall sensitivity '),
  mode=make('select'),slider=make('input');
 controls.className='waterfallControls';
 mode.setAttribute('aria-label','Waterfall sensitivity mode');
 mode.add(new Option('Auto','auto'));
 mode.add(new Option('Manual','manual'));
 slider.type='range';slider.min=-130;slider.max=-50;slider.step=1;slider.value=-100;
 slider.setAttribute('aria-label','Waterfall floor in dBFS');slider.hidden=true;
 waterfallScale=make('div');waterfallScale.className='waterfallScale';
 waterfallScale.append(make('span'),make('i'),make('span'));
 label.append(mode);controls.append(label,slider,waterfallScale);
 axis.after(controls);
 const key='coto.monitor.waterfall';
 try{
  const saved=JSON.parse(sessionStorage.getItem(key));
  if(saved&&Number.isInteger(saved.floor)&&saved.floor>=-130&&saved.floor<=-50){
   slider.value=saved.floor;
   mode.value=saved.manual?'manual':'auto';
  }
 }catch{}
 const update=()=>{
  slider.hidden=mode.value==='auto';
  manualFloor=slider.hidden?null:Number(slider.value);
  scaleWaterfall(Number(waterfallScale.dataset.floor??-100));
  slider.setAttribute('aria-valuetext',slider.value+' dBFS');
 };
 mode.onchange=slider.oninput=()=>{
  update();
  try{sessionStorage.setItem(key,JSON.stringify({manual:!slider.hidden,floor:Number(slider.value)}))}catch{}
 };
 update();
}
function modeGuides(edges){
 return edges?.length===2?[edges[0],(edges[0]+edges[1])/2,edges[1]]:[];
}
function graph(canvas,span,lines,values){
 const w=canvas.clientWidth,h=canvas.clientHeight;
 if(!w||!h)return;
 const d=Math.min(2,devicePixelRatio||1),g=canvas.getContext('2d');
 if(canvas.width!==Math.round(w*d)||canvas.height!==Math.round(h*d)){
  canvas.width=Math.round(w*d);canvas.height=Math.round(h*d);
 }
 g.setTransform(d,0,0,d,0,0);g.clearRect(0,0,w,h);
 const css=getComputedStyle(document.body),color=k=>css.getPropertyValue('--'+k).trim();
 function line(x,y,a,b,c,size=1){g.strokeStyle=c;g.lineWidth=size;g.beginPath();g.moveTo(x,y);g.lineTo(a,b);g.stroke()}
 const step=span>4000?1000:500;
 for(let hz=step;hz<span;hz+=step)line(hz*w/span,0,hz*w/span,h,'rgba(193,221,255,.37)');
 g.save();
 if(values&&!dw)g.globalAlpha=.45;
 for(const [index,hz] of (lines||[]).entries()){
  g.setLineDash(index===1?[6,6]:[]);
  if(hz<0||hz>span)continue;
  const x=hz*w/span;
  line(x,0,x,h,'rgba(0,0,0,.82)',4);
  line(x,0,x,h,color('band')||'#ffc851',2);
 }
 g.restore();
 if(values)spectrumPlot(g,w,h,values,color,line);
}
// Spectrum levels are independent of waterfall brightness. Process every
// received bin for peak hold, but draw at most once per browser frame.
let trace=null, drawID=0;
const holdKey='coto.monitor.peakHold',HEADROOM=6;
let HOLD=3000;
function holdSelect(label){
 const picker=make('select');
 picker.id='scopeHold';picker.setAttribute('aria-label','Peak hold duration');
 for(let i=1;i<=5;i++)picker.add(new Option(i+' s',i));
 function apply(value){
  const n=/^[1-5]$/.test(value)?Number(value):3;
  HOLD=n*1000;picker.value=n;
  if(trace){trace.hold.set(trace.live);trace.until.fill(performance.now()+HOLD);queueDraw()}
 }
 let initial;
 try{initial=sessionStorage.getItem(holdKey)}catch{}
 apply(initial);
 picker.onchange=()=>{apply(picker.value);try{sessionStorage.setItem(holdKey,picker.value)}catch{}};
 label.append(picker);
}
function initSpectrum(){
 const canvas=el('spectrum'), legend=make('div');
 const axis=make('div');axis.id='spectrumAxis';axis.className='frequencyAxis';
 axis.setAttribute('aria-label','Audio frequency in hertz');canvas.after(axis);
 legend.className='specLegend';
 const live=make('span','Live'),hold=make('span','Peak hold'),value=make('b','— dBFS');
 live.className='specLive';hold.className='specHold';value.id='binPeak';
 value.title='Strongest live spectrum bin, in dB relative to digital full scale';
 holdSelect(hold);legend.append(live,hold,value);canvas.before(legend);
 canvas.setAttribute('aria-label','Audio spectrum in dBFS with adjustable peak hold');
 new ResizeObserver(queueDraw).observe(canvas);
 window.addEventListener('storage',queueDraw);
}
function queueDraw(){
 if(!drawID)drawID=requestAnimationFrame(()=>{
  drawID=0;
  if(trace)graph(el('spectrum'),trace.span,trace.lines,trace);
 });
}
function clearSpectrum(){
 trace=null;
 const c=el('spectrum');
 // graph() leaves the CSS pixel transform active. Clear in backing pixels.
 const ctx=c.getContext('2d');
 ctx.save();ctx.resetTransform();ctx.clearRect(0,0,c.width,c.height);ctx.restore();
 el('binPeak').textContent='— dBFS';
}
function sample(v,span,lines,floor,step,noise){
 const now=performance.now(),n=v.length;
 if(!trace||trace.span!==span||trace.live.length!==n||now-trace.at>4000){
  trace={at:now,span,live:new Float32Array(n),hold:new Float32Array(n).fill(-Infinity),
   until:new Float64Array(n),top:-Infinity,bottom:NaN};
 }
 frequencyAxis(el('spectrumAxis'),span);
 const t=trace,dt=Math.max(0,now-t.at);
 let peak=-Infinity,held=-Infinity;
 for(let i=0;i<n;i++){
  const db=floor+v[i]*step;
  t.live[i]=db;
  if(db>=t.hold[i]){
   t.hold[i]=db;t.until[i]=now+HOLD;
  }else if(now>t.until[i]){
   t.hold[i]=Math.max(db,t.hold[i]-.015*Math.min(dt,now-t.until[i]));
  }
  peak=Math.max(peak,db);held=Math.max(held,t.hold[i]);
 }
 t.at=now;t.lines=lines;
 // Expand instantly. Ease the lower bound upward to avoid noise-floor flutter.
 t.top=Math.max(held+HEADROOM,floor+30);
 const bottom=Math.min(noise-8,t.top-35);
 t.bottom=Math.max(floor,Number.isFinite(t.bottom)?Math.min(bottom,t.bottom+dt*.015):bottom);

 const capped=!dw&&peak>=floor+255*step;
 const label=peak<=floor?'— dBFS':(capped?'≥ ':'')+peak.toFixed(1)+' dBFS';
 const out=el('binPeak');
 if(out.textContent!==label)out.textContent=label;
 queueDraw();
}
function spectrumPlot(g,w,h,t,color,line){
 const top=t.top,bottom=t.bottom,range=top-bottom;
 const y=db=>Math.max(0,Math.min(h,(top-db)*h/range));
 const step=range>100?25:range>55?20:10;
 g.font='11px Consolas, monospace';g.textBaseline='middle';
 const ticks=[];
 for(let db=Math.floor(top/step)*step;db>bottom;db-=step){
  const pos=y(db);
  if(pos<7||pos>h-7)continue;
  line(0,pos,w,pos,color('line')||'#445363');
  ticks.push([db,pos]);
 }
 function path(bins){
  g.beginPath();
  for(let i=0;i<bins.length;i++)g.lineTo(w*i/bins.length,y(bins[i]));
 }
 g.save();
 path(t.hold);
 g.strokeStyle=color('hold-color')||'#ffc76e';g.lineWidth=1.4;g.setLineDash([4,3]);g.stroke();
 g.setLineDash([]);path(t.live);
 g.strokeStyle=color('accent')||'#55ffff';g.lineWidth=1.5;g.stroke();
 g.lineTo(w,h);g.lineTo(0,h);g.closePath();g.fillStyle=g.strokeStyle;g.globalAlpha=.13;g.fill();
 g.restore();
 for(const [db,pos] of ticks){
  g.fillStyle=color('bg')||'#0b1820';g.fillRect(0,pos-7,32,14);
  g.fillStyle=color('dim')||'#bacada';g.fillText(String(db),3,pos);
 }
}
// One dBFS scale for native Xara peaks, PCM capture and measured bench audio.
const meterFloor=-100;
const lamps={rx:{},tx:{}};
function mountMeters(root){
 for(const id of ['rx','tx']){
  const track=make('div'),fill=make('div'),labels=make('div'),value=make('output');
  track.className='peakTrack';fill.className='peakFill';labels.className='peakLabels';
  fill.id=id==='rx'?'peak':'txPeak';value.id=id+'Level';
  const title=id==='rx'?'RX peak':dw?'TX peak · Tune and test audio':'TX peak · Modem audio';
  value.setAttribute('aria-label',title);value.setAttribute('aria-live','off');
  value.textContent='—';track.append(fill);labels.append(make('span',title),value);
  root.append(track,labels);
 }
 const scale=make('div');scale.className='peakScale';
 for(let db=meterFloor;db<=0;db+=20)scale.append(make('span',String(db)));
 scale.setAttribute('aria-label','Peak scale in dBFS');root.append(scale);
}
function showPeak(id,db){
 const node=el(id+'Level'),lamp=lamps[id];
 // Xara reports -120 for silence. Never infer a reading from waterfall colors.
 const valid=Number.isFinite(db)&&db>-120;
 const fraction=valid?Math.max(0,Math.min(1,(db-meterFloor)/-meterFloor)):0;
 el(id==='rx'?'peak':'txPeak').style.width=100*fraction+'%';
 const text=valid?(db>-.05?'0.0':db.toFixed(1))+' dBFS':'—';
 if(!valid||db>=-.01){
  clearTimeout(lamp.timer);
  lamp.hot=valid;
  if(valid)lamp.timer=setTimeout(()=>{
   lamp.hot=false;node.classList.remove('alert');node.textContent=lamp.text;
  },1700);
 }
 lamp.text=text;
 node.classList.toggle('alert',!!lamp.hot);
 node.textContent=(lamp.hot?'CLIP · ':'')+text;
}
function clearWaterfall(){
 const canvas=el('wf');
 canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);
}
const landing=el('finding');
if(dw||landing)mountMeters(el('audioPeaks'));
if(!dw&&!landing){
 const wf=document.querySelector('.wf');
 if(!wf)return;
 const tools=make('div'),label=make('label','Radio port '),sel=make('select');
 sel.id='scopePorts';tools.className='scopeTools';
 const audio=document.querySelector('main>.audio'),link=make('a','Communication ports ↗');
 link.href='/communication-ports';link.target='_blank';link.rel='noopener';
 label.append(sel);tools.append(label,link);audio.before(tools);
 audio.prepend(make('h2','Audio levels'));
 const rangeLabel=make('span');rangeLabel.id='xPassband';
 wf.querySelector('h2').after(rangeLabel);
 wf.after(document.querySelector('main>.link'));
 const spec=make('canvas'),title=make('h2','Audio spectrum');
 spec.id='spectrum';title.className='scopeTitle';
 const nativeAxis=el('wf-axis'),axis=make('div');
 axis.className='frequencyAxis';axis.id='xFrequencyAxis';
 axis.setAttribute('aria-label','Audio frequency in hertz');
 nativeAxis.hidden=true;nativeAxis.after(axis,title,spec);
 waterfallControls(axis);
 const guides=make('canvas');guides.id='xGuides';el('wf-wrap').append(guides);
 // Replace the native RMS display only after the proxy delivers a peak.
 const root=make('div');root.id='audioPeaks';
 window.cotoMeter=(id,db)=>{
  if(!root.isConnected){
   mountMeters(root);
   el('rx').before(root);
   for(const n of document.querySelectorAll('.audio .meter,.audio .scale,.audio #clip'))n.style.display='none';
  }
  showPeak(id,db);
 };
 // The native Xara page already reports stale, closed and paused streams.
 const conn=el('conn');
 new MutationObserver(()=>{
  if(conn.classList.contains('up'))return;
  if(root.isConnected){showPeak('rx',null);showPeak('tx',null)}
  clearSpectrum();clearWaterfall();
  for(const id of ['state','level','bps','sn','afc','tries','buffer','modulation'])el(id).textContent='—';
  el('state').className='state';el('peer').textContent=el('dir').textContent='';
  for(const id of ['busy','ptt','clip'])el(id).classList.remove('on');
 }).observe(conn,{attributes:true,attributeFilter:['class']});
 window.cotoSpectrum=(v,lo,range,span,edges)=>{
  if(!span||document.hidden)return;
  // Xara UI encodes from -130 dBFS. The waterfall spans 50 dB.
  const step=50/range;
  sample(v,span,modeGuides(edges),-130,step,-130+lo*step+6);
  frequencyAxis(axis,span);
  const rangeText=edges?.length===2?Math.round(edges[0])+'–'+Math.round(edges[1])+' Hz audio band':'';
  if(rangeLabel.textContent!==rangeText)rangeLabel.textContent=rangeText;
  graph(guides,span,modeGuides(edges));
 };
}
initSpectrum();
if(landing){
 el('axis').classList.add('frequencyAxis');
 frequencyAxis(el('axis'),3000);
 waterfallControls(el('axis'));
 graph(el('guides'),3000,[]);
}
const ports=el('scopePorts');
let fastRate=false;
if(ports){
 const rate=make('select'),label=make('label','Refresh rate ');
 rate.id='scopeRate';
 rate.add(new Option(dw?'Standard · 10 fps':'Standard · 11.7 fps','standard'));
 rate.add(new Option(dw?'Fast · 16.7 fps':'Fast · 18.8 fps','fast'));
 rate.options[1].disabled=true;
 label.append(rate);
 ports.closest('label').after(label);
 rate.onchange=()=>{
  fastRate=rate.value==='fast'&&!rate.options[1].disabled;
  window.cotoScopeFast=fastRate;
  if(dw&&run)select();
  if(!dw)document.dispatchEvent(new Event('cotoScopeRate'));
 };
 rate.disabled=!!landing;
 if(!landing)fetch('/scope-rates.json',{cache:'no-store',signal:AbortSignal.timeout(3000)})
  .then(r=>r.ok?r.json():null)
  .then(r=>{rate.options[1].disabled=r?.fast!==1})
  .catch(()=>{});
}
let snapshot=0, signature='';
// Use the dashboard's bounded bench test, never the modem's native TX commands.
let radioData, busy=false, tone=null, radioBus;
const panel=make('div'), gain=make('input'), readout=make('output'), key=make('button'), note=make('small');
if(!landing){
 panel.className='scopeTune';panel.hidden=true;
 const label=make('label','Transmit audio drive');
 gain.type='range';gain.id='scopeDrive';gain.min=mercury?-20:-30;gain.max=0;gain.step=1;
 label.htmlFor=gain.id;readout.setAttribute('for',gain.id);label.append(readout);
 key.type='button';key.id='scopeTune';key.className='btn';key.disabled=true;
 note.id='scopeNote';key.setAttribute('aria-describedby',note.id);
 const safety=make('small','Tune keys the radio for up to 25 s. Use a rated dummy load and low power.');
 panel.append(label,gain,key,note,safety);
 el('spectrumAxis').after(panel);
}
// Match the audio configuration generated by radios.py. APRS carried over
// packet uses the same tones. A profile's display name never selects a mode.
function receiveAdvice(p){
 if(!p||p.mode!=='audio')return '';
 const ftx=/^(?:yaesu\s+)?ftx-?1$/i.test((p.model||'').trim());
 const packet=!p.modem||p.modem==='direwolf';
 if(p.band==='VHF'||p.band==='UHF'){
  const mode=ftx&&p.interface==='internal'?'D-FM':'FM';
  if(packet&&p.baud===1200)
   return p.band+' · Please select '+mode+' and match the channel width to the local station. Pass both 1,200 and 2,200 Hz tones.';
  if(p.modem==='xarafm'&&['wide','narrow'].includes(p.bandwidth))
   return p.band+' · Please select '+mode+' and match the channel width to the local station. Xara '+p.bandwidth+' describes the modem, not the radio filter.';
  return '';
 }
 if(p.band!=='HF')return '';
 let target;
 if(packet&&p.baud===300){
  target='Pass both 1,600 and 1,800 Hz tones (center 1,700 Hz).';
 }else{
  const widths={ardop:[200,500,1000,2000],mercury:[500,2300,2750],xara500:[500,2300,2750]};
  if(!Object.hasOwn(widths,p.modem)||!widths[p.modem].includes(p.bandwidth))return '';
  const half=p.bandwidth/2,hz=n=>n.toLocaleString('en-US');
  target='Pass '+hz(1500-half)+'–'+hz(1500+half)+' Hz around 1,500 Hz.';
 }
 const setup=ftx?'Please select DATA-U. Keep DATA SHIFT (SSB) at 1,500 Hz. Start with DSP SHIFT centered and WIDTH at 3,200 Hz.':
  'Please select upper sideband data mode and check the receive filter.';
 return 'HF · '+setup+' '+target;
}

function showReceiveAdvice(p){
 const plot=el(dw?'plot':'wf-wrap');
 if(!plot)return;
 const text=receiveAdvice(p);
 let row=el('receiveAdvice');
 if(!text){row?.remove();return}
 if(!row){
  row=make('p');row.id='receiveAdvice';
  plot.before(row);
 }
 if(row.dataset.advice===text)return;
 row.dataset.advice=text;
 row.replaceChildren(make('strong','Note'), ' · ');
 for(const part of text.split(/(\d[\d,]*(?:–[\d,]+)? Hz|DATA-U|D-FM|DSP SHIFT|WIDTH)/))
  row.append(/^(?:\d|DATA-U|D-FM|DSP SHIFT|WIDTH)/.test(part)?make('strong',part):part);
}

function profile(){
 return radioData?.enabled.map(n=>radioData.profiles[n]).find(p=>p.rf_port===Number(ports.value));
}
function renderTune(message=''){
 const p=profile();
 showReceiveAdvice(p);
 panel.hidden=!p||p.mode!=='audio'||p.band!=='HF'||(ardop?p.modem!=='ardop':mercury?p.modem!=='mercury':dw?p.baud!==300:p.modem!=='xara500');
 if(panel.hidden)return;
 const reason=p.setup?'Complete device setup in Radio Profiles.':
  !radioData.test_token||!Number.isInteger(p.drive_db)?'Refresh radio settings.':
  !radioData.devices?.audio?.includes(p.audio)?'Reconnect the audio device and refresh.':'';
 const blocked=reason||!p.rx_only&&'Switch to receive only in Radio Profiles before tuning.'||
  !['RTS','DTR'].includes(p.ptt)&&'Tune requires RTS or DTR control.'||
  !radioData.devices?.serial?.includes(p.serial)&&'Reconnect the PTT device and refresh.'||'';
 gain.value=p.drive_db;readout.textContent=gain.value+' dB';
 gain.disabled=!!reason||busy||(dw&&!p.rx_only);
 key.disabled=!!blocked||busy;
 key.textContent='Tune · '+(dw&&!arqMonitor?1700:1500)+' Hz';
 key.setAttribute('aria-pressed','false');
 note.textContent=message||blocked||'Adjust while tuning. Stop or timeout saves the applied drive.';
}
function lockRadio(on){
 busy=on;
 if(on)snapshot++;
 for(const c of [ports,el('wf-on'),document.querySelector('header button')]){
  if(!c)continue;
  if(on&&!c.disabled){c.disabled=true;c.dataset.scopeLock='1'}
  if(!on&&c.dataset.scopeLock){delete c.dataset.scopeLock;c.disabled=false}
 }
}
async function post(payload,ending=false){
 const r=await fetch('/radio-api',{method:'POST',keepalive:ending,
  headers:{'X-COTO-Action':'radio','Content-Type':'application/json'},
  body:JSON.stringify(payload),signal:AbortSignal.timeout(ending?9000:7000)});
 const res=await r.json();
 if(!r.ok)throw Object.assign(Error(res.error||'Radio request failed.'),{rejected:r.status===400});
 return res;
}
async function syncRadio(message){
 radioBus?.postMessage('changed');
 const name=profile()?.name;
 key.disabled=gain.disabled=true;
 note.textContent=message||'Checking saved drive…';
 try{
  const data=await readRadios();
  lockRadio(false);
  applyRadios(data);
  const p=profile();
  if(p?.name===name)note.textContent=message||'Tone stopped · Saved '+p.drive_db+' dB. Check PTT release.';
 }catch{
  lockRadio(false);key.disabled=gain.disabled=true;
  note.textContent='Check PTT and reload to verify the saved drive.';
 }
}
gain.oninput=()=>{
 readout.textContent=gain.value+' dB';
 if(tone?.running){tone.next=+gain.value;sendLevel(tone)}
};
gain.onchange=async()=>{
 if(busy||gain.disabled)return;
 const p=profile(),drive_db=+gain.value;
 if(!p||drive_db===p.drive_db)return;
 lockRadio(true);key.disabled=gain.disabled=true;note.textContent='Saving drive…';
 try{
  radioData=await post({action:'save',profile:{...p,drive_db},token:radioData.test_token});
  lockRadio(false);renderTune('Saved '+drive_db+' dB · '+p.name);
  radioBus?.postMessage('changed');
 }catch(e){await syncRadio(e.message)}
};
async function sendLevel(t){
 if(t.sending)return;
 t.sending=true;
 try{
  while(t===tone&&t.running&&t.next!==null){
   const drive_db=t.next;t.next=null;
   await post({action:'tune_level',token:t.token,name:t.name,drive_db});
   await new Promise(resolve=>setTimeout(resolve,190));
  }
 }catch(e){if(t===tone&&t.running)stopTone(t)}
 finally{t.sending=false}
}
function stopTone(t){
 if(t!==tone||t.stopping)return;
 t.running=false;t.stopping=true;gain.disabled=true;key.disabled=true;
 key.textContent='Stopping…';clearTimeout(t.timer);
 if(!t.starting||document.hidden)command(t,'tune_stop');
}
async function command(t,action){
 const start=action==='test',end=action==='tune_stop',id=++t.generation;
 try{
  const res=await post(start?{action,name:t.name,test:'tune',drive_db:t.drive,token:t.token}:{action,token:t.token},end);
  if(t!==tone||id!==t.generation)return;
  if(start){t.starting=false;t.token=res.test_token}
  if(!res.active){
   tone=null;clearTimeout(t.timer);
   key.setAttribute('aria-pressed','false');
   key.textContent='Tune · '+(dw&&!arqMonitor?1700:1500)+' Hz';
   await syncRadio(res.error);
   return;
  }
  if(t.stopping&&!end&&start){command(t,'tune_stop');return}
  t.running=!t.stopping&&res.remaining>0;
  gain.disabled=!t.running;
  key.disabled=false;
  key.textContent='Stop · '+Math.ceil(res.remaining)+' s';
  note.textContent='Transmitting · '+t.name+' · '+(dw&&!arqMonitor?1700:1500)+' Hz';
  t.timer=setTimeout(()=>command(t,'tune_status'),650);
 }catch(e){
  if(t!==tone||id!==t.generation)return;
  if(start&&e.rejected){
   tone=null;await syncRadio(e.message);return;
  }
  t.starting=false;t.running=false;gain.disabled=true;
  key.disabled=false;key.textContent='Stop · check PTT';
  note.textContent='Check radio PTT now. The Pi limits Tune to 25 seconds.';
  if(!t.stopping){stopTone(t);return}
  t.stopping=false;
  t.timer=setTimeout(()=>command(t,'tune_status'),1000);
 }
}
key.onclick=()=>{
 if(tone){stopTone(tone);return}
 const p=profile();
 if(busy||panel.hidden||key.disabled||!p?.rx_only||p.band!=='HF'||document.hidden)return;
 lockRadio(true);gain.disabled=true;
 key.setAttribute('aria-pressed','true');key.textContent='Stop · starting…';
 note.textContent='Requesting tone…';
 tone={name:p.name,token:radioData.test_token,drive:p.drive_db,starting:true,generation:0,next:null};
 command(tone,'test');
};
function leaveRadio(){if(tone)stopTone(tone)}
window.addEventListener('pagehide',leaveRadio);
document.addEventListener('visibilitychange',()=>{if(document.hidden)leaveRadio()});

async function readRadios(){
 const r=await fetch('/radio-api',{cache:'no-store',signal:AbortSignal.timeout(8000)});
 if(!r.ok)throw Error();
 return r.json();
}
async function populate(){
 if(busy)return;
 const id=++snapshot;
 const data=await readRadios();
 if(id===snapshot&&!busy)applyRadios(data);
}
function applyRadios(data){
 const allowed=ardop?['ardop']:mercury?['mercury']:dw?['hf','vhf','uhf']:['vara','fm'];
 const list=data.enabled.map(k=>data.profiles[k]).filter(p=>p?.mode==='audio'&&allowed.includes(data.kinds[p.rf_port]))
  .sort((a,b)=>a.rf_port-b.rf_port);
 const preferred=list.find(p=>p.name===data.active)||list[0];
 const chosen=list.find(p=>p.rf_port===(dw?Number(lastPort):current))||preferred;
 if(!dw&&chosen&&chosen.rf_port!==current){
  showReceiveAdvice(null);
  location.replace('/xara/'+chosen.rf_port+'/');return;
 }
 if(landing){landing.textContent='Activate a VARA HF or VARA FM profile in Communication ports, then refresh.';return}
 if(!dw&&!chosen){showReceiveAdvice(null);location.replace('/xara/');return}
 const next=JSON.stringify(list.map(p=>[p.rf_port,p.name,p.baud,p.bandwidth]));
 radioData=data;
 if(signature===next){renderTune();return}
 signature=next;
 ports.replaceChildren();
 for(const p of list){
  const opt=new Option(p.rf_port+' · '+p.name,p.rf_port);
  opt.dataset.width=p.bandwidth||'';opt.dataset.baud=p.baud||'';ports.add(opt);
 }
 ports.disabled=!chosen;
 if(chosen)ports.value=chosen.rf_port;
 else ports.add(new Option('No active ports',''));
 if(dw)select();
 renderTune();
}
function refresh(){
 populate().catch(()=>{
  showReceiveAdvice(null);
  if(landing)landing.textContent='Could not check active ports. Reload to retry.';
  else if(!ports.length){
   ports.disabled=true;
   ports.add(new Option(dw?'Ports unavailable':'Port '+current,''));
   if(dw)el('signal').textContent='Reload to refresh radio ports.';
  }
 });
}
ports.onchange=()=>{if(busy)return;if(dw){select();renderTune()}else {showReceiveAdvice(null);location.href='/xara/'+Number(ports.value)+'/'}};
if(typeof BroadcastChannel==='function'){
 radioBus=new BroadcastChannel('coto.radios');
 radioBus.onmessage=()=>{if(!document.hidden)refresh()};
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
window.addEventListener('pageshow',e=>{if(e.persisted)refresh()});
if(!dw){refresh();return}
const waterfall=el('wf'),g=waterfall.getContext('2d');
let row=g.createImageData(waterfall.width,1),waterfallNoise=null;
const colors=[[2,6,20],[5,30,94],[0,133,201],[0,228,207],[254,190,54],[255,78,24],[255,255,255]];
const palette=Array.from({length:256},(_,i)=>{
 const a=i*5.999/255,j=Math.floor(a);
 return colors[j].map((v,k)=>v+(colors[j+1][k]-v)*(a-j)).concat(255);
});
el('axis').classList.add('frequencyAxis');
el('axis').setAttribute('aria-label','Audio frequency in hertz');
frequencyAxis(el('axis'),3000);
waterfallControls(el('axis'));
function paint(v){
 if(!v.length)return;
 if(waterfall.width!==v.length){
  waterfall.width=v.length;row=g.createImageData(v.length,1);
 }
 const p20=v.slice().sort()[Math.floor(v.length*.2)];
 waterfallNoise=waterfallNoise===null?p20:.95*waterfallNoise+.05*p20;
 const floor=(scaleWaterfall(-127.5+waterfallNoise*.5-6)+127.5)*2;
 const scaled=Uint8ClampedArray.from(v,x=>x===0?0:(x-floor)*2.55);
 for(let i=0;i<v.length;i++)row.data.set(palette[scaled[i]],i*4);
 g.drawImage(waterfall,0,0,v.length,waterfall.height-1,0,1,v.length,waterfall.height-1);g.putImageData(row,0,0);
 if(!txPreview)sample(v,3000,marks,-127.5,.5,-127.5+waterfallNoise*.5);
}
let telemetry={},lastStatusPoll=-Infinity,txPreview=null;
function renderTxSpectrum(preview){
 if((preview?.id??null)===txPreview)return;
 txPreview=preview?.id??null;
 const title=el('spectrumTitle');
 if(title)title.textContent=preview?'TX test spectrum · Digital audio':'Audio spectrum';
 clearSpectrum();
 if(!preview)return;
 const tones=preview.baud===300?[1600,1700,1800]:[1200,1700,2200];
 const bins=Uint8Array.from(atob(preview.bins),c=>c.charCodeAt(0));
 sample(bins,3000,tones,-127.5,.5,-120);
}
function renderTelemetry(data){
 telemetry=data;
 showPeak('tx',data.tx_peak);
 const old=el('modemLog');
 if(old.hidden===false){
  const lines=data.events||[];
  const next=lines.map(([stamp,text])=>new Date(stamp*1000).toISOString().slice(11,19)+'  '+text).join('\n');
  if(old.textContent!==(next||'Waiting for modem events'))old.textContent=next||'Waiting for modem events';
 }
 if(!arqMonitor){renderTxSpectrum(data.tx_spectrum);return}
 if(ardop)return;
 const now=Number.isFinite(data.stamp)?data.stamp:Date.now()/1000;
 const points=(data.snr||[]).filter(([stamp,db])=>Number.isFinite(db)&&stamp<=now&&stamp>now-300);
 const chart=el('snrPlot'),w=chart.clientWidth,h=chart.clientHeight;
 el('snrReading').textContent=points.length?points.at(-1)[1].toFixed(1)+' dB · Last decode':'Waiting for a decoded S/N report';
 if(!w||!h)return;
 const dpr=Math.min(2,devicePixelRatio||1);
 if(chart.width!==Math.round(w*dpr)||chart.height!==Math.round(h*dpr)){chart.width=Math.round(w*dpr);chart.height=Math.round(h*dpr)}
 const g=chart.getContext('2d'),css=getComputedStyle(document.body);
 g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,w,h);
 const low=Math.min(-20,...points.map(p=>Math.floor(p[1]/10)*10));
 const high=Math.max(30,...points.map(p=>Math.ceil(p[1]/10)*10));
 const y=db=>10+(high-db)/(high-low)*(h-20);
 const left=32;
 g.font='10px monospace';g.textBaseline='middle';
 for(let db=low;db<=high;db+=10){
  const py=y(db);
  g.strokeStyle=css.getPropertyValue('--line');g.beginPath();g.moveTo(left,py);g.lineTo(w,py);g.stroke();
  g.fillStyle=css.getPropertyValue('--dim');g.fillText(String(db),0,py);
 }
 g.fillStyle=css.getPropertyValue('--accent');
 for(const [stamp,db] of points){
  const x=left+Math.max(0,Math.min(1,1-(now-stamp)/300))*(w-left-3);
  g.beginPath();g.arc(x,y(db),2,0,Math.PI*2);g.fill();
 }
}
el('logMode').onchange=()=>{
 const trace=el('logMode').value==='modem';
 el('modemLog').hidden=!trace;el('packets').hidden=trace||arqMonitor;
 el('clear').hidden=trace||arqMonitor;
 renderTelemetry(telemetry);
};
function reset(){
 renderTelemetry({});lastStatusPoll=-Infinity;
 session='';seq=frame=0;
 waterfallNoise=null;g.clearRect(0,0,waterfall.width,waterfall.height);el('packets').replaceChildren();
 showPeak('rx',null);clearSpectrum();
 el('decodeStatus').textContent='Waiting for receiver';
}
function select(){
 halt();lastPort=ports.value;
 const opt=ports.selectedOptions[0],baud=Number(opt?.dataset.baud);
 const bw=Number(opt?.dataset.width);
 // Dire Wolf's default A prefilter extends beyond each AFSK tone by
 // 0.87 baud at 300 baud and 0.155 baud at 1200 baud.
 const afsk=baud===300?[1600,1800,.87]:baud===1200?[1200,2200,.155]:null;
 if(arqMonitor&&bw){
  marks=[1500-bw/2,1500,1500+bw/2];
  el('markers').textContent=bw+(ardop?' Hz max · ':' Hz · ')+marks[0]+'–'+marks[2]+' Hz audio band · Center 1500 Hz';
 }else if(afsk&&!arqMonitor){
  const [mark,space,margin]=afsk;
  marks=[mark-baud*margin,(mark+space)/2,space+baud*margin];
  el('markers').textContent=baud+' baud · '+marks[0]+'–'+marks[2]+' Hz RX filter · Center '+marks[1]+' Hz';
 }else{
  marks=[];
  el('markers').textContent='';
 }
 reset();graph(el('guides'),3000,marks);
 if(!opt||ports.disabled){document.querySelector('header button').hidden=true;el('signal').textContent='Activate '+(ardop?'an ARDOP HF':mercury?'a Mercury HF':'a Dire Wolf')+' profile in Communication ports, then refresh.';el('conn').textContent='Offline';return}
 document.querySelector('header button').hidden=false;
 el('signal').textContent=run?'Connecting…':'Stream paused';
 if(run)poll(version);
}
const pollInterval=300, pendingRows=[];
let rowTimer;
function discardRows(){
 clearTimeout(rowTimer);rowTimer=undefined;pendingRows.length=0;
}
function halt(){version++;clearTimeout(timer);request?.abort();discardRows()}
async function readBatch(response){
 if(!response.headers.get('Content-Type')?.startsWith('application/octet-stream')){
  // An older monitor process can still be running after a UI update.
  const m=await response.json();
  for(const row of m.rows)row[2]=Uint8Array.from(atob(row[2]),c=>c.charCodeAt(0));
  return m;
 }
 const bytes=new Uint8Array(await response.arrayBuffer());
 let offset=bytes.indexOf(10);
 if(offset<0)throw Error();
 const m=JSON.parse(new TextDecoder().decode(bytes.subarray(0,offset++)));
 for(const row of m.rows){
  const size=row[2];
  if(size!==512&&size!==0)throw Error();
  row[2]=bytes.subarray(offset,offset+size);offset+=size;
 }
 if(offset!==bytes.length)throw Error();
 return m;
}
function level(peak){
 const db=20*Math.log10(Math.max(peak,1)/32768);
 showPeak('rx',peak?db:null);
}
function showRow(){
 rowTimer=undefined;
 if(!pendingRows.length||!run||document.hidden)return;
 const started=performance.now();
 const [,peak,bins]=pendingRows.shift();
 level(peak);paint(bins);
 rowTimer=setTimeout(showRow,Math.max(0,(fastRate?60:100)-(performance.now()-started)));
}
async function poll(id){
 if(id!==version||!run||document.hidden)return;
 const started=performance.now();
 let delay=pollInterval;
 request=new AbortController();
 const abort=setTimeout(()=>request.abort(),3200);
 try{
  const includeStatus=started-lastStatusPoll>=800;
  const r=await fetch('/dw-scope/'+Number(lastPort)+'?after='+session+'-'+seq+'-'+frame+'&bins=512&raw=1'+(includeStatus?'&status=1':'')+(fastRate?'&rate=fast':''),{cache:'no-store',signal:request.signal});
  if(!r.ok)throw Error();
  const m=await readBatch(r);
  if(id!==version)return;
  if(mercury!==(m.modem==='mercury')||ardop!==(m.modem==='ardop')){refresh();throw Error()}
  if(m.session!==session){
   discardRows();
   if(session&&busy){leaveRadio();return}
   if(session){session='';signature='';await populate();return}
   reset();session=m.session;
  }
  el('conn').textContent=m.live?'Live':'Waiting';
  const width=arqMonitor?m.bandwidth:m.baud;
  const mode=ardop?'ARDOP HF':mercury?'Mercury HF':'Dire Wolf';
  const units=ardop?' Hz max':mercury?' Hz':' baud';
  const detail=Number.isFinite(width)&&width>0?width+units:'—';
  el('signal').textContent=m.error||(m.live?'RX · '+mode+' · '+detail:'Waiting for shared audio');
  if(m.telemetry){lastStatusPoll=started;renderTelemetry(m.telemetry)}
  // Advance the cursor on receipt. Limit playback lag after a slow request.
  if(m.rows.length)seq=m.rows[m.rows.length-1][0];
  if(!m.live){
   discardRows();level(0);clearWaterfall();waterfallNoise=null;
   if(!txPreview&&trace)clearSpectrum();
  }
  else if(m.rows.length){
   pendingRows.push(...m.rows);
   const limit=2*pollInterval/(fastRate?60:100);
   if(pendingRows.length>limit)pendingRows.splice(0,pendingRows.length-limit);
   if(rowTimer===undefined)showRow();
  }
  el('decodeStatus').textContent=arqMonitor?(m.connected?'LinBPQ linked · Port '+lastPort:'Waiting for LinBPQ'):m.connected?'Received frames · UTC · Latest 40':'Waiting for Dire Wolf KISS';
  for(const [n,t,src,dest,kind,length,text] of m.frames){
   frame=n;
   const li=make('li');li.append(make('small',new Date(t*1000).toISOString().slice(11,19)+' '),make('b',src+' → '+dest),' · '+kind+' · '+length+' B');
   if(text)li.append(make('div',text));
   el('packets').prepend(li);
   if(el('packets').children.length>40)el('packets').lastChild.remove();
  }
 }catch{
  if(id!==version)return;
  if(el('conn').textContent!=='Offline'){clearWaterfall();waterfallNoise=null}
  discardRows();delay=3000;el('conn').textContent='Offline';el('signal').textContent='Check port activation and shared audio. Retrying…';
  renderTelemetry({});lastStatusPoll=-Infinity;
  clearSpectrum();el('decodeStatus').textContent='Receiver unavailable';showPeak('rx',null);
 }finally{
  clearTimeout(abort);
  // Account for HTTP time without starting overlapping requests.
  const next=delay===pollInterval?Math.max(25,delay-(performance.now()-started)):delay;
  if(id===version&&run)timer=setTimeout(()=>poll(id),next);
 }
}
el('clear').onclick=()=>el('packets').replaceChildren();
window.addEventListener('resize',()=>graph(el('guides'),3000,marks));
window.addEventListener('storage',()=>requestAnimationFrame(()=>graph(el('guides'),3000,marks)));
refresh();
window.cotoStream(()=>{run=true;if(ports.length)select()},()=>{
 run=false;halt();if(ports.disabled)return;renderTelemetry({});clearSpectrum();el('signal').textContent='Stream paused';el('decodeStatus').textContent='Paused';showPeak('rx',null);
});
})();
