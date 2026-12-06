"""以本地拦截页面验证真实题库浏览器适配器，所有网络请求均为替身。"""
import unittest
from playwright.sync_api import sync_playwright
from awe.course_bank import QuestionBank
from awe.course_core import NeedAction


class PrecisionBrowserTests(unittest.TestCase):
    def test_out_of_range_keyword_page_with_no_empty_message_is_a_confirmed_route_end(self):
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                context=browser.new_context();context.route('**/*',lambda route:route.fulfill(content_type='text/html',body='<a class="pager-item page-num active">1</a>'))
                bank=QuestionBank(context);bank.page.goto('https://zujuan.xkw.com/quessearch/d2p2/?keyword=fixture')
                self.assertFalse(bank.wait_search_results(timeout=50,attempts=1))
            finally:browser.close()
    def test_delayed_page_keeps_waiting_without_navigation_and_distinguishes_empty_and_failure(self):
        from unittest.mock import Mock
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                bank=QuestionBank(browser.new_context());bank.progress=Mock()
                bank.page.set_content('''<p>题目加载中</p><script>setTimeout(()=>document.body.innerHTML='<div class="tk-quest-item" questionid="12">原题</div>',450)</script>''')
                self.assertTrue(bank.wait_search_results(timeout=200,attempts=4))
                self.assertGreaterEqual(bank.progress.call_count,1)
                for message in ('暂无相关试题','没有相关题目','未找到相关题目'):
                    bank.page.set_content('<p>'+message+'</p>')
                    self.assertFalse(bank.wait_search_results(timeout=50,attempts=1))
                bank.page.set_content('<p>未知响应，不能当成无题</p>')
                with self.assertRaises(NeedAction) as error:bank.wait_search_results(timeout=50,attempts=2)
                self.assertEqual(error.exception.status,'needs_network')
                bank.page.set_content('<p>请完成安全验证</p>');bank.progress.reset_mock()
                with self.assertRaises(NeedAction):bank.wait_search_results(timeout=50,attempts=3)
                bank.progress.assert_not_called()
            finally:browser.close()
    def test_delayed_tree_is_loaded_before_cache_and_body_tags_are_excluded(self):
        from awe.course_search import CATALOG_VERSION
        html='''<div class="subject-menu__title">高中数学</div><div class="tree-box"></div>
        <a href="/gzsx/zsd153195/">求三角形面积的最值或范围</a>
        <script>setTimeout(()=>document.querySelector('.tree-box').innerHTML=
        '<ul><li><a data-href="/gzsx/zsd29173">抛物线</a><ul><li><a data-href="/gzsx/zsd29284">抛物线的焦半径公式</a></li></ul></li></ul>',200)</script>'''
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                context=browser.new_context();context.route('**/*',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body=html))
                bank=QuestionBank(context)
                catalog=bank.catalog({'prefix':'gzsx','stage':'高中','subject':'数学'})
                self.assertEqual(catalog['version'],CATALOG_VERSION)
                self.assertEqual({x['name'] for x in catalog['entries']},{'抛物线','抛物线的焦半径公式'})
                self.assertEqual(next(x['path'] for x in catalog['entries'] if '焦半径' in x['name']),['抛物线'])
            finally:browser.close()

    def test_catalog_without_answer_toggle_reads_matching_official_detail(self):
        paths=[]
        listing='''<html><body><a href="/gzsx/zsd12345/d2p2/">下一页</a>
        <div class="tk-quest-item" questionid="12" bankid="11">
        <div class="exam-item__cnt">目录原题</div><div class="answer"></div>
        <button quesid="12" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="测试来源"></button>
        </div><div class="tk-quest-item" questionid="99" bankid="14">
        <div class="exam-item__cnt">其他学科</div><div class="answer"></div>
        <button quesid="99" qdname="适中" qdvalue="0.65" questitle="错误学科"></button></div></body></html>'''
        detail='''<html><body><section class="answer-box"><h3>答案解析</h3>
        <div class="exam-item__opt"></div></section>
        <div class="answer"><img src="/recommended-answer.png"></div>
        <script>setTimeout(()=>document.querySelector('.exam-item__opt').innerHTML='<img src="/official-answer.png?private=test-signature">',50)</script>
        </body></html>'''
        def respond(route):
            from urllib.parse import urlsplit
            path=urlsplit(route.request.url).path;paths.append(path)
            if route.request.resource_type=='document':
                route.fulfill(content_type='text/html; charset=utf-8',body=detail if path=='/11q12.html' else listing)
            else:route.fulfill(body=b'')
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                context=browser.new_context();context.route('**/*',respond)
                bank=QuestionBank(context);bank.precision_prefix='gzsx'
                result=bank.search_page({'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd12345/d2/'},'适中')
                self.assertEqual([q['id'] for q in result['questions']],['12'])
                self.assertIn('official-answer.png',result['questions'][0]['answer_html'])
                self.assertNotIn('recommended-answer',result['questions'][0]['answer_html'])
                self.assertEqual(result['next_url'],'https://zujuan.xkw.com/gzsx/zsd12345/d2p2/')
                self.assertNotIn('/14q99.html',paths)
                self.assertEqual(len(context.pages),1)
                self.assertIn('/gzsx/zsd12345/',bank.page.url)
                detail_visits=paths.count('/11q12.html')
                bank.question_types=['填空题']
                filtered=bank.search_page({'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd12345/d2/'},'适中')
                self.assertEqual(filtered['questions'],[])
                self.assertEqual(paths.count('/11q12.html'),detail_visits)
                requests=len(paths)
                bank.search_page({'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd12345/d2/'},'适中')
                self.assertEqual(len(paths),requests)
            finally:browser.close()

    def test_missing_answers_are_not_automatically_membership_failures(self):
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                bank=QuestionBank(browser.new_context())
                cases=[
                    ('<section class="answer-box"><span class="txt">抱歉~您未登录，不能查看试题答案和解析</span></section>','needs_login'),
                    ('<section class="answer-box">请先登录后查看答案</section>','needs_login'),
                    ('<section class="answer-box">加载中</section><label>手机验证码:</label><input placeholder="请输入验证码">','needs_login'),
                    ('<section class="answer-box">加载中</section><div hidden><label>手机验证码:</label><input placeholder="请输入验证码"></div>','needs_network'),
                    ('<header>开通会员查看</header><section class="answer-box">加载中</section>','needs_network'),
                    ('<header>登录 / 注册</header><section class="answer-box">加载中</section>','needs_network'),
                    ('<section class="answer-box">开通会员后查看完整答案</section>','needs_permission'),
                    ('<section class="answer-box">请完成安全验证</section>','needs_login'),
                    ('<section class="answer-box">加载中</section>','needs_network'),
                ]
                for html,expected in cases:
                    with self.subTest(expected=expected,html=html):
                        bank.page.set_content(html)
                        with self.assertRaises(NeedAction) as captured:bank.answer_unavailable(bank.page)
                        self.assertEqual(captured.exception.status,expected)
                bank.script_failures['/zujuan-api/user']=403
                bank.page.set_content('<section class="answer-box">加载中</section>')
                with self.assertRaises(NeedAction) as captured:bank.answer_unavailable(bank.page)
                self.assertEqual(captured.exception.status,'needs_login')
            finally:browser.close()

    def test_real_adapter_reads_catalog_filters_difficulty_and_parses_correct_subject(self):
        paths=[]
        html='''<html><body><div class="subject-menu__title">高中化学</div>
        <div class="tree-box"><a href="javascript:void 0" data-href="/gzhx/zsd12345">化学平衡</a></div>
        <a href="/gzhx/zsd12345/d2/">适中</a><a href="/gzhx/zsd12345/d2p2/">下一页</a>
        <input id="showAllInfo" type="checkbox" checked>
        <div class="tk-quest-item" questionid="12" bankid="14">
          <div class="exam-item__cnt">离线化学题干，不用于正式组卷</div>
          <div class="answer"><img src="/offline.png"></div>
          <button quesid="12" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线替身来源"></button>
        </div></body></html>'''
        def respond(route):
            from urllib.parse import urlsplit
            paths.append(urlsplit(route.request.url).path)
            if route.request.resource_type=='document':route.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
            else:route.fulfill(status=200,body=b'')
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                context=browser.new_context();context.route('**/*',respond)
                bank=QuestionBank(context)
                catalog=bank.catalog({'prefix':'gzhx','stage':'高中','subject':'化学'})
                entry=next(x for x in catalog['entries'] if x['name']=='化学平衡')
                result=bank.search_page(entry,'适中')
                self.assertEqual(result['questions'][0]['url'],'https://zujuan.xkw.com/14q12.html')
                self.assertEqual(result['next_url'],'https://zujuan.xkw.com/gzhx/zsd12345/d2p2/')
                self.assertIn('/gzhx/zsd12345/d2/',paths)
                self.assertIn('/zhishidian/',paths);self.assertIn('/zhangjie/',paths)
            finally:browser.close()


if __name__=='__main__':unittest.main()
