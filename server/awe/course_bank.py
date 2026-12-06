"""专用浏览器读取题库原题及官方答案，登录凭据不进入导出目录。"""
from __future__ import annotations
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote,urljoin,urlsplit,parse_qsl
from . import config
from .course_core import NeedAction,atomic_json,process_alive,acquire_lease

ORIGIN='https://zujuan.xkw.com'
BANKS={'gzyw':'10','gzsx':'11','gzyy':'12','gzwl':'13','gzhx':'14','gzsw':'15','gzzz':'16','gzls':'17','gzdl':'18',
       'czyw':'1','czsx':'2','czyy':'3','czwl':'4','czhx':'5','czsw':'6','czzz':'7','czls':'8','czdl':'9'}
ANSWER_READER_VERSION=3
SMS_CODE_SELECTOR='input[placeholder*="验证码"]:visible,input[autocomplete="one-time-code"]:visible'


def sms_verification_required(text,count):
    return isinstance(text,str) and bool(re.search(r'(?:手机|短信)验证码',text)) and isinstance(count,int) and count>0

def rewrite_media(fragment,download):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(fragment,'html.parser')
    for bad in soup.select('script,style,iframe,input,button'):bad.decompose()
    for node in list(soup.find_all(True)):
        if node.parent is None:continue
        style=str(node.get('style','')).lower().replace(' ','')
        if node.has_attr('hidden') or 'display:none' in style or 'visibility:hidden' in style:node.decompose()
    for image in soup.find_all('img'):
        source=image.get('data-src') or image.get('data-original') or image.get('src','')
        if not source:raise ValueError('原题存在未加载图片')
        latex=image.get('latex') or image.get('data-latex')
        image.attrs={'src':download(urljoin(ORIGIN,source))}
        if isinstance(latex,str) and 0<len(latex)<=2000 and not any(part in latex for part in ('http','getAnswerAndParse','enVqdWFu=')):
            image['data-latex']=latex
    for node in soup.find_all(True):
        styles={}
        for pair in str(node.get('style','')).split(';'):
            if ':' not in pair:continue
            key,value=pair.split(':',1);key=key.strip().lower();value=value.strip().lower()
            if key=='text-decoration' and 'overline' in value:
                raise ValueError('原题包含当前无法保真的上划线标记，已排除此题')
            if key in ('font-style','font-weight','text-decoration','vertical-align') and re.fullmatch(r'[a-z0-9 -]+',value):styles[key]=value
        for key in list(node.attrs):
            if key.lower() not in ('src','rowspan','colspan','data-latex'):del node[key]
        if styles:node['style']=';'.join(k+':'+v for k,v in styles.items())
    return str(soup)

def login_path():return config.HOME/'browser'/'zujuan'


def safe_login_target(value):
    """只保留官网只读检索/原题入口，不保存验证令牌或身份签名。"""
    if not isinstance(value,str) or len(value)>2000:return None
    try:
        parsed=urlsplit(value)
        if parsed.scheme!='https' or parsed.hostname!='zujuan.xkw.com' or parsed.port not in (None,443) or parsed.username or parsed.fragment:return None
        if re.fullmatch(r'/quessearch/d[123](?:p\d+)?/',parsed.path):
            pairs=parse_qsl(parsed.query,keep_blank_values=True)
            return value if len(pairs)==1 and pairs[0][0]=='keyword' and 0<len(pairs[0][1])<=200 else None
        if parsed.query:return None
        from .course_search import catalog_identity
        if catalog_identity(value) or re.fullmatch(r'/\d+q\d+\.html',parsed.path) or re.fullmatch(r'/(?:gz|cz)(?:yw|sx|yy|wl|hx|sw|zz|ls|dl)/',parsed.path) or parsed.path=='/wode/':return value
    except ValueError:pass
    return None


def login_target():
    path=config.HOME/'private'/'bank-login-target.json'
    try:value=json.loads(path.read_text('utf-8'))
    except (OSError,ValueError):return ORIGIN+'/wode/'
    return safe_login_target(value.get('url') if isinstance(value,dict) else None) or ORIGIN+'/wode/'


def same_readonly_target(current,target):
    """识别官网规范化后的同一只读入口，避免丢弃已验证的页面。"""
    if not safe_login_target(target) or not isinstance(current,str):return False
    try:
        actual=urlsplit(current);wanted=urlsplit(target)
        if actual.scheme!='https' or actual.hostname!='zujuan.xkw.com' or actual.username or actual.port not in (None,443):return False
        if actual.path.rstrip('/')!=wanted.path.rstrip('/'):return False
        # Verification callbacks can add temporary parameters. Never navigate
        # just to strip them; the normal page/captcha checks still run below.
        actual_keywords=[value for key,value in parse_qsl(actual.query) if key=='keyword']
        wanted_keywords=[value for key,value in parse_qsl(wanted.query) if key=='keyword']
        return actual_keywords==wanted_keywords
    except ValueError:return False

@contextmanager
def bank_browser(headless=False,task_id='manual'):
    try:from playwright.sync_api import sync_playwright
    except ImportError:raise NeedAction('needs_dependencies','请安装 awe[course] 及Chrome或Edge浏览器') from None
    root=login_path();root.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as engine:
        from .course_chrome import preference,browser as chrome_browser
        if preference()=='assistant':
            from .course_dom import browser as assistant_browser
            with assistant_browser(engine,task_id=task_id) as context:yield context
            return
        if preference()=='extension':
            with chrome_browser(engine,task_id=task_id) as context:yield context
            return
        context=None
        for channel in ['chrome','msedge',None]:
            try:
                context=engine.chromium.launch_persistent_context(str(root),channel=channel,headless=headless,
                    viewport={'width':1440,'height':1000},accept_downloads=True)
                break
            except Exception:continue
        if context is None:raise NeedAction('browser_busy','专用浏览器无法启动；请关闭尚未结束的登录窗口，或安装Chrome/Edge后继续')
        try:yield context
        finally:context.close()


