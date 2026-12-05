"""独立运行时的课程接口、扫码会话和本地设置契约。"""
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
import requests
from awe import config,course_login
from awe.course_core import NeedAction
from awe.course_video import BilibiliClient


class CourseRuntimeTests(TestCase):
    def test_config_and_credentials_keep_existing_data_and_are_atomic(self):
        with tempfile.TemporaryDirectory() as raw,patch.object(config,'HOME',Path(raw)):
            root=Path(raw);old=root/'course-jobs/keep.json';old.parent.mkdir();old.write_text('{}')
            config.save({'out_dir':str(root/'exports'),'webui_port':8771})
            self.assertEqual(config.load()['webui_port'],8771)
            path=config.write_cookie('bilibili','SESSDATA=offline-fixture')
            self.assertEqual(config.read_cookie('bilibili'),'SESSDATA=offline-fixture')
            self.assertTrue(path.is_relative_to(root));self.assertTrue(old.is_file())
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()),['bilibili.txt'])
            with self.assertRaises(ValueError):config.out_dir('../private')
            with self.assertRaises(ValueError):config.write_cookie('bilibili','bad\nheader')

    def test_bad_config_is_preserved_and_defaults_are_usable(self):
        with tempfile.TemporaryDirectory() as raw,patch.object(config,'HOME',Path(raw)):
            path=Path(raw)/'config.json';path.write_text('invalid-json')
            self.assertEqual(config.load()['webui_port'],8770)
            self.assertEqual(path.read_text(),'invalid-json')

    def client(self,payloads):
        session=Mock();responses=[]
        for value in payloads:
            response=Mock();response.json.return_value=value;responses.append(response)
        session.get.side_effect=responses
        return BilibiliClient(session=session),session

    def test_video_metadata_and_subtitles_preserve_episode_and_time(self):
        client,session=self.client([
            {'code':0,'data':{'title':'课程','owner':{'name':'老师'},'pages':[{'cid':123,'part':'第一集','duration':62}]}},
            {'code':0,'data':{'subtitle':{'subtitles':[{'lan':'zh-CN','subtitle_url':'//aisubtitle.hdslb.com/course.json'}]}}},
            {'body':[{'from':61.8,'content':' 已教方法 '},{'from':float('inf'),'content':'无效时间'},{'from':0,'content':''}]},
        ])
        self.assertEqual(client.video_info('BVtest')['pages'][0]['cid'],123)
        tracks=client.subtitles('BVtest',123)
        self.assertEqual(tracks[0]['url'],'https://aisubtitle.hdslb.com/course.json')
        self.assertEqual(client.fetch_subtitle_text(tracks[0]['url']),'[01:01] 已教方法')
        self.assertEqual(session.get.call_count,3)

    def test_course_reading_reports_network_and_access_failures_separately(self):
        client,session=self.client([{'code':-101}])
        with self.assertRaises(NeedAction) as caught:client.video_info('BVtest')
        self.assertEqual(caught.exception.status,'needs_bili_login')
        session.get.side_effect=requests.Timeout('private signed URL')
        with self.assertRaises(NeedAction) as caught:client.video_info('BVtest')
        self.assertEqual(caught.exception.status,'needs_network');self.assertNotIn('private',str(caught.exception))
        with self.assertRaises(ValueError):client.fetch_subtitle_text('https://unrelated.invalid/resource')

    def test_qr_login_uses_only_issued_session_and_hides_callback_address(self):
        key='a'*32
        issued={'qrcode_key':key,'url':'https://passport.bilibili.com/scan?key=fixture'}
        completed={'code':0,'url':'https://passport.bilibili.com/callback?SESSDATA=offline-session&bili_jct=offline-token'}
        with patch.object(course_login,'_sessions',{}),patch.object(course_login,'_request',side_effect=[issued,{'code':86101},completed]) as request:
            self.assertEqual(course_login.poll(key)['state'],'expired');request.assert_not_called()
            start=course_login.start();self.assertTrue(start['qr'].startswith('data:image/png;base64,'))
            self.assertNotIn('url',start)
            self.assertEqual(course_login.poll(key)['state'],'waiting')
            result=course_login.poll(key)
            self.assertTrue(result['has_sessdata']);self.assertIn('SESSDATA=offline-session',result['cookie'])
            self.assertEqual(course_login.poll(key)['state'],'expired')

    def test_qr_login_rejects_untrusted_platform_response(self):
        key='b'*32
        with patch.object(course_login,'_sessions',{}),patch.object(course_login,'_request',return_value={'qrcode_key':key,'url':'https://unrelated.invalid/scan'}):
            self.assertFalse(course_login.start()['ok'])
