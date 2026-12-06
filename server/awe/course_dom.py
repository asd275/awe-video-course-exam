"""用专用扩展的固定DOM命令适配题库及官网导出，不建立浏览器调试连接。"""
from __future__ import annotations
import json
import base64
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from . import config
from .course_core import NeedAction,atomic_json
from .course_assistant import broker
from .course_chrome import ScopedRequest,allowed_navigation


class DOMContext:
    def __init__(self,request,task_id='manual',transport=None):
        import re
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',task_id):raise ValueError('任务标识无效')
        self.task=task_id;self.transport=transport or broker();self.request=ScopedRequest(request)
        self.owned=[];self.preserved=[];self.restored=None;self.active_page=None;self.recovered_page=None;self.listeners=[]
        self.roles={};self.recovered_pages=set();self.verification_scope=None;self.new_verification_request=False
        self.access_policy=None;self.wait_progress=lambda message:None;self.verification_noted=False;self.failed_control=None
        self.checkpoint=config.HOME/'private'/'dom-assistant'/('task-'+task_id+'.json')
    def call(self,operation,arguments=None,timeout=30):
        value=self.transport.command(operation,{'task':self.task,**(arguments or {})},timeout=timeout)
        valid_id=lambda identity:isinstance(identity,int) and not isinstance(identity,bool) and identity>0
        if operation=='new_page' and (not isinstance(value,dict) or not valid_id(value.get('id'))):
            raise NeedAction('needs_browser_connection','组卷助手返回的任务页信息不完整，请重新加载扩展并连接后继续；已保存进度')
        if operation=='owned' and (not isinstance(value,list) or any(not isinstance(tab,dict) or not valid_id(tab.get('id')) for tab in value)):
            raise NeedAction('needs_browser_connection','组卷助手返回的标签页信息不完整，请重新加载扩展并连接后继续；已保存进度')
        return value
    def register(self,identity):
        for page in self.owned:
            if page.identity==identity:return page
        page=DOMPage(self,identity);self.owned.append(page)
        for listener in self.listeners:listener(page)
        return page
    def image_bytes(self,url):
        from urllib.parse import urlsplit
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.hostname!='imzujuan.xkw.com' or not parsed.path.startswith('/getAnswerAndParse/'):
            raise ValueError('助手仅在浏览器中读取当前题目的官方答案图片')
        try:
            for page in self.pages:
                sources=page.dom('image_sources')
                if not isinstance(sources,list) or url not in sources:continue
                value=self.call('image_read',{'tab':page.identity,'url':url},timeout=30)
                if not isinstance(value,dict) or not isinstance(value.get('data'),str) or len(value['data'])>16*1024*1024:
                    raise NeedAction('needs_network','组卷助手未返回完整的官方答案原图，已保留页面')
                try:data=base64.b64decode(value['data'],validate=True)
                except (ValueError,TypeError):raise NeedAction('needs_network','官方答案原图传输不完整，已保留页面') from None
                if not data or len(data)>12*1024*1024 or value.get('bytes')!=len(data):
                    raise NeedAction('needs_network','官方答案原图长度校验未通过，已保留页面')
                return data
            raise NeedAction('needs_network','当前任务页面尚未提供这道题的答案原图，已保留页面；不会把获取失败当成题目不适配')
        except (NeedAction,TimeoutError):
            self.preserve_pages(self.active_page)
            raise
    def record_navigation(self,page,before,target,reused,recovered):
        from urllib.parse import urlsplit
        from .course_bank import safe_login_target
        import re
        role=next((role for role,value in self.roles.items() if value is page),None)
        level=re.search(r'/d([123])',urlsplit(target).path)
        self.verification_scope='原题详情页' if role and role.startswith('question-detail') else ({'1':'容易','2':'适中','3':'困难'}[level.group(1)]+'难度筛选页') if level else '检索入口'
        self.new_verification_request=not reused
        def safe_path(url):
            parsed=urlsplit(url)
            value='https://zujuan.xkw.com'+parsed.path
            return parsed.path if parsed.hostname=='zujuan.xkw.com' and safe_login_target(value) else None
        path=self.checkpoint.with_name('navigation-'+self.task+'.json')
        try:
            try:history=json.loads(path.read_text('utf-8'))
            except (OSError,ValueError):history=[]
            if not isinstance(history,list):history=[]
            history.append({'action':'reuse' if reused else 'navigate','role':next((role for role,value in self.roles.items() if value is page),None),
                'before_path':safe_path(before),'target':safe_login_target(target),'recovered':recovered,
                'same_path':urlsplit(before).path.rstrip('/')==urlsplit(target).path.rstrip('/'),
                'same_query':urlsplit(before).query==urlsplit(target).query})
            atomic_json(path,history[-30:])
        except OSError:pass
    def new_page(self,role=None):
        page=self.roles.get(role) if role else self.restored
        if not page and role and role.startswith('question-detail-') and 'question-detail' in self.roles:
            from urllib.parse import urlsplit
            import re
            previous=self.roles['question-detail']
            if re.fullmatch(r'/\d+q'+re.escape(role.removeprefix('question-detail-'))+r'\.html',urlsplit(previous.url).path):
                page=self.roles.pop('question-detail')
        if page and page.closed:page=None
        if not page and role and self.restored and not self.roles:page=self.restored
        if page is self.restored:self.restored=None
        self.active_page=page or self.register(self.call('new_page')['id'])
        if role:self.roles[role]=self.active_page
        return self.active_page
    @property
    def pages(self):return [page for page in self.owned if not page.closed]
    def on(self,event,listener):
        if event=='page':self.listeners.append(listener)
    def release_page(self,page):
        if page not in self.preserved:
            try:page.close()
            except (NeedAction,TimeoutError):pass
            self.recovered_pages.discard(page)
            self.roles={role:value for role,value in self.roles.items() if value is not page}
            if self.active_page is page:self.active_page=next((p for p in self.pages if p is not page),None)
    def preserve_pages(self,page):
        if page not in self.pages:page=next(iter(self.pages),None)
        if page:
            # The list page is needed to continue a challenged detail read.
            # Keep every task-owned page; unrelated Chrome tabs are untouched.
            for owned in self.pages:
                if owned not in self.preserved:self.preserved.append(owned)
            atomic_json(self.checkpoint,{'tab':page.identity,'transport_version':2,'scope':self.verification_scope,
                'roles':{role:value.identity for role,value in self.roles.items() if not value.closed}})
        return page
    def handoff(self,page,message=None):
        page=self.preserve_pages(page)
        if page and self.access_policy and not self.verification_noted:
            self.access_policy.challenge(self.task,page.identity);self.verification_noted=True
        if page:
            try:page.bring_to_front()
            except (NeedAction,TimeoutError):pass
        prefix=('官网在'+('新的' if self.new_verification_request else '当前')+self.verification_scope+'要求手动验证。') if self.verification_scope else ''
        raise NeedAction('needs_manual_verification',message or prefix+'验证页会保留，请在普通Chrome的任务页手动完成。程序会检测页面恢复并自动继续，无需返回点击按钮。组卷助手无需断开或重连，已有课程、候选题和核验进度已保留。')
    def restore_pending(self):
        try:record=json.loads(self.checkpoint.read_text('utf-8'))
        except (OSError,ValueError):return
        if not isinstance(record,dict) or not isinstance(record.get('tab'),int):
            self.checkpoint.unlink(missing_ok=True);return
        if record.get('scope') in ('原题详情页','容易难度筛选页','适中难度筛选页','困难难度筛选页','检索入口'):self.verification_scope=record['scope']
        tabs=self.call('owned')
        tab=next((tab for tab in tabs if tab['id']==record.get('tab')),None)
        # Version 1 could checkpoint an unreadable blank page. Leave that old
        # tab untouched and create a new, explicitly tracked task tab instead.
        if tab and (tab.get('url') or record.get('transport_version')==2):
            page=self.register(record['tab']);self.active_page=page
            available={item['id']:item for item in tabs}
            roles=record.get('roles',{})
            if isinstance(roles,dict):
                for role,identity in roles.items():
                    import re
                    if (role in ('question-list','question-detail','official-paper','question-detail-slot-0','question-detail-slot-1') or re.fullmatch(r'question-detail-\d{1,20}',role)) and isinstance(identity,int) and not isinstance(identity,bool) and identity in available:
                        restored=self.register(identity);self.roles[role]=restored
                        if available[identity].get('url')!='about:blank':self.recovered_pages.add(restored)
            if not self.roles and tab.get('url') and tab['url']!='about:blank':
                from urllib.parse import urlsplit
                role='question-detail' if urlsplit(tab['url']).path.endswith('.html') else 'question-list'
                self.roles[role]=page
            from .course_bank import check_browser_access
            if tab.get('url')!='about:blank':check_browser_access(self,page)
            if self.access_policy and tab.get('url')!='about:blank' and page.locator('.subject-menu__title,.tk-quest-item,.answer-box,#pui_maintitle').count():
                import hashlib
                revision=hashlib.sha256(json.dumps(record,sort_keys=True).encode('utf-8')).hexdigest()[:20]
                self.access_policy.verified(self.task,revision)
            self.restored=page;self.recovered_page=page if tab.get('url')!='about:blank' else None
            if self.recovered_page:self.recovered_pages.add(page)
        self.checkpoint.unlink(missing_ok=True)
    def close(self):
        for page in self.pages:self.release_page(page)
        try:self.request.raw.dispose()
        except Exception:pass


