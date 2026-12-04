"""两页共用的哑光浮雕表面；焦点及状态另有不依赖阴影的提示。"""

BASE = r'''
:root{
 color-scheme:light;
 --surface:#e0e5ec;
 --ink:#263346;
 --muted:#4d5c70;
 --accent:#3157c4;
 --accent-pressed:#2849ac;
 --shadow-light:rgba(255,255,255,.85);
 --shadow-dark:rgba(163,177,198,.60);
 --raised:-6px -6px 12px var(--shadow-light),6px 6px 12px var(--shadow-dark);
 --inset:inset -6px -6px 12px var(--shadow-light),inset 6px 6px 12px var(--shadow-dark);
 --small-raised:-3px -3px 7px var(--shadow-light),3px 3px 7px var(--shadow-dark);
 --small-inset:inset -3px -3px 7px var(--shadow-light),inset 3px 3px 7px var(--shadow-dark);
}
*,*::before,*::after{box-sizing:border-box;border:0}
html{scroll-behavior:auto;scroll-padding-top:24px}
body{margin:0;background:var(--surface);color:var(--ink);font:16px/1.7 system-ui,"Segoe UI","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
button,input,select,textarea{font:inherit;color:var(--ink);background:var(--surface);border-radius:16px}
button,a,input,select,textarea,summary,[tabindex]{-webkit-tap-highlight-color:transparent}
input,select,textarea{width:100%;min-width:0;padding:13px 16px;box-shadow:var(--inset);outline:3px solid transparent;outline-offset:4px}
input::placeholder,textarea::placeholder{color:var(--muted);opacity:1}
textarea{resize:vertical;min-height:128px;line-height:1.7}
select{appearance:none;padding-right:42px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 16 16'%3E%3Cpath d='m4 6 4 4 4-4' fill='none' stroke='%23263346' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 16px center}
button{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:46px;padding:12px 20px;box-shadow:var(--raised);font-weight:650;cursor:pointer;line-height:1.5;transition:box-shadow 140ms ease,color 140ms ease;background-color:var(--surface);outline:3px solid transparent;outline-offset:4px}
button.secondary,button.ghost{background:var(--surface);color:var(--ink)}
button:active:not(:disabled),button[aria-pressed=true]{box-shadow:var(--inset);text-decoration:underline;text-underline-offset:4px}
.primary,#start{background:var(--accent);color:#fff;box-shadow:var(--raised)}
.primary:active:not(:disabled),#start:active:not(:disabled){background:var(--accent-pressed);box-shadow:inset 4px 4px 9px rgba(15,35,100,.45),inset -4px -4px 9px rgba(255,255,255,.20)}
button:disabled,.primary:disabled,#start:disabled{background:var(--surface);color:var(--muted);opacity:1;cursor:not-allowed;box-shadow:var(--small-inset);text-decoration:line-through;text-decoration-thickness:1px}
input:disabled,select:disabled,textarea:disabled{color:var(--muted);cursor:not-allowed;opacity:1}
:where(a,button,input,select,textarea,summary,[tabindex]):focus-visible{outline:3px solid var(--accent);outline-offset:4px}
:where(button,summary,a):focus-visible{transition:none}
input[type=checkbox],input[type=radio]{appearance:none;display:inline-grid;place-content:center;flex:0 0 23px;width:23px;height:23px;min-height:23px;margin:3px 0 0;padding:0;border-radius:7px;box-shadow:var(--small-raised);cursor:pointer}
input[type=checkbox]::before{content:"✓";font:800 19px/1 system-ui;color:var(--ink);visibility:hidden}
input[type=radio]{border-radius:50%}
input[type=radio]::before{content:"●";font-size:13px;visibility:hidden}
input[type=checkbox]:checked,input[type=radio]:checked{box-shadow:var(--small-inset)}
input[type=checkbox]:checked::before,input[type=radio]:checked::before{visibility:visible}
input[type=file]{line-height:1.6;padding:12px;cursor:pointer;overflow:hidden;font-size:13px}
input[type=file]::file-selector-button{font:inherit;font-weight:650;min-height:38px;padding:8px 13px;margin:0 12px 0 0;color:var(--ink);background:var(--surface);border:0;border-radius:11px;box-shadow:var(--small-raised);cursor:pointer}
a{color:var(--accent);text-decoration:underline;text-underline-offset:4px;text-decoration-thickness:1px;border-radius:5px;overflow-wrap:anywhere}
a:hover{text-decoration-thickness:2px}
h1,h2,h3,h4{color:var(--ink);line-height:1.35;font-weight:720}
p{margin:8px 0;color:var(--muted)}
label{display:block;font-weight:650;margin:20px 0 9px}
.small,.hint,.sub{font-size:13px;line-height:1.75;color:var(--muted)}
.scope{white-space:pre-wrap;font-size:14px}
details{min-width:0}details summary{color:var(--ink);font-size:14px;font-weight:650;cursor:pointer;padding:8px 0;border-radius:8px}
details[open]>summary{font-weight:750;text-decoration:underline;text-underline-offset:5px}
pre,code{font-family:ui-monospace,Consolas,monospace;background:var(--surface);color:var(--ink)}
pre{white-space:pre-wrap;overflow:auto;overflow-wrap:anywhere;padding:16px;border-radius:16px;box-shadow:var(--small-inset);font-size:13px;line-height:1.75}
code{padding:1px 4px;font-size:12px;overflow-wrap:anywhere;border-radius:5px}
.note,.msg{min-height:24px;overflow-wrap:anywhere;font-size:14px}
.error,.msg.bad,.qr-state.bad{color:var(--ink);font-weight:650}
.error:not(:empty)::before,.msg.bad:not(:empty)::before,.qr-state.bad:not(:empty)::before{content:"!";display:inline-flex;align-items:center;justify-content:center;vertical-align:baseline;width:20px;height:20px;margin-right:7px;border-radius:50%;color:var(--surface);background:var(--ink);font-weight:800;font-size:13px;line-height:1}
.error:not(:empty){text-decoration:underline;text-decoration-style:dotted;text-underline-offset:5px}
.hidden{display:none}
.eyebrow{font-size:12px;font-weight:750;letter-spacing:.16em;color:var(--muted);text-transform:uppercase;margin:0 0 10px}
.surface-link{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:11px 17px;box-shadow:var(--small-raised);background:var(--surface);border-radius:14px;font-size:14px;font-weight:650;text-decoration:none;white-space:nowrap}
.surface-link:active{box-shadow:var(--small-inset);text-decoration:underline}
@media(hover:hover){button:not(:disabled):hover{color:var(--accent)}.primary:not(:disabled):hover,#start:not(:disabled):hover{color:#fff;background:var(--accent-pressed)}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
@media(forced-colors:active){button,input,textarea,select,.surface-link,summary{outline:1px solid ButtonText;outline-offset:2px}:where(a,button,input,select,textarea,summary,[tabindex]):focus-visible{outline:3px solid Highlight}input[type=checkbox]:checked::before{color:Highlight}}
'''

