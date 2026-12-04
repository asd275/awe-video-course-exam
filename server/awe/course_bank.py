"""专用浏览器读取题库原题及官方答案，登录凭据不进入导出目录。"""
from __future__ import annotations
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote,urljoin,urlsplit
from . import config
from .course_core import NeedAction,atomic_json,process_alive,acquire_lease

ORIGIN='https://zujuan.xkw.com'
BANKS={'gzyw':'10','gzsx':'11','gzyy':'12','gzwl':'13','gzhx':'14','gzsw':'15','gzzz':'16','gzls':'17','gzdl':'18',
       'czyw':'1','czsx':'2','czyy':'3','czwl':'4','czhx':'5','czsw':'6','czzz':'7','czls':'8','czdl':'9'}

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
        image.attrs={'src':download(urljoin(ORIGIN,source))}
    for node in soup.find_all(True):
        styles={}
        for pair in str(node.get('style','')).split(';'):
            if ':' not in pair:continue
            key,value=pair.split(':',1);key=key.strip().lower();value=value.strip().lower()
            if key=='text-decoration' and 'overline' in value:
                raise ValueError('原题包含当前无法保真的上划线标记，已排除此题')
            if key in ('font-style','font-weight','text-decoration','vertical-align') and re.fullmatch(r'[a-z0-9 -]+',value):styles[key]=value
        for key in list(node.attrs):
            if key.lower() not in ('src','rowspan','colspan'):del node[key]
        if styles:node['style']=';'.join(k+':'+v for k,v in styles.items())
    return str(soup)

def login_path():return config.HOME/'browser'/'zujuan'

@contextmanager
def bank_browser(headless=False):
    try:from playwright.sync_api import sync_playwright
    except ImportError:raise NeedAction('needs_dependencies','请安装 awe[course] 及Chrome或Edge浏览器') from None
    root=login_path();root.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as engine:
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
    private=config.HOME/'private';lock=private/'bank-login.pid'
    try:alive=process_alive(int(lock.read_text('utf-8')))
    except (OSError,ValueError):alive=False
    if not alive:return {'ok':True,'status':'closed','message':'登录窗口已关闭，可以继续作业'}
    private.mkdir(parents=True,exist_ok=True)
    (private/'bank-login-close').write_text('close','utf-8')
    return {'ok':True,'status':'closing','message':'正在关闭服务器上的登录窗口，登录状态会保留'}

def logged_in(page):
    return 'sso.' not in page.url and '/login' not in page.url

def check_page(page):
    if not logged_in(page):raise NeedAction('needs_login','请点击登录组卷网，在本工具专用浏览器中完成登录并关闭窗口，再继续')
    text=page.locator('body').inner_text()
    if any(s in text for s in ['请完成安全验证','拖动滑块','访问过于频繁','请进行验证','请完成验证','人机验证','安全校验未完成','点击完成验证']):
        raise NeedAction('needs_login','题库要求安全验证，请打开专用登录窗口手动完成后继续')
    # 验证弹层可能位于内嵌页面，正文看不到文字；仅检查当前可见的验证控件。
    captcha=page.locator('iframe[title*="验证"]:visible,iframe[src*="/captcha"]:visible,iframe[src*="geetest"]:visible,.geetest_panel:visible,.geetest_wind:visible,.yidun_panel:visible,.yidun_popup:visible')
    count=captcha.count()
    if isinstance(count,int) and count>0:
        raise NeedAction('needs_login','官网显示了安全验证码，请打开本工具专用登录窗口手动完成；已有课程和选题已保留')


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
        raise NeedAction('needs_permission','题库没有打开答案显示，请在专用登录窗口检查查看权限后继续') from None


def check_image_text(text,require_answer=False):
    compact=re.sub(r'\s+','',text)
    if any(word in compact for word in ('访问异常','安全校验','触发安全','访问受限','无权查看','暂无权限','请先登录','登录后查看')):
        raise NeedAction('needs_login','官网返回的是安全验证提示图片，尚未取得有效答案；已阻止导出，请在官网完成验证后继续')
    if require_answer:
        if any(word in compact for word in ('加载失败','加载异常','解析不可用','暂无答案','暂无解析','未找到答案','查看答案','点击查看','稍后重试')):
            raise ValueError('官网返回的是答案加载提示，未取得有效解析')
        match=re.search(r'答案[】\]:：]?(.*?)(?:详解|解析)[】\]:：]?(.*)',compact)
        if not match or not re.search(r'[A-Za-z0-9\u4e00-\u9fff√×]',match.group(1)) or len(match.group(2).strip('【】[]:：，。'))<4:
            raise ValueError('图片未识别到完整官方答案和解析正文，已排除此题')
    return True


