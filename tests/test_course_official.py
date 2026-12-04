"""官网文件完整性与来源记录测试，示例文档仅用于离线检查。"""
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from docx import Document
from awe.course_core import CourseRequest
from awe import course_official


class OfficialTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def document(self,name,teacher=False):
        path=self.root/name
        doc=Document();doc.add_paragraph('离线测试专用')
        doc.add_paragraph('1．测试题干')
        if teacher:
            doc.add_paragraph('参考答案');doc.add_paragraph('1．A');doc.add_paragraph('【详解】测试解析正文')
        doc.save(path)
        return path
    def test_rejects_html_disguised_as_word(self):
        path=self.root/'wrong.docx';path.write_text('<html>安全验证</html>','utf-8')
        with self.assertRaises(ValueError):course_official.validate_download(path,1,False)
    def test_rejects_teacher_without_official_solution(self):
        with self.assertRaises(ValueError):course_official.validate_download(self.document('empty.docx'),1,True)
    def test_rejects_answers_in_student_paper(self):
        with self.assertRaises(ValueError):course_official.validate_download(self.document('leak.docx',True),1,False)
    def test_rejects_wrong_question_count(self):
        with self.assertRaises(ValueError):course_official.validate_download(self.document('count.docx'),2,False)
    def test_rejects_wrong_or_duplicate_official_question_ids(self):
        for ids in (['1','3'],['1','1']):
            with self.assertRaises(ValueError):course_official.validate_paper_ids(ids,['1','2'])
    def test_packaging_preserves_download_bytes_and_records_hash(self):
        student=self.document('download-student.docx');teacher=self.document('download-teacher.docx',True)
        original=[student.read_bytes(),teacher.read_bytes()]
        question={'id':'12','url':'https://zujuan.xkw.com/13q12.html','difficulty':'容易','coefficient':.9,'type':'单选题','source':'离线测试来源'}
        request=CourseRequest('https://b23.tv/test','容易',1,30,'以概念辨析为主')
        files=course_official.package_downloads(student,teacher,[question],{'title':'测试'},request,self.root/'out',{'题号':['12'],'官网试卷编号':None})
        for key,data in zip(('student','teacher'),original):self.assertEqual(Path(files[key]).read_bytes(),data)
        receipt=json.loads(Path(files['receipt']).read_text('utf-8'))
        self.assertEqual(receipt['导出方式'],'学科网官网组卷下载')
        self.assertEqual(receipt['用户补充要求'],request.requirements)
        self.assertEqual(receipt['文件']['student']['SHA256'],hashlib.sha256(original[0]).hexdigest())
        with zipfile.ZipFile(files['bundle']) as archive:self.assertIsNone(archive.testzip())

    def browser_download(self,free=True):
        from playwright.sync_api import sync_playwright
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from threading import Thread
        raw=self.document('fixture.docx').read_bytes()
        radios=''.join(f'<div onclick="document.querySelectorAll(\'[name={name}]\').forEach(e=>e.parentNode.classList.remove(\'radio--checked\'));this.classList.add(\'radio--checked\')"><input hidden id="{key}" name="{name}">选项</div>' for key,name in [('normal','mode'),('student','mode'),('isNo','delete'),('notShowOrigin','origin')])
        selectors=''.join(f'<div class="tk-selector"><div class="selector__current" onclick="this.nextElementSibling.nextElementSibling.hidden=false">{value}</div><select name="{name}"></select><ul class="selector__items" hidden><li value="{value}" onclick="this.parentNode.hidden=true">{value}</li></ul></div>' for name,value in [('papersize','A4'),('docversion','docx')])
        frame=f'''<input name="paperTitle">{radios}
          <div hidden><input type="checkbox" id="downParse"><label for="downParse">解析</label><input type="checkbox" id="downExplainQrCode"><label for="downExplainQrCode">二维码</label></div>
          <input type="checkbox" id="tag3"><label for="tag3">阶段小测</label>{selectors}
          <a id="btnDownloadPaper" href="/fixture.docx" download="官方测试.docx">{'免费下载' if free else '付费下载'}</a>
          <a href="#" onclick="parent.document.querySelector('iframe').remove()">关闭</a>'''
        top='''<script>window.ZujuanCom={Paper:{GetQuesIDList:()=>['12']}}</script><a data-action="downloadPaper" onclick="let f=document.createElement('iframe');f.src='/dialog/downloadword';document.body.appendChild(f)">下载</a>'''
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                data=raw if self.path=='/fixture.docx' else (frame if self.path.startswith('/dialog/downloadword') else top).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type','application/vnd.openxmlformats-officedocument.wordprocessingml.document' if self.path=='/fixture.docx' else 'text/html; charset=utf-8')
                if self.path=='/fixture.docx':self.send_header('Content-Disposition','attachment; filename=fixture.docx')
                self.end_headers();self.wfile.write(data)
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            context=browser.new_context(accept_downloads=True)
            official=course_official.OfficialPaper(context,lambda text:None)
            official.page.set_default_timeout(1200)
            official.page.goto(f'http://127.0.0.1:{server.server_port}/zujuan/')
            path=self.root/'result.docx'
            try:
                official.download([{'id':'12'}],CourseRequest('https://b23.tv/test','容易',1,30),'测试',False,path)
                self.assertEqual(path.read_bytes(),raw)
            finally:
                browser.close();server.shutdown();server.server_close();thread.join()

    def test_student_download_does_not_click_hidden_solution_controls(self):
        self.browser_download()

    def test_paid_download_is_blocked_before_request(self):
        from awe.course_core import NeedAction
        with self.assertRaises(NeedAction) as caught:self.browser_download(False)
        self.assertEqual(caught.exception.status,'needs_export_permission')
        self.assertFalse((self.root/'result.docx').exists())


if __name__=='__main__':unittest.main()
