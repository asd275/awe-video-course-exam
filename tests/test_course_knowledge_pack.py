"""官方资料确定性结构化，以及模型JSON故障的有限恢复。"""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from awe.course_core import NeedAction
from awe.course_guidance import build_knowledge_pack,knowledge_pack_markdown,readable_document
from awe.course_retrieval import official_mapping,catalog_options
from awe.course_resume import StageMemo
from test_course_retrieval_plan import CATALOG
from test_course_precision import BLUEPRINT


class KnowledgePackTests(unittest.TestCase):
    def document(self):return {'id':'knowledge','title':'如何知识点选题？','url':'https://zujuan.xkw.com/helper/articles/knowledge-point-selection.html',
        'sha256':'source-digest','text':'返回帮助首页\n更新时间\n2026-06-04\n如何知识点选题？\n使用方法\n步骤1：点击左侧知识树选择知识点。\n图 1：步骤1：点击左侧知识树选择知识点。\n步骤2：选择题型与难度。\n相关问题\n其他教程'}

    def test_structured_reference_has_exact_quotes_without_page_chrome_or_model_urls(self):
        doc=self.document();plan=copy.deepcopy(BLUEPRINT)
        pack=build_knowledge_pack({'documents':[doc]},{'entries':CATALOG},{'prefix':'gzwl'})
        paragraph=pack['model_context']['documents'][0]['sections'][0]['paragraphs'][0]
        self.assertEqual(paragraph['text'],'步骤1：点击左侧知识树选择知识点。')
        self.assertIn(paragraph['text'],doc['text']);self.assertIn('evidence_id',paragraph)
        payload=json.dumps(pack['model_context'],ensure_ascii=False)
        for noise in ('返回帮助首页','其他教程','图 1','https://'):self.assertNotIn(noise,payload)
        self.assertEqual(pack['sources'][0]['url'],doc['url'])
        self.assertIn('official_id',pack['catalog_nodes'][0]);self.assertEqual(pack['catalog_count'],4)
        self.assertIn('[knowledge:p1]',knowledge_pack_markdown(pack))
        self.assertEqual(plan,BLUEPRINT)

    def test_inline_links_are_local_provenance_not_instructions_to_browse(self):
        doc=self.document();doc['text']=doc['title']+'\n步骤1：参考 https://zujuan.xkw.com/helper/article'
        structured=readable_document(doc)
        self.assertNotIn('https://',json.dumps(structured));self.assertIn('来源链接保留在本地',json.dumps(structured,ensure_ascii=False))

    def test_prompt_receives_actual_document_text_without_source_urls(self):
        from awe.course_ai import ModelClient
        pack=build_knowledge_pack({'documents':[self.document()]},{'entries':CATALOG},{'prefix':'gzwl'})
        client=ModelClient(settings={});client.complete=Mock(return_value={'targets':[]})
        client.plan_retrieval(BLUEPRINT,{'prefix':'gzwl','official_knowledge':pack['model_context']},catalog_options(BLUEPRINT,CATALOG,{'prefix':'gzwl'}))
        prompt=client.complete.call_args.args[0]
        self.assertIn('步骤1：点击左侧知识树选择知识点。',prompt);self.assertNotIn('https://',prompt)

    def test_malformed_json_is_saved_then_corrected_within_two_calls(self):
        with tempfile.TemporaryDirectory() as raw:
            memo=StageMemo(Path(raw),'bound')
            model=Mock();calls=[]
            def plan(blueprint,analysis,options,feedback):
                calls.append(feedback)
                if len(calls)==1:
                    error=NeedAction('selection_invalid','JSON无效');error.model_output='{"targets":[';raise error
                return {'targets':[{'objective_id':'o1','matched':True,'node_ids':[options[0]['node_id']],'reason':'对应课内方法'}]}
            model.plan_retrieval.side_effect=plan
            result,_,_=official_mapping(model,BLUEPRINT,{'prefix':'gzwl'},CATALOG,[],memo)
            self.assertTrue(result['o1']['matched']);self.assertEqual(len(calls),2)
            self.assertIn('完整JSON对象',calls[1])

    def test_repeated_json_failure_keeps_raw_output_and_does_not_guess_nodes(self):
        with tempfile.TemporaryDirectory() as raw:
            memo=StageMemo(Path(raw),'bound');model=Mock()
            error=NeedAction('selection_invalid','JSON无效');error.model_output='{"targets":['
            model.plan_retrieval.side_effect=error
            with self.assertRaises(NeedAction) as caught:official_mapping(model,BLUEPRINT,{'prefix':'gzwl'},CATALOG,[],memo)
            self.assertIn('已保存输出片段',str(caught.exception));self.assertEqual(model.plan_retrieval.call_count,2)
            saved=memo.read('官方检索细目表.json',{})
            self.assertEqual(saved['raw_response'],'{"targets":[');self.assertIsNone(saved['value'])

    def test_complete_attaches_only_returned_text_to_private_error(self):
        from awe.course_ai import ModelClient
        client=ModelClient(settings={'api_key':'not-to-log','model':'offline'});client.request=Mock(return_value={'choices':[
            {'finish_reason':'stop','message':{'content':'{"targets":['}}]})
        with self.assertRaises(NeedAction) as caught:client.complete('test')
        self.assertEqual(caught.exception.model_output,'{"targets":[')
        self.assertNotIn('not-to-log',str(caught.exception))
