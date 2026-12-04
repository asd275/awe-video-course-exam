"""只用本地图片和请求替身复现配图故障，不访问题库或执行组卷。"""
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
from playwright.sync_api import TimeoutError as BrowserTimeout,Error as BrowserError
from awe.course_bank import QuestionBank
from awe.course_core import NeedAction


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        buffer=io.BytesIO();Image.new('RGB',(80,30),'white').save(buffer,'PNG');self.png=buffer.getvalue()
    def tearDown(self):self.temp.cleanup()
    def bank(self,responses):
        self.request=Mock();self.request.get.side_effect=responses
        return QuestionBank(SimpleNamespace(new_page=lambda:Mock(),request=self.request))
    def response(self,data=None,status=200):
        return SimpleNamespace(ok=status==200,status=status,body=lambda:self.png if data is None else data)
    def question(self,key='12'):
        return {'id':key,'body_html':'<p>仅用于本地故障检查<img src="https://staticzujuan.xkw.com/test.png"></p>',
                'answer_html':'','media':{}}
    def test_transient_picture_timeout_is_retried(self):
        bank=self.bank([BrowserTimeout('离线超时'),self.response()])
        with patch('awe.course_bank.time.sleep'):
            value=bank.materialize(self.question(),self.root)
        self.assertEqual(self.request.get.call_count,2)
        self.assertTrue(all(Path(p).is_file() for p in value['media'].values()))
    def test_persistent_network_failure_has_recoverable_status_without_url(self):
        bank=self.bank([BrowserError('https://imzujuan.xkw.com/?token=不应回显')]*3)
        with patch('awe.course_bank.time.sleep'):
            with self.assertRaises(NeedAction) as captured:bank.materialize(self.question(),self.root)
        self.assertEqual(captured.exception.status,'needs_network')
        self.assertNotIn('token',str(captured.exception))
        self.assertEqual(self.request.get.call_count,3)
    def test_picture_server_unavailable_is_retried(self):
        bank=self.bank([self.response(status=503),self.response()])
        with patch('awe.course_bank.time.sleep'):
            bank.materialize(self.question(),self.root)
        self.assertEqual(self.request.get.call_count,2)
    def test_picture_permission_response_keeps_login_pause(self):
        bank=self.bank([self.response(status=403)])
        with self.assertRaises(NeedAction) as captured:bank.materialize(self.question(),self.root)
        self.assertEqual(captured.exception.status,'needs_login')
    def test_invalid_picture_response_is_excluded_instead_of_crashing_all_candidates(self):
        bank=self.bank([self.response('<html>无效图片</html>'.encode('utf-8')),self.response()])
        bank.read_image=Mock(return_value='离线识别内容')
        result=bank.describe([self.question('12'),self.question('13')],self.root)
        self.assertEqual([q['id'] for q in result],['13'])
    def test_corrupt_local_picture_becomes_invalid_candidate(self):
        bank=self.bank([]);path=self.root/'bad.png';path.write_bytes(b'not a picture')
        with self.assertRaises(ValueError):bank.read_image(path)
    def test_ocr_inference_error_excludes_only_that_candidate(self):
        from rapidocr_onnxruntime.utils.infer_engine import ONNXRuntimeError
        bank=self.bank([self.response(),self.response()])
        engine=Mock(side_effect=[ONNXRuntimeError('离线推理异常'),([([], '有效图文',.9)],None)])
        bank.ocr_engine=engine
        result=bank.describe([self.question('12'),self.question('13')],self.root)
        self.assertEqual([q['id'] for q in result],['13'])
    def test_ocr_model_initialization_failure_is_not_question_shortage(self):
        bank=self.bank([]);path=self.root/'valid.png';path.write_bytes(self.png)
        with patch('rapidocr_onnxruntime.RapidOCR',side_effect=RuntimeError('离线模型初始化失败')):
            with self.assertRaises(NeedAction) as captured:bank.read_image(path)
        self.assertEqual(captured.exception.status,'needs_dependencies')
    def test_login_notice_in_picture_is_never_swallowed(self):
        bank=self.bank([self.response()]);bank.read_image=Mock(return_value='访问异常，触发安全校验')
        with self.assertRaises(NeedAction) as captured:bank.describe([self.question()],self.root)
        self.assertEqual(captured.exception.status,'needs_login')


if __name__=='__main__':unittest.main()
