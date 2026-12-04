"""隧道入口必须先鉴权，且不能把跨站请求伪装成本机同源。"""
import base64
import http.client
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import requests
from awe.tunnel_gateway import GatewayServer


class Upstream(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        data=(self.headers['Host']+'|'+self.headers.get('Authorization','')+'|'+self.path).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def do_POST(self):
        data=self.headers.get('Origin','').encode()
        self.rfile.read(int(self.headers.get('Content-Length','0')))
        self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)


class TunnelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.origin=ThreadingHTTPServer(('127.0.0.1',0),Upstream)
        cls.gateway=GatewayServer(('127.0.0.1',0),upstream_port=cls.origin.server_port,
                                  username='awe',password='仅用于测试的独立口令',allowed_host=lambda:'example.trycloudflare.com')
        cls.threads=[]
        for server in (cls.origin,cls.gateway):
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start();cls.threads.append(t)
        cls.url=f'http://127.0.0.1:{cls.gateway.server_port}'
        cls.headers={'Host':'example.trycloudflare.com','Authorization':'Basic '+base64.b64encode('awe:仅用于测试的独立口令'.encode()).decode()}
    @classmethod
    def tearDownClass(cls):
        for server in (cls.gateway,cls.origin):server.shutdown();server.server_close()
        for t in cls.threads:t.join()
    def test_every_route_requires_login(self):
        for path in ['/course','/api/course/settings','/api/status','/files/example.docx']:
            self.assertEqual(requests.get(self.url+path,headers={'Host':'example.trycloudflare.com'},timeout=3).status_code,401)
    def test_authenticated_page_proxies_and_strips_password(self):
        response=requests.get(self.url+'/course',headers=self.headers,timeout=3)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.text,f'127.0.0.1:{self.origin.server_port}||/course')
    def test_authenticated_same_origin_post(self):
        response=requests.post(self.url+'/api/course/resume',json={},headers={**self.headers,'Origin':'https://example.trycloudflare.com'},timeout=3)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.text,f'http://127.0.0.1:{self.origin.server_port}')

    def test_only_reference_upload_can_exceed_small_json_limit(self):
        headers={**self.headers,'Origin':'https://example.trycloudflare.com','Content-Type':'application/octet-stream'}
        data=b'x'*100000
        for path,code in [('/api/course/references?name=a.txt',200),('/api/course/settings',413),('/api/course/references/other',413)]:
            response=requests.post(self.url+path,data=data,headers=headers,timeout=5)
            self.assertEqual(response.status_code,code,response.text)
        status,_,_=self.chunked('POST','/api/course/references?name=a.txt',[data],{'Content-Type':'application/octet-stream'})
        self.assertEqual(status,200)
    def test_wrong_password_rejected(self):
        self.assertEqual(requests.get(self.url+'/course',headers={**self.headers,'Authorization':'Basic bad'},timeout=3).status_code,401)
    def test_cross_site_and_missing_origin_post_rejected(self):
        for origin in ['https://evil.example',None]:
            headers=dict(self.headers)
            if origin:headers['Origin']=origin
            self.assertEqual(requests.post(self.url+'/api/course/settings',json={},headers=headers,timeout=3).status_code,403)
    def test_wrong_host_rejected_even_with_password(self):
        self.assertEqual(requests.get(self.url+'/course',headers={**self.headers,'Host':'evil.example'},timeout=3).status_code,403)
    def test_link_navigation_allowed_but_cross_site_embedding_rejected(self):
        headers={**self.headers,'Sec-Fetch-Site':'cross-site','Sec-Fetch-Mode':'navigate','Sec-Fetch-Dest':'document'}
        self.assertEqual(requests.get(self.url+'/course',headers=headers,timeout=3).status_code,200)
        headers['Sec-Fetch-Dest']='iframe'
        self.assertEqual(requests.get(self.url+'/course',headers=headers,timeout=3).status_code,403)

    def test_password_can_be_disabled_without_disabling_origin_checks(self):
        server=GatewayServer(('127.0.0.1',0),upstream_port=self.origin.server_port,
            username='awe',password='未使用的测试口令',allowed_host=lambda:'example.trycloudflare.com',require_auth=False)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url=f'http://127.0.0.1:{server.server_port}'
        headers={'Host':'example.trycloudflare.com'}
        try:
            for path in ['/course','/api/course/settings','/api/course/jobs','/files/example.docx']:
                response=requests.get(url+path,headers=headers,timeout=3)
                self.assertEqual(response.status_code,200)
                self.assertNotIn('WWW-Authenticate',response.headers)
            response=requests.post(url+'/api/course/resume',json={},headers={**headers,'Origin':'https://example.trycloudflare.com'},timeout=3)
            self.assertEqual(response.status_code,200)
            self.assertEqual(requests.post(url+'/api/course/settings',json={},headers={**headers,'Origin':'https://evil.example'},timeout=3).status_code,403)
            self.assertEqual(requests.get(url+'/course',headers={'Host':'evil.example'},timeout=3).status_code,403)
        finally:
            server.shutdown();server.server_close();thread.join()

    def chunked(self,method,path,chunks,extra=None):
        connection=http.client.HTTPConnection('127.0.0.1',self.gateway.server_port,timeout=3)
        headers={**self.headers,**(extra or {})}
        if method=='POST':headers['Origin']='https://example.trycloudflare.com'
        try:
            connection.request(method,path,body=iter(chunks),headers=headers,encode_chunked=True)
            response=connection.getresponse()
            return response.status,response.getheader('Content-Type'),response.read()
        finally:connection.close()

    def test_cloudflare_chunked_get_and_post_are_decoded(self):
        status,kind,body=self.chunked('GET','/api/course/jobs',[])
        self.assertEqual(status,200)
        self.assertIn(b'/api/course/jobs',body)
        status,kind,body=self.chunked('POST','/api/course/resume',[b'{',b'}'],{'Content-Type':'application/json'})
        self.assertEqual(status,200)

    def test_chunked_request_limit_and_json_error(self):
        import json
        status,kind,body=self.chunked('POST','/api/course/resume',[b'x'*65537])
        self.assertEqual(status,413)
        self.assertIn('application/json',kind)
        self.assertFalse(json.loads(body)['ok'])


if __name__=='__main__':unittest.main()
