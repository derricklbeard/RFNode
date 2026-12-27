(()=>{
 'use strict';
 const root=document.documentElement, names=PALETTE_NAMES;
 const themeKey='coto.dashboard.theme', modeKey='coto.bpq.appearance';
 const sheet=document.createElement('link');
 sheet.rel='stylesheet';
 sheet.href=document.currentScript.hasAttribute('data-xara')?'/coto-xara.css':'/coto-bpq.css';
 function restore(){
   let theme, native;
   try{
     native=localStorage.getItem(modeKey)==='native';
     theme=localStorage.getItem(themeKey);
   }catch{native=true}
   if(native){
     sheet.remove();
     root.removeAttribute('data-coto-bpq');
     return;
   }
   if(theme==='Cyberpunk')theme='Cyberpunk Neon';
   root.setAttribute('data-coto-bpq',names.includes(theme)?theme:names[0]);
   if(!sheet.isConnected)document.head.appendChild(sheet);
 }
 window.addEventListener('storage',e=>{if(!e.key||e.key===themeKey||e.key===modeKey)restore()});
 window.addEventListener('pageshow',restore);
 restore();
})();

// LinBPQ binds a form submit listener on every call. Keep its first binding
// and replace only the socket. Never replay input or reconnect a lost session.
(()=>{
 if(location.pathname.toLowerCase()!=='/node/websockterm.html'||
    typeof window.OpenWebSocket!=='function'||!window.WebSocket)return;
 const original=window.OpenWebSocket;
 let native,timer,leaving=false;
 function connect(attempt){
  clearTimeout(timer);
  if(leaving||window.ws?.readyState<2)return;
  if(!native){
   original();
   native={open:ws.onopen,message:ws.onmessage,close:ws.onclose};
   document.getElementById('form').addEventListener('submit',e=>{
    if(ws.readyState!==1){e.preventDefault();e.stopImmediatePropagation()}
   },true);
  }else window.ws=new WebSocket(ws.url);
  const socket=ws;
  let opened=false;
  socket.onmessage=native.message;
  socket.onopen=e=>{opened=true;native.open.call(socket,e)};
  socket.onclose=e=>{
   if(leaving||socket!==window.ws)return;
   if(opened||attempt>=2)return native.close.call(socket,e);
   document.getElementById('div').textContent+='Connection failed. Retrying…\r\n';
   timer=setTimeout(()=>connect(attempt+1),750*(attempt+1));
  };
 }
 window.OpenWebSocket=()=>connect(0);
 window.addEventListener('pagehide',()=>{leaving=true;clearTimeout(timer)});
 window.addEventListener('pageshow',()=>{leaving=false});
})();
