/* Local adapter around Microsoft's bundled Playwright extension connector.
 * It neither installs an extension nor auto-approves its connection dialog.
 * Endpoint data stays in the private session file, never stdout/stderr.
 */
'use strict';
const fs=require('node:fs');
const path=require('node:path');
const [corePath,privateRoot,parentPid,mode='extension']=process.argv.slice(2);
const statePath=path.join(privateRoot,'chrome-session.json');
const closePath=path.join(privateRoot,'chrome-disconnect');
let browserInfo,closing=false;
function state(status,extra={}){
  fs.mkdirSync(privateRoot,{recursive:true});
  const temporary=statePath+'.tmp';
  fs.writeFileSync(temporary,JSON.stringify({status,pid:process.pid,...extra}),{mode:0o600});
  fs.renameSync(temporary,statePath);
}
async function close(reason='disconnect_requested'){
  if(closing)return;closing=true;
  try{await browserInfo?.browser.close()}catch{}
  state('closed',{reason});process.exit(0);
}
process.on('SIGINT',()=>close('service_signal'));process.on('SIGTERM',()=>close('service_signal'));
process.on('uncaughtException',()=>{state('failed');process.exit(1)});
process.on('unhandledRejection',()=>{state('failed');process.exit(1)});
(async()=>{
  const core=require(corePath);
  if(typeof core.tools?.createBrowserWithInfo!=='function'){
    state('unsupported_runtime');return;
  }
  // Production uses an explicitly approved extension connection. The isolated
  // mode is exclusively for local fixture tests and does not load user data.
  const isolated=mode==='isolated-test'&&process.env.AWE_CHROME_BRIDGE_TEST==='1';
  if(mode!=='extension'&&!isolated){state('failed');return}
  const config={extension:!isolated,tabGroup:true,background:false,
    browser:{browserName:'chromium',isolated,launchOptions:{channel:'chrome',headless:isolated},contextOptions:{acceptDownloads:true}},
    timeouts:{},outputDir:path.join(privateRoot,'artifacts')};
  state('awaiting_approval');
  const timer=setInterval(()=>{
    let alive=true;try{process.kill(Number(parentPid),0)}catch{alive=false}
    if(!alive)void close('local_service_stopped');
    else if(fs.existsSync(closePath)){
      let reason='disconnect_requested';
      try{if(fs.readFileSync(closePath,'utf8')==='manual_verification')reason='manual_verification'}catch{}
      void close(reason);
    }
  },500);
  try{
    browserInfo=await core.tools.createBrowserWithInfo(config,
      {clientName:'awe 学科网视频组卷',clientVersion:'1.0.0',cwd:privateRoot},
      {browser:'chrome'},{title:'awe · 学科网组卷',workspaceDir:privateRoot});
    if(isolated&&!browserInfo.browser.contexts().length)
      await browserInfo.browser.newContext({acceptDownloads:true});
    browserInfo.browser.on('disconnected',()=>{if(!closing){state('closed',{reason:'browser_disconnected'});process.exit(0)}});
    state('ready',{endpoint:browserInfo.endpoint,version:core.getPlaywrightVersion()});
  }catch(error){
    clearInterval(timer);
    const missing=/extension not found|extension.*not installed/i.test(String(error?.message));
    state(missing?'missing_extension':'failed');
    process.exit(1);
  }
})();
