// Dashboard, monitor and proxied terminal tabs share one HTTPS origin.
(()=>{
 const key='coto.signout';
 function leave(){
  document.documentElement.hidden=true;
  location.replace('about:blank');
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
   if(!confirm('Stop Tune first. Sign out and blank all COTO tabs at this address? Your browser may still reuse your login. Close all private windows or quit the browser to finish. Other addresses and devices stay connected.'))return;
   button.disabled=true;
   try{
    const response=await fetch('/logout',{method:'POST',headers:{'X-COTO-Action':'logout'},
      cache:'no-store',redirect:'error',signal:AbortSignal.timeout(10000)});
    if(response.status!==204)throw Error();
    try{localStorage.setItem(key,String(Date.now()))}catch{}
    leave();
   }catch{
    button.disabled=false;
    document.getElementById('sign-out-result').textContent='Sign-out unconfirmed. Close all private windows or quit the browser.';
   }
  };
 });
})();