class DOMPage:
    def __init__(self,context,identity,frame=None):self.context=context;self.identity=identity;self.frame_url=frame;self.closed=False
    @property
    def url(self):
        if self.frame_url:return self.frame_url
        info=self.context.call('tab_info',{'tab':self.identity})
        url=info.get('url') if isinstance(info,dict) else None
        if isinstance(url,str) and url:return url
        self.context.handoff(self,'Chrome暂未提供任务页地址，可能正处于登录或验证跳转。已保留该页与任务进度，请完成官网操作、回到题库页面后继续。若官网已正常显示，请检查组卷助手是否获准访问该站点。')
    def on(self,event,listener):pass  # This transport does not claim to observe network responses.
    def dom(self,operation,data=None):
        return self.context.call('dom',{'tab':self.identity,'operation':operation,'data':{'frame':self.frame_url,**(data or {})}})
    def locator(self,selector):return DOMLocator(self,[{'kind':'css','value':selector}])
    def get_by_text(self,text,exact=False):return DOMLocator(self,[{'kind':'text','value':text,'exact':exact}])
    def get_by_role(self,role,name=None,exact=False):return DOMLocator(self,[{'kind':'role','role':role,'name':name,'exact':exact}])
    def goto(self,url,wait_until=None,timeout=45000):
        if url=='about:blank' or not allowed_navigation(url):raise ValueError('题库入口无效')
        if self.context.access_policy:
            self.context.access_policy.before_navigation(lambda seconds:self.context.wait_progress('正在降低官网访问频率，'+str(max(1,int(seconds)))+'秒后继续；可停止并保留进度'))
        self.context.active_page=self
        return self.context.call('navigate',{'tab':self.identity,'url':url},timeout=timeout/1000)
    def content(self):return self.dom('content')
    def wait_for_timeout(self,milliseconds):time.sleep(milliseconds/1000)
    def bring_to_front(self):return self.context.call('focus',{'tab':self.identity})
    def close(self):
        if not self.closed:self.context.call('close',{'tab':self.identity});self.closed=True
    def is_closed(self):return self.closed
    def wait_for_load_state(self,state='load',timeout=45000):return self.context.call('load',{'tab':self.identity},timeout=timeout/1000)
    def wait_for_function(self,source,arg=None,timeout=15000):
        if 'GetQuesIDList' in source:name='paper_ready'
        elif '#showAllInfo' in source:name='answers_shown'
        elif '.subject-menu__title' in source:name='subject'
        elif 'addToExam' in source:name='basket_ready'
        elif 'removeFromBag' in source:name='basket_added'
        elif 'aweBasketSelection' in source:name='basket_selection'
        else:raise ValueError('组卷助手不支持此页面条件')
        end=time.monotonic()+timeout/1000
        while time.monotonic()<end:
            if self.dom('main',{'name':name,'argument':arg}):return
            time.sleep(.25)
        raise TimeoutError('官网页面条件等待超时')
    def evaluate(self,source,arg=None):
        if source.strip()!='() => window.ZujuanCom.Paper.GetQuesIDList()':raise ValueError('组卷助手不执行任意网页脚本')
        return self.dom('main',{'name':'paper_ids'})
    @property
    def frames(self):return [DOMPage(self.context,self.identity,url) for url in self.dom('frames')]
    def expect_popup(self,timeout=20000):return DOMEvent(self,'popup',timeout)
    def expect_download(self,timeout=90000):return DOMEvent(self,'download',timeout)