def parse_questions(html,difficulty,expected_bank):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser');values=[]
    for block in soup.select('.tk-quest-item[questionid]'):
        identity=block.get('questionid','');button=block.select_one('[quesid]')
        body=block.select_one('.exam-item__cnt');answer=block.select_one('.answer')
        if not identity.isdigit() or body is None or answer is None or button is None:continue
        if not answer.find('img'):continue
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
        self.context=context;self.page=context.new_page() if context is not None else None;self.progress=progress
        self.script_failures={}
        self.picture_responses={};self.picture_bytes=0
        self.ocr_engine=None;self.ocr_cache={}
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
        self.ocr_cache[stamp]=text
        return text

    def picture_data(self,url):
        """仅重试图片传输故障；登录验证和坏图片保持独立处理。"""
        from playwright.sync_api import Error as BrowserError
        if self.context is None:
            raise NeedAction('needs_network','本地原图缓存缺失，需要补取图片后继续')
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

    def open_subject(self,analysis):
        page=self.page;prefix=analysis['prefix']
        self.precision_prefix=prefix
        if prefix not in BANKS:raise ValueError('暂不支持该学段学科题库')
        page.goto(ORIGIN+'/'+prefix+'/',wait_until='domcontentloaded',timeout=45000);check_page(page)
        # 显式选择学段学科，不能依赖上次浏览器保存的默认学科。
        menu=page.locator('.subject-menu__title')
        subject='道德与法治' if analysis['stage']=='初中' and analysis['subject']=='政治' else analysis['subject']
        expected=analysis['stage']+subject
        if not menu.count():raise RuntimeError('题库没有返回学科导航，请检查页面结构')
        if expected not in re.sub(r'\s+','',menu.inner_text()):
            menu.click()
            nav=page.locator('.subject-nav')
            nav.get_by_text(analysis['stage'],exact=True).click()
            phase='senior' if analysis['stage']=='高中' else 'junior'
            nav.locator(f'.tab-box[data-tab="{phase}"]').get_by_text(subject,exact=True).click()
            page.wait_for_function('(expected)=>document.querySelector(".subject-menu__title")?.textContent.replace(/\\s+/g,"").includes(expected)',arg=expected,timeout=15000)

    def catalog(self,analysis):
        from .course_search import parse_catalog
        self.open_subject(analysis)
        found={x['url']:x for x in parse_catalog(self.page.content(),analysis['prefix'])}
        warnings=[]
        for entry in ('/zhishidian/','/zhangjie/'):
            try:
                self.page.goto(ORIGIN+entry,wait_until='domcontentloaded',timeout=25000)
                check_page(self.page)
                self.page.locator('.tree-box').first.wait_for(state='attached',timeout=8000)
                for item in parse_catalog(self.page.content(),analysis['prefix']):found[item['url']]=item
            except NeedAction:raise
            except Exception:warnings.append(('知识点' if entry=='/zhishidian/' else '章节')+'目录未完整加载，将使用可读目录及目标检索词补充')
        if not found:warnings.append('没有读取到同学段学科目录，本轮使用目标检索词及同义说法')
        return {'entries':list(found.values()),'warnings':warnings}

    def search_page(self,route,difficulty,number=1,url=None):
        from .course_search import keyword_url,catalog_identity,next_catalog_page,difficulty_catalog_url
        target=keyword_url(route['keyword'],difficulty,number) if route['kind']=='关键词' else (url or route['url'])
        if route['kind']!='关键词' and (not catalog_identity(route['url']) or catalog_identity(target)!=catalog_identity(route['url'])):raise ValueError('目录分页入口不属于原目录')
        self.script_failures.clear()
        self.page.goto(target,wait_until='domcontentloaded',timeout=45000);check_page(self.page)
        if route['kind']!='关键词' and number==1:
            filtered=difficulty_catalog_url(self.page.content(),target,difficulty)
            if filtered and filtered.rstrip('/')!=target.rstrip('/'):
                target=filtered;self.page.goto(target,wait_until='domcontentloaded',timeout=45000);check_page(self.page)
        try:self.page.locator('.tk-quest-item[questionid]').first.wait_for(timeout=12000)
        except Exception:
            check_page(self.page);self.check_resources()
            if any(x in self.page.locator('body').inner_text() for x in ('暂无相关试题','没有找到相关试题','未找到相关试题')):return {'questions':[],'next_url':None}
            raise NeedAction('needs_network','题库页面未完整加载，检索进度已保留，请稍后继续') from None
        show_answers(self.page);self.check_resources()
        try:self.page.locator('.tk-quest-item .answer img').first.wait_for(timeout=12000)
        except Exception:raise NeedAction('needs_permission','官网未返回解析，请检查会员权限或完成验证后继续') from None
        html=self.page.locator('body').inner_html()
        parsed=parse_questions(html,difficulty,BANKS[self.precision_prefix])
        return {'questions':parsed,'next_url':next_catalog_page(html,target) if route['kind']!='关键词' else None}

    def search(self,analysis,difficulty,count):
        self.open_subject(analysis)
        page=self.page;prefix=analysis['prefix']
        pool={};limit=min(180,max(60,count*5));code={'容易':1,'适中':2,'困难':3}[difficulty]
        for keyword in analysis['keywords']:
            for number in range(1,5):
                self.script_failures.clear()
                self.progress(f'正在检索原题：{keyword}，第{number}页，已取得{len(pool)}题')
                suffix=f'd{code}'+(f'p{number}' if number>1 else '')
                page.goto(ORIGIN+'/quessearch/'+suffix+'/?keyword='+quote(keyword),wait_until='domcontentloaded',timeout=45000)
                check_page(page)
                try:page.locator('.tk-quest-item[questionid]').first.wait_for(timeout=12000)
                except Exception:
                    check_page(page);self.check_resources()
                    text=page.locator('body').inner_text()
                    if any(word in text for word in ('暂无相关试题','没有找到相关试题','未找到相关试题')):break
                    raise NeedAction('needs_network','题库检索页面未完整加载，当前无法确认可用原题数量；课程材料与分析已保留，请稍后核对官网页面') from None
                try:show_answers(page)
                except NeedAction:
                    self.check_resources()
                    raise
                try:page.locator('.tk-quest-item .answer img').first.wait_for(timeout=12000)
                except Exception:raise NeedAction('needs_permission','当前题库登录没有返回官方答案，请检查会员权限或手动验证后继续') from None
                html=page.locator('body').inner_html()
                # 身份相关的答案图片地址仅在内存中使用，下载后立即替换。
                for question in parse_questions(html,difficulty,BANKS[prefix]):pool[question['id']]=question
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
        for picture in pictures:
            check_image_text(self.read_image(mapping[picture['src']]),require_answer=True)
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
                body_images={image['src'] for image in BeautifulSoup(value['body_html'],'html.parser').find_all('img')}
                for key in body_images:
                    path=value['media'][key]
                    text=self.read_image(path);check_image_text(text);texts.append(text)
                value['image_text']=(q.get('image_text','')+'；画面识别：'+' '.join(texts))[:6000]
                values.append(value)
            except ValueError:continue
        return values

