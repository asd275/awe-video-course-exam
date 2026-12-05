"""官网下载中断后的本地恢复检查，使用离线原生文档替身。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from docx import Document
from awe import course_official as official
from awe.course_core import CourseRequest,NeedAction
from test_course_jobs import QUESTION,REQUEST


class DownloadResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.home=patch.object(official.config,'HOME',self.root/'state');self.home.start()
        self.output=self.root/'out'/'job';self.analysis={'title':'测试'}
        self.request=CourseRequest.from_dict(REQUEST);self.calls=[];self.fail_teacher=False
        self.payloads={}
        for teacher in (False,True):
            doc=Document();doc.add_paragraph('离线官网下载替身');doc.add_paragraph('1．测试题干')
            if teacher:doc.add_paragraph('参考答案');doc.add_paragraph('1．A');doc.add_paragraph('【详解】离线官方解析正文')
            path=self.root/('teacher.docx' if teacher else 'student.docx');doc.save(path);self.payloads[teacher]=path.read_bytes()
    def tearDown(self):self.home.stop();self.temp.cleanup()
    def factory(self):
        test=self
        class FakePaper:
            def __init__(self,*args):self.page=Mock()
            def prepare(self,*args):test.calls.append('prepare');return ['12']
            def set_title(self,title):test.calls.append('title')
            def download(self,questions,request,title,teacher,path,**kwargs):
                test.calls.append('teacher' if teacher else 'student')
                if teacher and test.fail_teacher:
                    test.fail_teacher=False;raise NeedAction('official_export_failed','离线教师版下载中断')
                Path(path).write_bytes(test.payloads[teacher])
                if kwargs.get('on_download'):kwargs['on_download'](path,'123',['12'])
                return '123'
        return FakePaper
    def export(self,request=None):
        with patch.object(official,'OfficialPaper',self.factory()):
            return official.export_official_paper(None,[QUESTION],self.analysis,request or self.request,self.output)
    def test_teacher_retry_reuses_student_download(self):
        self.fail_teacher=True
        with self.assertRaises(NeedAction):self.export()
        files=self.export()
        self.assertEqual(self.calls.count('student'),1)
        self.assertEqual(self.calls.count('teacher'),2)
        self.assertEqual(Path(files['student']).read_bytes(),self.payloads[False])
    def test_packaging_failure_retry_needs_no_browser_or_download(self):
        with patch.object(official,'package_downloads',side_effect=OSError('离线打包失败')):
            with self.assertRaises(OSError):self.export()
        with patch.object(official,'OfficialPaper',side_effect=AssertionError('已有两份官网文档，不应打开浏览器')):
            files=official.export_official_paper(None,[QUESTION],self.analysis,self.request,self.output)
        self.assertTrue(Path(files['bundle']).is_file())
        self.assertEqual(self.calls.count('student'),1);self.assertEqual(self.calls.count('teacher'),1)
    def test_tampered_download_is_not_reused(self):
        self.export()
        path=self.root/'state'/'private'/'official-downloads'/'job'/'student.docx'
        doc=Document(path);doc.add_paragraph('模拟文件被改动');doc.save(path)
        # 同时移开公开副本，保证检查的是暂存文件而不是完整公开副本。
        (self.output/'官网导出记录.json').unlink()
        self.export()
        self.assertEqual(self.calls.count('student'),2)
        self.assertEqual(self.calls.count('teacher'),1)
    def test_changed_requirements_do_not_reuse_previous_download(self):
        self.export()
        changed=CourseRequest.from_dict({**REQUEST,'requirements':'只选概念题'})
        self.export(changed)
        self.assertEqual(self.calls.count('student'),2);self.assertEqual(self.calls.count('teacher'),2)

    def test_reference_content_change_invalidates_downloads_and_records_usage(self):
        self.request=CourseRequest.from_dict({**REQUEST,'reference_ids':['a'*32]})
        self.analysis.update(references_key='旧资料内容',references=[{'id':'a'*32,'name':'课堂.txt','sha256':'原件校验值','warnings':[],'partial':True}],
            reference_usage=[{'id':'a'*32,'name':'课堂.txt','usage':'强调位移关系'}])
        files=self.export()
        self.assertEqual(Path(files['student']).read_bytes(),self.payloads[False])
        import json,zipfile
        usage=json.loads(Path(files['references']).read_text('utf-8'))
        self.assertEqual(usage['资料'][0]['name'],'课堂.txt');self.assertTrue(usage['资料'][0]['partial'])
        with zipfile.ZipFile(files['bundle']) as archive:
            self.assertIn('参考资料使用说明.json',archive.namelist());self.assertNotIn('source.txt',archive.namelist())
        self.analysis['references_key']='已变化的资料内容'
        self.export()
        self.assertEqual(self.calls.count('student'),2);self.assertEqual(self.calls.count('teacher'),2)

    def test_precision_plan_change_invalidates_download_and_includes_teaching_report(self):
        self.analysis.update(precision_key='第一版目标',blueprint={'policy':'只考已教方法'},precision_report={'paper_audit':{'approved':True}})
        files=self.export()
        self.assertIn('precision',files)
        self.assertEqual(Path(files['student']).read_bytes(),self.payloads[False])
        self.analysis['precision_key']='调整后的目标'
        self.export()
        self.assertEqual(self.calls.count('student'),2);self.assertEqual(self.calls.count('teacher'),2)
    def test_legacy_verified_public_files_can_recover_without_browser(self):
        student=self.root/'student.docx';teacher=self.root/'teacher.docx'
        receipt={'题号':['12'],'官网试卷编号':'123','试卷标题':'测试专项训练（适中，1题，限时5分钟）'}
        official.package_downloads(student,teacher,[QUESTION],self.analysis,self.request,self.output,receipt)
        with patch.object(official,'OfficialPaper',side_effect=AssertionError('已有官网成品，不应打开浏览器')):
            files=official.restore_official_paper([QUESTION],self.analysis,self.request,self.output)
        self.assertTrue(Path(files['bundle']).is_file())

    def test_legacy_export_without_reference_key_cannot_be_adopted_for_new_references(self):
        receipt={'题号':['12'],'官网试卷编号':'123','试卷标题':'测试专项训练（适中，1题，限时5分钟）'}
        official.package_downloads(self.root/'student.docx',self.root/'teacher.docx',[QUESTION],self.analysis,self.request,self.output,receipt)
        changed=CourseRequest.from_dict({**REQUEST,'reference_ids':['a'*32]})
        self.assertIsNone(official.restore_official_paper([QUESTION],{**self.analysis,'references_key':'新增资料'},changed,self.output))
    def test_changed_question_content_cannot_adopt_older_public_export(self):
        self.export()
        changed={**QUESTION,'body_html':'<p>同一题号的题干内容已经更新</p>'}
        with patch.object(official,'OfficialPaper',self.factory()):
            official.export_official_paper(None,[changed],self.analysis,self.request,self.output)
        self.assertEqual(self.calls.count('student'),2);self.assertEqual(self.calls.count('teacher'),2)
    def test_matching_draft_visits_only_group_center(self):
        context=Mock();page=context.new_page.return_value
        page.url='about:blank'
        page.evaluate.return_value=['12']
        paper=official.OfficialPaper(context,lambda text:None)
        with patch.object(paper,'wait_ready'):
            ids=paper.prepare([QUESTION],self.analysis)
        self.assertEqual(ids,['12'])
        self.assertEqual(page.goto.call_count,1)
        self.assertEqual(page.goto.call_args.args[0],'https://zujuan.xkw.com/zujuan/')


if __name__=='__main__':unittest.main()
