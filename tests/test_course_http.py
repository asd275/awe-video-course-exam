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
from awe.webui import Handler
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
        self.assertIn('开始组卷',r.text);self.assertIn('password',r.text)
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
