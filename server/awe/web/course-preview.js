/* Local, read-only document previews. All file content is rendered as text. */
const PREVIEW_FILES=new Set(['receipt','sources_json','sources','scope','verification','precision','references']);
const PREVIEW_LABELS={title:'课程名称',subject:'学科',stage:'学段',topics:'已教知识点',keywords:'检索词',
  excluded_topics:'排除知识点',excluded_methods:'不使用的方法',summary:'课程概述',prefix:'题库学科标识',
  user_requirements:'补充要求',blueprint:'组卷目标',precision_report:'教学匹配与整卷检查',
  policy:'选题原则',objectives:'考点目标',id:'编号',kind:'类别',target_count:'目标题量',concepts:'知识概念',
  evidence:'视频依据',methods:'已教方法',name:'名称',source_id:'来源编号',quote:'原文依据',location:'视频位置',
  search_terms:'检索词',question_types:'题型要求',focus:'选题侧重',accepted_adjustments:'已确认的出卷调整',
  requested_count:'原定题量',actual_count:'实际题量',count:'题量',coverage_changes:'考点题量变化',
  requested:'原定题量',actual:'实际题量',notice:'说明',selected_ids:'入选题号',estimated_minutes:'预计作答时间（分钟）',
  question_checks:'逐题核验',type:'题型',eligible:'是否适配',objective_id:'主要考点编号',method_ids:'所用方法编号',
  unlearned_methods:'未教方法',out_of_scope_topics:'超范围知识',reason:'选用理由',answer_evidence:'官方解析依据',
  answer_evidence_ids:'解析片段编号',duplicate_key:'思维情境标记',paper_audit:'整卷复核',approved:'是否通过',
  feedback:'检查结论',duplicate_ids:'重复题号',out_of_scope_ids:'超范围题号',incomplete_ids:'不完整题号',
  retrieval:'检索说明',directory_count:'官网目录数量',warnings:'读取与降级提示',routes:'检索入口',
  existing_generation:'使用现有题目的调整',excluded_questions:'剔除题号与原因',student:'学生卷',teacher:'教师版',
  references:'参考资料',reference_usage:'资料使用说明',usage:'使用方式',purpose:'资料用途',partial:'是否仅使用摘录',
  version:'版本',precision_key:'核验版本标识',references_key:'资料版本标识',
  material_review:'画面与讲解处理',visual_uncertainties:'画面中尚未确认的内容',material_uncertainties:'材料不确定项',
  evidence_support:'教学依据来源',transcript_quotes:'讲解依据条数',frame_ocr_quotes:'画面文字依据条数',diagram_understood:'是否直接理解图形',
  visual_model_used:'是否使用视觉模型',frame_count:'抽取画面数',frames_with_text:'识别出文字的画面数',empty_frame_count:'未识别出文字的画面数',
  unique_frame_texts:'不同画面文字组数',merged_frame_count:'合并重复画面数',selected_frame_texts:'本次使用画面文字组数',aligned_frame_texts:'已关联讲解的画面文字组数',
  truncated_frame_texts:'只使用摘录的画面组数',transcript_chunks:'讲解片段总数',selected_transcript_chunks:'本次使用讲解片段数',
  raw_text_chars:'原材料字数',context_text_chars:'整理后原文字数',mode:'处理方式',channel:'证据类型'};
