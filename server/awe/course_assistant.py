"""本机组卷助手的受限命令队列；不使用CDP，不读取或转移浏览器Cookie。"""
from __future__ import annotations
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from . import config
from .course_core import NeedAction,atomic_json

EXTENSION_ROOT=Path(__file__).with_name('assistant_extension')
_lock=threading.RLock()
_broker=None


def extension_id():
    manifest=json.loads((EXTENSION_ROOT/'manifest.json').read_text('utf-8'))
    digest=hashlib.sha256(base64.b64decode(manifest['key'])).hexdigest()[:32]
    return ''.join(chr(ord('a')+int(x,16)) for x in digest)


class Broker:
    def __init__(self,state_path=None):
        self.condition=threading.Condition();self.pending=[];self.replies={}
        self.last_seen=0;self.client=None;self.enabled=False;self.token=secrets.token_urlsafe(32)
        self.protocol=None;self.client_version=None;self.outdated=False
        self.busy_until=0
        self.generation=uuid.uuid4().hex
        self.state_path=Path(state_path) if state_path else None
        if self.state_path:
            try:
                saved=json.loads(self.state_path.read_text('utf-8'))
                if isinstance(saved,dict) and isinstance(saved.get('token'),str) and len(saved['token'])>=32:
                    self.token=saved['token'];self.generation=str(saved.get('generation') or self.generation);self.enabled=saved.get('paired') is True
            except (OSError,ValueError):pass
    def save_pairing(self):
        if self.state_path:atomic_json(self.state_path,{'token':self.token,'generation':self.generation,'paired':self.enabled})
    def pair(self):
        with self.condition:
            self.enabled=True
            self.save_pairing()
            return {'token':self.token,'generation':self.generation,'extension_id':extension_id()}
    def authenticates(self,token):
        return isinstance(token,str) and hmac.compare_digest(token,self.token)
    def live(self):
        return self.enabled and (time.monotonic()-self.last_seen<35 or time.time()<self.busy_until)
    def disconnect(self):
        with self.condition:
            self.enabled=False;self.last_seen=0;self.save_pairing();self.condition.notify_all()
    def poll(self,body,wait=15):
        with self.condition:
            if not self.enabled:return {'disconnect':True}
            if body.get('protocol')!=4:
                self.outdated=True
                self.condition.wait(min(wait,2))
                return {'update_required':True}
            self.protocol=4;self.client_version=str(body.get('version',''))[:32];self.outdated=False
            client=body.get('client')
            if not isinstance(client,str) or not 1<=len(client)<=80:raise ValueError('助手实例无效')
            if self.client and client!=self.client and time.monotonic()-self.last_seen<35:raise ValueError('已有另一个助手连接')
            self.client=client;self.last_seen=time.monotonic()
            receipt=body.get('receipt')
            if isinstance(receipt,dict):
                key=receipt.get('id')
                if self.pending and key==self.pending[0]['id']:
                    self.replies[key]=receipt;self.pending.pop(0);self.condition.notify_all()
            end=time.monotonic()+wait
            while self.enabled and not self.pending and time.monotonic()<end:
                self.condition.wait(max(.01,end-time.monotonic()))
            self.last_seen=time.monotonic()
            if not self.enabled:return {'disconnect':True}
            command=dict(self.pending[0]) if self.pending else None
            self.busy_until=command['expires']+5 if command else 0
            return {'command':command}
    def command(self,operation,arguments=None,timeout=30):
        identity=uuid.uuid4().hex
        message={'id':identity,'operation':operation,'arguments':arguments or {},'expires':time.time()+timeout}
        with self.condition:
            if not self.live():
                raise NeedAction('needs_browser_connection','组卷助手未连接，请在普通Chrome的本地组卷页面点击“连接组卷助手”，已有任务进度已保留')
            self.pending.append(message);self.condition.notify_all();end=time.monotonic()+timeout
            try:
                while identity not in self.replies:
                    if not self.enabled:raise NeedAction('needs_browser_connection','组卷助手已断开，任务进度已保留；请重新连接后继续')
                    remaining=end-time.monotonic()
                    if remaining<=0:raise TimeoutError('组卷助手等待官网页面超时')
                    self.condition.wait(min(remaining,2))
                reply=self.replies.pop(identity)
            finally:
                self.pending[:]=[item for item in self.pending if item['id']!=identity]
            error=reply.get('error')
            if error:
                kind=reply.get('kind')
                if kind=='verification':raise NeedAction('needs_manual_verification','官网需要手动验证。请在保留的任务页完成验证，再点击“验证完成，继续任务”；组卷助手无需断开。')
                if kind=='disconnected':raise NeedAction('needs_browser_connection','任务标签页已关闭或助手未连接，请重新连接后继续；已有进度已保留')
                if kind=='timeout':raise TimeoutError('官网页面等待超时')
                if kind=='image':raise NeedAction('needs_network','Chrome尚未取得完整的官方答案原图，已保留任务页面；获取失败不会计为题目不适配')
                raise NeedAction('needs_network','组卷助手未能完成当前官网操作，请检查任务页后继续；已保留进度')
            return reply.get('value')


