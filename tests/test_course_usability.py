"""以教师的完整决策流程验收合并确认、取消修改、保存停止与试卷预览。"""
import copy
import io
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock
from docx import Document
from docx.oxml import OxmlElement
from docx.shared import Inches
from docx.oxml.ns import qn
from PIL import Image
from lxml import etree
import test_course_workflow as workflow
from test_course_precision import MATERIAL
from awe.course_workflow import configure,reopen_settings,cancel_settings,choose_search,search_state
from awe.course_existing import existing_plan
from awe.course_core import NeedAction
from awe.course_scope import scope_evidence
from awe.course_preview import paper_preview


class TeacherWorkflowTests(unittest.TestCase):
    def setUp(self):workflow.GuidedWorkflowTests.setUp(self)
    def tearDown(self):workflow.GuidedWorkflowTests.tearDown(self)
    def create(self):return self.manager.create(self.body,False)
    def configure(self,job,review=False,background=False):
        return configure(self.manager,job['id'],{'scope_topics':['动量定理'],'count':1,'question_types':['单选题'],'time_limit':False},job['settings_revision'],background,review_plan=review)

    def test_normal_teacher_flow_needs_one_confirmation_then_exports(self):
        job=self.create();self.assertEqual(job['status'],'needs_settings');self.assertFalse(self.bank.pages)
        done=self.configure(job)
        self.assertEqual(done['status'],'completed',done)
        self.assertEqual(done['export_source'],'xkw_official')
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)
        self.assertEqual(self.model.calls['plan'],1);self.assertEqual(self.exporter.call_count,1)

    def test_optional_plan_can_be_edited_and_cancelled_without_losing_original(self):
        plan=self.configure(self.create(),review=True);self.assertEqual(plan['status'],'needs_blueprint')
        original=copy.deepcopy(plan);edit=reopen_settings(self.manager,plan['id'])
        self.assertEqual(edit['status'],'needs_settings')
        self.assertTrue(edit['settings_return'])
        restored=cancel_settings(self.manager,edit['id'],edit['settings_revision'])
        for key in ('status','blueprint','blueprint_key','precision_base_key','request','message'):
            self.assertEqual(restored[key],original[key],key)
        self.assertEqual(self.model.calls['plan'],1)
        done=self.manager.approve_blueprint(restored['id'],{'objectives':[{'id':item['id'],'target_count':item['target_count'],'question_types':item['question_types'],'focus':item.get('focus','')} for item in restored['blueprint']['objectives']]},restored['blueprint_key'],False)
        self.assertEqual(done['status'],'completed',done)

    def test_cancel_is_revision_checked_and_first_setup_has_no_fake_return(self):
        initial=self.create()
        with self.assertRaises(ValueError):cancel_settings(self.manager,initial['id'],initial['settings_revision'])
        plan=self.configure(initial,review=True);edit=reopen_settings(self.manager,plan['id'])
        with self.assertRaises(ValueError):cancel_settings(self.manager,edit['id'],'stale')
        self.assertEqual(self.manager.store.get(edit['id'])['status'],'needs_settings')
        with self.assertRaises(ValueError):self.configure(edit,review='false')

    def test_stop_during_analysis_saves_material_then_resume_reuses_it(self):
        entered=threading.Event();release=threading.Event()
        def extract(*args):entered.set();release.wait(8);return copy.deepcopy(MATERIAL)
        self.extractor.side_effect=extract
        try:
            job=self.manager.create(self.body,True);self.assertTrue(entered.wait(5))
            pending=self.manager.request_stop(job['id']);self.assertTrue(pending['stop_requested'])
        finally:release.set()
        self.manager.close()
        paused=self.manager.store.get(job['id']);self.assertEqual(paused['status'],'task_paused',paused)
        self.assertTrue((self.manager.store.directory(job['id'])/'课程素材.json').is_file())
        self.assertEqual(self.model.analyze.call_count,0)
        resumed=self.manager.resume(job['id'],False)
        self.assertEqual(resumed['status'],'needs_settings',resumed)
        self.assertEqual(self.extractor.call_count,1)
        self.assertEqual(self.model.analyze.call_count,1)

    def test_queued_task_can_stop_before_its_material_is_read(self):
        entered=threading.Event();release=threading.Event()
        def extract(*args):entered.set();release.wait(8);return copy.deepcopy(MATERIAL)
        self.extractor.side_effect=extract
        try:
            first=self.manager.create(self.body,True);self.assertTrue(entered.wait(5))
            second=self.manager.create({**self.body,'submission_id':'b'*32},True)
            stopped=self.manager.request_stop(second['id']);self.assertEqual(stopped['status'],'task_paused')
        finally:release.set()
        self.manager.close()
        self.assertEqual(self.extractor.call_count,1)
        self.assertFalse((self.manager.store.directory(second['id'])/'课程素材.json').exists())
        self.assertEqual(self.manager.store.get(first['id'])['status'],'needs_settings')

    def test_stop_after_question_review_does_not_repeat_review_on_resume(self):
        job=self.create();entered=threading.Event();release=threading.Event();assess=self.model.assess_questions
        def blocked(*args):entered.set();release.wait(8);return assess(*args)
        self.model.assess_questions=Mock(side_effect=blocked)
        try:
            self.configure(job,background=True);self.assertTrue(entered.wait(5));self.manager.request_stop(job['id'])
        finally:release.set()
        self.manager.close();paused=self.manager.store.get(job['id'])
        self.assertEqual(paused['status'],'task_paused',paused)
        reviewed=self.model.assess_questions.call_count
        done=self.manager.resume(job['id'],False)
        self.assertEqual(done['status'],'completed',done)
        self.assertEqual(self.model.assess_questions.call_count,reviewed)
        self.assertEqual(self.extractor.call_count,1)

    def test_scope_shows_original_excerpt_and_only_real_timestamps(self):
        job=self.create();root=self.manager.store.directory(job['id'])
        from awe.course_core import atomic_json
        atomic_json(root/'课程素材.json',{'transcript':'[01:12]这节课讲动量定理，研究动量变化。','frames':[{'second':72,'text':'动量定理'}]})
        results=scope_evidence(job,root)
        self.assertIn('动量定理',results[0]['matches'][0]['quote'])
        self.assertEqual(results[0]['matches'][0]['second'],72)
        self.assertEqual(results[1]['matches'],[])
        atomic_json(root/'课程素材.json',{'transcript':'这节课讲动量定理。','frames':[]})
        result=scope_evidence(job,root)
        self.assertIsNone(result[0]['matches'][0]['second'])
        self.assertIn('文字匹配',result[0]['notice'])

    def test_stopped_search_can_generate_verified_questions_without_more_search(self):
        job=self.create();entered=threading.Event();release=threading.Event();assess=self.model.assess_questions
        def blocked(*args):entered.set();release.wait(8);return assess(*args)
        self.model.assess_questions=Mock(side_effect=blocked)
        try:
            self.configure(job,background=True);self.assertTrue(entered.wait(5));self.manager.request_stop(job['id'])
        finally:release.set()
        self.manager.close();paused=self.manager.store.get(job['id']);self.assertEqual(paused['status'],'task_paused')
        plan=existing_plan(paused,self.manager.store.directory(job['id']));self.assertEqual(plan['count'],1)
        before=list(self.bank.pages)
        done=choose_search(self.manager,job['id'],'generate',search_state(paused)['revision'],False,generation_revision=plan['revision'])
        self.assertEqual(done['status'],'completed',done);self.assertEqual(self.bank.pages,before)
        self.assertEqual(self.model.calls['assemble'],0)

    def test_preview_preserves_body_table_image_math_and_escapes_text(self):
        path=self.root/'预览.docx';doc=Document();doc.add_paragraph('学生卷 <script>alert(1)</script>')
        doc._element.body.insert(0,etree.Comment('官网文档可能包含XML注释，应忽略'))
        doc.add_table(rows=1,cols=2).cell(0,0).text='原表格内容'
        raw=io.BytesIO();Image.new('RGB',(10,10),'white').save(raw,format='PNG');raw.seek(0);picture=doc.add_picture(raw,width=Inches(.5))
        pict=OxmlElement('w:pict');shape=etree.SubElement(pict,'{urn:schemas-microsoft-com:vml}shape',style='width:15.84pt;height:26.78pt')
        image=etree.SubElement(shape,'{urn:schemas-microsoft-com:vml}imagedata')
        image.set(qn('r:id'),picture._inline.xpath('.//a:blip')[0].get(qn('r:embed')));doc.add_paragraph()._p.append(pict)
        math=OxmlElement('m:oMath');fraction=OxmlElement('m:f')
        for key,value in [('num','1'),('den','2')]:
            part=OxmlElement('m:'+key);run=OxmlElement('m:r');text=OxmlElement('m:t');text.text=value;run.append(text);part.append(run);fraction.append(part)
        math.append(fraction);doc.add_paragraph()._p.append(math);doc.save(path)
        preview=paper_preview(path)
        self.assertIn('&lt;script&gt;',preview['html']);self.assertNotIn('<script>',preview['html'])
        self.assertIn('原表格内容',preview['html']);self.assertIn('data:image/png;base64,',preview['html'])
        self.assertIn('style="width:48.0px"',preview['html'])
        self.assertIn('style="width:21.12px"',preview['html'])
        self.assertIn('<mfrac>',preview['html']);self.assertIn('Word',preview['notice'])


if __name__=='__main__':unittest.main()
