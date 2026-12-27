from pathlib import Path
import re
colors='0b1820 eef6f6 9eb7c2 30414a 72ebc2 abc2cb 132a36 29424e 38515b a3bdc7 ffc481 f2f7fa 173442 2c4b58 76e6bf 0a2a29'.split()

def palette(name,values,extra):
 return 'html[data-theme="'+name+'"]{'+''.join('--c'+key+':#'+val+';' for key,val in zip(colors,values.split(),strict=True))+'--hot:#'+dict(extra).get('strong','ff5366')+';--heading:#'+dict(extra).get('h2','72ebfa')+';--title:#'+dict(extra).get('h1','ebfcff')+';}'
css=palette('Cyberpunk Neon','080719 f4f2ff c5b4ff 583b88 35ffe0 c8bfe4 17102f 8e42cd 553682 b9a9eb ffe269 f5f0ff 1d143b 613b99 21f2ff 080719',[('strong','ff52bc'),('h2','ff65c3'),('a:after','58f6ff'),('a:first-child:after','080719'),('h1','f7f4ff')])
css+=palette('Afterglow','10081a f7efff efbaff 613768 ffea45 cdbddf 24102f a24882 734168 cbacdf 63faff fcf2ff 2d143d 884076 ff58b8 18041b',[('strong','ff66bf'),('h2','ffe750'),('h1','fff264'),('a:after','ff86cb'),('a:first-child:after','18041b')])
css+=palette('Patina','1b1b1a e6deca b9ad98 51493f 94bdab c6bba9 2c272a 776453 554b46 bbaa9e dbab77 e6decd 30302c 534f44 85a89b 171e1b',[('strong','c79a77'),('h2','d3ae78'),('a:after','9bb8a9'),('a:first-child:after','171e1b'),('h1','ecdfc2')])
css+=palette('Dusty Plum','211d23 e9dbcf bca7ab 53454c 9fbcb2 c5b2ac 332a33 785960 614e57 bea7ab ddb284 ecdbd2 372e35 604e56 c99182 241b20',[('strong','d99b89'),('h2','dcaa98'),('a:after','b8a3bd'),('a:first-child:after','241b20'),('h1','e7d4be')])
css+=palette('Dead Air','101410 dedcc4 a2ab8c 414b35 a8d382 b0b399 1c241c 70734b 485339 a6ae8b eaa454 e0dfc4 232a20 48523a d99a49 19190f',[('strong','e1a454'),('h2','dba255'),('a:after','a1bb7e'),('a:first-child:after','19190f'),('h1','f5bb64'),('.meters b','b7d78f')])
css+=palette('Night Watch','101516 d9dfd4 93a6a2 384644 a4d893 a4b5ae 1a2425 52665e 404d49 a4b4ac f49b66 d9dfd4 202c2c 435852 9fbd86 111a17',[('strong','ec9261'),('h2','de9467'),('a:after','b4c69a'),('a:first-child:after','111a17'),('h1','b7da9e'),('.meters b','b7da9e')])
css+=palette('Cyberpunk Signal','05090f eafaff 93c4d3 296177 65ffd4 86aaba 0c1e2b 386377 265364 89bbcb ffcf7e dcf6ff 102632 335b70 50edff 03141c',[])
css+=palette('Classic',' '.join(colors),[('strong','ffc481'),('h2','76e6bf'),('h1','eef6f6')])
status_colors=css
import base64,random,math,shutil
font_path=Path(__file__).resolve().with_name('BlackOpsOne-Regular.ttf')
license_text=Path(__file__).parent.joinpath('OFL.txt').read_text(encoding='utf8')
rng=random.Random(145050)
def wear(strength):
 paths=[]
 for i in range(strength):
  x,y=rng.randrange(256),rng.randrange(96)
  w=rng.choice([1,1,1,2,2,3,4]) if i%18 else rng.randrange(6,22)
  h=rng.choice([1,1,1,2,3])
  dy=round(w*rng.choice([-.6,-.3,-.1,.2,.1]))
  paths.append(f'M{x} {y}l{w} {dy} -{w//2} {h}Z')
 svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="96"><mask id="chips"><rect width="256" height="96" fill="white"/><path fill="black" opacity=".88" d="{"".join(paths)}"/></mask><rect width="256" height="96" fill="white" mask="url(#chips)"/></svg>'
 return 'url(data:image/svg+xml;base64,'+base64.b64encode(svg.encode()).decode()+')'
