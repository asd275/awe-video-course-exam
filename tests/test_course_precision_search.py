"""目录入口、均衡轮转及分页安全的离线检查。"""
import copy
import unittest
from test_course_precision import BLUEPRINT


class SearchPlanTests(unittest.TestCase):
    def test_catalog_uses_only_real_same_subject_links(self):
        from awe.course_search import parse_catalog
        html='''<a href="/gzwl/zsd42421/">动量定理</a><a href="https://evil.example/gzwl/zsd1/">动量</a>
          <a href="/gzsx/zsd2/">动量定理</a><a href="/gzwl/zj174933/">动量与冲量</a>
          <a href="javascript:alert(1)">力学</a><a href="/gzwl/zsd42421/?token=secret">重复</a>'''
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


if __name__=='__main__':unittest.main()
