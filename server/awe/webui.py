"""本地 Web 控制台：登录态、依赖自检、产物下载。

只用标准库（http.server），不引额外依赖，方便装到任何一台教师机上。
默认只监听 127.0.0.1，凭本机访问即可，不要暴露到公网。
"""
from __future__ import annotations

import html
import json
import mimetypes
import shutil
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config
from .soft_ui import stylesheet
from .bilibili import BilibiliClient
from .zxxk import ZxxkClient
from . import qrlogin

PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>awe · 备课工具控制台</title>
<style>__AWE_STYLE__</style></head><body><div class="wrap">
<header><h1>awe</h1><span class="sub">备课工具 · 本地控制台</span><a href="/course" class="surface-link">视频自动组卷 →</a></header>
<div class="sub">B站素材 / 学科网题目 / 学案与试卷生成 —— 登录态与依赖都在本机，不上传任何账号信息。</div>

<div class="grid">
  <div class="card">
    <h2>B站账号 <span style="display:flex;gap:8px;align-items:center">
      <span id="b-badge" class="badge">检查中</span>
      <button class="ghost" style="margin:0;padding:4px 10px;font-size:12px" onclick="test('bilibili')">测试连通</button>
    </span></h2>
    <div class="hint">扫码登录最省事；不登录也能搜索、下载 1080P，登录后可取 AI 字幕与会员清晰度。</div>

    <div class="qr-wrap">
      <div class="qr-box" id="qr-box" role="button" tabindex="0" aria-label="获取B站登录二维码" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();startQr()}" onclick="startQr()" title="点击获取二维码">
        <div class="qr-ph">二维码<br>占位</div>
      </div>
      <div class="qr-side">
        <div id="qr-state" class="qr-state">尚未获取二维码</div>
        <button onclick="startQr()">获取二维码</button>
        <div class="hint" style="margin-top:6px">B 站 App → 我的 → 扫一扫</div>
      </div>
    </div>

    <details style="margin-top:10px">
      <summary class="hint" style="cursor:pointer">或者手动粘贴 Cookie</summary>
      <label>Cookie（F12 → Application → Cookies → bilibili.com，复制 SESSDATA）</label>
      <textarea id="b-cookie" placeholder="SESSDATA=xxxxx; bili_jct=xxxxx"></textarea>
      <button class="ghost" onclick="save('bilibili')">保存 Cookie</button>
    </details>
    <div class="msg" id="b-msg"></div>
  </div>

  <div class="card">
    <h2>学科网 / 组卷网 <span id="z-badge" class="badge">检查中</span></h2>
    <div class="hint">搜索与预览页读取免登录；下载原文件、组卷网搜题需要账号 cookie。</div>
    <div class="qr-wrap">
      <div class="qr-box" id="zqr-box" role="button" tabindex="0" aria-label="获取学科网登录二维码" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();startZqr()}" onclick="startZqr()" title="点击获取二维码">
        <div class="qr-ph">扫码登录<br>占位</div>
      </div>
      <div class="qr-side">
        <div id="zqr-state" class="qr-state">尚未获取二维码</div>
        <button onclick="startZqr()">获取二维码</button>
        <div class="hint" style="margin-top:6px">微信扫码 → 手机上点「同意学科网登录」</div>
      </div>
    </div>
    <details style="margin-top:10px" open>
      <summary class="hint" style="cursor:pointer">或者手动粘贴 Cookie</summary>
      <label>Cookie（zxxk.com 登录后复制整段 cookie）</label>
      <textarea id="z-cookie" placeholder="zxxk_member_token=...; ..."></textarea>
      <button onclick="save('zxxk')">保存 Cookie</button>
      <button class="ghost" onclick="test('zxxk')">测试连通</button>
    </details>
    <div class="msg" id="z-msg"></div>
  </div>

  <div class="card">
    <h2>出卷署名</h2>
    <label>学校（打印在页脚与课件首页）</label>
    <input id="school" placeholder="如：胶州四中">
    <label>默认主题</label>
    <select id="theme">
      <option value="blue">蓝（默认）</option><option value="teal">青绿</option>
      <option value="violet">紫</option><option value="orange">橙</option><option value="ink">墨黑</option>
    </select>
    <button onclick="saveConfig()">保存</button>
    <div class="msg" id="c-msg"></div>
  </div>

  <div class="card">
    <h2>运行环境</h2>
    <ul id="deps"></ul>
    <div class="hint">下载 B 站视频需要 <code>yt-dlp</code> 与 <code>ffmpeg</code>；过学科网 WAF 需要 <code>node</code>。</div>
  </div>