class DOMLocator:
    def __init__(self,page,steps):self.page=page;self.steps=steps
    def locator(self,selector):return DOMLocator(self.page,self.steps+[{'kind':'css','value':selector}])
    def nth(self,index):return DOMLocator(self.page,self.steps+[{'kind':'nth','value':index}])
    @property
    def first(self):return self.nth(0)
    def filter(self,has=None,has_text=None):return DOMLocator(self.page,self.steps+[{'kind':'filter','has':has.steps if has else None,'text':has_text}])
    def get_by_text(self,text,exact=False):return DOMLocator(self.page,self.steps+[{'kind':'text','value':text,'exact':exact}])
    def get_by_role(self,role,name=None,exact=False):return DOMLocator(self.page,self.steps+[{'kind':'role','role':role,'name':name,'exact':exact}])
    def invoke(self,operation,**data):
        # A DOM-only transport must provide the same essential action waiting
        # as Playwright: an iframe body can exist before its inputs are ready.
        waiting=operation in ('click','fill','press','text','html','attr','checked','value')
        end=time.monotonic()+15
        while True:
            result=self.page.dom(operation,{'steps':self.steps,**data})
            if not (isinstance(result,dict) and result.get('missing')):return result
            if not waiting or time.monotonic()>=end:
                from urllib.parse import urlsplit
                self.page.context.failed_control={'operation':operation,'steps':self.steps,
                    'frame_path':urlsplit(self.page.frame_url).path if self.page.frame_url else None}
                raise TimeoutError('官网元素尚未加载')
            self.page.context.wait_progress('正在等待官网控件加载；可停止并保留进度')
            time.sleep(.25)
    def count(self):return self.invoke('count')
    def is_visible(self):return self.invoke('visible')
    def is_checked(self):return self.invoke('checked')
    def inner_text(self):return self.invoke('text')
    def inner_html(self):return self.invoke('html')
    def input_value(self):return self.invoke('value')
    def all_inner_texts(self):return self.invoke('texts')
    def get_attribute(self,name):return self.invoke('attr',attribute=name)
    def click(self,position=None):return self.invoke('click')
    def fill(self,value):return self.invoke('fill',value=value)
    def press(self,key):return self.invoke('press',key=key)
    def evaluate_all(self,source):
        if source!='(es)=>es.map(e=>e.value)':raise ValueError('组卷助手不执行任意网页脚本')
        return self.invoke('values')
    def wait_for(self,state='visible',timeout=15000):
        end=time.monotonic()+timeout/1000
        while time.monotonic()<end:
            if self.invoke('attached' if state=='attached' else 'visible'):return
            time.sleep(.25)
        raise TimeoutError('官网元素等待超时')