COURSE = r'''
main{max-width:1192px;margin:0 auto;padding:48px 32px 56px}
header{display:flex;justify-content:space-between;align-items:center;gap:32px;margin-bottom:36px}
header>div{max-width:740px}h1{font-size:34px;letter-spacing:-.035em;margin:0 0 14px}
header p{font-size:15px;max-width:640px}
h2{font-size:21px;margin:0 0 20px;letter-spacing:-.02em}
.layout{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(290px,1fr);gap:32px;align-items:start}
.layout>*,.layout section,form{min-width:0}
section{background:var(--surface);border-radius:28px;box-shadow:var(--raised);padding:30px;margin-bottom:32px}
section>form>label:first-child,form>.row:first-child label{margin-top:0}
.row{display:flex;gap:18px;align-items:flex-end;margin-top:20px}.row>div{flex:1;min-width:0}.row label{font-size:14px;margin:0 0 10px}
button{margin:17px 9px 0 0}#start{min-width:154px;margin-top:26px;min-height:50px}
#course-form>.small{margin:11px 0 18px}
.option{display:flex;align-items:flex-start;gap:12px;font-size:14px;font-weight:500;margin:24px 0 12px}
#reference-list{display:grid;gap:18px;margin-top:18px}
#reference-list:empty{margin-top:0}.reference{border-radius:18px;padding:18px;background:var(--surface);box-shadow:var(--small-raised);overflow-wrap:anywhere}
.reference strong{font-size:14px}.reference pre{max-height:260px;margin:8px 0}.reference button{font-size:13px;min-height:40px;padding:9px 13px;margin:10px 0 0}
.job{padding:22px;border-radius:20px;box-shadow:var(--small-inset);margin-top:22px;overflow-wrap:anywhere}
.job h3{font-size:17px;margin:0 0 12px}.job p{margin:7px 0}.stage{color:var(--ink);font-weight:750}.stage:before{content:"●";font-size:9px;margin-right:8px;vertical-align:middle}
.job details{margin-top:10px}.downloads{display:flex;flex-wrap:wrap;gap:10px 18px;margin-top:16px;font-size:14px}
.goal{padding:18px 0}.goal+.goal{margin-top:14px}.goal h4{font-size:16px;margin:0 0 12px}.goal label{font-size:14px}.goal textarea{min-height:80px}
.goal blockquote{margin:12px 0;padding:16px;background:var(--surface);box-shadow:var(--small-inset);border-radius:14px;font-size:13px;white-space:pre-wrap}
.job form>.small{padding:10px 0}
#jobs-note{margin-bottom:0}
@media(max-width:850px){main{padding:30px 24px 40px}.layout{grid-template-columns:minmax(0,1.35fr) minmax(270px,1fr);gap:26px}section{padding:24px}header{align-items:flex-start;gap:24px}header .surface-link{font-size:13px;padding:10px 13px}h1{font-size:30px}}
@media(max-width:760px){main{padding:28px 22px 36px}header{display:block;margin-bottom:30px}header .surface-link{margin-top:15px}.layout{display:block}section{padding:24px;border-radius:24px;margin-bottom:28px}h1{font-size:30px}h2{font-size:20px}.row{gap:10px}.row label{font-size:13px}input,select,textarea{padding:12px 13px}select{padding-right:31px;background-position:right 10px center}.job{padding:17px}.option{font-size:13px}}
@media(max-width:360px){main{padding:24px 18px 32px}section{padding:20px}.row{gap:7px}.row label{font-size:12px}select{padding-left:9px}header .surface-link{white-space:normal}h1{font-size:28px}}
'''

