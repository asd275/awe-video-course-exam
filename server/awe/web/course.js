'use strict';
const $=id=>document.getElementById(id);
const uiVersion=document.querySelector('meta[name="awe-ui-version"]')?.content;
let uiOutdated=false;
$('reload-page').onclick=()=>location.reload();
const PURPOSES={teaching:'课堂讲义／课件',requirements:'教学与考点要求',sample:'题型与风格样卷'};
function retrievalDiagnosticText(value){
  if(!value)return '';
  const labels={outside_scope:'超出课程范围',unlearned_method:'需要未教方法',unreadable:'信息不足',question_type:'题型不符',requirements:'不符补充要求',other:'其他核验原因'};
  const parts=['同主题 '+value.same_topic+'题','主题待确认 '+value.uncertain_topic+'题','延后核验 '+value.deferred_topic+'题'];
  if(value.source_read_failed)parts.push('原题读取失败 '+value.source_read_failed+'题');
  for(const [key,count] of Object.entries(value.rejection_counts||{}))if(count)parts.push((labels[key]||'其他核验原因')+' '+count+'题');
  if(value.pending)parts.push('待核验 '+value.pending+'题');
  return parts.join(' · ')+'。读取失败和信息不足不等于题目不适配；延后候选仍保留。';
}
const statuses={needs_settings:'待确认范围和要求',needs_blueprint:'待确认组卷方案',created:'已创建',configured:'正在保存要求',queued:'等待运行',running:'处理中',completed:'官网导出完成',needs_export_permission:'需要官网下载权限',needs_export_draft:'官网有待处理的草稿',official_export_failed:'官网下载未完成',needs_model:'需要模型配置',needs_speech_model:'需要本地语音转写模型',needs_login:'需要题库登录或验证',needs_permission:'需要题库权限',needs_bili_login:'需要B站登录',needs_references:'需要处理参考资料',needs_dependencies:'需要安装组件',needs_network:'等待网络恢复',browser_busy:'专用浏览器正忙',time_exceeded:'所选题目超出时限',selection_invalid:'组卷方案需调整或重试',requirements_unmet:'选题要求暂未满足',insufficient_questions:'适配原题不足',interrupted:'运行已中断',failed:'处理失败'};
Object.assign(statuses,{needs_search_decision:'待选择是否继续找题',search_paused:'已暂停找题',search_authorized:'准备继续找题'});
statuses.task_paused='已停止并保留进度';
statuses.needs_speech_gpu='GPU转写需要处理';
statuses.needs_browser_connection='需要连接正常Chrome';
statuses.needs_manual_verification='等待手动验证 · 调试已释放';
statuses.generation_authorized='准备使用现有题目生成';
statuses.execution_budget_reached='自动运行预算已用完';
statuses.needs_catalog_mapping='官方分类尚未匹配';
const fileNames={precision:'教学匹配说明',student:'学生卷 Word',teacher:'教师版 Word',receipt:'官网导出记录',sources:'题目来源',sources_json:'来源数据',scope:'课程范围',verification:'核验摘要',references:'资料使用说明',bundle:'打包下载全部文件'};
function readSaved(key,fallback){try{return JSON.parse(sessionStorage.getItem(key))??fallback}catch{return fallback}}
function save(key,value){try{sessionStorage.setItem(key,JSON.stringify(value))}catch{}}
function forget(key){try{sessionStorage.removeItem(key)}catch{}}
function token(){return crypto.randomUUID().replaceAll('-','')}
let draft=readSaved('awe-material-draft',{});
let submissionId=draft.submission_id||token();
let activeJob=readSaved('awe-active-job','');
let modelReady=false,starting=false,polling=false,viewInitialized=false;
let workspaceView=readSaved('awe-workspace-view',''),currentJob=null,savedModel='',loginWindowState='unknown',savedBase='',savedReviewWorkers=2,modelLoading=true,settingsLoadFailed=false,loginAttempted=false;
let bankBrowserMode='dedicated';
function isNormalChrome(){return ['extension','assistant'].includes(bankBrowserMode)}
const references=[],jobNodes=new Map(),historyNodes=new Map();
let jobRequest=null,jobRefreshQueued=false,jobsVersion=0,lastJobs=[],workspaceRevision=0;
let historyOriginId='',historySelecting=false;
let fieldNumber=0;
async function api(path,body){
  if(uiOutdated&&body!==undefined)throw new Error('页面已更新，请先点击“刷新页面”，再继续操作。当前任务进度已保留。');
  let response;
  try{response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}
  catch{throw new Error('无法连接本地服务。请检查服务是否仍在运行，再重试；已保存的任务会保留。')}
  const servedVersion=response.headers.get('X-Awe-UI-Version');
  if(uiVersion&&servedVersion&&servedVersion!==uiVersion){uiOutdated=true;$('page-update').hidden=false}
  const raw=await response.text();let data;
  try{data=JSON.parse(raw)}catch{throw new Error('服务暂时不可用（'+response.status+'），请稍后重试')}
  if(!response.ok||data.ok===false)throw new Error(data.error||data.message||'请求失败');
  return data;
}
function element(tag,text,cls){const node=document.createElement(tag);if(text!==undefined){if(tag==='button')setActionText(node,text);else node.textContent=text}if(cls)node.className=cls;return node}
function note(id,text,error=false){$(id).textContent=text;$(id).classList.toggle('error',error)}
function localNote(node,text,error=false){node.textContent=text;node.classList.toggle('error',error)}
function jobError(node,job,error){localNote(node,error.message,true);if(workspaceView!=='job'||activeJob!==job.id)note('workspace-note',error.message,true)}
async function action(button,id,fn){if(button.disabled)return;button.disabled=true;note(id,'');try{await fn()}catch(e){note(id,e.message,true)}finally{button.disabled=false}}
function button(text,fn,primary=false){const node=element('button',text,primary?'primary':'secondary');node.type='button';node.onclick=()=>action(node,'workspace-note',fn);return node}
function lockForm(form){
  const controls=[...form.querySelectorAll('input,select,textarea,button')].map(node=>[node,node.disabled]);
  controls.forEach(([node])=>node.disabled=true);form.setAttribute('aria-busy','true');
  return ()=>{controls.forEach(([node,disabled])=>node.disabled=disabled);form.removeAttribute('aria-busy')};
}
// A backdrop click must begin and end outside the panel; dragging out is not dismissal.
for(const dialog of document.querySelectorAll('dialog')){
  let pressedOnBackdrop=false;
  const onBackdrop=event=>{const box=dialog.getBoundingClientRect();return event.target===dialog&&(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)};
  dialog.addEventListener('pointerdown',event=>{pressedOnBackdrop=event.button===0&&event.isPrimary&&onBackdrop(event)});
  dialog.addEventListener('pointercancel',()=>{pressedOnBackdrop=false});
  dialog.addEventListener('click',event=>{const dismiss=pressedOnBackdrop&&onBackdrop(event);pressedOnBackdrop=false;if(dismiss){event.preventDefault();dialog.close()}});
  dialog.addEventListener('close',()=>{pressedOnBackdrop=false});
}
function details(title,text,group=''){const node=element('details',undefined,'accordion-item');if(group)node.name=group;node.append(element('summary',title));if(text)node.append(element('p',text,'small scope'));return node}
function retryLabel(job){if(job.status==='needs_manual_verification')return '验证完成，继续任务';if(job.status==='task_paused')return '继续任务';return job.stage?.includes('下载')||job.status==='official_export_failed'?'重试下载':'重试当前步骤'}
function jobState(job){
  const state=job.status;let kind='pending',icon='…';
  if(state==='running'){kind='active';icon='↻'}
  else if(state==='completed'){kind='success';icon='✓'}
  else if(['search_paused','interrupted','task_paused'].includes(state)){kind='paused';icon='Ⅱ'}
  else if(['failed','selection_invalid','official_export_failed'].includes(state)){kind='error';icon='!'}
  else if(state.startsWith('needs_')||['requirements_unmet','insufficient_questions','time_exceeded','browser_busy','execution_budget_reached'].includes(state)){kind='attention';icon='!'}
  const headings={queued:'等待开始下一步',created:'课程已创建',configured:'正在保存试卷要求',
    search_authorized:'准备补找下一轮题目',generation_authorized:'准备使用现有合适题目生成',
    needs_settings:'确认课程范围与试卷要求',needs_blueprint:'核对组卷方案',
    needs_manual_verification:'完成官网验证后，重新连接继续任务',
    needs_search_decision:'本轮找题已结束',insufficient_questions:'本轮找题已结束',
    task_paused:'任务已停止，进度已保留',search_paused:'进度已保存，可以之后继续',interrupted:'上次处理已中断',completed:'试卷文件已准备好'};
  const next={running:'正在自动处理，暂时无需操作。',queued:'排队后会自动开始，不必重复提交。',
    created:'正在准备课程任务。',configured:'保存完成后会自动继续。',search_authorized:'将复用已有进度，只补找下一轮。',
    generation_authorized:'停止检索，使用已通过核验的现有题目组卷。',
    needs_settings:'核对范围与试卷要求，确认后自动组卷。',needs_blueprint:'核对考点题量与题型，再点击“确认方案，开始找题”。',
    needs_search_decision:job.existing_offer?.can_generate?'选择用现有题目生成，或继续找题。':'继续找题，或调整范围和试卷要求。',
    insufficient_questions:'继续找题，或调整范围和试卷要求。',search_paused:'可用现有合适题目生成，也可之后继续找题或调整要求。',
    task_paused:'点击继续任务，从已保存的进度恢复。',needs_model:'保存并测试模型设置后，再重试当前步骤。',needs_speech_model:'安装本地语音转写模型后重试；它与课程分析模型不同。',
    needs_speech_gpu:'检查NVIDIA驱动、CUDA/cuDNN运行库及可用显存，再重试当前步骤；已下载音频会复用。',
    needs_login:bankBrowserMode==='assistant'?'在任务页完成登录或官网验证，再直接继续任务，无需断开组卷助手。':isNormalChrome()?'先断开Chrome连接，在原题库页完成登录或验证，再重新连接并继续。':'完成组卷网登录或安全验证，关闭专用窗口后重试。',needs_bili_login:'展开本页“B站登录”扫码后，再重试当前步骤。',
    needs_manual_verification:bankBrowserMode==='assistant'?'在保留的任务页手动完成官网验证，然后直接继续任务，无需断开或重连组卷助手。':isNormalChrome()?'等顶部调试提示消失，在保留的题库页手动验证。通过后重新连接Chrome，再继续任务。':'请在官网完成验证，再继续原任务。',
    needs_browser_connection:bankBrowserMode==='assistant'?'打开“正常Chrome连接”，在普通Chrome中连接组卷助手，再继续原任务。':'打开“正常Chrome连接”，安装官方扩展并在Chrome中确认连接，再继续原任务。',
    needs_permission:'核对账户的试题与解析权限后重试。',needs_export_permission:'核对组卷网的文档下载权益后重试下载。',
    needs_export_draft:'先在官网处理已有草稿，再重试下载。',needs_network:'网络恢复后重试，已完成的进度会保留。',
    needs_references:'处理读取失败的参考资料后，再重试。',needs_dependencies:'安装提示中缺少的组件后，再重试。',
    browser_busy:'关闭专用登录窗口，或等待另一个任务结束后重试。',
    time_exceeded:'调整时长或试卷要求，或重试筛选。',requirements_unmet:'按提示调整要求，或重试当前检查。',
    completed:'先预览学生卷与教师版，核对后下载 Word 或打包文件。'};
  let label=statuses[state]||'状态待确认',heading=headings[state]||job.stage||'请查看当前处理提示';
  let help=next[state]||('点击“'+retryLabel(job)+'”继续，已保存的进度会复用。');
  if(state==='execution_budget_reached')help='进度已保留；请查看缺口，调整范围或试卷要求后再运行。';
  if(state==='needs_catalog_mapping')help='查看官方目录映射缺口，核对课程分析与目录范围；程序没有改写关键词继续搜索。';
  if(state==='completed'&&job.export_source!=='xkw_official'){kind='attention';icon='!';label='旧版本地文档';heading='可继续改为官网导出';help='点击“改为官网导出”，复用已有选题继续。'}
  if(bankBrowserMode==='assistant'&&state==='needs_manual_verification'){label=job.auto_verification_resume?'等待验证 · 通过后自动继续':'等待官网手动验证';heading='请在任务页完成官网验证';if(job.auto_verification_resume)help='手动验证通过后，程序检测到页面恢复会自动继续，无需返回点击按钮。可随时停止并保留进度。'}
  if(state==='needs_manual_verification'&&job.verification_phase==='cooldown'){label='验证已通过 · 正在等待';heading='减少访问频率后自动继续';help='无需再次验证。短暂等待后程序会自动继续，也可停止并保留进度。'}
  if(heading===label)heading='当前步骤：'+heading;
  if(job.stop_requested&&['running','queued'].includes(state)){kind='paused';label='正在停止';heading='正在保存进度并停止';help='当前请求结束并保存后停止，请保持本地服务运行。'}
  return {kind,icon,label,heading,help};
}
function statusBadge(job){
  const state=jobState(job),badge=element('span',undefined,'status-badge');badge.dataset.stateKind=state.kind;
  badge.append(element('span',state.label));return badge;
}
function renderJobStatus(box,job){
  const state=jobState(job),panel=element('div',undefined,'job-status');panel.dataset.stateKind=state.kind;panel.dataset.status=job.status;
  panel.append(statusBadge(job),element('h4',state.heading,'job-status-heading'));
  if(!['completed','needs_settings'].includes(job.status)&&job.message){
    const legacyVerification=bankBrowserMode==='assistant'&&job.status==='needs_manual_verification'&&/释放Chrome|顶部.*调试/.test(job.message);
    const description=legacyVerification?'请在保留的题库任务页手动完成官网验证，然后直接继续任务。组卷助手不使用调试器，无需断开或重连，已有进度会复用。':job.message;
    const text=Array.from(description),long=text.length>240;
    panel.append(element('p',long?text.slice(0,180).join('')+'…':description,'status-description'));
    if(long)panel.append(details('查看完整提示',job.message));
  }
  if(job.stop_requested&&['running','queued'].includes(job.status))panel.append(element('p','正在等待当前请求结束并保存进度，随后停止。停止前请保留本地服务运行。','scope-warning'));
  const delivery=job.delivery_progress;
  if(delivery?.audit_passed){
    const facts=element('div',undefined,'delivery-progress');facts.setAttribute('aria-label','交付进度');
    for(const text of ['整卷核验通过 '+delivery.selected_count+'题','学生卷'+(delivery.student?'已保存':'待下载'),'教师版'+(delivery.teacher?'已保存':'待下载')])facts.append(element('span',text,'status-fact'));
    panel.append(facts);
    if(!delivery.complete)panel.append(element('p','选题已通过；两版文件全部检查通过后才算整份试卷完成。','small'));
  }
  if(job.execution_policy?.enabled){
    panel.append(element('p','自动处理：最多3轮、240道候选、累计45分钟；临时故障最多自动恢复2次。','small'));
    if(job.automatic_retry_count)panel.append(element('p','已自动恢复 '+job.automatic_retry_count+' 次，已完成步骤继续复用。','small'));
  }
  if(job.review_execution?.workers>1){
    const value=job.review_execution;
    const reduced=Number.isFinite(value.effective_workers)&&value.effective_workers<value.workers?'；当前模型请求上限已降至 '+value.effective_workers:'';
    panel.append(element('p','核验任务并发上限 '+value.workers+reduced+'；已提交 '+value.batches+' 批。原题读取与核验可重叠进行，结论统一校验保存。','small'));
  }
  const progress=job.precision_progress;
  if(progress&&!['completed','needs_settings','needs_blueprint'].includes(job.status)){
    const facts=element('div',undefined,'status-facts');
    for(const [key,label,unit] of [['round','轮次','轮'],['candidates','候选','题'],['reviewed','已核对','题'],['eligible','初步适配','题']]){
      if(!Number.isFinite(progress[key]))continue;
      const fact=element('span',undefined,'status-fact');fact.append(element('span',label),element('strong',String(progress[key])),element('span',unit));facts.append(fact);
    }
    if(facts.childElementCount)panel.append(facts);
  }
  const next=element('p',undefined,'status-next');next.append(element('strong',['active','pending'].includes(state.kind)?'当前安排':'下一步'),element('span',state.help));panel.append(next);box.append(panel);
}
function select(options,value){const node=element('select');for(const [key,title] of Object.entries(options)){const option=element('option',title);option.value=key;node.append(option)}node.value=value;return node}
function field(parent,title,input){const group=element('div',undefined,'form-field');const label=element('label',title);input.id=input.id||'course-field-'+(++fieldNumber);label.htmlFor=input.id;group.append(label,input);parent.append(group);return input}
function checkbox(title,checked){const label=element('label',undefined,'option');const input=element('input');input.type='checkbox';input.checked=checked;label.append(input,element('span',title));return {label,input}}
function focusJob(){const section=$('jobs-section');section.scrollIntoView({block:'start'});section.focus({preventScroll:true})}
function selectJob(id,fromHistory=false){if(fromHistory&&$('history-panel').open){historySelecting=true;$('history-panel').close()}historyOriginId=fromHistory?id:'';activeJob=id;save('awe-active-job',id);setWorkspaceView('job');if(lastJobs.some(job=>job.id===id))renderJobs(lastJobs);focusJob();return jobs()}
function setWorkspaceView(view,navigation=true){if(navigation)workspaceRevision++;workspaceView=view;save('awe-workspace-view',view)}
function openModelSettings(){const panel=$('model-panel');if(!panel.open)panel.showModal();(modelReady?$('model'):$('key')).focus({preventScroll:true})}
function openBankSettings(){if(isNormalChrome()){openBrowserSettings();return}const control=$('login-close').hidden?$('login'):$('login-close');control.scrollIntoView({block:'center'});control.focus({preventScroll:true})}
function updatePrerequisites(){
  $('model-readiness').textContent=settingsLoadFailed?'配置读取失败':(modelReady?(savedModel||'已配置'):'未配置');
  $('model-readiness').dataset.ready=String(modelReady);$('prepare-model').disabled=modelLoading;
  const needsLogin=['needs_login','needs_browser_connection','needs_manual_verification'].includes(currentJob?.status),needsPermission=['needs_permission','needs_export_permission'].includes(currentJob?.status);
  const windows=bankBrowserMode==='assistant'?{opening:'正在连接组卷助手',ready:'组卷助手已连接',closing:'正在断开助手',failed:'组卷助手未连接'}:isNormalChrome()?{opening:'等待Chrome连接授权',ready:'正常Chrome已连接',closing:'正在断开Chrome',failed:'Chrome未连接'}:{opening:'正在打开登录窗口',ready:'登录窗口已打开',closing:'正在关闭登录窗口',failed:'登录窗口未打开'};
  const bank=windows[loginWindowState]||(needsLogin||needsPermission?(loginAttempted?'待重试任务核验':needsPermission?'需要核对账户权限':'需要登录或验证'):'待取题核验');
  $('bank-readiness').textContent=bank;
  $('bank-readiness').dataset.ready=(needsLogin||needsPermission||loginWindowState==='failed')?'false':isNormalChrome()&&loginWindowState==='ready'?'true':'unknown';
  $('preflight-note').hidden=modelReady;$('preflight-note').textContent=modelReady?'':settingsLoadFailed?'无法读取配置，请打开模型设置查看或重试保存。':'先配置模型才能分析课程；组卷网账户在实际找题时核验。';
}

