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
