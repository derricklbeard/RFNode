// Xara multiplexes the waterfall and link status over a single read-only WebSocket.
window.cotoStream=(start,stop)=>{
 const button=document.createElement('button');
 button.type='button';button.className='btn';button.disabled=true;
 document.querySelector('header').append(button);
 let manual=null,low=true,active=false,known=false,timer;
 function apply(){
  const next=known&&!document.hidden&&(manual??!low);
  if(next!==active){active=next;if(active)start();else stop()}
  button.textContent=active?'Pause stream':'Start stream';
  if(!active){const label=document.getElementById('conn');label.textContent='paused';label.className='conn'}
 }
 async function check(){
  clearTimeout(timer);
  if(document.hidden){apply();return}
  try{
   const r=await fetch('/usage.json',{cache:'no-store',signal:AbortSignal.timeout(5000)});
   if(!r.ok)throw Error();
   const m=await r.json();
   const newLow=m.low||Math.abs(Date.now()/1000-m.stamp)>35;
   if(newLow&&!low)manual=null;
   low=newLow;
  }catch{low=true}
  known=true;button.disabled=false;apply();
  if(!document.hidden)timer=setTimeout(check,30000);
 }
 button.onclick=()=>{manual=!active;apply()};
 document.addEventListener('visibilitychange',check);
 window.addEventListener('pagehide',()=>{clearTimeout(timer);active=false;stop()});
 window.addEventListener('pageshow',e=>{if(e.persisted)check()});
 check();
};
