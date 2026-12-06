"""通过官网组卷中心下载原生文档；下载后仅核验、复制和打包。"""
from __future__ import annotations
import hashlib
import json
import re
import shutil
import time
import zipfile
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from xml.etree import ElementTree
from . import config
from .course_core import NeedAction,atomic_json,request_dict
from .course_bank import ORIGIN,check_browser_access
from .course_resume import fingerprint


def transient_export_error(message):
    error=NeedAction('official_export_failed',message)
    error.retryable=True
    return error


def validate_paper_ids(actual,expected):
    actual=list(map(str,actual));expected=list(map(str,expected))
    if len(actual)!=len(expected) or len(set(actual))!=len(actual) or set(actual)!=set(expected):
        raise ValueError('官网试卷题号与本次筛题不一致，已阻止导出')
    return actual


def validate_download(path,count,teacher):
    """拒绝伪装文件、缺题和答案混入学生卷，不修改官网文件。"""
    path=Path(path)
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(x.file_size for x in archive.infolist())>200*1024*1024 or archive.testzip() is not None:
                raise ValueError('官网文档不完整')
            document=ElementTree.fromstring(archive.read('word/document.xml'))
            ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            paragraphs=[''.join(p.itertext()) for p in document.findall('.//w:p',ns)]
            text='\n'.join(paragraphs)
            for name in archive.namelist():
                if name.endswith(('.xml','.rels')):
                    raw=archive.read(name)
                    if b'getAnswerAndParse' in raw or b'enVqdWFu=' in raw:
                        raise ValueError('官网文档包含身份相关的图片地址，已阻止发布')
    except (zipfile.BadZipFile,KeyError,ElementTree.ParseError,OSError):
        raise ValueError('官网没有返回完整的Word文档') from None
    if any(x in text for x in ('安全校验','访问异常','请完成安全验证')):
        raise ValueError('官网返回了验证提示，不能作为正式试卷')
    has_answers='参考答案' in text
    if teacher and (not has_answers or text.count('【详解】')+text.count('【解析】')<count):
        raise ValueError('官网教师版缺少完整官方答案和解析')
    if not teacher and (has_answers or '【详解】' in text or '【答案】' in text):
        raise ValueError('学生卷混入了答案或解析')
    body=text.split('参考答案',1)[0]
    numbers=[int(n) for n in re.findall(r'^\s*(\d+)[．、.]',body,re.M)]
    if numbers!=list(range(1,count+1)):
        raise ValueError('官网下载文档的题量与本次要求不一致')
    return {'SHA256':hashlib.sha256(path.read_bytes()).hexdigest(),'字节':path.stat().st_size}


