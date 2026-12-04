"""离线替身验证流程；替身题目仅供测试，不能用于正式交付。"""
import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
from awe.course_core import NeedAction
from awe.course_jobs import CourseJobs


REQUEST={'url':'https://www.bilibili.com/video/BV1BDKA64E8L/?p=2','count':1,'minutes':5}
MATERIAL={'transcript':'离线测试课程材料'*30,'frames':[{'second':0,'text':'离线画面'}]}
QUESTION={'id':'12','url':'https://zujuan.xkw.com/13q12.html','difficulty':'适中',
          'coefficient':.65,'type':'单选题','source':'离线测试专用来源',
          'body_html':'<p>离线测试题文</p>','answer_html':'<p>离线测试官方答案片段</p>','media':{}}
QUESTION['answer_verified']=True


class Model:
    ids=['12']
    def probe(self):return {'ok':True}
    def analyze(self,material):return {'title':'离线流程测试','prefix':'gzwl','topics':['测试范围']}
    def select(self,analysis,candidates,request):return {'selected_ids':self.ids,'reasons':{'12':'测试匹配'},'estimated_minutes':5}


class Bank:
    def __init__(self,*args):pass
    def search(self,*args):return [dict(QUESTION)]
    def materialize(self,q,directory):return q


def offline_exporter(context,questions,analysis,request,directory,progress):
    """离线流程替身，不表示官网已经联网导出。"""
    from awe.course_render import render_course_paper
    return render_course_paper(questions,analysis,request,directory)


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.managers=[]
    def tearDown(self):
        for manager in self.managers:manager.close()
        self.temp.cleanup()
    def manager(self,**changes):
        values={'precision':False,'root':self.root/'jobs','output':self.root/'out','model_factory':Model,
                'extractor':lambda *args:dict(MATERIAL),
                'browser_factory':nullcontext,'bank_factory':Bank,'official_exporter':offline_exporter}
        values.update(changes)
        manager=CourseJobs(**values)
        self.managers.append(manager)
        return manager
    def test_complete_pipeline(self):
        m=self.manager();job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual(len(job['files']),7)
        self.assertTrue(all(Path(f).is_file() for f in job['files'].values()))
    def test_production_uses_official_download_instead_of_local_layout(self):
        calls=[]
        def official(context,questions,analysis,request,directory,progress):
            calls.append([q['id'] for q in questions])
            directory.mkdir(parents=True,exist_ok=True)
            path=directory/'官网导出记录.json'
            path.write_text('{}','utf-8')
            return {'receipt':str(path)}
        m=self.manager()
        m.official_exporter=official
        with patch('awe.course_render.render_course_paper',side_effect=AssertionError('正式导出不能调用本地排版')):
            job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual(calls,[['12']])
        self.assertEqual(job.get('export_source'),'xkw_official')

    def test_official_permission_failure_does_not_fall_back_to_local(self):
        m=self.manager()
        def blocked(*args):raise NeedAction('needs_export_permission','官网当前不可免费下载')
        m.official_exporter=blocked
        job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'needs_export_permission',job)
        self.assertFalse(job['files'])
        self.assertTrue((m.store.directory(job['id'])/'已核验原题.json').exists())
        self.assertFalse(list((self.root/'out').rglob('*.docx')))

    def test_completed_local_paper_can_resume_for_official_export(self):
        m=self.manager()
        job=m.create(REQUEST,background=False)
        m.store.update(job['id'],export_source='local')
        with patch.object(m.worker,'submit') as submit:
            migrated=m.resume(job['id'])
        self.assertEqual(submit.call_count,1)
        self.assertEqual(migrated['status'],'queued')
        self.assertFalse(migrated['files'])
    def test_unknown_model_id_never_exports(self):
        class BadModel(Model):ids=['999']
        job=self.manager(model_factory=BadModel).create(REQUEST,background=False)
        self.assertEqual(job['status'],'failed')
        self.assertFalse(job['files'])
        self.assertFalse(list((self.root/'out').rglob('*.docx')))
    def test_shortage_never_exports(self):
        class FewModel(Model):ids=[]
        job=self.manager(model_factory=FewModel).create(REQUEST,background=False)
        self.assertEqual(job['status'],'insufficient_questions')
        self.assertFalse(list((self.root/'out').rglob('*.docx')))

    def test_finishing_early_is_valid_within_exam_time_limit(self):
        class FiveBank(Bank):
            def search(self,*args):
                return [{**QUESTION,'id':str(n),'url':f'https://zujuan.xkw.com/13q{n}.html','difficulty':'容易'} for n in range(12,17)]
        class ShortModel(Model):
            def select(self,*args):return {'selected_ids':[str(n) for n in range(12,17)],'estimated_minutes':8}
        job=self.manager(model_factory=ShortModel,bank_factory=FiveBank).create({**REQUEST,'difficulty':'简单','count':5,'minutes':30},background=False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual(job['estimated_minutes'],8)

    def test_over_time_limit_reselects_then_reports_time_not_shortage(self):
        calls=[]
        class SlowModel(Model):
            def select(self,analysis,*args):
                calls.append(analysis)
                return {'selected_ids':['12'],'estimated_minutes':6}
        job=self.manager(model_factory=SlowModel).create(REQUEST,background=False)
        self.assertEqual(job['status'],'time_exceeded',job)
        self.assertEqual(len(calls),3)
        self.assertIn('selection_feedback',calls[-1])
        self.assertFalse(list((self.root/'out').rglob('*.docx')))

    def test_invalid_time_estimate_is_not_question_shortage(self):
        class InvalidModel(Model):
            def select(self,*args):return {'selected_ids':['12'],'estimated_minutes':float('nan')}
        job=self.manager(model_factory=InvalidModel).create(REQUEST,background=False)
        self.assertEqual(job['status'],'selection_invalid',job)

    def test_resume_clears_previous_selection_estimate(self):
        from awe.course_core import CourseRequest
        m=self.manager()
        job=m.store.create(CourseRequest.from_dict(REQUEST))
        m.store.update(job['id'],status='insufficient_questions',estimated_minutes=30)
        with patch.object(m.worker,'submit'):
            resumed=m.resume(job['id'])
            self.assertIsNone(resumed.get('estimated_minutes'))
    def test_permission_pause_then_resume_reuses_material(self):
        class LockedBank(Bank):
            def search(self,*args):raise NeedAction('needs_login','请先登录')
        calls=[]
        m=self.manager(bank_factory=LockedBank,extractor=lambda *args:calls.append(1) or dict(MATERIAL))
        job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'needs_login')
        m.bank_factory=Bank
        job=m.resume(job['id'],background=False)
        self.assertEqual(job['status'],'completed')
        self.assertEqual(calls,[1])
    def test_missing_model_blocks_before_media(self):
        class Unconfigured(Model):
            def probe(self):raise NeedAction('needs_model','请设置模型')
        calls=[]
        job=self.manager(model_factory=Unconfigured,extractor=lambda *args:calls.append(1)).create(REQUEST,background=False)
        self.assertEqual(job['status'],'needs_model');self.assertEqual(calls,[])

    def test_open_login_window_does_not_block_model_validation(self):
        from awe.course_core import acquire_lease
        class Unconfigured(Model):
            def probe(self):raise NeedAction('needs_model','请设置模型')
        lease=acquire_lease(self.root/'private'/'course-execution.lock')
        try:
            job=self.manager(model_factory=Unconfigured).create(REQUEST,background=False)
            self.assertEqual(job['status'],'needs_model')
        finally:lease.close()

    def test_open_login_window_blocks_only_bank_stage(self):
        from awe.course_core import acquire_lease
        lease=acquire_lease(self.root/'private'/'course-execution.lock')
        try:
            job=self.manager().create(REQUEST,background=False)
            self.assertEqual(job['status'],'browser_busy')
            self.assertEqual(job['stage'],'检索题库原题')
            self.assertEqual(job['analysis']['title'],'离线流程测试')
        finally:lease.close()
    def test_missing_images_never_exports(self):
        class MissingBank(Bank):
            def materialize(self,q,directory):return {**q,'body_html':'<img src="missing.png">'}
        job=self.manager(bank_factory=MissingBank).create(REQUEST,background=False)
        self.assertEqual(job['status'],'insufficient_questions')
        self.assertFalse(list((self.root/'out').rglob('*.docx')))
    def test_resume_while_queued_does_not_enqueue_twice(self):
        m=self.manager()
        with patch.object(m.worker,'submit') as submit:
            job=m.create(REQUEST)
            m.resume(job['id']);m.resume(job['id'])
            self.assertEqual(submit.call_count,1)
    def test_sensitive_exception_is_not_public(self):
        class ErrorModel(Model):
            def probe(self):raise RuntimeError('https://example.com/?token=secret')
        job=self.manager(model_factory=ErrorModel).create(REQUEST,background=False)
        self.assertEqual(job['status'],'failed');self.assertNotIn('secret',json.dumps(job))

    def test_image_stage_unexpected_failure_keeps_safe_diagnostic(self):
        class BrokenImageBank(Bank):
            def describe(self,*args):raise RuntimeError('https://example.com/?token=secret')
        m=self.manager(bank_factory=BrokenImageBank)
        job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'failed')
        diagnostic=json.loads((m.store.directory(job['id'])/'错误摘要.json').read_text('utf-8'))
        self.assertEqual(diagnostic['阶段'],'识别原题公式与配图')
        self.assertEqual(diagnostic['异常类型'],'RuntimeError')
        self.assertTrue(diagnostic['调用位置'])
        self.assertNotIn('secret',json.dumps(diagnostic))
        self.assertFalse(job['files'])

    def test_separate_manager_cannot_claim_same_job(self):
        first=self.manager();second=self.manager()
        with patch.object(first.worker,'submit') as submit,patch.object(second.worker,'submit') as duplicate:
            job=first.create(REQUEST)
            second.resume(job['id'])
            self.assertEqual(submit.call_count,1);self.assertEqual(duplicate.call_count,0)

    def test_incomplete_job_cache_invalidates_previous_analysis(self):
        from awe.course_core import CourseRequest,atomic_json
        calls=[]
        m=self.manager(extractor=lambda *args:calls.append(1) or dict(MATERIAL))
        job=m.store.create(CourseRequest.from_dict(REQUEST));root=m.store.directory(job['id'])
        atomic_json(root/'课程素材.json',{'transcript':'旧字幕'*100,'frames':[]})
        atomic_json(root/'课程分析.json',{'title':'基于不完整材料的旧分析'})
        result=m.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(calls,[1])
        self.assertEqual(result['analysis']['title'],'离线流程测试')


if __name__=='__main__':unittest.main()
