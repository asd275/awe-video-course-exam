"""恢复流程的离线故障注入；不打开真实浏览器、不执行用户作业。"""
import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe.course_core import CourseRequest,NeedAction
from awe.course_jobs import CourseJobs
from test_course_jobs import Model,Bank,MATERIAL,QUESTION,REQUEST,offline_exporter


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.managers=[]
        self.browser=Mock(side_effect=lambda:contextlib.nullcontext(object()))
    def tearDown(self):
        for manager in self.managers:manager.close()
        self.temp.cleanup()
    def manager(self,model,bank,exporter=offline_exporter):
        manager=CourseJobs(precision=False,root=self.root/'jobs',output=self.root/'out',model_factory=lambda:model,
            extractor=lambda *args:dict(MATERIAL),browser_factory=self.browser,bank_factory=bank,official_exporter=exporter)
        self.managers.append(manager);return manager
    def model(self):
        model=Mock(spec=Model);model.probe.return_value={'ok':True}
        model.analyze.return_value={'title':'离线恢复测试','prefix':'gzwl','topics':['测试范围']}
        model.select.return_value={'selected_ids':['12','13'],'estimated_minutes':5}
        return model
    def bank(self):
        self.calls={'search':0,'describe':[],'verify':[]};calls=self.calls
        class CachedBank(Bank):
            def search(self,*args):
                calls['search']+=1
                return [{**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html'} for key in ('12','13')]
            def snapshot(self,q,*args):return {**q,'answer_verified':False}
            def describe(self,questions,*args):
                calls['describe'] += [q['id'] for q in questions]
                return questions
            def materialize(self,q,*args):
                calls['verify'].append(q['id']);return {**q,'answer_verified':True}
        return CachedBank
    def test_after_answer_failure_resume_only_verifies_missing_question(self):
        base=self.bank();fail=[True]
        class FlakyBank(base):
            def materialize(self,q,*args):
                if q['id']=='13' and fail[0]:
                    fail[0]=False;raise NeedAction('needs_network','离线图片故障')
                return super().materialize(q,*args)
        model=self.model();manager=self.manager(model,FlakyBank)
        job=manager.create({**REQUEST,'count':2},background=False)
        self.assertEqual(job['status'],'needs_network')
        result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(self.calls['search'],1)
        self.assertEqual(model.select.call_count,1)
        self.assertEqual(self.calls['verify'].count('12'),1)
    def test_description_progress_survives_manager_restart(self):
        base=self.bank();fail=[True]
        class FlakyDescription(base):
            def describe(self,questions,*args):
                if any(q['id']=='13' for q in questions) and fail[0]:
                    fail[0]=False;raise NeedAction('needs_network','离线识别中断')
                return super().describe(questions,*args)
        model=self.model();first=self.manager(model,FlakyDescription)
        job=first.create({**REQUEST,'count':2},background=False)
        self.assertEqual(job['status'],'needs_network')
        first.close()
        second=self.manager(model,FlakyDescription)
        result=second.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(self.calls['search'],1)
        self.assertEqual(self.calls['describe'].count('12'),1)
    def test_selected_questions_do_not_require_model_probe_on_download_retry(self):
        model=self.model();base=self.bank();exporter=Mock(side_effect=[NeedAction('official_export_failed','离线下载中断'),{}])
        manager=self.manager(model,base,exporter)
        job=manager.create({**REQUEST,'count':2},background=False)
        self.assertEqual(job['status'],'official_export_failed')
        model.probe.side_effect=AssertionError('已有选题，下载重试不能再调用模型')
        result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(self.calls['search'],1)
    def test_incomplete_candidate_snapshot_reuses_saved_pictures(self):
        base=self.bank();snapshots=[];fail=[True]
        class FlakySnapshot(base):
            def snapshot(self,q,*args):
                if q['id']=='13' and fail[0]:
                    fail[0]=False;raise NeedAction('needs_network','离线图片下载中断')
                snapshots.append(q['id']);return super().snapshot(q,*args)
        model=self.model();manager=self.manager(model,FlakySnapshot)
        job=manager.create({**REQUEST,'count':2},background=False)
        self.assertEqual(job['status'],'needs_network')
        result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(snapshots.count('12'),1)
    def test_checkpoint_never_persists_signed_image_addresses(self):
        from awe.course_resume import seal_question
        question={**QUESTION,'answer_html':'<img src="https://imzujuan.xkw.com/getAnswerAndParse/1?token=private">'}
        with self.assertRaises(ValueError):seal_question(question)

    def test_login_notice_invalidates_only_the_affected_cached_candidate(self):
        base=self.bank();fail=[True];snapshots=[]
        class LoginNotice(base):
            def snapshot(self,q,*args):snapshots.append(q['id']);return super().snapshot(q,*args)
            def materialize(self,q,*args):
                if q['id']=='13' and fail[0]:
                    fail[0]=False;raise NeedAction('needs_login','离线安全验证提示')
                return super().materialize(q,*args)
        manager=self.manager(self.model(),LoginNotice)
        job=manager.create({**REQUEST,'count':2},background=False)
        self.assertEqual(job['status'],'needs_login')
        result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(snapshots.count('12'),1)
        self.assertEqual(snapshots.count('13'),2)

    def test_finished_downloads_resume_without_model_or_browser(self):
        from docx import Document
        from awe import course_official as official
        model=self.model();model.select.return_value={'selected_ids':['12'],'estimated_minutes':5}
        def interrupted_export(context,questions,analysis,request,output,progress):
            memo=official.DownloadMemo(questions,analysis,request,output)
            for teacher in (False,True):
                doc=Document();doc.add_paragraph('1．离线恢复测试题干')
                if teacher:doc.add_paragraph('参考答案');doc.add_paragraph('1．A');doc.add_paragraph('【详解】离线官方解析正文')
                doc.save(memo.target(teacher));memo.remember(teacher,memo.target(teacher),'123',['12'])
            raise NeedAction('official_export_failed','离线打包中断')
        with patch.object(official.config,'HOME',self.root/'state'):
            manager=self.manager(model,self.bank(),interrupted_export)
            job=manager.create(REQUEST,background=False)
            self.assertEqual(job['status'],'official_export_failed')
            manager.official_exporter=None
            model.probe.side_effect=AssertionError('不应再次检查模型')
            self.browser.side_effect=AssertionError('不应再次打开浏览器')
            result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertTrue(Path(result['files']['bundle']).is_file())

    def test_changed_image_hash_cannot_be_reused(self):
        from awe.course_resume import seal_question,usable_question
        path=self.root/'image.png';path.write_bytes('本地检查用图片字节'.encode('utf-8'))
        question={**QUESTION,'body_html':'<img src="media/img.png">','media':{'media/img.png':str(path)}}
        sealed=seal_question(question)
        self.assertTrue(usable_question(sealed))
        path.write_bytes('图片已发生变化'.encode('utf-8'))
        self.assertFalse(usable_question(sealed))


if __name__=='__main__':unittest.main()
