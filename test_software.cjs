// Synthetic dashboard only. No sockets or real timers.
const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm');
const html=require('node:fs').readFileSync(__dirname+'/private/dashboard.html','utf8');
const script=html.split('// Software inventory')[1].split('</script>')[0];
function fixture(){
 const requests=[],timers=new Map(),prompts=[],elements={};
 function element(tag){
  return {tag,children:[],appendChild(child){this.children.push(child)},replaceChildren(){this.children=[]},
   querySelectorAll(tag){return this.children.flatMap(c=>[...(c.tag===tag?[c]:[]),...c.querySelectorAll(tag)])},
   addEventListener(name,fn){this[name]=fn}};
 }
 const el=id=>elements[id]??=element(id);
 const document=Object.assign(element('document'),{getElementById:el,createElement:element});
 const offer={notes:'<img onerror=test>',size:123,version:'2',reboot:true};
 const data={rows:{coto:{label:'COTO',installed:'1',offer},ardop:{label:'ARDOP',installed:'1',offer}},
             valid:true,status:{busy:false,message:'Ready'},fingerprint:'verified'};
 const fetch=async(url,opt)=>{
  const job=opt.body&&JSON.parse(opt.body);requests.push({url,job});
  return {ok:true,json:async()=>job?{busy:true,message:'Queued'}:url.endsWith('?status')?data.status:data};
 };
 vm.runInNewContext(script,{document,fetch,confirm:x=>{prompts.push(x);return true},
  setTimeout:f=>timers.set(1,f)&&1,clearTimeout:id=>timers.delete(id)});
 return {el,requests,timers,prompts,data,document};
}
const tick=()=>new Promise(r=>setImmediate(r));
test('lazy inventory, individual approval, status polling and completion',async()=>{
 const {el,requests,timers,prompts}=fixture();
 assert.equal(requests.length,0);
 el('software').open=true;el('software').toggle();await tick();
 assert.equal(requests.length,1);
 assert.equal(timers.size,0);
 assert.equal(el('sw-list').children[0].children[4].textContent,'<img onerror=test> · Reboot required');
 el('sw-list').querySelectorAll('button')[0].onclick();await tick();
 assert.equal(prompts.length,1);
 assert.deepEqual(requests[1].job,{action:'install',components:['coto'],fingerprint:'verified'});
 await timers.get(1)();
 assert.equal(requests[2].url,'/software-api?status');
 assert.equal(requests[3].url,'/software-api');
 assert.equal(timers.size,0);
});
test('one approval for all and no background polling',async()=>{
 const {el,requests,timers,prompts,document}=fixture();
 el('software').open=true;el('software').toggle();await tick();
 el('sw-all').onclick();await tick();
 assert.deepEqual(requests[1].job.components,['coto','ardop']);
 assert.equal(prompts.length,1);
 document.hidden=true;document.visibilitychange();
 assert.equal(timers.size,0);
});
test('failed check preserves installed inventory and disables updates',async()=>{
 const {el,requests,data}=fixture();
 data.valid=false;
 for(const row of Object.values(data.rows))row.offer=null;
 el('software').open=true;el('software').toggle();await tick();
 assert.match(el('sw-date').textContent,/unknown/);
 assert.equal(el('sw-all').disabled,true);
 assert.equal(el('sw-list').children[0].children[1].textContent,'Installed · 1');
 await el('sw-check').onclick();
 assert.deepEqual(requests[1].job,{action:'check'});
});