def open_login():
    from .course_chrome import preference,connect
    if preference() in ('extension','assistant'):return connect()
    lock=config.HOME/'private'/'bank-login.pid'
    if lock.exists():
        try:
            pid=int(lock.read_text())
            if process_alive(pid):return {'ok':True,'message':'登录窗口已打开，请完成登录后关闭窗口，再继续作业'}
        except (OSError,ValueError):pass
    lock.parent.mkdir(parents=True,exist_ok=True)
    (config.HOME/'private'/'bank-login-close').unlink(missing_ok=True)
    env=dict(os.environ);env['AWE_HOME']=str(config.HOME);env['PYTHONUTF8']='1'
    atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'opening','message':'正在打开专用浏览器，请稍候'})
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    process=subprocess.Popen([sys.executable,'-m','awe.course_bank','login'],env=env,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
    lock.write_text(str(process.pid),'utf-8')
    return {'ok':True,'message':'正在打开本工具专用的题库登录窗口；登录后关闭窗口，再点击继续'}


def login_status():
    from .course_chrome import preference,status
    if preference() in ('extension','assistant'):return status()
    path=config.HOME/'private'/'bank-login-state.json'
    if not path.exists():return {'status':'closed','message':'尚未打开专用登录窗口'}
    value=json.loads(path.read_text('utf-8'))
    lock=config.HOME/'private'/'bank-login.pid'
    try:alive=process_alive(int(lock.read_text()))
    except (OSError,ValueError):alive=False
    if not alive and value['status'] in ('opening','ready'):
        return {'status':'closed','message':'登录窗口已关闭，可以继续作业验证登录状态'}
    if alive and (config.HOME/'private'/'bank-login-close').exists():
        return {'status':'closing','message':'正在关闭服务器上的登录窗口，关闭后可继续组卷'}
    return value


def close_login():
    from .course_chrome import preference,disconnect
    if preference() in ('extension','assistant'):return disconnect()
    private=config.HOME/'private';lock=private/'bank-login.pid'
    try:alive=process_alive(int(lock.read_text('utf-8')))
    except (OSError,ValueError):alive=False
    if not alive:return {'ok':True,'status':'closed','message':'登录窗口已关闭，可以继续作业'}
    private.mkdir(parents=True,exist_ok=True)
    (private/'bank-login-close').write_text('close','utf-8')
    return {'ok':True,'status':'closing','message':'正在关闭服务器上的登录窗口，登录状态会保留'}

def logged_in(page):
    return 'sso.' not in page.url and '/login' not in page.url

def login_refusal(text):
    """官网明确拒绝查看解析；普通页面上的登录入口不构成失效证据。"""
    return bool(re.search(r'(?:您|你)?(?:尚)?未登录[，,：:]?(?:不能|无法)查看(?:试题)?(?:答案|解析)|请先登录(?:后|再)?查看(?:试题)?(?:答案|解析)|登录后(?:才能|方可|可)查看(?:试题)?(?:答案|解析)',re.sub(r'\s+','',text)))

def check_page(page):
    if not logged_in(page):
        error=NeedAction('needs_login','官网当前会话未登录，请在保留的题库任务页完成登录，保持页面打开后继续原任务；无需重新连接助手')
        error.login_required=True
        raise error
    text=page.locator('body').inner_text()
    if re.search(r'(?:手机|短信)验证码',text) and sms_verification_required(text,page.locator(SMS_CODE_SELECTOR).count()):
        error=NeedAction('needs_login','官网要求手机短信验证，请在保留的Chrome题库任务页完成验证，保持该页打开后继续原任务；课程、题量和检索进度已保留')
        error.login_required=True
        raise error
    # A public detail page can be logged out without redirecting to SSO.
    # Match the explicit official refusal, not a generic login button in its header.
    if login_refusal(text):
        error=NeedAction('needs_login','官网明确提示未登录，当前不能查看试题答案和解析。请在保留的题库任务页登录，保持该页打开后继续原任务；助手连接和账号登录是两种状态')
        error.login_required=True
        raise error
    if any(s in text for s in ['请完成安全验证','拖动滑块','访问过于频繁','请进行验证','请完成验证','人机验证','安全校验未完成','点击完成验证']):
        raise NeedAction('needs_login','题库要求安全验证，请打开专用登录窗口手动完成后继续')
    # 验证弹层可能位于内嵌页面，正文看不到文字；仅检查当前可见的验证控件。
    captcha=page.locator('iframe[title*="验证"]:visible,iframe[src*="/captcha"]:visible,iframe[src*="geetest"]:visible,.geetest_panel:visible,.geetest_wind:visible,.yidun_panel:visible,.yidun_popup:visible')
    count=captcha.count()
    if isinstance(count,int) and count>0:
        raise NeedAction('needs_login','官网显示了安全验证码，请打开本工具专用登录窗口手动完成；已有课程和选题已保留')


def check_browser_access(context,page):
    from .course_chrome import ChromeContext
    from .course_dom import DOMContext
    if isinstance(context,(ChromeContext,DOMContext)):context.active_page=page
    try:check_page(page)
    except NeedAction as error:
        if getattr(error,'login_required',False) and isinstance(context,DOMContext):
            context.preserve_pages(page)
            try:page.bring_to_front()
            except (NeedAction,TimeoutError):pass
            raise
        if error.status=='needs_login' and isinstance(context,(ChromeContext,DOMContext)):context.handoff(page)
        raise


def show_answers(page):
    toggle=page.locator('#showAllInfo')
    if not toggle.count() or toggle.is_checked():return
    control=page.locator('.show-answer__checkbox')
    if control.count() and control.is_visible():control.click()
    else:page.get_by_text('显示答案',exact=True).click()
    try:
        page.wait_for_function('document.querySelector("#showAllInfo")?.checked === true',timeout=8000)
    except Exception:
        check_page(page)
        # 开关失效也可能是页面组件未加载，不能据此推断账户权益。
        raise NeedAction('needs_network','题库答案显示组件未能加载，当前无法判断查看权限；请稍后继续原作业') from None


def check_image_text(text,require_answer=False):
    compact=re.sub(r'\s+','',text)
    if re.search(r'访问(?:过于|太)?频繁|请求(?:过于|太)?频繁|操作(?:过于|太)?频繁|访问次数过多|请求次数过多|请(?:您)?稍后再试|系统繁忙',compact):
        error=NeedAction('needs_network','官网原图返回访问频繁或暂时不可用提示，尚未取得有效原题；已暂停取题并保留进度，不会把这些提示图片算作不适配题目')
        error.source_blocked=True
        raise error
    if any(word in compact for word in ('访问异常','安全校验','触发安全','访问受限','无权查看','暂无权限','请先登录','登录后查看')):
        raise NeedAction('needs_login','官网返回的是安全验证提示图片，尚未取得有效答案；已阻止导出，请在官网完成验证后继续')
    if require_answer:
        if any(word in compact for word in ('加载失败','加载异常','解析不可用','暂无答案','暂无解析','未找到答案','查看答案','点击查看','稍后重试')):
            raise ValueError('官网返回的是答案加载提示，未取得有效解析')
        match=re.search(r'答案[】\]:：]?(.*?)(?:详解|解析)[】\]:：]?(.*)',compact)
        if not match or not re.search(r'[A-Za-z0-9\u4e00-\u9fff√×]',match.group(1)) or len(match.group(2).strip('【】[]:：，。'))<4:
            raise ValueError('图片未识别到完整官方答案和解析正文，已排除此题')
    return True


def parse_questions(html,difficulty,expected_bank,require_answer=True):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser');values=[]
    for block in soup.select('.tk-quest-item[questionid]'):
        identity=block.get('questionid','');button=block.select_one('[quesid]')
        body=block.select_one('.exam-item__cnt');answer=block.select_one('.answer')
        if not identity.isdigit() or body is None or answer is None or button is None:continue
        if require_answer and not answer.find('img'):continue
        level=button.get('qdname','')
        if level!=difficulty:continue
        source=button.get('questitle','')
        if not source:
            link=block.select_one('.ques-src');source=(link.get('title','') if link else '').removeprefix('原始出处：')
        if not source:continue
        try:coefficient=float(button.get('qdvalue',''))
        except ValueError:continue
        bankid=block.get('bankid','')
        if bankid!=expected_bank:continue
        values.append({'id':identity,'url':f'{ORIGIN}/{bankid}q{identity}.html','difficulty':level,
            'coefficient':coefficient,'type':button.get('qyname',''),'source':source,
            'body_html':str(body),'answer_html':str(answer),'text':body.get_text(' ',strip=True),
            'image_text':'；'.join(im.get('latex','') for im in body.select('img[latex]')),
            'knowledge':'、'.join(a.get_text(strip=True) for a in block.select('.knowledge-name')),'media':{}})
    return values

class QuestionBank:
    def __init__(self,context,progress=lambda text:None):
        from .course_dom import DOMContext
        self.context=context;self.page=(context.new_page(role='question-list') if isinstance(context,DOMContext) else context.new_page()) if context is not None else None;self.progress=progress
        self.allow_manual_verification=False
        self.script_failures={}
        self.search_pages={}
        self.known_questions={};self.skip_question_ids=set();self.new_question_limit=None;self.question_limit=None;self.read_report={}
        self.supports_bounded_search=True
        self.access_policy=None
        self.question_types=[]
        self.retrieval_route={};self.include_unscoped=False
        self.min_visit_interval=0;self.last_visit=None
        self.picture_responses={};self.picture_bytes=0
        self.source_directory=None;self.detail_image_paths={}
        self.ocr_engine=None;self.ocr_cache={};self.ocr_layouts={}
        def response_state(response):
            path=urlsplit(response.url).path
            if path in ('/zujuan-api/base','/zujuan-api/user') and response.status>=400:
                self.script_failures[path]=response.status
            if '/getAnswerAndParse/' in path and response.request.resource_type=='image' and response.ok:
                try:
                    data=response.body()
                    if len(data)<=20*1024*1024 and self.picture_bytes+len(data)<=80*1024*1024:
                        self.picture_responses[response.url]=data;self.picture_bytes+=len(data)
                except Exception:pass
        if self.page is not None:self.page.on('response',response_state)
        self.response_state=response_state

    def visit(self,page,target):
        if self.access_policy:self.access_policy.before_navigation(lambda seconds:self.progress('正在降低官网访问频率，'+str(max(1,int(seconds)))+'秒后继续'))
        if self.last_visit is not None and self.min_visit_interval:
            remaining=self.min_visit_interval-(time.monotonic()-self.last_visit)
            if remaining>0:page.wait_for_timeout(int(remaining*1000))
        self.last_visit=time.monotonic()
        from .course_chrome import ChromeContext
        from .course_dom import DOMContext
        if isinstance(self.context,(ChromeContext,DOMContext)):self.context.active_page=page
        recovered=(isinstance(self.context,DOMContext) and page in self.context.recovered_pages) or (isinstance(self.context,ChromeContext) and self.context.recovered_page is page)
        before=page.url;reused=recovered and same_readonly_target(before,target)
        if isinstance(self.context,DOMContext):self.context.record_navigation(page,before,target,reused,recovered)
        if not reused:page.goto(target,wait_until='domcontentloaded',timeout=45000)
        if recovered:
            self.context.recovered_page=None
            if isinstance(self.context,DOMContext):self.context.recovered_pages.discard(page)
        try:self.check_access(page)
        except NeedAction as error:
            if error.status in ('needs_login','needs_manual_verification') and safe_login_target(target):
                atomic_json(config.HOME/'private'/'bank-login-target.json',{'url':target})
            raise

    def check_access(self,page):
        try:check_browser_access(self.context,page)
        except NeedAction as error:
            if error.status!='needs_login' or not self.allow_manual_verification:raise
            self.wait_for_manual_verification(page)

    def wait_for_manual_verification(self,page):
        """原窗口等待用户手动验证；只观察页面，不点击、刷新或提交验证码。"""
        from playwright.sync_api import Error as BrowserError
        message='等待手动验证：请在已打开的题库窗口完成登录或安全验证；不要关闭窗口，通过后任务会自动继续。也可点击停止保留进度。'
        self.progress(message)
        try:page.bring_to_front()
        except BrowserError:
            raise NeedAction('needs_login','验证窗口已关闭，进度已保留，请重试原任务后在窗口中完成验证') from None
        while True:
            self.progress(message)  # 同时检查用户是否点击了停止。
            try:
                page.wait_for_timeout(2000)
                if page.is_closed():raise NeedAction('needs_login','验证窗口已关闭，进度已保留，请重试原任务后在窗口中完成验证')
                check_page(page)
                if urlsplit(page.url).hostname!='zujuan.xkw.com':continue
                # 等待官网实际内容出现，不能把空白页或验证中间页视为通过。
                if not page.locator('.subject-menu__title,.tk-quest-item,.answer-box').count():continue
            except NeedAction as error:
                if page.is_closed():raise
                if error.status=='needs_login':continue
                raise
            except BrowserError:
                if page.is_closed():
                    raise NeedAction('needs_login','验证窗口已关闭，课程和候选题已保留，可继续原任务') from None
                continue  # 用户验证后的页面跳转可能暂时打断读取。
            self.script_failures.clear()
            self.progress('已检测到官网页面恢复，正在继续原任务')
            return

    def read_image(self,path):
        from PIL import Image
        from cv2 import error as ImageProcessingError
        from rapidocr_onnxruntime.utils.infer_engine import ONNXRuntimeError
        from rapidocr_onnxruntime.utils.load_image import LoadImageError
        path=Path(path)
        try:
            stamp=(str(path),path.stat().st_mtime_ns,path.stat().st_size)
            with Image.open(path) as image:image.verify()
        except (OSError,Image.DecompressionBombError):
            raise ValueError('候选原题的本地图片不完整，已排除此题') from None
        if stamp in self.ocr_cache:return self.ocr_cache[stamp]
        if self.ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR
            try:self.ocr_engine=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=2)
            except Exception:
                raise NeedAction('needs_dependencies','本机图片识别模型未能初始化，请检查识别组件和模型文件后继续；课程材料已保留') from None
        try:lines,_=self.ocr_engine(str(path))
        except (OSError,ImageProcessingError,ONNXRuntimeError,LoadImageError):
            raise ValueError('候选原题图片无法识别，已排除此题') from None
        text=' '.join(t for _,t,score in (lines or []) if score>=.5)
        self.ocr_layouts[stamp]=[{'box':[[float(x),float(y)] for x,y in box],'text':t,'confidence':float(score)} for box,t,score in (lines or []) if score>=.5]
        self.ocr_cache[stamp]=text
        return text

    def check_answer_image(self,path):
        """文字读不到纯公式答案时，只核实原图答区存在，不声称识别出了公式。"""
        path=Path(path);content=self.read_image(path)
        try:check_image_text(content)
        except NeedAction as error:
            if getattr(error,'source_blocked',False):error.source_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
            raise
        try:
            check_image_text(content,require_answer=True)
            return {'answer_ocr_complete':True,'source_answer_region_present':True}
        except ValueError as original:
            stamp=(str(path),path.stat().st_mtime_ns,path.stat().st_size)
            blocks=self.ocr_layouts.get(stamp,[])
            def label(block):return re.sub(r'[\s【】\[\]:：]','',block['text'])
            answers=[block for block in blocks if label(block)=='答案' and block['confidence']>=.8]
            solutions=[block for block in blocks if label(block) in ('详解','解析') and block['confidence']>=.8]
            compact=re.sub(r'\s+','',content)
            match=re.search(r'答案[】\]:：]?(.*?)(?:详解|解析)[】\]:：]?(.*)',compact)
            if not match or match.group(1) or len(match.group(2))<40:raise original
            from PIL import Image
            with Image.open(path).convert('L') as image:
                for answer in answers:
                    for solution in solutions:
                        right=max(x for x,y in answer['box']+solution['box'])
                        top=min(y for x,y in answer['box']);bottom=min(y for x,y in solution['box'])
                        if right>image.width*.2 or bottom-top<8:continue
                        bounds=(int(right)+3,max(0,int(top)-2),image.width,min(image.height,int(bottom)-2))
                        if bounds[2]<=bounds[0] or bounds[3]<=bounds[1]:continue
                        region=image.crop(bounds);hist=region.histogram();ink=sum(hist[:180])
                        if ink<max(32,region.width*region.height*.0005):continue
                        return {'answer_ocr_complete':False,'source_answer_region_present':True,
                            'solution_text_recognized':True,'answer_region':list(bounds),
                            'notice':'原图答案区有实际内容，但OCR未读出纯公式答案；不能据此猜测公式或认定解法已理解'}
            raise original

    def picture_data(self,url):
        """仅重试图片传输故障；登录验证和坏图片保持独立处理。"""
        saved=self.detail_image_paths.get(url)
        if saved:
            data=Path(saved['path']).read_bytes()
            if hashlib.sha256(data).hexdigest()!=saved['sha256']:raise ValueError('详情原图缓存内容发生变化，已阻止核验')
            return data
        from playwright.sync_api import Error as BrowserError
        if self.context is None:
            raise NeedAction('needs_network','本地原图缓存缺失，需要补取图片后继续')
        from .course_dom import DOMContext
        parsed=urlsplit(url)
        if isinstance(self.context,DOMContext) and parsed.hostname=='imzujuan.xkw.com' and parsed.path.startswith('/getAnswerAndParse/'):
            return self.context.image_bytes(url)
        for attempt in range(3):
            response=None
            try:
                response=self.context.request.get(url,timeout=30000,headers={'Referer':ORIGIN+'/'})
                status=response.status
                if response.ok:return response.body()
                if status in (401,403,405,412):
                    raise NeedAction('needs_login','官网拦截了原题图片请求，请在专用登录窗口完成验证后继续；当前不认定为会员权限不足')
                if status not in (408,429) and status<500:
                    raise ValueError('官网原题图片不可用，已排除此题')
            except (BrowserError,TimeoutError,OSError):pass
            finally:
                if response is not None:
                    dispose=getattr(response,'dispose',None)
                    if callable(dispose):
                        try:dispose()
                        except BrowserError:pass
            if attempt<2:
                self.progress(f'原题图片传输暂时失败，正在重试：{attempt+2}/3')
                time.sleep(attempt+1)
        raise NeedAction('needs_network','原题图片请求超时或官网暂时不可用，已重试3次；请稍后继续原作业，课程材料和已下载图片已保留')

    def check_resources(self):
        if not self.script_failures:return
        codes=set(self.script_failures.values())
        if codes.intersection({401,403,405,412,429}):
            raise NeedAction('needs_login','题库官网拦截了基础页面请求，需要在专用登录窗口完成安全验证后继续；目前无法判断会员权限是否不足')
        raise NeedAction('needs_network','题库的基础页面组件加载失败，请检查网络或稍后继续；课程材料与分析已保留')

    def answer_unavailable(self,page):
        """只有官方答案区明确拒绝访问时才归类为权限问题。"""
        self.check_access(page);self.check_resources()
        area=page.locator('.answer-box,.tk-quest-item .answer,[role="dialog"]:visible,.layui-layer:visible')
        text=re.sub(r'\s+','',' '.join(area.all_inner_texts()))
        if re.search(r'无权查看|暂无权限|会员专享|(?:开通|升级|购买)会员(?:后|即可|才能|以)?(?:查看|解锁)|(?:会员|查看)权限不足',text):
            raise NeedAction('needs_permission','官网答案区明确提示查看权限不足，请在官网核对当前账号的题库权益后继续')
        raise NeedAction('needs_network','官方解析暂未加载，可能是页面组件或网络异常，不能据此判定会员权限不足；课程材料和检索进度已保留，请稍后继续')

    def read_questions(self,difficulty,bankid):
        """兼容旧检索页与没有答案开关的新版目录页。"""
        from bs4 import BeautifulSoup
        page=self.page
        try:show_answers(page)
        except NeedAction as error:
            if error.status=='needs_login' and self.allow_manual_verification:
                self.check_access(page);show_answers(page)
            elif error.status!='needs_network':raise
            self.check_access(page);self.check_resources()
            # 页面开关失效时仍可尝试同一登录态的官方题目详情。
        self.check_resources()
        if page.locator('#showAllInfo').count():
            try:page.locator('.tk-quest-item .answer img').first.wait_for(timeout=12000)
            except Exception:
                self.check_access(page);self.check_resources()
        html=page.locator('body').inner_html()
        questions=parse_questions(html,difficulty,bankid,require_answer=False)
        if self.question_types:questions=[q for q in questions if q['type'] in self.question_types]
        questions=list({question['id']:question for question in questions}.values())
        questions=[q for q in questions if q['id'] not in self.skip_question_ids]
        from .course_search import candidate_relevance
        scopes=self.retrieval_route.get('scopes',[])
        ranks={q['id']:candidate_relevance(q,scopes,self.retrieval_route) for q in questions}
        deferred=[q['id'] for q in questions if ranks[q['id']]==0 and not self.include_unscoped]
        questions=sorted((q for q in questions if q['id'] not in deferred),key=lambda q:-ranks[q['id']])
        known=[q for q in questions if q['id'] in self.known_questions]
        fresh=[q for q in questions if q['id'] not in self.known_questions]
        total_limit=self.question_limit if isinstance(self.question_limit,int) else len(questions)
        kept_known=known[:max(0,total_limit)]
        budget=min(max(0,total_limit-len(kept_known)),self.new_question_limit if isinstance(self.new_question_limit,int) else len(fresh))
        selected=kept_known+fresh[:max(0,budget)]
        self.read_report={'listed':len(questions)+len(deferred),'reused':len(kept_known),'new_selected':min(len(fresh),max(0,budget)),
            'deferred':max(0,len(fresh)-max(0,budget))+len(deferred),'topic_deferred_ids':deferred,
            'relevance_counts':{str(rank):sum(value==rank for value in ranks.values()) for rank in (0,1,2)}}
        questions=[dict(self.known_questions[q['id']]) if q['id'] in self.known_questions else q for q in selected]
        if self.new_question_limit is not None:self.progress(f'列表去重：复用{len(kept_known)}题，补读{self.read_report["new_selected"]}道新题解析；未读题与后续分页保留断点')
        pending=[q for q in questions if q['id'] not in self.known_questions and not BeautifulSoup(q['answer_html'],'html.parser').find('img')]
        if pending:
            from .course_dom import DOMContext
            dom_only=isinstance(self.context,DOMContext)
            detail=None if dom_only else self.context.new_page()
            if detail:detail.on('response',self.response_state)
            try:
                for index,question in enumerate(pending,1):
                    self.progress(f'正在读取官方题目详情解析：{index}/{len(pending)}')
                    if dom_only:
                        detail=self.detail_page(question['id'],index-1)
                        detail.on('response',self.response_state)
                    self.visit(detail,question['url']);self.check_resources()
                    if urlsplit(detail.url).path!=urlsplit(question['url']).path:self.answer_unavailable(detail)
                    try:detail.locator('.answer-box .exam-item__opt img').first.wait_for(state='attached',timeout=15000)
                    except Exception:self.answer_unavailable(detail)
                    # 只取当前原题答案区；推荐题的 .answer 不能混入。
                    fragment=detail.locator('.answer-box .exam-item__opt').first.inner_html()
                    question['answer_html']='<div class="answer">'+fragment+'</div>'
                    if dom_only and self.source_directory is not None:self.cache_detail_images(question)
            except NeedAction as error:
                from .course_chrome import ChromeContext
                from .course_dom import DOMContext
                if detail and error.status in ('needs_login','needs_manual_verification') and isinstance(self.context,(ChromeContext,DOMContext)) and not getattr(error,'login_required',False):self.context.handoff(detail)
                raise
            finally:
                from .course_chrome import ChromeContext
                from .course_dom import DOMContext
                if not dom_only:
                    if isinstance(self.context,ChromeContext):self.context.release_page(detail)
                    else:detail.close()
        return html,questions

    def detail_page(self,identity,index):
        """Two reusable detail tabs; navigation stays on the coordinator thread."""
        role='question-detail-'+identity if self.source_directory is None else 'question-detail-slot-'+str(index%2)
        return self.context.new_page(role=role)

    def cache_detail_images(self,question):
        """Save original bytes before a slot is navigated to another question."""
        from bs4 import BeautifulSoup
        from PIL import Image
        directory=Path(self.source_directory)/'detail-images';directory.mkdir(parents=True,exist_ok=True)
        for image in BeautifulSoup(question['answer_html'],'html.parser').find_all('img'):
            url=urljoin(question['url'],image.get('src',''))
            parsed=urlsplit(url)
            if parsed.scheme!='https' or parsed.hostname!='imzujuan.xkw.com' or not parsed.path.startswith('/getAnswerAndParse/'):
                raise NeedAction('needs_network','详情解析图片地址尚未识别，已保留当前详情页')
            if url in self.detail_image_paths:continue
            data=self.picture_responses.get(url) or self.picture_data(url)
            if not data or len(data)>12*1024*1024:raise NeedAction('needs_network','详情原图大小无效，已保留当前详情页')
            try:
                with Image.open(io.BytesIO(data)) as source:
                    if source.width<2 or source.height<2 or source.width*source.height>40000000:raise ValueError('无效原图尺寸')
                    source.verify()
            except (OSError,ValueError,Image.DecompressionBombError):
                raise NeedAction('needs_network','详情解析尚未取得有效原图，已保留当前详情页') from None
            digest=hashlib.sha256(data).hexdigest();path=directory/(digest+'.image')
            temporary=path.with_suffix('.part');temporary.write_bytes(data);temporary.replace(path)
            self.detail_image_paths[url]={'path':str(path),'sha256':digest}

    def release_search_details(self):
        """候选及原图保存完成后再释放详情页，验证中断时可复用已读页面。"""
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext):
            for role,page in list(self.context.roles.items()):
                if role.startswith('question-detail'):self.context.release_page(page)

    def open_subject(self,analysis):
        page=self.page;prefix=analysis['prefix']
        self.precision_prefix=prefix
        if prefix not in BANKS:raise ValueError('暂不支持该学段学科题库')
        # 显式选择学段学科，不能依赖上次浏览器保存的默认学科。
        menu=page.locator('.subject-menu__title')
        subject='道德与法治' if analysis['stage']=='初中' and analysis['subject']=='政治' else analysis['subject']
        expected=analysis['stage']+subject
        from .course_dom import DOMContext
        retained=isinstance(self.context,DOMContext) and page in self.context.recovered_pages
        if retained:self.check_access(page)
        if not (retained and menu.count() and expected in re.sub(r'\s+','',menu.inner_text())):
            self.visit(page,ORIGIN+'/'+prefix+'/')
        if not menu.count():raise RuntimeError('题库没有返回学科导航，请检查页面结构')
        if expected not in re.sub(r'\s+','',menu.inner_text()):
            menu.click()
            nav=page.locator('.subject-nav')
            nav.get_by_text(analysis['stage'],exact=True).click()
            phase='senior' if analysis['stage']=='高中' else 'junior'
            nav.locator(f'.tab-box[data-tab="{phase}"]').get_by_text(subject,exact=True).click()
            page.wait_for_function('(expected)=>document.querySelector(".subject-menu__title")?.textContent.replace(/\\s+/g,"").includes(expected)',arg=expected,timeout=15000)

    def guidance(self):
        from .course_guidance import OFFICIAL_GUIDANCE,GUIDANCE_VERSION,parse_official_article,valid_guidance_cache
        cache=config.HOME/'private'/'official-guidance.json'
        try:
            saved=json.loads(cache.read_text('utf-8'))
            if valid_guidance_cache(saved,time.time()):return saved
        except (OSError,ValueError,KeyError,TypeError):pass
        documents=[]
        for item in OFFICIAL_GUIDANCE:
            if item['id'] not in ('knowledge','blueprint','intent'):continue
            self.progress('读取官方选题帮助：'+item['title'])
            self.visit(self.page,item['url'])
            self.page.locator('body').wait_for(timeout=15000)
            if urlsplit(self.page.url).path!=urlsplit(item['url']).path:
                raise NeedAction('needs_network','官方帮助尚未进入指定正文，未用跳转页代替操作依据')
            try:body=parse_official_article(self.page.content(),item['title'])
            except ValueError:
                self.check_access(self.page)
                raise NeedAction('needs_network','官方帮助正文尚未加载，已保留进度；未把HTTP成功或校验页当成正文') from None
            documents.append({'id':item['id'],'title':item['title'],'url':item['url'],'text':body,
                'sha256':hashlib.sha256(body.encode('utf-8')).hexdigest()})
        result={'version':GUIDANCE_VERSION,'retrieved_at':time.time(),'documents':documents}
        atomic_json(cache,result);return result

    def catalog(self,analysis):
        from .course_search import parse_catalog,CATALOG_VERSION
        self.open_subject(analysis)
        found={}
        warnings=[]
        for entry,label in (('/zhishidian/','知识点'),('/zhangjie/','章节'),('/jietifangfa','解题方法')):
            try:
                self.visit(self.page,ORIGIN+entry)
                self.page.locator('.tree-box [data-href],.tree-box a[href*="/zsd"],.tree-box a[href*="/zj"],.tree-box a[href*="/jtff"]').first.wait_for(state='attached',timeout=15000)
                items=parse_catalog(self.page.content(),analysis['prefix'])
                if not items:raise ValueError('同学科目录为空')
                for item in items:found[item['url'].rstrip('/')]=dict(item,source_url=ORIGIN+entry)
            except NeedAction:raise
            except Exception:
                self.check_access(self.page);self.check_resources()
                if label=='知识点':
                    raise NeedAction('needs_network','官网知识树未加载完成，未将页面题目标签缓存成目录；已有课程和核验记录已保留，请稍后继续') from None
                warnings.append(label+'目录未完整加载，本轮使用已加载的官方知识点目录')
        return {'version':CATALOG_VERSION,'retrieved_at':time.time(),'entries':list(found.values()),'warnings':warnings}

    def wait_search_results(self,timeout=12000,attempts=3):
        """同页等待异步题目；空结果、验证和真正的加载失败保持独立。"""
        from playwright.sync_api import TimeoutError as BrowserTimeout
        empty_messages=('暂无相关试题','没有找到相关试题','未找到相关试题','暂无相关题目','没有相关题目','没有相关试题','未找到相关题目','暂无试题')
        for attempt in range(attempts):
            self.check_access(self.page);self.check_resources()
            if self.page.locator('.tk-quest-item[questionid]').count():return True
            if any(message in self.page.locator('body').inner_text() for message in empty_messages):return False
            if attempt:self.progress(f'官网题目仍在加载，正在同页等待确认：{attempt+1}/{attempts}；可停止并保留进度')
            try:
                self.page.locator('.tk-quest-item[questionid]').first.wait_for(timeout=timeout)
                return True
            except (BrowserTimeout,TimeoutError):pass
            from .course_search import keyword_pagination
            if keyword_pagination(self.page.content(),self.page.url)['past_end']:return False
        self.check_access(self.page);self.check_resources()
        if any(message in self.page.locator('body').inner_text() for message in empty_messages):return False
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext):self.context.preserve_pages(self.page)
        raise NeedAction('needs_network','题库页面经同页等待后仍未完整加载，已保留页面和检索进度；未把加载失败当作无题')

    def search_page(self,route,difficulty,number=1,url=None):
        from .course_search import keyword_url,catalog_identity,catalog_pagination,difficulty_catalog_url,keyword_page_identity,keyword_pagination
        target=(url or keyword_url(route['keyword'],difficulty,number)) if route['kind']=='关键词' else (url or route['url'])
        if route['kind']=='关键词' and keyword_page_identity(target)!=keyword_page_identity(keyword_url(route['keyword'],difficulty,number)):
            raise ValueError('关键词分页入口改变了原关键词、难度或页码')
        if route['kind']!='关键词' and (not catalog_identity(route['url']) or catalog_identity(target)!=catalog_identity(route['url'])):raise ValueError('目录分页入口不属于原目录')
        cache_key=(self.precision_prefix,target,difficulty,number,tuple(sorted(self.question_types)),
            self.new_question_limit,self.question_limit,tuple(sorted(self.known_questions)),tuple(sorted(self.skip_question_ids)),
            tuple(route.get('scopes',[])),self.include_unscoped)
        if cache_key in self.search_pages:return self.search_pages[cache_key]
        self.retrieval_route=route
        self.script_failures.clear()
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext) and self.page in self.context.recovered_pages and route['kind']!='关键词':
            current=urlsplit(self.page.url)
            canonical=current._replace(query='',fragment='').geturl()
            root=re.match(r'/(?:gz|cz)[a-z]{2}/(?:zsd|zj|jtff)\d+',current.path)
            flags=re.findall(r'([a-z])(\d+)',current.path[root.end():]) if root else []
            selected=dict(flags)
            code={'容易':'1','适中':'2','困难':'3'}[difficulty]
            # A challenge can occur AFTER the site's difficulty filter has
            # navigated. Continue that same entry/difficulty/page instead of
            # reopening the unfiltered entry and clicking the filter again.
            if selected.get('d')==code and sum(key=='d' for key,_ in flags)==1 and sum(key=='p' for key,_ in flags)<=1 and int(selected.get('p','1'))==number and catalog_identity(canonical)==catalog_identity(route['url']):
                target=canonical
        self.visit(self.page,target)
        if route['kind']!='关键词' and number==1:
            filtered=difficulty_catalog_url(self.page.content(),target,difficulty)
            if filtered and filtered.rstrip('/')!=target.rstrip('/'):
                target=filtered;self.visit(self.page,target)
        if not self.wait_search_results():
            result={'questions':[],'next_url':None,'unread':False,'route_exhausted':True,'page_url':target}
            self.search_pages[cache_key]=result
            return result
        html,parsed=self.read_questions(difficulty,BANKS[self.precision_prefix])
        source=self.page.url
        pagination=keyword_pagination(html,source) if route['kind']=='关键词' else catalog_pagination(html,source)
        result={'questions':parsed,'next_url':pagination['next_url'],
            'route_exhausted':bool(pagination['known'] and not pagination['next_url'] and not self.read_report.get('deferred')),
            'pagination_known':pagination['known'],'pagination_version':pagination.get('version'),
            'unread':bool(self.read_report.get('deferred')),'selection':dict(self.read_report),'page_url':source}
        if len(self.search_pages)>=32:self.search_pages.pop(next(iter(self.search_pages)))
        self.search_pages[cache_key]=result
        return result

    def search(self,analysis,difficulty,count):
        self.open_subject(analysis)
        page=self.page;prefix=analysis['prefix']
        pool={};limit=min(180,max(60,count*5));code={'容易':1,'适中':2,'困难':3}[difficulty]
        for keyword in analysis['keywords']:
            for number in range(1,5):
                self.script_failures.clear()
                self.progress(f'正在检索原题：{keyword}，第{number}页，已取得{len(pool)}题')
                suffix=f'd{code}'+(f'p{number}' if number>1 else '')
                self.visit(page,ORIGIN+'/quessearch/'+suffix+'/?keyword='+quote(keyword))
                try:page.locator('.tk-quest-item[questionid]').first.wait_for(timeout=12000)
                except Exception:
                    self.check_access(page);self.check_resources()
                    text=page.locator('body').inner_text()
                    if any(word in text for word in ('暂无相关试题','没有找到相关试题','未找到相关试题')):break
                    raise NeedAction('needs_network','题库检索页面未完整加载，当前无法确认可用原题数量；课程材料与分析已保留，请稍后核对官网页面') from None
                html,questions=self.read_questions(difficulty,BANKS[prefix])
                # 身份相关的答案图片地址仅在内存中使用，下载后立即替换。
                for question in questions:pool[question['id']]=question
                if len(pool)>=limit:return list(pool.values())
        return list(pool.values())

    def describe_answer(self,question):
        """把本地官方解析交给教学匹配步骤，不能用模型补出缺失解析。"""
        from bs4 import BeautifulSoup
        answer=BeautifulSoup(question['answer_html'],'html.parser')
        parts=[answer.get_text(' ',strip=True)]
        for image in answer.find_all('img'):
            raw=question.get('media',{}).get(image.get('src',''))
            if not raw:raise ValueError('官方解析原图缺失')
            parts.append(self.read_image(raw))
        value={**question,'answer_text':'\n'.join(x for x in parts if x).strip()}
        if not value['answer_text'] or len(value['answer_text'])>20000:raise ValueError('官方解析未能完整读取或超过当前核验长度限制')
        return value

    def materialize(self,question,directory,verify_answer=True):
        from PIL import Image
        root=Path(directory);media=root/'media';media.mkdir(parents=True,exist_ok=True)
        mapping={}
        def download(url,answer=False):
            host=urlsplit(url).hostname or ''
            if not (host.endswith('.xkw.com') or host.endswith('.zxxk.com') or host.endswith('.xkw.com.cn')):
                raise ValueError('原题图片来源不属于题库域名，已排除此题')
            digest=hashlib.sha256(url.encode()).hexdigest()[:24];key='media/'+digest+'.png';path=media/(digest+'.png')
            if not path.exists() or answer or url in self.picture_responses:
                data=self.picture_responses.get(url)
                if data is None:
                    data=self.picture_data(url)
                if len(data)>20*1024*1024:raise ValueError('单张题目图片过大')
                try:
                    with Image.open(io.BytesIO(data)) as im:
                        if im.width<2 or im.height<2:raise ValueError('原题图片为空')
                        if im.width*im.height>40000000:raise ValueError('原题图片尺寸过大')
                        rgba=im.convert('RGBA');canvas=Image.new('RGB',im.size,'white')
                        canvas.paste(rgba,mask=rgba.getchannel('A'))
                except (OSError,Image.DecompressionBombError):
                    prefix=data[:1024].lstrip().lower()
                    kind='SVG' if b'<svg' in prefix else 'HTML' if b'<html' in prefix or b'<!doctype html' in prefix else 'JSON' if prefix.startswith((b'{',b'[')) else '其他'
                    if answer:
                        from .course_dom import DOMContext
                        if isinstance(self.context,DOMContext):self.context.preserve_pages(self.context.active_page)
                        raise NeedAction('needs_network','官网答案原图读取失败（'+kind+'响应，'+str(len(data))+'字节），已保留任务页面；本次未将获取失败记为不适配题目') from None
                    raise ValueError('官网返回的原题图片无法解码，已排除此题') from None
                temporary=path.with_suffix('.tmp')
                canvas.save(temporary,'PNG');temporary.replace(path)
            mapping[key]=str(path.resolve());return key
        value=dict(question)
        mapping.update(question.get('media',{}))
        def local_or_download(url,answer=False):
            relative=urlsplit(url).path.lstrip('/')
            if relative in mapping and Path(mapping[relative]).is_file():return relative
            return download(url,answer)
        value['body_html']=rewrite_media(question['body_html'],local_or_download)
        value['answer_html']=rewrite_media(question['answer_html'],lambda url:local_or_download(url,True))
        value['media']=mapping
        if not verify_answer:
            value['answer_verified']=False
            return value
        from bs4 import BeautifulSoup
        answer=BeautifulSoup(value['answer_html'],'html.parser')
        pictures=answer.find_all('img')
        if BeautifulSoup(question['answer_html'],'html.parser').find('img') and not pictures:
            raise ValueError('原题答案图片在清理后缺失，不能核验')
        checks={}
        for picture in pictures:
            source=picture['src'];checks[source]={**self.check_answer_image(mapping[source]),
                'SHA256':hashlib.sha256(Path(mapping[source]).read_bytes()).hexdigest()}
        if checks:value['answer_image_checks']=checks
        if not pictures and value['answer_html']:check_image_text(answer.get_text(' ',strip=True),require_answer=True)
        value['answer_verified']=bool(value['answer_html'])
        return value

    def snapshot(self,question,directory):
        """保存题文及原图，答案内容留到选中后核验，签名地址不落盘。"""
        return self.materialize(question,directory,verify_answer=False)

    def describe(self,questions,directory):
        values=[]
        for index,q in enumerate(questions,1):
            if len(questions)>1:self.progress(f'正在识别候选原题公式与配图：{index}/{len(questions)}')
            try:
                value=self.materialize({**q,'answer_html':''},directory)
                value['answer_html']=q['answer_html']
                texts=[]
                from bs4 import BeautifulSoup
                body=BeautifulSoup(value['body_html'],'html.parser');readings=[]
                for number,image in enumerate(body.find_all('img'),1):
                    path=value['media'][image['src']];latex=image.get('data-latex','')
                    text=latex or self.read_image(path)
                    try:check_image_text(text)
                    except ValueError:pass  # 空OCR不证明官网原图缺失，交给后续信息充分性判断。
                    readings.append({'index':number,'kind':'official_formula' if latex else 'ocr',
                        'text':text[:2000],'SHA256':hashlib.sha256(Path(path).read_bytes()).hexdigest()})
                    texts.append(text)
                    image.replace_with('[官网公式'+str(number)+'：'+latex+']' if latex else
                        '[原题图片'+str(number)+'，OCR可能有误：'+text[:2000]+']' if text else
                        '[原题图片'+str(number)+'未识别出文字，图形关系尚未理解]')
                value['body_reading']=body.get_text(' ',strip=True)
                value['body_image_readings']=readings
                value['image_text']=(q.get('image_text','')+'；画面识别：'+' '.join(texts))[:6000]
                values.append(value)
            except ValueError:continue
        return values