</div>

<div class="card">
  <h2>最近产物</h2>
  <ul id="files"><li>加载中…</li></ul>
</div>

<div class="card">
  <h2>接入 MCP</h2>
  <div class="hint">复制到 Claude Code / WorkBuddy / Cline 的 MCP 配置里（stdio）：</div>
  <pre id="mcpcfg"></pre>
</div>

<script>
const $ = (id) => document.getElementById(id);
async function api(path, body) {
  const r = await fetch(path, body ? {method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)} : {});
  return r.json();
}
function badge(el, tone, text){ el.className = 'badge ' + tone; el.textContent = text; }
async function refresh(){
  const s = await api('/api/status');
  badge($('b-badge'), s.bilibili.logged_in?'ok':'idle', s.bilibili.logged_in?'已登录':'未登录');
  badge($('z-badge'), s.zxxk.has_cookie?'ok':'warn', s.zxxk.has_cookie?'已导入 Cookie':'免登录可用');
  $('school').value = s.config.school || '';
  $('theme').value = s.config.theme || 'blue';
  const d = s.deps;
  $('deps').innerHTML = [
    ['yt-dlp', d['yt-dlp']], ['ffmpeg', d.ffmpeg], ['node', d.node]
  ].map(([k,v]) => `<li>${k}: <span style="color:var(--ink)">${v?'可用':'缺失'}</span></li>`).join('')
   + `<li>数据目录: <code>${s.home}</code></li>`;
  const f = s.recent_files || [];
  $('files').innerHTML = f.length ? f.map(x =>
    `<li><a href="/files/${encodeURIComponent(x.rel)}" target="_blank">${x.name}</a>
     <span class="hint"> · ${x.size_kb} KB</span></li>`).join('') : '<li>还没有产物，去 MCP 里调一次 <code>make_xuean</code></li>';
  $('mcpcfg').textContent = JSON.stringify({
    mcpServers: { awe: {
      command: s.python, args: ['-m', 'awe.server'],
      env: { PYTHONPATH: s.server_path, AWE_HOME: s.home }
    } }
  }, null, 2);
}
let qrTimer = null, qrKey = null;
async function startQr(){
  if (qrTimer) { clearInterval(qrTimer); qrTimer = null; }
  $('qr-state').className = 'qr-state'; $('qr-state').textContent = '获取中…';
  const r = await api('/api/qr/start', {site:'bilibili'});
  if (!r.ok) { $('qr-state').className='qr-state bad'; $('qr-state').textContent = r.error || '获取失败'; return; }
  qrKey = r.key;
  $('qr-box').innerHTML = '<img alt="B站登录二维码" src="' + r.qr + '">';
  $('qr-state').className = 'qr-state wait'; $('qr-state').textContent = '等待扫码（3 分钟内有效）';
  qrTimer = setInterval(pollQr, 2000);
}
async function pollQr(){
  if (!qrKey) return;
  const r = await api('/api/qr/poll', {site:'bilibili', key: qrKey});
  if (!r.ok) { $('qr-state').className='qr-state bad'; $('qr-state').textContent = r.error || '轮询失败'; return; }
  if (r.state === 'ok') {
    clearInterval(qrTimer); qrTimer = null; qrKey = null;
    $('qr-box').innerHTML = '<div class="qr-ph" >✓<br>已登录</div>';
    $('qr-state').className = 'qr-state ok';
    $('qr-state').textContent = '登录成功' + (r.uname ? '：' + r.uname : '') + '，cookie 已保存';
    refresh();
  } else if (r.state === 'scanned') {
    $('qr-state').className = 'qr-state wait'; $('qr-state').textContent = '已扫码，请在手机上点确认';
  } else if (r.state === 'expired') {
    clearInterval(qrTimer); qrTimer = null;
    $('qr-state').className = 'qr-state bad'; $('qr-state').textContent = '二维码已失效，点左侧重新获取';
    $('qr-box').innerHTML = '<div class="qr-ph">已失效<br>点击刷新</div>';
  } else {
    $('qr-state').className = 'qr-state wait'; $('qr-state').textContent = '等待扫码（3 分钟内有效）';
  }
}
let zqrTimer = null, zqrKey = null;
async function startZqr(){
  if (zqrTimer) { clearInterval(zqrTimer); zqrTimer = null; }
  $('zqr-state').className = 'qr-state'; $('zqr-state').textContent = '获取中…';
  const r = await api('/api/qr/start', {site:'zxxk'});
  if (!r.ok) { $('zqr-state').className='qr-state bad'; $('zqr-state').textContent = r.error || '获取失败'; return; }
  zqrKey = r.key;
  $('zqr-box').innerHTML = '<img alt="学科网登录二维码" src="' + r.qr + '">';
  $('zqr-state').className = 'qr-state wait'; $('zqr-state').textContent = '等待扫码（3 分钟内有效）';
  zqrTimer = setInterval(pollZqr, 2000);
}
async function pollZqr(){
  if (!zqrKey) return;
  const r = await api('/api/qr/poll', {site:'zxxk', key: zqrKey});
  if (!r.ok) { $('zqr-state').className='qr-state bad'; $('zqr-state').textContent = r.error || '轮询失败'; return; }
  if (r.state === 'ok') {
    clearInterval(zqrTimer); zqrTimer = null; zqrKey = null;
    $('zqr-box').innerHTML = '<div class="qr-ph" >✓<br>已登录</div>';
    $('zqr-state').className = 'qr-state ok';
    $('zqr-state').textContent = '登录成功，cookie 已保存';
    refresh();
  } else if (r.state === 'scanned') {
    $('zqr-state').className = 'qr-state wait'; $('zqr-state').textContent = r.message || '已扫码，请在手机上点确认';
  } else if (r.state === 'expired') {
    clearInterval(zqrTimer); zqrTimer = null;
    $('zqr-state').className = 'qr-state bad'; $('zqr-state').textContent = r.message || '二维码已失效，点左侧重新获取';
    $('zqr-box').innerHTML = '<div class="qr-ph">已失效<br>点击刷新</div>';
  } else {
    $('zqr-state').className = 'qr-state wait'; $('zqr-state').textContent = '等待扫码（3 分钟内有效）';
  }
}
async function save(site){
  const val = site === 'bilibili' ? $('b-cookie').value : $('z-cookie').value;
  const el = site === 'bilibili' ? $('b-msg') : $('z-msg');
  const r = await api('/api/cookie', {site, cookie: val});
  el.className = 'msg ' + (r.ok?'ok':'bad');
  el.textContent = r.ok ? '已保存到 ' + r.path : ('保存失败：' + r.error);
  refresh();
}
async function test(site){
  const el = site === 'bilibili' ? $('b-msg') : $('z-msg');
  el.className = 'msg'; el.textContent = '测试中…';
  const r = await api('/api/test', {site});
  el.className = 'msg ' + (r.ok?'ok':'bad');
  el.textContent = r.ok ? r.detail : ('失败：' + r.detail);
}
async function saveConfig(){
  const r = await api('/api/config', {school:$('school').value, theme:$('theme').value});
  $('c-msg').className = 'msg ok'; $('c-msg').textContent = r.ok ? '已保存' : '失败';
}
refresh();
</script></div></body></html>
""".replace("__AWE_STYLE__",stylesheet("console"))


def _status() -> dict:
    cfg = config.load()
    bili_ok = False
    try:
        bili_ok = BilibiliClient(cookie=config.read_cookie("bilibili"), timeout=8).is_login()
    except Exception:
        bili_ok = False
    files = []
    out = Path(cfg.get("out_dir") or config.OUT_DIR)
    if out.exists():
        for p in sorted(out.rglob("*"), key=lambda x: x.stat().st_mtime, reverse=True)[:12]:
            if p.is_file() and p.suffix.lower() in (".docx", ".pptx", ".pdf", ".md", ".mp3", ".mp4", ".txt"):
                files.append({"name": p.name, "rel": str(p.relative_to(out)),
                              "size_kb": max(1, p.stat().st_size // 1024)})
    return {
        "home": str(config.HOME),
        "config": cfg,
        "bilibili": {"logged_in": bili_ok, "has_cookie": bool(config.read_cookie("bilibili"))},
        "zxxk": {"has_cookie": bool(config.read_cookie("zxxk"))},
        "deps": {k: bool(shutil.which(k)) for k in ("yt-dlp", "ffmpeg", "node")},
        "recent_files": files,
        "python": sys.executable,
        "server_path": str(Path(__file__).resolve().parent.parent),
    }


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
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text, code=200, ctype="text/html; charset=utf-8"):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/course" or path.startswith("/api/course/"):
            if not self._course_origin():
                return
            from .course_web import handle_get
            if handle_get(self, path):
                return
        if path in ("/", "/index.html"):
            return self._text(PAGE)
        if path == "/api/status":
            return self._json(_status())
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
        if path.startswith("/api/course/") and not self._course_origin(write=True):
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

        if path == "/api/cookie":
            site = str(body.get("site") or "")
            if site not in ("bilibili", "zxxk"):
                return self._json({"ok": False, "error": "unknown site"}, 400)
            cookie = str(body.get("cookie") or "").strip()
            if not cookie:
                return self._json({"ok": False, "error": "cookie 为空"})
            p = config.write_cookie(site, cookie)
            return self._json({"ok": True, "path": str(p)})

        if path == "/api/config":
            cfg = config.load()
            for k in ("school", "author", "theme"):
                if k in body:
                    cfg[k] = body[k]
            config.save(cfg)
            return self._json({"ok": True, "config": cfg})

        if path == "/api/qr/start":
            return self._json(qrlogin.start(body.get("site") or "bilibili"))
        if path == "/api/qr/poll":
            key = str(body.get("key") or "")
            site = body.get("site") or "bilibili"
            r = qrlogin.poll(key, site)
            if r.get("state") == "ok" and r.get("cookie"):
                if site == "zxxk":
                    config.write_cookie("zxxk", r["cookie"])
                    from . import zxxk_qr
                    v = zxxk_qr.verify(r["cookie"])
                    r["verified"] = v.get("ok")
                elif r.get("has_sessdata"):
                    config.write_cookie("bilibili", r["cookie"])
                    v = qrlogin.verify(r["cookie"])
                    r["verified"] = v.get("ok")
                    r["uname"] = v.get("uname")
            return self._json(r)
        if path == "/api/test":
            site = body.get("site")
            if site == "bilibili":
                c = BilibiliClient(cookie=config.read_cookie("bilibili"), timeout=10)
                try:
                    r = c.search("高考", page_size=2)
                    login = c.is_login()
                    return self._json({"ok": True,
                                       "detail": f"搜索正常，返回 {r.get('total')} 条；"
                                                 f"{'已登录' if login else '未登录（只能 1080P）'}"})
                except Exception as e:
                    return self._json({"ok": False, "detail": f"{type(e).__name__}: {e}"})
            if site == "zxxk":
                try:
                    c = ZxxkClient(cookie_file=config.cookie_path("zxxk"))
                    ck = config.read_cookie("zxxk")
                    if ck:
                        c.http.set_cookies(ck)
                    r = c.search("高考", page_size=2)
                    if r.get("ok"):
                        return self._json({"ok": True,
                                           "detail": f"学科网接口正常，命中 {r.get('total')} 条"})
                    return self._json({"ok": False, "detail": r.get("error") or "被拦截"})
                except Exception as e:
                    return self._json({"ok": False, "detail": f"{type(e).__name__}: {e}"})
            return self._json({"ok": False, "detail": "unknown site"})
        return self._json({"ok": False, "error": "not found"}, 404)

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
    print(f"awe 控制台: http://{host}:{port}/  （Ctrl+C 退出）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    serve()
