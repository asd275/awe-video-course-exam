"""以本地拦截页面验证真实题库浏览器适配器，所有网络请求均为替身。"""
import unittest
from playwright.sync_api import sync_playwright
from awe.course_bank import QuestionBank


class PrecisionBrowserTests(unittest.TestCase):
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
