"""经用户授权的普通Chrome连接；会话端点仅保存在本机私有目录。"""
from __future__ import annotations
import json
import os
import subprocess
import time
import threading
import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from . import config
from .course_core import NeedAction,atomic_json,process_alive

INSTALL_URL='https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm'
SOURCE_URL='https://github.com/microsoft/playwright/tree/main/packages/extension#readme'
_CONNECT_LOCK=threading.RLock()


def private_root():return config.HOME/'private'/'chrome-bridge'


def preference():
    try:value=json.loads((private_root()/'preference.json').read_text('utf-8'))
    except (OSError,ValueError):return 'dedicated'
    return value['mode'] if isinstance(value,dict) and value.get('mode') in ('extension','assistant') else 'dedicated'


def set_preference(mode):
    if mode not in ('extension','assistant','dedicated'):raise ValueError('浏览器方式无效')
    atomic_json(private_root()/'preference.json',{'mode':mode})
    return {**status(),'mode':mode}


def session():
    try:
        value=json.loads((private_root()/'chrome-session.json').read_text('utf-8'))
        if isinstance(value,dict) and process_alive(value.get('pid')):return value
        if isinstance(value,dict) and value.get('status') not in ('ready','awaiting_approval'):return value
    except (OSError,ValueError):pass
    return {'status':'closed'}


def status():
    if preference()=='assistant':
        from .course_assistant import status as assistant_status
        return assistant_status()
    raw=session();kind=raw.get('status','closed')
    texts={
        'closed':'正常Chrome尚未连接。安装微软官方Playwright扩展后，点击连接并在Chrome中确认本次授权。',
        'awaiting_approval':'正在等待Chrome中的扩展连接确认；请只授权本次组卷任务使用的标签组。',
        'ready':'正常Chrome已连接。请保持Chrome打开，直接继续原任务；实际取题时仍会核验登录和官网验证状态。',
        'missing_extension':'未找到微软官方Playwright扩展。请先在正常使用的Chrome中安装，再点击连接。',
        'unsupported_runtime':'当前Playwright运行时不支持扩展连接，请更新本地连接组件。',
        'failed':'Chrome连接未完成或被取消。请检查官方扩展及Chrome中的授权提示后重新连接。',
    }
    if kind=='closed' and raw.get('reason')=='browser_disconnected':
        texts['closed']='Chrome连接已断开，无需重装扩展。若正在安全验证，请先在保留的题库页完成验证，再重新连接并继续任务。'
    if kind=='closed' and raw.get('reason')=='manual_verification':
        texts['closed']='已为官网验证释放调试连接。请在保留的题库页手动完成验证，保持该页打开，然后重新连接Chrome并继续原任务。'
    mapped={'ready':'ready','awaiting_approval':'opening','closed':'closed'}
    return {'mode':'extension','status':mapped.get(kind,'failed'),'connection_state':kind,
        'message':texts.get(kind,texts['failed']),'install_url':INSTALL_URL,'source_url':SOURCE_URL}


def runtime_paths():
    try:import playwright
    except ImportError:raise NeedAction('needs_dependencies','请先安装视频组卷所需的Playwright组件') from None
    driver=Path(playwright.__file__).parent/'driver'
    node=driver/('node.exe' if os.name=='nt' else 'node')
    core=driver/'package/lib/coreBundle.js'
    if not node.is_file() or not core.is_file():
        raise NeedAction('needs_dependencies','本地Playwright运行时不完整，请修复视频组卷组件')
    return node,core


def connect():
    if preference()=='assistant':
        from .course_assistant import connect as assistant_connect
        return assistant_connect()
    with _CONNECT_LOCK:return _connect()


