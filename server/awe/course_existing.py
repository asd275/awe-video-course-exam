"""停止检索后，按用户确认的现有合适题目组卷并说明覆盖差异。"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

from .course_core import CourseRequest, request_dict
from .course_precision import check_assembly, validate_fit
from .course_resume import StageMemo, fingerprint, usable_question


def existing_plan(job, root, excluded_ids=()):
    from .course_precision_jobs import question_key,fit_key
    blueprint=job.get('blueprint') or {}
    source_key=fingerprint({'base':job.get('precision_base_key'),'blueprint':blueprint})
    memo=StageMemo(root/'precision'/'stages',source_key)
    excluded_ids=set(excluded_ids)|set(memo.read('整卷排除.json',{}))
    candidates=memo.read('候选原题.json',{})
    verified=memo.read('原题核验.json',{})
    reviews=memo.read('逐题适配.json',{})
    questions={};fits={}
    request=CourseRequest.from_dict(job['request'])
    for key,record in reviews.items():
        if key in excluded_ids:continue
        if not isinstance(record.get('fit'),dict) or record['fit'].get('eligible') is not True:continue
        candidate=candidates.get(key);checked=verified.get(key,{})
        question=checked.get('question')
        if not candidate or checked.get('invalid') or not question:continue
        if checked.get('input')!=question_key(candidate) or record.get('input')!=fit_key(question):continue
        if not usable_question(candidate) or not usable_question(question):continue
        try:fit=validate_fit(record.get('fit'),question,blueprint)
        except ValueError:continue
        if fit['eligible']:questions[key]=question;fits[key]=fit
    goals=blueprint.get('objectives',[])
    groups={goal['id']:sorted((key for key in fits if fits[key]['objective_id']==goal['id']),
        key=lambda key:(fits[key]['estimated_minutes'],key)) for goal in goals}
    ids=[];counts=Counter()

    def adjusted_plan(selected):
        actual=Counter(fits[key]['objective_id'] for key in selected)
        return {**blueprint,'objectives':[{**goal,'target_count':actual[goal['id']]} for goal in goals]}

    def take(goal):
        pool=groups[goal['id']]
        while pool:
            key=pool.pop(0);proposed=ids+[key]
            try:check_assembly(proposed,list(questions.values()),fits,adjusted_plan(proposed),replace(request,count=len(proposed)))
            except ValueError:continue
            ids.append(key);counts[goal['id']]+=1;return True
        return False

    # Cover the original targets first, then use spare questions from taught
    # targets to keep the requested total when the available pool permits it.
    for preserve_quota in (True,False):
        while len(ids)<request.count:
            added=False
            for goal in goals:
                if len(ids)>=request.count:break
                if not goal['target_count'] or (preserve_quota and counts[goal['id']]>=goal['target_count']):continue
                added=take(goal) or added
            if not added:break
    effective=adjusted_plan(ids)
    changes=[{'id':goal['id'],'title':goal['title'],'requested':goal['target_count'],'actual':counts[goal['id']]}
        for goal in goals if goal['target_count']!=counts[goal['id']]]
    differences='；'.join(change['title']+'：'+str(change['requested'])+'题→'+str(change['actual'])+'题' for change in changes)
    notice='使用现有已核验题目生成'+str(len(ids))+'题（原定'+str(request.count)+'题）。'
    if differences:notice+='考点题量调整：'+differences+'。'
    effective['accepted_adjustments']={'requested_count':request.count,'actual_count':len(ids),
        'coverage_changes':changes,'notice':notice}
    effective_request=request_dict(replace(request,count=len(ids))) if ids else None
    revision=fingerprint({'source':source_key,'request':job['request'],'ids':ids,
        'questions':[questions[key] for key in ids],'fits':[fits[key] for key in ids]})
    return {'revision':revision,'source_key':source_key,'ids':ids,'count':len(ids),'requested_count':request.count,
        'request':effective_request,'blueprint':effective,'coverage_changes':changes,'notice':notice}


def public_offer(plan):
    return {key:plan[key] for key in ('revision','count','requested_count','coverage_changes','notice')} | {
        'can_generate':bool(plan['count'])}