def broker():
    global _broker
    with _lock:
        if _broker is None:_broker=Broker(config.HOME/'private'/'dom-assistant'/'connection.json')
        return _broker


def status():
    value=broker();ready=value.live() and value.protocol==4 and not value.outdated
    message='组卷助手已连接，不使用浏览器调试器。官网验证请在任务页手动完成，之后可直接继续任务。' if ready else '组卷助手尚未连接。已安装时请点击“连接组卷助手”；若刚更新扩展，请先在Chrome扩展管理页重新加载。'
    if value.outdated:message='组卷助手已更新，请在Chrome扩展管理页点击该扩展的重新加载按钮，再返回本页连接；原任务进度已保留。'
    return {'mode':'assistant','status':'ready' if ready else 'closed','connection_state':'ready' if ready else 'closed',
        'extension_id':extension_id(),'extension_version':value.client_version,'message':message}


def connect():return {'ok':True,**status()}


def probe():
    """用任务自建空白页核验真实扩展响应，不访问题库或用户已有标签。"""
    value=broker();end=time.monotonic()+3
    while time.monotonic()<end and not (value.enabled and value.protocol==4 and time.monotonic()-value.last_seen<35):time.sleep(.1)
    if not (value.enabled and value.protocol==4 and time.monotonic()-value.last_seen<35):
        raise NeedAction('needs_browser_connection','请重新加载新版组卷助手，再回本页连接；原任务进度已保留')
    tab=None;task='assistant-connection-check'
    try:
        created=value.command('new_page',{'task':task},timeout=10)
        identity=created.get('id') if isinstance(created,dict) else None
        if not isinstance(identity,int) or isinstance(identity,bool):
            raise NeedAction('needs_browser_connection','助手返回的标签页信息不完整，请重新加载扩展并连接')
        tab=identity
        info=value.command('tab_info',{'task':task,'tab':tab},timeout=10)
        if not isinstance(info,dict) or info.get('url')!='about:blank':
            raise NeedAction('needs_browser_connection','助手尚不能正确识别自建标签页，请重新加载新版扩展并连接；已保留任务进度')
        return {'ok':True,'extension_version':value.client_version,'blank_page_supported':True}
    finally:
        if tab is not None:
            try:value.command('close',{'task':task,'tab':tab},timeout=10)
            except (NeedAction,TimeoutError):pass