def package_downloads(student,teacher,questions,analysis,request,directory,receipt):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    files={};checks={}
    for key,raw,name in (('student',student,'学生卷.docx'),('teacher',teacher,'教师版.docx')):
        checks[key]=validate_download(raw,request.count,key=='teacher')
        target=directory/name
        if Path(raw).resolve()!=target.resolve():shutil.copyfile(raw,target)
        files[key]=str(target)
    receipt={**receipt,'导出方式':'学科网官网组卷下载','用户补充要求':request.requirements,'本地重新排版':False,'文件':checks,
             '生成时间':datetime.now(timezone.utc).isoformat()}
    atomic_json(directory/'官网导出记录.json',receipt);files['receipt']=str(directory/'官网导出记录.json')
    ordered={q['id']:q for q in questions}
    questions=[ordered[key] for key in validate_paper_ids(receipt['题号'],ordered)]
    source=[{'题号':i,'平台题号':q['id'],'题型':q['type'],'来源':q['source'],'原题链接':q['url'],
             '难度':q['difficulty'],'平台难度系数':q['coefficient'],'筛题理由':q.get('selection_reason','')} for i,q in enumerate(questions,1)]
    atomic_json(directory/'题目来源.json',source);files['sources_json']=str(directory/'题目来源.json')
    timing=f'考试时限{request.minutes}分钟' if request.time_limit else '不限制作答时长，用时为估计'
    lines=['# 题目来源','',f'官网原生导出，{request.count}题，{timing}。','',
           '| 题号 | 平台题号 | 难度 | 来源 |','|---|---|---|---|']
    for x in source:lines.append(f"| {x['题号']} | [{x['平台题号']}]({x['原题链接']}) | {x['难度']} | {x['来源']} |")
    (directory/'题目来源.md').write_text('\n'.join(lines),'utf-8');files['sources']=str(directory/'题目来源.md')
    atomic_json(directory/'课程范围.json',analysis);files['scope']=str(directory/'课程范围.json')
    atomic_json(directory/'核验摘要.json',{'题量':request.count,'仅使用候选原题':True,'官网组卷导出':True,
        '本地重新排版':False,'官方答案已取得':True,'说明':'官网组卷中心题号和原生Word已核对；作答时间为模型估计，未经过学生试做校准'})
    files['verification']=str(directory/'核验摘要.json')
    if analysis.get('precision_key'):
        atomic_json(directory/'教学匹配说明.json',{'组卷目标':analysis['blueprint'],'逐题及整卷检查':analysis['precision_report'],
            '说明':'原题与官方解析均经读取后由模型判断教学适配，教师应结合原始来源审阅；官网文档未在本地重排'})
        files['precision']=str(directory/'教学匹配说明.json')
    if request.reference_ids:
        atomic_json(directory/'参考资料使用说明.json',{'资料':analysis.get('references',[]),'模型使用说明':analysis.get('reference_usage',[]),
            '说明':'参考资料仅辅助筛选学科网原题，原件及完整提取正文未放入下载包。partial为真表示模型仅使用摘录。'})
        files['references']=str(directory/'参考资料使用说明.json')
    with zipfile.ZipFile(directory/'试卷与来源.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for raw in files.values():archive.write(raw,Path(raw).name)
    files['bundle']=str(directory/'试卷与来源.zip')
    return files


def paper_title(analysis,request):
    timing=f'，限时{request.minutes}分钟' if request.time_limit else ''
    return f"{str(analysis.get('title') or '课程')[:60]}专项训练（{request.difficulty}，{request.count}题{timing}）"


def download_key(questions,analysis,request):
    context={'request':request_dict(request),'title':paper_title(analysis,request),'questions':questions}
    if request.reference_ids:context['references_key']=analysis.get('references_key','')
    if analysis.get('precision_key'):context['precision_key']=analysis['precision_key']
    return fingerprint(context)


class DownloadMemo:
    def __init__(self,questions,analysis,request,directory):
        self.questions=questions;self.request=request;self.directory=Path(directory)
        self.title=paper_title(analysis,request)
        self.precision_key=analysis.get('precision_key','')
        self.key=download_key(questions,analysis,request)
        self.cache=config.HOME/'private'/'official-downloads'/self.directory.name
        self.cache.mkdir(parents=True,exist_ok=True)
        self.path=self.cache/'下载进度.json'
        self.state={'version':1,'key':self.key,'ids':[q['id'] for q in questions],'files':{}}
        try:
            previous=json.loads(self.path.read_text('utf-8'))
            if previous.get('version')==1 and previous.get('key')==self.key:self.state=previous
        except (OSError,ValueError,AttributeError):pass
        self.adopt_public()
    def target(self,teacher):return self.cache/('teacher.docx' if teacher else 'student.docx')
    def valid(self,teacher):
        mode='teacher' if teacher else 'student';record=self.state.get('files',{}).get(mode)
        if not isinstance(record,dict):return False
        try:
            validate_paper_ids(self.state['ids'],[q['id'] for q in self.questions])
            return validate_download(self.target(teacher),self.request.count,teacher)['SHA256']==record['SHA256']
        except (ValueError,OSError,KeyError,TypeError):return False
    def save(self):atomic_json(self.path,self.state)
    def remember(self,teacher,path,paper_id,ids):
        validate_paper_ids(ids,[q['id'] for q in self.questions])
        check=validate_download(path,self.request.count,teacher)
        self.state['ids']=list(map(str,ids))
        self.state['files']['teacher' if teacher else 'student']={**check,'paper_id':paper_id}
        self.save()
    def set_order(self,ids):
        validate_paper_ids(ids,[q['id'] for q in self.questions])
        if self.state['ids']!=ids:self.state['files']={}
        self.state['ids']=ids;self.save()
    def adopt_public(self):
        """兼容旧版的官网成品，只认可内容校验及原始哈希都通过的文件。"""
        try:
            receipt=json.loads((self.directory/'官网导出记录.json').read_text('utf-8'))
            if receipt.get('导出方式')!='学科网官网组卷下载' or receipt.get('本地重新排版') is not False:return
            if self.request.reference_ids and receipt.get('恢复校验键')!=self.key:return
            if self.precision_key and receipt.get('恢复校验键')!=self.key:return
            if '恢复校验键' in receipt and receipt['恢复校验键']!=self.key:return
            if receipt.get('用户补充要求','')!=self.request.requirements or receipt.get('试卷标题')!=self.title:return
            ids=receipt['题号'];validate_paper_ids(ids,[q['id'] for q in self.questions])
            for teacher,name in ((False,'学生卷.docx'),(True,'教师版.docx')):
                if self.valid(teacher):continue
                mode='teacher' if teacher else 'student';source=self.directory/name
                check=validate_download(source,self.request.count,teacher)
                if check['SHA256']!=receipt['文件'][mode]['SHA256']:continue
                if self.state['files'] and self.state['ids']!=ids:continue
                shutil.copyfile(source,self.target(teacher))
                self.remember(teacher,self.target(teacher),receipt.get('官网试卷编号'),ids)
        except (OSError,ValueError,KeyError,TypeError):pass
    def receipt(self):
        ids=self.state['ids'];validate_paper_ids(ids,[q['id'] for q in self.questions])
        records=self.state['files'].values()
        paper_id=next((item.get('paper_id') for item in records if item.get('paper_id')),None)
        return {'题号':ids,'官网试卷编号':paper_id,'官网组卷页面':ORIGIN+'/zujuan/',
                '试卷标题':self.title,'纸张':'A4','文件格式':'DOCX','试题篮原有题目保留':True,'恢复校验键':self.key}


def restore_official_paper(questions,analysis,request,directory,progress=lambda message:None):
    memo=DownloadMemo(questions,analysis,request,directory)
    if not all(memo.valid(teacher) for teacher in (False,True)):return None
    progress('已找到两份完整的官网文档，直接复用并打包，无需打开浏览器')
    return package_downloads(memo.target(False),memo.target(True),questions,analysis,request,directory,memo.receipt())


class DraftMemo:
    """在官网加题前记下操作范围，以识别中断后自己修改了一半的草稿。"""
    def __init__(self,ids,analysis):
        self.path=config.HOME/'private'/'official-current-draft.json'
        self.ids=list(ids)
        self.key=fingerprint({'ids':sorted(ids),'precision_key':analysis.get('precision_key','')})
        try:
            self.state=json.loads(self.path.read_text('utf-8'))
            if not isinstance(self.state,dict):self.state={}
        except (OSError,ValueError):self.state={}
    @staticmethod
    def id_set(value):
        if not isinstance(value,list) or any(not isinstance(key,str) or not key.isdigit() for key in value):return None
        if len(value)!=len(set(value)):return None
        return set(value)
    def owns(self,draft):
        actual=self.id_set(draft)
        if actual is None:return False
        if not actual or actual==set(self.ids) or actual==self.id_set(self.state.get('题号')):return True
        pending=self.state.get('pending')
        if not isinstance(pending,dict) or pending.get('key')!=self.key:return False
        base=self.id_set(pending.get('base_ids'));attempted=self.id_set(pending.get('attempted_ids'))
        target=self.id_set(pending.get('target_ids'))
        return (base is not None and attempted is not None and target==set(self.ids)
            and attempted<=target and base<=actual<=base|attempted)
    def require_owned(self,draft):
        if not self.owns(draft):
            raise NeedAction('needs_export_draft','官网组卷中心有另一份未完成草稿，请先在官网保存或处理该草稿，再继续本作业；本次未清空草稿')
    def begin(self,draft):
        self.require_owned(draft)
        self.state['pending']={'key':self.key,'target_ids':self.ids,'base_ids':list(draft),'attempted_ids':[]}
        atomic_json(self.path,self.state)
    def before_add(self,identity):
        if identity not in self.ids:raise ValueError('不能向官网草稿加入本次选题以外的题号')
        pending=self.state['pending']
        if identity not in pending['attempted_ids']:pending['attempted_ids'].append(identity)
        atomic_json(self.path,self.state)
    def finish(self,actual):
        validate_paper_ids(actual,self.ids)
        self.state={'题号':list(actual)};atomic_json(self.path,self.state)


class OfficialPaper:
    def __init__(self,context,progress):
        self.context=context;self.progress=progress;self.resource_errors={}
        listener=getattr(context,'on',None)
        if callable(listener):listener('page',self.watch_page)
        from .course_dom import DOMContext
        self.page=context.new_page(role='official-paper') if isinstance(context,DOMContext) else context.new_page()
        self.watch_page(self.page)
    def preserve(self):
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext):
            self.context.roles['official-paper']=self.page;self.context.preserve_pages(self.page)
            if self.context.failed_control:
                atomic_json(config.HOME/'private'/'dom-assistant'/('export-control-'+self.context.task+'.json'),self.context.failed_control)
    def set_title(self,title):
        control=self.page.locator('#pui_maintitle')
        self.wait_action(lambda:control.wait_for(state='visible',timeout=15000),
            '官网试卷标题控件未加载，尚未确认进入试卷编辑页')
        self.wait_action(lambda:control.fill(title),'官网试卷标题尚未填写成功')
        self.wait_action(lambda:control.press('Tab'),'官网试卷标题尚未完成保存')
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext) and control.input_value().strip()!=title.strip():
            raise NeedAction('official_export_failed','官网试卷标题未按要求填写成功，已保留选题；请继续原任务重试下载')
    def check_access(self,page):
        check_browser_access(self.context,page)
    def watch_page(self,page):
        if id(page) in self.resource_errors:return
        failures={};self.resource_errors[id(page)]=failures
        def response_state(response):
            parsed=urlsplit(response.url)
            if parsed.hostname!=urlsplit(ORIGIN).hostname or parsed.path not in ('/zujuan-api/base','/zujuan-api/user'):return
            if response.status>=400:failures[parsed.path]=response.status
            else:failures.pop(parsed.path,None)
        listener=getattr(page,'on',None)
        if callable(listener):listener('response',response_state)
    def check_resources(self,page):
        failures=self.resource_errors.get(id(page),{})
        if not failures:return
        codes=set(failures.values());description='、'.join(str(code) for code in sorted(codes))
        if codes.intersection({401,403,405,412,429}):
            raise NeedAction('needs_login','组卷网的登录或基础组件请求被拦截（HTTP '+description+'），试题篮尚未正常加载。请在专用登录窗口刷新并处理登录或安全验证，再重试下载；已选题目与复核结果已保留')
        raise NeedAction('needs_network','组卷网基础组件加载失败（HTTP '+description+'），请检查官网访问或稍后重试下载；已选题目与复核结果已保留')
    def wait_ready(self,page):
        self.wait_action(lambda:page.wait_for_function('() => !!window.ZujuanCom?.Paper?.GetQuesIDList',timeout=20000),
            '官网组卷组件未加载完成，请检查官网页面或网络后继续',page)
        self.check_access(page)
    def wait_action(self,action,message,page=None):
        """等待前及超时后均检查登录／验证，避免把可恢复状态显示为普通失败。"""
        from playwright.sync_api import TimeoutError as BrowserTimeout
        page=page or self.page
        self.check_access(page)
        self.check_resources(page)
        try:
            result=action();self.check_resources(page);return result
        except (BrowserTimeout,TimeoutError):
            self.check_access(page)
            self.check_resources(page)
            raise NeedAction('official_export_failed',message+'；已保留课程与选题，处理后继续此作业，无需重新选题') from None
    def paper_ids(self,page):
        return list(map(str,page.evaluate('() => window.ZujuanCom.Paper.GetQuesIDList()')))
    def add_question(self,page,identity):
        button=page.locator('#quesselect'+identity)
        self.wait_action(lambda:button.wait_for(timeout=15000),
            '官网原题页的“加入试题篮”按钮未加载或被遮挡，可能尚未完成登录或安全验证，也可能是官网页面变化',page)
        # The detail-page shell appears before its async launcher binds click
        # handlers. The launcher sets data-action when basket state is ready.
        self.wait_action(lambda:page.wait_for_function('''(id)=>{
            const button=document.querySelector('#quesselect'+id);
            return button && ((button.dataset.action==='addToExam' && button.classList.contains('addques'))
                || (button.dataset.action==='removeFromBag' && button.classList.contains('delques')));
        }''',arg=identity,timeout=20000),'官网试题篮按钮尚未完成初始化，请检查官网组件或验证状态',page)
        if button.get_attribute('data-action')=='removeFromBag':return
        button.click()
        self.wait_action(lambda:page.wait_for_function('''(id)=>{
            const button=document.querySelector('#quesselect'+id);
            return button?.dataset.action==='removeFromBag' && button.classList.contains('delques');
        }''',arg=identity,timeout=15000),'官网尚未确认题目已加入试题篮，请检查登录或验证状态',page)
    def frame(self,path):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            for frame in self.page.frames:
                if urlsplit(frame.url).path==path:
                    frame.locator('body').wait_for();return frame
            self.page.wait_for_timeout(100)
        self.check_access(self.page)
        raise NeedAction('official_export_failed','官网没有打开组卷操作窗口，请继续此作业重试')
    def select_download_option(self,frame,name,wanted):
        native=frame.locator(f'select[name="{name}"]')
        selector=frame.locator('.tk-selector').filter(has=native)
        def is_wanted(value,text):
            compact=re.sub(r'\s+','',text).lower()
            matched=(str(value).lower()==wanted.lower() or compact==wanted.lower())
            if wanted=='A4':matched=matched or (bool(re.match(r'^a4(?:[^a-z0-9]|$)',compact)) and not any(word in compact for word in ('横','landscape')))
            if wanted=='docx':matched=matched or '.docx' in compact
            return matched
        native_options=native.locator('option');current=native.input_value();native_values=[]
        for index in range(native_options.count()):
            option=native_options.nth(index);value=option.get_attribute('value');text=option.inner_text()
            native_values.append({'value':value,'text':text})
            if value==current and is_wanted(value,text):return
        if not native_options.count():
            # The live site's selector uses an empty hidden <select> as a
            # component store. Its DOM value is empty even when A4/DOCX is
            # selected; verify both the stored value and displayed choice.
            stored=native.get_attribute('data-prop-value') or native.get_attribute('value')
            displayed=selector.locator('.selector__current').inner_text()
            if is_wanted(stored,'') and is_wanted(None,displayed):return
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext):self.context.failed_control={'operation':'select-download-option','name':name,'wanted':wanted,'current':current,'native_options':native_values}
        selector.locator('.selector__current').click()
        items=selector.locator('.selector__items li')
        items.first.wait_for(state='visible',timeout=10000)
        options=[];matches=[]
        for index in range(items.count()):
            item=items.nth(index);value=item.get_attribute('value');text=item.inner_text().strip()
            options.append({'value':value,'text':text})
            if is_wanted(value,text):matches.append(index)
        if len(matches)!=1:
            from .course_dom import DOMContext
            if isinstance(self.context,DOMContext):self.context.failed_control={'operation':'select-download-option','name':name,'wanted':wanted,'options':options}
            raise NeedAction('official_export_failed','官网'+('纸张' if name=='papersize' else 'Word格式')+'选项与当前页面不一致，已保留选题并阻止错误格式下载')
        choice=options[matches[0]];items.nth(matches[0]).click()
        selected=native.input_value();native_options=native.locator('option');confirmed=False
        if not native_options.count():
            stored=native.get_attribute('data-prop-value') or native.get_attribute('value')
            displayed=selector.locator('.selector__current').inner_text()
            confirmed=is_wanted(stored,'') and is_wanted(None,displayed)
            selected=stored
        for index in range(native_options.count()):
            option=native_options.nth(index);value=option.get_attribute('value')
            if value==selected and is_wanted(value,option.inner_text()):confirmed=True;break
        if not confirmed or (choice['value'] is not None and selected!=choice['value']):
            raise NeedAction('official_export_failed','官网尚未确认'+wanted+'选项，已保留选题，请重试下载')
    def prepare(self,questions,analysis):
        page=self.page;ids=[q['id'] for q in questions]
        if urlsplit(page.url).path!='/zujuan/' or not page.locator('#pui_maintitle').is_visible():
            page.goto(ORIGIN+'/zujuan/',wait_until='load',timeout=45000)
        self.wait_ready(page)
        draft=self.paper_ids(page)
        ownership=DraftMemo(ids,analysis);ownership.require_owned(draft)
        if set(draft)==set(ids):
            self.progress('官网组卷草稿与本次题号一致，直接继续下载，不重复入篮组卷')
        else:
            ownership.begin(draft)
            for i,q in enumerate(questions,1):
                self.progress(f'正在将原题加入官网试题篮：{i}/{len(questions)}')
                ownership.before_add(q['id'])
                page.goto(q['url'],wait_until='load',timeout=45000);self.wait_ready(page)
                self.add_question(page,q['id'])
            ownership.require_owned(self.paper_ids(page))
            page.locator('[title="试题篮"]').click()
            page.locator('.mini-ques-checkbox').first.wait_for(timeout=15000)
            boxes=page.locator('.mini-ques-checkbox')
            for i in range(boxes.count()):
                box=boxes.nth(i);key=box.locator('input').get_attribute('value')
                selected='checked' in (box.get_attribute('class') or '').split()
                if selected!=(key in ids):
                    from .course_dom import DOMContext
                    if isinstance(self.context,DOMContext):
                        box.click(position={'x':7,'y':7})
                        # DOM-only transport verifies selection on the page;
                        # the resulting official paper IDs are checked below.
                        page.wait_for_function('aweBasketSelection',arg={'id':key,'wanted':key in ids},timeout=15000)
                    else:
                        with page.expect_response(lambda r:urlsplit(r.url).path=='/zujuan-api/sync_baskets',timeout=15000):box.click(position={'x':7,'y':7})
            actual=page.locator('.mini-ques-checkbox.checked input').evaluate_all('(es)=>es.map(e=>e.value)')
            validate_paper_ids(actual,ids)
            # 已知的本程序草稿才允许替换；其他草稿在上方暂停。
            with page.expect_popup(timeout=20000) as popup:
                page.locator('.goto-paper').click()
                dialog=page.get_by_role('dialog').filter(has_text='组卷中心有如下未完成的组卷草稿')
                try:dialog.wait_for(timeout=1500)
                except Exception:pass
                if dialog.count() and dialog.is_visible():dialog.get_by_role('button',name='确认',exact=True).click()
            self.page=popup.value;page=self.page
            page.wait_for_load_state('load');self.wait_ready(page)
        actual=validate_paper_ids(self.paper_ids(page),ids)
        ownership.finish(actual)
        return actual
    def download(self,questions,request,title,teacher,path,on_download=None):
        from playwright.sync_api import TimeoutError as BrowserTimeout
        try:return self._download(questions,request,title,teacher,path,on_download)
        except NeedAction as error:
            self.preserve()
            raise
        except (BrowserTimeout,TimeoutError):
            self.check_access(self.page);self.preserve()
            raise transient_export_error('官网下载弹窗或选项尚未加载完成，已保留官网页面和选题；可从断点恢复下载，无需重新找题') from None
        except ValueError as error:
            self.preserve()
            raise NeedAction('official_export_failed',str(error)+'；已阻止发布并保留选题，请继续原任务重试下载') from None
    def wait_free_download(self,button,timeout=15):
        # 官网先渲染价格，再异步读取会员权益。不能把初始价格当最终权益。
        end=time.monotonic()+timeout
        while True:
            label=button.inner_text()
            if '免费下载' in re.sub(r'\s+','',label):return
            if time.monotonic()>=end:break
            self.progress('正在等待官网确认会员下载权益；可停止并保留选题')
            time.sleep(.25)
        self.check_access(self.page)
        if any(word in label for word in ('付费','购买','支付','元','点数')):
            raise NeedAction('needs_export_permission','官网确认后仍未提供免费下载；本次未购买、未扣费，已保留官网下载窗口，请核对组卷网下载权益后继续')
        raise NeedAction('official_export_failed','官网尚未确认下载权益，已保留下载窗口和选题；请稍后继续原任务，无需重新找题')
    def select_download_radio(self,frame,key,timeout=15):
        control=frame.locator('#'+key);parent=control.locator('..')
        end=time.monotonic()+timeout
        while True:
            if 'radio--checked' in (parent.get_attribute('class') or '').split():
                # 官网组件用 checked 属性保存选择；不总同步已被标记为 dirty 的原生属性。
                if control.get_attribute('type')!='radio' or control.get_attribute('checked') is not None or control.is_checked():return
            if time.monotonic()>=end:
                from .course_dom import DOMContext
                if isinstance(self.context,DOMContext):self.context.failed_control={'operation':'select-download-radio','id':key}
                raise NeedAction('official_export_failed','官网尚未确认下载选项，已保留窗口；请继续原任务重试下载')
            label=parent.locator('.radio-label')
            (label if label.count() else parent).click()
            self.progress('正在确认官网下载选项；可停止并保留选题')
            time.sleep(.25)
    def select_download_checkbox(self,frame,key,wanted,timeout=15):
        control=frame.locator('#'+key)
        end=time.monotonic()+timeout
        while True:
            # The site's styled inputs can retain a dirty native checked
            # property while the component changes the checked attribute.
            classes=control.locator('..').get_attribute('class') or ''
            custom=not control.is_visible() and any('checkbox' in item for item in classes.split())
            selected=control.get_attribute('checked') is not None if custom else control.is_checked()
            if selected==wanted:return
            if time.monotonic()>=end:
                raise NeedAction('official_export_failed','官网尚未确认'+('包含解题解析' if key=='downParse' else '下载复选项')+'，已保留下载窗口')
            frame.locator(f'label[for="{key}"]').click()
            self.progress('正在确认官网下载复选项；可停止并保留选题')
            time.sleep(.25)
    def _download(self,questions,request,title,teacher,path,on_download=None):
        page=self.page
        validate_paper_ids(self.paper_ids(page),[q['id'] for q in questions])
        frame=next((frame for frame in page.frames if urlsplit(frame.url).path=='/dialog/downloadword'
            and frame.locator('[name="paperTitle"]').is_visible()),None)
        if frame is None:
            page.locator('[data-action="downloadPaper"]').click()
            frame=self.frame('/dialog/downloadword')
        # 权益确认也意味着异步下载表单已完成初始化，避免早填的选项被默认值覆盖。
        button=frame.locator('#btnDownloadPaper')
        self.wait_free_download(button)
        frame.locator('[name="paperTitle"]').fill(title)
        from .course_dom import DOMContext
        if isinstance(self.context,DOMContext) and frame.locator('[name="paperTitle"]').input_value()!=title:
            raise NeedAction('official_export_failed','官网下载窗口中的试卷标题未填写成功，已保留选题，请重试下载')
        for key in ('normal' if teacher else 'student','isNo','isShowOrigin-quesanwser' if teacher else 'notShowOrigin'):
            self.select_download_radio(frame,key)
        purpose=frame.locator('#tag3')
        if not purpose.is_checked():frame.locator('label[for="tag3"]').click()
        for name,value in (('papersize','A4'),('docversion','docx')):
            self.select_download_option(frame,name,value)
        self.wait_free_download(button)
        if 'radio--checked' not in (frame.locator('#isNo').locator('..').get_attribute('class') or ''):
            raise ValueError('官网未确认保留试题篮，已阻止下载')
        mode='normal' if teacher else 'student'
        if 'radio--checked' not in (frame.locator('#'+mode).locator('..').get_attribute('class') or ''):
            raise ValueError('官网未确认答案显示方式，已阻止下载')
        if teacher:
            # Confirm solutions last, after membership and other form options
            # have settled; never infer success from a single label click.
            self.select_download_checkbox(frame,'downExplainQrCode',False)
            self.select_download_checkbox(frame,'downParse',True)
        try:
            self.progress('官网下载设置已确认，正在等待浏览器保存'+('教师版' if teacher else '学生卷'))
            with page.expect_download(timeout=90000) as event:button.click()
            download=event.value
            if not download.suggested_filename.lower().endswith('.docx') or download.failure():
                raise ValueError('官网文档下载失败或格式不正确')
            temporary=Path(path).with_suffix('.part')
            download.save_as(temporary)
        except NeedAction:raise
        except Exception:
            self.check_access(page)
            raise transient_export_error('官网未完成Word下载，已保留课程和选题，可从下载断点恢复') from None
        validate_download(temporary,request.count,teacher)
        temporary.replace(path)
        paper_id=parse_qs(urlsplit(frame.url).query).get('paperId',['0'])[0]
        paper_id=paper_id if paper_id.isdigit() and int(paper_id)>0 else None
        actual=validate_paper_ids(self.paper_ids(page),[q['id'] for q in questions])
        if on_download is not None:on_download(path,paper_id,actual)
        # 官网下载后可能保留表单且不提供文字“关闭”链接。复用该表单下载另一版。
        validate_paper_ids(self.paper_ids(page),[q['id'] for q in questions])
        return paper_id


