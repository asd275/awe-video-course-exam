'use strict';
importScripts('dom.js');
const BASE='http://127.0.0.1:8770',TRANSPORT=BASE+'/api/course/assistant/transport';
let running=false,credentials=null,receipt=null,owned={},popups={},downloads={},blankTabs={},client='';
const allowed=url=>{try{const p=new URL(url);return p.protocol==='https:'&&['zujuan.xkw.com','sso.xkw.com','sso.zxxk.com'].includes(p.hostname)&&!p.username&&!p.password&&!p.port}catch{return false}};
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const persist=()=>chrome.storage.session.set({owned,popups,downloads,blankTabs});
async function tabFor(task,id,inspect=false){
  if(!owned[task]?.includes(id))throw new Error('scope');
  let tab;try{tab=await chrome.tabs.get(id)}catch{throw new Error('disconnected')}
  // Chrome can omit about:blank URLs when the extension has no broad tabs
  // permission. Only a blank page we explicitly created gets this fallback.
  if(!tab.url&&blankTabs[id])tab={...tab,url:'about:blank'};
  if(!inspect&&tab.url!=='about:blank'&&!allowed(tab.url))throw new Error('verification');
  return tab;
}
async function waitUntil(test,expires){
  while(Date.now()/1000<expires){const value=await test();if(value)return value;await sleep(250)}
  throw new Error('timeout');
}
chrome.tabs.onCreated.addListener(async tab=>{
  for(const [task,ids] of Object.entries(owned))if(ids.includes(tab.openerTabId)){
    owned[task].push(tab.id);if(popups[task])popups[task].push(tab.id);await persist();break;
  }
});
chrome.downloads.onCreated.addListener(async item=>{
  const bank=url=>{try{const p=new URL(url);return allowed(url)||url.startsWith('blob:https://zujuan.xkw.com/')||p.protocol==='https:'&&['xkw.com','zxxk.com','xkw.com.cn'].some(d=>p.hostname===d||p.hostname.endsWith('.'+d))}catch{return false}};
  const pending=Object.values(downloads).filter(value=>value.id===null&&value.expires>Date.now()/1000);
  if(pending.length===1&&pending[0].referrers.includes(item.referrer)&&(bank(item.referrer)||bank(item.url))){pending[0].id=item.id;await persist()}
});
async function execute(command){
  const {operation:op,arguments:a,expires}=command,task=a.task;
  if(expires<Date.now()/1000)throw new Error('timeout');
  if(typeof task!=='string'||!/^[a-zA-Z0-9_-]{1,64}$/.test(task))throw new Error('scope');
  if(op==='new_page'){
    const tab=await chrome.tabs.create({url:'about:blank',active:true});(owned[task]??=[]).push(tab.id);blankTabs[tab.id]=true;await persist();return {id:tab.id};
  }
  if(op==='owned'){
    const tabs=[];for(const id of owned[task]||[])try{tabs.push(await tabFor(task,id,true))}catch{}
    return tabs.map(tab=>({id:tab.id,url:tab.url||null}));
  }
  if(['popup_arm','popup_wait','download_arm','download_wait'].includes(op))await tabFor(task,a.tab);
  if(op==='popup_arm'){popups[task]=[];await persist();return true}
  if(op==='popup_wait')return waitUntil(async()=>{const id=popups[task]?.[0];if(!id)return null;return {id,url:(await tabFor(task,id)).url}},expires);
  if(op==='download_arm'){
    const tab=await tabFor(task,a.tab);
    const frames=await chrome.scripting.executeScript({target:{tabId:tab.id},world:'MAIN',func:aweDOM,args:['frames',{}]});
    downloads[task]={id:null,expires,referrers:[tab.url,...(Array.isArray(frames[0]?.result)?frames[0].result:[])]};await persist();return true;
  }
  if(op==='download_wait')return waitUntil(async()=>{
    const id=downloads[task]?.id;if(id===null||id===undefined)return null;
    const [item]=await chrome.downloads.search({id});
    if(!item||item.state==='interrupted')throw new Error('download');
    if(item.state!=='complete')return null;
    if(!item.filename.toLowerCase().endsWith('.docx'))throw new Error('download');
    delete downloads[task];await persist();return {path:item.filename,name:item.filename.split(/[/\\]/).pop(),id};
  },expires);
  const tab=await tabFor(task,a.tab,['tab_info','focus','close'].includes(op));
  if(op==='tab_info')return {id:tab.id,url:tab.url||null,status:tab.status};
  if(op==='close'){await chrome.tabs.remove(tab.id);owned[task]=owned[task].filter(id=>id!==tab.id);delete blankTabs[tab.id];await persist();return true}
  if(op==='focus'){await chrome.tabs.update(tab.id,{active:true});await chrome.windows.update(tab.windowId,{focused:true});return true}
  if(op==='navigate'){
    if(!allowed(a.url))throw new Error('scope');
    delete blankTabs[tab.id];await persist();
    return new Promise((resolve,reject)=>{
      let started=false;
      const cleanup=()=>{clearTimeout(timer);chrome.tabs.onUpdated.removeListener(listener)};
      const listener=(id,change)=>{
        if(id!==tab.id)return;
        if(change.status==='loading'||change.url)started=true;
        if(started&&change.status==='complete'){cleanup();tabFor(task,id).then(current=>resolve({url:current.url}),reject)}
      };
      const timer=setTimeout(()=>{cleanup();reject(new Error('timeout'))},Math.max(1,(expires-Date.now()/1000)*1000));
      chrome.tabs.onUpdated.addListener(listener);
      chrome.tabs.update(tab.id,{url:a.url}).catch(error=>{cleanup();reject(error)});
    });
  }
  if(op==='load')return waitUntil(async()=>(await tabFor(task,tab.id)).status==='complete',expires);
  if(op==='image_read'){
    let target;try{target=new URL(a.url)}catch{throw new Error('scope')}
    if(target.protocol!=='https:'||target.hostname!=='imzujuan.xkw.com'||target.username||target.password||target.port||!target.pathname.startsWith('/getAnswerAndParse/'))throw new Error('scope');
    const observed=await chrome.scripting.executeScript({target:{tabId:tab.id},world:'MAIN',func:aweDOM,args:['image_sources',{}]});
    if(observed[0]?.result?.challenge)throw new Error('verification');
    if(!Array.isArray(observed[0]?.result)||!observed[0].result.includes(a.url))throw new Error('scope');
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),Math.min(25000,Math.max(1,(expires-Date.now()/1000)*1000)));
    try{
      const response=await fetch(a.url,{credentials:'include',redirect:'error',signal:controller.signal});
      if(!response.ok||Number(response.headers.get('content-length')||0)>12*1024*1024)throw new Error('image');
      const reader=response.body.getReader(),chunks=[];let size=0;
      while(true){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>12*1024*1024){await reader.cancel();throw new Error('image')}chunks.push(value)}
      const bytes=new Uint8Array(size);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.length}
      let binary='';for(let index=0;index<bytes.length;index+=8192)binary+=String.fromCharCode(...bytes.subarray(index,index+8192));
      return {data:btoa(binary),bytes:size};
    }catch(error){throw new Error('image')}finally{clearTimeout(timer)}
  }
  if(op==='dom'){
    if(!allowed(tab.url))throw new Error('scope');
    const result=await chrome.scripting.executeScript({target:{tabId:tab.id},world:'MAIN',func:aweDOM,args:[a.operation,a.data||{}]});
    if(!result.length||result[0]?.error||result[0]?.result===undefined)throw new Error('operation');
    const value=result[0].result;if(value?.challenge)throw new Error('verification');return value;
  }
  throw new Error('operation');
}
async function loop(){
  if(running)return;running=true;
  try{
    const saved=await chrome.storage.local.get('connection');credentials=saved.connection;
    if(!credentials)return;
    const state=await chrome.storage.session.get(['owned','popups','downloads','blankTabs','client','receipt']);
    owned=state.owned||{};popups=state.popups||{};downloads=state.downloads||{};blankTabs=state.blankTabs||{};client=state.client||crypto.randomUUID();receipt=state.receipt||null;await chrome.storage.session.set({client});
    while(credentials){
      try{
        const connection=credentials;
        const response=await fetch(TRANSPORT,{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+connection.token},body:JSON.stringify({client,receipt,protocol:4,version:chrome.runtime.getManifest().version})});
        if(connection!==credentials)continue;
        if(response.status===403){credentials=null;await chrome.storage.local.remove('connection');break}
        if(!response.ok)throw new Error('connection');
        const value=await response.json();
        if(value.update_required){credentials=null;await chrome.storage.local.remove('connection');break}
        if(value.disconnect){credentials=null;await chrome.storage.local.remove('connection');break}
        if(!value.command){receipt=null;continue}
        if(receipt?.id===value.command.id)continue;
        try{receipt={id:value.command.id,value:await execute(value.command)}}
        catch(error){const kind=['verification','disconnected','timeout','image'].includes(error.message)?error.message:'operation';receipt={id:value.command.id,error:true,kind}}
        await chrome.storage.session.set({receipt});
      }catch{await sleep(2000)}
    }
  }finally{running=false}
}
chrome.runtime.onMessageExternal.addListener((message,sender,reply)=>{
  if(!sender.url?.startsWith(BASE+'/')||message?.type!=='awe-connect'||typeof message.token!=='string'||message.token.length<32)return;
  chrome.storage.local.set({connection:{token:message.token,generation:message.generation}}).then(async()=>{
    credentials={token:message.token,generation:message.generation};reply({ok:true});await loop();
  });return true;
});
chrome.runtime.onMessage.addListener((message,sender,reply)=>{
  if(message?.type==='disconnect'){credentials=null;chrome.storage.local.remove('connection').then(()=>reply({ok:true}));return true}
  if(message?.type==='status'){chrome.storage.local.get('connection').then(value=>reply({connected:!!value.connection}));return true}
});
chrome.alarms.create('connection',{periodInMinutes:.5});
chrome.alarms.onAlarm.addListener(()=>loop());chrome.runtime.onStartup.addListener(()=>loop());void loop();
