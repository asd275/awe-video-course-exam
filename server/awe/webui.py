"""视频自动组卷的本机HTTP服务：单一页面、同源接口和产物下载。"""
from __future__ import annotations

import json
import mimetypes
import socket
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config


class Handler(BaseHTTPRequestHandler):
    server_version = "awe"

    def log_message(self, fmt, *args):  # 静音访问日志
        return

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        from .course_web import UI_VERSION
        self.send_header("X-Awe-UI-Version", UI_VERSION)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)
        if code>=400:
            # Windows can reset a socket closed with an unread rejected body.
            # Send the complete error response and a FIN before closing it.
            self.wfile.flush()
            try:self.connection.shutdown(socket.SHUT_WR)
            except OSError:pass

    def _text(self, text, code=200, ctype="text/html; charset=utf-8"):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html", "/course") or path.startswith("/api/course/"):
            if not self._course_origin():
                return
            from .course_web import handle_get
            if handle_get(self, path):
                return
        if path.startswith("/files/"):
            rel = urllib.parse.unquote(path[len("/files/"):])
            cfg = config.load()
            root = Path(cfg.get("out_dir") or config.OUT_DIR).resolve()
            target = (root / rel).resolve()
            if root not in target.parents or not target.is_file():
                return self._text("not found", 404)
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition",
                             f"attachment; filename*=UTF-8''{urllib.parse.quote(target.name)}")
            self.end_headers()
            self.wfile.write(body)
            return
        return self._text("not found", 404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path=='/api/course/assistant/transport':
            from .course_assistant import handle_transport
            return handle_transport(self)
        if path == '/api/course/references':
            if not self._course_origin(write=True,content_type='application/octet-stream'):return
            from .course_references import MAX_UPLOAD,reference_store
            try:
                if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1:
                    return self._json({'ok':False,'error':'上传请求须有唯一文件长度'},400)
                length=int(self.headers['Content-Length'])
                if not 0<length<=MAX_UPLOAD:return self._json({'ok':False,'error':'每份资料须大于0字节且不超过20MB'},413)
                names=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('name',[])
                if len(names)!=1:raise ValueError('缺少文件名')
                self.connection.settimeout(30)
                raw=self.rfile.read(length)
                if len(raw)!=length:raise ValueError('上传内容不完整')
                return self._json(reference_store().upload(names[0],raw))
            except ValueError:
                return self._json({'ok':False,'error':'资料上传无效，请检查文件名及格式；支持PDF、DOCX、PPTX、TXT、MD和常见图片'},400)
            except OSError:
                return self._json({'ok':False,'error':'上传失败，请检查网络或本机存储后重试'},400)
        if not path.startswith("/api/course/"):
            return self._json({"ok":False,"error":"接口不存在"},404)
        if not self._course_origin(write=True):
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 65536:
                raise ValueError("请求过大")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("输入必须为对象")
        except Exception:
            return self._json({"ok": False, "error": "bad json"}, 400)

        if path.startswith("/api/course/"):
            from .course_web import handle_post
            if handle_post(self, path, body):
                return

        return self._json({"ok": False, "error": "接口不存在"}, 404)

    def _course_origin(self, write=False,content_type='application/json'):
        host = self.headers.get("Host", "")
        parsed = urllib.parse.urlsplit("http://"+host)
        origin = self.headers.get("Origin")
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1") or (origin and origin != "http://"+host):
            self._json({"ok": False, "error": "组卷接口仅允许本机同源访问"}, 403)
            return False
        if write and self.headers.get("Content-Type", "").split(";")[0] != content_type:
            self._json({"ok": False, "error": "请通过本地页面提交配置"}, 415)
            return False
        return True


def serve(port: int | None = None, host: str = "127.0.0.1") -> None:
    config.ensure_dirs()
    port = port or int(config.load().get("webui_port") or 8770)
    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"awe 视频自动组卷: http://{host}:{port}/  （Ctrl+C 退出）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    serve()