def _connect():
    if session().get('status') in ('ready','awaiting_approval'):return {'ok':True,**status()}
    node,core=runtime_paths();root=private_root();root.mkdir(parents=True,exist_ok=True)
    (root/'chrome-disconnect').unlink(missing_ok=True)
    atomic_json(root/'chrome-session.json',{'status':'awaiting_approval','pid':os.getpid()})
    env=dict(os.environ)
    # Do not supply another project's auto-approval token. The official
    # extension can still retain approvals of its own; do not promise a prompt
    # on every reconnection or represent tab selection as a security boundary.
    for name in list(env):
        if name.startswith(('PLAYWRIGHT_MCP_','PWTEST_','AWE_CHROME_BRIDGE_TEST')):env.pop(name,None)
    try:
        subprocess.Popen([str(node),str(Path(__file__).with_name('bin')/'chrome-bridge.js'),
            str(core),str(root),str(os.getpid())],env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except OSError:
        atomic_json(root/'chrome-session.json',{'status':'failed'})
        raise NeedAction('needs_dependencies','Chrome连接组件未能启动，请检查本地运行时后重试') from None
    return {'ok':True,**status()}


def disconnect(reason='disconnect_requested'):
    if preference()=='assistant':
        from .course_assistant import disconnect as assistant_disconnect
        return assistant_disconnect()
    return disconnect_extension(reason)


def disconnect_extension(reason='disconnect_requested'):
    root=private_root();root.mkdir(parents=True,exist_ok=True)
    (root/'chrome-disconnect').write_text(reason,'utf-8')
    return {'ok':True,'status':'closing','mode':'extension','message':'正在断开本次连接，日常Chrome窗口会保留'}


def allowed_navigation(url):
    if url=='about:blank':return True
    try:
        parsed=urlsplit(url);host=parsed.hostname or ''
        return parsed.scheme=='https' and not parsed.username and parsed.port in (None,443) and (
            host=='zujuan.xkw.com' or host in ('sso.xkw.com','sso.zxxk.com'))
    except ValueError:return False


class ScopedRequest:
    def __init__(self,request):self.raw=request
    def get(self,url,**kwargs):
        parsed=urlsplit(url);host=parsed.hostname or ''
        if parsed.scheme!='https' or parsed.username or parsed.port not in (None,443) or not any(host.endswith('.'+domain) or host==domain for domain in ('xkw.com','zxxk.com','xkw.com.cn')):
            raise NeedAction('needs_network','已阻止请求组卷题目来源以外的资源')
        return self.raw.get(url,**kwargs)


class ChromeContext:
    """只记录并关闭任务创建的页面；公共图片请求不复制日常浏览器Cookie。"""
    def __init__(self,raw,request,task_id='manual'):
        self.raw=raw;self.request=ScopedRequest(request);self.owned=[];self.listeners=[]
        self.preserved=[];self.active_page=None;self.restored=None;self.handed_off=False;self.recovered_page=None
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',task_id):raise ValueError('任务标识无效')
        self.handoff_path=private_root()/('handoff-'+task_id+'.json')
        self.routes={}
        self.raw.on('page',self._popup)
    def _popup(self,page):
        try:
            if page.opener() in self.owned:self._register(page)
        except Exception:pass
    def _register(self,page):
        if page in self.owned:return page
        self.owned.append(page)
        def restrict(route):
            request=route.request
            if request.is_navigation_request() and request.frame==page.main_frame and not allowed_navigation(request.url):route.abort()
            else:route.continue_()
        try:page.route('**/*',restrict)
        except Exception:
            try:page.close()
            except Exception:pass
            raise NeedAction('needs_browser_connection','Chrome连接无法限制任务页面范围，请重新连接后再试') from None
        self.routes[page]=restrict
        for listener in self.listeners:listener(page)
        return page
    @property
    def pages(self):return [page for page in self.owned if not page.is_closed()]
    def new_page(self):
        page=self.restored
        self.restored=None
        self.active_page=page or self._register(self.raw.new_page())
        return self.active_page
    def release_page(self,page):
        if page not in self.preserved:
            try:page.close()
            except Exception:pass
            if self.active_page is page:
                self.active_page=next((p for p in self.pages if p is not page),None)
    def handoff(self,page):
        """停止自动操作、保留验证页，并释放整个扩展调试连接。"""
        if not self.handed_off:
            self.handed_off=True
            if page not in self.pages:page=next(iter(self.pages),None)
            if page in self.owned:
                self.preserved.append(page)
                marker=uuid.uuid4().hex
                try:
                    # Only task-owned tabs receive this random, nonsecret marker.
                    # No validation URL, cookie or account data is persisted.
                    page.evaluate('(marker)=>sessionStorage.setItem("__awe_verification_tab",marker)',marker)
                    atomic_json(self.handoff_path,{'marker':marker})
                except Exception:pass
                try:page.bring_to_front()
                except Exception:pass
                try:page.unroute('**/*',self.routes.get(page))
                except Exception:pass
            disconnect('manual_verification')
        raise NeedAction('needs_manual_verification','已暂停任务并释放Chrome调试连接，验证页会保留。请等顶部“正在调试此浏览器”提示消失，在该页手动完成验证；不要关闭验证页。通过后重新连接Chrome，再点击“验证完成，继续任务”。已有课程、候选题和核验进度已保留。')
    def restore_pending(self):
        try:record=json.loads(self.handoff_path.read_text('utf-8'))
        except (OSError,ValueError):return
        marker=record.get('marker') if isinstance(record,dict) else None
        if not isinstance(marker,str) or not re.fullmatch(r'[0-9a-f]{32}',marker):return
        for page in self.raw.pages:
            if page.url=='about:blank' or not allowed_navigation(page.url):continue
            try:matched=page.evaluate('()=>sessionStorage.getItem("__awe_verification_tab")')==marker
            except Exception:continue
            if not matched:continue
            self._register(page);self.active_page=page
            from .course_bank import check_browser_access
            # Inspect the retained page BEFORE any navigation or refresh.
            check_browser_access(self,page)
            try:page.locator('.subject-menu__title,.tk-quest-item,.answer-box,#pui_maintitle').first.wait_for(state='attached',timeout=8000)
            except Exception:self.handoff(page)
            page.evaluate('()=>sessionStorage.removeItem("__awe_verification_tab")')
            self.restored=page;self.recovered_page=page
            self.handoff_path.unlink(missing_ok=True)
            return
        # A closed/unselected tab must not cause an unrelated tab to be adopted.
        # Fall back to a fresh task tab and the normal access check, using the
        # same Chrome profile; no cache or search-round authorization is reset.
        self.handoff_path.unlink(missing_ok=True)
    def on(self,event,listener):
        if event=='page':self.listeners.append(listener)
        else:raise ValueError('不支持监听日常浏览器范围的事件')
    def close(self):
        try:self.raw.remove_listener('page',self._popup)
        except Exception:pass
        for page in self.pages:self.release_page(page)
        try:self.request.raw.dispose()
        except Exception:pass


@contextmanager
def browser(engine,task_id='manual'):
    data=session()
    if data.get('status')!='ready' or not isinstance(data.get('endpoint'),str):
        raise NeedAction('needs_browser_connection','请打开“正常Chrome连接”，安装官方扩展并确认连接后继续；原任务进度已保留')
    from importlib.metadata import version
    if str(data.get('version','')).split('.')[:2]!=version('playwright').split('.')[:2]:
        disconnect()
        raise NeedAction('needs_browser_connection','本地连接组件已更新，请断开后重新连接Chrome，再继续原任务')
    remote=None;context=None
    try:
        try:remote=engine.chromium.connect(data['endpoint'],timeout=10000)
        except Exception:
            raise NeedAction('needs_browser_connection','Chrome连接已失效，请重新连接后继续原任务') from None
        if not remote.contexts:raise NeedAction('needs_browser_connection','连接中没有可用的Chrome标签组，请重新确认连接')
        # A separate, empty-cookie API context avoids exporting unrelated
        # browser cookies. Signed official answers are captured from task tabs.
        context=ChromeContext(remote.contexts[0],engine.request.new_context(),task_id)
        context.restore_pending()
        yield context
    finally:
        if context:context.close()
        if remote:
            try:remote.close()  # Disconnects this remote client, not the user's Chrome.
            except Exception:pass