CONSOLE = r'''
.wrap{max-width:1152px;margin:0 auto;padding:48px 30px 56px}
header{display:flex;align-items:center;flex-wrap:wrap;gap:14px;margin-bottom:14px}h1{font-size:36px;letter-spacing:-.045em;margin:0}.sub{font-size:14px}
header .surface-link{margin-left:auto}.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:30px;margin:30px 0}
.card{background:var(--surface);border-radius:27px;padding:27px;box-shadow:var(--raised);min-width:0}
.card h2{font-size:19px;margin:0 0 16px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:12px;align-items:center}
.badge{font-size:12px;line-height:1.6;padding:5px 11px;border-radius:50px;box-shadow:var(--small-inset);background:var(--surface);color:var(--ink);font-weight:650;white-space:nowrap}
.badge.ok::before{content:"✓ ";font-weight:800}.badge.bad::before{content:"! ";font-weight:800}.badge.warn::before{content:"! ";font-weight:800}.badge.idle::before{content:"○ "}
label{font-size:14px;color:var(--ink);margin-top:17px}button{margin:14px 8px 0 0}.card h2 button{min-height:38px;font-size:12px}
textarea{min-height:96px;font-family:ui-monospace,Consolas,monospace;font-size:13px}
.msg{margin-top:12px;white-space:pre-wrap}.msg.ok,.qr-state.ok{color:var(--ink);font-weight:650}.qr-state.wait{color:var(--ink);font-weight:650}
ul{margin:12px 0 0;padding-left:19px}li{font-size:14px;color:var(--muted);margin:7px 0}
.hint{margin-top:9px}.qr-wrap{display:flex;gap:21px;align-items:flex-start;margin-top:22px}
.qr-box{width:136px;height:136px;border-radius:20px;background:var(--surface);box-shadow:var(--inset);display:flex;align-items:center;justify-content:center;cursor:pointer;flex:0 0 auto;outline:3px solid transparent;outline-offset:4px}
.qr-box:focus-visible{outline-color:var(--accent)}.qr-box img{width:120px;height:120px;display:block;object-fit:contain;border-radius:9px}
.qr-ph{font-size:13px;color:var(--muted);text-align:center;line-height:1.7}.qr-side{flex:1;min-width:0}.qr-side button{margin:12px 0}.qr-state{font-size:13px;color:var(--muted);margin:2px 0 7px;min-height:22px}
#mcpcfg{background:var(--surface);color:var(--ink);padding:19px;box-shadow:var(--inset);border-radius:18px;font-size:12px;overflow:auto;line-height:1.75;margin:16px 0 0}
.wrap>.card{margin-top:30px}
@media(max-width:850px){.wrap{padding:30px 24px 40px}.grid{gap:25px}.card{padding:23px}.qr-wrap{gap:15px}.qr-box{width:116px;height:116px}.qr-box img{width:102px;height:102px}}
@media(max-width:720px){.wrap{padding:28px 22px 38px}.grid{grid-template-columns:minmax(0,1fr);gap:28px;margin-top:28px}.card{padding:24px;border-radius:24px}header{gap:8px 12px}header .surface-link{margin:12px 0 6px;flex-basis:100%}header .sub{font-size:13px}h1{font-size:32px}.card h2{font-size:18px}.qr-wrap{gap:17px}.qr-box{width:126px;height:126px}.qr-box img{width:110px;height:110px}}
@media(max-width:360px){.wrap{padding:24px 18px 32px}.card{padding:20px}.qr-wrap{gap:13px}.qr-box{width:104px;height:104px}.qr-box img{width:92px;height:92px}.qr-side button{padding:10px 13px;font-size:13px}.qr-side .hint{font-size:12px}}
'''


def stylesheet(page):
    return BASE+(COURSE if page=='course' else CONSOLE)
