/* Completed-paper evidence, organized by reading purpose rather than raw records. */
function renderScopeEvidence(parent,job,topic){
  const evidence=(job.scope_evidence||[]).find(item=>item.topic===topic);
  const panel=details('查看相关原文与讲解位置');panel.classList.add('scope-evidence');
  panel.append(element('p',evidence?.notice||'此任务未提供可定位的原文片段，请对照课程核对范围。','small'));
  for(const match of evidence?.matches||[]){
    panel.append(element('p',(match.channel==='frame_ocr'?'画面文字 · ':'讲解文字 · ')+match.location,'evidence-label'),element('blockquote',match.quote,'scope'));
    if(Number.isFinite(match.second)){
      try{const url=new URL(job.request.url);if(isBiliMaterialUrl(url.href)){url.searchParams.set('t',String(Math.floor(match.second)));const link=element('a','回看课程对应位置');link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';panel.append(link)}}catch{}
    }
  }
  parent.append(panel);
}
function evidenceSection(parent,title,description,group,cls='evidence-section'){
  const panel=details('',undefined,group);panel.classList.add(cls);
  const heading=element('span',title,'evidence-title');
  panel.firstChild.append(heading,element('span',description,'evidence-description'));
  const body=element('div',undefined,'evidence-body');panel.append(body);parent.append(panel);return {panel,body};
}
function evidenceText(parent,title,text){
  if(!text)return;
  const block=element('div',undefined,'evidence-field');block.append(element('p',title,'evidence-label'),element('p',text,'scope'));parent.append(block);
}
function evidenceSupportText(support){
  return '讲解依据 '+support.transcript_quotes+'条 · 画面文字依据 '+support.frame_ocr_quotes+'条（仅OCR，不代表理解图形）';
}
function renderMaterialReview(parent,job){
  const analysis=job.course_analysis||job.analysis,review=job.material_review||analysis?.material_review;
  if(!review)return;
  const panel=details('画面与讲解处理');panel.classList.add('material-review');
  panel.append(element('p','抽取'+review.frame_count+'张画面，识别出文字的有'+review.frames_with_text+'张；合并'+review.merged_frame_count+'张重复文字，保留'+review.unique_frame_texts+'组不同画面文字。','small scope'),
    element('p','本次使用'+review.selected_frame_texts+'组画面文字，其中'+review.aligned_frame_texts+'组已关联附近讲解。使用本地OCR，没有增加视觉模型调用。','small scope'));
  for(const warning of review.warnings||[])panel.append(element('p',warning,'small scope'));
  for(const note of analysis?.visual_uncertainties||[])panel.append(element('p','未确认：'+note,'small scope'));
  parent.append(panel);
}
function renderCompletedEvidence(parent,job,group){
  parent.classList.add('completed-evidence');
  const original=job.course_analysis||job.analysis,plan=job.blueprint,report=job.precision_report;
  const progress=job.precision_progress,adjustment=report?.existing_generation;
  if(progress){
    const overview=element('div',undefined,'evidence-overview');overview.append(element('p','选题过程','evidence-label'));
    const metrics=element('dl',undefined,'evidence-metrics');
    for(const [title,count] of [['候选原题',progress.candidates],['已核对',progress.reviewed],['初步适配',progress.eligible],['最终入卷',job.generated_count??report?.selected_ids?.length??job.request.count]]){
      if(!Number.isFinite(count))continue;
      const item=element('div'),value=element('dd');value.append(element('strong',String(count)),element('span','题'));item.append(element('dt',title),value);metrics.append(item);
    }
    overview.append(metrics,element('p','初步适配是筛选阶段的结果，最终题量以试卷为准。','evidence-footnote'));parent.append(overview);
  }
  if(original||job.request.requirements||job.references?.length){
    const {body}=evidenceSection(parent,'课程范围与要求','课程概述、已教知识点和本次选题要求',group);
    if(original){
      evidenceText(body,'课程概述',original.summary);
      renderMaterialReview(body,job);
      if(original.topics?.length){
        const block=element('div',undefined,'evidence-field'),list=element('ul',undefined,'evidence-tags');
        for(const topic of original.topics)list.append(element('li',topic));
        block.append(element('p','已教知识点','evidence-label'),list);body.append(block);
      }
    }
    evidenceText(body,'本次选题要求',job.request.requirements);
    for(const reference of job.analysis?.references||job.references||[]){
      const usage=(job.analysis?.reference_usage||[]).find(x=>x.id===reference.id);
      evidenceText(body,'参考资料 · '+reference.name,(PURPOSES[reference.purpose]||'教学参考')+'\n'+
        (usage?.usage||'按所选用途辅助课程分析。')+(reference.partial?'\n模型使用部分摘录。':''));
    }
  }
  if(plan){
    const goals=plan.objectives||[];
    const {body}=evidenceSection(parent,'组卷方案',goals.length+'个考点 · 原始配额与视频依据',group);
    if(adjustment)body.append(element('p','下列为原组卷方案，实际题量和考点变化见“本次出卷有调整”。','evidence-footnote'));
    for(const note of plan.material_uncertainties||[])evidenceText(body,'材料中尚未确认',note);
    for(const goal of goals){
      const item=evidenceSection(body,goal.title,'原定'+goal.target_count+'题 · '+(goal.question_types?.join('、')||'题型不限'),group+'-goals','evidence-item');
      evidenceText(item.body,'知识点',goal.concepts?.join('、'));
      evidenceText(item.body,'已教方法',goal.methods?.map(x=>x.name).join('；'));
      evidenceText(item.body,'选题侧重',goal.focus);
      if(goal.evidence_support)evidenceText(item.body,'教学依据来源',evidenceSupportText(goal.evidence_support));
      const sources=[...(goal.evidence||[]).map(x=>({...x,method:''})),...(goal.methods||[]).flatMap(method=>(method.evidence||[]).map(x=>({...x,method:method.name})))];
      if(sources.length){
        const quotes=details('查看视频依据');quotes.classList.add('evidence-quotes');
        for(const source of sources){const quote=element('blockquote',undefined,'evidence-quote');quote.append(element('p',[source.method,source.location].filter(Boolean).join(' · '),'evidence-label'),element('p',source.quote,'scope'));quotes.append(quote)}
        item.body.append(quotes);
      }
    }
    evidenceText(body,'不考知识',plan.excluded_topics?.join('、'));
    evidenceText(body,'不使用的方法',plan.excluded_methods?.join('、'));
  }
  const retrieval=job.retrieval_report,missing=Object.entries(progress?.deficits||{}).filter(([,count])=>count>0);
  if(retrieval||missing.length){
    const routes=retrieval?.routes||[],warnings=retrieval?.warnings||[];
    const {body}=evidenceSection(parent,'检索记录',routes.length+'条检索入口'+(missing.length?' · 含原方案找题缺口':''),group);
    evidenceText(body,'候选筛选情况',retrievalDiagnosticText(report?.diagnostics||progress?.diagnostics));
    if(missing.length){
      const historical=element('div',undefined,'evidence-history');
      historical.append(element('p','停止找题时的原方案缺口','evidence-label'),element('p','这是找题阶段的记录；本次实际入卷情况以出卷调整为准。','evidence-footnote'));
      const goals=Object.fromEntries((plan?.objectives||[]).map(x=>[x.id,x.title]));
      for(const [id,count] of missing){const row=element('p',undefined,'coverage-gap');row.append(element('span',goals[id]||id),element('strong','当时还缺'+count+'题'));historical.append(row)}body.append(historical);
    }
    if(routes.length){
      const groups=new Map();
      for(const route of routes){const key=route.objective_id||'other';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(route)}
      for(const [id,items] of groups){
        const title=plan?.objectives?.find(x=>x.id===id)?.title||'检索入口';
        const item=evidenceSection(body,title,items.length+'条入口',group+'-routes','evidence-item');
        evidenceText(item.body,'官方目录对应关系',items.find(route=>route.mapping_reason)?.mapping_reason);
        const list=element('ul',undefined,'evidence-routes');for(const route of items){const row=element('li');row.append(element('span',route.kind,'evidence-route-kind'),officialNodeEvidence(route));list.append(row)}item.body.append(list);
      }
    }
    for(const warning of warnings)evidenceText(body,'检索说明',warning);
    if(retrieval?.official_guidance?.length){const links=details('官方使用依据');for(const source of retrieval.official_guidance){const line=element('p',undefined,'small'),link=element('a',source.title);link.href=source.url;link.target='_blank';link.rel='noopener noreferrer';line.append(link);links.append(line)}body.append(links)}
  }
  if(report){
    const fits=report.question_checks||[],audit=report.paper_audit||{};
    const {body}=evidenceSection(parent,'核验结果',fits.length+'道入选题 · '+(audit.approved===true?'整卷复核通过':'查看整卷复核结论'),group);
    const verdict=element('p',audit.approved===true?'✓ 整卷复核通过':'整卷复核结论','evidence-verdict');body.append(verdict);
    if(audit.feedback){const note=details('查看整卷检查说明',audit.feedback);note.classList.add('evidence-audit-note');body.append(note)}
    fits.forEach(fit=>{
      const item=evidenceSection(body,fit.type+' · '+fit.id,'预计作答'+fit.estimated_minutes+'分钟 · 查看选用理由',group+'-questions','evidence-item');
      evidenceText(item.body,'选用理由',fit.reason);
      evidenceText(item.body,'官方解析依据',fit.answer_evidence);
      if(fit.official_solution_path?.length)evidenceText(item.body,'采用的完整官方解法',fit.official_solution_path.map((step,index)=>(index+1)+'. '+step.step).join('\n'));
      if(fit.taught_solution_path?.length)evidenceText(item.body,'课堂方法适配论证（程序分析）',fit.taught_solution_path.map((step,index)=>(index+1)+'. '+step.step).join('\n')+'\n核对官方答案：'+fit.solved_answer);
      const goal=plan?.objectives?.find(x=>x.id===fit.objective_id);evidenceText(item.body,'主要考点',goal?.title);
    });
  }
}
