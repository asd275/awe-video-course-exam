"""视频组卷的本机服务入口与HTTP边界。"""
from __future__ import annotations

import json
import mimetypes
import socket
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,quote,unquote,urlsplit
from . import config


class Handler(BaseHTTPRequestHandler):
    server_version='awe'

    def log_message(self,*arguments):
        pass

    def _respond(self,data,status,media_type,headers=None):
        if status>=400 and self.command=='POST' and not getattr(self,'_input_consumed',False):
            lengths=self.headers.get_all('Content-Length',[])
            try:
                size=int(lengths[0]) if len(lengths)==1 else 0
                if 0<size<=24*1024*1024 and not self.headers.get('Transfer-Encoding'):
                    self.connection.settimeout(.2);self.rfile.read(size)
            except (OSError,ValueError):pass
            self._input_consumed=True
        self.send_response(status)
        for name,value in {'Content-Type':media_type,'Content-Length':str(len(data)),
            'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',**(headers or {})}.items():
            self.send_header(name,value)
        self.end_headers();self.wfile.write(data)
        if status>=400:
            self.close_connection=True;self.wfile.flush()
            try:self.connection.shutdown(socket.SHUT_WR)
            except OSError:pass

    def _json(self,value,code=200):
        from .course_web import UI_VERSION
        self._respond(json.dumps(value,ensure_ascii=False).encode('utf-8'),code,
            'application/json; charset=utf-8',{'X-Awe-UI-Version':UI_VERSION})

    def _text(self,text,code=200,ctype='text/html; charset=utf-8'):
        self._respond(text.encode('utf-8'),code,ctype,{'X-Frame-Options':'DENY'})

    def _course_origin(self,write=False,content_type='application/json'):
        authority=self.headers.get('Host','');origin=self.headers.get('Origin')
        try:
            parsed=urlsplit('http://'+authority)
            valid=parsed.hostname in ('localhost','127.0.0.1','::1') and not parsed.username and not parsed.password
            valid=valid and parsed.path=='' and (not origin or origin=='http://'+authority)
        except ValueError:valid=False
        if not valid:
            self._json({'ok':False,'error':'组卷接口仅允许本机同源访问'},403);return False
        if write and self.headers.get_content_type()!=content_type:
            self._json({'ok':False,'error':'请通过本地页面提交配置'},415);return False
        return True

    def _body(self,maximum):
        sizes=self.headers.get_all('Content-Length',[])
        if len(sizes)!=1 or self.headers.get('Transfer-Encoding'):
            raise ValueError('需要唯一的请求长度')
        size=int(sizes[0])
        if size<0 or size>maximum:raise OverflowError('请求过大')
        self.connection.settimeout(30)
        data=self.rfile.read(size)
        self._input_consumed=True
        if len(data)!=size:raise ValueError('请求内容不完整')
        return data

    def _download(self,path):
        if not self._course_origin():return
        root=Path(config.load().get('out_dir') or config.OUT_DIR).resolve()
        try:target=(root/unquote(path[len('/files/'):])).resolve()
        except (OSError,ValueError):return self._text('not found',404)
        if target==root or not target.is_relative_to(root) or not target.is_file():
            return self._text('not found',404)
        self._respond(target.read_bytes(),200,mimetypes.guess_type(target.name)[0] or 'application/octet-stream',
            {'Content-Disposition':"attachment; filename*=UTF-8''"+quote(target.name)})

    def do_GET(self):
        path=urlsplit(self.path).path
        if path.startswith('/files/'):return self._download(path)
        if path in ('/','/course','/index.html') or path.startswith('/api/course/'):
            if not self._course_origin():return
            from .course_web import handle_get
            if handle_get(self,path):return
        self._text('not found',404)

    def _reference_upload(self):
        if not self._course_origin(write=True,content_type='application/octet-stream'):return
        from .course_references import MAX_UPLOAD,reference_store
        try:
            names=parse_qs(urlsplit(self.path).query).get('name',[])
            if len(names)!=1:raise ValueError('需要一个资料名称')
            data=self._body(MAX_UPLOAD)
            if not data:raise ValueError('资料为空')
            self._json(reference_store().upload(names[0],data))
        except OverflowError:self._json({'ok':False,'error':'每份资料不能超过20MB'},413)
        except ValueError:self._json({'ok':False,'error':'资料上传无效，请检查文件名、类型及大小'},400)
        except OSError:self._json({'ok':False,'error':'上传未完成，请检查网络及本机存储后重试'},400)

    def do_POST(self):
        path=urlsplit(self.path).path
        if path=='/api/course/assistant/transport':
            from .course_assistant import handle_transport
            return handle_transport(self)
        if path=='/api/course/references':return self._reference_upload()
        if not path.startswith('/api/course/'):
            return self._json({'ok':False,'error':'接口不存在'},404)
        if not self._course_origin(write=True):return
        try:
            body=json.loads(self._body(65536) or b'{}')
            if not isinstance(body,dict):raise ValueError('输入必须为对象')
        except OverflowError:return self._json({'ok':False,'error':'请求过大'},400)
        except (ValueError,OSError):return self._json({'ok':False,'error':'bad json'},400)
        from .course_web import handle_post
        if not handle_post(self,path,body):self._json({'ok':False,'error':'接口不存在'},404)


def serve(port=None,host='127.0.0.1'):
    config.ensure_dirs()
    selected_port=int(port if port is not None else config.load()['webui_port'])
    with ThreadingHTTPServer((host,selected_port),Handler) as application:
        print('awe 视频自动组卷：http://{}:{}/'.format(host,application.server_port),flush=True)
        try:application.serve_forever()
        except KeyboardInterrupt:pass


if __name__=='__main__':serve()