def verification_state(identity):
    """只读检查任务保留页，不刷新、导航或操作验证码，不返回URL或正文。"""
    import re
    from urllib.parse import urlsplit,parse_qsl
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',identity):raise ValueError('任务标识无效')
    path=config.HOME/'private'/'dom-assistant'/('task-'+identity+'.json')
    try:record=json.loads(path.read_text('utf-8'))
    except (OSError,ValueError):return {'ok':True,'checkpoint':False}
    if not isinstance(record,dict):return {'ok':True,'checkpoint':False}
    value=broker();tabs=value.command('owned',{'task':identity},timeout=10)
    tab=next((tab for tab in tabs if tab.get('id')==record.get('tab')),None)
    if not tab:return {'ok':True,'checkpoint':True,'page_open':False}
    url=tab.get('url') or '';pathname=urlsplit(url).path
    result={'ok':True,'checkpoint':True,'page_open':True,'page_kind':'detail' if pathname.endswith('.html') else 'subject_home' if re.fullmatch(r'/(?:gz|cz)[a-z]{2}/',pathname) else 'other'}
    from .course_chrome import allowed_navigation
    result['bank_page']=bool(allowed_navigation(url) and urlsplit(url).hostname=='zujuan.xkw.com' and '/login' not in pathname)
    result['revision']=hashlib.sha256(json.dumps(record,sort_keys=True).encode('utf-8')).hexdigest()[:20]
    from .course_bank import safe_login_target
    result['readonly_path']=pathname if safe_login_target('https://zujuan.xkw.com'+pathname) else None
    result['query_fields']=sorted({name for name,_ in parse_qsl(urlsplit(url).query)})
    try:
        def read(operation,selector):return value.command('dom',{'task':identity,'tab':tab['id'],'operation':operation,'data':{'steps':[{'kind':'css','value':selector}]}},timeout=10)
        text=read('text','body')
        from .course_bank import login_refusal,sms_verification_required,SMS_CODE_SELECTOR
        result['sms_verification_required']=sms_verification_required(text,read('count',SMS_CODE_SELECTOR)) if isinstance(text,str) and re.search(r'(?:手机|短信)验证码',text) else False
        result['login_required']=(login_refusal(text) if isinstance(text,str) else False) or result['sms_verification_required'] or not result['bank_page']
        words=['请完成安全验证','拖动滑块','访问过于频繁','请进行验证','请完成验证','人机验证','安全校验未完成','点击完成验证']
        result['verification_signals']=[word for word in words if isinstance(text,str) and word in text]
        result['visible_verification']=read('count','iframe[title*="验证"]:visible,iframe[src*="/captcha"]:visible,iframe[src*="geetest"]:visible,.geetest_panel:visible,.geetest_wind:visible,.yidun_panel:visible,.yidun_popup:visible')
        result['normal_content']=read('count','.subject-menu__title,.tk-quest-item,.answer-box,#pui_maintitle')
        result['readable']=True
    except (NeedAction,TimeoutError):result['readable']=False
    return result


def disconnect():
    broker().disconnect()
    return {'ok':True,'mode':'assistant','status':'closed','message':'已断开组卷助手，Chrome及任务页面会保留'}


