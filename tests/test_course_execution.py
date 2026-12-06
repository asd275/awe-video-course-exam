"""低干预完整流程及持久预算；离线模型、题库和官网导出替身。"""
import contextlib,copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe.course_core import NeedAction,CourseRequest
from awe.course_jobs import CourseJobs
from awe.course_workflow import configure
from awe.course_execution import execution_policy
from awe.course_official import transient_export_error
from test_course_jobs import REQUEST,QUESTION,offline_exporter
from test_course_precision import MATERIAL,BLUEPRINT,FIT
from test_course_precision_jobs import PrecisionModel,PrecisionBank


def question(key):
    return {**QUESTION,'id':str(key),'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>不同情境{key}</p>'}


class AutomaticExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.model=PrecisionModel();self.bank=PrecisionBank();self.exporter=Mock(side_effect=offline_exporter)
        self.extractor=Mock(return_value=copy.deepcopy(MATERIAL))
        self.manager=CourseJobs(root=self.root/'jobs',output=self.root/'out',model_factory=lambda:self.model,
            extractor=self.extractor,browser_factory=lambda:contextlib.nullcontext(object()),
            bank_factory=lambda *args:self.bank,official_exporter=self.exporter)
        original=self.model.assess_questions
        self.model.assess_questions=lambda *args:[{**fit,'duplicate_key':'独立情境'+fit['id']} for fit in original(*args)]

    def tearDown(self):self.manager.close();self.temp.cleanup()

    def create(self,count=1,flexible=False):
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'b'*32},False)
        return configure(self.manager,job['id'],{'count':count,'scope_topics':['动量定理'],'time_limit':False},
            job['settings_revision'],False,review_plan=False,
            execution={'enabled':True,'flexible_allocation':flexible})

    def test_next_round_runs_without_manual_continue(self):
        def search(route,difficulty,number=1,url=None):
            round_number=self.manager.store.recent()[0]['search_round_baseline']['round']
            self.bank.pages.append(round_number)
            return {'questions':[] if round_number==1 else [question(12)],'next_url':'https://zujuan.xkw.com/gzwl/zsd42421/p2/'}
        self.bank.search_page=search
        result=self.create()
        self.assertEqual(result['status'],'completed',result)
        self.assertIn(2,self.bank.pages);self.assertEqual(self.extractor.call_count,1)

    def test_audit_rejection_uses_local_spare_before_more_search(self):
        self.bank.search_page=Mock(return_value={'questions':[question(12),question(13)],'next_url':None})
        self.model.audit_paper=Mock(side_effect=[{'approved':False,'feedback':'12重复，替换为备用题',
            'duplicate_ids':['12'],'out_of_scope_ids':[],'incomplete_ids':[]},
            {'approved':True,'feedback':'备用题通过','duplicate_ids':[],'out_of_scope_ids':[],'incomplete_ids':[]}])
        result=self.create()
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['precision_report']['selected_ids'],['13'])
        self.assertEqual(self.bank.search_page.call_count,1)
        self.assertEqual(self.model.calls['assess'],['12','13'])

    def test_transient_export_recovers_without_repeating_quality_checks(self):
        self.exporter.side_effect=[transient_export_error('临时下载超时'),{}]
        result=self.create()
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['automatic_retry_count'],1)
        self.assertEqual(self.model.calls['assess'],['12']);self.assertEqual(self.model.calls['audit'],1)
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.exporter.call_count,2)

    def test_retry_limit_persists_across_manual_resume(self):
        self.exporter.side_effect=transient_export_error('持续超时')
        result=self.create()
        self.assertEqual(result['status'],'official_export_failed',result)
        self.assertEqual(result['automatic_retry_count'],2);self.assertEqual(self.exporter.call_count,3)
        resumed=self.manager.resume(result['id'],False)
        self.assertEqual(resumed['automatic_retry_count'],2);self.assertEqual(self.exporter.call_count,4)

    def test_quality_rejection_and_login_are_not_technical_retries(self):
        self.exporter.side_effect=NeedAction('official_export_failed','教师版缺少官方解析')
        result=self.create()
        self.assertEqual(result['status'],'official_export_failed');self.assertEqual(self.exporter.call_count,1)
        self.assertEqual(result['automatic_retry_count'],0)

    def test_stop_during_failed_download_prevents_automatic_recovery(self):
        def stop(*args):
            self.manager.request_stop(self.manager.store.recent()[0]['id'])
            raise transient_export_error('下载被打断')
        self.exporter.side_effect=stop
        result=self.create()
        self.assertEqual(result['status'],'task_paused',result);self.assertEqual(self.exporter.call_count,1)

    def test_runtime_budget_stops_before_external_work(self):
        with patch('awe.course_execution.used_seconds',return_value=2700):result=self.create()
        self.assertEqual(result['status'],'execution_budget_reached',result)
        self.assertFalse(self.bank.pages);self.exporter.assert_not_called()

    def test_flexible_allocation_requires_each_enabled_goal_and_keeps_total(self):
        def blueprint(*args):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=2
            other=copy.deepcopy(value['objectives'][0]);other.update(id='o2',title='另一独立目标')
            other['methods'][0]['id']='m2';value['objectives'].append(other);return value
        self.model.blueprint=blueprint
        self.bank.search_page=Mock(return_value={'questions':[question(n) for n in range(12,16)],'next_url':None})
        self.model.assess_questions=lambda plan,qs,*args:[{**FIT,'id':q['id'],'objective_id':'o2' if q['id']=='15' else 'o1',
            'method_ids':['m2' if q['id']=='15' else 'm1'],'duplicate_key':'情境'+q['id']} for q in qs]
        result=self.create(count=4,flexible=True)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['generated_count'],4)
        self.assertEqual(result['accepted_primary_allocation'],{'o1':3,'o2':1})
        self.assertEqual(self.bank.search_page.call_count,1)

    def test_invalid_policy_does_not_allow_budget_escalation(self):
        for value in ({'enabled':'yes'},{'max_rounds':100},{'flexible_allocation':1}):
            with self.subTest(value=value),self.assertRaises(ValueError):execution_policy(value)

    def test_uncovered_goal_is_not_silently_disabled(self):
        def blueprint(*args):
            value=copy.deepcopy(BLUEPRINT);other=copy.deepcopy(value['objectives'][0])
            other.update(id='o2',title='不可遗漏的考点');other['methods'][0]['id']='m2'
            value['objectives'].append(other);return value
        self.model.blueprint=blueprint
        self.bank.search_page=Mock(return_value={'questions':[question(12),question(13)],'next_url':None})
        result=self.create(count=2,flexible=True)
        self.assertEqual(result['status'],'needs_search_decision',result)
        self.assertEqual(result['search_rounds_completed'],3)
        self.assertIsNone(result.get('accepted_primary_allocation'));self.exporter.assert_not_called()

    def test_full_count_audit_rejection_automatically_replenishes_without_lowering_total(self):
        def blueprint(*args):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=2
            other=copy.deepcopy(value['objectives'][0]);other.update(id='o2',title='第二目标')
            other['methods'][0]['id']='m2';value['objectives'].append(other);return value
        self.model.blueprint=blueprint
        def search(*args):
            completed=self.manager.store.recent()[0].get('search_rounds_completed',0)
            return {'questions':[question(16)] if completed else [question(n) for n in range(12,16)],'next_url':None if completed else 'https://zujuan.xkw.com/gzwl/zsd42421/d2p2/'}
        self.bank.search_page=search
        self.model.assess_questions=lambda plan,qs,*args:[{**FIT,'id':q['id'],'objective_id':'o2' if q['id']=='15' else 'o1',
            'method_ids':['m2' if q['id']=='15' else 'm1'],'duplicate_key':'情境'+q['id']} for q in qs]
        self.model.audit_paper=Mock(side_effect=[{'approved':False,'feedback':'12重复，必须补足4题',
            'duplicate_ids':['12'],'out_of_scope_ids':[],'incomplete_ids':[]},
            {'approved':True,'feedback':'补足后通过','duplicate_ids':[],'out_of_scope_ids':[],'incomplete_ids':[]}])
        result=self.create(count=4,flexible=True)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['generated_count'],4);self.assertNotIn('12',result['precision_report']['selected_ids'])
        self.assertIn('16',result['precision_report']['selected_ids']);self.assertEqual(self.model.audit_paper.call_count,2)
        self.assertTrue(any(event['from_status']=='needs_search_decision' for event in result['execution_events']))

    def test_login_failure_waits_for_user_instead_of_retrying(self):
        self.bank.materialize=Mock(side_effect=NeedAction('needs_login','官网要求登录'))
        result=self.create()
        self.assertEqual(result['status'],'needs_login',result)
        self.assertEqual(result['automatic_retry_count'],0);self.exporter.assert_not_called()


