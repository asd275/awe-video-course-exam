import json,tempfile,unittest
from pathlib import Path
from awe.course_pagination import inspection_target,pagination_snapshot
from awe.course_resume import StageMemo,fingerprint
from awe.course_core import NeedAction
from awe.course_search import catalog_pagination,next_catalog_page,recover_catalog_pagination,next_route_page,CATALOG_PAGINATION_VERSION


class PaginationInspectionTests(unittest.TestCase):
    def test_observed_site_uses_data_href_numeric_pages_and_icon_next(self):
        html='''<a class="pager-item page-num active" data-num="1" href="javascript:">1</a>
        <a class="pager-item page-num" data-num="2" data-href="/gzsx/zsd28675/d2o2p2/" href="javascript:void 0">2</a>
        <a class="pager-item next-page" title="下一页" href="javascript:void 0"></a>'''
        base='https://zujuan.xkw.com/gzsx/zsd28675/d2o2/'
        self.assertEqual(next_catalog_page(html,base),'https://zujuan.xkw.com/gzsx/zsd28675/d2o2p2/')
        self.assertTrue(catalog_pagination(html,base)['known'])
        for target in ('/gzsx/zsd28676/d2o2p2/','/gzsx/zsd28675/d3o2p2/',
            '/gzsx/zsd28675/d2o1p2/','https://unrelated.invalid/gzsx/zsd28675/d2o2p2/',
            '/gzsx/zsd28675/d2o2p3/','/gzsx/zsd28675/d2o2p2/?secret=1'):
            with self.subTest(target=target):
                self.assertIsNone(next_catalog_page('<a data-href="'+target+'" class="pager-item" data-num="2">2</a>',base))

    def test_last_page_and_unknown_controls_are_distinguished(self):
        base='https://zujuan.xkw.com/gzsx/zsd28675/d2o2p2/'
        end='<a class="pager-item page-num active" data-num="2" href="javascript:">2</a><a class="pager-item next-page disabled" title="下一页" href="javascript:void 0"></a>'
        self.assertTrue(catalog_pagination(end,base)['known'])
        self.assertIsNone(next_catalog_page(end,base))
        self.assertFalse(catalog_pagination(end.replace('next-page disabled','next-page'),base)['known'])
        self.assertFalse(catalog_pagination('<p>分页尚未加载</p>',base)['known'])

    def test_repair_keeps_observed_questions_and_drops_only_synthetic_ends(self):
        pages={'r:1':{'strategy_version':5,'ids':['12'],'page_number':1,'page_url':'https://zujuan.xkw.com/gzsx/zsd1/d2/',
            'next_url':None,'route_exhausted':False,'complete':True,'exhausted':True},
            'r:2':{'ids':[],'route_exhausted':True,'page_number':2},
            's:1':{'pagination_version':CATALOG_PAGINATION_VERSION,'route_exhausted':True,'page_url':'https://zujuan.xkw.com/gzsx/zsd2/d2/'}}
        self.assertEqual(recover_catalog_pagination(pages),['r'])
        self.assertEqual(pages['r:1']['ids'],['12']);self.assertNotIn('r:2',pages)
        self.assertTrue(pages['s:1']['route_exhausted'])
        self.assertEqual(next_route_page(pages,{'id':'r','kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1/'},6),
            (1,'https://zujuan.xkw.com/gzsx/zsd1/d2/',False))

    def test_only_task_recorded_same_subject_catalog_is_inspected(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);job={'precision_base_key':'base','blueprint':{},'analysis':{'prefix':'gzsx'}}
            memo=StageMemo(root/'precision'/'stages',fingerprint({'base':'base','blueprint':{}}))
            memo.save('检索页进度.json',{'1':{'page_number':1,'page_url':'https://unrelated.invalid/gzsx/zsd1/'},
                '2':{'page_number':1,'page_url':'https://zujuan.xkw.com/gzwl/zsd1/'}})
            with self.assertRaises(NeedAction):inspection_target(job,root)
            memo.save('检索页进度.json',{'1':{'page_number':1,'page_url':'https://zujuan.xkw.com/gzsx/zsd1/d2/'}})
            self.assertEqual(inspection_target(job,root),'https://zujuan.xkw.com/gzsx/zsd1/d2/')

    def test_inspection_keeps_icon_pager_evidence_not_question_contents(self):
        html='<div class="tk-quest-item" questionid="12">题目正文</div><div class="pager"><a class="pager-item page-next" href="/gzsx/zsd1/d2p2/"><svg></svg></a></div>'
        result=pagination_snapshot(html,'https://zujuan.xkw.com/gzsx/zsd1/d2/')
        self.assertEqual(result['normal_questions'],1)
        self.assertIn('page-next',result['pagination'][0]['markup'])
        self.assertNotIn('题目正文',json.dumps(result,ensure_ascii=False))
