// Xara multiplexes the waterfall and link status over a single read-only WebSocket.
window.cotoStream=(start,stop)=>{
 const button=document.createElement('button');
 button.type='button';button.className='btn';button.disabled=true;
 document.querySelector('header').append(button);
 let manual=null,mode=null,active=false,timer,request;
 function apply(){
  const next=mode!==null&&!document.hidden&&(manual??(mode==='normal'));
  if(next!==active){active=next;if(active)start();else stop()}
  button.textContent=active?'Pause stream':'Start stream';
  if(!active){const label=document.getElementById('conn');label.textContent='paused';label.className='conn'}
 }
 function cancel(){
  clearTimeout(timer);
  request?.abort();request=null;
 }
 async function check(){
  cancel();
  if(document.hidden){apply();return}
  const current=new AbortController();
  request=current;
  const timeout=setTimeout(()=>current.abort(),5000);
  let next='unavailable';
  try{
   const r=await fetch('/usage.json',{cache:'no-store',signal:current.signal});
   if(!r.ok)throw Error();
   const m=await r.json();
   if(typeof m?.low==='boolean'&&Number.isFinite(m.stamp)&&Math.abs(Date.now()/1000-m.stamp)<35)
    next=m.low?'saver':'normal';
  }catch{
   // An unavailable meter must not authorize automatic streaming.
  }finally{clearTimeout(timeout)}
  if(request!==current)return;
  request=null;
  // A manual start applies to the current restriction. A pause survives recovery.
  if(next!==mode&&next!=='normal'&&manual===true)manual=null;
  mode=next;button.disabled=false;apply();
  if(!document.hidden)timer=setTimeout(check,30000);
 }
 button.onclick=()=>{manual=!active;apply()};
 document.addEventListener('visibilitychange',check);
 window.addEventListener('pagehide',()=>{cancel();if(active){active=false;stop()}});
 window.addEventListener('pageshow',e=>{if(e.persisted)check()});
 check();
};
