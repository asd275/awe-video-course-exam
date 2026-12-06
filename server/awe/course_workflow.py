"""网页分步组卷：课程分析可复用，试卷设置与已完成产物分开保存。"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager

from .course_core import CourseRequest, NeedAction, acquire_lease, atomic_json, request_dict, shared_url
from .course_resume import fingerprint

PURPOSES = {'teaching':'课堂讲义／课件', 'requirements':'教学与考点要求', 'sample':'题型与风格样卷'}


def material_input(value):
    """统一输入仅做确定性链接提取，其余原文作为课程说明，不调用模型。"""
    if 'course_input' not in value:return value.get('url',''),value.get('course_notes','')
    text=value['course_input']
    if not isinstance(text,str) or not text.strip() or len(text)>6000:
        raise ValueError('请填写B站课程链接，可附课程说明，合计最多6000字')
    if value.get('url') or value.get('course_notes'):
        raise ValueError('请使用统一输入区提交课程链接与说明，不能同时提交另一组链接或说明')
    text=text.replace('\\:',':')
    links=[];spans=[]
    for match in re.finditer(r'https?://[^\s<>【】]+',text):
        try:url=shared_url(match.group())
        except (ValueError,TypeError):continue
        links.append(url);spans.append((match.start(),match.end()))
    if not links:raise ValueError('未找到有效的B站课程链接，请粘贴单集链接或分享文字')
    if len(set(links))!=1:raise ValueError('一次只能分析一个B站分集，请只保留本次要考的那一集链接')
    notes=text
    for start,end in reversed(spans):notes=notes[:start]+notes[end:]
    notes=notes.strip()
    return links[0],notes


def create_guided(manager, value, background=True):
    url,notes=material_input(value)
    if not isinstance(notes,str) or len(notes)>2000:raise ValueError('课程说明最多2000字')
    token=value.get('submission_id','')
    if not isinstance(token,str) or not re.fullmatch('[0-9a-f]{32}',token):raise ValueError('提交编号无效，请刷新后重试')
    request=CourseRequest.from_dict({
        'url':url, 'reference_ids':value.get('reference_ids',[]),
        'reference_purposes':value.get('reference_purposes',{}), 'time_limit':False,
    })
    signature=fingerprint({'request':request_dict(request),'course_notes':notes.strip()})
    index=manager.store.root.parent/'private'/'course-submissions'/f'{token}.json'
    lease=acquire_lease(index.with_suffix('.lock'))
    if lease is None:raise NeedAction('browser_busy','这次提交正在保存，请稍后重试')
    try:
        if index.exists():
            saved=json.loads(index.read_text('utf-8'))
            if saved['input']!=signature:raise ValueError('同一次提交的材料已变化，请重新提交')
            return manager.store.get(saved['id'])
        references=[]
        if request.reference_ids:
            from .course_references import reference_store
            references=(manager.reference_store or reference_store()).snapshot(request.reference_ids)
            for reference in references:
                reference['purpose']=request.reference_purposes.get(reference['id'],'teaching')
        job=manager.store.create(request)
        if references:atomic_json(manager.store.directory(job['id'])/'参考资料.json',references)
        from .course_references import descriptions
        manager.store.update(job['id'], workflow_version=1,precision_version=1,review_blueprint=True,material_context_version=1,
            exam_configured=False,course_notes=notes.strip(),references=descriptions(references),search_round_limit=1)
        atomic_json(index,{'input':signature,'id':job['id']})
    finally:lease.close()
    return manager.resume(job['id'],background)


def wait_for_settings(manager, identity):
    return manager.store.update(identity,status='needs_settings',stage='确认课程范围与试卷要求',
        message='课程分析已保存。请确认要考的知识点，再设置题型、题量和难度。',
        settings_revision=uuid.uuid4().hex,exam_configured=False,files={})


@contextmanager
def editable(manager, identity):
    with manager.lock:
        job=manager.store.get(identity)
        if job.get('workflow_version')!=1 or not job.get('analysis'):
            raise ValueError('课程尚未分析完成')
        if job['status'] in ('running','queued','completed'):
            raise NeedAction('browser_busy','请等待当前步骤结束；完成的试卷可使用“用本课重新组卷”')
        lease=acquire_lease(manager.store.directory(identity)/'run.lock')
        if lease is None:raise NeedAction('browser_busy','当前步骤正在收尾，请稍后重试')
        try:yield job
        finally:lease.close()


def reopen_settings(manager, identity):
    with editable(manager,identity) as job:
        if job['status']=='needs_settings':return job
        manager.store.update(identity,settings_return={key:job.get(key) for key in
            ('status','stage','message','exam_configured','settings_revision','files','stop_requested')})
        return wait_for_settings(manager,identity)


def cancel_settings(manager,identity,revision):
    with editable(manager,identity) as job:
        if job['status']!='needs_settings' or revision!=job.get('settings_revision'):
            raise ValueError('设置页面已更新，请刷新后再取消修改')
        previous=job.get('settings_return')
        if not previous:raise ValueError('这是首次设置，请确认范围与要求后继续')
        return manager.store.update(identity,**previous,settings_return=None)


def configure(manager, identity, value, revision, background=True,review_plan=True,execution=None):
    if not isinstance(review_plan,bool):raise ValueError('详细方案选项须为布尔值')
    from .course_execution import execution_policy
    policy=execution_policy(execution)
    with editable(manager,identity) as job:
        if job['status']!='needs_settings' or not revision or revision!=job.get('settings_revision'):
            raise NeedAction('needs_settings','设置已在其他页面更新，请刷新后再保存')
        allowed={'difficulty','count','minutes','time_limit','requirements','question_types','scope_topics','student_level'}
        if not isinstance(value,dict) or set(value)-allowed:raise ValueError('只能修改课程范围与试卷要求')
        selected=value.get('scope_topics')
        topics=(job.get('course_analysis') or job['analysis'])['topics']
        if not isinstance(selected,list) or not selected or any(not isinstance(x,str) or x not in topics for x in selected):
            raise ValueError('请从已分析的知识点中至少选择一项，不能增加未经分析的范围')
        request=CourseRequest.from_dict({**job['request'],**value,'excluded_topics':[x for x in topics if x not in selected]})
        manager.store.update(identity,request=request_dict(request),exam_configured=True,plan_review_pending=True,review_blueprint=review_plan,
            status='configured',settings_revision=None,blueprint=None,blueprint_key=None,precision_report=None,
            precision_progress=None,retrieval_report=None,estimated_minutes=None,files={},search_round_limit=1,search_rounds_completed=0,
            existing_generation=None,generated_count=None,generation_notice=None,settings_return=None,
            search_round_baseline=None,last_round_result=None,round_history=[],search_availability=None,accepted_primary_allocation=None,
            quota_locked=False,execution_policy=policy,automatic_retry_count=0,execution_events=[],auto_retryable=False,
            execution_baseline_seconds=job.get('processing_seconds',0))
        if policy and policy['enabled']:manager.store.update(identity,search_round_limit=policy['max_rounds'])
    return manager.resume(identity,background)


def effective_analysis(job, analysis, request):
    if not job.get('workflow_version'):return analysis
    return {**analysis,'topics':request.scope_topics or analysis['topics'],
        'excluded_topics':list(dict.fromkeys(analysis.get('excluded_topics',[])+request.excluded_topics))}


def clone_course(manager, identity):
    with manager.lock:
        original=manager.store.get(identity)
        if original['status'] in ('running','queued'):raise NeedAction('browser_busy','请等待当前步骤结束后再另组一份')
        if not original.get('analysis'):raise ValueError('尚无可复用的课程分析')
        source=manager.store.directory(identity)
        material=json.loads((source/'课程素材.json').read_text('utf-8'))
        from .course_media import material_complete
        if not material_complete(material):raise ValueError('课程材料不完整，请重新分析')
        analysis=json.loads((source/'课程分析.json').read_text('utf-8'))
        request=CourseRequest.from_dict(original['request'])
        references=json.loads((source/'参考资料.json').read_text('utf-8')) if request.reference_ids else []
        job=manager.store.create(request);target=manager.store.directory(job['id'])
        atomic_json(target/'课程素材.json',material);atomic_json(target/'课程分析.json',analysis)
        if references:atomic_json(target/'参考资料.json',references)
        manager.store.update(job['id'],workflow_version=1,precision_version=1,review_blueprint=True,material_context_version=1,
            course_notes=original.get('course_notes',analysis.get('user_requirements','')),analysis=analysis,course_analysis=analysis,
            references=original.get('references',[]),source_job=identity,reused_steps=['课程素材','课程分析'],search_round_limit=1)
        return wait_for_settings(manager,job['id'])


SEARCH_CHOICES=('needs_search_decision','search_paused','insufficient_questions')


def search_state(job):
    progress=job.get('precision_progress') or {}
    completed=job.get('search_rounds_completed') or progress.get('round') or 1
    availability=job.get('search_availability') or {}
    from .course_search import CATALOG_PAGINATION_VERSION
    ended=availability.get('pagination_version')==CATALOG_PAGINATION_VERSION and availability.get('has_more') is False
    capped=progress.get('candidates',0)>=240
    reason='已达到本次240道候选上限，请调整范围或试卷要求。' if capped else availability.get('reason','') if ended else ''
    return {'round':completed,'candidates':progress.get('candidates',0),'reviewed':progress.get('reviewed',0),
        'eligible':progress.get('eligible',0),'deficits':progress.get('deficits',{}),
        'can_continue':not capped and not ended,'continue_block_reason':reason,'last_round_result':job.get('last_round_result'),
        'revision':fingerprint({'status':job['status'],'request':job.get('request'),
            'blueprint_key':job.get('blueprint_key'),'round':completed,'progress':progress,'availability':availability})}


def search_summary(job):
    state=search_state(job);goals={x['id']:x['title'] for x in (job.get('blueprint') or {}).get('objectives',[])}
    missing='；'.join(goals.get(key,'考点')+'还缺'+str(number)+'题' for key,number in state['deficits'].items() if number)
    found='累计取得'+str(state['candidates'])+'道候选，已核验'+str(state['reviewed'])+'道，初步适配'+str(state['eligible'])+'道。'
    diagnostic=(job.get('precision_progress') or {}).get('diagnostics') or {}
    if diagnostic.get('reading_insufficient'):
        found+='其中'+str(diagnostic['reading_insufficient'])+'道读取信息不足，尚不能判断教学适配，不能据此认定题库缺题。'
    reason=('仍未满足考点配额：'+missing+'。') if missing else '现有候选仍未组成满足全部要求的试卷。'
    report=job.get('retrieval_report') or {};last=job.get('last_round_result') or {}
    changed=report.get('strategy_version',0)>last.get('strategy_version',0)
    notice='检索路线已更新；以下是上一轮结果，继续找题将使用新的官方目录路线。' if changed and last else ''
    return notice+found+reason+('已保留进度，你可以选择继续找题或暂不继续。' if state['can_continue'] else state['continue_block_reason'])


def choose_search(manager,identity,action,revision,background=True,generation_revision=None):
    with editable(manager,identity) as job:
        if job['status'] not in SEARCH_CHOICES and not (job['status']=='task_paused' and action=='generate' and job.get('blueprint')):
            raise ValueError('当前任务不在等待找题选择的阶段')
        state=search_state(job)
        if not revision or revision!=state['revision']:raise NeedAction('needs_search_decision','选择状态已更新，请刷新后再操作')
        if action=='pause':
            return manager.store.update(identity,status='search_paused',stage='已暂停找题',
                message='已保留课程分析、候选原题和核验结论。可用现有合适题目生成试卷，也可之后继续找题或调整要求。')
        if action=='generate':
            from .course_existing import existing_plan
            plan=existing_plan(job,manager.store.directory(identity))
            if not generation_revision or generation_revision!=plan['revision']:
                raise NeedAction('needs_search_decision','现有题目或生成方案已更新，请刷新后查看题数和考点变化')
            if not plan['count']:raise ValueError('目前没有可用于生成的合适题目，请继续找题或调整要求')
            manager.store.update(identity,status='generation_authorized',existing_generation=plan,
                generation_notice=plan['notice'],generated_count=None,message=plan['notice'])
        elif action=='continue':
            if not state['can_continue']:raise ValueError(state['continue_block_reason'])
            manager.store.update(identity,status='search_authorized',search_round_limit=state['round']+1,
                search_rounds_completed=state['round'],existing_generation=None,message='已选择继续，将保留进度补找下一轮')
        else:raise ValueError('请选择用现有题目生成、继续找题或暂不继续')
    return manager.resume(identity,background)
