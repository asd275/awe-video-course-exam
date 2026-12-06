"""自动组卷的输入、来源、恢复与文档隔离检查，测试片段不用于正式试卷。"""
import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path


class CourseTests(unittest.TestCase):
    def test_empty_lease_is_exclusive_without_initialization_writes(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        core=self.module('course_core')
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'empty.lock';first=core.acquire_lease(path)
            self.assertIsNotNone(first);original_stat=Path.stat
            def stale_stat(target,*args,**kwargs):
                return SimpleNamespace(st_size=0) if target==path else original_stat(target,*args,**kwargs)
            try:
                with patch.object(Path,'stat',stale_stat):self.assertIsNone(core.acquire_lease(path))
            finally:first.close()
            self.assertEqual(path.stat().st_size,0)
            second=core.acquire_lease(path)
            self.assertIsNotNone(second);second.close()

    def test_simultaneous_first_lease_claims_have_exactly_one_owner(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        core=self.module('course_core');start=threading.Barrier(8);attempted=threading.Barrier(8)
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'new.lock'
            def claim(_):
                start.wait(timeout=3);lease=core.acquire_lease(path)
                try:attempted.wait(timeout=3);return lease is not None
                finally:
                    if lease:lease.close()
            with ThreadPoolExecutor(max_workers=8) as pool:owners=list(pool.map(claim,range(8)))
            self.assertEqual(sum(owners),1);self.assertEqual(path.stat().st_size,0)

    def test_math_only_answer_image_keeps_source_evidence_without_fabricating_ocr_text(self):
        from PIL import Image,ImageDraw
        from unittest.mock import Mock
        bank=self.module('course_bank')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'offline-answer.png';image=Image.new('RGB',(400,200),'white')
            ImageDraw.Draw(image).text((100,25),'x = 2',fill='black');image.save(path)
            text='答案 详解 根据题目条件确定研究对象并计算冲量与动量变化，列出对应关系再求解并核对结果，全部为离线测试材料。'
            reader=bank.QuestionBank(None);reader.read_image=Mock(return_value=text)
            stamp=(str(path),path.stat().st_mtime_ns,path.stat().st_size)
            reader.ocr_layouts[stamp]=[
                {'text':'答案','confidence':.99,'box':[[0,15],[40,15],[40,40],[0,40]]},
                {'text':'详解','confidence':.99,'box':[[0,90],[40,90],[40,115],[0,115]]}]
            checked=reader.check_answer_image(path)
            self.assertFalse(checked['answer_ocr_complete']);self.assertTrue(checked['source_answer_region_present'])
            self.assertEqual(reader.read_image(path),text)
            image=Image.new('RGB',(400,200),'white');image.save(path)
            changed=(str(path),path.stat().st_mtime_ns,path.stat().st_size);reader.ocr_layouts[changed]=reader.ocr_layouts[stamp]
            with self.assertRaises(ValueError):reader.check_answer_image(path)
            reader.read_image=Mock(return_value='请先登录后查看答案，访问异常')
            with self.assertRaises(self.module('course_core').NeedAction):reader.check_answer_image(path)

    def test_answer_region_evidence_is_bound_to_original_image_hash(self):
        import hashlib
        from PIL import Image
        resume=self.module('course_resume')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'answer.png';Image.new('RGB',(20,20),'white').save(path)
            q=self.question(answer_html='<img src="media/answer.png">',media={'media/answer.png':str(path)},
                answer_image_checks={'media/answer.png':{'answer_ocr_complete':False,'source_answer_region_present':True,'SHA256':hashlib.sha256(path.read_bytes()).hexdigest()}})
            self.assertTrue(resume.usable_question(resume.seal_question(q)))
            Image.new('RGB',(20,20),'black').save(path)
            with self.assertRaises(ValueError):resume.seal_question(q)

    def module(self, name):
        self.assertIsNotNone(importlib.util.find_spec('awe.'+name), '自动组卷模块尚未实现')
        return importlib.import_module('awe.'+name)

    def question(self, identity='12', **changes):
        value={'id':identity,'url':f'https://zujuan.xkw.com/13q{identity}.html',
               'difficulty':'适中','coefficient':0.65,'type':'单选题','source':'测试来源',
               'body_html':'<p>测试用原始题干</p><table><tr><td>A．测试选项</td></tr></table>',
               'answer_html':'<p>【答案】C【详解】官方答案测试片段，仅用于软件核验。</p>','answer_verified':True,'media':{}}
        value.update(changes)
        return value

    def test_request_limits(self):
        m=self.module('course_core')
        r=m.CourseRequest.from_dict({'url':'https://www.bilibili.com/video/BV1BDKA64E8L/?p=2','count':15,'minutes':40,'difficulty':'中等'})
        self.assertEqual(r.difficulty,'适中')
        for bad in [0,True,61,1.5]:
            with self.assertRaises(ValueError):
                m.CourseRequest.from_dict({'url':r.url,'count':bad})
        with self.assertRaises(ValueError):
            m.CourseRequest.from_dict({'url':'https://example.com/a'})

    def test_share_and_episode(self):
        m=self.module('course_media')
        self.assertEqual(m.video_identity('https://www.bilibili.com/video/BV1BDKA64E8L/?p=2'),('BV1BDKA64E8L',2))
        with self.assertRaises(ValueError):m.video_identity('https://evil.example/BV1BDKA64E8L')

    def test_real_id_whitelist(self):
        m=self.module('course_core')
        q=self.question()
        self.assertEqual(m.validate_selection(['12'],[q],1,'适中'),[q])
        for ids in [['999'],['12','12'],[]]:
            with self.assertRaises(ValueError):m.validate_selection(ids,[q],1,'适中')

    def test_incomplete_questions_rejected(self):
        m=self.module('course_core')
        for q in [self.question(answer_html=''),self.question(source=''),
                  self.question(answer_html='<div> </div>'),self.question(body_html='<p></p>'),
                  self.question(body_html='<p>如图<img src="media/missing.png"></p>'),
                  self.question(difficulty='困难'),self.question(url='https://example.com/q12')]:
            with self.assertRaises(ValueError):m.validate_selection(['12'],[q],1,'适中')

    def test_interrupted_job_is_recoverable(self):
        m=self.module('course_core')
        with tempfile.TemporaryDirectory() as temp:
            store=m.JobStore(Path(temp)); req=m.CourseRequest.from_dict({'url':'https://b23.tv/abc'})
            job=store.create(req);store.update(job['id'],status='running',stage='筛选题目')
            restored=m.JobStore(Path(temp)).get(job['id'])
            self.assertEqual(restored['status'],'interrupted')
            self.assertEqual(restored['stage'],'筛选题目')
            with self.assertRaises(ValueError):store.get('../private')

    def test_student_teacher_separation(self):
        m=self.module('course_render'); core=self.module('course_core')
        from docx import Document
        with tempfile.TemporaryDirectory() as temp:
            request=core.CourseRequest.from_dict({'url':'https://b23.tv/abc','count':1,'minutes':5})
            files=m.render_course_paper([self.question()],{'title':'测试课程'},request,Path(temp))
            student='\n'.join(p.text for p in Document(files['student']).paragraphs)
            teacher='\n'.join(p.text for p in Document(files['teacher']).paragraphs)
            self.assertIn('测试用原始题干',student)
            self.assertNotIn('官方答案测试片段',student)
            self.assertIn('官方答案测试片段',teacher)
            self.assertTrue(Path(files['sources']).exists())

    def test_render_keeps_question_images(self):
        m=self.module('course_render');core=self.module('course_core')
        from PIL import Image
        from docx import Document
        with tempfile.TemporaryDirectory() as temp:
            image=Path(temp)/'formula.png';Image.new('RGB',(120,30),'white').save(image)
            q=self.question(body_html='<p>测试公式<img src="media/f.png"/></p>',media={'media/f.png':str(image)})
            req=core.CourseRequest.from_dict({'url':'https://b23.tv/abc','count':1})
            files=m.render_course_paper([q],{'title':'测试课程'},req,Path(temp)/'out')
            self.assertEqual(len(Document(files['student']).inline_shapes),1)

    def test_secret_not_in_public_settings(self):
        m=self.module('course_ai')
        with tempfile.TemporaryDirectory() as temp:
            target=Path(temp)/'model.json'
            m.save_settings({'api_key':'仅用于单元检查的密钥','model':'deepseek-flash'},target)
            self.assertNotIn('api_key',m.public_settings(target))
            self.assertTrue(m.public_settings(target)['has_key'])

    def test_answer_url_token_is_not_preserved(self):
        m=self.module('course_bank')
        html='<img src="https://imzujuan.xkw.com/getAnswerAndParse/12/13/x?token=private"/>'
        replaced=m.rewrite_media(html,lambda url:'media/answer.png')
        self.assertNotIn('token=',replaced)
        self.assertIn('media/answer.png',replaced)

    def test_transparent_formula_is_composited_on_white(self):
        m=self.module('course_bank')
        import io
        from PIL import Image
        from types import SimpleNamespace
        data=io.BytesIO();im=Image.new('RGBA',(20,20),(0,0,0,0));im.putpixel((10,10),(0,0,0,255));im.save(data,'PNG')
        response=SimpleNamespace(ok=True,status=200,body=lambda:data.getvalue())
        from unittest.mock import Mock
        context=SimpleNamespace(new_page=lambda:Mock(),request=SimpleNamespace(get=lambda *a,**k:response))
        with tempfile.TemporaryDirectory() as temp:
            q=self.question(body_html='<img src="https://imzujuan.xkw.com/test-formula.png">')
            value=m.QuestionBank(context).materialize(q,temp)
            with Image.open(next(iter(value['media'].values()))) as result:
                self.assertEqual(result.getpixel((0,0)),(255,255,255))
                self.assertEqual(result.getpixel((10,10)),(0,0,0))

    def test_plaintext_answer_response_is_not_silently_discarded_as_an_unsuitable_question(self):
        from unittest.mock import Mock
        from types import SimpleNamespace
        bank=self.module('course_bank');core=self.module('course_core')
        response=SimpleNamespace(ok=True,status=200,body=lambda:b'not an image reply')
        context=SimpleNamespace(new_page=lambda:Mock(),request=SimpleNamespace(get=lambda *a,**k:response))
        question=self.question(answer_html='<div><img src="https://imzujuan.xkw.com/getAnswerAndParse/11/12/test"></div>')
        with tempfile.TemporaryDirectory() as directory,self.assertRaises(core.NeedAction) as error:
            bank.QuestionBank(context).snapshot(question,directory)
        self.assertEqual(error.exception.status,'needs_network')
        self.assertIn('未将获取失败记为不适配题目',str(error.exception))

    def test_semantic_underline_survives_cleaning_and_rendering(self):
        bank=self.module('course_bank');render=self.module('course_render');core=self.module('course_core')
        from docx import Document
        with tempfile.TemporaryDirectory() as temp:
            fragment=bank.rewrite_media('<p><u>不正确</u><span style="text-decoration:underline;font-style:italic;vertical-align:super">标记</span></p>',lambda url:url)
            q=self.question(body_html=fragment)
            request=core.CourseRequest.from_dict({'url':'https://b23.tv/abc','count':1})
            files=render.render_course_paper([q],{},request,temp)
            runs=[r for p in Document(files['student']).paragraphs for r in p.runs]
            self.assertTrue(next(r for r in runs if r.text=='不正确').underline)
            mark=next(r for r in runs if r.text=='标记')
            self.assertTrue(mark.underline and mark.italic and mark.font.superscript)
            with self.assertRaises(ValueError):bank.rewrite_media('<span style="text-decoration:overline">AB</span>',lambda url:url)

    def test_playback_denied_does_not_cache_incomplete_material(self):
        m=self.module('course_media');core=self.module('course_core')
        from unittest.mock import patch
        from types import SimpleNamespace
        client=SimpleNamespace(video_info=lambda bv:{'title':'测试视频','pages':[{'cid':12,'part':'测试分集','duration':60}]},
            subtitles=lambda *a:[{'url':'https://bilibili.com/test','lan':'zh-CN'}],
            fetch_subtitle_text=lambda url:'测试字幕'*100,get=lambda *a,**k:{'code':-10403,'data':{}})
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(m.config,'HOME',Path(temp)),patch.object(m.config,'read_cookie',return_value=''),patch.object(m,'BilibiliClient',return_value=client),patch.object(m.shutil,'which',return_value='ffmpeg'):
                with self.assertRaises(core.NeedAction) as captured:m.extract_course('https://www.bilibili.com/video/BVtest',Path(temp)/'job')
                self.assertEqual(captured.exception.status,'needs_bili_login')
                self.assertFalse(list(Path(temp).rglob('material.json')))

    def test_file_lease_prevents_duplicate_claim(self):
        m=self.module('course_core')
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'lease'
            first=m.acquire_lease(path)
            self.assertIsNotNone(first)
            try:self.assertIsNone(m.acquire_lease(path))
            finally:first.close()
            second=m.acquire_lease(path)
            self.assertIsNotNone(second);second.close()

    def test_download_uses_backup_after_connection_error(self):
        m=self.module('course_media')
        from unittest.mock import Mock
        from types import SimpleNamespace
        import requests
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.iter_content.return_value=[b'x'*11000]
        session=Mock();session.get.side_effect=[requests.ConnectionError('仅用于离线测试'),response]
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'video.mp4'
            m.download_track(SimpleNamespace(s=session),{'baseUrl':'https://first.example/v','backupUrl':['https://backup.example/v']},path)
            self.assertEqual(path.stat().st_size,11000)
            self.assertEqual(session.get.call_count,2)

    def test_video_download_tries_other_available_quality(self):
        m=self.module('course_media');core=self.module('course_core')
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(m,'download_track',side_effect=[core.NeedAction('needs_network','测试线路暂不可用'),None]) as download:
                m.download_video(None,[{'bandwidth':1,'baseUrl':'https://one.example/v'},{'bandwidth':2,'baseUrl':'https://two.example/v'}],Path(temp)/'video.mp4')
                self.assertEqual(download.call_count,2)

    def test_video_other_codecs_remain_available_as_backup(self):
        m=self.module('course_media');core=self.module('course_core')
        from unittest.mock import patch
        videos=[{'codecs':'avc1.test','bandwidth':1,'baseUrl':'https://one.example/v'},
                {'codecs':'hvc1.test','bandwidth':2,'baseUrl':'https://two.example/v'}]
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(m,'download_track',side_effect=[core.NeedAction('needs_network','测试线路暂不可用'),None]) as download:
                m.download_video(None,videos,Path(temp)/'video.mp4')
                self.assertEqual(download.call_count,2)

    def test_completed_transcript_is_reused_after_later_failure(self):
        m=self.module('course_media')
        from unittest.mock import Mock,patch
        from types import SimpleNamespace
        import sys
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);cache=root/'course-cache'/'BVtest-12';cache.mkdir(parents=True)
            text='已经完成的音频转写材料'*20
            (cache/'transcript.txt').write_text(text,'utf-8')
            (cache/'video.mp4').write_bytes(b'x'*11000)
            (cache/'frames').mkdir();(cache/'frames'/'0001.jpg').write_bytes(b'test')
            client=SimpleNamespace(subtitles=Mock(side_effect=RuntimeError('测试字幕接口不可用')),get=Mock(return_value={'code':0,'data':{'dash':{'audio':[],'video':[{'baseUrl':'https://example.com/v'}]}}}))
            info={'bvid':'BVtest','cid':12,'duration':60}
            ocr=SimpleNamespace(RapidOCR=lambda **k:lambda path:([([], '画面文字',.9)],None))
            with patch.object(m.config,'HOME',root),patch.object(m.config,'read_cookie',return_value=''),patch.object(m,'resolve_video',return_value=info),patch.object(m,'BilibiliClient',return_value=client),patch.object(m.shutil,'which',return_value='ffmpeg'),patch.object(m.subprocess,'run'),patch.dict(sys.modules,{'rapidocr_onnxruntime':ocr}):
                result=m.extract_course('https://www.bilibili.com/video/BVtest',root/'job')
            self.assertEqual(result['transcript'],text)
            client.subtitles.assert_not_called()

    def test_remote_login_close_is_graceful(self):
        m=self.module('course_bank');core=self.module('course_core')
        from unittest.mock import Mock,patch
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);private=root/'private';private.mkdir()
            (private/'bank-login.pid').write_text('12345','utf-8')
            process=Mock();process.poll.side_effect=[None,None,0]
            with patch.object(m.config,'HOME',root),patch.object(m,'process_alive',return_value=True),patch.object(m,'start_login_browser',return_value=process),patch.object(m.time,'sleep'),patch.object(m,'request_browser_close') as close:
                result=m.close_login()
                self.assertEqual(result['status'],'closing')
                m.login_main()
                self.assertEqual(m.login_status()['status'],'closed')
                close.assert_called_once_with(process)
            lease=core.acquire_lease(private/'course-execution.lock')
            self.assertIsNotNone(lease);lease.close()

    def test_answer_control_clicks_custom_checkbox_instead_of_caption(self):
        m=self.module('course_bank')
        from playwright.sync_api import sync_playwright
        with sync_playwright() as engine:
            browser=engine.chromium.launch(channel='chrome',headless=True)
            try:
                page=browser.new_page()
                page.set_content('''<em class="show-answer__checkbox" style="display:inline-block;width:20px;height:20px;border:1px solid black"><input hidden type="checkbox" id="showAllInfo"></em><span>显示答案</span><script>document.querySelector('em').onclick=()=>{document.querySelector('input').checked=true}</script>''')
                m.show_answers(page)
                self.assertTrue(page.locator('#showAllInfo').is_checked())
            finally:browser.close()

    def test_website_script_rejection_is_not_membership_denial(self):
        m=self.module('course_bank');core=self.module('course_core')
        from unittest.mock import Mock
        from types import SimpleNamespace
        page=Mock();bank=m.QuestionBank(SimpleNamespace(new_page=lambda:page))
        listener=next(call.args[1] for call in page.on.call_args_list if call.args[0]=='response')
        listener(SimpleNamespace(url='https://zujuan.xkw.com/zujuan-api/base?test=1',status=405))
        with self.assertRaises(core.NeedAction) as captured:bank.check_resources()
        self.assertEqual(captured.exception.status,'needs_login')

    def test_automatic_bank_reading_remains_visible(self):
        m=self.module('course_bank')
        from unittest.mock import Mock,patch
        from contextlib import nullcontext
        engine=Mock();context=Mock()
        engine.chromium.launch_persistent_context.return_value=context
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(m.config,'HOME',Path(temp)),patch('playwright.sync_api.sync_playwright',return_value=nullcontext(engine)):
                with m.bank_browser() as actual:self.assertIs(actual,context)
        launch=engine.chromium.launch_persistent_context.call_args
        self.assertFalse(launch.kwargs['headless'])
        context.close.assert_called_once()

    def test_security_notice_image_is_not_an_official_answer(self):
        m=self.module('course_bank');core=self.module('course_core')
        with self.assertRaises(core.NeedAction) as captured:
            m.check_image_text('访问异常，触发安全校验 用户ID：测试 IP：测试',require_answer=True)
        self.assertEqual(captured.exception.status,'needs_login')
        self.assertTrue(m.check_image_text('【答案】C 【详解】根据题目条件分析可得C项正确。',require_answer=True))
        with self.assertRaises(ValueError):m.check_image_text('未知图片内容',require_answer=True)
        for text in ['答案解析加载失败，请稍后重试','暂无答案，解析不可用','查看答案与解析','答案C解析']:
            with self.assertRaises((ValueError,core.NeedAction)):m.check_image_text(text,require_answer=True)

    def test_answer_image_requires_content_verification(self):
        m=self.module('course_core')
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'answer.png';Image.new('RGB',(100,80),'white').save(path)
            q=self.question(answer_html='<img src="media/answer.png">',answer_verified=False,media={'media/answer.png':str(path)})
            with self.assertRaises(ValueError):m.validate_selection(['12'],[q],1,'适中')
            q['answer_verified']=True
            self.assertEqual(m.validate_selection(['12'],[q],1,'适中'),[q])

    def test_hidden_answer_image_cannot_become_verified_caption(self):
        m=self.module('course_bank')
        from types import SimpleNamespace
        from unittest.mock import Mock
        context=SimpleNamespace(new_page=lambda:Mock())
        with tempfile.TemporaryDirectory() as temp:
            q=self.question(answer_html='<p>查看答案与解析</p><div hidden><img src="https://imzujuan.xkw.com/test.png"></div>')
            with self.assertRaises(ValueError):m.QuestionBank(context).materialize(q,temp)

    def test_incomplete_bank_page_is_not_reported_as_question_shortage(self):
        m=self.module('course_bank');core=self.module('course_core')
        from types import SimpleNamespace
        from unittest.mock import Mock
        page=Mock();page.url='https://zujuan.xkw.com/quessearch/d1/'
        menu=Mock();menu.count.return_value=1;menu.inner_text.return_value='高中物理'
        body=Mock();body.inner_text.return_value='组卷网 页面仍在加载'
        questions=Mock();questions.first.wait_for.side_effect=TimeoutError('测试题块尚未加载')
        page.locator.side_effect=lambda selector:menu if selector=='.subject-menu__title' else body if selector=='body' else questions
        bank=m.QuestionBank(SimpleNamespace(new_page=lambda:page))
        with self.assertRaises(core.NeedAction) as captured:
            bank.search({'prefix':'gzwl','stage':'高中','subject':'物理','keywords':['动量']},'容易',5)
        self.assertEqual(captured.exception.status,'needs_network')

    def test_render_preserves_table_cells_and_subscripts(self):
        m=self.module('course_render');core=self.module('course_core')
        from docx import Document
        with tempfile.TemporaryDirectory() as temp:
            q=self.question(body_html='<p>动量p<sub>1</sub></p><table><tr><td>A</td><td>B</td></tr><tr><td colspan="2">跨列</td></tr></table>')
            req=core.CourseRequest.from_dict({'url':'https://b23.tv/abc','count':1})
            files=m.render_course_paper([q],{'title':'测试课程'},req,Path(temp))
            doc=Document(files['student'])
            self.assertEqual(len(doc.tables),1)
            self.assertIn('A',doc.tables[0].cell(0,0).text)
            self.assertIn('B',doc.tables[0].cell(0,1).text)
            self.assertEqual(doc.tables[0].cell(1,0).text,doc.tables[0].cell(1,1).text)
            self.assertTrue(any(r.font.subscript for p in doc.paragraphs for r in p.runs))

if __name__=='__main__':unittest.main()
