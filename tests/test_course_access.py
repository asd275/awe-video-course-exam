"""固定请求间隔和验证后的退让；用虚拟时钟，不访问官网或等待真实分钟。"""
import tempfile
import unittest
from pathlib import Path
from awe.course_access import SiteAccess
from awe.course_core import NeedAction


class SiteAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'site.json';self.now=1000.0
        self.policy=SiteAccess(self.path,clock=lambda:self.now,sleep=self.advance)
    def tearDown(self):self.temp.cleanup()
    def advance(self,seconds):self.now+=seconds
    def test_navigation_spacing_is_shared_across_new_policy_instances(self):
        self.policy.before_navigation();self.assertEqual(self.now,1000)
        second=SiteAccess(self.path,clock=lambda:self.now,sleep=self.advance)
        second.before_navigation();self.assertEqual(self.now,1006)
        self.assertEqual(second.read()['navigation_count'],2)
    def test_repeated_challenges_extend_backoff_but_not_duplicate_unwind(self):
        self.policy.challenge('task',1);self.assertEqual(self.policy.remaining(),30)
        self.policy.challenge('task',1);self.assertEqual(self.policy.remaining(),30)
        self.now+=6;self.policy.challenge('task',2);self.assertEqual(self.policy.remaining(),120)
        self.now+=6;self.policy.challenge('task',3);self.assertEqual(self.policy.remaining(),300)
        self.now+=6;self.policy.challenge('task',4);self.assertEqual(self.policy.remaining(),600)
    def test_new_request_cannot_run_during_validation_backoff_and_stop_is_responsive(self):
        self.policy.challenge('task',1)
        def stop(seconds):raise NeedAction('task_paused','用户停止')
        with self.assertRaises(NeedAction):self.policy.before_navigation(stop)
        self.assertNotIn('last_navigation',self.policy.read());self.assertEqual(self.now,1000)
        self.policy.before_navigation();self.assertEqual(self.now,1030)
    def test_challenge_history_expires_without_changing_browser_or_identity(self):
        self.policy.challenge('task',1);self.now+=601;self.policy.challenge('task',2)
        self.assertEqual(self.policy.remaining(),30)
        self.assertEqual(set(self.policy.read()),{'challenge_events','challenge_at','last_challenge','not_before'})
    def test_confirmed_manual_verification_removes_program_wait_but_keeps_navigation_spacing(self):
        self.policy.before_navigation()
        for tab in range(4):self.policy.challenge('task',tab)
        self.assertEqual(self.policy.remaining(),600)
        self.policy.verified('task','stable-tab')
        self.assertEqual(self.policy.remaining(),0)
        self.policy.before_navigation();self.assertEqual(self.now,1006)
        self.policy.verified('task','stable-tab');self.assertEqual(self.policy.remaining(),0)
        self.policy.challenge('task',99);self.assertGreater(self.policy.remaining(),0)
        self.policy.verified('task','stable-tab');self.assertEqual(self.policy.remaining(),0)


if __name__=='__main__':unittest.main()
