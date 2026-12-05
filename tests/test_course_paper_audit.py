"""整卷复核协议与纠错检查；模型均为离线替身。"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from awe.course_core import CourseRequest,NeedAction
from awe.course_precision import validate_paper_audit
from awe.course_paper_audit import checked_paper_audit
from awe.course_resume import StageMemo
from test_course_jobs import REQUEST


APPROVED={'approved':True,'feedback':'离线复核通过','duplicate_ids':[],'out_of_scope_ids':[],'incomplete_ids':[]}


class PaperAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.memo=StageMemo(Path(self.temp.name),'offline-pool')
        self.questions=[{'id':'20497618','text':'离线题甲'},{'id':'10456119','text':'离线题乙'}]
        self.plan={'objectives':[],'accepted_adjustments':{'actual_count':2}}
        self.request=CourseRequest.from_dict(REQUEST);self.model=Mock();self.stage=Mock()
        self.model.audit_paper.return_value=copy.deepcopy(APPROVED)
    def tearDown(self):self.temp.cleanup()
    def check(self):
        return checked_paper_audit(lambda:self.model,self.plan,self.questions,self.request,[],self.memo,self.stage)

    def test_integer_and_text_ids_are_canonicalized_without_losing_rejections(self):
        raw={**APPROVED,'approved':False,'duplicate_ids':[20497618,' 20497618 '],
            'out_of_scope_ids':['10456119'],'incomplete_ids':[10456119]}
        result=validate_paper_audit(raw,self.questions)
        self.assertEqual(result['duplicate_ids'],['20497618'])
        self.assertEqual(result['out_of_scope_ids'],['10456119'])
        self.assertEqual(result['incomplete_ids'],['10456119'])
        self.assertFalse(result['approved']);self.assertEqual(raw['duplicate_ids'][0],20497618)

    def test_unknown_ordinal_bool_float_and_malformed_fields_are_never_accepted(self):
        for value in (['99999999'],[1],[True],[20497618.0],[{'id':'20497618'}],None,'20497618'):
            for field in ('duplicate_ids','out_of_scope_ids','incomplete_ids'):
                with self.subTest(value=value,field=field),self.assertRaises(ValueError):
                    validate_paper_audit({**APPROVED,field:value},self.questions)
        for patch in ({'approved':'true'},{'feedback':''},{'duplicate_ids':None}):
            with self.subTest(patch=patch),self.assertRaises(ValueError):validate_paper_audit({**APPROVED,**patch},self.questions)

    def test_invalid_id_is_repaired_with_field_error_draft_and_current_allowed_ids(self):
        bad={**APPROVED,'duplicate_ids':['99999999']}
        self.model.audit_paper.side_effect=[bad,copy.deepcopy(APPROVED)]
        self.assertTrue(self.check()['approved']);self.assertEqual(self.model.audit_paper.call_count,2)
        context=self.model.audit_paper.call_args.args[0]
        self.assertIn('duplicate_ids',context['paper_audit_feedback'])
        self.assertIn('99999999',context['paper_audit_feedback'])
        self.assertEqual(context['paper_audit_draft'],bad)
        self.assertEqual(context['paper_audit_allowed_ids'],[q['id'] for q in self.questions])
        self.assertNotIn('paper_audit_feedback',self.plan)

    def test_bad_json_is_retried_but_model_connection_errors_are_not(self):
        self.model.audit_paper.side_effect=[NeedAction('selection_invalid','JSON不完整'),copy.deepcopy(APPROVED)]
        self.assertTrue(self.check()['approved']);self.assertEqual(self.model.audit_paper.call_count,2)
        self.questions[0]['text']='另一版原题'
        self.model.audit_paper.reset_mock();self.model.audit_paper.side_effect=NeedAction('needs_model','离线连接失败')
        with self.assertRaises(NeedAction) as raised:self.check()
        self.assertEqual(raised.exception.status,'needs_model');self.assertEqual(self.model.audit_paper.call_count,1)

    def test_bounded_failure_resumes_saved_draft_without_losing_context(self):
        bad={**APPROVED,'out_of_scope_ids':['99999999']}
        self.model.audit_paper.return_value=bad
        with self.assertRaises(NeedAction) as raised:self.check()
        self.assertEqual(raised.exception.status,'selection_invalid')
        self.assertIn('out_of_scope_ids',str(raised.exception));self.assertEqual(self.model.audit_paper.call_count,3)
        saved=self.memo.read('整卷复核草稿.json',{})
        self.assertEqual(saved['audit'],bad);self.assertEqual(len(saved['validation_errors']),3)
        self.model.audit_paper.return_value=copy.deepcopy(APPROVED)
        self.assertTrue(self.check()['approved'])
        self.assertEqual(self.model.audit_paper.call_args.args[0]['paper_audit_draft'],bad)

    def test_real_numeric_failure_draft_is_reused_and_unknown_ids_still_require_repair(self):
        raw={**APPROVED,'approved':False,'duplicate_ids':[20497618]}
        self.memo.save('整卷复核草稿.json',{'selected_ids':[q['id'] for q in self.questions],'audit':raw})
        self.assertEqual(self.check()['duplicate_ids'],['20497618']);self.model.audit_paper.assert_not_called()
        self.questions=[self.questions[1]]
        self.assertTrue(self.check()['approved']);self.assertEqual(self.model.audit_paper.call_count,1)
        self.assertNotIn('paper_audit_draft',self.model.audit_paper.call_args.args[0])

    def test_cache_is_invalidated_for_changed_question_requirements_and_plan(self):
        self.check();self.check();self.assertEqual(self.model.audit_paper.call_count,1)
        self.questions[0]['text']='原题发生变化';self.check()
        self.plan['objectives']=[{'id':'o1'}];self.check()
        self.request=CourseRequest.from_dict({**REQUEST,'requirements':'新增要求'});self.check()
        self.assertEqual(self.model.audit_paper.call_count,4)

    def test_genuine_rejection_is_not_repaired_or_silently_approved(self):
        rejected={**APPROVED,'approved':False,'feedback':'仍不满足用户要求'}
        self.model.audit_paper.return_value=rejected
        self.assertFalse(self.check()['approved']);self.assertEqual(self.model.audit_paper.call_count,1)
        self.assertFalse(self.check()['approved']);self.assertEqual(self.model.audit_paper.call_count,2)


if __name__=='__main__':unittest.main()
