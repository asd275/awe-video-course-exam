"""普通浏览器手动验证的生命周期回归，不连接官网。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from awe import course_bank as bank


class LoginWindowTests(unittest.TestCase):
    def test_verification_opens_original_readonly_page_without_signed_redirect(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);page=Mock();page.goto.return_value=None
            target=bank.ORIGIN+'/quessearch/d2/?keyword=y%E2%82%80k%3Dp'
            with patch.object(bank.config,'HOME',root),patch.object(bank,'check_page',side_effect=bank.NeedAction('needs_login','需要验证')):
                adapter=bank.QuestionBank(None)
                with self.assertRaises(bank.NeedAction):adapter.visit(page,target)
                self.assertEqual(bank.login_target(),target)
                for unsafe in (bank.ORIGIN+'/getAnswerAndParse/12?token=secret',bank.ORIGIN+'/wode/?token=secret','https://other.invalid/quessearch/d2/?keyword=test',bank.ORIGIN+'/quessearch/d2/?keyword=test&token=secret'):
                    self.assertIsNone(bank.safe_login_target(unsafe))

    def test_native_browser_keeps_same_dedicated_profile_without_automation(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch.object(bank.config,'HOME',root),patch.object(bank,'login_browser_executable',return_value='chrome.exe'),patch.object(bank.subprocess,'Popen') as launch:
                bank.start_login_browser()
            args=launch.call_args.args[0]
            self.assertIn('--user-data-dir='+str((root/'browser/zujuan').resolve()),args)
            self.assertEqual(args[-1],bank.ORIGIN+'/wode/')
            self.assertFalse(any('automation' in arg or 'remote-debugging' in arg for arg in args))

    def test_wait_has_no_fixed_timeout_and_closes_only_requested_process(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);process=Mock();process.poll.side_effect=[None,None,None,0]
            sleeps=[]
            def sleep(seconds):
                sleeps.append(seconds)
                if len(sleeps)==1:(root/'bank-login-close').write_text('close')
            with patch.object(bank.time,'sleep',side_effect=sleep),patch.object(bank,'request_browser_close') as close:
                bank.hold_login_browser(process,root)
            close.assert_called_once_with(process)
            self.assertEqual(sleeps,[.25,.25,.25])

    def test_browser_exit_releases_lease_and_preserves_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);profile=root/'browser/zujuan';profile.mkdir(parents=True)
            (profile/'local-login-marker').write_text('keep')
            process=Mock();process.poll.return_value=None
            def hold(*args):
                value=json.loads((root/'private/bank-login-state.json').read_text('utf-8'))
                self.assertEqual(value['status'],'ready')
                self.assertIn('普通浏览器',value['message'])
            with patch.object(bank.config,'HOME',root),patch.object(bank,'start_login_browser',return_value=process),patch.object(bank.time,'sleep'),patch.object(bank,'hold_login_browser',side_effect=hold):
                bank.login_main()
            self.assertTrue((profile/'local-login-marker').exists())
            self.assertEqual(json.loads((root/'private/bank-login-state.json').read_text('utf-8'))['status'],'closed')
            lease=bank.acquire_lease(root/'private/course-execution.lock')
            self.assertIsNotNone(lease);lease.close()

    def test_early_browser_exit_is_not_reported_as_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);process=Mock();process.poll.return_value=0
            with patch.object(bank.config,'HOME',root),patch.object(bank,'start_login_browser',return_value=process),patch.object(bank.time,'sleep'),patch.object(bank,'hold_login_browser') as hold:
                bank.login_main()
            hold.assert_not_called()
            self.assertEqual(json.loads((root/'private/bank-login-state.json').read_text('utf-8'))['status'],'failed')

    def test_diagnostic_never_saves_exception_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch.object(bank.config,'HOME',root),patch.object(bank,'start_login_browser',side_effect=OSError('https://private.invalid/?token=secret')):
                bank.login_main()
            self.assertNotIn('secret',(root/'private/bank-login-diagnostic.json').read_text('utf-8'))

    @unittest.skipUnless(bank.os.name=='nt','Windows窗口关闭消息')
    def test_normal_close_targets_only_dedicated_browser_process(self):
        import ctypes
        from ctypes import wintypes
        owners={101:1234,202:5678};sent=[]
        def owner(window,pointer):pointer._obj.value=owners[window]
        user32=SimpleNamespace(
            GetWindowThreadProcessId=Mock(side_effect=owner),
            PostMessageW=Mock(side_effect=lambda *args:sent.append(args)),
            EnumWindows=Mock(side_effect=lambda callback,param:[callback(window,param) for window in owners]))
        with patch.object(ctypes,'WinDLL',return_value=user32):
            bank.request_browser_close(SimpleNamespace(pid=1234))
        self.assertEqual(sent,[(101,0x0010,0,0)])


if __name__=='__main__':unittest.main()