css+='@font-face{font-family:Relay;src:url("/coto-relay.ttf") format("truetype");font-display:swap}'
for tag,density in [('h1',1750),('h2',450)]:
 mask=wear(density)
 css+='html[data-theme="Dead Air"] '+tag+'{--wear:'+mask+';-webkit-mask-image:var(--wear);mask-image:var(--wear)}'
names=['Dead Air','Night Watch','Patina','Dusty Plum','Cyberpunk Neon','Cyberpunk Signal','Afterglow','Classic']
picker='<label class="theme">Theme <select aria-label="Dashboard theme" id="coto-theme">'+''.join('<option>'+n+'</option>' for n in names)+'</select></label>'
control="""
.theme{position:relative;display:inline-flex;align-items:center;gap:6px;height:1.2em}
.theme select{font:inherit;background:var(--c173442,#173442);color:var(--cf2f7fa,#f2f7fa);border:1px solid var(--c38515b,#38515b);border-radius:6px;padding:4px;cursor:pointer}
.theme select:focus-visible{outline:2px solid var(--c76e6bf,#76e6bf)}
@media(max-width:560px){
 .theme{font-size:12px;padding:0 2px;color:var(--c76e6bf,#76e6bf)}
 .theme:after{content:'▾'}
 .theme select{position:absolute;left:0;top:-13px;width:100%;height:42px;opacity:0;font-size:16px}
 .theme:focus-within{outline:2px solid currentColor}
 header{gap:6px;font-size:12px}
}
"""
js="""<script>
(()=>{
 const key='coto.dashboard.theme', choices=THEMES;
 function apply(value){
   if(value==='Cyberpunk')value='Cyberpunk Neon';
   const theme=choices.includes(value)?value:choices[0];
   document.documentElement.dataset.theme=theme;
   const select=document.getElementById('coto-theme');
   if(select)select.value=theme;
 }
 function restore(){try{apply(localStorage.getItem(key))}catch{apply(choices[0])}}
 restore();
 document.addEventListener('DOMContentLoaded',()=>{
   const select=document.getElementById('coto-theme');
   if(!select)return;
   select.value=document.documentElement.dataset.theme;
   select.addEventListener('change',()=>{
     apply(select.value);
     try{localStorage.setItem(key,select.value)}catch{}
   });
 });
 window.addEventListener('storage',e=>{if(e.key===key||e.key===null)restore()});
 window.addEventListener('pageshow',e=>{if(e.persisted)restore()});
})();
</script>""".replace('THEMES',repr(names))

