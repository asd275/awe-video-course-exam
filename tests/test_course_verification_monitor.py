"""人工验证后自动恢复：只观察、无重复启动、用户停止与断线均可恢复。"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe.course_jobs import CourseJobs
from awe.course_core import CourseRequest
from awe.course_verification import VerificationMonitor


READY={'checkpoint':True,'page_open':True,'readable':True,'normal_content':1,'verification_signals':[],
    'visible_verification':0,'bank_page':True,'revision':'same-tab'}


class VerificationMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.manager=CourseJobs(root=self.root/'jobs',output=self.root/'out')
        self.job=self.manager.store.create(CourseRequest('https://b23.tv/fixture','适中',1,30));self.identity=self.job['id']
        self.manager.store.update(self.identity,status='needs_manual_verification',auto_verification_resume=True)
        self.resume=Mock(side_effect=self.resumed);self.manager.resume=self.resume
        self.inspect=Mock(return_value=dict(READY));self.connected=Mock(return_value=True)
        self.monitor=VerificationMonitor(self.manager,interval=.01,inspect=self.inspect,connected=self.connected)
        self.manager.verification_monitor=self.monitor
    def tearDown(self):self.manager.close();self.temp.cleanup()
    def resumed(self,identity):return self.manager.store.update(identity,status='queued')
    def wait_for(self,predicate):
        end=time.monotonic()+2
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.005)
        self.fail('monitor did not reach expected state')
    def test_two_stable_normal_reads_resume_once_without_any_user_button(self):
        self.monitor.start(self.identity);self.monitor.start(self.identity)
        self.wait_for(lambda:self.resume.call_count==1);time.sleep(.04)
        self.resume.assert_called_once_with(self.identity);self.assertEqual(self.inspect.call_count,2)
    def test_verification_or_blank_or_login_never_auto_continues(self):
        values=[{**READY,'verification_signals':['请进行验证']},{**READY,'visible_verification':1},
            {**READY,'normal_content':0},{**READY,'bank_page':False},{**READY,'readable':False},{**READY,'login_required':True}]
        self.inspect.side_effect=lambda identity:values[min(self.inspect.call_count-1,len(values)-1)]
        self.monitor.start(self.identity);self.wait_for(lambda:self.inspect.call_count>=7)
        self.resume.assert_not_called()
    def test_stop_cancels_pending_resume_even_if_read_completes_after_stop(self):
        entered=threading.Event();release=threading.Event()
        def blocked(identity):entered.set();release.wait(1);return dict(READY)
        self.inspect.side_effect=blocked;self.monitor.start(self.identity)
        self.assertTrue(entered.wait(1));result=self.manager.request_stop(self.identity);release.set()
        self.assertEqual(result['status'],'task_paused');self.assertFalse(result['auto_verification_resume'])
        self.wait_for(lambda:self.identity not in self.monitor.pending);time.sleep(.04);self.resume.assert_not_called()
    def test_connection_loss_waits_and_reconnect_resumes_without_new_round(self):
        self.connected.return_value=False;self.monitor.start(self.identity);time.sleep(.04)
        self.inspect.assert_not_called();self.resume.assert_not_called()
        self.connected.return_value=True;self.wait_for(lambda:self.resume.call_count==1)
    def test_verified_page_waits_for_backoff_then_auto_resumes_without_new_verification(self):
        remaining=[120];self.monitor.cooldown=lambda:remaining[0]
        self.monitor.start(self.identity)
        self.wait_for(lambda:self.manager.store.get(self.identity).get('verification_phase')=='cooldown')
        self.resume.assert_not_called();self.assertIn('无需再次验证',self.manager.store.get(self.identity)['message'])
        remaining[0]=0;self.wait_for(lambda:self.resume.call_count==1)
        self.assertIsNone(self.manager.store.get(self.identity)['verification_phase'])
    def test_editing_task_or_manual_resume_cancels_old_watch(self):
        self.inspect.return_value={**READY,'normal_content':0};self.monitor.start(self.identity)
        self.wait_for(lambda:self.inspect.call_count>0)
        self.manager.store.update(self.identity,status='needs_settings')
        self.wait_for(lambda:self.identity not in self.monitor.pending);self.resume.assert_not_called()
    def test_different_tab_revision_must_be_stable_before_continuing(self):
        self.inspect.side_effect=[READY,{**READY,'revision':'changed'},READY,READY]
        self.monitor.start(self.identity);self.wait_for(lambda:self.resume.call_count==1)
        self.assertEqual(self.inspect.call_count,4)
    def test_shutdown_cancels_waiting_but_keeps_persisted_choice(self):
        self.inspect.return_value={**READY,'normal_content':0};self.monitor.start(self.identity)
        self.wait_for(lambda:self.inspect.call_count>0);self.monitor.close();time.sleep(.04)
        self.resume.assert_not_called();self.assertTrue(self.manager.store.get(self.identity)['auto_verification_resume'])
    def test_enabling_monitor_requires_assistant_and_never_runs_legacy_browser(self):
        with patch('awe.course_chrome.preference',return_value='extension'):
            from awe.course_core import NeedAction
            with self.assertRaises(NeedAction):self.manager.watch_verification(self.identity)
        self.resume.assert_not_called()


if __name__=='__main__':unittest.main()
