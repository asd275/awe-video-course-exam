"""语音模型缺失、断网和本地复用的离线检查，不下载真实权重。"""
import tempfile
import os
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock,patch

from awe import course_speech as speech
from awe.course_core import NeedAction


class SpeechModelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.home=patch.object(speech.config,'HOME',self.root);self.home.start()
        self.user_home=patch('pathlib.Path.home',return_value=self.root/'user');self.user_home.start()
        self.device=patch.dict(os.environ,{'AWE_SPEECH_DEVICE':'cpu'});self.device.start()
    def tearDown(self):self.device.stop();self.user_home.stop();self.home.stop();self.temp.cleanup()
    def model(self,path):
        path.mkdir(parents=True,exist_ok=True)
        for name in ('config.json','model.bin','tokenizer.json','vocabulary.txt'):(path/name).write_bytes(b'offline fixture')
        return path
    def test_installed_model_is_loaded_offline_without_contacting_download_source(self):
        path=self.model(self.root/'models'/'faster-whisper-base')
        with patch('faster_whisper.WhisperModel') as model,patch('faster_whisper.utils.download_model') as download:
            speech.load_speech_model()
        download.assert_not_called();self.assertEqual(model.call_args.args[0],str(path));self.assertTrue(model.call_args.kwargs['local_files_only'])
    def test_existing_app_snapshot_is_reused(self):
        path=self.model(self.root/'models'/'models--Systran--faster-whisper-base'/'snapshots'/'revision')
        self.assertEqual(speech.local_model(),path)
    def test_incomplete_model_cannot_be_loaded_as_if_it_were_complete(self):
        path=self.root/'models'/'faster-whisper-base';path.mkdir(parents=True)
        (path/'model.bin').write_bytes(b'partial')
        self.assertIsNone(speech.local_model())
    def test_download_failure_has_a_specific_recoverable_status_and_no_secret(self):
        with patch('faster_whisper.utils.download_model',side_effect=RuntimeError('private-signed-link')):
            with self.assertRaises(NeedAction) as caught:speech.load_speech_model()
        self.assertEqual(caught.exception.status,'needs_speech_model')
        self.assertIn('无需重新下载音频',str(caught.exception));self.assertNotIn('private-signed-link',str(caught.exception))
    def test_downloaded_model_is_checked_before_initialization(self):
        with patch('faster_whisper.utils.download_model',return_value=str(self.root/'empty')),patch('faster_whisper.WhisperModel') as model:
            with self.assertRaises(NeedAction) as caught:speech.load_speech_model()
        self.assertEqual(caught.exception.status,'needs_speech_model');model.assert_not_called()
    def test_unloadable_local_model_has_actionable_error(self):
        self.model(self.root/'models'/'faster-whisper-base')
        with patch('faster_whisper.WhisperModel',side_effect=RuntimeError('runtime internal details')):
            with self.assertRaises(NeedAction) as caught:speech.load_speech_model()
        self.assertEqual(caught.exception.status,'needs_speech_model');self.assertIn('未能载入',str(caught.exception))

    def test_gpu_load_uses_supported_half_precision_and_local_model(self):
        self.model(self.root/'models'/'faster-whisper-base');messages=[]
        with patch.dict(os.environ,{'AWE_SPEECH_DEVICE':'cuda'}),patch.object(speech,'prepare_cuda_runtime'),patch('ctranslate2.get_cuda_device_count',return_value=1),patch('ctranslate2.get_supported_compute_types',return_value={'float16','float32'}),patch('faster_whisper.WhisperModel') as factory:
            model=speech.load_speech_model(messages.append)
        self.assertEqual(factory.call_args.kwargs['device'],'cuda');self.assertEqual(factory.call_args.kwargs['compute_type'],'float16')
        self.assertIn('GPU',model.awe_device_label);self.assertTrue(any('CUDA' in message for message in messages))

    def test_explicit_gpu_never_silently_falls_back_to_cpu(self):
        with patch.dict(os.environ,{'AWE_SPEECH_DEVICE':'cuda'}),patch.object(speech,'prepare_cuda_runtime'),patch('ctranslate2.get_cuda_device_count',return_value=0):
            with self.assertRaises(NeedAction) as caught:speech.load_speech_model()
        self.assertEqual(caught.exception.status,'needs_speech_gpu')
        self.assertIn('音频已保留',str(caught.exception))

    def test_auto_uses_cpu_on_computers_without_cuda(self):
        with patch.dict(os.environ,{'AWE_SPEECH_DEVICE':'auto'}),patch.object(speech,'prepare_cuda_runtime'),patch('ctranslate2.get_cuda_device_count',return_value=0):
            self.assertEqual(speech.speech_device(),('cpu','int8'))

    def test_gpu_runtime_failure_during_lazy_transcription_is_actionable(self):
        def segments():
            yield SimpleNamespace(start=1,text='第一段')
            raise RuntimeError('private CUDA internals')
        model=Mock(awe_device_label='GPU（CUDA / float16）');model.transcribe.return_value=(segments(),None)
        with self.assertRaises(NeedAction) as caught:speech.transcribe_audio(model,[],600)
        self.assertEqual(caught.exception.status,'needs_speech_gpu');self.assertNotIn('private CUDA internals',str(caught.exception))

    def test_transcription_reports_actual_device_and_does_not_swallow_pause(self):
        model=Mock(awe_device_label='GPU（CUDA / float16）');model.transcribe.return_value=([SimpleNamespace(start=130,text='原文')],None)
        messages=[];self.assertEqual(speech.transcribe_audio(model,[],600,messages.append),'[02:10] 原文')
        self.assertTrue(any('GPU' in message and '2分钟' in message for message in messages))
        with self.assertRaises(NeedAction) as caught:
            speech.transcribe_audio(model,[],600,lambda message:(_ for _ in ()).throw(NeedAction('task_paused','已暂停')))
        self.assertEqual(caught.exception.status,'task_paused')


if __name__=='__main__':unittest.main()
