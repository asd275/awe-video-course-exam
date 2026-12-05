"""目录入口、均衡轮转及分页安全的离线检查。"""
import copy
import unittest
from test_course_precision import BLUEPRINT


class SearchPlanTests(unittest.TestCase):
    def test_keyword_pagination_uses_actual_pages_and_rejects_changed_keyword_or_difficulty(self):
        from awe.course_search import keyword_pagination
        base='https://zujuan.xkw.com/quessearch/d2/?keyword=fixture'
        one='<a class="pager-item page-num active">1</a>'
        self.assertEqual(keyword_pagination(one,base),{'known':True,'next_url':None,'past_end':False})
        self.assertTrue(keyword_pagination(one,base.replace('/d2/','/d2p2/'))['past_end'])
        html=one+'<a class="pager-item page-next" href="/quessearch/d2/?keyword=fixture&amp;page=2">下一页</a>'
        self.assertEqual(keyword_pagination(html,base)['next_url'],base+'&page=2')
        for changed in (html.replace('keyword=fixture&amp;page=2','keyword=other&amp;page=2'),html.replace('/d2/?keyword=fixture&amp;page=2','/d3/?keyword=fixture&amp;page=2'),html.replace('href="/quessearch','href="https://evil.example/quessearch')):
            self.assertFalse(keyword_pagination(changed,base)['known'])
            self.assertIsNone(keyword_pagination(changed,base)['next_url'])
    def test_confirmed_empty_keyword_route_does_not_invent_another_page_in_later_rounds(self):
        from awe.course_search import next_route_page
        route={'id':'official','kind':'关键词'}
        saved={'official:1':{'page_number':2,'route_exhausted':True,'unread':False}}
        self.assertEqual(next_route_page(saved,route,1),(2,None,True))
        self.assertEqual(next_route_page(saved,route,2),(2,None,True))
    def test_official_directories_are_prioritized_and_every_standard_name_is_kept_for_search(self):
        from awe.course_search import plan_routes
        entries=[{'name':name,'url':f'https://zujuan.xkw.com/gzsx/zsd{index}/','kind':'知识点'} for index,name in enumerate(
            ['抛物线的焦半径公式','利用抛物线的定义求焦半径','抛物线焦半径关系'],1)]
        plan={'objectives':[{'id':'o1','target_count':1,'title':'抛物线焦半径','concepts':['抛物线焦半径'],
            'search_terms':['2p/sin²θ','由弦长反求p']}]}
        routes=plan_routes(plan,entries,analysis={'title':'抛物线焦半径'})
        keywords=[r for r in routes if r['kind']=='关键词'];directories=[r for r in routes if r['kind']!='关键词']
        self.assertEqual(len(keywords),len(directories));self.assertGreaterEqual(len(keywords),2)
        self.assertEqual({r['official_name'] for r in keywords},{r['name'] for r in directories})
        self.assertTrue(all(r['official_url'] in {entry['url'] for entry in entries} for r in keywords))
        self.assertTrue(all(r['kind']!='关键词' for r in routes[:len(directories)]))
        self.assertFalse(any('sin' in r['name'] or '反求' in r['name'] for r in routes))
    def test_unread_results_continue_same_page_before_advancing_keyword_pagination(self):
        from awe.course_search import next_route_page
        route={'id':'official','kind':'关键词','keyword':'抛物线的焦半径公式'}
        saved={'official:1':{'page_number':1,'unread':True,'request_url':'https://zujuan.xkw.com/quessearch/d2/?keyword=fixture'}}
        self.assertEqual(next_route_page(saved,route,1),(1,saved['official:1']['request_url'],False))
        saved['official:1']['unread']=False
        self.assertEqual(next_route_page(saved,route,1),(2,None,False))
    def test_catalog_uses_only_real_same_subject_links(self):
        from awe.course_search import parse_catalog
        html='''<div class="tree-box"><a href="/gzwl/zsd42421/">动量定理</a><a href="https://evil.example/gzwl/zsd1/">动量</a>
          <a href="/gzsx/zsd2/">动量定理</a><a href="/gzwl/zj174933/">动量与冲量</a>
          <a href="javascript:alert(1)">力学</a><a href="/gzwl/zsd42421/?token=secret">重复</a></div>'''
        result=parse_catalog(html,'gzwl')
        self.assertEqual(len(result),2);self.assertTrue(all('secret' not in x['url'] for x in result))
        self.assertTrue(all(x['url'].startswith('https://zujuan.xkw.com/gzwl/') for x in result))
    def test_routes_interleave_objectives_and_include_synonyms(self):
        from awe.course_search import plan_routes
        blueprint=copy.deepcopy(BLUEPRINT);second=copy.deepcopy(blueprint['objectives'][0])
        second.update(id='o2',title='方向判断',concepts=['冲量方向'],search_terms=['冲量方向','动量变化方向'])
        blueprint['objectives'].append(second)
        routes=plan_routes(blueprint,[{'name':'动量定理','url':'https://zujuan.xkw.com/gzwl/zsd42421/','kind':'知识点'}])
        self.assertEqual([x['objective_id'] for x in routes[:2]],['o1','o2'])
        self.assertTrue(any(x['kind']=='知识点' for x in routes));self.assertTrue(any(x.get('keyword')=='动量变化方向' for x in routes))
        targeted=plan_routes(blueprint,[],['o2']);self.assertTrue(all(x['objective_id']=='o2' for x in targeted))
    def test_pagination_cannot_escape_category_or_leak_queries(self):
        from awe.course_search import next_catalog_page
        base='https://zujuan.xkw.com/gzwl/zsd42421/'
        html='<a href="/gzwl/zsd42421/p2/">下一页</a><a href="https://evil.example/gzwl/zsd42421/p2/">下一页</a>'
        self.assertEqual(next_catalog_page(html,base),'https://zujuan.xkw.com/gzwl/zsd42421/p2/')
        self.assertIsNone(next_catalog_page('<a href="/gzwl/zsd999/p2/">下一页</a>',base))
        self.assertIsNone(next_catalog_page('<a href="/gzwl/zsd42421/p2/?token=secret">下一页</a>',base))

    def test_live_tree_data_href_is_used_without_inventing_node_id(self):
        from awe.course_search import parse_catalog
        html='<div class="tree-box"><a href="javascript:void 0" data-href="/gzwl/zsd42431" title="冲量">冲量</a></div>'
        values=parse_catalog(html,'gzwl')
        self.assertEqual(values,[{'name':'冲量','url':'https://zujuan.xkw.com/gzwl/zsd42431','kind':'知识点'}])

    def test_difficulty_filter_uses_real_link_within_same_directory(self):
        from awe.course_search import difficulty_catalog_url
        base='https://zujuan.xkw.com/gzwl/zsd42421/'
        html='<a href="/gzwl/zsd42421/d2/">适中</a><a href="/gzwl/zsd999/d2/">适中</a>'
        self.assertEqual(difficulty_catalog_url(html,base,'适中'),'https://zujuan.xkw.com/gzwl/zsd42421/d2/')
        self.assertIsNone(difficulty_catalog_url('<a href="javascript:void 0">适中</a>',base,'适中'))

    def test_invalid_category_cannot_navigate_to_external_url(self):
        from awe.course_bank import QuestionBank
        bank=QuestionBank(None)
        with self.assertRaises(ValueError):bank.search_page({'kind':'知识点','url':'https://evil.example/test'},'适中')

    def test_question_tags_are_not_catalog_and_method_ancestry_is_preserved(self):
        from awe.course_search import parse_catalog,catalog_identity
        html='''<div class="tree-box"><ul><li><a data-href="/gzsx/jtff148744">抛物线</a>
        <ul><li><a data-href="/gzsx/jtff149678">定义法求焦半径</a></li></ul></li></ul></div>
        <article><a href="/gzsx/zsd153195/">求三角形面积的最值或范围</a></article>'''
        entries=parse_catalog(html,'gzsx')
        self.assertEqual(len(entries),2)
        self.assertEqual(entries[1]['kind'],'解题方法')
        self.assertEqual(entries[1]['path'],['抛物线'])
        self.assertEqual(catalog_identity(entries[1]['url']),('gzsx','jtff','149678'))
        self.assertEqual(parse_catalog('<div class="tree-box"></div><a href="/gzsx/zsd153195/">面积</a>','gzsx'),[])

    def test_parabola_goals_use_scoped_official_nodes_and_never_formula_search(self):
        from awe.course_search import plan_routes
        catalog=[{'name':name,'url':f'https://zujuan.xkw.com/gzsx/zsd{i}/','kind':'知识点'} for i,name in enumerate([
            '抛物线','抛物线的定义','抛物线的焦半径公式','抛物线焦点弦的性质',
            '抛物线中的三角形或四边形面积问题','抛物线的中点弦',
            '求三角形面积的最值或范围','椭圆的中点弦','圆与直线的位置关系'],1)]
        blueprint={'objectives':[
            {'id':'o1','target_count':2,'title':'焦半径公式','concepts':['焦半径'],'search_terms':['y²=2px求焦点']},
            {'id':'o2','target_count':2,'title':'焦点弦与原点三角形面积','concepts':['三角形面积','焦点弦'],'search_terms':['面积公式p²/2sinθ']},
            {'id':'o3','target_count':2,'title':'任意弦的中点弦结论','concepts':['中点弦'],'search_terms':['y₀k=p']},
        ]}
        routes=plan_routes(blueprint,catalog,analysis={'title':'抛物线常用二级结论'})
        self.assertTrue(routes)
        self.assertTrue(all('抛物线' in r['name'] for r in routes))
        self.assertTrue(all(r['kind']!='关键词' for r in routes[:3]))
        self.assertTrue(all(r.get('official_name')==r['keyword'] for r in routes if r['kind']=='关键词'))
        self.assertTrue(any(r['kind']=='知识点' for r in routes))
        first={key:next(r['name'] for r in routes if r['objective_id']==key) for key in ('o1','o2','o3')}
        self.assertEqual(first,{'o1':'抛物线的焦半径公式','o2':'抛物线中的三角形或四边形面积问题','o3':'抛物线的中点弦'})

    def test_keyword_fallback_rejects_formulas_and_keeps_course_theme(self):
        from awe.course_search import plan_routes
        blueprint={'objectives':[{'id':'o1','target_count':2,'title':'训练','concepts':['焦点弦'],
            'search_terms':['2p/sin²θ','由弦长反求p','y₀k=p','焦点弦']} ]}
        routes=plan_routes(blueprint,[{'name':'抛物线','url':'https://zujuan.xkw.com/gzsx/zsd1/','kind':'知识点'}],analysis={'title':'抛物线专题'})
        self.assertEqual([r['keyword'] for r in routes],['抛物线焦点弦'])

    def test_coordinates_and_equations_do_not_confuse_focus_directrix_with_tangent_intersection(self):
        from awe.course_search import plan_routes
        names=['抛物线','抛物线的定义','根据抛物线方程求焦点或准线','求抛物线的切线方程','求直线与抛物线的交点坐标']
        catalog=[{'name':name,'url':f'https://zujuan.xkw.com/gzsx/zsd{i}/','kind':'知识点'} for i,name in enumerate(names,1)]
        plan={'objectives':[{'id':'o1','target_count':2,'title':'抛物线定义与焦点准线的坐标关系',
            'concepts':['抛物线定义','焦点坐标','准线方程'],'search_terms':['y²=2px求焦点']} ]}
        routes=plan_routes(plan,catalog,analysis={'title':'抛物线专题'})
        self.assertIn('根据抛物线方程求焦点或准线',[r['name'] for r in routes])
        self.assertFalse(any('切线' in r['name'] or '交点' in r['name'] for r in routes))

    def test_new_route_in_later_round_starts_on_page_one_and_known_route_uses_next_link(self):
        from awe.course_search import next_route_page
        route={'id':'new','kind':'知识点'}
        self.assertEqual(next_route_page({'old:1':{'next_url':None}},route,2),(1,None,False))
        saved={'new:2':{'page_number':1,'next_url':'https://zujuan.xkw.com/gzsx/zsd1/d2p2/'}}
        self.assertEqual(next_route_page(saved,route,3),(2,'https://zujuan.xkw.com/gzsx/zsd1/d2p2/',False))
        self.assertEqual(next_route_page({'new:1':{'next_url':None}},route,1),(2,None,True))


if __name__=='__main__':unittest.main()