aliases={'142b2e':'0a2a29','245464':'173442','37505e':'38515b','45606b':'9eb7c2','456573':'9eb7c2','b2c8cf':'abc2cb','b2c8d1':'abc2cb'}
pages=('ports.html','dashboard.html','radio.html','telnet.html','network.html')
radio_tabs=Path(__file__).with_name('radio-tabs.js').read_text('utf8')
wave="""<div class="spectrum" title="Receive audio · last 2 seconds · 20 ms peaks">
<svg aria-hidden="true" viewBox="0 0 300 60" preserveAspectRatio="none">
<path d="M0 30H300" stroke="var(--rule)"/>
<path id="rx-bars" stroke="var(--ice)" stroke-width="1.5"/>
<path id="rx-hot" stroke="var(--hot)" stroke-width="1.5"/>
</svg><span id="rx-level">RX · Connecting</span></div>"""
paths=['M12 12v10M9 22l3-10 3 10M8 6Q2 11 8 16M16 6Q22 11 16 16M5 3Q-4 11 5 19M19 3Q28 11 19 19M11 10h2v2h-2Z','M3 21v-3q0-4 7-4t7 4v3M10 3a4 4 0 1 1-.1 0M17 7h6M20 4v6','M2 4h20v16H2ZM6 9l3 3-3 3m6 0h6','M3 6h18M3 12h18M3 18h18M7 3v6M16 9v6M9 15v6','M3 3h18v7H3ZM3 14h18v7H3ZM6 6h3M6 17h3','M2 4h20v13H10l-5 4v-4H2ZM6 9h12M6 12h8','M2 5h20v14H2ZM2 6l10 7 10-7','M2 20q0-6 7-6t7 6M9 4a4 4 0 1 1-.1 0M16 5q6 3 0 7M17 14q5 1 5 6','M3 6h18v10h-6v3H9v-3H3ZM8 6v5M12 6v5M16 6v5','M3 5h4v4H3ZM17 15h4v4h-4ZM7 7h10q6 0 0 5H7q-6 0 0 5h10','M10 2h4v4h-4ZM2 16h5v5H2ZM17 16h5v5h-5ZM12 6v5M4 16v-5h16v5','M3 3v18h19M7 17v-5M12 17V6M17 17V9M22 17V3']