def export_official_paper(context,questions,analysis,request,directory,progress=lambda message:None):
    restored=restore_official_paper(questions,analysis,request,directory,progress)
    if restored is not None:return restored
    memo=DownloadMemo(questions,analysis,request,directory)
    browser=OfficialPaper(context,progress)
    from playwright.sync_api import TimeoutError as BrowserTimeout
    try:
        ids=browser.prepare(questions,analysis)
        browser.set_title(memo.title)
    except NeedAction as error:
        if error.status in ('official_export_failed','needs_network'):browser.preserve()
        raise
    except (BrowserTimeout,TimeoutError):
        browser.check_access(browser.page)
        browser.preserve()
        raise transient_export_error('官网组卷操作等待超时，已保留课程与选题，可从断点恢复') from None
    memo.set_order(ids)
    title=memo.title
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    for teacher in (False,True):
        if memo.valid(teacher):
            progress('复用已下载的官网'+('教师版' if teacher else '学生卷')+'，不重复下载')
            continue
        progress('正在从官网下载'+('教师版（卷尾答案及解析）' if teacher else '学生卷（不显示答案）'))
        browser.download(questions,request,title,teacher,memo.target(teacher),
            on_download=lambda path,paper_id,actual,teacher=teacher:memo.remember(teacher,path,paper_id,actual))
    return package_downloads(memo.target(False),memo.target(True),questions,analysis,request,directory,memo.receipt())
