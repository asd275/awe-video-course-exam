"""新版精准组卷的离线流程及阶段恢复检查，不访问真实题库。"""
import contextlib,copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from awe.course_core import NeedAction
from awe.course_jobs import CourseJobs
from test_course_jobs import REQUEST,QUESTION,offline_exporter
from test_course_precision import MATERIAL,BLUEPRINT,FIT


class PrecisionModel:
    def __init__(self):self.calls={'plan':0,'assess':[],'assemble':0,'audit':0}
    def probe(self):return {}
    def analyze(self,*args,**kwargs):return {'title':'精准组卷离线测试','prefix':'gzwl','stage':'高中','subject':'物理','topics':['动量定理'],'keywords':['动量定理']}
    def blueprint(self,*args):self.calls['plan']+=1;return copy.deepcopy(BLUEPRINT)
    def assess_questions(self,plan,questions,*args):
        self.calls['assess'] += [q['id'] for q in questions]
        return [{**FIT,'id':q['id']} for q in questions]
    def assemble(self,plan,questions,fits,request,*args):
        self.calls['assemble']+=1
        return {'selected_ids':[q['id'] for q in questions][:request.count],'requirements_satisfied':True,'requirements_feedback':'符合目标和课堂巩固要求'}
    def audit_paper(self,*args):self.calls['audit']+=1;return {'approved':True,'feedback':'覆盖、方法和用时符合要求','duplicate_ids':[],'out_of_scope_ids':[]}


class PrecisionBank:
    def __init__(self,*args):self.pages=[]
    def catalog(self,analysis):return {'entries':[{'name':'动量定理','url':'https://zujuan.xkw.com/gzwl/zsd42421/','kind':'知识点'}],'warnings':[]}
    def search_page(self,route,difficulty,number=1,url=None):
        self.pages.append((route['objective_id'],number))
        return {'questions':[dict(QUESTION)],'next_url':None}
    def snapshot(self,q,*args):return {**q,'answer_verified':False}
    def describe(self,qs,*args):return qs
    def materialize(self,q,*args):return {**q,'answer_verified':True}
    def describe_answer(self,q):return {**q,'answer_text':'官方解析依据动量定理列式，得到平均作用力。'}


class PrecisionJobsTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.resources=[]
    def tearDown(self):
        for m in self.resources:m.close()
        self.temp.cleanup()
    def manager(self,model=None,bank=None,exporter=None):
        self.model=model or PrecisionModel();self.bank=bank or PrecisionBank();self.browser=Mock(side_effect=lambda:contextlib.nullcontext(object()))
        manager=CourseJobs(root=self.root/'jobs',output=self.root/'out',model_factory=lambda:self.model,extractor=lambda *a:copy.deepcopy(MATERIAL),
            browser_factory=self.browser,bank_factory=lambda *a:self.bank,official_exporter=exporter or offline_exporter)
        self.resources.append(manager);return manager
    def test_new_jobs_run_goal_fit_and_whole_paper_checks(self):
        m=self.manager();job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'completed',job);self.assertEqual(job['precision_version'],1)
        self.assertEqual(self.model.calls['plan'],1);self.assertEqual(self.model.calls['assess'],['12']);self.assertEqual(self.model.calls['audit'],1)
        self.assertIn('blueprint',job);self.assertIn('precision_report',job)
    def test_optional_goal_review_happens_before_any_browser_or_search(self):
        m=self.manager();job=m.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(job['status'],'needs_blueprint',job);self.browser.assert_not_called();self.assertFalse(self.bank.pages)
        revision=job['blueprint_key']
        result=m.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':1,'focus':'强调方向判断','question_types':['单选题']}]},revision,background=False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(self.model.calls['plan'],1)
        self.assertEqual(result['blueprint']['objectives'][0]['focus'],'强调方向判断')
    def test_failed_download_reuses_teaching_checks_without_model_or_search(self):
        exporter=Mock(side_effect=[NeedAction('official_export_failed','离线下载中断'),{}])
        m=self.manager(exporter=exporter);job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'official_export_failed',job)
        self.model.probe=Mock(side_effect=AssertionError('下载重试不应检查模型'))
        before=len(self.bank.pages);assessed=list(self.model.calls['assess']);self.browser.reset_mock()
        result=m.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(len(self.bank.pages),before);self.assertEqual(self.model.calls['assess'],assessed)

    def test_completed_downloads_need_no_browser_when_only_packaging_remains(self):
        from unittest.mock import patch
        exporter=Mock(side_effect=NeedAction('official_export_failed','离线模拟下载后打包中断'))
        m=self.manager(exporter=exporter);job=m.create(REQUEST,background=False)
        m.official_exporter=None;self.browser.reset_mock();self.model.probe=Mock(side_effect=AssertionError('无需模型'))
        with patch('awe.course_official.restore_official_paper',return_value={}):result=m.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result);self.browser.assert_not_called()
    def test_unlearned_method_cannot_export(self):
        model=PrecisionModel()
        model.assess_questions=lambda plan,qs,*args:[{**FIT,'id':q['id'],'method_ids':['unlearned']} for q in qs]
        exporter=Mock();m=self.manager(model=model,exporter=exporter);job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'selection_invalid',job);exporter.assert_not_called()
    def test_missing_goal_triggers_later_pages_and_preserves_rejected_results(self):
        class LaterBank(PrecisionBank):
            def search_page(self,route,difficulty,number=1,url=None):
                self.pages.append((route['objective_id'],number));key='12' if number==1 else '13'
                return {'questions':[{**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>离线测试题文{key}</p>'}],'next_url':None}
        model=PrecisionModel();original=model.assess_questions
        def assess(plan,qs,*args):
            values=original(plan,qs,*args)
            return [{'id':x['id'],'eligible':False,'reason':'第一轮需要未教方法'} if x['id']=='12' else x for x in values]
        model.assess_questions=assess
        m=self.manager(model=model,bank=LaterBank());job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'completed',job);self.assertTrue(any(n==2 for _,n in self.bank.pages))
        self.assertEqual(model.calls['assess'].count('12'),1);self.assertEqual(job['precision_report']['selected_ids'],['13'])
    def test_negative_paper_audit_prevents_official_export(self):
        model=PrecisionModel();model.audit_paper=lambda *a:{'approved':False,'feedback':'存在未解决的重复训练','duplicate_ids':[],'out_of_scope_ids':[]}
        exporter=Mock();m=self.manager(model=model,exporter=exporter);job=m.create(REQUEST,background=False)
        self.assertIn(job['status'],('insufficient_questions','selection_invalid'));exporter.assert_not_called()

    def test_review_rejects_stale_revision_and_fake_method_edit(self):
        m=self.manager();job=m.create({**REQUEST,'review_blueprint':True},background=False)
        with self.assertRaises(NeedAction):m.approve_blueprint(job['id'],{'objectives':[]},'old',background=False)
        with self.assertRaises((ValueError,NeedAction)):
            m.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':1,'methods':['自造已教方法']}]},job['blueprint_key'],background=False)
        self.assertFalse(self.bank.pages)

    def test_old_job_keeps_original_pipeline_under_new_default_manager(self):
        from test_course_jobs import Model,Bank
        from awe.course_core import CourseRequest
        m=CourseJobs(root=self.root/'old-jobs',output=self.root/'out',model_factory=Model,extractor=lambda *a:MATERIAL,
            browser_factory=contextlib.nullcontext,bank_factory=Bank,official_exporter=offline_exporter)
        self.resources.append(m)
        old=m.store.create(CourseRequest.from_dict(REQUEST))
        result=m.resume(old['id'],background=False)
        self.assertEqual(result['status'],'completed',result);self.assertNotIn('precision_version',result)

    def test_completed_review_batch_is_not_repeated_after_later_image_failure(self):
        model=PrecisionModel()
        def plan(*args):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=5;return value
        model.blueprint=plan
        original=model.assess_questions
        def assess(*args):return [{**x,'estimated_minutes':1,'duplicate_key':'单独情境'+x['id']} for x in original(*args)]
        model.assess_questions=assess
        class FailingBank(PrecisionBank):
            def __init__(self):super().__init__();self.reads=[];self.failed=False
            def search_page(self,route,difficulty,number=1,url=None):
                self.pages.append((route['objective_id'],number))
                return {'questions':[{**QUESTION,'id':str(n),'url':f'https://zujuan.xkw.com/13q{n}.html','body_html':f'<p>离线不同情境{n}</p>'} for n in range(12,17)],'next_url':None}
            def materialize(self,q,*args):
                if q['id']=='16' and not self.failed:self.failed=True;raise NeedAction('needs_network','离线模拟第五题中断')
                self.reads.append(q['id']);return super().materialize(q,*args)
        bank=FailingBank();m=self.manager(model=model,bank=bank)
        job=m.create({**REQUEST,'count':5,'minutes':10},background=False)
        self.assertEqual(job['status'],'needs_network',job);self.assertEqual(model.calls['assess'],['12','13','14','15'])
        before=len(bank.pages);result=m.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(model.calls['assess'],['12','13','14','15','16'])
        self.assertEqual(bank.reads.count('12'),1);self.assertEqual(len(bank.pages),before)

    def test_two_goals_receive_their_own_quota(self):
        model=PrecisionModel()
        def plan(*args):
            value=copy.deepcopy(BLUEPRINT);second=copy.deepcopy(value['objectives'][0]);second.update(id='o2',title='正方向判断',concepts=['冲量方向'],search_terms=['冲量方向'])
            second['methods'][0]['id']='m2';value['objectives'].append(second);return value
        model.blueprint=plan
        def assess(plan,qs,*args):
            return [{**FIT,'id':q['id'],'objective_id':'o1' if q['id']=='12' else 'o2','method_ids':['m1' if q['id']=='12' else 'm2'],'duplicate_key':'思维情境'+q['id']} for q in qs]
        model.assess_questions=assess
        class TwoGoalBank(PrecisionBank):
            def search_page(self,route,difficulty,number=1,url=None):
                self.pages.append((route['objective_id'],number));key='12' if route['objective_id']=='o1' else '13'
                return {'questions':[{**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>不同目标离线题{key}</p>'}],'next_url':None}
        m=self.manager(model=model,bank=TwoGoalBank());job=m.create({**REQUEST,'count':2,'minutes':10},background=False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual({x['objective_id'] for x in job['precision_report']['question_checks']},{'o1','o2'})

    def test_changed_review_cache_cannot_bypass_method_validation(self):
        exporter=Mock(side_effect=[NeedAction('official_export_failed','离线下载中断'),{}])
        m=self.manager(exporter=exporter);job=m.create(REQUEST,background=False)
        path=m.store.directory(job['id'])/'precision'/'stages'/'逐题适配.json'
        value=json.loads(path.read_text('utf-8'));value['data']['12']['fit']['method_ids']=['unlearned']
        path.write_text(json.dumps(value,ensure_ascii=False),'utf-8')
        result=m.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(self.model.calls['assess'],['12','12'])


if __name__=='__main__':unittest.main()
