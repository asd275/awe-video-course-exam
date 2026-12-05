/* Offline Chrome API fixture for the actual extension worker, not a site test. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=process.argv[2];
const event=()=>({listeners:[],addListener(fn){this.listeners.push(fn)},removeListener(fn){this.listeners=this.listeners.filter(x=>x!==fn)}});
let nextId=10,scripts=0;const tabs=new Map(),storage={},created=event(),updated=event(),downloadCreated=event();
const chrome={
  tabs:{onCreated:created,onUpdated:updated,
    async create(args){const tab={id:++nextId,url:args.url,windowId:1,status:'complete'};tabs.set(tab.id,tab);const {url,...metadata}=tab;return metadata},
    async get(id){if(!tabs.has(id))throw new Error('closed');const tab=tabs.get(id);if(tab.url==='about:blank'){const {url,...metadata}=tab;return metadata}return tab},
    async update(id,args){const tab=tabs.get(id);Object.assign(tab,args);if(args.url)queueMicrotask(()=>{updated.listeners.forEach(fn=>fn(id,{status:'loading'}));updated.listeners.forEach(fn=>fn(id,{status:'complete'}))});return tab},
    async remove(id){tabs.delete(id)}},
  windows:{async update(){}},scripting:{async executeScript(args){scripts++;return [{result:'fixture'}]}},
  storage:{session:{async get(){return storage},async set(values){Object.assign(storage,values)}},local:{async get(){return {}},async remove(){},async set(){}}},
  downloads:{onCreated:downloadCreated,async search({id}){return [{id,state:'complete',filename:'C:\\Downloads\\fixture.docx'}]}},
  runtime:{onMessageExternal:event(),onMessage:event(),onStartup:event()},alarms:{create(){},onAlarm:event()}
};
const context=vm.createContext({chrome,console,URL,Date,crypto:require('node:crypto').webcrypto,setTimeout,clearTimeout,queueMicrotask,AbortController,btoa:value=>Buffer.from(value,'binary').toString('base64')});
context.importScripts=file=>vm.runInContext(fs.readFileSync(root+'/'+file,'utf8'),context);
vm.runInContext(fs.readFileSync(root+'/background.js','utf8'),context);
(async()=>{
  await new Promise(setImmediate);
  const command=(operation,args={},seconds=3)=>context.execute({id:'fixture',operation,arguments:{task:'fixture',...args},expires:Date.now()/1000+seconds});
  const page=await command('new_page');assert.ok(page.id);
  assert.equal((await command('tab_info',{tab:page.id})).url,'about:blank');
  await assert.rejects(()=>command('navigate',{tab:page.id,url:'https://unrelated.invalid/'}));
  await assert.rejects(()=>command('dom',{tab:999,operation:'text'}));assert.equal(scripts,0);
  await command('navigate',{tab:page.id,url:'https://zujuan.xkw.com/gzsx/'});
  assert.equal((await command('tab_info',{tab:page.id})).url,'https://zujuan.xkw.com/gzsx/');
  await command('dom',{tab:page.id,operation:'text'});assert.equal(scripts,1);
  await assert.rejects(()=>command('dom',{tab:page.id,operation:'click'},-1));assert.equal(scripts,1);
  tabs.get(page.id).url='https://unrelated.invalid/verification';
  await assert.rejects(()=>command('dom',{tab:page.id,operation:'click'}),/verification/);assert.equal(scripts,1);
  await command('focus',{tab:page.id});
  const executeScript=chrome.scripting.executeScript;
  chrome.scripting.executeScript=async()=>[{error:{message:'fixture execution failed'}}];
  tabs.get(page.id).url='https://zujuan.xkw.com/zujuan/';
  await assert.rejects(()=>command('dom',{tab:page.id,operation:'fill'}),/operation/);
  chrome.scripting.executeScript=async()=>[{}];
  await assert.rejects(()=>command('dom',{tab:page.id,operation:'fill'}),/operation/);
  chrome.scripting.executeScript=executeScript;
  let imageRequests=0;
  const imageUrl='https://imzujuan.xkw.com/getAnswerAndParse/11/12/test';
  chrome.scripting.executeScript=async()=>[{result:[imageUrl]}];
  context.fetch=async(url,options)=>{
    imageRequests++;assert.equal(url,imageUrl);assert.equal(options.credentials,'include');assert.equal(options.redirect,'error');
    let sent=false;
    return {ok:true,headers:{get:()=>null},body:{getReader:()=>({async read(){if(sent)return {done:true};sent=true;return {done:false,value:new Uint8Array([137,80,78,71])}}})}};
  };
  await assert.rejects(()=>command('image_read',{tab:999,url:imageUrl}));
  await assert.rejects(()=>command('image_read',{tab:page.id,url:'https://unrelated.invalid/image.png'}));
  await assert.rejects(()=>command('image_read',{tab:page.id,url:imageUrl+'-not-on-page'}));assert.equal(imageRequests,0);
  const image=await command('image_read',{tab:page.id,url:imageUrl});assert.equal(image.bytes,4);assert.equal(image.data,'iVBORw==');assert.equal(imageRequests,1);
  chrome.scripting.executeScript=async()=>[{result:{challenge:true}}];
  await assert.rejects(()=>command('image_read',{tab:page.id,url:imageUrl}),/verification/);assert.equal(imageRequests,1);
  chrome.scripting.executeScript=executeScript;
  tabs.get(page.id).url='https://zujuan.xkw.com/zujuan/';
  await command('download_arm',{tab:page.id});
  await downloadCreated.listeners[0]({id:1,url:'https://unrelated.invalid/file.docx',referrer:''});
  assert.equal(vm.runInContext('downloads.fixture.id',context),null);
  await downloadCreated.listeners[0]({id:2,url:'https://download.xkw.com/file.docx',referrer:'https://zujuan.xkw.com/zujuan/'});
  const download=await command('download_wait',{tab:page.id});assert.equal(download.id,2);assert.equal(download.name,'fixture.docx');
  await command('close',{tab:page.id});assert.equal(tabs.has(page.id),false);
  console.log('Restricted worker ownership, navigation, expiry, DOM dispatch and download capture passed');
})().catch(error=>{console.error(error);process.exitCode=1});