def export_state(identity):
    """检查本任务保留的官网编辑页结构，不返回账号内容或表单值。"""
    import re
    from urllib.parse import urlsplit,urljoin,parse_qsl
    from bs4 import BeautifulSoup
    if not re.fullmatch(r'[0-9a-f]{12}',identity):raise ValueError('任务标识无效')
    value=broker();tabs=value.command('owned',{'task':identity},timeout=10);result=[]
    for tab in tabs:
        parsed=urlsplit(tab.get('url') or '')
        if parsed.hostname!='zujuan.xkw.com':continue
        raw=value.command('dom',{'task':identity,'tab':tab['id'],'operation':'html','data':{'steps':[{'kind':'css','value':'body'}]}},timeout=10)
        if not isinstance(raw,str):continue
        soup=BeautifulSoup(raw,'html.parser')
        controls=[{'tag':node.name,**{key:node.get(key) for key in ('id','name','type','contenteditable','placeholder') if node.get(key)}} for node in soup.select('input,textarea,[contenteditable]')]
        counts={selector:len(soup.select(selector)) for selector in ('#pui_maintitle','[data-action="downloadPaper"]','.goto-paper','.mini-ques-checkbox','[title="试题篮"]')}
        frames=[]
        for frame in soup.select('iframe[src]'):
            from urllib.parse import urljoin
            source=urljoin(tab.get('url') or '',frame.get('src',''))
            if urlsplit(source).hostname!='zujuan.xkw.com':continue
            frame_raw=value.command('dom',{'task':identity,'tab':tab['id'],'operation':'html','data':{'frame':source,'steps':[{'kind':'css','value':'body'}]}},timeout=10)
            frame_soup=BeautifulSoup(frame_raw,'html.parser') if isinstance(frame_raw,str) else None
            selectors=[]
            if frame_soup:
                for node in frame_soup.select('select[name="papersize"],select[name="docversion"]'):
                    parent=node.find_parent(class_='tk-selector')
                    selectors.append({'name':node.get('name'),'markup':str(parent or node)[:4500]})
            download_button=frame_soup.select_one('#btnDownloadPaper') if frame_soup else None
            choices=[]
            if frame_soup:
                for key in ('normal','student','isNo','notShowOrigin','isShowOrigin-quesanwser','tag3'):
                    node=frame_soup.select_one('#'+key)
                    if node:choices.append({'id':key,'checked_attribute':node.has_attr('checked'),'parent_class':node.parent.get('class',[])})
            frames.append({'path':urlsplit(source).path,'selectors':selectors,
                'choices':choices,
                'download_button':{'text':download_button.get_text(' ',strip=True)[:120],'disabled':download_button.has_attr('disabled'),'class':download_button.get('class',[])} if download_button else None,
                'controls':([{'tag':node.name,**{key:node.get(key) for key in ('id','name','type','placeholder') if node.get(key)}} for node in frame_soup.select('input,select,button')][:35]) if frame_soup else []})
        labels=[node.get_text(' ',strip=True)[:80] for node in soup.select('label,[role="dialog"] h2,[role="dialog"] h3,.el-dialog__title,.el-form-item__label')]
        question_structure=[]
        from .course_bank import rewrite_media
        for block in soup.select('.tk-quest-item[questionid]')[:5]:
            record={'id':block.get('questionid')}
            for key,selector in (('body','.exam-item__cnt'),('answer','.answer')):
                node=block.select_one(selector)
                try:record[key]={'sanitized_chars':len(rewrite_media(str(node or ''),lambda url:'media/diagnostic.png'))}
                except ValueError as error:record[key]={'error':str(error)}
            question_structure.append(record)
        search_notices=[]
        for fragment in soup.find_all(string=lambda value:value and re.search('抱歉|搜到|相关试题|相关题目|结果为空',value)):
            notice=fragment.strip()
            if not notice or len(notice)>120 or 'http' in notice:continue
            node=fragment.parent
            search_notices.append({'text':notice,'tag':node.name,'class':node.get('class',[])})
        pagination=[]
        for node in soup.select('a[href]'):
            label=node.get_text(strip=True)
            if label not in ('下一页','下页','上一页','上页','>','›','»') and not label.isdigit():continue
            target=urlsplit(urljoin(tab.get('url') or '',node.get('href','')))
            pagination.append({'text':label,'class':node.get('class',[]),'host':target.hostname,
                'path':target.path[:100] if target.scheme in ('https','http') else '[页面动作]',
                'query_fields':sorted({key for key,_ in parse_qsl(target.query)})})
        result.append({'path':parsed.path,'controls':controls[:35],'counts':counts,'frames':frames,'labels':labels[:45],
            'question_structure':question_structure,
            'search_notices':search_notices[:15],'pagination':pagination[:25],
            'page_messages':[word for word in ('暂无相关试题','没有相关题目','没有相关试题','未找到相关题目','页面不存在','404','服务器错误','系统繁忙','访问异常','请求失败') if word in soup.get_text(' ',strip=True)],
            'verification':any(word in soup.get_text(' ',strip=True) for word in ('请进行验证','请完成安全验证'))})
    return {'ok':True,'pages':result}


def handle_transport(handler):
    """扩展传输使用独立口令；不给普通网页放开本机同源接口。"""
    from urllib.parse import urlsplit
    value=broker();origin=handler.headers.get('Origin')
    host=urlsplit('http://'+handler.headers.get('Host','')).hostname
    auth=handler.headers.get('Authorization','')
    if host!='127.0.0.1' or origin not in (None,'chrome-extension://'+extension_id()) or not auth.startswith('Bearer ') or not value.authenticates(auth[7:]):
        return handler._json({'ok':False,'error':'助手连接未授权'},403)
    try:
        if handler.headers.get('Transfer-Encoding') or len(handler.headers.get_all('Content-Length',[]))!=1:raise ValueError()
        length=int(handler.headers['Content-Length'])
        if not 0<length<=24*1024*1024:raise ValueError()
        if handler.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError()
        handler.connection.settimeout(30)
        raw=handler.rfile.read(length);handler._input_consumed=True
        body=json.loads(raw)
        if not isinstance(body,dict):raise ValueError()
        handler._json(value.poll(body))
    except (ValueError,OSError):handler._json({'ok':False,'error':'助手传输无效'},400)
