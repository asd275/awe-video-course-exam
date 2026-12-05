"""原任务窗口等待人工验证的故障注入，全部使用离线替身。"""
import unittest
from unittest.mock import Mock,patch
from awe.course_bank import QuestionBank
from awe.course_core import NeedAction
from awe import course_chrome
import tempfile
from pathlib import Path


class ManualVerificationTests(unittest.TestCase):
    def adapter(self):
        messages=[];bank=QuestionBank(None,messages.append)
        bank.allow_manual_verification=True
        page=Mock();page.url='https://zujuan.xkw.com/gzsx/'
        page.is_closed.return_value=False;page.locator.return_value.count.return_value=1
        return bank,page,messages

    def test_success_continues_in_same_page_without_reload_or_close(self):
        bank,page,messages=self.adapter()
        with patch('awe.course_bank.check_page',side_effect=[NeedAction('needs_login','验证码'),NeedAction('needs_login','验证码'),None]):
            bank.check_access(page)
        self.assertEqual(page.wait_for_timeout.call_count,2)
        page.bring_to_front.assert_called_once()
        page.goto.assert_not_called();page.reload.assert_not_called();page.close.assert_not_called();page.click.assert_not_called()
        self.assertIn('自动继续',messages[0])
        self.assertIn('恢复',messages[-1])

    def test_closed_window_returns_recoverable_status(self):
        bank,page,messages=self.adapter();page.is_closed.return_value=True
        with patch('awe.course_bank.check_page',side_effect=NeedAction('needs_login','验证码')):
            with self.assertRaises(NeedAction) as captured:bank.check_access(page)
        self.assertEqual(captured.exception.status,'needs_login')
        self.assertIn('进度已保留',str(captured.exception))

    def test_user_can_stop_while_waiting(self):
        bank,page,messages=self.adapter()
        bank.progress=Mock(side_effect=[None,NeedAction('task_paused','用户停止')])
        with patch('awe.course_bank.check_page',side_effect=NeedAction('needs_login','验证码')):
            with self.assertRaises(NeedAction) as captured:bank.check_access(page)
        self.assertEqual(captured.exception.status,'task_paused')
        page.wait_for_timeout.assert_not_called()

    def test_empty_intermediate_page_does_not_count_as_verification_success(self):
        bank,page,messages=self.adapter();page.locator.return_value.count.side_effect=[0,1]
        with patch('awe.course_bank.check_page',side_effect=[NeedAction('needs_login','验证码'),None,None]):
            bank.check_access(page)
        self.assertEqual(page.wait_for_timeout.call_count,2)

    def test_default_adapter_still_returns_challenge_for_noninteractive_callers(self):
        bank,page,messages=self.adapter();bank.allow_manual_verification=False
        with patch('awe.course_bank.check_page',side_effect=NeedAction('needs_login','验证码')):
            with self.assertRaises(NeedAction):bank.check_access(page)
        page.bring_to_front.assert_not_called();self.assertEqual(messages,[])

    def test_extension_and_official_export_share_release_instead_of_polling(self):
        from awe.course_official import OfficialPaper
        with tempfile.TemporaryDirectory() as directory,patch.object(course_chrome.config,'HOME',Path(directory)):
            for official in (False,True):
                with self.subTest(official=official):
                    raw=Mock();page=Mock();page.is_closed.return_value=False;raw.new_page.return_value=page
                    context=course_chrome.ChromeContext(raw,Mock())
                    adapter=OfficialPaper(context,lambda message:None) if official else QuestionBank(context)
                    with patch('awe.course_bank.check_page',side_effect=NeedAction('needs_login','安全验证')):
                        with self.assertRaises(NeedAction) as error:adapter.check_access(page)
                    self.assertEqual(error.exception.status,'needs_manual_verification')
                    context.close();page.close.assert_not_called();page.wait_for_timeout.assert_not_called()

    def test_detail_resource_failure_does_not_close_verification_tab_in_finally(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(course_chrome.config,'HOME',Path(directory)):
            raw=Mock();main=Mock();detail=Mock()
            for p in (main,detail):p.is_closed.return_value=False
            raw.new_page.side_effect=[main,detail]
            main.locator.return_value.count.return_value=0
            context=course_chrome.ChromeContext(raw,Mock());bank=QuestionBank(context)
            question={'id':'12','answer_html':'<div class="answer"></div>','url':'https://zujuan.xkw.com/11q12.html'}
            with patch('awe.course_bank.show_answers'),patch('awe.course_bank.parse_questions',return_value=[question]),patch.object(bank,'visit',side_effect=NeedAction('needs_login','组件被拦截')):
                with self.assertRaises(NeedAction) as error:bank.read_questions('适中','11')
            self.assertEqual(error.exception.status,'needs_manual_verification')
            context.close();detail.close.assert_not_called();main.close.assert_called_once()


if __name__=='__main__':unittest.main()
