"""本机接口的参数、密钥隔离和跨站请求检查。"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import requests
from awe import config
from awe.app import Handler
from awe.course_jobs import CourseJobs


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.root=Path(cls.temp.name)
        cls.config_patch=patch.object(config,'HOME',cls.root)
        cls.config_patch.start()
        cls.jobs=CourseJobs(root=cls.root/'jobs',output=cls.root/'out')
        cls.manager_patch=patch('awe.course_jobs.manager',return_value=cls.jobs)
        cls.manager_patch.start()
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True);cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.http.server_address[1]}'
    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join()
        cls.jobs.close()
        cls.manager_patch.stop();cls.config_patch.stop();cls.temp.cleanup()
    def test_page_contains_real_controls(self):
        r=requests.get(self.url+'/course',timeout=5)
        self.assertEqual(r.status_code,200)
        self.assertIn('分析课程',r.text);self.assertIn('password',r.text)
        self.assertIn('确认方案，开始找题',r.text)
        for path in ('/','/index.html'):
            home=requests.get(self.url+path,timeout=5)
            self.assertEqual(home.status_code,200)
            self.assertEqual(home.text,r.text)
        self.assertNotIn('备课控制台',r.text)
        self.assertNotIn('mcpcfg',r.text)

    def test_page_is_not_cached_and_api_identifies_matching_ui_version(self):
        import re
        from awe.course_web import UI_VERSION
        page=requests.get(self.url+'/course',timeout=5)
        self.assertEqual(page.headers.get('Cache-Control'),'no-store')
        self.assertEqual(re.search(r'name="awe-ui-version" content="([0-9a-f]+)"',page.text).group(1),UI_VERSION)
        api=requests.get(self.url+'/api/course/jobs',timeout=5)
        self.assertEqual(api.headers.get('X-Awe-UI-Version'),UI_VERSION)
        self.assertNotIn('__AWE_UI_VERSION__',page.text)

    def test_assistant_pairing_is_same_origin_and_transport_requires_separate_token(self):
        from awe import course_assistant as assistant
        broker=assistant.Broker()
        with patch.object(assistant,'_broker',broker):
            denied=requests.post(self.url+'/api/course/assistant/pair',json={},headers={'Origin':'https://unrelated.invalid'},timeout=5)
            self.assertEqual(denied.status_code,403)
            pair=requests.post(self.url+'/api/course/assistant/pair',json={},timeout=5)
            self.assertEqual(pair.status_code,200);token=pair.json()['token']
            public=requests.get(self.url+'/api/course/assistant',timeout=5)
            self.assertNotIn(token,public.text)
            denied=requests.post(self.url+'/api/course/assistant/transport',json={'client':'fixture'},timeout=5)
            self.assertEqual(denied.status_code,403)
            headers={'Authorization':'Bearer '+token,'Origin':'chrome-extension://'+assistant.extension_id()}
            with patch.object(broker,'poll',return_value={'command':None}) as poll:
                accepted=requests.post(self.url+'/api/course/assistant/transport',json={'client':'fixture'},headers=headers,timeout=5)
                self.assertEqual(accepted.status_code,200);poll.assert_called_once()
                headers['Origin']='https://unrelated.invalid'
                denied=requests.post(self.url+'/api/course/assistant/transport',json={'client':'fixture'},headers=headers,timeout=5)
                self.assertEqual(denied.status_code,403)

    def test_chrome_connection_status_is_private_and_mode_changes_remain_same_origin(self):
        from awe.course_core import atomic_json
        from awe.course_chrome import private_root
        import os
        atomic_json(private_root()/'chrome-session.json',{'status':'ready','pid':os.getpid(),'endpoint':'ws://localhost/private-bridge-secret'})
        value=requests.get(self.url+'/api/course/browser',timeout=5)
        self.assertEqual(value.status_code,200);self.assertNotIn('private-bridge-secret',value.text)
        denied=requests.post(self.url+'/api/course/browser',headers={'Origin':'https://unrelated.example'},json={'mode':'extension'},timeout=5)
        self.assertEqual(denied.status_code,403)
        bad=requests.post(self.url+'/api/course/browser',json={'mode':'arbitrary-command'},timeout=5)
        self.assertEqual(bad.status_code,400)
        (private_root()/'chrome-session.json').unlink()

    def test_retired_console_endpoints_cannot_modify_settings_or_credentials(self):
        with patch('awe.config.write_cookie') as cookie,patch('awe.config.save') as save,patch('awe.course_login.start') as qr:
            self.assertEqual(requests.get(self.url+'/api/status',timeout=5).status_code,404)
            for path in ('/api/cookie','/api/config','/api/test','/api/qr/start','/api/qr/poll'):
                with self.subTest(path=path):
                    response=requests.post(self.url+path,json={},timeout=5)
                    self.assertEqual(response.status_code,404)
            cookie.assert_not_called();save.assert_not_called();qr.assert_not_called()

    def test_course_bilibili_qr_saves_credentials_only_on_server(self):
        key='a'*32;secret='SESSDATA=offline-secret; bili_jct=offline-only'
        with patch.object(config,'COOKIE_DIR',self.root/'bili-test-cookies'):
            with patch('awe.course_login.start',return_value={'ok':True,'key':key,'qr':'data:image/png;base64,offline','expires_in':180,
                'cookie':secret,'url':'https://example.invalid/private'}):
                response=requests.post(self.url+'/api/course/bilibili/qr/start',json={},timeout=5)
            self.assertEqual(response.status_code,200)
            self.assertEqual(set(response.json()),{'ok','key','qr','expires_in'})
            with patch('awe.course_login.poll',return_value={'ok':True,'state':'ok','cookie':secret,'has_sessdata':True}):
                response=requests.post(self.url+'/api/course/bilibili/qr/poll',json={'key':key},timeout=5)
            self.assertEqual(response.status_code,200);self.assertEqual(response.json()['state'],'ok')
            self.assertNotIn('SESSDATA',response.text);self.assertNotIn('offline-secret',response.text)
            self.assertEqual(config.read_cookie('bilibili'),secret)
            state=requests.get(self.url+'/api/course/bilibili',timeout=5)
            self.assertEqual(state.json(),{'has_cookie':True});self.assertNotIn('SESSDATA',state.text)

    def test_course_bilibili_login_checks_origin_key_and_complete_credentials(self):
        with patch('awe.course_login.start') as start:
            response=requests.post(self.url+'/api/course/bilibili/qr/start',json={},headers={'Origin':'https://example.com'},timeout=5)
            self.assertEqual(response.status_code,403);start.assert_not_called()
        with patch('awe.course_login.poll') as poll:
            response=requests.post(self.url+'/api/course/bilibili/qr/poll',json={'key':'bad'},timeout=5)
            self.assertEqual(response.status_code,400);poll.assert_not_called()
        with patch('awe.course_login.poll',return_value={'ok':True,'state':'ok','cookie':'incomplete','has_sessdata':False}),patch('awe.config.write_cookie') as save:
            response=requests.post(self.url+'/api/course/bilibili/qr/poll',json={'key':'a'*32},timeout=5)
            self.assertEqual(response.status_code,409);save.assert_not_called()
    def test_settings_never_return_secret(self):
        r=requests.post(self.url+'/api/course/settings',json={'api_key':'仅用于接口检查','model':'deepseek-flash'},timeout=5)
        self.assertEqual(r.status_code,200);self.assertTrue(r.json()['has_key'])
        r=requests.get(self.url+'/api/course/settings',timeout=5)
        self.assertNotIn('api_key',r.json());self.assertNotIn('仅用于接口检查',r.text)
        requests.post(self.url+'/api/course/settings',json={'clear_key':True},timeout=5)
    def test_cross_origin_rejected(self):
        r=requests.post(self.url+'/api/course/settings',json={'api_key':'不得保存'},headers={'Origin':'https://example.com'},timeout=5)
        self.assertEqual(r.status_code,403)
    def test_rebinding_host_rejected(self):
        r=requests.get(self.url+'/api/course/settings',headers={'Host':'evil.example'},timeout=5)
        self.assertEqual(r.status_code,403)
    def test_plain_form_rejected(self):
        r=requests.post(self.url+'/api/course/settings',data='{}',timeout=5)
        self.assertEqual(r.status_code,415)
    def test_invalid_count_does_not_create_job(self):
        r=requests.post(self.url+'/api/course/jobs',json={'url':'https://b23.tv/abc','count':True},timeout=5)
        self.assertEqual(r.status_code,400)
    def test_invalid_job_is_not_a_path(self):
        r=requests.post(self.url+'/api/course/resume',json={'id':'../../private'},timeout=5)
        self.assertEqual(r.status_code,400)
    def test_requirements_are_saved_and_returned_without_starting_worker(self):
        value={'url':'https://b23.tv/abc','requirements':'侧重易错概念\n不要多选题'}
        with patch.object(self.jobs.worker,'submit') as submit:
            r=requests.post(self.url+'/api/course/jobs',json=value,timeout=5)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['request']['requirements'],value['requirements'])
        self.assertEqual(submit.call_count,1)
        saved=requests.get(self.url+'/api/course/jobs/'+r.json()['id'],timeout=5).json()
        self.assertEqual(saved['request']['requirements'],value['requirements'])
    def test_invalid_requirements_do_not_create_job(self):
        for value in (['错误类型'],'题'*2001):
            r=requests.post(self.url+'/api/course/jobs',json={'url':'https://b23.tv/abc','requirements':value},timeout=5)
            self.assertEqual(r.status_code,400)
    def test_missing_key_is_actionable(self):
        with patch.dict('os.environ',{'DEEPSEEK_API_KEY':''}):
            r=requests.post(self.url+'/api/course/probe',json={},timeout=5)
        self.assertEqual(r.status_code,409);self.assertEqual(r.json()['status'],'needs_model')

    def test_reference_upload_poll_and_private_storage(self):
        from urllib.parse import quote
        import time
        raw=('参考资料：只考动量和冲量。\n'*4000).encode()
        r=requests.post(self.url+'/api/course/references?name='+quote('教学要求.txt'),data=raw,
            headers={'Content-Type':'application/octet-stream'},timeout=5)
        self.assertEqual(r.status_code,200,r.text);identity=r.json()['id']
        for _ in range(100):
            result=requests.get(self.url+'/api/course/references/'+identity,timeout=5)
            if result.json()['status']!='processing':break
            time.sleep(.03)
        self.assertEqual(result.json()['status'],'ready',result.text)
        self.assertIn('动量',result.json()['preview']);self.assertNotIn(str(self.root),result.text)
        with patch.object(self.jobs.worker,'submit'):
            job=requests.post(self.url+'/api/course/jobs',json={'url':'https://b23.tv/abc','reference_ids':[identity]},timeout=5)
        self.assertEqual(job.status_code,200,job.text)
        self.assertEqual(job.json()['references'][0]['name'],'教学要求.txt')
        self.assertNotIn('units',job.text)
        self.assertEqual(requests.get(self.url+'/files/../private/course-references/'+identity+'/source.txt',timeout=5).status_code,404)

    def test_reference_upload_requires_correct_type_and_origin(self):
        for headers,code in [({'Content-Type':'text/plain'},415),
            ({'Content-Type':'application/octet-stream','Origin':'https://evil.example'},403)]:
            response=requests.post(self.url+'/api/course/references?name=a.txt',data=b'abc',headers=headers,timeout=5)
            self.assertEqual(response.status_code,code)
        response=requests.post(self.url+'/api/course/references?name=old.doc',data=b'abc',headers={'Content-Type':'application/octet-stream'},timeout=5)
        self.assertEqual(response.status_code,400)

    def test_regular_json_limit_is_not_relaxed_for_uploads(self):
        r=requests.post(self.url+'/api/course/settings',json={'model':'a'*70000},timeout=5)
        self.assertEqual(r.status_code,400)

    def test_reference_bytes_pass_through_real_chunked_gateway(self):
        import hashlib,http.client
        from awe.tunnel_gateway import GatewayServer
        gateway=GatewayServer(('127.0.0.1',0),self.http.server_port,'test','unused',lambda:'example.trycloudflare.com',require_auth=False)
        thread=threading.Thread(target=gateway.serve_forever,daemon=True);thread.start()
        connection=http.client.HTTPConnection('127.0.0.1',gateway.server_port,timeout=8)
        raw=('隧道上传的教学参考资料。'*5000).encode()
        try:
            connection.request('POST','/api/course/references?name=chunked.txt',body=iter([raw[:80000],raw[80000:]]),
                headers={'Host':'example.trycloudflare.com','Origin':'https://example.trycloudflare.com','Content-Type':'application/octet-stream'},encode_chunked=True)
            response=connection.getresponse();body=json.loads(response.read())
            self.assertEqual(response.status,200,body);self.assertEqual(body['sha256'],hashlib.sha256(raw).hexdigest())
        finally:
            connection.close();gateway.shutdown();gateway.server_close();thread.join()


if __name__=='__main__':unittest.main()