hud="""
body{--ice:var(--c76e6bf);--rule:var(--c30414a);min-height:100vh;background:linear-gradient(90deg,#42758b0a 1px,transparent 1px),linear-gradient(#42758b0a 1px,transparent 1px),radial-gradient(ellipse at 40% 0,var(--c173442),transparent 62%),var(--c0b1820);background-repeat:repeat,repeat,no-repeat,no-repeat;background-size:32px 32px,32px 32px,auto,auto;color:var(--ceef6f6);font-family:Consolas,monospace}
header,footer{color:var(--c9eb7c2);letter-spacing:1px;border-color:var(--rule)}
header strong{color:var(--ice);font:18px Relay;letter-spacing:3px}
.theme select{color:var(--cf2f7fa);background:var(--c132a36);border:1px solid var(--c29424e);border-radius:0;text-transform:uppercase}
main>.line{gap:16px}
h1{font:clamp(34px,6vw,60px)/1.2 Relay;color:var(--title);letter-spacing:0;text-shadow:2px 2px var(--rule);transform:skew(-8deg)}
#health{font:700 14px Consolas,monospace;text-transform:uppercase;letter-spacing:1px;color:var(--c72ebc2)}
p{font-size:14px;color:var(--cabc2cb)}
.spectrum{display:flex;flex-direction:column;flex:1;min-width:0;height:58px;margin-top:16px;color:var(--ice);font:11px/14px Consolas,monospace;text-align:center;letter-spacing:1px}
.spectrum svg{display:block;width:100%;height:44px}
#rx-level{white-space:nowrap}
#rx-level.warn{color:var(--cffc481)}
@media(max-width:680px){main>.line{gap:4px 12px}.spectrum{order:3;flex-basis:100%;margin:0 0 6px;height:52px}.spectrum svg{height:38px}}
section,a{position:relative;isolation:isolate;border:0;border-radius:0;--shape:polygon(0 0,calc(100% - 13px) 0,100% 13px,100% 100%,10px 100%,0 calc(100% - 10px));clip-path:var(--shape);background:var(--c29424e)}
section::before,a::before{content:'';position:absolute;inset:1px;z-index:-1;clip-path:var(--shape);background:linear-gradient(105deg,var(--c173442),var(--c132a36))}
section{background:var(--ice);padding:21px}
section::before{background:repeating-linear-gradient(0deg,#63ddee05 0 1px,transparent 1px 4px),linear-gradient(120deg,var(--c173442),var(--c132a36))}
section::after{content:'';position:absolute;bottom:0;right:24px;width:92px;height:6px;background:repeating-linear-gradient(-55deg,var(--ice) 0 3px,transparent 3px 6px)}
section .line b{font:16px Relay;letter-spacing:1px;text-transform:uppercase;color:var(--ice)}
#rf{color:var(--cffc481)}
.meters{border-color:var(--rule)}
.meters b{font:bold 18px Consolas,monospace;color:var(--title)}
.meters div{border-left:2px solid var(--c29424e);padding-left:12px}
small{color:var(--ca3bdc7);text-transform:uppercase;font-size:11px;letter-spacing:1px}
h2{display:flex;align-items:center;gap:10px;color:var(--heading);font:15px Relay;letter-spacing:1.6px;text-transform:uppercase}
h2:before{content:'';height:13px;width:21px;background:repeating-linear-gradient(-65deg,var(--hot) 0 3px,transparent 3px 6px)}
h2:after{content:'';flex:1;height:6px;background:linear-gradient(var(--rule),var(--rule)) left center/100% 1px no-repeat,repeating-linear-gradient(90deg,var(--c29424e) 0 1px,transparent 1px 6px) right/70px 100% no-repeat}
a{display:flex;align-items:center;gap:12px;color:var(--cf2f7fa);text-transform:uppercase;letter-spacing:.6px;font:bold 15px/22px Consolas,monospace;padding:15px 18px;background:var(--c2c4b58)}
a:after{margin-left:auto;color:var(--ice);font-size:18px}
a:is(:hover,:focus-visible){color:var(--c0a2a29);background:var(--ice)}
a:is(:hover,:focus-visible):before{background:var(--ice)}
a:is(:hover,:focus-visible):after{color:var(--c0a2a29)}
a svg{display:block;width:20px;height:20px;flex:none;color:var(--ice)}
a:hover svg,a:focus-visible svg{color:inherit}
footer{font-size:11px;text-transform:uppercase}
@media(max-width:640px){#health{font-size:12px}header{letter-spacing:0}section{padding:15px}.meters b{font-size:15px}a{font-size:14px;gap:9px;padding:14px}h2{font-size:14px}header strong{font-size:14px}}

#health.warn{color:var(--cffc481)}
#rf{overflow-wrap:anywhere}
#account summary{font-weight:bold;text-transform:uppercase;letter-spacing:1px}
#account input,#account button{border-radius:0}
.theme select{max-width:100%}
.meters b{color:var(--ceef6f6)}
html[data-theme="Dead Air"] .meters b{color:#b7d78f}
html[data-theme="Night Watch"] .meters b{color:#b7da9e}
@media(max-width:540px){.meters div{padding-left:7px}.meters b{font-size:clamp(12px,3.65vw,15px)}.theme select{padding:0}header strong{letter-spacing:1px}}
"""