function updateWorkspace(job,setupStage){
  const active=['running','queued','created','configured','search_authorized','generation_authorized'];
  const busy=job&&(active.includes(job.status)||(job.status==='needs_manual_verification'&&job.auto_verification_resume));$('stop-job').hidden=!busy;$('stop-job').disabled=Boolean(job?.stop_requested);
  setActionText($('stop-job'),job?.stop_requested?'正在保存并停止':workspaceView==='materials'?'停止后台任务':'停止并保留进度');
  const background=lastJobs.filter(item=>active.includes(item.status)&&(workspaceView==='materials'||item.id!==job?.id));
  $('background-task').hidden=!background.length;$('background-task').textContent=background.length?'后台仍有'+background.length+'个任务在处理，切换页面不会停止任务。':'';
  $('open-background').hidden=!background.length;
  const materials=workspaceView==='materials'||!job;
  $('back-to-history').hidden=lastJobs.length===0;
  const historyEntry=historyOriginId&&!materials?'返回任务列表':'查看任务列表';
  if($('back-to-history').textContent!==historyEntry)setActionText($('back-to-history'),historyEntry);
  $('materials-section').hidden=!materials;$('jobs-section').hidden=materials;
  $('job-details-section').hidden=materials||!$('job-details').childElementCount;
  $('return-job').hidden=!materials||!job;$('new-course').hidden=materials;$('clone-course').hidden=materials||job?.status!=='completed';
  if(materials){
    $('workspace-title').textContent='新建组卷';$('workspace-title').removeAttribute('title');$('workspace-stage').textContent='第1步 · 课程材料';
    $('workspace-next').textContent='接下来：确认范围与试卷要求，再自动组卷。';
  }else{
    const original=job.course_analysis||job.analysis;
    $('workspace-title').textContent=original?.title||'课程分析';$('workspace-title').title=$('workspace-title').textContent;
    const stage=['needs_settings','needs_blueprint'].includes(job.status)?2:job.status==='completed'?4:job.exam_configured||job.blueprint?3:1;
    const names={1:'分析课程',2:job.status==='needs_blueprint'?'调整详细方案':'确认范围与试卷要求',3:'自动组卷',4:'预览与下载'};
    $('workspace-stage').textContent='第'+stage+'步 · '+names[stage];
    const remaining={1:'分析后确认教学范围与试卷要求，再开始自动组卷。',2:'确认后自动找题并从学科网组卷；详细方案可按需调整。',3:'按下方提示处理；需要停止时会保留已保存进度。',4:'先预览试卷，再下载学生卷与教师版。'};
    $('workspace-next').textContent=remaining[stage];
  }
  renderHistory();
}
$('close-model').onclick=()=>$('model-panel').close();
$('model-panel').addEventListener('close',()=>{$('key').value='';$('base').value=savedBase||'https://api.deepseek.com';$('model').value=savedModel||'deepseek-flash';$('review-workers').value=String(savedReviewWorkers)});
$('open-bili').onclick=()=>openBiliLogin();$('close-bili').onclick=()=>$('bili-panel').close();
$('open-background').onclick=()=>{const item=lastJobs.find(item=>['running','queued','created','configured','search_authorized','generation_authorized'].includes(item.status));if(item)selectJob(item.id)};
$('stop-job').onclick=event=>action(event.currentTarget,'workspace-note',async()=>{if(!currentJob)return;const result=await api('/api/course/stop',{id:currentJob.id});await jobs(true);note('workspace-note',result.status==='completed'?'任务已完成，可预览试卷。':result.status==='task_paused'?'任务已停止，进度已保留。':'已请求停止；当前请求结束并保存进度后会停下。')});
$('prepare-model').onclick=openModelSettings;
$('new-course').onclick=()=>{setWorkspaceView('materials');$('materials-panel').open=true;updateWorkspace(currentJob);$('url').focus();$('materials-section').scrollIntoView({block:'start'})};
$('return-job').onclick=()=>{setWorkspaceView('job');updateWorkspace(currentJob,Number($('jobs').querySelector('[data-setup-form]')?.dataset.stage)||undefined);focusJob()};
$('back-to-history').onclick=()=>{
  const panel=$('history-panel');if(!panel.open)panel.showModal();
  const target=historyNodes.get(historyOriginId)?.action;
  if(target?.isConnected){target.focus({preventScroll:true});const area=$('history-scroll'),box=target.getBoundingClientRect(),viewport=area.getBoundingClientRect();if(box.top<viewport.top)area.scrollTop-=viewport.top-box.top+12;else if(box.bottom>viewport.bottom)area.scrollTop+=box.bottom-viewport.bottom+12}
  else $('history-query').focus({preventScroll:true});
};
$('close-history').onclick=()=>$('history-panel').close();
$('history-panel').addEventListener('close',()=>{if(historySelecting){historySelecting=false;return}if(!$('back-to-history').hidden)$('back-to-history').focus({preventScroll:true})});
$('clone-course').onclick=event=>action(event.currentTarget,'workspace-note',async()=>{
  if(!currentJob)return;
  const navigation=workspaceRevision;
  const next=await api('/api/course/clone',{id:currentJob.id});
  if(navigation===workspaceRevision){activeJob=next.id;save('awe-active-job',next.id);setWorkspaceView('job');await jobs(true);if(activeJob===next.id&&workspaceView==='job')focusJob()}
  else{note('workspace-note','重新组卷任务已创建，可在“组卷任务”列表中查看。');await jobs(true)}
});
function persistMaterials(){save('awe-material-draft',{course_input:$('url').value,submission_id:submissionId,references:references.filter(x=>x.id).map(x=>({id:x.id,name:x.name,purpose:x.purpose}))})}
function editedMaterials(){submissionId=token();persistMaterials()}
function syncMaterialHighlight(){
  const input=$('url'),mirror=$('material-input-highlight');
  mirror.style.width=input.clientWidth+'px';mirror.style.height=input.clientHeight+'px';
  mirror.scrollTop=input.scrollTop;mirror.scrollLeft=input.scrollLeft;
}
function isBiliMaterialUrl(url){
  try{return ['bilibili.com','www.bilibili.com','m.bilibili.com','b23.tv','bili2233.cn','bili223.cn','bili22.cn','bili23.cn','bili33.cn'].includes(new URL(url).hostname)}catch{return false}
}
function pasteMaterialWithSpace(event){
  const input=$('url'),pasted=event.clipboardData?.getData('text/plain').replace(/\r\n?/g,'\n');
  if(!pasted||input.disabled||input.readOnly||input.value.slice(input.selectionEnd).trim())return;
  const matches=[...pasted.matchAll(/https?:\/\/[^\s<>【】「」“”]+/gi)],last=matches.at(-1);
  if(!last||!isBiliMaterialUrl(last[0].replace(/[。，；,;）)]+$/u,''))||pasted.slice(last.index+last[0].length).trim())return;
  const suffix=input.value.slice(input.selectionEnd),combined=pasted+suffix;
  const trailing=combined.match(/(?:\n[ \t]*)*$/)[0],missing=Math.max(0,2-(trailing.match(/\n/g)||[]).length);
  if(!missing&&!suffix)return;
  const replacement=combined+'\n'.repeat(missing),start=input.selectionStart;
  if(input.maxLength>=0&&start+replacement.length>input.maxLength)return;
  event.preventDefault();input.setSelectionRange(start,input.value.length);
  // Chrome/Edge insert the paste plus spacing in one native undo transaction.
  if(!document.execCommand('insertText',false,replacement)){
    input.setRangeText(replacement,start,input.value.length,'end');
    input.dispatchEvent(new Event('input',{bubbles:true}));
  }
  syncMaterialHighlight();
}
function renderMaterialHighlight(){
  const input=$('url'),mirror=$('material-input-highlight'),value=input.value;
  const parts=document.createDocumentFragment();let start=0;
  for(const match of value.matchAll(/https?:\/\/[^\s<>【】「」“”]+/gi)){
    const url=match[0].replace(/[。，；,;）)]+$/u,'');if(!url)continue;
    let linkStart=match.index;
    if(isBiliMaterialUrl(url)){
      const title=value.slice(start,match.index).match(/【[^【】\r\n]+】[ \t]*(?:\r?\n[ \t]*)?$/u);
      if(title)linkStart=match.index-title[0].length;
    }
    parts.append(document.createTextNode(value.slice(start,linkStart)),element('span',value.slice(linkStart,match.index+url.length),'material-link'));
    start=match.index+url.length;
  }
  parts.append(document.createTextNode(value.slice(start)),document.createTextNode('\u200b'));
  mirror.replaceChildren(parts);syncMaterialHighlight();
}
$('url').value=typeof draft.course_input==='string'?draft.course_input:[draft.url,draft.course_notes].filter(x=>typeof x==='string'&&x).join('\n\n');
$('material-editor').classList.add('has-highlight');renderMaterialHighlight();
$('url').addEventListener('input',()=>{renderMaterialHighlight();editedMaterials()});
$('url').addEventListener('paste',pasteMaterialWithSpace);
$('url').addEventListener('scroll',syncMaterialHighlight);
new ResizeObserver(syncMaterialHighlight).observe($('url'));
$('attach-references').onclick=()=>$('references').click();
function updateStart(){
  const blocked=references.some(x=>x.status!=='ready');
  $('start').disabled=starting||blocked||!modelReady;
  $('open-model').hidden=modelReady;
  $('course-form').setAttribute('aria-busy',String(starting));
  for(const id of ['references','url','attach-references'])$(id).disabled=starting;
  if(blocked)note('references-note','等待资料读取完成，或移除读取失败的资料后继续。');
  else note('references-note',references.length?'已选'+references.length+'份资料。请核对用途与读取预览。':'');
  if(!starting&&!modelReady){note('start-note','请先在模型设置中保存并测试密钥，再分析课程。');$('start-note').dataset.readiness='blocked'}
  else if(!starting&&modelReady&&$('start-note').dataset.readiness==='blocked'){note('start-note','');delete $('start-note').dataset.readiness}
}
function renderReferences(){
  const list=$('reference-list');list.replaceChildren();
  for(const item of references){
    const box=element('div',undefined,'reference');box.append(element('strong',item.name));
    const purpose=field(box,'这份资料用于',select(PURPOSES,item.purpose||'teaching'));purpose.disabled=starting;
    purpose.onchange=()=>{item.purpose=purpose.value;editedMaterials()};
    box.append(element('p',item.status==='ready'?'已读取 · '+item.text_chars+'字':item.message||'正在读取…','small'+(item.status==='failed'?' error':'')));
    if(item.preview){const preview=details('查看读取预览');preview.append(element('pre',item.preview));for(const warning of item.warnings||[])preview.append(element('p',warning,'small'));box.append(preview)}
    const remove=element('button','移除','secondary');remove.type='button';remove.disabled=starting;remove.onclick=()=>{references.splice(references.indexOf(item),1);editedMaterials();renderReferences()};box.append(remove);list.append(box);
  }
  persistMaterials();updateStart();
}
async function pollReference(item){
  if(!references.includes(item))return;
  try{const value=await api('/api/course/references/'+item.id);Object.assign(item,value);renderReferences();if(item.status==='processing')setTimeout(()=>pollReference(item),1500)}
  catch(e){Object.assign(item,{status:'failed',message:e.message});renderReferences()}
}
for(const item of draft.references||[]){if(item&&/^[0-9a-f]{32}$/.test(item.id)){references.push({...item,status:'processing'});pollReference(references.at(-1))}}
renderReferences();
$('references').onchange=async event=>{
  const files=[...event.target.files];event.target.value='';
  if(references.length+files.length>5){note('references-note','最多选择5份资料，请先移除多余资料。',true);return}
  const pending=files.map(file=>({name:file.name,purpose:'teaching',status:'uploading',message:'正在上传…',file}));references.push(...pending);editedMaterials();renderReferences();
  for(const item of pending){
    if(!references.includes(item))continue;
    try{
      if(!item.file.size||item.file.size>20*1024*1024)throw new Error('每份资料须大于0字节且不超过20MB');
      const response=await fetch('/api/course/references?name='+encodeURIComponent(item.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:item.file});
      let value;try{value=await response.json()}catch{throw new Error('资料上传失败，请检查连接后重试')}
      if(!references.includes(item))continue;
      if(!response.ok||value.ok===false)throw new Error(value.error||'资料上传失败');
      if(references.some(x=>x!==item&&x.id===value.id)){references.splice(references.indexOf(item),1);renderReferences();continue}
      Object.assign(item,value);delete item.file;renderReferences();if(item.status==='processing')pollReference(item);
    }catch(error){Object.assign(item,{status:'failed',message:error.message});delete item.file;renderReferences()}
  }
};
async function settings(){
  const value=await api('/api/course/settings');savedBase=value.base_url;savedModel=value.model;savedReviewWorkers=value.review_workers??2;modelReady=value.has_key;modelLoading=false;settingsLoadFailed=false;
  $('base').value=savedBase;$('model').value=savedModel;$('review-workers').value=String(savedReviewWorkers);note('key-state',modelReady?'已保存密钥，留空会保留现有密钥。':'尚未配置密钥');updatePrerequisites();updateStart();
}
$('open-model').onclick=openModelSettings;
$('model-form').onsubmit=event=>{event.preventDefault();action(event.submitter||$('model-form').querySelector('[type=submit]'),'model-note',async()=>{
  const unlock=lockForm($('model-form'));try{
  note('model-note','正在保存并测试模型连接…');await api('/api/course/settings',{base_url:$('base').value,model:$('model').value,api_key:$('key').value,review_workers:Number($('review-workers').value)});$('key').value='';await settings();
  const result=await api('/api/course/probe',{});$('models').replaceChildren(...result.models.map(x=>{const option=element('option');option.value=x;return option}));note('model-note','连接通过，可以分析课程。');note('start-note','');note('workspace-note','模型设置已保存，连接测试通过。');$('model-panel').close()
  }finally{unlock()}
})};
$('clear-key').onclick=event=>action(event.currentTarget,'model-note',async()=>{const unlock=lockForm($('model-form'));try{await api('/api/course/settings',{clear_key:true});await settings();note('model-note',modelReady?'本地密钥已清除，当前仍使用环境变量中的密钥。':'已清除本地密钥')}finally{unlock()}});
const usageHelp=$('usage-help');
$('open-help').onclick=()=>{usageHelp.showModal();document.body.classList.add('help-open')};
$('close-help').onclick=()=>{document.body.classList.remove('help-open');usageHelp.close()};
usageHelp.addEventListener('cancel',()=>document.body.classList.remove('help-open'));
usageHelp.addEventListener('close',()=>{if(!usageHelp.open)document.body.classList.remove('help-open')});
let loginGeneration=0,loginTimer=null,loginPending=false,loginFocusPending=false;
function applyLoginState(value){
  const previousMode=bankBrowserMode;
  bankBrowserMode=value.mode||'dedicated';
  loginWindowState=value.status;updatePrerequisites();
  const needsVerification=['needs_login','needs_manual_verification','needs_permission','needs_export_permission'].includes(currentJob?.status);
  const message=bankBrowserMode==='assistant'&&value.status==='ready'?(needsVerification?'请在题库页完成登录或验证，保持该页打开。':'保持 Chrome 打开，需要官网验证时在题库页完成即可。'):isNormalChrome()?value.message:value.status==='failed'?value.message:value.status==='ready'?'在专用窗口完成登录或安全验证，操作后关闭窗口'+(needsVerification?'，再重试原任务。':'，返回组卷。'):value.status==='closed'&&loginAttempted?(needsVerification?'登录窗口已关闭；请重试原任务核验账户状态。':'登录窗口已关闭；实际找题时会核验账户状态。'):'';
  if(isNormalChrome())note('chrome-note',value.message||'尚未连接',value.status==='failed');
  $('chrome-connect').disabled=bankBrowserMode==='extension'&&['opening','ready','closing'].includes(value.status);
  $('chrome-disconnect').disabled=!isNormalChrome()||!['opening','ready'].includes(value.status);
  $('assistant-connect').disabled=bankBrowserMode==='assistant'&&value.status==='ready';
  $('assistant-disconnect').disabled=bankBrowserMode!=='assistant'||value.status!=='ready';
  if(bankBrowserMode==='assistant')note('assistant-note',value.message||'尚未连接',value.status==='failed');
  $('legacy-browser-options').open=bankBrowserMode==='extension';
  if(previousMode!==bankBrowserMode&&lastJobs.length)renderJobs(lastJobs);
  note('login-note',message,value.status==='failed');$('login-note').hidden=!message;syncLoginButtons();
  document.querySelectorAll('[data-verification-resume]').forEach(node=>{node.disabled=isNormalChrome()&&value.status!=='ready'});
}
function syncLoginButtons(){
  const opened=['opening','ready','closing'].includes(loginWindowState);
  $('login').hidden=opened&&!isNormalChrome();$('login').disabled=loginPending||(opened&&!isNormalChrome());
  $('browser-setup').hidden=isNormalChrome();
  $('login-close').hidden=!opened;$('login-close').disabled=loginPending||!['opening','ready'].includes(loginWindowState);
  setActionText($('login'),bankBrowserMode==='assistant'?(loginWindowState==='ready'?'查看组卷助手':'连接组卷助手'):isNormalChrome()?(loginWindowState==='ready'?'查看Chrome连接':'连接正常Chrome'):'登录组卷网');
  setActionText($('login-close'),bankBrowserMode==='assistant'?'断开组卷助手':isNormalChrome()?'断开Chrome连接':'关闭登录窗口');
  if(loginFocusPending&&!loginPending){const target=opened?$('login-close'):$('login');if(document.activeElement!==document.body&&![$('login'),$('login-close')].includes(document.activeElement))loginFocusPending=false;else if(!target.disabled){target.focus({preventScroll:true});loginFocusPending=false}}
}
async function loginState(generation=loginGeneration){
  try{
    const value=await api('/api/course/login');if(generation!==loginGeneration)return;
    applyLoginState(value);clearTimeout(loginTimer);
    if(['opening','ready','closing'].includes(value.status))loginTimer=setTimeout(()=>loginState(generation),2000);
  }catch(error){if(generation===loginGeneration){note('login-note',error.message,true);$('login-note').hidden=false}}
}
async function loginAction(path){
  if(loginPending)return;loginFocusPending=[$('login'),$('login-close')].includes(document.activeElement);loginPending=true;const generation=++loginGeneration;clearTimeout(loginTimer);syncLoginButtons();
  try{const value=await api(path,{});if(!path.endsWith('/close'))loginAttempted=true;applyLoginState({...value,status:value.status||(path.endsWith('/close')?'closing':'opening')})}
  catch(error){note('login-note',error.message,true);$('login-note').hidden=false}
  finally{loginPending=false;syncLoginButtons();loginTimer=setTimeout(()=>loginState(generation),1000)}
}
$('login').onclick=()=>isNormalChrome()?openBrowserSettings():loginAction('/api/course/login');
$('login-close').onclick=()=>loginAction('/api/course/login/close');
function openBrowserSettings(){if(!$('browser-panel').open)$('browser-panel').showModal();$(bankBrowserMode==='extension'?'chrome-connect':'assistant-connect').focus({preventScroll:true});loginState()}
$('browser-setup').onclick=openBrowserSettings;
$('close-browser-panel').onclick=()=>$('browser-panel').close();
$('browser-panel').addEventListener('close',()=>{if(isNormalChrome()&&document.activeElement===document.body)$('login').focus({preventScroll:true})});
$('chrome-connect').onclick=async()=>{
  $('chrome-connect').disabled=true;
  try{await api('/api/course/browser',{mode:'extension'});await loginAction('/api/course/login')}
  catch(error){note('chrome-note',error.message,true)}
  finally{await loginState();if(!['opening','ready','closing'].includes(loginWindowState))$('chrome-connect').disabled=false}
};
$('chrome-disconnect').onclick=()=>loginAction('/api/course/login/close');
$('assistant-disconnect').onclick=()=>loginAction('/api/course/login/close');
$('assistant-folder').onclick=event=>action(event.currentTarget,'assistant-note',async()=>{await api('/api/course/assistant/folder',{});note('assistant-note','已打开扩展文件夹。请在Chrome扩展管理页加载这个文件夹，再回来连接。')});
$('assistant-connect').onclick=event=>action(event.currentTarget,'assistant-note',async()=>{
  if(!globalThis.chrome?.runtime?.sendMessage)throw new Error('请在普通Chrome中打开本地组卷网页，并先加载组卷助手扩展；应用内浏览器无法连接Chrome扩展。');
  const pair=await api('/api/course/assistant/pair',{});
  await new Promise((resolve,reject)=>chrome.runtime.sendMessage(pair.extension_id,{type:'awe-connect',token:pair.token,generation:pair.generation},reply=>{
    if(chrome.runtime.lastError||!reply?.ok)reject(new Error('尚未连接到组卷助手。请确认已加载本项目扩展，并在普通Chrome中打开本页。'));
    else resolve();
  }));
  await api('/api/course/browser',{mode:'assistant'});await api('/api/course/assistant/probe',{});await loginState();await jobs(true);
  note('assistant-note','已连接组卷助手。请保持Chrome打开，返回原任务继续。遇到验证时手动完成即可，无需断开助手。');
}).finally(()=>loginState());
$('chrome-dedicated').onclick=async()=>{
  try{if(isNormalChrome()&&['opening','ready'].includes(loginWindowState))await api('/api/course/login/close',{});await api('/api/course/browser',{mode:'dedicated'});await loginState();note('chrome-note','已切回专用浏览器。')}
  catch(error){note('chrome-note',error.message,true)}
};

