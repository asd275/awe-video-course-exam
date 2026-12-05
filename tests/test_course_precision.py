"""教学目标和逐题适配协议检查；只使用明确标注的离线材料。"""
import copy
import unittest
from awe.course_core import CourseRequest,NeedAction
from test_course_jobs import REQUEST,QUESTION

MATERIAL={'transcript':'本节只学习用动量定理分析单过程的平均作用力。先确定研究对象，再确定正方向，列出冲量与动量变化关系。'*4,
          'frames':[{'second':30,'text':'动量定理：合外力冲量等于动量变化'}]}
BLUEPRINT={'objectives':[{'id':'o1','title':'单过程平均作用力','kind':'方法','target_count':1,'concepts':['动量定理'],
    'evidence':[{'source_id':'v1','quote':'本节只学习用动量定理分析单过程的平均作用力'}],
    'methods':[{'id':'m1','name':'选对象、定方向、用动量定理列式','evidence':[{'source_id':'v1','quote':'先确定研究对象，再确定正方向'}]}],
    'search_terms':['动量定理 平均作用力','冲量 动量变化'],'question_types':['单选题'],'focus':'避免复杂计算'}],
    'excluded_topics':['复杂碰撞'],'excluded_methods':['机械能守恒']}
FIT={'id':'12','eligible':True,'objective_id':'o1','method_ids':['m1'],'unlearned_methods':[],
    'out_of_scope_topics':[],'reason':'官方解析仅使用已教动量定理','answer_evidence':'动量定理列式',
    'estimated_minutes':3,'duplicate_key':'平均力_单过程_判断方向'}
Q={**QUESTION,'answer_text':'离线官方解析：根据动量定理列式即可得到平均作用力。'}


