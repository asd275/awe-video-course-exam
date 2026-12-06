"""目录定向、原题读取与完整官方解法的质量边界；全程离线。"""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from awe.course_bank import QuestionBank,rewrite_media
from awe.course_precision import answer_catalog,validate_fit
from awe.course_precision_jobs import question_key,retrieval_diagnostics
from awe.course_search import candidate_relevance
from test_course_precision import BLUEPRINT,FIT,Q


class RetrievalQualityTests(unittest.TestCase):
    def test_topic_priority_keeps_unknown_and_defers_noise_without_rejecting_it(self):
        related={'text':'求焦点弦长','knowledge':'抛物线的焦半径公式'}
        noise={'text':'在三角形中由已知角度和两边长计算面积，再计算对应边的长度','knowledge':'解三角形'}
        unknown={'text':'如图求所标角度','knowledge':''}
        self.assertEqual([candidate_relevance(q,['抛物线']) for q in (related,unknown,noise)],[2,1,0])
        route={'kind':'知识点','name':'抛物线焦点弦的性质','scopes':['抛物线']}
        self.assertEqual(candidate_relevance(unknown,['抛物线'],route),2)
        self.assertEqual(candidate_relevance(noise,[]),1)

    def test_off_topic_details_are_deferred_but_can_be_read_in_expanded_round(self):
        def block(identity,body,knowledge,answer):
            return f'''<div class="tk-quest-item" questionid="{identity}" bankid="11">
            <div class="exam-item__cnt">{body}</div><a class="knowledge-name">{knowledge}</a>
            <div class="answer">{answer}</div><button quesid="{identity}" qdname="适中"
            qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>'''
        html=block('1','在三角形中根据两个角的大小以及一条边求面积及周长的取值范围','解三角形','')+block(
            '2','求抛物线焦点弦长','抛物线','<img src="/answer2.png">')+block(
            '3','如图计算','', '<img src="/answer3.png">')
        bank=QuestionBank(None);page=Mock();bank.page=page;context=Mock();bank.context=context
        page.locator.return_value.count.return_value=0
        page.locator.return_value.inner_html.return_value=html
        bank.retrieval_route={'kind':'关键词','name':'抛物线','scopes':['抛物线']}
        detail=Mock();context.new_page.return_value=detail
        detail.locator.return_value.first.inner_html.return_value='<img src="/answer1.png">'
        bank.visit=lambda target,url:setattr(target,'url',url)
        with patch('awe.course_bank.show_answers'):
            _,questions=bank.read_questions('适中','11')
            self.assertEqual([q['id'] for q in questions],['2','3'])
            self.assertEqual(bank.read_report['topic_deferred_ids'],['1'])
            self.assertEqual(bank.read_report['deferred'],1)
            context.new_page.assert_not_called()
            bank.include_unscoped=True
            _,questions=bank.read_questions('适中','11')
        self.assertEqual([q['id'] for q in questions],['2','3','1'])
        self.assertIn('answer1.png',questions[-1]['answer_html'])
        context.new_page.assert_called_once()
        self.assertEqual(bank.read_report['topic_deferred_ids'],[])

    def test_formula_metadata_survives_sanitizing_without_identity_urls(self):
        result=rewrite_media('<p>方程<img src="/formula.png?private=test" latex="y^2=2px" onerror="bad()">'
            '<img src="/bad.png" latex="https://example.invalid/?token=private"></p>',lambda url:'media/local.png')
        self.assertIn('data-latex="y^2=2px"',result)
        self.assertNotIn('private',result);self.assertNotIn('onerror',result)
        self.assertNotIn('https://',result)

    def test_formula_is_read_at_original_position_and_empty_ocr_keeps_original(self):
        from PIL import Image
        from awe.course_resume import seal_question
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);image=root/'formula.png';Image.new('RGB',(10,10),'black').save(image)
            question={**Q,'body_html':'<p>先<img src="media/a.png" data-latex="y^2=2px">再<img src="media/b.png">末</p>',
                'media':{'media/a.png':str(image),'media/b.png':str(image)}}
            bank=QuestionBank(None);bank.read_image=Mock(return_value='')
            value=bank.describe([question],root)[0]
            self.assertLess(value['body_reading'].index('y^2=2px'),value['body_reading'].index('再'))
            self.assertIn('图形关系尚未理解',value['body_reading'])
            self.assertEqual([v['kind'] for v in value['body_image_readings']],['official_formula','ocr'])
            bank.read_image.assert_called_once_with(str(image))
            self.assertIn('<img',value['body_html'])
            sealed=seal_question(value)
            self.assertEqual(sealed['body_image_readings'][0]['SHA256'],hashlib.sha256(image.read_bytes()).hexdigest())

    def official_path_fit(self):
        value={k:v for k,v in copy.deepcopy(FIT).items() if k!='answer_evidence'}
        evidence=answer_catalog(Q)[0]['id']
        value.update(alignment_mode='one_official_path',covers_all_parts=True,answer_evidence_ids=[evidence],
            official_solution_path=[{'step':'依照官方解析，以动量定理求出整题所问的平均作用力',
                'method_ids':['m1'],'objective_ids':['o1'],'answer_evidence_ids':[evidence]}])
        return value

    def test_complete_official_path_has_exact_source_evidence(self):
        value=validate_fit(self.official_path_fit(),Q,BLUEPRINT)
        self.assertTrue(value['eligible']);self.assertTrue(value['covers_all_parts'])
        self.assertEqual(value['answer_evidence'],Q['answer_text'])
        self.assertEqual(len(value['official_solution_path']),1)

    def test_taught_path_can_differ_from_official_method_but_must_match_answer_and_known_evidence(self):
        question={**Q,'type':'单选题','answer_text':'答案 A 详解 官网采用另一种方法得到正确选项。'}
        value={k:v for k,v in copy.deepcopy(FIT).items() if k!='answer_evidence'}
        value.update(alignment_mode='taught_path',covers_all_parts=True,official_answer_consistent=True,
            solved_answer='A',official_answer='A',answer_evidence_ids=[answer_catalog(question)[0]['id']],
            taught_solution_path=[{'step':'根据本题可读条件，用已教方法完成判断得到A，与官方答案一致',
                'method_ids':['m1'],'objective_ids':['o1']}])
        fit=validate_fit(value,question,BLUEPRINT)
        self.assertEqual(validate_fit(fit,question,BLUEPRINT),fit)
        self.assertIn('不是官网解析',fit['solution_notice'])
        decorated={**question,'answer_text':'答案 NA E 详解 官网采用另一种方法得到正确选项。'}
        self.assertTrue(validate_fit(value,decorated,BLUEPRINT)['eligible'])
        for change in ('answer','official_answer','partial','unknown_method','unknown_goal','no_path','no_confirmation'):
            bad=copy.deepcopy(value)
            if change=='answer':bad['solved_answer']='B'
            if change=='official_answer':bad.update(solved_answer='B',official_answer='B')
            if change=='partial':bad['covers_all_parts']=False
            if change=='unknown_method':bad['taught_solution_path'][0]['method_ids']=['not-taught']
            if change=='unknown_goal':bad['taught_solution_path'][0]['objective_ids']=['unknown']
            if change=='no_path':bad['taught_solution_path']=[]
            if change=='no_confirmation':bad['official_answer_consistent']=False
            with self.subTest(change=change),self.assertRaises(ValueError):validate_fit(bad,question,BLUEPRINT)

    def test_official_path_cannot_hide_unlearned_steps_or_partial_solution(self):
        for change in ('partial','unknown_method','other_question','missing_method','unknown_objective','no_path'):
            value=self.official_path_fit();step=value['official_solution_path'][0]
            if change=='partial':value['covers_all_parts']=False
            if change=='unknown_method':step['method_ids']=['new-method']
            if change=='other_question':step['answer_evidence_ids']=['a999q1']
            if change=='missing_method':step['method_ids']=[]
            if change=='unknown_objective':step['objective_ids']=['never-taught']
            if change=='no_path':value['official_solution_path']=[]
            with self.subTest(change=change),self.assertRaises(ValueError):validate_fit(value,Q,BLUEPRINT)

    def test_taught_knowledge_can_support_another_goal_with_zero_quota(self):
        plan=copy.deepcopy(BLUEPRINT);other=copy.deepcopy(plan['objectives'][0])
        other.update(id='o2',target_count=0,methods=[]);plan['objectives'].append(other)
        value=self.official_path_fit();value['official_solution_path'][0]['objective_ids']=['o2']
        self.assertTrue(validate_fit(value,Q,plan)['eligible'])

    def test_bad_rejection_category_cannot_crash_validation(self):
        for kind in ({},[],None,42,'invented'):
            value=validate_fit({'id':Q['id'],'eligible':False,'reason':'信息不足','rejection_kind':kind},Q,BLUEPRINT)
            self.assertNotIn('rejection_kind',value)

    def test_diagnostics_do_not_call_source_failure_teaching_rejection(self):
        candidates={str(i):{**Q,'id':str(i)} for i in range(1,6)}
        verified={'2':{'invalid':True,'input':question_key(candidates['2'])},
            '5':{'invalid':True,'input':'stale'}}
        fits={'1':{'eligible':True},'3':{'eligible':False,'rejection_kind':'unlearned_method'},
            '4':{'eligible':False,'rejection_kind':'unreadable'}}
        result=retrieval_diagnostics(candidates,verified,fits,[])
        self.assertEqual(result['source_read_failed'],1);self.assertEqual(result['reading_insufficient'],2)
        self.assertEqual(result['pending'],1);self.assertEqual(result['rejection_counts']['unlearned_method'],1)
        from awe.course_workflow import search_summary
        message=search_summary({'status':'needs_search_decision','precision_progress':{'diagnostics':result}})
        self.assertIn('尚不能判断教学适配',message)


if __name__=='__main__':unittest.main()