let previewSequence=0,previewController=null;
const previewDialog=$('file-preview');
function supportingFile(job,key){
  if(!PREVIEW_FILES.has(key))return downloadLink(job,key,key==='bundle'?'surface-link':'');
  const control=element('button',undefined,'file-preview-trigger');control.type='button';
  const title=element('span',undefined,'file-preview-trigger-title');title.append(icon('eye'),element('span',fileNames[key]||key));
  control.append(title,element('span','在线预览 →','file-preview-trigger-hint'));
  control.onclick=()=>openFilePreview(job,key);return control;
}
function previewLink(value,label=value){
  try{
    const url=new URL(value);
    if(!['https:','http:'].includes(url.protocol)||url.username||url.password)return null;
    const link=element('a',label);link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';return link;
  }catch{return null}
}
function previewScalar(parent,value){
  if(value===null||value===undefined){parent.append(element('span','未提供'));return}
  if(typeof value==='boolean'){parent.append(element('span',value?'是':'否'));return}
  if(typeof value==='string'){
    const link=previewLink(value);parent.append(link||element('span',value||'未填写'));return;
  }
  parent.append(element('span',String(value)));
}
function previewItemTitle(item,index){
  if(item&&typeof item==='object'){
    if(item['平台题号'])return '第'+(item['题号']||index+1)+'题 · '+item['平台题号'];
    if(item.title||item.name)return item.title||item.name;
    if(item.id)return (item.type?item.type+' · ':'')+'编号 '+item.id;
  }
  return '第'+(index+1)+'项';
}
function renderPreviewData(parent,value,path='root',depth=0){
  if(depth>12){parent.append(element('pre',JSON.stringify(value,null,2)));return}
  if(Array.isArray(value)){
    if(!value.length){parent.append(element('p','无','small'));return}
    if(value.every(x=>x===null||typeof x!=='object')){
      const list=element('ul',undefined,'preview-list');
      for(const item of value){const row=element('li');previewScalar(row,item);list.append(row)}parent.append(list);return;
    }
    value.forEach((item,index)=>{
      const panel=details(previewItemTitle(item,index),undefined,'preview-'+path);panel.open=index===0;
      renderPreviewData(panel,item,path+'-'+index,depth+1);parent.append(panel);
    });return;
  }
  if(value&&typeof value==='object'){
    const fields=element('dl',undefined,'preview-fields'),sections=[];
    for(const [key,item] of Object.entries(value)){
      const title=PREVIEW_LABELS[key]||key;
      if(item!==null&&typeof item==='object'){sections.push([key,title,item]);continue}
      const row=element('div'),content=element('dd');previewScalar(content,item);
      row.append(element('dt',title),content);fields.append(row);
    }
    if(fields.childElementCount)parent.append(fields);
    sections.forEach(([key,title,item],index)=>{
      const count=Array.isArray(item)?'（'+item.length+'项）':'';
      const panel=details(title+count,undefined,'preview-'+path);panel.open=depth===0&&index===0;
      renderPreviewData(panel,item,path+'-'+index,depth+1);parent.append(panel);
    });
    if(!fields.childElementCount&&!sections.length)parent.append(element('p','无','small'));
    return;
  }
  previewScalar(parent,value);
}
function previewInline(parent,text){
  const pattern=/\[([^\]]+)\]\(([^\s)]+)\)/g;let start=0;
  for(const match of text.matchAll(pattern)){
    parent.append(document.createTextNode(text.slice(start,match.index)));
    parent.append(previewLink(match[2],match[1])||document.createTextNode(match[0]));start=match.index+match[0].length;
  }
  parent.append(document.createTextNode(text.slice(start)));
}
function renderPreviewMarkdown(parent,text){
  const lines=text.split(/\r?\n/);let table=null,paragraph=[];
  const flush=()=>{if(paragraph.length){const p=element('p');previewInline(p,paragraph.join('\n'));parent.append(p);paragraph=[]}};
  for(const line of lines){
    if(/^\s*\|/.test(line)){
      flush();const cells=line.trim().replace(/^\||\|$/g,'').split('|').map(x=>x.trim());
      if(cells.every(x=>/^:?-+:?$/.test(x)))continue;
      if(!table){parent.append(element('p','表格可左右滑动查看。','preview-table-hint'));const wrapper=element('div',undefined,'preview-table-scroll');wrapper.tabIndex=0;wrapper.setAttribute('role','region');wrapper.setAttribute('aria-label','题目来源表');table=element('table');wrapper.append(table);parent.append(wrapper)}
      const first=!table.childElementCount,row=element('tr');
      for(const value of cells){const cell=element(first?'th':'td');if(first)cell.scope='col';previewInline(cell,value);row.append(cell)}table.append(row);
    }else{
      table=null;
      if(!line.trim()){flush();continue}
      const heading=line.match(/^#{1,6}\s+(.+)/);
      if(heading){flush();parent.append(element('h3',heading[1]))}else paragraph.push(line);
    }
  }
  flush();
}
async function openFilePreview(job,key){
  $('file-preview-content').classList.remove('paper-mode');$('paper-preview-switches').hidden=true;
  previewController?.abort();const controller=new AbortController();previewController=controller;
  const sequence=++previewSequence,content=$('file-preview-content');
  $('file-preview-title').textContent=fileNames[key]||key;
  const url=new URL(job.downloads[key],location.href);
  if(url.origin!==location.origin||!url.pathname.startsWith('/files/'))return;
  $('file-preview-name').textContent=decodeURIComponent(url.pathname.split('/').at(-1));
  $('file-preview-download').href=url.href;content.replaceChildren();
  localNote($('file-preview-message'),'正在读取预览…');content.setAttribute('aria-busy','true');
  if(!previewDialog.open){previewDialog.showModal();document.body.classList.add('preview-open')}
  try{
    const response=await fetch(url.href,{signal:controller.signal});
    if(!response.ok)throw new Error('文件暂时无法读取，请重试或下载原文件。');
    const text=await response.text();
    if(sequence!==previewSequence||!previewDialog.open)return;
    if(key==='sources')renderPreviewMarkdown(content,text);
    else renderPreviewData(content,JSON.parse(text));
    localNote($('file-preview-message'),'');content.removeAttribute('aria-busy');content.scrollTop=0;
  }catch(error){
    if(controller.signal.aborted||sequence!==previewSequence||!previewDialog.open)return;
    content.replaceChildren();content.removeAttribute('aria-busy');
    localNote($('file-preview-message'),error instanceof SyntaxError?'文件内容暂时无法解析，可下载原文件查看。':error.message,true);
    const retry=element('button','重新读取','secondary');retry.type='button';retry.onclick=()=>openFilePreview(job,key);content.append(retry);
  }
}
async function openPaperPreview(job,key){
  previewController?.abort();const controller=new AbortController();previewController=controller;const sequence=++previewSequence;
  const content=$('file-preview-content');content.replaceChildren();content.classList.add('paper-mode');
  $('file-preview-title').textContent=key==='student'?'学生卷预览':'教师版预览';$('file-preview-name').textContent=(job.course_analysis||job.analysis)?.title||'课程试卷';
  $('file-preview-download').href=job.downloads[key];$('paper-preview-switches').hidden=false;
  const switches=$('paper-preview-switches');switches.replaceChildren();
  for(const kind of ['student','teacher'])if(job.downloads[kind]){const control=button(kind==='student'?'查看学生卷':'查看教师版',async()=>openPaperPreview(job,kind));control.setAttribute('aria-pressed',String(key===kind));switches.append(control)}
  localNote($('file-preview-message'),'正在读取已导出的 Word…');content.setAttribute('aria-busy','true');
  if(!previewDialog.open){previewDialog.showModal();document.body.classList.add('preview-open')}
  try{
    const response=await fetch('/api/course/paper-preview/'+job.id+'/'+key,{signal:controller.signal});
    const value=await response.json();if(!response.ok)throw new Error(value.error||'试卷暂时无法预览，可重试或下载 Word。');
    if(sequence!==previewSequence||!previewDialog.open)return;
    const frame=element('iframe');frame.title=key==='student'?'学生卷正文':'教师版正文';frame.setAttribute('sandbox','');frame.srcdoc=value.html;
    content.append(frame);localNote($('file-preview-message'),[value.notice,...(value.warnings||[])].join(' '));
  }catch(error){
    if(controller.signal.aborted||sequence!==previewSequence||!previewDialog.open)return;
    localNote($('file-preview-message'),error.message,true);content.append(button('重新读取试卷',async()=>openPaperPreview(job,key)));
  }finally{if(sequence===previewSequence)content.removeAttribute('aria-busy')}
}
function releaseFilePreview(){previewSequence++;previewController?.abort();document.body.classList.remove('preview-open');$('file-preview-content').replaceChildren();$('file-preview-content').classList.remove('paper-mode');$('paper-preview-switches').hidden=true}
$('file-preview-close').onclick=()=>{releaseFilePreview();previewDialog.close()};
previewDialog.addEventListener('cancel',releaseFilePreview);
previewDialog.addEventListener('close',()=>{if(!previewDialog.open)releaseFilePreview()});
