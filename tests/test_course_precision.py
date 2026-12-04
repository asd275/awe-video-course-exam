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
    def test_fit_requires_official_answer_evidence_and_taught_methods(self):
        from awe.course_precision import validate_fit
        fit=validate_fit(copy.deepcopy(FIT),Q,self.blueprint());self.assertTrue(fit['eligible'])
        for key,value in [('method_ids',['unknown']),('unlearned_methods',['机械能守恒']),('out_of_scope_topics',['碰撞']),('answer_evidence','并未出现的解法')]:
            with self.subTest(key=key),self.assertRaises(ValueError):validate_fit({**FIT,key:value},Q,self.blueprint())
        excluded=self.blueprint();excluded['excluded_methods'].append('动量定理')
        with self.assertRaises(ValueError):validate_fit(FIT,Q,excluded)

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