forms="""
h1,h2,legend{font-family:Relay,monospace;font-weight:400;text-transform:uppercase;letter-spacing:1px;color:var(--heading)}
h1{font-size:clamp(22px,6vw,32px);color:var(--title);text-shadow:2px 2px var(--rule);transform:skew(-6deg)}
h2{font-size:17px}
legend{font-size:15px;padding:0 8px}
fieldset,form{min-width:0;border:1px solid var(--ice);border-radius:0;background:linear-gradient(125deg,var(--c173442),var(--c132a36));box-shadow:inset 4px 0 var(--rule)}
fieldset{padding:16px}
body input,body select,body button{border-radius:0;font-size:16px;color:var(--ceef6f6);min-width:0}
body input,body select{background:var(--c0b1820)}
body button{font-weight:bold;clip-path:polygon(0 0,calc(100% - 8px) 0,100% 8px,100% 100%,8px 100%,0 calc(100% - 8px))}
button:focus-visible{box-shadow:inset 0 0 0 3px var(--ceef6f6)}
button:hover:enabled{filter:brightness(1.2)}
body label,body small,body p,body output{overflow-wrap:anywhere}
body a{font-weight:bold;text-transform:uppercase;letter-spacing:1px}
header{border-color:var(--rule)}
@media(max-width:400px){body main{padding:20px 12px}fieldset,form{padding:12px}body{font-size:15px}}
"""
def render(file):
    source=file.read_text(encoding='utf8')
    before,style=source.split('<style>',1)
    style,body=style.split('</style>',1)
    style=re.sub('#([a-f0-9]{6})',lambda m:'var(--c'+aliases.get(m[1],m[1])+',#'+m[1]+')',style)
    if file.name=='dashboard.html':
        assert body.count('<!-- dashboard-theme -->')==1
        body=body.replace('<!-- dashboard-theme -->',picker).replace('</h1>','</h1>'+wave)
        assert body.count('id="coto-theme"')==1
        ordered=[paths[8],paths[0],'M3 4h7v6H3zM14 14h7v6h-7zM6 10v7h8M10 7h7v7',*paths[2:8],
                 'M2 12h4l3-8 5 16 3-8h5','M3 13v-2m4 7V6m5 15V3m5 15V6m4 7v-2','M2 12h4l3-8 6 16 3-8h4M4 5l2 2m12 10 2 2','M2 12h4l3-8 6 16 3-8h4',*paths[8:]]
        internal=r'<a (?!href="https://)[^>]+>'
        assert len(re.findall(internal,body))==len(ordered)
        icons=iter(ordered)
        body=re.sub(internal,lambda m:m[0]+'<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="'+next(icons)+'"/></svg>',body)
        styles=css+control+hud
    else:
        styles=css+hud.splitlines()[1]+forms
    if file.name in ('ports.html','radio.html','dashboard.html'):
        if '<script>' not in body:raise ValueError('Missing radio script in '+file.name)
        body=body.replace('<script>','<script>\n'+radio_tabs+'\n',1)
    return before+js+'<script defer src="/session.js"></script><style>'+style+'/* '+license_text+' */'+styles+'</style>'+body

def write_bpq():
    # Share the dashboard colors and background without serving the dashboard.
    rules=dict(re.findall(r'html\[data-theme="([^"]+)"\]\{([^}]+)\}',status_colors))
    assert set(rules)==set(names)
    public={name.lower().replace(' ','-'):(name,':root{'+rules[name]+'}'+hud.splitlines()[1]) for name in names}
    Path('work/private/status_colors.py').write_bytes(('# Generated by themes.py\nPALETTES = '+repr(public)+'\n').encode())
    # Share the dashboard palettes, heading font and Dead Air texture.
    import json
    sheet=css.replace('data-theme=', 'data-coto-bpq=')+Path('work/bpq-style.css').read_text(encoding='utf8')
    src=Path('work/bpq-appearance.js').read_text(encoding='utf8')
    out=Path('work/private')
    session=Path(__file__).with_name('private').joinpath('session.js').read_bytes()
    (out/'coto-bpq.js').write_bytes(session+b'\n'+src.replace('PALETTE_NAMES',json.dumps(names)).encode())
    (out/'coto-bpq.css').write_bytes(('/* '+license_text+' */\n'+sheet).encode())
    # Xara's CSP permits same-origin resources only. Use the dashboard's real
    # palette and typeface without inline CSS or changes to its security policy.
    shutil.copyfile(font_path,out/'coto-relay.ttf')
    xara=status_colors.replace('data-theme=', 'data-coto-bpq=')+hud.splitlines()[1]
    xara+=Path('work/xara-style.css').read_text(encoding='utf8')
    (out/'coto-xara.css').write_bytes(('/* '+license_text+' */\n'+xara).encode())

if __name__=='__main__':
    write_bpq()
    dest=Path('work/themed')
    dest.mkdir(exist_ok=True)
    # File previews have no nginx root. Keep the same font beside the pages.
    shutil.copyfile(font_path,dest/'coto-relay.ttf')
    for name in pages:
        html=render(Path('work/private')/name).replace('url("/coto-relay.ttf")','url("coto-relay.ttf")')
        (dest/name).write_bytes(html.encode())
