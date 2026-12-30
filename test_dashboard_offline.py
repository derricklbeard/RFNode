"""Run with python test_dashboard_offline.py /path/to/firefox. No node or external requests."""
from pathlib import Path
import http.server,json,subprocess,sys,tempfile,threading
import themes

def run(browser):
    private=Path(__file__).resolve().parent/'private'
    sys.path.insert(0,str(private))
    import station
    state=json.loads((private/'profiles.json').read_bytes())
    state['station']['call']='W1ABC'
    station.migrate(state)
    st=state['station']
    state.update(kinds=station.kinds(st),names={**{i:st['port_name_'+str(i)] for i in range(1,7)},
        **{i:row['name'] for i,row in enumerate(st['extra_ports'],7)}},test_token='fixture')
    dashboard=themes.render(private/'dashboard.html')
    fixture="""<script>
    const saved="""+json.dumps(state)+""";
    window.confirm=()=>true;
    window.fetch=async(url,opt={})=>{
      let result={};
      if(url==='/radio-api'){
        const payload=opt.body&&JSON.parse(opt.body);
        if(payload?.action==='map_comment')sessionStorage.setItem('fixture',payload.comment);
        if(payload?.action==='station')sessionStorage.setItem('fixture',payload.station.map_comment);
        saved.station.map_comment=sessionStorage.getItem('fixture')||'';
        result=saved;
      }
      if(url==='/provision')result={trusted:true,hostname:'demo',lan:'192.168.1.4',address:'',admin:false};
      return new Response(JSON.stringify(result));
    };
    </script>"""
    dashboard=dashboard.replace('<script>',fixture+'<script>',1)
    test="""<!doctype html><body>WAIT<script>
    const check=(ok,note)=>{if(!ok)throw Error(note)};
    (async()=>{
     for(const width of [390,1280]){
      const frame=document.createElement('iframe');frame.width=width;
      document.body.append(frame);
      const load=async()=>{
       const done=new Promise(resolve=>frame.onload=resolve);
       frame.src='/fixture';await done;
       const d=frame.contentDocument;
       d.getElementById('station').open=true;
       await new Promise(r=>setTimeout(r,100));
       return d;
      };
      let d=await load();
      const id=k=>d.getElementById(k);
      check(!id('station-fields').disabled,'station unavailable '+id('station-result').textContent);
      check(!id('wg-editor').hidden,'trusted Wi-Fi editor unavailable');
      check(id('wg-private').type==='password','unmasked key');
      check(id('local-host').maxLength===63,'hostname');
      check(d.documentElement.scrollWidth<=width+1,'overflow '+width+' '+d.documentElement.scrollWidth);
      for(const comment of ['First comment','Edit','']){
       const input=d.querySelector('[name=map_comment]');
       input.value=comment;input.dispatchEvent(new Event('input',{bubbles:true}));
       id(comment==='Edit'?'station-form':'save-comment')[comment==='Edit'?'requestSubmit':'click']();
       await new Promise(r=>setTimeout(r,50));
       check(/saved|cleared/i.test(id('map-save-result').textContent),'save failed '+id('station-result').textContent);
       d=await load();
       check(d.querySelector('[name=map_comment]').value===comment,'map reload');
      }
      for(const [name,expected] of [['direwolf','1,800 Hz'],['ardop','1,250–1,750 Hz'],['mercury','350–2,650 Hz'],['xara','125–2,875 Hz']]){
       const done=new Promise(resolve=>frame.onload=resolve);
       frame.src=name==='xara'?'/xara/1/':'/'+name;
       await done;
       const doc=frame.contentDocument;
       for(let i=0;i<20&&!doc.getElementById('receiveAdvice');i++)await new Promise(r=>setTimeout(r,25));
       const row=doc.getElementById('receiveAdvice');
       check(row&&row.textContent.includes(expected),name+' advice');
       check(row.nextElementSibling.id===(name==='xara'?'wf-wrap':'plot'),name+' placement');
       check(row.clientWidth>0&&row.scrollWidth<=row.clientWidth+1,name+' overflow');
       if(name==='direwolf'){
        const picker=doc.getElementById('scopePorts');
        picker.value='6';picker.dispatchEvent(new Event('change'));
        check(row.textContent.includes('D-FM')&&!row.textContent.includes('SSB'),'stale packet advice');
       }
      }
      frame.remove();
     }
     document.body.textContent='PASS';location.replace('/passed');
    })().catch(e=>location.replace('/failed/'+encodeURIComponent(e.message)));
    </script>"""
    pages={'/':test.encode(),'/fixture':dashboard.encode(),'/session.js':(private/'session.js').read_bytes()}
    # Exercise the actual monitor code offline. Xara normally supplies its own HTML.
    monitorPages={'direwolf':('hf',300,0),'ardop':('ardop',0,500),'mercury':('mercury',0,2300),'xara':('vara',0,2750)}
    import re
    for name,(kind,baud,bw) in monitorPages.items():
        if name=='xara':
            page="""<html><head></head><body><header><span id="conn"></span></header>
            <main><section class="audio"></section><section class="link"></section>
            <section class="wf"><h2>Waterfall</h2><div id="wf-wrap"><canvas id="wf"></canvas></div>
            <canvas id="wf-axis"></canvas></section></main></body></html>"""
        else:
            page=(private/(name+'.html')).read_text('utf8')
        page=re.sub(r'<script[^>]*>.*?</script>|<link[^>]*>', '',page,flags=re.S)
        first=dict(name=name,rf_port=1,band='HF',baud=baud,bandwidth=bw,mode='audio',model='FTX-1',
            modem='xara500' if name=='xara' else name,interface='internal',rx_only=True)
        sample=dict(kinds={1:kind,6:'vhf'},active=name,enabled=[name,'fm'],
            profiles={name:first,'fm':dict(first,name='fm',rf_port=6,band='VHF',baud=1200,modem='direwolf')})
        mock='<script>window.cotoStream=()=>document.querySelector("header").append(document.createElement("button"));window.fetch=async u=>new Response(JSON.stringify(u==="/radio-api"?'+json.dumps(sample)+':{}));</script>'
        page=page.replace('<body', '<style>'+(private/'scope.css').read_text('utf8')+'</style><body',1)
        page=page.replace('</body>',mock+'<script src="/scope.js"></script></body>')
        pages['/xara/1/' if name=='xara' else '/'+name]=page.encode()
    pages['/scope.js']=(private/'scope.js').read_bytes()
    reports=[]
    finished=threading.Event()
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            reports.append(self.path[:180])
            if self.path.startswith(('/passed','/failed/')):finished.set()
            if self.path not in pages:return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type','application/javascript' if self.path.endswith('.js') else 'text/html; charset=utf-8')
            self.send_header('Content-Security-Policy',"default-src 'self' 'unsafe-inline'; connect-src 'none'")
            self.end_headers()
            self.wfile.write(pages[self.path])
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler) as server,tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            url=f'http://127.0.0.1:{server.server_port}/'
            if 'firefox' in Path(browser).name.lower():
                prefs={'browser.shell.checkDefaultBrowser':False,'network.proxy.type':1,
                       'network.proxy.http':'127.0.0.1','network.proxy.http_port':1,
                       'network.proxy.ssl':'127.0.0.1','network.proxy.ssl_port':1,
                       'network.proxy.no_proxies_on':'127.0.0.1','network.dns.disablePrefetch':True,
                       'network.captive-portal-service.enabled':False,'network.connectivity-service.enabled':False,
                       'datareporting.policy.dataSubmissionEnabled':False,'browser.startup.homepage_override.mstone':'ignore'}
                Path(tmp,'user.js').write_text(''.join(f'user_pref("{k}",{json.dumps(v)});\\n' for k,v in prefs.items()))
                args=[browser,'-headless','-no-remote','-profile',tmp,url]
            else:
                args=[browser,'--headless','--disable-background-networking','--disable-extensions',
                  '--no-first-run','--disable-sync','--disable-gpu','--no-default-browser-check','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                  '--user-data-dir='+tmp,url]
            with subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as proc:
                try:
                    finished.wait(16)
                    assert '/passed' in reports,(reports[-10:],proc.poll())
                finally:proc.terminate()
            print('Station dashboard and monitor notes passed desktop and mobile checks')
        finally:server.shutdown()

if __name__=='__main__':run(sys.argv[1])
