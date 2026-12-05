"""实际处理计时：暂停、恢复、崩溃与历史任务，不依赖真实等待。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from awe.course_core import CourseRequest,JobStore,atomic_json
from test_course_jobs import REQUEST


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.store=JobStore(self.root);self.job=self.store.create(CourseRequest.from_dict(REQUEST))
        self.identity=self.job['id'];self.now=100.0
        self.clock=patch('awe.course_core.time',SimpleNamespace(monotonic=lambda:self.now));self.clock.start()
    def tearDown(self):self.clock.stop();self.temp.cleanup()
    def begin(self):
        self.store.update(self.identity,status='queued');return self.store.begin_processing(self.identity)

    def test_processing_accumulates_across_runs_without_queue_or_confirmation_wait(self):
        self.store.update(self.identity,status='queued');self.now=5000
        self.store.begin_processing(self.identity);self.now+=90
        paused=self.store.update(self.identity,status='needs_settings')
        self.assertEqual(paused['processing_seconds'],90)
        self.now+=86400;self.store.update(self.identity,settings_revision='new')
        self.assertEqual(self.store.get(self.identity)['processing_seconds'],90)
        self.begin();self.now+=35
        completed=self.store.update(self.identity,status='completed')
        self.assertEqual(completed['processing_seconds'],125)
        self.assertTrue(completed['processing_time_complete']);self.assertTrue(completed['completed_at'])
        self.now+=300;self.store.update(self.identity,message='读取记录不会增加耗时')
        self.assertEqual(self.store.get(self.identity)['processing_seconds'],125)

    def test_failure_and_resume_are_included_and_progress_survives_store_restart(self):
        self.begin();self.now+=12
        self.store.update(self.identity,status='official_export_failed')
        self.store=JobStore(self.root);self.now+=1000
        self.begin();self.now+=8
        completed=self.store.update(self.identity,status='completed')
        self.assertEqual(completed['processing_seconds'],20)
        self.assertTrue(completed['processing_time_complete'])

    def test_abrupt_interruption_keeps_last_checkpoint_and_labels_partial_time(self):
        self.begin();self.now+=12;self.store.update(self.identity,message='进度落盘')
        path=self.store.directory(self.identity)/'job.json'
        raw=json.loads(path.read_text('utf-8'));raw['owner_pid']=-1;atomic_json(path,raw)
        self.store=JobStore(self.root);self.now+=200
        interrupted=self.store.get(self.identity)
        self.assertEqual(interrupted['status'],'interrupted')
        self.assertFalse(interrupted['processing_time_complete'])
        self.begin();self.now+=5
        completed=self.store.update(self.identity,status='completed')
        self.assertEqual(completed['processing_seconds'],17)
        self.assertFalse(completed['processing_time_complete'])

    def test_legacy_completed_time_is_not_invented_and_resumed_legacy_is_partial(self):
        path=self.store.directory(self.identity)/'job.json'
        raw=dict(self.job);raw.pop('processing_seconds');raw.pop('processing_time_complete')
        raw['status']='completed';atomic_json(path,raw)
        self.assertNotIn('processing_seconds',self.store.get(self.identity))
        self.begin();self.now+=3
        completed=self.store.update(self.identity,status='completed')
        self.assertEqual(completed['processing_seconds'],3)
        self.assertFalse(completed['processing_time_complete'])


if __name__=='__main__':unittest.main()