class DeliveryProgressTests(unittest.TestCase):
    def test_partial_download_is_content_checked_and_bound_to_current_request(self):
        from docx import Document
        from awe import config
        from awe.course_core import request_dict
        from awe.course_official import DownloadMemo
        from awe.course_delivery import delivery_progress
        with tempfile.TemporaryDirectory() as raw,patch.object(config,'HOME',Path(raw)):
            root=Path(raw)/'jobs'/'task';root.mkdir(parents=True)
            request=CourseRequest.from_dict(REQUEST);analysis={'title':'离线试卷','precision_key':'key'}
            (root/'已核验原题.json').write_text(json.dumps([QUESTION]),'utf-8')
            memo=DownloadMemo([QUESTION],analysis,request,root)
            document=Document();document.add_paragraph('1．离线题目');document.save(memo.target(False))
            memo.remember(False,memo.target(False),None,[QUESTION['id']])
            job={'id':'task','status':'official_export_failed','request':request_dict(request),'analysis':analysis,
                'precision_report':{'selected_ids':[QUESTION['id']],'paper_audit':{'approved':True}}}
            progress=delivery_progress(job,root,{})
            self.assertTrue(progress['student']);self.assertFalse(progress['teacher']);self.assertFalse(progress['complete'])
            other=copy.deepcopy(job);other['request']['requirements']='新的要求'
            self.assertFalse(delivery_progress(other,root,{})['student'])
            memo.target(False).write_bytes(b'invalid')
            self.assertFalse(delivery_progress(job,root,{})['student'])