class PrecisionContractTests(unittest.TestCase):
    def test_generated_allocation_repairs_18_to_15_without_dropping_active_goals(self):
        from awe.course_precision import generated_blueprint,validate_blueprint
        value=copy.deepcopy(BLUEPRINT);value['objectives']=[]
        for index,count in enumerate([2,3,3,3,2,3,2,0],1):
            goal=copy.deepcopy(BLUEPRINT['objectives'][0]);goal.update(id=f'o{index}',target_count=count)
            goal['methods'][0]['id']=f'm{index}';value['objectives'].append(goal)
        before=copy.deepcopy(value);request=CourseRequest.from_dict({**REQUEST,'count':15})
        plan,allocation=generated_blueprint(value,self.sources(),request)
        self.assertEqual([goal['target_count'] for goal in plan['objectives']],[2,3,2,2,2,2,2,0])
        self.assertEqual(allocation['model_total'],18);self.assertEqual(value,before)
        self.assertEqual(validate_blueprint(plan,self.sources(),request),plan)
        checked_original=validate_blueprint(value,self.sources(),CourseRequest.from_dict({**REQUEST,'count':18}))
        for original,adjusted in zip(checked_original['objectives'],plan['objectives']):
            self.assertEqual(original['methods'],adjusted['methods']);self.assertEqual(original['evidence'],adjusted['evidence'])

    def test_allocation_does_not_accept_bad_evidence_or_change_user_edited_quotas(self):
        from awe.course_precision import generated_blueprint,validate_blueprint,edit_blueprint
        value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=2
        request=CourseRequest.from_dict(REQUEST)
        with self.assertRaises(ValueError):validate_blueprint(value,self.sources(),request)
        with self.assertRaises(ValueError):edit_blueprint(BLUEPRINT,{'objectives':[{'id':'o1','target_count':2}]},self.sources(),request)
        value['objectives'][0]['evidence']=[{'source_id':'missing','quote':'不存在的视频证据'}]
        with self.assertRaises(ValueError):generated_blueprint(value,self.sources(),request)

    def test_allocation_never_silently_disables_goals_when_count_is_too_small(self):
        from awe.course_precision import generated_blueprint
        value=copy.deepcopy(BLUEPRINT);other=copy.deepcopy(value['objectives'][0]);other['id']='o2';other['methods'][0]['id']='m2';value['objectives'].append(other)
        with self.assertRaisesRegex(ValueError,'不能自动删除考点'):generated_blueprint(value,self.sources(),CourseRequest.from_dict(REQUEST))

    def test_paper_audit_distinguishes_image_formulas_from_missing_source_data(self):
        import tempfile
        from pathlib import Path
        from awe.course_ai import audit_question
        from awe.course_resume import seal_question
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'formula.png';path.write_bytes(b'offline-formula-fixture')
            question=seal_question({**Q,'body_html':'<p>质量<img src="media/formula.png"/>的物体</p>',
                'media':{'media/formula.png':str(path)}})
            result=audit_question(question)
            self.assertTrue(result['original_images_verified'])
            self.assertEqual(result['body_image_count'],1)
            self.assertIn('质量[官网原题图片1',result['body_with_image_positions'].replace(' ',''))
            self.assertNotIn(str(path),str(result))
            path.unlink()
            self.assertFalse(audit_question(question)['original_images_verified'])

    def sources(self):
        from awe.course_precision import evidence_sources
        return evidence_sources(MATERIAL)
    def blueprint(self):
        from awe.course_precision import validate_blueprint
        return validate_blueprint(copy.deepcopy(BLUEPRINT),self.sources(),CourseRequest.from_dict(REQUEST))
    def test_sources_keep_video_locations_and_quotes(self):
        sources=self.sources();self.assertEqual(sources[0]['id'],'v1')
        self.assertIn('动量定理',sources[0]['text']);self.assertTrue(sources[0]['location'])
    def test_blueprint_requires_video_evidence_and_exact_quota(self):
        from awe.course_precision import validate_blueprint
        plan=self.blueprint();self.assertEqual(plan['objectives'][0]['target_count'],1)
        for patch in ('unknown_source','fabricated_quote','quota','method_evidence'):
            bad=copy.deepcopy(BLUEPRINT)
            if patch=='unknown_source':bad['objectives'][0]['evidence'][0]['source_id']='reference-only'
            if patch=='fabricated_quote':bad['objectives'][0]['evidence'][0]['quote']='视频里没有这句话'
            if patch=='quota':bad['objectives'][0]['target_count']=2
            if patch=='method_evidence':bad['objectives'][0]['methods'][0]['evidence']=[]
            with self.subTest(patch=patch),self.assertRaises(ValueError):validate_blueprint(bad,self.sources(),CourseRequest.from_dict(REQUEST))

    def test_blueprint_errors_identify_the_exact_field_and_length(self):
        from awe.course_precision import validate_blueprint
        request=CourseRequest.from_dict(REQUEST)
        for field,expected in [('title','第1个目标标题'),('method','第1个目标的第1个方法名称'),('term','第1个目标的检索词第1项')]:
            bad=copy.deepcopy(BLUEPRINT)
            if field=='title':bad['objectives'][0]['title']='长'*101
            elif field=='method':bad['objectives'][0]['methods'][0]['name']='长'*121
            else:bad['objectives'][0]['search_terms']=['长'*81]
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,expected+'.*最多允许'):
                validate_blueprint(bad,self.sources(),request)
        bad=copy.deepcopy(BLUEPRINT);bad['objectives'][0]['methods'][0]['name']=None
        with self.assertRaisesRegex(ValueError,'第1个目标的第1个方法名称必须是文字'):
            validate_blueprint(bad,self.sources(),request)

    def test_long_video_quote_is_not_silently_truncated_or_accepted(self):
        from awe.course_precision import evidence_sources,validate_blueprint
        material={**MATERIAL,'transcript':MATERIAL['transcript']*5}
        sources=evidence_sources(material);bad=copy.deepcopy(BLUEPRINT)
        quote=sources[0]['text'][:301];bad['objectives'][0]['evidence'][0]['quote']=quote
        with self.assertRaisesRegex(ValueError,'第1个目标的视频依据第1条引用文字为301字，最多允许300字'):
            validate_blueprint(bad,sources,CourseRequest.from_dict(REQUEST))
        self.assertEqual(bad['objectives'][0]['evidence'][0]['quote'],quote)

    def test_catalog_ids_restore_the_actual_transcript_without_rewriting_recognition_errors(self):
        from awe.course_precision import evidence_sources,evidence
        material={'transcript':'[00:00] 人和传组成一个整体。\n[00:05] 水平方向不受到任何外力。\n[00:10] 所以水平方向的动量守恒。','frames':[]}
        source=evidence_sources(material)[0];entry=source['quotes'][0]
        result=evidence([{'source_id':source['id'],'quote_id':entry['id']}],[source])
        self.assertEqual(result[0]['quote'],entry['text'])
        self.assertIn('人和传',result[0]['quote']);self.assertNotIn('[00:05]',result[0]['quote'])
        self.assertEqual(evidence([{'source_id':'v1','quote':'水平方向不受到任何外力。所以水平方向的动量守恒。'}],[source])[0]['source_id'],'v1')
        for changed in ({'source_id':'v1','quote_id':'v2q1'}, {'source_id':'v1','quote_id':entry['id'],'quote':'模型改写的原文'}, {'source_id':'v1','quote':'水平方向受到任何外力'}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):evidence([changed],[source])

    def test_model_output_truncation_and_invalid_json_are_recoverable(self):
        from awe.course_ai import ModelClient
        from unittest.mock import patch
        client=ModelClient(settings={})
        for choice in ({'finish_reason':'length','message':{'content':'{"objectives":['}}, {'finish_reason':'stop','message':{'content':'invalid json'}}, {'finish_reason':'stop','message':{'content':None}}):
            with self.subTest(choice=choice),patch.object(client,'request',return_value={'choices':[choice]}),self.assertRaises(NeedAction) as caught:
                client.complete('离线测试',max_tokens=12000)
            self.assertEqual(caught.exception.status,'selection_invalid')

    def test_no_conflict_text_is_not_interpreted_as_a_true_conflict(self):
        from awe.course_precision import blueprint_conflict
        self.assertIsNone(blueprint_conflict({'has_conflict':False,'conflict':''}))
        self.assertEqual(blueprint_conflict({'has_conflict':True,'conflict':'用户要求包含视频未教内容'}),'用户要求包含视频未教内容')
        for raw in ({'conflict':'无冲突。已修正引用。'},{'has_conflict':'false','conflict':''},{'has_conflict':False,'conflict':'无冲突'}):
            with self.subTest(raw=raw),self.assertRaises(ValueError):blueprint_conflict(raw)
    def test_fit_requires_official_answer_evidence_and_taught_methods(self):
        from awe.course_precision import validate_fit
        fit=validate_fit(copy.deepcopy(FIT),Q,self.blueprint());self.assertTrue(fit['eligible'])
        for key,value in [('method_ids',['unknown']),('unlearned_methods',['机械能守恒']),('out_of_scope_topics',['碰撞']),('answer_evidence','并未出现的解法')]:
            with self.subTest(key=key),self.assertRaises(ValueError):validate_fit({**FIT,key:value},Q,self.blueprint())
        excluded=self.blueprint();excluded['excluded_methods'].append('动量定理')
        with self.assertRaises(ValueError):validate_fit(FIT,Q,excluded)

    def test_official_answer_ids_restore_exact_text_and_revalidate_cached_fit(self):
        from awe.course_precision import answer_catalog,validate_fit
        question={**Q,'answer_text':'官方解析保留[00:05]这一原始数学标记。根据动量定理列式可以求解平均作用力。'}
        catalog=answer_catalog(question);value={key:item for key,item in FIT.items() if key!='answer_evidence'}
        value['answer_evidence_ids']=[catalog[0]['id']]
        fit=validate_fit(value,question,self.blueprint())
        self.assertEqual(fit['answer_evidence'],catalog[0]['text']);self.assertIn('[00:05]',fit['answer_evidence'])
        self.assertEqual(validate_fit(fit,question,self.blueprint()),fit)
        for changed in ({**value,'answer_evidence_ids':['a999q1']},{**value,'answer_evidence':'模型改写的解析原文'}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):validate_fit(changed,question,self.blueprint())
        with self.assertRaises(ValueError):validate_fit(fit,{**question,'answer_text':'原解析已被替换为完全不同的内容。'},self.blueprint())

    def test_answer_excerpt_ids_do_not_bypass_method_or_scope_checks(self):
        from awe.course_precision import answer_catalog,validate_fit
        value={key:item for key,item in FIT.items() if key!='answer_evidence'}
        value['answer_evidence_ids']=[answer_catalog(Q)[0]['id']]
        for changed in ({'method_ids':['unlearned']},{'unlearned_methods':['未教方法']},{'out_of_scope_topics':['碰撞']}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):validate_fit({**value,**changed},Q,self.blueprint())

    def test_video_evidence_context_is_bounded_and_keeps_course_coverage(self):
        from awe.course_precision import evidence_sources
        material={'transcript':'起始知识点'+('甲'*100000)+'结尾知识点','frames':[{'second':n,'text':'画面知识'+('乙'*2000)} for n in range(200)]}
        sources=evidence_sources(material)
        self.assertLessEqual(sum(len(x['text']) for x in sources),80000)
        self.assertTrue(any('起始知识点' in x['text'] for x in sources));self.assertTrue(any('结尾知识点' in x['text'] for x in sources))
    def test_rejected_question_does_not_need_fake_solution(self):
        from awe.course_precision import validate_fit
        result=validate_fit({'id':'12','eligible':False,'reason':'涉及未教方法'},Q,self.blueprint())
        self.assertFalse(result['eligible'])
    def test_assembly_checks_coverage_types_time_and_duplicates(self):
        from awe.course_precision import check_assembly
        request=CourseRequest.from_dict(REQUEST)
        selected,minutes=check_assembly(['12'],[Q],{'12':FIT},self.blueprint(),request)
        self.assertEqual(minutes,3);self.assertEqual(selected[0]['teaching_fit']['objective_id'],'o1')
        for fits,questions in [({'12':{**FIT,'estimated_minutes':6}},[Q]),({'12':FIT},[{**Q,'type':'多选题'}])]:
            with self.assertRaises(ValueError):check_assembly(['12'],questions,fits,self.blueprint(),request)
        plan=self.blueprint();plan['objectives'][0]['target_count']=2
        q2={**Q,'id':'13','url':'https://zujuan.xkw.com/13q13.html'}
        with self.assertRaises(ValueError):check_assembly(['12','13'],[Q,q2],{'12':FIT,'13':{**FIT,'id':'13'}},plan,CourseRequest.from_dict({**REQUEST,'count':2,'minutes':20}))
    def test_editing_can_change_allocation_but_not_teaching_evidence(self):
        from awe.course_precision import edit_blueprint
        plan=self.blueprint();changed=edit_blueprint(plan,{'objectives':[{'id':'o1','target_count':1,'question_types':['单选题'],'focus':'侧重方向判断'}]},self.sources(),CourseRequest.from_dict(REQUEST))
        self.assertEqual(changed['objectives'][0]['focus'],'侧重方向判断')
        with self.assertRaises(ValueError):edit_blueprint(plan,{'objectives':[{'id':'o1','target_count':1,'methods':['没教的方法']}]},self.sources(),CourseRequest.from_dict(REQUEST))

    def test_model_prompts_receive_video_evidence_and_official_solution(self):
        from awe.course_ai import ModelClient
        from unittest.mock import patch
        client=ModelClient(settings={});request=CourseRequest.from_dict(REQUEST)
        with patch.object(client,'complete',return_value=BLUEPRINT) as complete:
            client.blueprint({'title':'测试课程'},self.sources(),request,[])
        self.assertIn('先确定研究对象',complete.call_args.args[0]);self.assertIn('source_id',complete.call_args.args[0])
        with patch.object(client,'complete',return_value={'fits':[FIT]}) as complete:
            result=client.assess_questions(self.blueprint(),[Q],request,[])
        self.assertIn(Q['answer_text'],complete.call_args.args[0]);self.assertEqual(result,[FIT])

    def test_official_answer_text_is_read_for_teaching_review(self):
        from awe.course_bank import QuestionBank
        bank=QuestionBank(None)
        question={**QUESTION,'answer_html':'<p>根据动量定理列式，计算得到平均作用力。</p>'}
        value=bank.describe_answer(question)
        self.assertIn('动量定理列式',value['answer_text'])


if __name__=='__main__':unittest.main()
