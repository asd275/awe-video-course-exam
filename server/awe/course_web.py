"""自动组卷页面和本机接口；密钥不回显，写操作限定同源请求。"""
from __future__ import annotations
import json
from urllib.parse import urlsplit, quote
from pathlib import Path
from . import config
from .course_core import NeedAction

PAGE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>视频自动组卷 · awe</title><style>
:root{color-scheme:light;--ink:#15202b;--muted:#596779;--line:#dce3ed;--blue:#245bdd}
*{box-sizing:border-box}body{margin:0;background:#f6f8fb;color:var(--ink);font:16px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1080px;margin:40px auto;padding:0 24px}header{display:flex;justify-content:space-between;align-items:center;margin-bottom:28px}
h1{font-size:30px;letter-spacing:-1px;margin:8px 0}h2{font-size:20px;margin:0 0 16px}p{margin:8px 0;color:var(--muted)}a{color:var(--blue)}
.layout{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(280px,1fr);gap:24px;align-items:start}section{background:white;border:1px solid var(--line);border-radius:12px;padding:26px;margin-bottom:20px}
label{display:block;font-weight:600;margin:18px 0 6px}input,select,textarea{width:100%;padding:11px 12px;border:1px solid #aebccd;border-radius:6px;font:inherit;color:inherit;background:white}
textarea{resize:vertical;min-height:130px}input:focus,select:focus,textarea:focus,button:focus-visible{outline:3px solid #b4ccff;outline-offset:2px}.row{display:flex;gap:14px;align-items:flex-end}.row>div{flex:1;min-width:0}
button{border:0;border-radius:6px;background:var(--blue);color:white;padding:11px 18px;font:inherit;font-weight:600;cursor:pointer;margin:16px 8px 0 0}
button.secondary{background:#edf2fc;color:#244b99}button:disabled{opacity:.55;cursor:wait}.small{font-size:13px}.note{min-height:24px;overflow-wrap:anywhere}.error{color:#b42318}
.job{padding:14px 0;border-top:1px solid var(--line)}.job h3{font-size:16px;margin:0}.job p{margin:4px 0}.downloads{display:flex;flex-wrap:wrap;gap:14px;margin-top:10px}.stage{color:#214fbc;font-weight:600}
details summary{font-weight:600;cursor:pointer}.scope{white-space:pre-wrap;font-size:14px}.hidden{display:none}code{font-size:13px}
.reference{border:1px solid var(--line);border-radius:8px;padding:12px;margin-top:12px;overflow-wrap:anywhere}.reference strong{font-size:14px}.reference pre{white-space:pre-wrap;max-height:260px;overflow:auto;font:13px/1.65 inherit;margin:8px 0}.reference button{padding:6px 12px;margin-top:8px;font-size:13px}input[type=file]{font-size:14px;padding:10px}
.option{display:flex;align-items:flex-start;gap:9px;font-size:14px;font-weight:400}.option input{width:auto;margin-top:7px}.goal{padding:12px 0;border-top:1px solid var(--line)}.goal h4{margin:6px 0}.goal textarea{min-height:75px}.goal label{font-size:14px;margin-top:9px}.goal blockquote{border-left:3px solid #dce3ed;margin:8px 0;padding:0 10px;font-size:13px;white-space:pre-wrap}.job details{margin-top:10px}
@media(max-width:760px){main{margin:20px auto;padding:0 16px}.layout{display:block}section{padding:20px}header{display:block}h1{font-size:27px}.row{gap:8px}}
</style></head><body><main><header><div><h1>视频自动组卷</h1><p>从课程视频提取范围，筛选原题，通过学科网官网组卷并下载试卷。</p></div><a href="/">返回备课控制台</a></header>
<div class="layout"><div><section><h2>设置这次训练</h2><form id="course-form">
<label for="url">B站课程链接</label><input id="url" type="text" required placeholder="粘贴视频链接或完整分享文字">
<p class="small">有多个分集时，链接需包含对应的分集编号。仅分析本链接指定的分集。</p>
<div class="row"><div><label for="difficulty">难度</label><select id="difficulty"><option>简单</option><option selected>中等</option><option>困难</option></select></div>
<div><label for="count">题数</label><input id="count" type="number" min="1" max="60" value="15" required></div><div><label for="minutes">考试时限／分钟</label><input id="minutes" type="number" min="1" max="180" value="40" required></div></div>
<p class="small">考试时限是上限，允许提前完成；预计作答时间按实际选题估算。</p>
<label for="requirements">补充要求（选填）</label><textarea id="requirements" rows="4" maxlength="2000" aria-describedby="requirements-help" placeholder="例如：以单选题为主，侧重视频里的易错概念，少选计算量大的题，题目由浅入深。"></textarea>
<p id="requirements-help" class="small">用自己的话描述选题重点、题型、学生情况或需要避开的内容，最多2000字。模型会核对要求；无法同时满足时会说明原因。题数、难度和时限按上方设置执行。</p>
<label for="references">参考资料（选填）</label><input id="references" type="file" multiple accept=".pdf,.docx,.pptx,.txt,.md,.png,.jpg,.jpeg,.webp" aria-describedby="references-help">
<p id="references-help" class="small">可上传教学要求、课堂讲义、课件或样卷，辅助模型理解重点和题型。最多5份，每份20MB，支持PDF、Word（DOCX）、PPT（PPTX）、文本和图片。仍按视频范围筛选学科网原题。</p>
<p class="small">请核对读取预览。扫描件、手写内容、配图及复杂公式可能识别不全；长资料会选取部分片段。旧版DOC、PPT请先另存为新格式。</p>
<p id="references-note" class="note small" role="status"></p><div id="reference-list" aria-live="polite"></div>
<label class="option"><input id="review-blueprint" type="checkbox">先查看并调整组卷目标，再检索题目（选填）</label>
<p class="small">默认自动按教学目标组卷：允许换情境、换问法，解题所需知识和方法必须已教过。每题结合官方解析核验，缺题时按考点补搜。</p>
<button id="start" type="submit">开始组卷</button><p id="start-note" class="note" role="status"></p></form>
<p class="small">下载官网原生Word：学生卷不含答案，教师版在卷尾附官方解析及出处。不在本地重新排版。难度采用平台标签，作答时长为估计。</p></section>
<section><h2>组卷进度</h2><p id="jobs-note">正在读取作业…</p><div id="jobs" aria-live="polite"></div></section></div>
<aside><section><h2>模型设置</h2><p>按你选择的 DeepSeek V4.1 分析课程和筛题。</p>
<form id="model-form"><label for="base">服务地址</label><input id="base" type="url" value="https://api.deepseek.com" required>
<label for="model">模型标识</label><input id="model" value="deepseek-flash" required list="models"><datalist id="models"></datalist>
<p class="small">官方标识 <code>deepseek-flash</code> 对应 V4.1 Flash。连接测试会核对服务端模型清单。</p>
<label for="key">密钥</label><input id="key" type="password" autocomplete="new-password" placeholder="只在本机填写，已存密钥不回显">
<p id="key-state" class="small">尚未读取配置</p><button type="submit">保存并测试</button><button id="clear-key" class="secondary" type="button">清除密钥</button>
<p id="model-note" class="note" role="status"></p></form></section>
<section><h2>题库登录</h2><p>登录窗口会打开在运行服务的电脑上。完成登录后，可在这里关闭窗口，再继续组卷。</p>
<button id="login" class="secondary" type="button">登录组卷网</button><button id="login-close" class="secondary" type="button">完成登录并关闭窗口</button><p id="login-note" class="note" role="status"></p>
<p class="small">会员账户需有对应试题和官方解析的查看权限。如遇验证码，请在窗口中手动完成。</p><a href="/" class="small">需要B站登录？前往控制台扫码</a></section></aside></div>
</main><script>
const $=id=>document.getElementById(id);
async function api(path,body){const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const text=await response.text();let data;try{data=JSON.parse(text)}catch{throw new Error(text&&!text.trim().startsWith('<')?text.slice(0,200):'服务暂时不可用（'+response.status+'），请稍后重试')}if(!response.ok||data.ok===false)throw new Error(data.error||data.message||'请求失败');return data}
function note(id,text,error=false){$(id).textContent=text;$(id).classList.toggle('error',error)}
async function action(button,id,fn){button.disabled=true;try{await fn()}catch(e){note(id,e.message,true)}finally{button.disabled=false}}
async function settings(){const s=await api('/api/course/settings');$('base').value=s.base_url;$('model').value=s.model;note('key-state',s.has_key?'已配置密钥，输入留空会保留现有密钥':'尚未配置密钥')}
$('model-form').onsubmit=e=>{e.preventDefault();action(e.submitter,'model-note',async()=>{note('model-note','正在保存并测试模型连接…');await api('/api/course/settings',{base_url:$('base').value,model:$('model').value,api_key:$('key').value});$('key').value='';await settings();const r=await api('/api/course/probe',{});$('models').replaceChildren(...r.models.map(x=>{let o=document.createElement('option');o.value=x;return o}));note('model-note','连接通过，当前模型：'+r.model)})};
$('clear-key').onclick=e=>action(e.target,'model-note',async()=>{await api('/api/course/settings',{clear_key:true});await settings();note('model-note','已清除本地保存的密钥')});
async function loginState(){try{const r=await api('/api/course/login');note('login-note',r.message,r.status==='failed');$('login-close').disabled=!['opening','ready','closing'].includes(r.status);if(['opening','ready','closing'].includes(r.status))setTimeout(loginState,2000)}catch(e){note('login-note',e.message,true)}}
$('login').onclick=e=>action(e.target,'login-note',async()=>{const r=await api('/api/course/login',{});note('login-note',r.message);setTimeout(loginState,2000)});
$('login-close').onclick=e=>action(e.target,'login-note',async()=>{const r=await api('/api/course/login/close',{});note('login-note',r.message);setTimeout(loginState,1000)});
const references=[];let starting=false;
function updateStart(){const blocked=references.some(x=>x.status!=='ready');$('start').disabled=starting||blocked;$('references').disabled=starting;if(blocked)note('references-note','请等待资料读取完成，或移除读取失败的资料。');else note('references-note',references.length?'已选'+references.length+'份资料，请核对预览后开始。':'')}
function renderReferences(){const list=$('reference-list');list.replaceChildren();for(const item of references){const box=document.createElement('div');box.className='reference';const title=document.createElement('strong');title.textContent=item.name;const state=document.createElement('p');state.className='small'+(item.status==='failed'?' error':'');state.textContent=item.status==='ready'?'已读取 · '+item.text_chars+'字 · '+item.unit_count+'个内容片段':item.message||'正在上传…';box.append(title,state);for(const warning of item.warnings||[]){const p=document.createElement('p');p.className='small';p.textContent=warning;box.append(p)}if(item.preview){const detail=document.createElement('details');const summary=document.createElement('summary');summary.textContent='查看读取预览';const preview=document.createElement('pre');preview.textContent=item.preview;const tip=document.createElement('p');tip.className='small';tip.textContent='预览最多显示6000字；模型会从提取内容中选取相关片段。';detail.append(summary,tip,preview);box.append(detail)}const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.textContent='从本次任务移除';remove.disabled=starting;remove.onclick=()=>{references.splice(references.indexOf(item),1);renderReferences()};box.append(remove);list.append(box)}updateStart()}
async function pollReference(item){if(!references.includes(item))return;try{Object.assign(item,await api('/api/course/references/'+item.id));renderReferences();if(item.status==='processing')setTimeout(()=>pollReference(item),1500)}catch(e){Object.assign(item,{status:'failed',message:e.message});renderReferences()}}
$('references').onchange=async e=>{const files=[...e.target.files];e.target.value='';if(references.length+files.length>5){note('references-note','最多选择5份资料，请先移除多余资料。',true);return}const pending=files.map(file=>({name:file.name,status:'uploading',message:'正在上传…',file}));references.push(...pending);renderReferences();for(const item of pending){if(!references.includes(item))continue;try{if(!item.file.size||item.file.size>20*1024*1024)throw new Error('每份资料须大于0字节且不超过20MB');const response=await fetch('/api/course/references?name='+encodeURIComponent(item.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:item.file});let value;try{value=await response.json()}catch{throw new Error('资料上传失败，请检查连接后重试')}if(!references.includes(item))continue;if(!response.ok||value.ok===false)throw new Error(value.error||'资料上传失败');if(references.some(x=>x!==item&&x.id===value.id)){references.splice(references.indexOf(item),1);renderReferences();continue}Object.assign(item,value);delete item.file;renderReferences();if(item.status==='processing')pollReference(item)}catch(error){Object.assign(item,{status:'failed',message:error.message});delete item.file;renderReferences()}}};
$('course-form').onsubmit=async e=>{e.preventDefault();if(starting||references.some(x=>x.status!=='ready'))return;starting=true;renderReferences();try{const r=await api('/api/course/jobs',{url:$('url').value,difficulty:$('difficulty').value,count:Number($('count').value),minutes:Number($('minutes').value),requirements:$('requirements').value,reference_ids:references.map(x=>x.id),review_blueprint:$('review-blueprint').checked});note('start-note','已创建作业 '+r.id);await jobs()}catch(error){note('start-note',error.message,true)}finally{starting=false;renderReferences()}};
const statuses={needs_blueprint:'待调整组卷目标',created:'已创建',queued:'等待运行',running:'处理中',completed:'官网导出完成',needs_export_permission:'需要官网下载权限',needs_export_draft:'官网有待处理的草稿',official_export_failed:'官网下载未完成',needs_model:'需要模型配置',needs_login:'需要题库登录或验证',needs_permission:'需要题库权限',needs_bili_login:'需要B站登录',needs_references:'需要处理参考资料',needs_dependencies:'需要安装组件',needs_network:'等待网络或官网访问恢复',browser_busy:'专用浏览器正忙',time_exceeded:'选题超出时限',selection_invalid:'选题结果需重试',requirements_unmet:'补充要求暂未满足',insufficient_questions:'原题不足',interrupted:'运行已中断',failed:'处理失败'};
const names={precision:'教学匹配说明',student:'下载学生卷',teacher:'下载教师版',receipt:'官网导出记录',sources:'题目来源',sources_json:'来源数据',scope:'课程范围',verification:'核验摘要',references:'参考资料使用说明',bundle:'全部下载'};
function renderJobReferences(box,job){if(!job.references?.length)return;const detail=document.createElement('details');const summary=document.createElement('summary');summary.textContent='查看参考资料及使用说明';detail.append(summary);for(const ref of job.analysis?.references||job.references){const p=document.createElement('p');p.className='small scope';const usage=(job.analysis?.reference_usage||[]).find(x=>x.id===ref.id);p.textContent=ref.name+' · '+ref.text_chars+'字'+(ref.partial?' · 模型使用部分摘录':'')+'\n'+(usage?.usage||'资料已保存，将用于课程分析和筛题。')+(ref.warnings?.length?'\n读取提示：'+ref.warnings.join('；'):'');detail.append(p)}box.append(detail)}
function element(tag,value,cls){const node=document.createElement(tag);if(value!==undefined)node.textContent=value;if(cls)node.className=cls;return node}
function renderBlueprint(box,job){
 if(!job.blueprint)return;
 const detail=element('details');detail.open=job.status==='needs_blueprint';
 detail.append(element('summary','组卷目标和视频依据'),element('p',job.blueprint.policy,'small'));
 const form=element('form');form.dataset.blueprintForm=job.id;
 const inputs=[];
 for(const objective of job.blueprint.objectives){
  const goal=element('div',undefined,'goal');goal.append(element('h4',objective.title));
  goal.append(element('p','知识点：'+objective.concepts.join('、'),'small'));
  goal.append(element('p','已教方法：'+(objective.methods.map(m=>m.name).join('；')||'概念理解目标'),'small'));
  const evidence=element('details');evidence.append(element('summary','查看视频原文依据'));
  for(const source of objective.evidence){evidence.append(element('blockquote',source.location+'\n'+source.quote))}
  for(const method of objective.methods){for(const source of method.evidence)evidence.append(element('blockquote',method.name+'\n'+source.location+'\n'+source.quote))}
  goal.append(evidence);
  if(job.status==='needs_blueprint'){
   function control(labelText,value,tag='input'){const label=element('label',labelText);const input=element(tag);input.value=value;label.append(input);goal.append(label);return input}
   const count=control('目标题数',objective.target_count);count.type='number';count.min='0';count.max=String(job.request.count);count.step='1';count.required=true;
   const types=control('题型（顿号或逗号分隔，留空表示不限）',objective.question_types.join('、'));types.maxLength=200;
   const focus=control('选题侧重',objective.focus,'textarea');focus.maxLength=200;focus.rows=2;
   inputs.push({id:objective.id,count,types,focus});
  }else goal.append(element('p',objective.target_count+'题 · '+(objective.question_types.join('、')||'题型不限')+(objective.focus?' · '+objective.focus:''),'small'));
  form.append(goal);
 }
 form.append(element('p','排除知识：'+(job.blueprint.excluded_topics.join('、')||'无额外排除项')+'\n排除方法：'+(job.blueprint.excluded_methods.join('、')||'无额外排除项'),'small scope'));
 if(job.status==='needs_blueprint'){
  const extraLabel=element('label','增加需排除的知识（每行一项，原有排除项保留）');const extra=element('textarea');extra.maxLength=1200;extra.rows=2;extraLabel.append(extra);form.append(extraLabel);
  const methodsLabel=element('label','增加需排除的方法（每行一项）');const extraMethods=element('textarea');extraMethods.maxLength=1200;extraMethods.rows=2;methodsLabel.append(extraMethods);form.append(methodsLabel);
  const button=element('button','按此目标开始找题');button.type='submit';
  const status=element('p','','note small');status.setAttribute('role','status');form.append(button,status);
  form.onsubmit=async event=>{
   event.preventDefault();
   const objectives=inputs.map(x=>({id:x.id,target_count:Number(x.count.value),question_types:x.types.value.split(/[、,，\n]/).map(s=>s.trim()).filter(Boolean),focus:x.focus.value}));
   if(objectives.reduce((n,x)=>n+x.target_count,0)!==job.request.count){status.textContent='各目标题量之和必须等于'+job.request.count+'题';status.classList.add('error');return}
   button.disabled=true;status.textContent='正在保存目标并继续…';status.classList.remove('error');
   try{await api('/api/course/blueprint',{id:job.id,revision:job.blueprint_key,changes:{objectives,excluded_topics:extra.value.split('\n').map(s=>s.trim()).filter(Boolean),excluded_methods:extraMethods.value.split('\n').map(s=>s.trim()).filter(Boolean)}});await jobs()}
   catch(error){status.textContent=error.message;status.classList.add('error')}
   finally{button.disabled=false}
  };
 }
 detail.append(form);box.append(detail);
}
function renderPrecision(box,job){
 if(job.retrieval_report){const report=element('details');report.append(element('summary','查看检索入口及降级说明'));
 report.append(element('p','已读取'+job.retrieval_report.directory_count+'个同学科目录入口','small'));
 for(const route of job.retrieval_report.routes||[])report.append(element('p',route.kind+'：'+route.name,'small'));
 for(const warning of job.retrieval_report.warnings||[])report.append(element('p',warning,'small'));box.append(report)}
 if(job.precision_progress){const p=job.precision_progress;box.append(element('p','第'+p.round+'轮 · 候选'+p.candidates+'道 · 已核对'+p.reviewed+'道 · 适配'+p.eligible+'道','small'))}
 if(!job.precision_report)return;
 const report=element('details');report.append(element('summary','查看逐题匹配及整卷检查'));
 report.append(element('p',job.precision_report.paper_audit.feedback,'small scope'));
 const goals=Object.fromEntries(job.blueprint.objectives.map(x=>[x.id,x]));
 const methods=Object.fromEntries(job.blueprint.objectives.flatMap(x=>x.methods).map(x=>[x.id,x.name]));
 for(const [index,fit] of job.precision_report.question_checks.entries()){
  const row=element('div',undefined,'goal');row.append(element('h4',fit.type+' · 平台题号'+fit.id));
  row.append(element('p','对应目标：'+(goals[fit.objective_id]?.title||fit.objective_id)+'\n所需方法：'+(fit.method_ids.map(x=>methods[x]||x).join('、')||'概念辨析')+'\n选用理由：'+fit.reason+'\n官方解析依据：'+fit.answer_evidence+'\n预计作答：'+fit.estimated_minutes+'分钟','small scope'));report.append(row)
 }
 report.append(element('p',job.precision_report.notice+'；具体题序以官网文档为准，按平台题号核对。','small'));box.append(report);
}
const jobNodes=new Map();
async function jobs(){
 try{
  const values=await api('/api/course/jobs');note('jobs-note',values.length?'':'还没有组卷作业。开始后会在这里显示进度。');
  const root=$('jobs');const present=new Set(values.map(j=>j.id));
  for(const [id,record] of jobNodes){if(!present.has(id)){record.node.remove();jobNodes.delete(id)}}
  for(const [index,j] of values.entries()){
   const signature=JSON.stringify(j);let record=jobNodes.get(j.id);
   const preserve=record&&j.status==='needs_blueprint'&&record.key===j.blueprint_key&&record.node.querySelector('[data-blueprint-form]');
   if(!record||(!preserve&&record.signature!==signature)){
    const box=element('article',undefined,'job');box.dataset.job=j.id;
    box.append(element('h3',(j.analysis?.title||'视频课程')+' · '+(j.status==='completed'&&j.export_source!=='xkw_official'?'旧版本地排版':(statuses[j.status]||j.status))));
    box.append(element('p',j.id+'　'+j.request.difficulty+' / '+j.request.count+'题 / '+j.request.minutes+'分钟','small'),element('p',j.stage,'stage'),element('p',j.message));
    if(j.reused_steps?.length)box.append(element('p','本次已复用：'+j.reused_steps.join('、'),'small'));
    if(j.request.requirements){const d=element('details');d.append(element('summary','查看补充要求'),element('p',j.request.requirements,'scope'));box.append(d)}
    if(j.status==='completed'&&j.requirements_feedback)box.append(element('p','模型核对说明：'+j.requirements_feedback,'small scope'));
    if(j.analysis){const d=element('details');d.append(element('summary','查看课程范围'),element('p',(j.analysis.summary||'')+'\n'+(j.analysis.topics||[]).join('、'),'scope'));box.append(d)}
    renderBlueprint(box,j);renderPrecision(box,j);renderJobReferences(box,j);
    if(j.status==='completed'&&Number.isFinite(j.estimated_minutes)&&j.estimated_minutes>0)box.append(element('p','预计作答 '+j.estimated_minutes+' 分钟，需结合学生水平校准','small'));
    const links=element('div',undefined,'downloads');for(const [key,url] of Object.entries(j.downloads||{})){const a=element('a',names[key]||key);a.href=url;links.append(a)}box.append(links);
    if(!['running','queued','completed','needs_blueprint'].includes(j.status)||(j.status==='completed'&&j.export_source!=='xkw_official')){
     const button=element('button',j.status==='completed'?'改为官网导出':'继续此作业','secondary');button.onclick=()=>action(button,'jobs-note',async()=>{await api('/api/course/resume',{id:j.id});await jobs()});box.append(button)
    }
    if(record)record.node.replaceWith(box);record={node:box,signature,key:j.blueprint_key};jobNodes.set(j.id,record);
   }
   const current=root.children[index];if(current!==record.node)root.insertBefore(record.node,current||null);
  }
 }catch(error){note('jobs-note',error.message,true)}
}
settings().catch(e=>note('model-note',e.message,true));loginState();jobs();setInterval(jobs,4000);
</script></body></html>'''


def public_job(job):
    value = dict(job)
    value.pop('files', None)
    downloads = {}
    root = Path(config.load().get('out_dir') or config.OUT_DIR).resolve()
    for key, raw in job.get('files', {}).items():
        path = Path(raw).resolve()
        if root in path.parents and path.is_file():
            downloads[key] = '/files/'+quote(path.relative_to(root).as_posix())
    value['downloads'] = downloads
    return value


def handle_get(handler, path):
    if path == '/course':
        handler._text(PAGE)
        return True
    if not path.startswith('/api/course/'):
        return False
    from .course_ai import public_settings
    from .course_jobs import manager
    try:
        if path == '/api/course/settings':
            handler._json(public_settings())
        elif path.startswith('/api/course/references/'):
            from .course_references import reference_store
            handler._json(reference_store().get(path.rsplit('/',1)[-1]))
        elif path == '/api/course/login':
            from .course_bank import login_status
            handler._json(login_status())
        elif path == '/api/course/jobs':
            handler._json([public_job(j) for j in manager().store.recent()])
        elif path.startswith('/api/course/jobs/'):
            handler._json(public_job(manager().store.get(path.rsplit('/', 1)[-1])))
        else:
            handler._json({'ok': False, 'error': '接口不存在'}, 404)
    except (ValueError, FileNotFoundError):
        handler._json({'ok': False, 'error': '作业不存在或编号无效'}, 404)
    return True


def handle_post(handler, path, body):
    if not path.startswith('/api/course/'):
        return False
    from .course_ai import save_settings, ModelClient
    from .course_bank import open_login
    from .course_jobs import manager
    try:
        if path == '/api/course/settings':
            result = save_settings(body)
        elif path == '/api/course/probe':
            result = ModelClient().probe()
        elif path == '/api/course/login':
            if manager().store.active:
                raise NeedAction('browser_busy', '作业正在运行，请等到需要登录或处理结束后打开登录窗口')
            result = open_login()
        elif path == '/api/course/login/close':
            from .course_bank import close_login
            result = close_login()
        elif path == '/api/course/jobs':
            result = public_job(manager().create(body))
        elif path == '/api/course/resume':
            result = public_job(manager().resume(str(body.get('id', ''))))
        elif path == '/api/course/blueprint':
            result = public_job(manager().approve_blueprint(str(body.get('id','')),body.get('changes'),str(body.get('revision',''))))
        else:
            handler._json({'ok': False, 'error': '接口不存在'}, 404)
            return True
        handler._json(result)
    except NeedAction as error:
        handler._json({'ok': False, 'status': error.status, 'error': str(error)}, 409)
    except (ValueError, FileNotFoundError):
        handler._json({'ok': False, 'error': '输入无效，请检查链接、整数参数、服务地址或作业编号'}, 400)
    except Exception:
        handler._json({'ok': False, 'error': '操作失败，请检查本地组件与服务连接'}, 500)
    return True
