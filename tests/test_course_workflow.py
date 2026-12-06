"""分步组卷与返回修改的离线验收，不访问模型或真实题库。"""
import contextlib
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from awe.course_core import CourseRequest, NeedAction, request_dict
from awe.course_jobs import CourseJobs
from awe.course_workflow import configure, reopen_settings, clone_course, choose_search, search_state
from awe.course_existing import existing_plan
from test_course_jobs import REQUEST, offline_exporter
from test_course_precision import MATERIAL, BLUEPRINT
from test_course_precision_jobs import PrecisionModel, PrecisionBank


class GuidedWorkflowTests(unittest.TestCase):
    def test_continue_is_rejected_when_no_observed_pages_remain(self):
        from awe.course_search import CATALOG_PAGINATION_VERSION
        job=self.empty_search()
        job=self.manager.store.update(job['id'],search_availability={'has_more':False,'remaining_routes':0,
            'reason':'已映射入口没有剩余分页','pagination_version':CATALOG_PAGINATION_VERSION})
        state=search_state(job);self.assertFalse(state['can_continue'])
        before=self.bank.search_page.call_count;rounds=job['search_rounds_completed']
        with self.assertRaisesRegex(ValueError,'没有剩余分页'):
            choose_search(self.manager,job['id'],'continue',state['revision'],False)
        self.assertEqual(self.bank.search_page.call_count,before)
        self.assertEqual(self.manager.store.get(job['id'])['search_rounds_completed'],rounds)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.model=PrecisionModel()
        self.model.analyze=Mock(return_value={'title':'离线分步课程','prefix':'gzwl','subject':'物理','stage':'高中',
            'summary':'离线材料用于验证分步流程','topics':['动量定理','拓展内容'],'keywords':['动量定理']})
        self.extractor=Mock(return_value=copy.deepcopy(MATERIAL))
        self.browser=Mock(side_effect=lambda:contextlib.nullcontext(object()))
        self.bank=PrecisionBank()
        self.exporter=Mock(side_effect=offline_exporter)
        self.manager=CourseJobs(root=self.root/'jobs',output=self.root/'out',model_factory=lambda:self.model,
            extractor=self.extractor,browser_factory=self.browser,bank_factory=lambda *args:self.bank,official_exporter=self.exporter)
        self.body={'workflow':'guided','url':REQUEST['url'],'submission_id':'a'*32,'course_notes':'只复习课堂基础内容'}

    def tearDown(self):
        self.manager.close();self.temp.cleanup()

    def create(self):return self.manager.create(self.body,background=False)

    def settings(self,job,**changes):
        return configure(self.manager,job['id'],{'count':1,'difficulty':'中等','minutes':1,'time_limit':False,
            'question_types':['单选题'],'scope_topics':['动量定理'],'requirements':'少做复杂计算',**changes},job['settings_revision'],background=False)

    def approve(self,job):
        return self.manager.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':1,'question_types':['单选题'],'focus':'方向判断'}]},job['blueprint_key'],background=False)

    def test_analysis_stops_before_planning_or_opening_question_bank(self):
        job=self.create()
        self.assertEqual(job['status'],'needs_settings',job)
        self.assertEqual(self.model.calls['plan'],0);self.browser.assert_not_called();self.exporter.assert_not_called()
        self.assertEqual(self.model.analyze.call_args.kwargs['requirements'],self.body['course_notes'])
        self.assertEqual(self.manager.resume(job['id'],False)['status'],'needs_settings')
        self.assertEqual(self.extractor.call_count,1)

    def test_settings_plan_and_confirmation_are_separate_and_reuse_analysis(self):
        job=self.settings(self.create())
        self.assertEqual(job['status'],'needs_blueprint',job);self.browser.assert_not_called()
        self.assertEqual(job['request']['excluded_topics'],['拓展内容'])
        self.assertIn('拓展内容',job['blueprint']['excluded_topics'])
        result=self.approve(job)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['estimated_minutes'],3)  # The unused one-minute value is not a limit.
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)
        self.assertEqual(result['course_analysis']['topics'],['动量定理','拓展内容'])

    def test_reopening_and_changing_preferences_does_not_repeat_course_analysis(self):
        planned=self.settings(self.create())
        waiting=reopen_settings(self.manager,planned['id'])
        result=self.settings(waiting,requirements='侧重基础辨析',student_level='foundation')
        self.assertEqual(result['status'],'needs_blueprint',result)
        self.assertEqual(result['request']['requirements'],'侧重基础辨析')
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)
        self.browser.assert_not_called()

    def test_submissions_are_idempotent_even_after_task_has_moved_to_settings(self):
        first=self.create();second=self.create()
        self.assertEqual(first['id'],second['id']);self.assertEqual(self.extractor.call_count,1)
        with self.assertRaises(ValueError):self.manager.create({**self.body,'course_notes':'材料已改变'},False)

    def test_combined_material_input_preserves_episode_notes_and_submission_identity(self):
        value={'workflow':'guided','submission_id':'c'*32,
            'course_input':REQUEST['url']+'\n\n只复习课堂基础内容。'}
        first=self.manager.create(value,False)
        self.assertEqual(first['status'],'needs_settings',first)
        self.assertEqual(first['request']['url'],REQUEST['url'])
        self.assertEqual(first['course_notes'],'只复习课堂基础内容。')
        self.assertEqual(self.model.analyze.call_args.kwargs['requirements'],'只复习课堂基础内容。')
        self.assertEqual(self.extractor.call_args.args[0],REQUEST['url'])
        self.assertEqual(self.manager.create(value,False)['id'],first['id'])
        with self.assertRaises(ValueError):self.manager.create({**value,'course_input':REQUEST['url']+'\n改了说明'},False)
        self.assertEqual(self.extractor.call_count,1)

    def test_combined_material_input_validates_single_episode_and_does_not_create_invalid_jobs(self):
        invalid=[None,42,'','只有说明，没有链接','https://example.com/video',
            REQUEST['url']+'\nhttps://www.bilibili.com/video/BV1BDKA64E8L/?p=3',
            REQUEST['url']+'\n'+'字'*2001,'字'*6001]
        for text in invalid:
            with self.subTest(text_type=type(text).__name__),self.assertRaises(ValueError):
                self.manager.create({'workflow':'guided','submission_id':'c'*32,'course_input':text},False)
        self.assertEqual(self.manager.store.recent(),[])
        self.model.analyze.assert_not_called();self.extractor.assert_not_called()

    def test_share_text_parsing_and_legacy_material_fields_remain_compatible(self):
        from awe.course_workflow import material_input
        self.assertEqual(material_input({'course_input':'https://b23.tv/offline。\n只考前半段。'}),
            ('https://b23.tv/offline','只考前半段。'))
        url,notes=material_input({'course_input':'【动量定理分享】\n'+REQUEST['url']+'\n只复习基础。'})
        self.assertEqual(url,REQUEST['url']);self.assertIn('【动量定理分享】',notes);self.assertIn('只复习基础。',notes)
        self.assertEqual(material_input({'url':REQUEST['url'],'course_notes':'原说明'}),(REQUEST['url'],'原说明'))
        with self.assertRaises(ValueError):material_input({'course_input':REQUEST['url'],'course_notes':'冲突说明'})

    def test_invalid_scope_and_stale_form_cannot_change_settings(self):
        job=self.create()
        for scope in ([],['视频未分析的新知识']):
            with self.subTest(scope=scope),self.assertRaises(ValueError):self.settings(job,scope_topics=scope)
        with self.assertRaises(NeedAction):configure(self.manager,job['id'],{},'stale',False)
        self.assertEqual(self.manager.store.get(job['id'])['status'],'needs_settings')
        self.assertEqual(self.settings(job)['status'],'needs_blueprint')
        with self.assertRaises(NeedAction):self.settings(job)

    def test_completed_course_can_be_cloned_without_overwriting_export_or_calling_model(self):
        finished=self.approve(self.settings(self.create()))
        before=copy.deepcopy(finished)
        duplicate=clone_course(self.manager,finished['id'])
        self.assertNotEqual(duplicate['id'],finished['id']);self.assertEqual(duplicate['status'],'needs_settings')
        self.assertEqual(self.manager.store.get(finished['id']),before)
        self.assertEqual(duplicate['course_analysis']['topics'],['动量定理','拓展内容'])
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)
        self.assertEqual(self.settings(duplicate)['status'],'needs_blueprint')
        self.assertEqual(self.model.analyze.call_count,1)

    def test_reference_purpose_reaches_analysis_but_does_not_change_uploaded_original(self):
        from awe.course_references import ReferenceStore
        store=ReferenceStore(self.root/'references');self.manager.reference_store=store
        try:
            reference=store.upload('离线参考样卷.txt','仅用于离线测试：参考单选题题型，不扩展知识范围。'.encode(),False)
            self.body.update(reference_ids=[reference['id']],reference_purposes={reference['id']:'sample'})
            job=self.create()
            self.assertEqual(job['status'],'needs_settings')
            self.assertEqual(self.model.analyze.call_args.kwargs['references'][0]['purpose'],'sample')
            self.assertEqual(job['references'][0]['purpose'],'sample')
            self.assertNotIn('purpose',store.snapshot([reference['id']])[0])
        finally:store.close()

    def test_legacy_cache_keys_and_time_limits_remain_compatible(self):
        old=CourseRequest.from_dict(REQUEST)
        self.assertTrue(old.time_limit)
        self.assertEqual(request_dict(old),{**REQUEST,'difficulty':'适中','requirements':''})
        for change in ({'time_limit':'false'},{'reference_purposes':{'b'*32:'sample'}},{'question_types':'单选题'},{'student_level':'unknown'}):
            with self.subTest(change=change),self.assertRaises(ValueError):CourseRequest.from_dict({**REQUEST,**change})

    def test_unlimited_paper_title_does_not_claim_a_time_limit(self):
        from awe.course_official import paper_title
        self.assertIn('限时5分钟',paper_title({},CourseRequest.from_dict(REQUEST)))
        self.assertNotIn('限时',paper_title({},CourseRequest.from_dict({**REQUEST,'time_limit':False})))

    def test_program_rejects_plan_that_ignores_excluded_topics_or_question_types(self):
        from awe.course_precision import validate_blueprint,evidence_sources
        request=CourseRequest.from_dict({**REQUEST,'question_types':['多选题'],'excluded_topics':['动量定理']})
        with self.assertRaises(ValueError):validate_blueprint(copy.deepcopy(BLUEPRINT),evidence_sources(MATERIAL),request)
        request=CourseRequest.from_dict({**REQUEST,'question_types':['多选题']})
        with self.assertRaises(ValueError):validate_blueprint(copy.deepcopy(BLUEPRINT),evidence_sources(MATERIAL),request)

    def test_changing_question_count_replans_without_retranscribing(self):
        first=self.settings(self.create())
        def plan(analysis,sources,request,references):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=request.count;return value
        self.model.blueprint=Mock(side_effect=plan)
        second=self.settings(reopen_settings(self.manager,first['id']),count=2)
        self.assertEqual(second['status'],'needs_blueprint',second)
        self.assertEqual(second['blueprint']['objectives'][0]['target_count'],2)
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)

    def empty_search(self):
        self.bank.search_page=Mock(return_value={'questions':[],'next_url':'https://zujuan.xkw.com/gzwl/zsd42421/d2p2/'})
        return self.approve(self.settings(self.create()))

    def test_shortage_waits_after_one_round_and_generic_resume_cannot_bypass_choice(self):
        job=self.empty_search()
        self.assertEqual(job['status'],'needs_search_decision',job)
        self.assertEqual(job['search_rounds_completed'],1)
        self.assertEqual({call.args[2] for call in self.bank.search_page.call_args_list},{1})
        self.assertIn('累计取得0道候选，已核验0道，初步适配0道',job['message'])
        self.assertIn('单过程平均作用力还缺1题',job['message'])
        before=self.bank.search_page.call_count
        self.assertEqual(self.manager.resume(job['id'],False),job)
        self.assertEqual(self.bank.search_page.call_count,before)
        self.exporter.assert_not_called()

    def test_pause_preserves_progress_and_continue_grants_only_one_new_round(self):
        self.model.assess_questions=Mock(side_effect=lambda plan,questions,*args:[
            {'id':q['id'],'eligible':False,'reason':'涉及未教方法'} for q in questions])
        job=self.approve(self.settings(self.create()))
        self.assertEqual(job['status'],'needs_search_decision',job)
        saved={path:path.read_bytes() for path in (self.manager.store.directory(job['id'])/'precision'/'stages').glob('*.json')}
        before=list(self.bank.pages)
        paused=choose_search(self.manager,job['id'],'pause',search_state(job)['revision'],False)
        self.assertEqual(paused['status'],'search_paused')
        self.assertEqual(paused['precision_progress'],job['precision_progress'])
        self.assertEqual(self.manager.resume(job['id'],False),paused)
        self.assertEqual(self.bank.pages,before)
        for path,value in saved.items():self.assertEqual(path.read_bytes(),value)
        result=choose_search(self.manager,job['id'],'continue',search_state(paused)['revision'],False)
        self.assertEqual(result['status'],'needs_search_decision',result)
        self.assertEqual(result['search_rounds_completed'],2)
        self.assertEqual({number for _,number in self.bank.pages[len(before):]},{2})
        self.assertEqual(self.model.assess_questions.call_count,1)
        self.assertEqual(self.extractor.call_count,1);self.exporter.assert_not_called()

    def test_stale_choices_and_candidate_cap_do_not_start_search(self):
        job=self.empty_search();before=self.bank.search_page.call_count
        revision=search_state(job)['revision']
        paused=choose_search(self.manager,job['id'],'pause',revision,False)
        with self.assertRaises(NeedAction):choose_search(self.manager,job['id'],'continue',revision,False)
        capped=self.manager.store.update(job['id'],precision_progress={**paused['precision_progress'],'candidates':240})
        self.assertFalse(search_state(capped)['can_continue'])
        with self.assertRaises(ValueError):choose_search(self.manager,job['id'],'continue',search_state(capped)['revision'],False)
        self.assertEqual(self.bank.search_page.call_count,before)

    def test_old_shortage_displays_choice_without_changing_stored_job(self):
        from awe.course_web import public_job
        job=self.empty_search()
        old=self.manager.store.update(job['id'],status='insufficient_questions',search_rounds_completed=None,
            precision_progress={**job['precision_progress'],'round':3})
        before=copy.deepcopy(old);view=public_job(old)
        self.assertEqual(view['status'],'needs_search_decision')
        self.assertEqual(view['search_choice']['round'],3)
        self.assertEqual(old,before);self.assertEqual(self.manager.store.get(job['id']),before)
        self.assertEqual(self.manager.resume(job['id'],False),before)
        result=choose_search(self.manager,job['id'],'continue',view['search_choice']['revision'],False)
        self.assertEqual(result['search_rounds_completed'],4)
        # 轮次标签可以继承为第4轮，实际入口只读过第一页时须从第二页补搜。
        self.assertEqual({call.args[2] for call in self.bank.search_page.call_args_list},{1,2})

    def test_interrupted_after_saving_round_cannot_search_an_unauthorized_round(self):
        job=self.empty_search();before=self.bank.search_page.call_count
        self.manager.store.update(job['id'],status='interrupted')
        result=self.manager.resume(job['id'],False)
        self.assertEqual(result['status'],'needs_search_decision',result)
        self.assertEqual(self.bank.search_page.call_count,before)

    def shortage_with_one_valid_question(self):
        def plan(analysis,sources,request,references):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=request.count;return value
        self.model.blueprint=Mock(side_effect=plan)
        job=self.settings(self.create(),count=2)
        result=self.manager.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':2,
            'question_types':['单选题'],'focus':'方向判断'}]},job['blueprint_key'],False)
        self.assertEqual(result['status'],'needs_search_decision',result)
        return result

    def generate_existing(self,job):
        plan=existing_plan(job,self.manager.store.directory(job['id']))
        return choose_search(self.manager,job['id'],'generate',search_state(job)['revision'],False,
            generation_revision=plan['revision'])

    def test_paused_task_can_generate_fewer_verified_questions_without_search_or_reanalysis(self):
        job=self.shortage_with_one_valid_question()
        job=choose_search(self.manager,job['id'],'pause',search_state(job)['revision'],False)
        before=list(self.bank.pages)
        plan=existing_plan(job,self.manager.store.directory(job['id']))
        self.assertEqual(plan['count'],1);self.assertIn('原定2题',plan['notice'])
        result=self.generate_existing(job)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(self.bank.pages,before);self.assertEqual(self.extractor.call_count,1)
        self.assertEqual(self.model.calls['assemble'],0);self.assertEqual(self.model.calls['audit'],1)
        self.assertEqual(self.exporter.call_args.args[3].count,1)
        self.assertEqual(result['request']['count'],2);self.assertEqual(result['blueprint']['objectives'][0]['target_count'],2)
        self.assertEqual(result['generated_count'],1)
        self.assertEqual(result['precision_report']['existing_generation']['requested_count'],2)
        self.assertEqual(result['precision_report']['existing_generation']['coverage_changes'][0]['actual'],1)

    def test_full_count_generation_rejection_keeps_total_and_resumes_accepted_allocation(self):
        from test_course_jobs import QUESTION
        from test_course_precision import FIT
        def plan(*args):
            value=copy.deepcopy(BLUEPRINT);second=copy.deepcopy(value['objectives'][0])
            second.update(id='o2',title='第二考点');second['methods'][0]['id']='m2'
            value['objectives'].append(second);return value
        self.model.blueprint=Mock(side_effect=plan)
        self.model.assess_questions=Mock(side_effect=lambda blueprint,questions,*args:[
            {**FIT,'id':q['id'],'duplicate_key':'独立情境'+q['id']} for q in questions])
        self.bank.search_page=Mock(return_value={'questions':[
            {**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>不同题干{key}</p>'}
            for key in ('12','13')],'next_url':'https://zujuan.xkw.com/gzwl/zsd42421/d2p2/'})
        job=self.settings(self.create(),count=2)
        job=self.manager.approve_blueprint(job['id'],{'objectives':[
            {'id':key,'target_count':1,'question_types':['单选题'],'focus':'方向判断'} for key in ('o1','o2')]},job['blueprint_key'],False)
        self.assertEqual(job['status'],'needs_search_decision',job)
        before=self.bank.search_page.call_count
        offer=existing_plan(job,self.manager.store.directory(job['id']))
        self.assertEqual(offer['count'],2)
        self.assertEqual([x['target_count'] for x in offer['blueprint']['objectives']],[2,0])
        self.assertEqual(len(offer['coverage_changes']),2)
        self.model.audit_paper=Mock(return_value={'approved':False,'feedback':'题12存在重复，补齐原总题数',
            'duplicate_ids':['12'],'out_of_scope_ids':[],'incomplete_ids':[]})
        result=self.generate_existing(job)
        self.assertEqual(result['status'],'needs_search_decision',result)
        self.assertEqual(result['request']['count'],2)
        self.assertEqual(result['accepted_primary_allocation'],{'o1':2,'o2':0})
        self.assertIsNone(result['existing_generation']);self.exporter.assert_not_called()
        self.assertEqual(result['precision_progress']['eligible'],1)
        self.bank.search_page=Mock(return_value={'questions':[
            {**QUESTION,'id':'14','url':'https://zujuan.xkw.com/13q14.html','body_html':'<p>全新情境14</p>'}],'next_url':None})
        self.model.audit_paper=Mock(return_value={'approved':True,'feedback':'补齐后符合要求',
            'duplicate_ids':[],'out_of_scope_ids':[],'incomplete_ids':[]})
        result=choose_search(self.manager,job['id'],'continue',search_state(result)['revision'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(set(result['precision_report']['selected_ids']),{'13','14'})
        self.assertEqual(self.exporter.call_args.args[3].count,2)

    def test_generation_can_redistribute_existing_questions_while_preserving_total(self):
        from test_course_jobs import QUESTION
        from test_course_precision import FIT
        def plan(*args):
            value=copy.deepcopy(BLUEPRINT);second=copy.deepcopy(value['objectives'][0])
            second.update(id='o2',title='第二考点');second['methods'][0]['id']='m2'
            value['objectives'].append(second);return value
        self.model.blueprint=Mock(side_effect=plan)
        self.model.assess_questions=Mock(side_effect=lambda blueprint,questions,*args:[
            {**FIT,'id':q['id'],'duplicate_key':'独立情境'+q['id']} for q in questions])
        self.bank.search_page=Mock(return_value={'questions':[
            {**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>不同题干{key}</p>'}
            for key in ('12','13')],'next_url':None})
        job=self.settings(self.create(),count=2)
        job=self.manager.approve_blueprint(job['id'],{'objectives':[
            {'id':key,'target_count':1,'question_types':['单选题'],'focus':'方向判断'} for key in ('o1','o2')]},job['blueprint_key'],False)
        self.assertEqual(job['status'],'needs_search_decision',job)
        before=self.bank.search_page.call_count
        offer=existing_plan(job,self.manager.store.directory(job['id']))
        self.assertEqual(offer['count'],2)
        self.assertEqual([x['target_count'] for x in offer['blueprint']['objectives']],[2,0])
        self.assertEqual(len(offer['coverage_changes']),2)
        result=self.generate_existing(job)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(result['generated_count'],2)
        self.assertEqual(self.bank.search_page.call_count,before)
        self.assertEqual([x['target_count'] for x in result['blueprint']['objectives']],[1,1])

    def test_generation_rejects_empty_pool_stale_offer_and_changed_verified_content(self):
        from awe.course_resume import StageMemo
        job=self.empty_search();plan=existing_plan(job,self.manager.store.directory(job['id']))
        self.assertEqual(plan['count'],0)
        with self.assertRaises(ValueError):self.generate_existing(job)
        self.body['submission_id']='c'*32
        self.bank=PrecisionBank()
        job=self.shortage_with_one_valid_question();root=self.manager.store.directory(job['id'])
        plan=existing_plan(job,root)
        with self.assertRaises(NeedAction):choose_search(self.manager,job['id'],'generate',search_state(job)['revision'],False,generation_revision='old')
        memo=StageMemo(root/'precision'/'stages',plan['source_key']);verified=memo.read('原题核验.json',{})
        verified['12']['question']['body_html']='<p>被修改的原题</p>';memo.save('原题核验.json',verified)
        self.assertEqual(existing_plan(job,root)['count'],0)
        with self.assertRaises(NeedAction):choose_search(self.manager,job['id'],'generate',search_state(job)['revision'],False,generation_revision=plan['revision'])
        self.exporter.assert_not_called()

    def test_existing_generation_download_retry_reuses_audit_and_never_resumes_search(self):
        job=self.shortage_with_one_valid_question();before=list(self.bank.pages)
        self.exporter.side_effect=NeedAction('official_export_failed','离线下载失败')
        failed=self.generate_existing(job)
        self.assertEqual(failed['status'],'official_export_failed',failed)
        self.assertEqual(self.model.calls['audit'],1)
        self.exporter.side_effect=offline_exporter
        result=self.manager.resume(job['id'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(self.model.calls['audit'],1);self.assertEqual(self.bank.pages,before)

    def test_existing_generation_still_requires_paper_audit(self):
        job=self.shortage_with_one_valid_question();before=list(self.bank.pages)
        self.model.audit_paper=Mock(return_value={'approved':False,'feedback':'离线复核发现重复情境',
            'duplicate_ids':['12'],'out_of_scope_ids':[]})
        result=self.generate_existing(job)
        self.assertEqual(result['status'],'requirements_unmet',result)
        self.assertEqual(self.bank.pages,before);self.exporter.assert_not_called()

    def test_existing_generation_repairs_bad_audit_format_and_resumes_only_the_audit(self):
        job=self.shortage_with_one_valid_question();before=list(self.bank.pages)
        bad={'approved':False,'feedback':'离线模型误用了不属于当前试卷的题号',
            'duplicate_ids':[99999999],'out_of_scope_ids':[]}
        self.model.audit_paper=Mock(return_value=bad)
        failed=self.generate_existing(job)
        self.assertEqual(failed['status'],'selection_invalid',failed)
        self.assertEqual(self.model.audit_paper.call_count,3);self.exporter.assert_not_called()
        self.assertIn('duplicate_ids',failed['message'])
        self.model.audit_paper.return_value={'approved':True,'feedback':'离线重新检查后通过',
            'duplicate_ids':[],'out_of_scope_ids':[]}
        self.bank.search_page=Mock(side_effect=AssertionError('复核纠错不得继续找题'))
        result=self.manager.resume(job['id'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(self.model.audit_paper.call_count,4)
        context=self.model.audit_paper.call_args.args[0]
        self.assertEqual(context['paper_audit_draft'],bad)
        self.assertEqual(context['paper_audit_allowed_ids'],['12'])
        self.assertEqual(self.bank.pages,before);self.bank.search_page.assert_not_called()
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)

    def test_existing_generation_excludes_bad_questions_and_exports_remaining_without_search(self):
        from test_course_jobs import QUESTION
        from test_course_precision import FIT
        def blueprint(analysis,sources,request,references):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=request.count;return value
        self.model.blueprint=Mock(side_effect=blueprint)
        self.model.assess_questions=Mock(side_effect=lambda plan,questions,*args:[
            {**FIT,'id':q['id'],'duplicate_key':'独立情境'+q['id']} for q in questions])
        self.bank.search_page=Mock(return_value={'questions':[
            {**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>不同题干{key}</p>'}
            for key in ('12','13')],'next_url':None})
        job=self.settings(self.create(),count=3)
        job=self.manager.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':3,
            'question_types':['单选题'],'focus':'方向判断'}]},job['blueprint_key'],False)
        self.model.audit_paper=Mock(side_effect=[
            {'approved':False,'feedback':'题12涉及未教方法，剔除后保留其余题目','duplicate_ids':[],'out_of_scope_ids':[12]},
            {'approved':True,'feedback':'剩余题目符合要求','duplicate_ids':[],'out_of_scope_ids':[]}])
        before=self.bank.search_page.call_count
        self.exporter.side_effect=NeedAction('official_export_failed','离线下载失败')
        failed=self.generate_existing(job)
        self.assertEqual(failed['status'],'official_export_failed',failed)
        self.assertEqual(self.exporter.call_args.args[1][0]['id'],'13')
        self.assertEqual(self.exporter.call_args.args[3].count,1)
        self.exporter.side_effect=offline_exporter
        result=self.manager.resume(job['id'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['generated_count'],1)
        self.assertEqual(result['precision_report']['selected_ids'],['13'])
        self.assertIn('12',result['precision_report']['existing_generation']['excluded_questions'])
        self.assertIn('剔除1道',result['message'])
        self.assertEqual(self.model.audit_paper.call_count,2)
        self.assertEqual(self.bank.search_page.call_count,before)


if __name__=='__main__':unittest.main()
