"""登录、安全验证与导出等待的故障注入，不连接官网或执行组卷。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from playwright.sync_api import TimeoutError as BrowserTimeout
from awe.course_core import NeedAction
from awe.course_bank import check_page
from awe.course_official import OfficialPaper


class FakeLocator:
    def __init__(self,value):self.value=value
    def inner_text(self,**kwargs):return self.value.text
    def count(self):return self.value.captcha


class VerificationTests(unittest.TestCase):
    def page(self,text='正常题目页面',captcha=0):
        page=SimpleNamespace(url='https://zujuan.xkw.com/13q12.html',text=text,captcha=captcha)
        page.locator=lambda selector:FakeLocator(page)
        return page
    def test_more_verification_prompts_pause_before_waiting(self):
        for text in ('请完成验证后继续访问','请进行人机验证','安全校验未完成'):
            with self.subTest(text=text):
                with self.assertRaises(NeedAction) as captured:check_page(self.page(text))
                self.assertEqual(captured.exception.status,'needs_login')
    def test_visible_embedded_captcha_is_detected_without_parent_text(self):
        with self.assertRaises(NeedAction) as captured:check_page(self.page(captcha=1))
        self.assertEqual(captured.exception.status,'needs_login')
        check_page(self.page(captcha=0))
    def test_component_wait_checks_login_before_timeout(self):
        page=Mock();page.url='https://sso.xkw.com/login';page.wait_for_function.side_effect=BrowserTimeout('敏感地址不得回显')
        paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda text:None)
        with self.assertRaises(NeedAction) as captured:paper.wait_ready(page)
        self.assertEqual(captured.exception.status,'needs_login');page.wait_for_function.assert_not_called()
    def test_verification_appearing_during_wait_is_reported_as_login(self):
        page=self.page();page.wait_for_function=Mock(side_effect=BrowserTimeout('敏感地址不得回显'))
        paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda text:None)
        with patch('awe.course_bank.check_page',side_effect=[None,NeedAction('needs_login','安全验证未完成')]):
            with self.assertRaises(NeedAction) as captured:paper.wait_ready(page)
        self.assertEqual(captured.exception.status,'needs_login');self.assertNotIn('敏感地址',str(captured.exception))
    def test_missing_add_button_has_specific_retryable_message(self):
        page=self.page();paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda text:None)
        with self.assertRaises(NeedAction) as captured:
            paper.wait_action(lambda:(_ for _ in ()).throw(BrowserTimeout('https://private.example/token=secret')),'官网原题加题按钮未加载')
        self.assertEqual(captured.exception.status,'official_export_failed')
        self.assertIn('加题按钮',str(captured.exception));self.assertNotIn('secret',str(captured.exception))

    def test_official_component_rejection_is_reported_before_clicking_basket(self):
        page=Mock();paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda text:None)
        listener=next(call.args[1] for call in page.on.call_args_list if call.args[0]=='response')
        listener(SimpleNamespace(url='https://zujuan.xkw.com/zujuan-api/user?private=secret',status=405))
        action=Mock()
        with patch('awe.course_bank.check_page'),self.assertRaises(NeedAction) as captured:
            paper.wait_action(action,'未加入试题篮')
        self.assertEqual(captured.exception.status,'needs_login')
        self.assertIn('405',str(captured.exception));self.assertNotIn('secret',str(captured.exception))
        action.assert_not_called()
        listener(SimpleNamespace(url='https://zujuan.xkw.com/zujuan-api/user',status=200))
        with patch('awe.course_bank.check_page'):paper.wait_action(action,'未加入试题篮')
        action.assert_called_once()

    def test_official_component_rejection_during_wait_and_popup_are_tracked(self):
        page=Mock();paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda text:None)
        popup=Mock();paper.watch_page(popup);paper.watch_page(popup)
        self.assertEqual(popup.on.call_count,1)
        listener=popup.on.call_args.args[1]
        def wait():
            listener(SimpleNamespace(url='https://zujuan.xkw.com/zujuan-api/base',status=503))
            raise BrowserTimeout('不得回显敏感链接')
        with patch('awe.course_bank.check_page'),self.assertRaises(NeedAction) as captured:
            paper.wait_action(wait,'试题篮未加载',popup)
        self.assertEqual(captured.exception.status,'needs_network')
        self.assertIn('503',str(captured.exception));self.assertNotIn('敏感链接',str(captured.exception))

    def test_real_browser_only_detects_visible_challenge(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                page=browser.new_page()
                # 所有页面均由本地替身返回，不访问真实题库或验证码服务。
                page.route('**/*',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body='<html><body><p>正常原题页面</p><iframe title="安全验证" style="display:none"></iframe></body></html>'))
                page.goto('https://zujuan.xkw.com/13q12.html');check_page(page)
                page.locator('iframe').evaluate('e=>e.style.display="block"')
                with self.assertRaises(NeedAction) as captured:check_page(page)
                self.assertEqual(captured.exception.status,'needs_login')
            finally:browser.close()


if __name__=='__main__':unittest.main()
