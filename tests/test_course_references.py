"""参考资料的读取、隔离、模型传递及恢复检查，全部使用临时资料。"""
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock, patch
from awe.course_core import CourseRequest, NeedAction
from awe.course_ai import ModelClient
from awe.course_jobs import CourseJobs
from test_course_jobs import MATERIAL, QUESTION, REQUEST, Bank, offline_exporter


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.resources=[]
    def tearDown(self):
        for resource in reversed(self.resources):resource.close()
        self.temp.cleanup()
    def store(self):
        from awe.course_references import ReferenceStore
        store=ReferenceStore(self.root/'private');self.resources.append(store);return store
    def test_text_upload_is_private_and_reusable(self):
        store=self.store();raw='重点：人船模型位移关系。'.encode('utf-8')
        value=store.upload('课堂要求.txt',raw,background=False)
        self.assertEqual(value['status'],'ready');self.assertIn('位移关系',value['preview'])
        self.assertNotIn(str(self.root),json.dumps(value));self.assertNotIn('source',value)
        again=store.upload('课堂要求.txt',raw,background=False)
        self.assertEqual(again['id'],value['id'])
        snapshot=store.snapshot([value['id']]);self.assertEqual(snapshot[0]['units'][0]['text'],raw.decode())
    def test_type_size_binary_and_path_checks(self):
        store=self.store()
        for name,raw in [('旧版.doc',b'abc'),('../越界.txt',b'abc'),('空.txt',b''),('过大.txt',b'x'*(20*1024*1024+1))]:
            with self.subTest(name=name),self.assertRaises(ValueError):store.upload(name,raw,background=False)
        value=store.upload('二进制.txt',b'\x00\x01\x02\x00',background=False)
        self.assertEqual(value['status'],'failed')
        with self.assertRaises(ValueError):store.get('../private')
        with self.assertRaises(NeedAction):store.snapshot([value['id']])
    def test_failed_parse_has_safe_error(self):
        store=self.store()
        for number,error in enumerate((RuntimeError('secret-token-private-path'),ValueError('secret-token-private-path'))):
            with patch('awe.course_references.extract',side_effect=error):
                value=store.upload(f'损坏{number}.pdf',b'%PDF-invalid',background=False)
            self.assertEqual(value['status'],'failed');self.assertNotIn('secret',json.dumps(value))
    def test_word_and_presentation_keep_text_and_tables(self):
        from docx import Document
        from pptx import Presentation
        store=self.store();document=Document();document.add_paragraph('课堂目标：理解冲量')
        document.add_table(rows=1,cols=1).cell(0,0).text='重点：力与时间'
        buffer=io.BytesIO();document.save(buffer)
        word=store.upload('课堂.docx',buffer.getvalue(),background=False)
        self.assertEqual(word['status'],'ready');self.assertIn('力与时间',word['preview'])
        slides=Presentation();slide=slides.slides.add_slide(slides.slide_layouts[1])
        slide.shapes.title.text='动量定理';slide.placeholders[1].text='只考单过程'
        buffer=io.BytesIO();slides.save(buffer)
        ppt=store.upload('课堂.pptx',buffer.getvalue(),background=False)
        self.assertEqual(ppt['status'],'ready');self.assertIn('只考单过程',ppt['preview'])
    def test_archive_expansion_is_bounded(self):
        from awe.course_references import extract
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:archive.writestr('word/document.xml',b'x'*10000)
        path=self.root/'膨胀.docx';path.write_bytes(buffer.getvalue())
        with patch('awe.course_references.MAX_EXPANDED',100):
            with self.assertRaises(ValueError):extract(path)
    def test_context_is_bounded_and_covers_each_document(self):
        from awe.course_references import model_context
        refs=[{'id':str(i),'name':f'资料{i}','units':[{'label':str(n),'text':f'重点{n}'+('字'*3000)} for n in range(12)],'warnings':[]} for i in range(5)]
        value=model_context(refs,['重点11'])
        self.assertEqual(len(value),5)
        self.assertLessEqual(sum(len(x['text']) for x in value),24000)
        self.assertTrue(all(x['partial'] for x in value));self.assertIn('重点11',value[0]['text'])

    def test_image_and_scanned_pdf_are_actually_read(self):
        from PIL import Image,ImageDraw,ImageFont
        store=self.store();image=Image.new('RGB',(1200,400),'white')
        font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',48)
        ImageDraw.Draw(image).text((50,80),'教学重点：动量定理与冲量',font=font,fill='black')
        buffer=io.BytesIO();image.save(buffer,format='PNG')
        picture=store.upload('教学重点.png',buffer.getvalue(),background=False)
        self.assertEqual(picture['status'],'ready',picture);self.assertIn('动量',picture['preview'])
        buffer=io.BytesIO();image.save(buffer,format='PDF')
        pdf=store.upload('扫描讲义.pdf',buffer.getvalue(),background=False)
        self.assertEqual(pdf['status'],'ready',pdf);self.assertIn('动量',pdf['preview'])
        self.assertTrue(pdf['warnings'])

    def test_failed_document_can_be_reuploaded_after_dependency_repair(self):
        store=self.store()
        with patch('awe.course_references.extract',side_effect=ImportError('模拟缺少组件')):
            value=store.upload('可重试.txt','教学重点'.encode(),background=False)
        self.assertEqual(value['status'],'failed')
        result=store.upload('可重试.txt','教学重点'.encode(),background=False)
        self.assertEqual(result['status'],'ready')
    def test_request_validates_references_and_preserves_legacy_key(self):
        from awe.course_core import request_dict
        old=CourseRequest.from_dict(REQUEST)
        expected={key:getattr(old,key) for key in ('url','difficulty','count','minutes','requirements')}
        self.assertEqual(request_dict(old),expected)
        identity='a'*32
        self.assertEqual(CourseRequest.from_dict({**REQUEST,'reference_ids':[identity]}).reference_ids,[identity])
        for ids in ('abc',['../x'],[identity]*2,['a'*32,'b'*32,'c'*32,'d'*32,'e'*32,'f'*32]):
            with self.assertRaises(ValueError):CourseRequest.from_dict({**REQUEST,'reference_ids':ids})
    def test_model_receives_reference_data_in_both_steps(self):
        client=ModelClient(settings={});refs=[{'id':'a'*32,'name':'课堂.txt','text':'人船模型只考位移','partial':False}]
        result={'title':'测试','subject':'物理','stage':'高中','topics':['人船模型'],'keywords':['人船模型'],
            'reference_usage':[{'id':'a'*32,'name':'课堂.txt','usage':'用于强调位移关系'}]}
        with patch.object(client,'complete',return_value=result) as complete:
            client.analyze(MATERIAL,references=refs)
        self.assertIn('只考位移',complete.call_args.args[0]);self.assertIn('参考资料',complete.call_args.args[0])
        with patch.object(client,'complete',return_value={}) as complete:
            client.select(result,[QUESTION],CourseRequest.from_dict(REQUEST),references=refs)
        self.assertIn('只考位移',complete.call_args.args[0])

    def test_model_cannot_silently_omit_reference_usage(self):
        client=ModelClient(settings={})
        result={'subject':'物理','stage':'高中','topics':['动量'],'keywords':['动量']}
        with patch.object(client,'complete',return_value=result),self.assertRaises(NeedAction):
            client.analyze(MATERIAL,references=[{'id':'a'*32,'name':'课堂.txt','text':'重点：动量'}])

    def test_cli_and_tool_can_use_uploaded_reference_ids(self):
        from awe.cli import main
        from awe.server import course_paper_create
        ids=['a'*32];jobs=Mock();jobs.create.return_value={'status':'completed'}
        with patch('awe.course_jobs.manager',return_value=jobs),contextlib.redirect_stdout(io.StringIO()):
            main(['course',REQUEST['url'],'--reference-id',ids[0]])
        self.assertEqual(jobs.create.call_args.args[0]['reference_ids'],ids)
        with patch('awe.course_jobs.manager',return_value=jobs):course_paper_create(REQUEST['url'],reference_ids=ids)
        self.assertEqual(jobs.create.call_args.args[0]['reference_ids'],ids)
    def test_jobs_snapshot_and_resume_without_reparse(self):
        store=self.store();value=store.upload('课堂.txt','只考位移关系'.encode(),background=False)
        model=Mock();model.probe.return_value={}
        model.analyze.return_value={'title':'资料测试','prefix':'gzwl','topics':['位移关系'],
            'reference_usage':[{'id':value['id'],'name':'课堂.txt','usage':'按资料强调位移关系'}]}
        model.select.return_value={'selected_ids':['12'],'estimated_minutes':5,'requirements_satisfied':True,'requirements_feedback':'已按资料核对位移关系'}
        def interrupted(*args):raise NeedAction('official_export_failed','离线模拟导出中断')
        manager=CourseJobs(precision=False,root=self.root/'jobs',output=self.root/'out',reference_store=store,model_factory=lambda:model,
            extractor=lambda *args:dict(MATERIAL),browser_factory=contextlib.nullcontext,bank_factory=Bank,official_exporter=interrupted)
        self.resources.append(manager)
        job=manager.create({**REQUEST,'reference_ids':[value['id']]},background=False)
        self.assertEqual(job['status'],'official_export_failed',job)
        self.assertIn('只考位移关系',model.analyze.call_args.kwargs['references'][0]['text'])
        self.assertIn('只考位移关系',model.select.call_args.kwargs['references'][0]['text'])
        self.assertTrue((manager.store.directory(job['id'])/'参考资料.json').exists())
        manager.official_exporter=offline_exporter
        (store.directory(value['id'])/'source.txt').unlink()
        with patch.object(store,'snapshot',side_effect=AssertionError('恢复不能重新解析上传资料')):
            result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result);self.assertEqual(model.analyze.call_count,1);self.assertEqual(model.select.call_count,1)
    def test_unready_references_do_not_create_jobs(self):
        store=self.store();value=store.upload('损坏.pdf',b'invalid',background=False)
        manager=CourseJobs(precision=False,root=self.root/'jobs',output=self.root/'out',reference_store=store);self.resources.append(manager)
        with self.assertRaises(NeedAction):manager.create({**REQUEST,'reference_ids':[value['id']]})
        self.assertEqual(manager.store.recent(),[])

    def test_interrupted_reader_recovers_from_saved_original(self):
        import time
        from awe.course_references import ReferenceStore
        store=self.store()
        with patch.object(store.worker,'submit'):
            value=store.upload('中断.txt','断点恢复资料'.encode())
        self.assertEqual(value['status'],'processing')
        recovered=ReferenceStore(store.root);self.resources.append(recovered)
        for _ in range(100):
            result=recovered.get(value['id'])
            if result['status']!='processing':break
            time.sleep(.02)
        self.assertEqual(result['status'],'ready',result);self.assertIn('断点恢复',result['preview'])

    def test_reference_check_is_required_without_free_text_requirements(self):
        store=self.store();value=store.upload('要求.txt','教学重点'.encode(),background=False)
        model=Mock();model.probe.return_value={}
        model.analyze.return_value={'title':'检查资料约束','prefix':'gzwl','topics':['测试']}
        model.select.return_value={'selected_ids':['12'],'estimated_minutes':5}
        exporter=Mock()
        manager=CourseJobs(precision=False,root=self.root/'jobs',output=self.root/'out',reference_store=store,model_factory=lambda:model,
            extractor=lambda *args:dict(MATERIAL),browser_factory=contextlib.nullcontext,bank_factory=Bank,official_exporter=exporter)
        self.resources.append(manager)
        job=manager.create({**REQUEST,'reference_ids':[value['id']]},background=False)
        self.assertEqual(job['status'],'selection_invalid',job);self.assertEqual(model.select.call_count,3)
        exporter.assert_not_called()


if __name__=='__main__':unittest.main()