def login_browser_executable():
    """手动登录使用已安装的普通浏览器，不附加自动化或调试参数。"""
    for parts in [('Google','Chrome','Application','chrome.exe'),('Microsoft','Edge','Application','msedge.exe')]:
        for name in ('PROGRAMFILES','PROGRAMFILES(X86)','LOCALAPPDATA'):
            base=os.environ.get(name)
            if base and (path:=Path(base).joinpath(*parts)).is_file():return str(path)
    for name in ('google-chrome','microsoft-edge','chromium','chromium-browser','chrome','msedge'):
        if found:=shutil.which(name):return found
    raise NeedAction('needs_dependencies','未找到Chrome或Edge，请安装浏览器后再打开题库登录')


def start_login_browser():
    root=login_path();root.mkdir(parents=True,exist_ok=True)
    return subprocess.Popen([login_browser_executable(),'--user-data-dir='+str(root.resolve()),
        '--profile-directory=Default','--new-window',login_target()],
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def request_browser_close(process):
    """只向本次专用浏览器的窗口发送正常关闭消息，保留登录资料。"""
    if os.name!='nt':
        process.terminate();return
    import ctypes
    from ctypes import wintypes
    user32=ctypes.WinDLL('user32',use_last_error=True)
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user32.PostMessageW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
    user32.EnumWindows.argtypes=[callback_type,wintypes.LPARAM]
    def close_window(window,param):
        owner=wintypes.DWORD();user32.GetWindowThreadProcessId(window,ctypes.byref(owner))
        if owner.value==process.pid:user32.PostMessageW(window,0x0010,0,0)
        return True
    user32.EnumWindows(callback_type(close_window),0)


def hold_login_browser(process,private):
    close=Path(private)/'bank-login-close';requested=False
    while process.poll() is None:
        if close.exists() and not requested:
            request_browser_close(process);requested=True
        time.sleep(.25)


def login_main():
    lease=acquire_lease(config.HOME/'private'/'course-execution.lock')
    if lease is None:
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'failed','message':'另一个组卷作业正在运行，请结束后再次打开登录窗口'})
        (config.HOME/'private'/'bank-login.pid').unlink(missing_ok=True)
        return
    try:
        process=start_login_browser()
        time.sleep(1)
        if process.poll() is not None:
            raise NeedAction('browser_busy','普通浏览器未能保持打开，请先关闭其他专用题库窗口，再重新打开')
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'ready','message':'普通浏览器已打开，沿用本工具的专用登录资料；请手动完成登录或验证，关闭窗口后重试原任务'})
        hold_login_browser(process,config.HOME/'private')
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'closed','message':'登录窗口已关闭，可以继续作业验证登录状态'})
    except Exception as error:
        # 不记录异常文本，其中可能带有账号身份信息或签名地址。
        atomic_json(config.HOME/'private'/'bank-login-diagnostic.json',{'stage':'window','error_type':type(error).__name__})
        message=str(error) if isinstance(error,NeedAction) else '登录窗口未能正常启动，请关闭占用的专用浏览器，检查网络或Chrome/Edge后重试'
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'failed','message':message})
    finally:
        lease.close()
        (config.HOME/'private'/'bank-login.pid').unlink(missing_ok=True)
        (config.HOME/'private'/'bank-login-close').unlink(missing_ok=True)

if __name__=='__main__':login_main()