class DOMEvent:
    def __init__(self,page,kind,timeout):self.page=page;self.kind=kind;self.timeout=timeout/1000;self.value=None
    def __enter__(self):
        self.started=time.time();self.page.context.call(self.kind+'_arm',{'tab':self.page.identity},timeout=self.timeout);return self
    def __exit__(self,kind,error,trace):
        if kind:return False
        value=self.page.context.call(self.kind+'_wait',{'tab':self.page.identity},timeout=self.timeout)
        self.value=self.page.context.register(value['id']) if self.kind=='popup' else DOMDownload(value,self.started)


class DOMDownload:
    def __init__(self,value,started):self.value=value;self.started=started;self.suggested_filename=value['name']
    def failure(self):return None
    def save_as(self,target):
        path=Path(self.value['path'])
        if not path.is_absolute() or path.suffix.lower()!='.docx' or path.name!=self.suggested_filename or not path.is_file() or path.stat().st_mtime<self.started-5:
            raise ValueError('官网下载文件尚未保存或与本次下载不符')
        if path.stat().st_size>100*1024*1024:raise ValueError('官网下载文件过大')
        shutil.copyfile(path,target)


@contextmanager
def browser(engine,task_id='manual'):
    context=DOMContext(engine.request.new_context(),task_id)
    from .course_access import SiteAccess
    context.access_policy=SiteAccess()
    try:context.restore_pending();yield context
    finally:context.close()
