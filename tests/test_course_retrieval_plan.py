"""官方目录闭集映射、操作依据与反馈调度，不访问外部服务。"""
import copy
import unittest
from awe.course_retrieval import catalog_options,validate_mapping,mapping_routes,schedule_routes,planning_feedback,refine_options,catalog_nodes
from awe.course_bank import check_image_text,QuestionBank
from awe.course_core import NeedAction
from test_course_precision import BLUEPRINT

CATALOG=[{'name':name,'kind':kind,'url':f'https://zujuan.xkw.com/gzwl/{code}{number}/','path':path} for name,kind,code,number,path in (
    ('根据串反并同判断电阻电压和电流的变化','知识点','zsd',11,['恒定电流']),
    ('变压器两端电路的动态分析','知识点','zsd',12,['交变电流']),
    ('利用局部整体分析动态电路','解题方法','jtff',13,['恒定电流']),
    ('动态电路分析','知识点','zsd',14,['恒定电流']))]


class RetrievalPlanTests(unittest.TestCase):
    def test_guidance_cache_is_bound_to_known_sources_content_and_freshness(self):
        import hashlib
        from awe.course_guidance import valid_guidance_cache,OFFICIAL_GUIDANCE,GUIDANCE_VERSION
        docs=[]
        for source in OFFICIAL_GUIDANCE:
            if source['id'] not in ('knowledge','blueprint','intent'):continue
            body=source['title']+'正式帮助正文'*50
            docs.append({**source,'text':body,'sha256':hashlib.sha256(body.encode()).hexdigest()})
        saved={'version':GUIDANCE_VERSION,'retrieved_at':100,'documents':docs}
        self.assertTrue(valid_guidance_cache(saved,101))
        self.assertFalse(valid_guidance_cache(saved,100+8*86400))
        altered=copy.deepcopy(saved);altered['documents'][0]['url']='https://unrelated.invalid/article'
        self.assertFalse(valid_guidance_cache(altered,101))
        altered=copy.deepcopy(saved);altered['documents'][0]['text']='tampered'
        self.assertFalse(valid_guidance_cache(altered,101))

    def test_help_snapshot_requires_actual_article_body(self):
        from awe.course_guidance import parse_official_article
        title='如何知识点选题？'
        html='<article><h1>'+title+'</h1><p>'+('先选择学段学科，再选择实际知识点目录及难度题型。'*12)+'</p></article>'
        self.assertIn('实际知识点目录',parse_official_article(html,title))
        for invalid in ('<html><script>challenge()</script></html>',html.replace('</p>','请完成安全验证</p>')):
            with self.assertRaises(ValueError):parse_official_article(invalid,title)

    def test_routes_use_official_nodes_without_keyword_conversion(self):
        plan=self.plan();options=catalog_options(plan,CATALOG,{'prefix':'gzwl'})
        mapping=validate_mapping({'targets':[{'objective_id':'o1','node_ids':[options[0]['node_id']],'reason':'matches official node'}]},plan,options)
        routes=mapping_routes(mapping,options,plan)
        self.assertEqual(len(routes),1)
        self.assertNotIn('keyword',routes[0]);self.assertEqual(routes[0]['official_id'],'11')
        self.assertEqual(routes[0]['url'],CATALOG[0]['url'])

    def test_explicit_unmatched_is_preserved_without_any_query(self):
        plan=self.plan();options=catalog_options(plan,CATALOG,{'prefix':'gzwl'})
        mapping=validate_mapping({'targets':[{'objective_id':'o1','matched':False,'node_ids':[],'reason':'no appropriate node'}]},plan,options)
        self.assertFalse(mapping['o1']['matched']);self.assertEqual(mapping_routes(mapping,options,plan),[])

    def test_small_catalog_keeps_semantic_synonyms_without_literal_overlap(self):
        options=catalog_options(BLUEPRINT,[{'name':'official equivalent','kind':'知识点','url':'https://zujuan.xkw.com/gzwl/zsd99/'}],{'prefix':'gzwl'})
        self.assertEqual(options[0]['official_id'],'99')
        invalid=[{'name':'wrong kind','kind':'知识点','url':'https://zujuan.xkw.com/gzwl/jtff99/'}]
        self.assertEqual(catalog_nodes(invalid,{'prefix':'gzwl'}),[])

    def test_refinement_uses_only_real_descendant_nodes(self):
        raw=[{'name':'root','kind':'知识点','url':'https://zujuan.xkw.com/gzwl/zsd1/'},
            {'name':'child','path':['root'],'kind':'知识点','url':'https://zujuan.xkw.com/gzwl/zsd2/'},
            {'name':'unrelated','path':['other'],'kind':'知识点','url':'https://zujuan.xkw.com/gzwl/zsd3/'}]
        nodes=catalog_nodes(raw,{'prefix':'gzwl'})
        result=refine_options({'o1':{'node_ids':[nodes[0]['node_id']]}},[nodes[0]],nodes)
        self.assertEqual([row['name'] for row in result],['root','child'])

    def plan(self):
        plan=copy.deepcopy(BLUEPRINT);plan['objectives'][0].update(title='串反并同分析动态电路',concepts=['动态电路','串反并同'])
        return plan

    def test_option_pool_includes_methods_and_hierarchy_but_not_external_nodes(self):
        catalog=CATALOG+[{'name':'动态电路','kind':'知识点','url':'https://unrelated.invalid/gzwl/zsd1/'},
            {'name':'动态电路','kind':'章节','url':'https://zujuan.xkw.com/gzwl/zj1/'},
            {'name':'动态电路','kind':'知识点','url':'https://zujuan.xkw.com/czwl/zsd1/'}]
        options=catalog_options(self.plan(),catalog,{'prefix':'gzwl'})
        self.assertTrue(any(entry['kind']=='解题方法' for entry in options))
        self.assertEqual({x['name'] for x in options},{x['name'] for x in CATALOG})
        self.assertTrue(all(x['path'] for x in options))

    def test_validated_intent_mapping_can_avoid_same_word_different_subject(self):
        plan=self.plan();options=catalog_options(plan,CATALOG,{'prefix':'gzwl'})
        ids=[x['node_id'] for x in options if '变压器' not in x['name']]
        mapping=validate_mapping({'targets':[{'objective_id':'o1','node_ids':ids,'reason':'本课是恒定电流的串反并同方法，不包含变压器'}]},plan,options)
        routes=mapping_routes(mapping,options,plan)
        self.assertTrue(all('变压器' not in x['name'] for x in routes))
        self.assertTrue(all(x['kind']!='关键词' for x in routes[:3]))
        self.assertTrue(all('mapping_reason' in x for x in routes))

    def test_mapping_rejects_fabricated_ids_missing_goal_and_duplicate_goal(self):
        plan=self.plan();options=catalog_options(plan,CATALOG,{'prefix':'gzwl'})
        row={'objective_id':'o1','node_ids':[options[0]['node_id']],'reason':'对应课内方法'}
        for value in ({'targets':[]},{'targets':[row,row]},{'targets':[{**row,'node_ids':['invented']}]},
            {'targets':[{**row,'node_ids':[]} ]},{'targets':[{**row,'objective_id':[]}]}):
            with self.subTest(value=value),self.assertRaises(ValueError):validate_mapping(value,plan,options)

    def test_schedule_uses_valid_fit_yield_and_keeps_new_routes_and_keywords(self):
        routes=[{'id':str(i),'kind':'知识点','name':name,'objective_id':'o1'} for i,name in enumerate(('低命中','未知','已命中'))]
        routes.append({'id':'3','kind':'关键词','name':'补充','objective_id':'o1'})
        candidates={str(i):{'retrieval_origins':[{'name':'低命中','kind':'知识点'}]} for i in range(6)}
        candidates['fit']={'retrieval_origins':[{'name':'已命中','kind':'知识点'}]}
        fits={str(i):{'eligible':False,'rejection_kind':'outside_scope'} for i in range(6)}
        fits['fit']={'eligible':True,'objective_id':'o1'}
        result=schedule_routes(routes,candidates,fits,{'o1':{'target_count':3}})
        self.assertEqual([x['name'] for x in result],['已命中','未知','低命中','补充'])

    def test_rate_limit_placeholder_is_not_a_negative_teaching_verdict(self):
        for text in ('访问过于频繁，请稍后再试！','请求太频繁，请稍后再试','操作频繁','系统繁忙'):
            with self.subTest(text=text),self.assertRaises(NeedAction) as caught:check_image_text(text,require_answer=True)
            self.assertEqual(caught.exception.status,'needs_network');self.assertTrue(caught.exception.source_blocked)
        self.assertTrue(check_image_text('答案A 详解根据电阻变化判断电流和电压变化',require_answer=True))

    def test_official_help_is_in_the_planning_prompt(self):
        from awe.course_ai import ModelClient
        from unittest.mock import Mock
        client=ModelClient(settings={});client.complete=Mock(return_value={'targets':[]})
        client.plan_retrieval(self.plan(),{'prefix':'gzwl'},catalog_options(self.plan(),CATALOG,{'prefix':'gzwl'}))
        prompt=client.complete.call_args.args[0]
        self.assertIn('source_id',prompt)
        self.assertIn('本地官方资料包',prompt)
        self.assertNotIn('https://',prompt)
        self.assertIn('变压器',prompt);self.assertIn('node_ids',prompt)
