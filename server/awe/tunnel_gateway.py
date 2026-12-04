"""Cloudflare隧道专用入口：可选密码校验，校验外部同源后代理到本机服务。"""
from __future__ import annotations
import argparse
import base64
import hmac
import http.client
import json
import secrets
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from . import config
from .course_core import atomic_json


class GatewayServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,upstream_port,username,password,allowed_host,require_auth=True):
        super().__init__(address,GatewayHandler)
        self.upstream_port=upstream_port
        self.authorization='Basic '+base64.b64encode((username+':'+password).encode()).decode()
        self.allowed_host=allowed_host
        self.require_auth=require_auth


class GatewayHandler(BaseHTTPRequestHandler):
    server_version='awe'
    def log_message(self,*args):pass
    def reply(self,code,message,authenticate=False):
        api=self.path.startswith('/api/')
        data=(json.dumps({'ok':False,'error':message},ensure_ascii=False) if api else message).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type',('application/json' if api else 'text/plain')+'; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        if authenticate:self.send_header('WWW-Authenticate','Basic realm="awe", charset="UTF-8"')
        self.end_headers()
        if self.command!='HEAD':self.wfile.write(data)

    def read_body(self):
        """把隧道的分块传输还原为有长度的请求，限制总量和请求边界。"""
        limit=65536
        if self.command=='POST' and urlsplit(self.path).path=='/api/course/references':
            from .course_references import MAX_UPLOAD
            limit=MAX_UPLOAD
        transfer=self.headers.get('Transfer-Encoding','').strip().lower()
        lengths=self.headers.get_all('Content-Length',[])
        if transfer and lengths:raise ValueError('请求同时包含两种内容长度，无法处理')
        if len(lengths)>1:raise ValueError('请求包含重复内容长度')
        if transfer:
            if transfer!='chunked':raise ValueError('不支持该传输编码')
            chunks=[];total=0;count=0
            while True:
                line=self.rfile.readline(1026)
                if len(line)>1024 or not line.endswith(b'\r\n'):raise ValueError('分块请求头不完整')
                size_text=line[:-2].split(b';',1)[0].strip()
                if not size_text or any(c not in b'0123456789abcdefABCDEF' for c in size_text):raise ValueError('分块长度无效')
                size=int(size_text,16);total+=size;count+=1
                if total>limit or count>8192:raise OverflowError('请求内容超过限制')
                if size==0:
                    trailer_size=0
                    while True:
                        trailer=self.rfile.readline(1026);trailer_size+=len(trailer)
                        if not trailer.endswith(b'\r\n') or len(trailer)>1024 or trailer_size>8192:raise ValueError('分块尾部无效')
                        if trailer==b'\r\n':return b''.join(chunks)
                chunk=self.rfile.read(size)
                if len(chunk)!=size or self.rfile.read(2)!=b'\r\n':raise ValueError('分块请求内容不完整')
                chunks.append(chunk)
        try:length=int(lengths[0]) if lengths else 0
        except ValueError:raise ValueError('请求长度无效') from None
        if not 0<=length<=limit:raise OverflowError('请求内容超过限制')
        body=self.rfile.read(length)
        if len(body)!=length:raise ValueError('请求内容不完整')
        return body

    def proxy(self):
        host=self.headers.get('Host','').lower()
        expected=self.server.allowed_host().strip().lower()
        if not expected or host!=expected:
            return self.reply(403,'当前域名不在此隧道的允许列表中')
        authorization=self.headers.get('Authorization','')
        if self.server.require_auth and not hmac.compare_digest(authorization.encode(),self.server.authorization.encode()):
            return self.reply(401,'请使用外网访问凭据登录',True)
        navigation=self.command in ('GET','HEAD') and self.headers.get('Sec-Fetch-Mode')=='navigate' and self.headers.get('Sec-Fetch-Dest')=='document'
        if self.headers.get('Sec-Fetch-Site')=='cross-site' and not navigation:
            return self.reply(403,'不接受跨站请求')
        origin=self.headers.get('Origin')
        if origin is not None and origin!='https://'+host:
            return self.reply(403,'请求来源与隧道地址不一致')
        if self.command=='POST' and origin!='https://'+host:
            return self.reply(403,'写操作需要从隧道页面发起')
        if not self.path.startswith('/') or self.path.startswith('//'):
            return self.reply(400,'请求路径无效')
        try:
            self.connection.settimeout(30)
            body=self.read_body()
        except OverflowError as error:return self.reply(413,str(error))
        except ValueError as error:return self.reply(400,str(error))
        except OSError:return self.reply(408,'读取请求超时，请重试')
        local='127.0.0.1:'+str(self.server.upstream_port)
        headers={'Host':local,'Connection':'close'}
        for name in ['Content-Type','Accept','Range','If-None-Match','If-Modified-Since','User-Agent']:
            if name in self.headers:headers[name]=self.headers[name]
        if origin:headers['Origin']='http://'+local
        # 外网密码只用于入口鉴权，不传递到组卷后台或模型服务。
        connection=http.client.HTTPConnection('127.0.0.1',self.server.upstream_port,timeout=210)
        started=False
        try:
            connection.request(self.command,self.path,body=body,headers=headers)
            response=connection.getresponse()
            self.send_response(response.status)
            started=True
            for key,value in response.getheaders():
                if key.lower() not in ('connection','transfer-encoding','server','date','cache-control'):
                    self.send_header(key,value)
            self.send_header('Cache-Control','no-store')
            self.send_header('Connection','close')
            self.end_headers()
            self.close_connection=True
            if self.command!='HEAD':
                while True:
                    chunk=response.read(65536)
                    if not chunk:break
                    self.wfile.write(chunk)
        except (OSError,http.client.HTTPException):
            # 不输出异常原文，避免上游链接或配置混入页面。
            if not started and not self.wfile.closed:
                try:self.reply(502,'本机组卷服务暂时不可用，请检查服务是否运行')
                except OSError:pass
        finally:connection.close()

    do_GET=proxy
    do_POST=proxy
    do_HEAD=proxy


def main():
    parser=argparse.ArgumentParser(description='启动本机隧道入口，访问模式采用本地配置')
    parser.add_argument('--port',type=int,default=8771)
    parser.add_argument('--upstream-port',type=int,default=8770)
    args=parser.parse_args()
    private=config.HOME/'private'
    path=private/'tunnel-access.json'
    if not path.exists():
        atomic_json(path,{'username':'awe','password':secrets.token_urlsafe(24)})
        try:path.chmod(0o600)
        except OSError:pass
    credentials=json.loads(path.read_text('utf-8'))
    def allowed():
        host_file=private/'tunnel-host.txt'
        return host_file.read_text('utf-8').strip() if host_file.exists() else ''
    server=GatewayServer(('127.0.0.1',args.port),args.upstream_port,
                         credentials['username'],credentials['password'],allowed,
                         require_auth=credentials.get('require_auth',True))
    mode='需要密码' if server.require_auth else '无需密码'
    print('隧道入口已启动（'+mode+'），监听本机端口'+str(args.port),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=='__main__':main()
