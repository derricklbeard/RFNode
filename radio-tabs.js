// Announce changes only. Each tab fetches its own authenticated snapshot.
const radioBus=typeof BroadcastChannel==='function'?new BroadcastChannel('coto.radios'):null;
function notifyRadios(){radioBus?.postMessage('changed')}
function watchRadios(current,update){
 let checking=false,again=false;
 async function check(){
  if(document.hidden)return;
  if(checking){again=true;return}
  const token=current();
  if(!token)return;
  checking=true;
  try{
   const response=await fetch('/radio-api',{cache:'no-store',signal:AbortSignal.timeout(8000)});
   if(!response.ok)return;
   const data=await response.json();
   if(current()===token&&data.test_token!==token)update(data);
  }catch{/* A failed check leaves the server's stale-edit protection in place. */}
  finally{checking=false;if(again){again=false;check()}}
 }
 radioBus?.addEventListener('message',check);
 window.addEventListener('focus',check);
 window.addEventListener('pageshow',e=>{if(e.persisted)check()});
}
