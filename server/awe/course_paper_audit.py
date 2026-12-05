"""整卷复核的格式校验与有限纠错；不放宽教学要求或接受未知题号。"""
from __future__ import annotations

from .course_core import NeedAction,request_dict
from .course_precision import validate_paper_audit
from .course_resume import fingerprint


def checked_paper_audit(get_model,blueprint,questions,request,references,memo,set_stage):
    ids=[q['id'] for q in questions]
    input_key=fingerprint({'blueprint':blueprint,'questions':questions,
        'request':request_dict(request),'references':references})
    saved=memo.read('整卷复核草稿.json',{})
    # Older existing-question drafts are already bound to the confirmed pool by
    # the memo key; require exactly the same selected IDs before migrating them.
    matches=saved.get('selected_ids')==ids and (saved.get('input')==input_key or
        ('input' not in saved and 'accepted_adjustments' in blueprint))
    previous=None;feedback='';errors=[]
    if matches:
        previous=saved.get('audit');errors=saved.get('validation_errors',[])
        if not isinstance(errors,list):errors=[]
        try:cached=validate_paper_audit(previous,questions)
        except ValueError as error:feedback=str(error)
        else:
            if cached['approved'] or any(cached[field] for field in ('duplicate_ids','out_of_scope_ids','incomplete_ids')):
                return cached
            # A genuine requirements rejection can be reassessed by an explicit
            # retry; it is not a format error and must never become an approval.
            previous=None
    stage='检查现有题目组成的试卷' if 'accepted_adjustments' in blueprint else '按目标组卷并检查整卷'
    for attempt in range(3):
        context=dict(blueprint)
        if feedback:
            set_stage(stage,'正在自动纠正整卷检查结果格式（第'+str(attempt+1)+'次），已核验题目会保留')
            context.update(paper_audit_feedback=feedback,paper_audit_allowed_ids=ids)
            if previous is not None:context['paper_audit_draft']=previous
        try:raw=get_model().audit_paper(context,questions,request,references)
        except NeedAction as error:
            if error.status!='selection_invalid':raise
            feedback=str(error);errors.append(feedback)
        else:
            previous=raw
            try:result=validate_paper_audit(raw,questions)
            except ValueError as error:feedback=str(error);errors.append(feedback)
            else:
                memo.save('整卷复核草稿.json',{'input':input_key,'selected_ids':ids,
                    'audit':result,'raw_audit':raw,'validation_error':'','validation_errors':errors[-12:]})
                return result
        memo.save('整卷复核草稿.json',{'input':input_key,'selected_ids':ids,
            'audit':previous,'validation_error':feedback,'validation_errors':errors[-12:]})
    raise NeedAction('selection_invalid','整卷检查结果格式仍未通过自动纠正：'+feedback[:300]+
        '。课程分析、已核验题目和复核草稿已保存，可重试当前步骤')
