"""官网草稿的中断恢复记录；不访问真实题库。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from awe.course_core import NeedAction,atomic_json
from awe.course_official import DraftMemo,OfficialPaper


class DraftRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.home=patch('awe.config.HOME',self.root);self.home.start()
        self.ids=['12','13'];self.analysis={'precision_key':'offline-checked-paper'}
        self.path=self.root/'private'/'official-current-draft.json'
        atomic_json(self.path,{'题号':['10']})
    def tearDown(self):self.home.stop();self.temp.cleanup()
    def memo(self):return DraftMemo(self.ids,self.analysis)

    def test_addition_is_checkpointed_before_remote_mutation_and_survives_restart(self):
        memo=self.memo();memo.begin(['10']);memo.before_add('12')
        restarted=self.memo()
        self.assertTrue(restarted.owns(['10']))
        self.assertTrue(restarted.owns(['10','12']))
        self.assertFalse(restarted.owns(['10','13']))
        restarted.begin(['10','12']);restarted.before_add('13')
        self.assertTrue(self.memo().owns(['10','12','13']))
        self.assertFalse(self.memo().owns(['10','12','13','99']))

    def test_unrelated_drafts_and_unrecorded_partial_drafts_are_preserved(self):
        for ids in (['99'],['10','99'],['10','12']):
            with self.subTest(ids=ids),self.assertRaises(NeedAction) as caught:self.memo().begin(ids)
            self.assertEqual(caught.exception.status,'needs_export_draft')
            self.assertEqual(json.loads(self.path.read_text('utf-8')),{'题号':['10']})

    def test_pending_record_cannot_authorize_a_different_paper(self):
        memo=self.memo();memo.begin(['10']);memo.before_add('12')
        self.assertFalse(DraftMemo(['12','14'],self.analysis).owns(['10','12']))
        self.assertFalse(DraftMemo(self.ids,{'precision_key':'changed'}).owns(['10','12']))
        self.assertFalse(self.memo().owns(['12','99']))

    def test_finish_validates_exact_ids_and_clears_pending_only_after_success(self):
        memo=self.memo();memo.begin(['10']);memo.before_add('12')
        with self.assertRaises(ValueError):memo.finish(['12','99'])
        self.assertIn('pending',json.loads(self.path.read_text('utf-8')))
        memo.finish(['13','12'])
        self.assertEqual(json.loads(self.path.read_text('utf-8')),{'题号':['13','12']})
        self.assertTrue(self.memo().owns(['12','13']))

    def test_empty_and_malformed_records_do_not_authorize_foreign_content(self):
        for value in ('not-json','[]','{"题号": [true]}','{"pending": {}}'):
            with self.subTest(value=value):
                self.path.write_text(value,'utf-8');memo=self.memo()
                self.assertFalse(memo.owns(['99']))
                self.assertFalse(memo.owns(['12','12']))
                self.assertTrue(memo.owns([]))

    def test_prepare_can_resume_after_remote_add_succeeds_but_local_call_fails(self):
        actual=['10'];page=Mock(url='about:blank');paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda message:None)
        paper.wait_ready=Mock();paper.paper_ids=lambda page:list(actual)
        questions=[{'id':key,'url':'https://zujuan.xkw.com/13q'+key+'.html'} for key in self.ids]
        def fail_after_remote_write(page,identity):
            self.assertIn(identity,json.loads(self.path.read_text('utf-8'))['pending']['attempted_ids'])
            if identity not in actual:actual.append(identity)
            raise NeedAction('official_export_failed','离线模拟：官网加题成功后连接中断')
        paper.add_question=Mock(side_effect=fail_after_remote_write)
        for attempt in range(2):
            with self.assertRaises(NeedAction) as caught:paper.prepare(questions,self.analysis)
            self.assertEqual(caught.exception.status,'official_export_failed')
        self.assertEqual(paper.add_question.call_count,2)
        self.assertEqual(actual,['10','12'])

    def test_resume_reuses_open_editor_without_reloading_verified_page(self):
        page=Mock(url='https://zujuan.xkw.com/zujuan/')
        page.locator.return_value.is_visible.return_value=True
        paper=OfficialPaper(Mock(new_page=Mock(return_value=page)),lambda message:None)
        paper.wait_ready=Mock();paper.paper_ids=lambda page:list(self.ids)
        result=paper.prepare([{'id':key} for key in self.ids],self.analysis)
        self.assertEqual(result,self.ids)
        page.goto.assert_not_called()


if __name__=='__main__':unittest.main()