def login_main():
    lease=acquire_lease(config.HOME/'private'/'course-execution.lock')
    if lease is None:
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'failed','message':'另一个组卷作业正在运行，请结束后再次打开登录窗口'})
        (config.HOME/'private'/'bank-login.pid').unlink(missing_ok=True)
        return
    try:
        with bank_browser(False) as context:
            page=context.pages[0] if context.pages else context.new_page()
            page.goto(ORIGIN+'/wode/',wait_until='domcontentloaded',timeout=45000)
            atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'ready','message':'登录窗口已打开；登录后关闭该窗口，再继续作业'})
            # 给用户保留登录与验证窗口，由用户关闭；不自动接受注册协议或验证。
            deadline=time.monotonic()+600
            while time.monotonic()<deadline and context.pages:
                if (config.HOME/'private'/'bank-login-close').exists():break
                try:context.pages[0].wait_for_timeout(1000)
                except Exception:break
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'closed','message':'登录窗口已关闭，可以继续作业验证登录状态'})
    except Exception:
        atomic_json(config.HOME/'private'/'bank-login-state.json',{'status':'failed','message':'登录窗口未能正常启动，请关闭占用的专用浏览器，检查网络或Chrome/Edge后重试'})
    finally:
        lease.close()
        (config.HOME/'private'/'bank-login.pid').unlink(missing_ok=True)
        (config.HOME/'private'/'bank-login-close').unlink(missing_ok=True)

if __name__=='__main__':login_main()