let biliGeneration=0,biliTimer=null;
$('bili-panel').addEventListener('close',()=>{biliGeneration++;clearTimeout(biliTimer);$('bili-qr').hidden=true;$('bili-qr-image').removeAttribute('src');note('bili-note','');setActionText($('bili-start'),'获取B站登录二维码')});
async function biliState(){try{const value=await api('/api/course/bilibili');note('bili-state',value.has_cookie?'已保存B站登录信息，读取视频时会核验。':'公开课程通常无需登录；无法读取时再扫码。')}catch(error){note('bili-state',error.message,true)}}
function openBiliLogin(){if(!$('bili-panel').open)$('bili-panel').showModal();$('bili-start').focus({preventScroll:true})}
async function pollBili(key,generation){
  if(generation!==biliGeneration)return;
  try{
    const value=await api('/api/course/bilibili/qr/poll',{key});if(generation!==biliGeneration)return;
    note('bili-note',value.message);
    if(value.state==='ok'||value.state==='expired'){
      $('bili-qr').hidden=true;$('bili-qr-image').removeAttribute('src');setActionText($('bili-start'),'重新获取B站登录二维码');
      if(value.state==='ok')await biliState();return;
    }
    biliTimer=setTimeout(()=>pollBili(key,generation),2000);
  }catch(error){if(generation===biliGeneration)note('bili-note',error.message,true)}
}
$('bili-start').onclick=event=>action(event.currentTarget,'bili-note',async()=>{
  clearTimeout(biliTimer);const generation=++biliGeneration;$('bili-qr').hidden=true;note('bili-note','正在获取二维码…');
  const value=await api('/api/course/bilibili/qr/start',{});if(generation!==biliGeneration)return;
  $('bili-qr-image').src=value.qr;$('bili-qr').hidden=false;note('bili-note','请用B站 App 扫码，并在手机上确认登录。');
  biliTimer=setTimeout(()=>pollBili(value.key,generation),1500);
});
$('course-form').onsubmit=async event=>{
  event.preventDefault();if(starting||!modelReady||references.some(x=>x.status!=='ready'))return;
  const navigation=workspaceRevision;
  starting=true;renderReferences();note('start-note','正在保存课程，随后分析视频与资料…');
  try{
    const value=await api('/api/course/jobs',{workflow:'guided',submission_id:submissionId,course_input:$('url').value,reference_ids:references.map(x=>x.id),reference_purposes:Object.fromEntries(references.map(x=>[x.id,x.purpose||'teaching']))});
    const follow=navigation===workspaceRevision;
    if(follow){activeJob=value.id;save('awe-active-job',activeJob);setWorkspaceView('job');$('materials-panel').open=false}
    $('url').value='';renderMaterialHighlight();references.splice(0);submissionId=token();forget('awe-material-draft');
    note(follow?'start-note':'workspace-note',follow?'课程已保存；在当前任务中继续操作。':'课程任务已创建，可在“组卷任务”列表中查看。');await jobs(true);if(follow&&activeJob===value.id&&workspaceView==='job')focusJob();
  }catch(error){note(workspaceView==='materials'?'start-note':'workspace-note',error.message,true)}finally{starting=false;renderReferences()}
};
function typeNames(subject){
  if(subject==='语文')return ['选择题','现代文阅读','文言文阅读','古代诗歌阅读','名句名篇默写','作文'];
  if(subject==='英语')return ['单项选择','阅读理解','完形填空','语法填空','书面表达'];
  if(['政治','历史','地理'].includes(subject))return ['单选题','材料分析题','综合题'];
  return ['单选题','多选题','填空题','解答题'];
}
function typePicker(parent,options,chosen){
  const box=element('div',undefined,'type-options');const inputs=[];
  for(const name of [...new Set([...options,...chosen])]){const entry=checkbox(name,chosen.includes(name));entry.input.value=name;inputs.push(entry.input);box.append(entry.label)}
  parent.append(box);return {box,value:()=>inputs.filter(x=>x.checked).map(x=>x.value)};
}
function renderSetup(box,job){
  const analysis=job.course_analysis||job.analysis;
  const key='awe-setup-'+job.id;const stored=readSaved(key,{});const saved=stored.revision===job.settings_revision?stored:{};
  const current={...job.request,...saved};
  const form=element('form');form.dataset.setupForm=job.id;form.dataset.revision=job.settings_revision;
  const scope=element('div'),exam=element('div');form.classList.add('setup-form');form.append(scope,exam);const advanced=details('更多设置：学生基础、时长与详细方案');advanced.classList.add('exam-options');
  scope.append(element('h4','本次要考哪些内容？'),element('p',analysis.summary||'请核对视频中识别出的课程内容。','small'));
  renderMaterialReview(scope,job);
  const scopeControls=[];const topics=Array.isArray(saved.scope_topics)?saved.scope_topics:(current.scope_topics?.length?current.scope_topics:analysis.topics);
  for(const topic of analysis.topics){const row=element('div',undefined,'scope-topic'),entry=checkbox(topic,topics.includes(topic));scopeControls.push(entry.input);entry.input.value=topic;row.append(entry.label);renderScopeEvidence(row,job,topic);scope.append(row)}
  if(job.source_job)scope.append(element('p','已复用本课分析；可重新设置要求。相同要求可能选到与上一份相同的题目。','small'));
  if(analysis.visual_uncertainties?.length)scope.append(element('p','请特别核对：'+analysis.visual_uncertainties.join('；'),'scope-warning'));
  scope.append(element('p','取消勾选的知识点不纳入本次组卷。只能选择已分析的内容；视频理解有误时请调整材料后重新分析。','small'));
  const scopeNote=element('p','','note');scopeNote.setAttribute('role','status');scope.append(scopeNote);
  exam.append(element('h4','这份试卷怎么考？'));
  const summary=element('p','','small');exam.append(summary);
  const row=element('div',undefined,'row');exam.append(row);
  const count=element('input');count.type='number';count.min='1';count.max='60';count.step='1';count.required=true;count.value=current.count??15;field(row,'题数',count);
  const difficulty=field(row,'题目难度',select({容易:'简单',适中:'中等',困难:'困难'},({简单:'容易',中等:'适中'}[current.difficulty]||current.difficulty||'适中')));
  const level=field(advanced,'学生基础',select({foundation:'基础薄弱',standard:'一般水平',advanced:'较熟练'},current.student_level||'standard'));
  advanced.append(element('p','学生基础用于估计用时和选择解题步骤。','small'));
  exam.append(element('label','允许哪些题型？（可多选）'));
  const picker=typePicker(exam,typeNames(analysis.subject),current.question_types||[]);
  const otherTypes=element('input');otherTypes.placeholder='其他题型：按题库名称填写，多个用顿号分隔';otherTypes.maxLength=300;exam.append(otherTypes);
  exam.append(element('p','不选表示题型不限，由方案建议；选定后只从这些题型中组卷。','small'));
  const limited=checkbox('限制整卷作答时长',current.time_limit!==false);advanced.append(limited.label);
  const minutes=element('input');minutes.type='number';minutes.min='1';minutes.max='180';minutes.step='1';minutes.required=true;minutes.value=current.minutes??40;
  const minuteLabel=element('label','最长用时（分钟）');minuteLabel.append(minutes);advanced.append(minuteLabel);
  function timeState(){minuteLabel.hidden=!limited.input.checked;minutes.disabled=!limited.input.checked}timeState();limited.input.addEventListener('change',timeState);
  advanced.append(element('p','未启用时仅报告预计用时；启用后按时限筛选，不会自动减题。','small'));
  const requirements=element('textarea');requirements.maxLength=2000;requirements.rows=2;requirements.value=current.requirements||'';requirements.placeholder='例如：重点辨析易错概念，避免计算量大的题。';field(exam,'其他选题要求（可选）',requirements);
  const result=element('p','','note');result.setAttribute('role','status');
  const runDefaults=readSaved('awe-run-preferences',{enabled:true,flexible_allocation:false});
  const runPolicy=saved.execution||job.execution_policy||runDefaults;
  const automatic=checkbox('自动补题和恢复临时故障',runPolicy.enabled!==false);
  const flexible=checkbox('允许微调考点题量（全部启用考点仍须覆盖，总题量不变）',runPolicy.flexible_allocation===true);
  advanced.append(automatic.label,element('p','最多3轮、240道候选、累计运行45分钟；临时故障最多恢复2次。登录、验证码、权限和质量问题会保留进度并提示。','small'),flexible.label);
  const review=checkbox('先查看并调整详细方案',saved.review_plan===true);advanced.append(review.label,element('p','需要逐项调整配额、题型或方法时启用；默认自动分配。','small'));exam.append(advanced);
  if(job.can_cancel_settings)exam.append(button('取消修改，返回原任务',async()=>{await api('/api/course/cancel-settings',{id:job.id,revision:job.settings_revision});forget(key);await jobs(true)}));
  const submit=element('button','确认要求，开始组卷','primary');submit.type='submit';exam.append(submit,result);
  function values(){return {scope_topics:scopeControls.filter(x=>x.checked).map(x=>x.value),count:Number(count.value),difficulty:difficulty.value,student_level:level.value,time_limit:limited.input.checked,minutes:limited.input.checked?Number(minutes.value):(Number(minutes.value)>0&&Number.isInteger(Number(minutes.value))&&Number(minutes.value)<=180?Number(minutes.value):40),question_types:[...new Set([...picker.value(),...otherTypes.value.split(/[、,，\n]/).map(x=>x.trim()).filter(Boolean)])],requirements:requirements.value}}
  function execution(){return {enabled:automatic.input.checked,flexible_allocation:flexible.input.checked}}
  function persist(){advanced.firstChild.textContent='更多设置 · '+level.selectedOptions[0].textContent+' · '+(limited.input.checked?'限时'+(minutes.value||'待填写')+'分钟':'不限时长')+' · '+(review.input.checked?'先看详细方案':'自动分配');save(key,{...values(),execution:execution(),review_plan:review.input.checked,revision:job.settings_revision,stage:2})}
  function showStage(){form.dataset.stage='2';scope.hidden=false;exam.hidden=false;summary.textContent='本次范围：'+scopeControls.filter(x=>x.checked).map(x=>x.value).join('、');persist();updateWorkspace(job,2)}
  form.addEventListener('input',()=>{summary.textContent='本次范围：'+scopeControls.filter(x=>x.checked).map(x=>x.value).join('、');persist()});form.addEventListener('change',persist);
  showStage();
  form.onsubmit=async event=>{
    event.preventDefault();if(submit.disabled)return;const settings=values();
    if(!settings.scope_topics.length){showStage(2);localNote(scopeNote,'至少选择一个知识点。',true);return}
    if(settings.question_types.length>10){localNote(result,'最多选择10种题型。',true);return}
    const unlock=lockForm(form);localNote(result,review.input.checked?'正在准备详细方案…':'正在保存要求，随后自动找题组卷…');
    try{await api('/api/course/configure',{id:job.id,revision:job.settings_revision,settings,review_plan:review.input.checked,execution:execution()});save('awe-run-preferences',execution());forget(key);await jobs(true)}
    catch(error){jobError(result,job,error)}finally{unlock()}
  };
  box.append(form);
}
function renderBlueprint(box,job,group=''){
  if(!job.blueprint)return;
  const editable=job.status==='needs_blueprint';const panel=details(editable?'确认组卷方案':'查看组卷目标与视频依据',undefined,group);panel.open=editable;
  if(editable)panel.append(element('p','先核对各考点的题量和题型。确认后才会打开题库找题。设为0题表示不考该目标。','small'));
  const form=element('form');form.dataset.blueprintForm=job.id;
  const key='awe-plan-'+job.id;const stored=readSaved(key,{});const saved=stored.revision===job.blueprint_key?stored:{};
  const controls=[];
  for(const objective of job.blueprint.objectives){
    const goal=element('div',undefined,'goal');goal.append(element('h4',objective.title),element('p','知识点：'+objective.concepts.join('、')+'\n已教方法：'+(objective.methods.map(x=>x.name).join('；')||'概念理解'),'small scope'));
    if(objective.evidence_support)goal.append(element('p',evidenceSupportText(objective.evidence_support),'small'));
    if(editable){
      const previous=(saved.objectives||[]).find(x=>x.id===objective.id)||objective;
      const count=element('input');count.type='number';count.min='0';count.max=String(job.request.count);count.step='1';count.required=true;count.value=previous.target_count;field(goal,'分配题量',count);
      const allowed=job.request.question_types?.length?job.request.question_types:typeNames(job.analysis?.subject);
      const picker=typePicker(goal,allowed,previous.question_types||[]);
      const focus=element('input');focus.maxLength=200;focus.value=previous.focus||'';focus.placeholder='这一目标更侧重什么？';field(goal,'选题侧重（可选）',focus);
      controls.push({id:objective.id,count,picker,focus});
    }else goal.append(element('p',objective.target_count+'题 · '+(objective.question_types.join('、')||'题型不限'),'small'));
    const evidence=details('查看视频依据');for(const source of objective.evidence)evidence.append(element('blockquote',source.location+'\n'+source.quote));for(const method of objective.methods)for(const source of method.evidence)evidence.append(element('blockquote',method.name+'\n'+source.location+'\n'+source.quote));goal.append(evidence);form.append(goal);
  }
  if(job.blueprint.excluded_topics.length||job.blueprint.excluded_methods.length)form.append(element('p','不考知识：'+(job.blueprint.excluded_topics.join('、')||'无额外排除项')+'\n不使用的方法：'+(job.blueprint.excluded_methods.join('、')||'无额外排除项'),'small scope'));
  if(editable){
    let submitting=false;
    const extra=element('textarea');extra.rows=2;extra.maxLength=1200;extra.value=saved.extra||'';extra.placeholder='每行一项';field(form,'还要排除哪些知识？（可选）',extra);
    const extraMethods=element('textarea');extraMethods.rows=2;extraMethods.maxLength=1200;extraMethods.value=saved.extraMethods||'';extraMethods.placeholder='每行一项';field(form,'还要排除哪些方法？（可选）',extraMethods);
    const total=element('p','','note');total.setAttribute('role','status');form.append(total);
    const distribute=button('按当前比例分配总题量',async()=>{
      const active=controls.filter(x=>Number(x.count.value)>0);const targets=active.length?active:controls;
      const weights=targets.map(x=>Math.max(1,Number(x.count.value)||1));const sum=weights.reduce((n,x)=>n+x,0);
      const shares=weights.map(x=>job.request.count*x/sum);const counts=shares.map(Math.floor);
      const order=shares.map((x,i)=>({i,remainder:x-counts[i]})).sort((a,b)=>b.remainder-a.remainder);
      for(let i=0,left=job.request.count-counts.reduce((n,x)=>n+x,0);i<left;i++)counts[order[i].i]++;
      targets.forEach((x,i)=>x.count.value=counts[i]);persist();
    });form.append(distribute);
    const back=button('返回修改范围和试卷要求',async()=>{await api('/api/course/edit-settings',{id:job.id});await jobs(true)});back.hidden=!job.workflow_version;form.append(back);
    const submit=element('button','确认方案，开始找题','primary');submit.type='submit';form.append(submit);
    const status=element('p','','note');status.setAttribute('role','status');form.append(status);
    function objectives(){return controls.map(x=>({id:x.id,target_count:Number(x.count.value),question_types:x.picker.value(),focus:x.focus.value}))}
    function persist(){const choices=objectives();const allocated=choices.reduce((n,x)=>n+x.target_count,0);const valid=choices.every(x=>Number.isInteger(x.target_count)&&x.target_count>=0)&&allocated===job.request.count;localNote(total,'已分配 '+allocated+' / '+job.request.count+' 题'+(valid?'，可以开始找题。':'，请调整配额或使用自动分配。'),!valid);submit.disabled=submitting||!valid;save(key,{revision:job.blueprint_key,objectives:choices,extra:extra.value,extraMethods:extraMethods.value})}
    form.addEventListener('input',persist);form.addEventListener('change',persist);persist();
    form.onsubmit=async event=>{event.preventDefault();if(submitting||submit.disabled)return;submitting=true;let accepted=false;const unlock=lockForm(form);localNote(status,'正在确认方案并启动题库检索…');
      try{await api('/api/course/blueprint',{id:job.id,revision:job.blueprint_key,changes:{objectives:objectives(),excluded_topics:extra.value.split('\n').map(x=>x.trim()).filter(Boolean),excluded_methods:extraMethods.value.split('\n').map(x=>x.trim()).filter(Boolean)}});accepted=true;forget(key);await jobs(true)}
      catch(error){jobError(status,job,error)}finally{submitting=false;unlock();if(!accepted)persist()}
    };
  }
  panel.append(form);box.append(panel);
}
function officialNodeEvidence(route){
  const box=element('span');let label=element('span',route.name);
  try{
    const url=new URL(route.url||route.official_url);
    if(url.protocol==='https:'&&url.hostname==='zujuan.xkw.com'&&!url.username&&!url.password&&!url.search&&!url.hash&&/^\/(?:gz|cz)(?:yw|sx|yy|wl|hx|sw|zz|ls|dl)\/(?:zsd|jtff)\d+/.test(url.pathname)){
      label=element('a',route.name);label.href=url.href;label.target='_blank';label.rel='noopener noreferrer';
    }
  }catch{}
  box.append(label);
  if(route.official_id)box.append(element('span',' · 官网编号 '+route.official_id,'small'));
  if(route.path?.length)box.append(element('p','官方路径：'+route.path.concat(route.name).join(' › '),'small'));
  return box;
}
function renderEvidence(box,job,showAdjustments=true,group='',showProgress=true){
  if(job.references?.length){const panel=details('参考资料及用途',undefined,group);for(const reference of job.analysis?.references||job.references){const usage=(job.analysis?.reference_usage||[]).find(x=>x.id===reference.id);panel.append(element('p',reference.name+' · '+(PURPOSES[reference.purpose]||'教学参考')+'\n'+(usage?.usage||'课程分析将按所选用途使用这份资料。')+(reference.partial?'\n模型使用部分摘录。':''),'small scope'))}box.append(panel)}
  if(job.precision_progress){
    const value=job.precision_progress;if(showProgress)box.append(element('p','候选 '+value.candidates+'道 · 已核对 '+value.reviewed+'道 · 初步适配 '+value.eligible+'道','small'));
    if(value.diagnostics)box.append(details('查看候选筛选情况',retrievalDiagnosticText(value.diagnostics),group));
    const goals=Object.fromEntries((job.blueprint?.objectives||[]).map(x=>[x.id,x.title]));const missing=Object.entries(value.deficits||{}).filter(([,count])=>count>0);
    if(missing.length){const panel=details((job.existing_generation?'原方案未满足的考点':'查看待补齐的考点')+'（'+missing.length+'项）',undefined,group);for(const [id,count] of missing){const row=element('p',undefined,'coverage-gap');row.append(element('span',goals[id]||'目标'),element('strong','还缺'+count+'题'));panel.append(row)}box.append(panel)}
  }
  if(job.retrieval_report){const panel=details('检索入口与补搜说明',undefined,group),report=job.retrieval_report;
    if(report.mapping_mode==='official_nodes_only')panel.append(element('p','课程内容保持不变，仅进入映射到的官方分类节点，不生成关键词补搜。','small'));
    const seenReasons=new Set();for(const route of report.routes||[]){const row=element('div',undefined,'small');row.append(element('span',route.kind+'：'),officialNodeEvidence(route));panel.append(row);if(route.mapping_reason&&!seenReasons.has(route.mapping_reason)){panel.append(element('p',route.mapping_reason,'small'));seenReasons.add(route.mapping_reason)}}
    for(const gap of report.mapping_gaps||[])panel.append(element('p','尚未映射：'+gap.title+'。'+gap.reason,'scope-warning'));
    for(const warning of [...(report.warnings||[]),...(report.catalog_warnings||[])])panel.append(element('p',warning,'small'));
    if(report.official_guidance?.length){const sources=details('官方使用依据');for(const source of report.official_guidance){const line=element('p',undefined,'small'),link=element('a',source.title);link.href=source.url;link.target='_blank';link.rel='noopener noreferrer';line.append(link);sources.append(line)}panel.append(sources)}box.append(panel)}
  if(showAdjustments&&job.precision_report?.existing_generation){const result=job.precision_report.existing_generation;const panel=details('本次题数、考点调整与排除说明',result.notice,group);for(const change of result.coverage_changes||[])panel.append(element('p',change.title+'：原定'+change.requested+'题，实际'+change.actual+'题','small'));for(const [id,reason] of Object.entries(result.excluded_questions||{}))panel.append(element('p','已排除平台题号 '+id+'：'+reason,'small scope'));box.append(panel)}
  if(job.precision_report){const panel=details('逐题选用理由与整卷检查',job.precision_report.paper_audit.feedback,group);for(const fit of job.precision_report.question_checks){const row=element('div',undefined,'goal');row.append(element('h4',fit.type+' · 平台题号 '+fit.id),element('p',fit.reason+'\n官方解析依据：'+fit.answer_evidence+'\n预计作答：'+fit.estimated_minutes+'分钟','small scope'));panel.append(row)}box.append(panel)}
}
function renderSearchChoice(box,job){
  const choice=job.search_choice;if(!choice)return;
  const offer=job.existing_offer;
  const panel=element('div',undefined,'search-choice');
  const recent=choice.last_round_result;if(recent)panel.append(element('p','上一轮新增候选 '+recent.new_candidates+' 题，新增适配 '+recent.new_eligible+' 题。'+(choice.can_continue?'继续将读取尚未完成的分页。':'当前没有可继续读取的分页。'),'search-round-result'));
  if(job.status==='needs_search_decision')panel.append(element('h4','是否继续找题？'),element('p','可以用现有合适题目生成试卷，或保留进度继续找题。','small'));
  const generateButton=element('button','用现有题目生成','primary');generateButton.type='button';generateButton.disabled=!offer?.can_generate;
  if(offer?.can_generate)panel.append(element('p',offer.notice+'点击后不再检索；整卷复核若发现不合适题目，会剔除后使用剩余题目到学科网组卷，实际题数及配比变化会在结果中说明。','small scope'));
  else panel.append(element('p','目前没有可用于生成的合适题目，可继续找题或调整要求。','small'));
  const continueButton=element('button',job.status==='task_paused'?'继续任务':'继续找题','secondary');continueButton.type='button';
  const pauseButton=element('button','暂不继续','secondary');pauseButton.type='button';pauseButton.hidden=['search_paused','task_paused'].includes(job.status);
  const status=element('p','','note');status.setAttribute('role','status');
  async function choose(action){
    if(panel.getAttribute('aria-busy')==='true')return;const unlock=lockForm(panel);let accepted=false;localNote(status,'正在保存选择…');
    try{if(job.status==='task_paused'&&action==='continue')await api('/api/course/resume',{id:job.id});else await api('/api/course/search-decision',{id:job.id,action,revision:choice.revision,generation_revision:offer?.revision});accepted=true;localNote(status,'选择已保存，正在更新进度…');await jobs(true)}
    catch(error){jobError(status,job,error)}
    finally{if(!accepted)unlock()}
  }
  generateButton.onclick=()=>choose('generate');
  continueButton.onclick=()=>choose('continue');pauseButton.onclick=()=>choose('pause');
  continueButton.disabled=job.status!=='task_paused'&&!choice.can_continue;
  panel.append(generateButton,continueButton,pauseButton);
  if(!choice.can_continue&&job.status!=='task_paused')panel.append(element('p',choice.continue_block_reason||'当前没有可继续读取的入口，进度已保留。','small'));
  panel.append(button('调整范围和试卷要求',async()=>{await api('/api/course/edit-settings',{id:job.id});await jobs(true)}),status);
  box.append(panel);
}
function renderRecovery(box,job){
  if(['needs_search_decision','search_paused'].includes(job.status)||(job.status==='task_paused'&&job.search_choice)){renderSearchChoice(box,job);return}
  if(['running','queued','completed','needs_settings','needs_blueprint'].includes(job.status))return;
  if(job.status==='needs_model')box.append(button('打开模型设置',async()=>openModelSettings()));
  if(job.status==='needs_login'&&bankBrowserMode!=='assistant')box.append(button('打开题库登录',async()=>{openBankSettings();if(!$('login').hidden)$('login').click()}));
  if(job.status==='needs_browser_connection')box.append(button('连接正常Chrome',openBrowserSettings));
  if(job.status==='needs_manual_verification'&&(bankBrowserMode!=='assistant'||loginWindowState!=='ready'))box.append(button(bankBrowserMode==='assistant'?'连接组卷助手':'验证后重新连接Chrome',openBrowserSettings));
  if(job.status==='needs_bili_login')box.append(button('登录B站',async()=>openBiliLogin()));
  if(job.status==='needs_manual_verification'&&job.auto_verification_resume){
    box.append(element('p',loginWindowState==='ready'?'正在检测官网页面。验证通过后会自动继续，请保持Chrome和本地服务打开。':'正在等待组卷助手连接恢复。连接后会继续检测验证状态，已有进度已保留。','small'));
    box.append(button('停止并保留进度',async()=>{await api('/api/course/stop',{id:job.id});await jobs(true)}));
    return;
  }
  const retry=retryLabel(job);
  if(job.status==='execution_budget_reached'){
    box.append(button('调整范围和试卷要求',async()=>{await api('/api/course/edit-settings',{id:job.id});await jobs(true)}));
    return;
  }
  const resume=button(retry,async()=>{await api('/api/course/resume',{id:job.id});await jobs(true)},true);
  if(job.status==='needs_manual_verification'){resume.dataset.verificationResume='';resume.disabled=isNormalChrome()&&loginWindowState!=='ready'}
  box.append(resume);
  if(job.workflow_version&&job.course_analysis)box.append(button('调整范围和试卷要求',async()=>{await api('/api/course/edit-settings',{id:job.id});await jobs(true)}));
}
function downloadLink(job,key,cls){
  const link=element('a',undefined,cls);link.append(icon('download'),document.createTextNode(fileNames[key]||key));link.href=job.downloads[key];return link;
}
function processingDuration(seconds){
  if(seconds<1)return '不足1秒';
  const total=Math.floor(seconds),hours=Math.floor(total/3600),minutes=Math.floor(total%3600/60),rest=total%60;
  return (hours?hours+'小时':'')+(minutes?minutes+'分':'')+(rest?rest+'秒':'');
}
function renderProcessingTime(box,job){
  const recorded=Number.isFinite(job.processing_seconds)&&job.processing_seconds>=0;
  const row=element('p',undefined,'result-processing-time');
  row.append(element('span',recorded&&job.processing_time_complete!==true?'已记录处理耗时':'本次处理耗时'),
    element('strong',recorded?processingDuration(job.processing_seconds):'未记录'));
  row.append(element('span',recorded?(job.processing_time_complete===true?'不含排队、暂停和等待确认':'此前处理未计时，仅统计启用计时后的处理时间'):'此任务完成时尚未启用计时','processing-time-note'));
  box.append(row);
}
function renderCompleted(box,job){
  box.classList.add('job-completed');
  const result=job.precision_report?.existing_generation;
  const count=job.generated_count??result?.count??job.request.count;
  const changes=result?.coverage_changes||[];
  const uncovered=changes.filter(x=>x.requested>0&&x.actual===0).length;
  const excluded=Object.entries(result?.excluded_questions||{});
  renderJobStatus(box,job);
  renderProcessingTime(box,job);

  const metrics=element('dl',undefined,'result-metrics');
  for(const [title,value,unit] of [['实际题量',String(count),'题'],['题目难度',job.request.difficulty,''],['作答时长',job.request.time_limit===false?'不限时长':String(job.request.minutes),job.request.time_limit===false?'':'分钟']]){
    const item=element('div');const valueNode=element('dd',value);
    if(unit)valueNode.append(element('span',unit));
    if(title==='实际题量'&&count!==job.request.count)valueNode.append(element('span','原定'+job.request.count+'题','metric-note'));
    item.append(element('dt',title),valueNode);metrics.append(item);
  }
  box.append(metrics);
  const files=element('div',undefined,'result-files');
  const primary=element('div',undefined,'result-primary-downloads');
  for(const key of ['student','teacher']){
    if(!job.downloads?.[key])continue;
    const card=element('div',undefined,'paper-choice');
    card.append(element('h4',key==='student'?'学生卷':'教师版'),element('p',key==='student'?'不含答案，发给学生':'含官方答案与解析','small'));
    const actions=element('div',undefined,'paper-choice-actions');
    actions.append(button(key==='student'?'预览学生卷':'预览教师版',async()=>openPaperPreview(job,key),true));
    const link=downloadLink(job,key,'paper-download');link.setAttribute('aria-label',fileNames[key]);link.replaceChildren(icon('download'),document.createTextNode('下载 Word'));
    actions.append(link);card.append(actions);primary.append(card);
  }
  files.append(primary);
  if(job.downloads?.bundle)files.append(downloadLink(job,'bundle','result-bundle'));
  box.append(files);

  const adjustment=element('div',undefined,'result-adjustment');
  if(count!==job.request.count||changes.length||excluded.length){
    adjustment.append(element('p','本次出卷有调整','result-adjustment-title'));
    const summary=[];
    if(count!==job.request.count)summary.push('原定'+job.request.count+'题，实际生成'+count+'题');
    else if(changes.length)summary.push('题量保持'+count+'题，考点配比已调整');
    if(uncovered)summary.push(uncovered+'个考点本次未覆盖');
    if(excluded.length)summary.push('复核剔除'+excluded.length+'道题');
    adjustment.append(element('p',summary.join('；')+'。','small'));
    const panel=details(changes.length?'查看考点调整（'+changes.length+'项）':'查看出卷调整说明');
    panel.classList.add('result-adjustment-details');
    if(changes.length){
      const table=element('table',undefined,'result-coverage');
      const caption=element('caption','原计划与本次试卷的考点题量');const head=element('thead');const row=element('tr');
      for(const title of ['考点','原定','本次']){const cell=element('th',title);cell.scope='col';row.append(cell)}head.append(row);
      const body=element('tbody');
      for(const change of changes){const row=element('tr');const title=element('th',change.title);title.scope='row';row.append(title,element('td',change.requested+'题'),element('td',change.actual+'题'));body.append(row)}
      table.append(caption,head,body);panel.append(table);
    }else if(result?.notice)panel.append(element('p',result.notice,'small scope'));
    if(excluded.length){
      const reasons=details('查看剔除题目及原因（'+excluded.length+'道）');
      reasons.classList.add('accordion-list');
      for(const [id,reason] of excluded)reasons.append(details('平台题号 '+id,reason,'job-'+job.id+'-exclusions'));
      panel.append(reasons);
    }
    adjustment.append(panel);box.append(adjustment);
  }
  if(Number.isFinite(job.estimated_minutes))box.append(element('p','预计作答 '+job.estimated_minutes+' 分钟，仅供参考。','result-estimate small'));

  const supporting=element('div',undefined,'result-supporting');
  const supportingGroup='job-'+job.id+'-supporting',evidenceGroup='job-'+job.id+'-evidence',recordGroup='job-'+job.id+'-record';
  const evidence=details('课程与选题依据',undefined,supportingGroup);
  renderCompletedEvidence(evidence,job,evidenceGroup);supporting.append(evidence);
  const record=details('来源文件与处理记录',undefined,supportingGroup);
  const extraFiles=element('div',undefined,'result-extra-files');
  for(const key of Object.keys(job.downloads||{}).filter(x=>!['student','teacher','bundle'].includes(x)))extraFiles.append(supportingFile(job,key));
  if(extraFiles.childElementCount)record.append(extraFiles);
  if(job.reused_steps?.length){const steps=details('已复用的处理步骤（'+job.reused_steps.length+'项）',undefined,recordGroup);const list=element('ul');for(const step of job.reused_steps)list.append(element('li',step));steps.append(list);record.append(steps)}
  record.append(element('p','任务编号：'+job.id,'small'),details('完整状态说明',job.message,recordGroup));supporting.append(record);box.supporting=supporting;
}
function renderJob(job){
  const box=element('article',undefined,'job');box.dataset.job=job.id;
  if(job.status==='completed'&&job.export_source==='xkw_official'){renderCompleted(box,job);return box}
  const original=job.course_analysis||job.analysis;
  const legacyLocal=job.status==='completed'&&job.export_source!=='xkw_official';
  const count=job.generated_count??job.existing_generation?.count??job.request.count;
  const countLabel=count+'题'+(count!==job.request.count?'（原定'+job.request.count+'题）':'');
  if(job.exam_configured||!job.workflow_version)box.append(element('p',countLabel+' · '+job.request.difficulty+' · '+(job.request.time_limit===false?'不限制时长':job.request.minutes+'分钟内'),'small'));
  renderJobStatus(box,job);
  if(job.generation_notice&&job.status!=='completed')box.append(details('查看本次出卷调整',job.generation_notice));
  renderRecovery(box,job);
  const supporting=element('div',undefined,'result-supporting');
  const record=details('课程分析与处理记录',undefined,'job-'+job.id+'-supporting');
  if(job.reused_steps?.length){const reused=details('已保留的处理进度（'+job.reused_steps.length+'项）');const list=element('ul');for(const step of job.reused_steps)list.append(element('li',step));reused.append(list);record.append(reused)}
  if(job.status==='needs_settings')renderSetup(box,job);
  else{
    if(original)record.append(details('查看课程分析',original.summary+'\n'+original.topics.join('、')));
    if(job.request.requirements)record.append(details('查看本次选题要求',job.request.requirements));
    renderBlueprint(job.status==='needs_blueprint'?box:record,job);
  }
  renderEvidence(record,job,true,'job-'+job.id+'-record',false);
  record.append(element('p','任务编号：'+job.id,'small'));supporting.append(record);box.supporting=supporting;
  if(job.status==='completed'){
    if(legacyLocal){box.append(element('p','这是旧版生成的本地文档，可复用已选题目改为官网导出。','small'));box.append(button('改为官网导出',async()=>{await api('/api/course/resume',{id:job.id});await jobs(true)},true))}
    if(Number.isFinite(job.estimated_minutes))box.append(element('p','预计作答 '+job.estimated_minutes+' 分钟，请结合学生水平核对。','small'));
    const links=element('div',undefined,'downloads');for(const key of Object.keys(job.downloads||{}))links.append(supportingFile(job,key));box.append(links);
  }
  return box;
}
function historyGroup(job){
  if(['running','queued','created','configured','search_authorized','generation_authorized'].includes(job.status))return 'active';
  if(['search_paused','task_paused','interrupted'].includes(job.status))return 'paused';
  if(job.status==='completed'&&job.export_source==='xkw_official')return 'completed';
  return 'attention';
}
function historyAction(job,current){
  if(current)return '回到任务';
  if(job.status==='completed')return job.export_source==='xkw_official'?'查看试卷':'查看结果';
  if(['needs_settings','needs_blueprint'].includes(job.status))return '继续设置';
  return ['active','paused'].includes(historyGroup(job))?'查看进度':'查看并处理';
}
function historyMetadata(job){
  const row=element('div',undefined,'history-meta'),request=job.request||{};
  const count=job.generated_count??job.precision_report?.selected_ids?.length??request.count;
  const amount=job.status==='completed'&&Number.isFinite(count)?count+'题'+(count!==request.count?'（原定'+request.count+'题）':''):
    job.workflow_version&&!job.exam_configured?'待设置题量':Number.isFinite(request.count)?'计划'+request.count+'题':'';
  if(amount)row.append(element('span',[amount,request.difficulty].filter(Boolean).join(' · ')));
  const updated=job.updated_at?new Date(job.updated_at):null;
  if(updated&&Number.isFinite(updated.getTime())){const time=element('time','更新于 '+new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(updated));time.dateTime=job.updated_at;row.append(time)}
  if(Number.isFinite(job.processing_seconds)&&job.processing_seconds>0)row.append(element('span',(job.processing_time_complete===true?'处理耗时 ':'已记录耗时 ')+processingDuration(job.processing_seconds)));
  row.append(element('span','#'+job.id,'history-id'));return row;
}
function renderHistory(){
  const query=$('history-query').value.trim().toLocaleLowerCase(),filter=$('history-filter').value;
  const matches=lastJobs.filter(job=>(filter==='all'||historyGroup(job)===filter)&&
    (!query||[job.course_analysis?.title||job.analysis?.title||'视频课程',job.id].join(' ').toLocaleLowerCase().includes(query)));
  const visible=matches,history=$('history'),rows=[];
  for(const item of visible){
    let record=historyNodes.get(item.id);
    if(!record){const row=element('div',undefined,'history-row'),info=element('div',undefined,'history-info');
      row.dataset.job=item.id;row.setAttribute('role','listitem');
      const control=button('查看任务',async()=>selectJob(item.id,true));control.classList.add('history-action');row.append(info,control);
      record={row,info,action:control};historyNodes.set(item.id,record)}
    const current=workspaceView==='job'&&item.id===activeJob,title=item.course_analysis?.title||item.analysis?.title||'视频课程';
    const signature=JSON.stringify([title,item.status,item.export_source,item.generated_count,item.precision_report?.selected_ids?.length,item.request,item.updated_at,item.processing_seconds,item.processing_time_complete,item.stop_requested,item.auto_verification_resume,item.verification_phase,item.workflow_version,item.exam_configured,current,bankBrowserMode]);
    if(signature!==record.signature){
      const heading=element('div',undefined,'history-title-line'),name=element('p',title,'history-title');name.title=title;
      name.id='history-title-'+item.id;const badge=statusBadge(item);
      if(current)badge.firstElementChild.textContent='当前 · '+badge.firstElementChild.textContent;
      heading.append(name,badge);
      record.info.replaceChildren(heading,historyMetadata(item));record.row.dataset.current=String(current);
      setActionText(record.action,historyAction(item,current));record.action.setAttribute('aria-describedby',name.id);record.signature=signature;
      if(current)record.action.setAttribute('aria-current','true');else record.action.removeAttribute('aria-current');
    }
    rows.push(record.row);
  }
  if(rows.length!==history.childElementCount||rows.some((row,index)=>history.children[index]!==row)){
    const focused=history.contains(document.activeElement)?document.activeElement:null;
    history.replaceChildren(...rows);if(focused)(focused.isConnected?focused:$('history-query')).focus({preventScroll:true});
  }
  const count=lastJobs.length+'个',result=query||filter!=='all'?'找到 '+matches.length+' 个任务 · 全部 '+lastJobs.length+' 个':'全部 '+lastJobs.length+' 个任务 · 按最近更新排列';
  if($('history-count').textContent!==count)$('history-count').textContent=count;
  if($('history-results').textContent!==result)$('history-results').textContent=result;
  $('history-empty').hidden=matches.length>0;
}
$('history-query').addEventListener('input',()=>{renderHistory();$('history-scroll').scrollTop=0});
$('history-filter').addEventListener('change',()=>{renderHistory();$('history-scroll').scrollTop=0});
$('history-reset').onclick=()=>{$('history-query').value='';$('history-filter').value='all';renderHistory();$('history-scroll').scrollTop=0;$('history-query').focus()};
function renderJobs(values){
  lastJobs=values;
  if(!values.some(x=>x.id===activeJob)){activeJob=values[0]?.id||'';save('awe-active-job',activeJob)}
    const job=values.find(x=>x.id===activeJob);currentJob=job||null;updatePrerequisites();note('jobs-note','');
    if(!viewInitialized){if(!['job','materials'].includes(workspaceView))setWorkspaceView(!job||Boolean($('url').value||references.length)?'materials':'job',false);viewInitialized=true}
    if(!job)setWorkspaceView('materials',false);
    if(job){
      const signature=JSON.stringify([job,bankBrowserMode]);let record=jobNodes.get(job.id);
      const keepSetup=record&&job.status==='needs_settings'&&record.settingsRevision===job.settings_revision&&record.node.querySelector('[data-setup-form]');
      const keepPlan=record&&job.status==='needs_blueprint'&&record.blueprintKey===job.blueprint_key&&record.node.querySelector('[data-blueprint-form]');
      if(!record||(!keepSetup&&!keepPlan&&record.signature!==signature))record={node:renderJob(job),signature,settingsRevision:job.settings_revision,blueprintKey:job.blueprint_key};
      jobNodes.set(job.id,record);if($('jobs').firstChild!==record.node)$('jobs').replaceChildren(record.node);
      if(record.node.supporting&&$('job-details').firstChild!==record.node.supporting)$('job-details').replaceChildren(record.node.supporting);
    }else{$('jobs').replaceChildren();$('job-details').replaceChildren()}
    updateWorkspace(job,Number($('jobs').querySelector('[data-setup-form]')?.dataset.stage)||undefined);
}
function jobs(refresh=false){
  if(refresh){jobsVersion++;jobRefreshQueued=true}
  if(jobRequest)return jobRequest;
  polling=true;
  jobRequest=(async()=>{
    do{
      jobRefreshQueued=false;const version=jobsVersion;
      try{
        const values=await api('/api/course/jobs');
        // A mutation completed after this request began. Never apply its older snapshot.
        if(version!==jobsVersion){jobRefreshQueued=true;continue}
        renderJobs(values);
      }catch(error){note('jobs-note',error.message,true)}
    }while(jobRefreshQueued);
  })().finally(()=>{jobRequest=null;polling=false});
  return jobRequest;
}

settings().catch(error=>{settingsLoadFailed=true;modelLoading=false;note('model-note',error.message,true);updatePrerequisites();updateStart()});const initialLogin=loginState();biliState();jobs();setInterval(jobs,4000);
const setupLocation=new URL(location.href);
if(setupLocation.searchParams.get('setup')==='chrome'){
  setupLocation.searchParams.delete('setup');
  window.history.replaceState(window.history.state,'',setupLocation.pathname+setupLocation.search+setupLocation.hash);
  initialLogin.then(()=>{if(!(isNormalChrome()&&loginWindowState==='ready')&&!document.querySelector('dialog[open]'))openBrowserSettings()});
}
