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
    def plan_retrieval(self,plan,analysis,options,feedback=''):
        return {'targets':[{'objective_id':g['id'],'node_ids':[row['node_id'] for row in options[:3]],'reason':'离线替身映射真实目录节点'} for g in plan['objectives'] if g['target_count']]}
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
    def guidance(self):return {'version':2,'documents':[],'source':'offline_fixture'}
    def search_page(self,route,difficulty,number=1,url=None):
        self.pages.append((route['objective_id'],number))
        return {'questions':[dict(QUESTION)],'next_url':route['url'].rstrip('/')+'/d2p2/' if number==1 else None}
    def snapshot(self,q,*args):return {**q,'answer_verified':False}
    def describe(self,qs,*args):return qs
    def materialize(self,q,*args):return {**q,'answer_verified':True}
    def describe_answer(self,q):return {**q,'answer_text':'官方解析依据动量定理列式，得到平均作用力。'}


class PrecisionJobsTests(unittest.TestCase):
    def test_unmatched_official_node_stops_before_search_without_keyword_fallback(self):
        model=PrecisionModel();model.plan_retrieval=Mock(return_value={'targets':[
            {'objective_id':'o1','matched':False,'node_ids':[],'reason':'真实目录没有合适的课内节点'}]})
        manager=self.manager(model=model);result=manager.create(REQUEST,False)
        self.assertEqual(result['status'],'needs_catalog_mapping',result)
        self.assertFalse(self.bank.pages);self.assertTrue(result['retrieval_report']['mapping_gaps'])
        self.assertEqual(result['retrieval_report']['routes'],[])

    def test_pipeline_maps_only_active_goals_and_never_plans_stem_keywords(self):
        class HybridModel(PrecisionModel):
            def __init__(self):super().__init__();self.inputs=[]
            def plan_retrieval(self,plan,analysis,options,feedback):
                self.inputs.append(('directory',[g['id'] for g in plan['objectives']]))
                return {'targets':[{'objective_id':g['id'],'node_ids':[options[0]['node_id']],'reason':'对应真实应用分类'} for g in plan['objectives']]}
            def plan_stem_retrieval(self,plan,analysis,examples,feedback):
                raise AssertionError('不得生成题干关键词')
        model=HybridModel();manager=self.manager(model=model)
        result=manager.create(REQUEST,False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['retrieval_report']['mapping_mode'],'official_nodes_only')
        routes=result['retrieval_report']['routes']
        self.assertEqual({x['query_basis'] for x in routes},{'官方分类'})
        self.assertTrue(all(x['kind']!='关键词' for x in routes))
        self.assertTrue(all(ids==['o1'] for _,ids in model.inputs))

    def test_two_question_model_saves_first_pair_before_later_image_failure(self):
        class PairModel(PrecisionModel):
            review_batch_size=2
            def blueprint(self,*args):
                value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=4;return value
            def assess_questions(self,plan,questions,*args):
                return [{**x,'duplicate_key':'不同情境'+x['id']} for x in super().assess_questions(plan,questions,*args)]
        class PairBank(PrecisionBank):
            def __init__(self):super().__init__();self.failed=False
            def search_page(self,*args):
                self.pages.append('source')
                return {'questions':[{**QUESTION,'id':str(n),'body_html':f'<p>不同题干{n}</p>',
                    'url':f'https://zujuan.xkw.com/13q{n}.html'} for n in range(12,16)],'next_url':None}
            def materialize(self,question,*args):
                if question['id']=='14' and not self.failed:
                    self.failed=True;raise NeedAction('needs_network','第三题原图临时失败')
                return super().materialize(question,*args)
        model=PairModel();bank=PairBank();manager=self.manager(model=model,bank=bank)
        job=manager.create({**REQUEST,'count':4,'minutes':20},False)
        self.assertEqual(job['status'],'needs_network',job);self.assertEqual(model.calls['assess'],['12','13'])
        resumed=manager.resume(job['id'],False)
        self.assertEqual(resumed['status'],'completed',resumed)
        self.assertEqual(model.calls['assess'],['12','13','14','15'])

    def test_semantic_catalog_mapping_is_used_cached_and_invalid_nodes_block_search(self):
        class SemanticModel(PrecisionModel):
            def __init__(self):super().__init__();self.mapping_calls=0;self.invalid=False
            def plan_retrieval(self,plan,analysis,options,feedback):
                self.mapping_calls+=1
                return {'targets':[{'objective_id':goal['id'],'node_ids':['unlisted' if self.invalid else options[0]['node_id']],
                    'reason':'对应课程中已教动量定理的官方分类'} for goal in plan['objectives'] if goal['target_count']]}
        model=SemanticModel();manager=self.manager(model=model)
        result=manager.create(REQUEST,False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(model.mapping_calls,1)
        report=result['retrieval_report'];self.assertEqual(report['mapping_mode'],'official_nodes_only')
        self.assertTrue(report['official_guidance']);self.assertIn('mapping_reason',report['routes'][0])
        self.reset_final_and_reviews(manager,result['id'])
        resumed=manager.resume(result['id'],False)
        self.assertEqual(resumed['status'],'completed',resumed);self.assertEqual(model.mapping_calls,1)
        bad=SemanticModel();bad.invalid=True;other=self.manager(model=bad)
        failed=other.create(REQUEST,False)
        self.assertEqual(failed['status'],'selection_invalid',failed)
        self.assertEqual(bad.mapping_calls,2);self.assertEqual(self.bank.pages,[])

    def test_blocked_answer_images_are_invalidated_together_and_retry_reads_new_source(self):
        import hashlib
        from PIL import Image
        path=self.root/'denial.png';Image.new('RGB',(30,10),'white').save(path)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        class BlockedBank(PrecisionBank):
            def __init__(self):super().__init__();self.blocked=True
            def search_page(self,*args):
                self.pages.append('source')
                return {'questions':[{**QUESTION,'id':key,'answer_html':'<div><img src="media/denial.png"></div>',
                    'media':{'media/denial.png':str(path)}} for key in ('12','13')],'next_url':None}
            def describe(self,questions,*args):
                if self.blocked:
                    error=NeedAction('needs_network','官网返回访问过于频繁提示')
                    error.source_blocked=True;error.source_sha256=digest;raise error
                return questions
        bank=BlockedBank();model=PrecisionModel();manager=self.manager(model=model,bank=bank)
        first=manager.create(REQUEST,False)
        self.assertEqual(first['status'],'needs_network',first)
        self.assertEqual(first['source_read_issue']['affected_candidates'],2)
        self.assertEqual(model.calls['assess'],[])
        root=manager.store.directory(first['id'])/'precision/stages'
        self.assertEqual(json.loads((root/'候选原题.json').read_text('utf-8'))['data'],{})
        self.assertEqual(json.loads((root/'原题核验.json').read_text('utf-8'))['data'],{})
        bank.blocked=False;result=manager.resume(first['id'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertGreaterEqual(len(bank.pages),2)

    def test_small_batch_can_finish_with_full_audit_before_remaining_routes(self):
        class BatchBank(PrecisionBank):
            def search_page(self,route,*args):
                self.pages.append(route['objective_id'])
                return {'questions':[{**QUESTION,'id':str(index),'url':f'https://zujuan.xkw.com/13q{index}.html',
                    'body_html':f'<p>离线动量计算题 {index}</p>','text':f'离线动量计算题 {index}'} for index in range(10,18)],'next_url':None}
        model=PrecisionModel();plan=copy.deepcopy(BLUEPRINT);plan['objectives'][0]['target_count']=4
        other=copy.deepcopy(plan['objectives'][0]);other['id']='o2';other['methods'][0]['id']='m2';plan['objectives'].append(other)
        model.blueprint=Mock(return_value=plan)
        def assess(plan,questions,*args):
            model.calls['assess'] += [q['id'] for q in questions]
            return [{**FIT,'id':q['id'],'objective_id':'o1' if int(q['id'])%2==0 else 'o2',
                'method_ids':['m1' if int(q['id'])%2==0 else 'm2'],'duplicate_key':'情境'+q['id']} for q in questions]
        model.assess_questions=assess;bank=BatchBank();manager=self.manager(model=model,bank=bank)
        result=manager.create({**REQUEST,'count':8,'minutes':40},False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(len(bank.pages),1)
        self.assertEqual(len(model.calls['assess']),8)
        self.assertEqual(model.calls['audit'],1)
        self.assertEqual(len(result['precision_report']['selected_ids']),8)
        self.assertTrue(result['precision_report']['paper_audit']['approved'])

    def test_model_quota_arithmetic_is_fixed_without_human_resume_or_extra_model_calls(self):
        model=PrecisionModel();value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=2
        model.blueprint=Mock(return_value=value)
        manager=self.manager(model=model);result=manager.create(REQUEST,background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['blueprint']['objectives'][0]['target_count'],1)
        self.assertEqual(result['blueprint_allocation']['model_total'],2)
        model.blueprint.assert_called_once()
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
        self.assertEqual(job['material_context_version'],1)
        self.assertFalse(job['material_review']['visual_model_used'])
        self.assertIn('evidence_support',job['blueprint']['objectives'][0])

    def reset_final_and_reviews(self,manager,identity):
        root=manager.store.directory(identity)
        for path in (root/'precision/stages/成品.json',root/'已核验原题.json',root/'选题估时.json'):path.unlink(missing_ok=True)
        for name in ('原题核验.json','逐题适配.json','逐题核验草稿.json'):
            path=root/'precision/stages'/name
            if path.exists():
                value=json.loads(path.read_text('utf-8'));value['data']={};path.write_text(json.dumps(value,ensure_ascii=False),'utf-8')
        manager.store.update(identity,status='task_paused',files={},export_source=None)

    def test_cached_unreviewed_candidates_are_strictly_checked_before_browser_or_new_search(self):
        events=[];manager=self.manager();first=manager.create(REQUEST,False)
        self.reset_final_and_reviews(manager,first['id'])
        original=self.model.assess_questions
        self.model.assess_questions=Mock(side_effect=lambda *args:(events.append('strict-review'),original(*args))[1])
        self.bank.catalog=Mock(side_effect=AssertionError('cache review must not reread catalog'))
        self.bank.search_page=Mock(side_effect=AssertionError('enough cached questions must not search'))
        self.browser.side_effect=lambda:(events.append('open-for-export'),contextlib.nullcontext(object()))[1]
        result=manager.resume(first['id'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(events,['strict-review','open-for-export'])
        self.bank.search_page.assert_not_called();self.bank.catalog.assert_not_called()
        self.assertEqual(result['precision_report']['selected_ids'],['12'])
        self.assertTrue(result['precision_report']['paper_audit']['approved'])

    def test_cached_question_rejected_by_same_quality_rules_is_replaced_through_official_search(self):
        events=[];manager=self.manager();first=manager.create(REQUEST,False)
        self.reset_final_and_reviews(manager,first['id'])
        root=manager.store.directory(first['id'])
        path=root/'precision/stages/检索页进度.json';value=json.loads(path.read_text('utf-8'));value['data']={};path.write_text(json.dumps(value),'utf-8')
        def assess(plan,questions,*args):
            events.extend('review-'+q['id'] for q in questions)
            return [{'id':q['id'],'eligible':False,'reason':'需要课程未教方法，严格排除'} if q['id']=='12' else {**FIT,'id':q['id']} for q in questions]
        self.model.assess_questions=assess
        def search(*args):
            events.append('official-search')
            return {'questions':[{**QUESTION,'id':'13','url':'https://zujuan.xkw.com/13q13.html'}],'next_url':None}
        self.bank.search_page=search
        result=manager.resume(first['id'],False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(events[0],'review-12');self.assertIn('official-search',events)
        self.assertEqual(result['precision_report']['selected_ids'],['13'])
        self.assertTrue(result['precision_report']['paper_audit']['approved'])

    def test_same_official_node_page_is_shared_without_repeating_search_or_snapshot(self):
        from unittest.mock import patch
        class CachedBank(PrecisionBank):
            supports_bounded_search=True
            def search_page(self,*args,**kwargs):
                self.budget=self.new_question_limit
                return {**super().search_page(*args,**kwargs),'unread':False}
        bank=CachedBank();bank.snapshot=Mock(wraps=bank.snapshot)
        routes=[{'id':'official-'+str(index),'objective_id':'o1','kind':'知识点','name':'动量定理',
            'url':'https://zujuan.xkw.com/gzwl/zsd42421/'} for index in range(3)]
        manager=self.manager(bank=bank)
        with patch('awe.course_precision_jobs.mapping_routes',return_value=routes):job=manager.create(REQUEST,False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual(len(bank.pages),1);bank.snapshot.assert_called_once()
        self.assertGreater(bank.budget,4)
        cached=json.loads((manager.store.directory(job['id'])/'precision/stages/访问页缓存.json').read_text('utf-8'))['data']
        self.assertEqual(len(cached),1)

    def test_old_catalog_is_refreshed_without_repeating_analysis_or_question_reviews(self):
        class RejectModel(PrecisionModel):
            def assess_questions(self,plan,questions,*args):
                self.calls['assess'] += [q['id'] for q in questions]
                return [{'id':q['id'],'eligible':False,'reason':'离线替身不符合本课目标'} for q in questions]
        model=RejectModel();manager=self.manager(model=model)
        first=manager.create(REQUEST,False)
        self.assertEqual(first['status'],'insufficient_questions',first)
        root=manager.store.directory(first['id'])
        path=root/'precision/官网目录.json';record=json.loads(path.read_text('utf-8'))
        record['data']['version']=1
        path.write_text(json.dumps(record,ensure_ascii=False),'utf-8')
        preserved={name:(root/'precision/stages'/name).read_bytes() for name in ('候选原题.json','原题核验.json','逐题适配.json')}
        self.bank.catalog=Mock(wraps=self.bank.catalog)
        model.analyze=Mock(side_effect=AssertionError('目录升级不能重新分析课程'))
        result=manager.resume(first['id'],False)
        self.assertEqual(result['status'],'insufficient_questions',result)
        self.bank.catalog.assert_called_once();model.analyze.assert_not_called()
        self.assertEqual(model.calls['assess'],['12'])
        for name,data in preserved.items():self.assertEqual((root/'precision/stages'/name).read_bytes(),data)
        self.assertEqual(json.loads(path.read_text('utf-8'))['data']['version'],2)

    def test_older_precision_job_keeps_its_original_duplicate_frame_reference_on_resume(self):
        from awe.course_core import CourseRequest
        material=copy.deepcopy(MATERIAL);material['frames']*=2
        model=PrecisionModel();plan=copy.deepcopy(BLUEPRINT)
        plan['objectives'][0]['evidence']=[{'source_id':'f2','quote':material['frames'][1]['text']}]
        model.blueprint=Mock(return_value=plan)
        manager=self.manager(model=model);manager.extractor=Mock(return_value=material)
        job=manager.store.create(CourseRequest.from_dict(REQUEST))
        manager.store.update(job['id'],precision_version=1,review_blueprint=True)
        waiting=manager.resume(job['id'],False)
        self.assertEqual(waiting['status'],'needs_blueprint',waiting)
        self.assertNotIn('material_context_version',waiting)
        self.assertEqual(waiting['blueprint']['objectives'][0]['evidence'][0]['source_id'],'f2')
        completed=manager.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':1}]},waiting['blueprint_key'],False)
        self.assertEqual(completed['status'],'completed',completed)
        self.assertEqual(model.blueprint.call_count,1)
        self.assertEqual(manager.extractor.call_count,1)
    def test_optional_goal_review_happens_before_any_browser_or_search(self):
        m=self.manager();job=m.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(job['status'],'needs_blueprint',job);self.browser.assert_not_called();self.assertFalse(self.bank.pages)
        revision=job['blueprint_key']
        result=m.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':1,'focus':'强调方向判断','question_types':['单选题']}]},revision,background=False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(self.model.calls['plan'],1)
        self.assertEqual(result['blueprint']['objectives'][0]['focus'],'强调方向判断')

    def test_plan_retry_receives_previous_draft_and_field_specific_feedback(self):
        bad=copy.deepcopy(BLUEPRINT);bad['objectives'][0]['methods'][0]['name']='长'*121
        model=PrecisionModel();model.blueprint=Mock(side_effect=[bad,copy.deepcopy(BLUEPRINT)])
        manager=self.manager(model=model)
        job=manager.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(job['status'],'needs_blueprint',job)
        self.assertEqual(model.blueprint.call_count,2)
        retry=model.blueprint.call_args_list[1].args[0]
        self.assertEqual(retry['blueprint_draft'],bad)
        self.assertIn('第1个目标的第1个方法名称为121字',retry['blueprint_feedback'])
        self.browser.assert_not_called()

    def test_failed_plan_draft_survives_resume_without_repeating_course_analysis(self):
        bad=copy.deepcopy(BLUEPRINT);bad['objectives'][0]['methods'][0]['name']='长'*121
        model=PrecisionModel();model.blueprint=Mock(return_value=bad)
        manager=self.manager(model=model);manager.extractor=Mock(return_value=copy.deepcopy(MATERIAL))
        failed=manager.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(failed['status'],'selection_invalid',failed)
        self.assertIn('课程分析和方案草稿已保存',failed['message'])
        saved=json.loads((manager.store.directory(failed['id'])/'precision'/'目标草稿.json').read_text('utf-8'))
        self.assertEqual(saved['data']['value'],bad)
        model.blueprint=Mock(return_value=copy.deepcopy(BLUEPRINT))
        model.analyze=Mock(side_effect=AssertionError('修正方案不能重新分析课程'))
        result=manager.resume(failed['id'],background=False)
        self.assertEqual(result['status'],'needs_blueprint',result)
        self.assertEqual(model.blueprint.call_count,1);model.analyze.assert_not_called()
        self.assertEqual(manager.extractor.call_count,1)
        self.assertEqual(model.blueprint.call_args.args[0]['blueprint_draft'],bad)
        self.browser.assert_not_called()

    def test_malformed_model_reply_does_not_discard_the_repairable_draft(self):
        bad=copy.deepcopy(BLUEPRINT);bad['objectives'][0]['methods'][0]['name']='长'*121
        model=PrecisionModel();model.blueprint=Mock(side_effect=[bad,NeedAction('selection_invalid','模型输出达到长度上限'),copy.deepcopy(BLUEPRINT)])
        manager=self.manager(model=model)
        job=manager.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(job['status'],'needs_blueprint',job)
        self.assertEqual(model.blueprint.call_count,3)
        self.assertEqual(model.blueprint.call_args.args[0]['blueprint_draft'],bad)
        self.browser.assert_not_called()

    def test_no_conflict_explanation_is_repaired_instead_of_reported_as_unmet_requirements(self):
        ambiguous={**copy.deepcopy(BLUEPRINT),'conflict':'无冲突。已修正引用。'}
        corrected={**copy.deepcopy(BLUEPRINT),'has_conflict':False,'conflict':''}
        model=PrecisionModel();model.blueprint=Mock(side_effect=[ambiguous,corrected])
        manager=self.manager(model=model)
        job=manager.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(job['status'],'needs_blueprint',job)
        self.assertIn('has_conflict',model.blueprint.call_args.args[0]['blueprint_feedback'])
        self.browser.assert_not_called()

    def test_explicit_real_conflict_still_blocks_planning(self):
        model=PrecisionModel();model.blueprint=Mock(return_value={'has_conflict':True,'conflict':'要求包含视频未教内容'})
        manager=self.manager(model=model)
        job=manager.create({**REQUEST,'review_blueprint':True},background=False)
        self.assertEqual(job['status'],'requirements_unmet',job)
        self.assertFalse(job.get('blueprint'));self.browser.assert_not_called()

    def two_question_manager(self,reject_second=False):
        class TwoQuestionBank(PrecisionBank):
            def search_page(self,*args,**kwargs):
                return {'questions':[{**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>离线测试不同情境{key}</p>'} for key in ('12','13')],'next_url':None}
        model=PrecisionModel()
        def plan(*args):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=2;return value
        model.blueprint=Mock(side_effect=plan)
        calls=[]
        def assess(plan,questions,*args):
            from awe.course_precision import answer_catalog
            calls.append({'ids':[q['id'] for q in questions],'plan':copy.deepcopy(plan)})
            result=[]
            for q in questions:
                fit={**FIT,'id':q['id'],'duplicate_key':'不同思路'+q['id']}
                if q['id']=='13' and (len(calls)==1 or reject_second):fit['answer_evidence']='模型自行改写，原文不存在'
                elif q['id']=='13':
                    fit.pop('answer_evidence');fit['answer_evidence_ids']=[answer_catalog(q)[0]['id']]
                result.append(fit)
            return result
        model.assess_questions=Mock(side_effect=assess)
        manager=self.manager(model=model,bank=TwoQuestionBank());manager.extractor=Mock(return_value=copy.deepcopy(MATERIAL))
        return manager,model,calls

    def test_answer_citation_retry_keeps_valid_verdict_and_passes_error_and_draft(self):
        manager,model,calls=self.two_question_manager()
        job=manager.create({**REQUEST,'count':2,'minutes':10},background=False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual([item['ids'] for item in calls],[['12','13'],['13']])
        self.assertIn('题号13',calls[1]['plan']['review_feedback']['13'])
        self.assertEqual(calls[1]['plan']['review_drafts']['13']['answer_evidence'],'模型自行改写，原文不存在')
        self.assertNotIn('12',calls[1]['plan']['review_feedback'])

    def test_failed_answer_review_resumes_without_rereading_valid_questions(self):
        manager,model,calls=self.two_question_manager(reject_second=True)
        failed=manager.create({**REQUEST,'count':2,'minutes':10},background=False)
        self.assertEqual(failed['status'],'selection_invalid',failed)
        self.assertEqual(failed['precision_progress']['reviewed'],1)
        self.bank.materialize=Mock(side_effect=AssertionError('已缓存官方解析不能重新读取'))
        model.analyze=Mock(side_effect=AssertionError('已有课程分析不能重新生成'))
        from awe.course_precision import answer_catalog
        def corrected(plan,questions,*args):
            calls.append({'ids':[q['id'] for q in questions],'plan':plan})
            return [{**{key:value for key,value in FIT.items() if key!='answer_evidence'},'id':q['id'],
                'duplicate_key':'不同思路'+q['id'],'answer_evidence_ids':[answer_catalog(q)[0]['id']]} for q in questions]
        model.assess_questions=Mock(side_effect=corrected)
        result=manager.resume(failed['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(calls[-1]['ids'],['13']);self.bank.materialize.assert_not_called();model.analyze.assert_not_called()
        self.assertEqual(manager.extractor.call_count,1)

    def test_later_search_round_can_expand_a_full_pool_without_relaxing_goal_quotas(self):
        model=PrecisionModel()
        def plan(*args):
            value=copy.deepcopy(BLUEPRINT)
            for number in (2,3,4):
                goal=copy.deepcopy(value['objectives'][0]);goal['id']='o'+str(number)
                goal['methods'][0]['id']='m'+str(number);value['objectives'].append(goal)
            for goal in value['objectives']:goal['search_terms']=['动量定理 检索'+str(i) for i in range(4)]
            return value
        model.blueprint=plan
        class ExpandingBank(PrecisionBank):
            def __init__(self):super().__init__();self.next_id=1000
            def catalog(self,analysis):return {'entries':[{'name':'动量定理','kind':'知识点','url':f'https://zujuan.xkw.com/gzwl/zsd{key}/'} for key in (42421,42422,42423)],'warnings':[]}
            def search_page(self,route,difficulty,number=1,url=None):
                self.pages.append(number);questions=[]
                for _ in range(4):
                    self.next_id+=1;key=str(self.next_id)
                    questions.append({**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html',
                        'body_html':f'<p>离线不同题目{key}</p>','text':'适配' if number>1 else '超范围','knowledge':route['objective_id']})
                return {'questions':questions,'next_url':route['url'].rstrip('/')+'/d2p2/'}
        def assess(blueprint,questions,*args):
            return [{**FIT,'id':q['id'],'objective_id':q['knowledge'],'method_ids':['m'+q['knowledge'][1:]],'duplicate_key':'独立思路'+q['id']}
                if q['text']=='适配' else {'id':q['id'],'eligible':False,'reason':'离线材料明确超出教学范围'} for q in questions]
        model.assess_questions=assess
        def assemble(blueprint,questions,fits,*args):
            ids=[next(q['id'] for q in questions if fits[q['id']]['objective_id']==goal['id']) for goal in blueprint['objectives']]
            return {'selected_ids':ids,'requirements_satisfied':True,'requirements_feedback':'四个目标各一题，均来自补搜所得的适配候选'}
        model.assemble=assemble
        bank=ExpandingBank();manager=self.manager(model=model,bank=bank)
        result=manager.create({**REQUEST,'count':4,'minutes':20},background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertIn(2,bank.pages)
        self.assertGreater(result['precision_progress']['candidates'],60)
        self.assertLessEqual(result['precision_progress']['candidates'],240)
        self.assertEqual({item['objective_id'] for item in result['precision_report']['question_checks']},{'o1','o2','o3','o4'})

    def test_deficit_search_inspects_more_than_the_first_four_results_on_later_pages(self):
        class LaterResultBank(PrecisionBank):
            def search_page(self,route,difficulty,number=1,url=None):
                questions=[]
                for index in range(1,13):
                    key=str(number*100+index)
                    questions.append({**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html',
                        'body_html':f'<p>离线不同题目{key}</p>','text':'适配' if index==7 else '超范围'})
                return {'questions':questions,'next_url':'https://zujuan.xkw.com/gzwl/zsd42421/d2p2/'}
        model=PrecisionModel()
        def assess(blueprint,questions,*args):
            return [{**FIT,'id':q['id'],'duplicate_key':'独立思路'+q['id']} if q['text']=='适配'
                else {'id':q['id'],'eligible':False,'reason':'离线材料明确超范围'} for q in questions]
        model.assess_questions=assess
        manager=self.manager(model=model,bank=LaterResultBank())
        result=manager.create(REQUEST,background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(result['precision_report']['selected_ids'],['207'])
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
                return {'questions':[{**QUESTION,'id':key,'url':f'https://zujuan.xkw.com/13q{key}.html','body_html':f'<p>离线测试题文{key}</p>'}],'next_url':route['url'].rstrip('/')+'/d2p2/' if number==1 else None}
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

    def test_regular_assembly_repairs_unknown_audit_ids_before_export(self):
        model=PrecisionModel()
        invalid={'approved':True,'feedback':'离线格式错误','duplicate_ids':['99999999'],'out_of_scope_ids':[]}
        valid={'approved':True,'feedback':'离线整卷复核通过','duplicate_ids':[],'out_of_scope_ids':[]}
        model.audit_paper=Mock(side_effect=[invalid,valid])
        m=self.manager(model=model);job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'completed',job);self.assertEqual(model.audit_paper.call_count,2)
        self.assertEqual(model.audit_paper.call_args.args[0]['paper_audit_allowed_ids'],['12'])
        self.assertEqual(model.audit_paper.call_args.args[0]['paper_audit_draft'],invalid)

    def test_regular_assembly_honors_numeric_rejected_id_and_blocks_export(self):
        model=PrecisionModel()
        model.audit_paper=Mock(return_value={'approved':False,'feedback':'该题需要未教方法',
            'duplicate_ids':[],'out_of_scope_ids':[12]})
        exporter=Mock();m=self.manager(model=model,exporter=exporter);job=m.create(REQUEST,background=False)
        self.assertEqual(job['status'],'insufficient_questions',job)
        exporter.assert_not_called();self.assertEqual(model.audit_paper.call_count,1)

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
