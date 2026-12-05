"""本地OCR整理、时间关联及证据溯源；不调用真实模型或视频服务。"""
import copy
import json
import unittest
from unittest.mock import patch

from awe.course_core import CourseRequest
from awe.course_material_context import material_context
from awe.course_precision import evidence_sources,validate_blueprint
from awe.course_ai import ModelClient
from test_course_jobs import REQUEST
from test_course_precision import MATERIAL,BLUEPRINT


class MaterialContextTests(unittest.TestCase):
    def test_merges_only_whitespace_equivalent_ocr_and_preserves_occurrences_and_signs(self):
        material={'transcript':'[00:00] 人与船组成系统。\n[00:30] 水平方向合外力为零。\n[01:00] 根据动量守恒列式。',
            'frames':[{'second':15,'text':'动量守恒 M v = - m u','path':'private/image.jpg'},
                {'second':45,'text':'动量守恒Mv=-mu'},
                {'second':75,'text':'动量守恒 M v = m u'},
                {'second':90,'text':''}]}
        original=copy.deepcopy(material);context=material_context(material)
        frames=[x for x in context['sources'] if x['channel']=='frame_ocr']
        self.assertEqual(len(frames),2)
        self.assertEqual(frames[0]['text'],material['frames'][0]['text'])
        self.assertEqual(frames[0]['occurrence_seconds'],[15,45])
        self.assertEqual(frames[0]['occurrence_count'],2)
        self.assertEqual(frames[0]['nearby_source_ids'],['v1'])
        self.assertEqual(frames[1]['id'],'f3')
        self.assertEqual(context['material_review']['merged_frame_count'],1)
        self.assertEqual(context['material_review']['empty_frame_count'],1)
        self.assertFalse(context['material_review']['visual_model_used'])
        self.assertNotIn('private/image.jpg',json.dumps(context))
        self.assertEqual(material,original);self.assertEqual(material_context(material),context)

    def test_aligns_by_observed_timestamps_without_matching_distant_lecture(self):
        material={'transcript':'[00:00] '+'甲'*1000+'\n[00:30] '+'乙'*1000+'\n[10:00] '+'丙'*1000,
            'frames':[{'second':15,'text':'第一段画面文字'},{'second':600,'text':'最后一段画面文字'},
                {'second':300,'text':'没有邻近讲解的画面'}]}
        frames=[x for x in material_context(material)['sources'] if x['channel']=='frame_ocr']
        self.assertIn('v1',frames[0]['nearby_source_ids']);self.assertNotIn('v3',frames[0]['nearby_source_ids'])
        self.assertEqual(frames[1]['nearby_source_ids'],['v3'])
        self.assertEqual(frames[2]['nearby_source_ids'],[])

    def test_missing_invalid_or_reversed_timestamps_do_not_create_fake_alignment(self):
        for transcript in ('没有时间戳，只有讲解原文。','[00:99] 非法时间仍应保留。','[01:00] 较晚讲解。\n[00:10] 时间倒退。'):
            with self.subTest(transcript=transcript):
                material={'transcript':transcript,'frames':[{'second':15,'text':'真实OCR文字'}]}
                context=material_context(material)
                frames=[x for x in context['sources'] if x['channel']=='frame_ocr']
                self.assertEqual(frames[0]['nearby_source_ids'],[])
                self.assertTrue(any('没有可靠时间' in x for x in context['material_review']['warnings']))
                self.assertEqual(context['sources'][0]['text'],transcript)

    def test_context_stays_bounded_and_keeps_beginning_end_and_changed_formulas(self):
        material={'transcript':'开头原文'+('甲'*100000)+'结尾原文',
            'frames':[{'second':i*30,'text':f'原公式{i}='+('乙'*2000)} for i in range(200)]}
        context=material_context(material);report=context['material_review']
        self.assertLessEqual(report['context_text_chars'],80000)
        self.assertLessEqual(report['selected_transcript_chunks'],28)
        self.assertEqual(report['selected_frame_texts'],100)
        self.assertTrue(any('开头原文' in x['text'] for x in context['sources']))
        self.assertTrue(any('结尾原文' in x['text'] for x in context['sources']))
        self.assertTrue(any('未选部分' in x for x in report['warnings']))
        self.assertGreater(report['truncated_frame_texts'],0)

    def test_enhanced_evidence_reports_actual_quote_channels_without_forcing_frame_citations(self):
        sources=evidence_sources(MATERIAL,enhanced=True);request=CourseRequest.from_dict(REQUEST)
        plan=validate_blueprint(copy.deepcopy(BLUEPRINT),sources,request)
        support=plan['objectives'][0]['evidence_support']
        self.assertEqual(support['frame_ocr_quotes'],0)
        self.assertGreater(support['transcript_quotes'],0)
        self.assertFalse(support['diagram_understood'])
        changed=copy.deepcopy(BLUEPRINT)
        frame=next(x for x in sources if x['channel']=='frame_ocr')
        changed['objectives'][0]['evidence']=[{'source_id':frame['id'],'quote_id':frame['quotes'][0]['id']}]
        changed['material_uncertainties']=['仅凭文字无法确认图中方向。']
        plan=validate_blueprint(changed,sources,request)
        self.assertEqual(plan['objectives'][0]['evidence_support']['frame_ocr_quotes'],1)
        self.assertEqual(plan['objectives'][0]['evidence'][0]['quote'],frame['quotes'][0]['text'])
        self.assertEqual(plan['material_uncertainties'],changed['material_uncertainties'])
        legacy=validate_blueprint(copy.deepcopy(BLUEPRINT),evidence_sources(MATERIAL),request)
        self.assertNotIn('evidence_support',legacy['objectives'][0])

    def test_ocr_math_that_looks_like_a_timestamp_is_not_removed_from_quoted_text(self):
        material={**MATERIAL,'frames':[{'second':15,'text':'[00:05] 是板书原始符号，不是语音时间戳。'}]}
        source=next(x for x in evidence_sources(material,enhanced=True) if x['channel']=='frame_ocr')
        self.assertEqual(source['quotes'][0]['text'],material['frames'][0]['text'])

    def test_analysis_sends_one_text_request_with_unique_ocr_and_explicit_limitations(self):
        material={**MATERIAL,'frames':[{'second':30,'text':'唯一的板书公式 a=-b'}]*4}
        client=ModelClient(settings={})
        result={'title':'测试课程','subject':'物理','stage':'高中','topics':['动量定理'],'keywords':['动量定理'],
            'visual_uncertainties':['讲解依赖图示，但文字未说明箭头方向。']}
        with patch.object(client,'complete',return_value=result) as complete:
            analysis=client.analyze(material)
        self.assertEqual(complete.call_count,1)
        prompt=complete.call_args.args[0]
        self.assertEqual(prompt.count('唯一的板书公式 a=-b'),1)
        self.assertNotIn('image_url',prompt)
        self.assertIn('没有视觉模型分析',prompt)
        self.assertEqual(analysis['material_review']['merged_frame_count'],3)
        self.assertEqual(analysis['visual_uncertainties'],result['visual_uncertainties'])
        with patch.object(client,'complete',return_value=BLUEPRINT) as complete:
            client.blueprint(analysis,evidence_sources(material,enhanced=True),CourseRequest.from_dict(REQUEST),[])
        self.assertEqual(complete.call_count,1)
        self.assertIn('nearby_source_ids',complete.call_args.args[0])
        self.assertIn('不为凑双来源引用无关画面',complete.call_args.args[0])


if __name__=='__main__':unittest.main()
