// Dashboard, monitor and proxied terminal tabs share one HTTPS origin.
(()=>{
 const key='coto.signout';
 function leave(){
  window.dispatchEvent(new Event('coto-signout'));
  document.documentElement.hidden=true;
  location.replace('/');
 }
 let initial;
 try{initial=localStorage.getItem(key)}catch{}
 window.addEventListener('storage',e=>{if(e.key===key)leave()});
 window.addEventListener('pageshow',e=>{
  if(!e.persisted)return;
  try{if(initial!==localStorage.getItem(key))leave()}catch{location.reload()}
 });
 document.addEventListener('DOMContentLoaded',()=>{
  const button=document.getElementById('sign-out');
  if(!button)return;
  button.onclick=async()=>{
   if(!confirm('Stop Tune first. Sign out all tabs using this session at this address? Other addresses and devices stay connected.'))return;
   button.disabled=true;
   try{
    const response=await fetch('/logout',{method:'POST',headers:{'X-COTO-Action':'logout'},
      cache:'no-store',redirect:'error',signal:AbortSignal.timeout(10000)});
    if(response.status!==204&&response.status!==401)throw Error();
    try{localStorage.setItem(key,String(Date.now()))}catch{}
    leave();
   }catch{
    button.disabled=false;
    document.getElementById('sign-out-result').textContent='Sign-out unconfirmed. Check your connection and try again.';
   }
  };
 });
})();
