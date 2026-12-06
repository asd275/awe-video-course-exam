"""只读交付状态；部分下载不冒充整份试卷发布完成。"""
from __future__ import annotations
import json
from dataclasses import replace
from pathlib import Path
from . import config
from .course_core import CourseRequest
from .course_official import download_key,validate_download,validate_paper_ids


def delivery_progress(job,root,downloads):
    report=job.get('precision_report') or {}
    ids=report.get('selected_ids',[])
    approved=report.get('paper_audit',{}).get('approved') is True and bool(ids)
    result={'selected_count':len(ids) if approved else 0,'audit_passed':approved,
        'student':False,'teacher':False,'complete':False}
    if job.get('status')=='completed' and job.get('export_source')=='xkw_official':
        result.update(student='student' in downloads,teacher='teacher' in downloads)
    elif root and approved:
        try:
            questions=json.loads((Path(root)/'已核验原题.json').read_text('utf-8'))
            validate_paper_ids([q['id'] for q in questions],ids)
            request=replace(CourseRequest.from_dict(job['request']),count=len(ids))
            cache=config.HOME/'private'/'official-downloads'/job['id']
            state=json.loads((cache/'下载进度.json').read_text('utf-8'))
            if state.get('version')!=1 or state.get('key')!=download_key(questions,job['analysis'],request):return result
            validate_paper_ids(state['ids'],ids)
            for mode in ('student','teacher'):
                record=state.get('files',{}).get(mode,{})
                if not record:continue
                try:result[mode]=validate_download(cache/(mode+'.docx'),len(ids),mode=='teacher')['SHA256']==record['SHA256']
                except (OSError,ValueError,KeyError,TypeError):pass
        except (OSError,ValueError,KeyError,TypeError,AttributeError):pass
    result['complete']=job.get('status')=='completed' and result['student'] and result['teacher']
    return result
