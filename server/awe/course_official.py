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
from .course_bank import ORIGIN,check_page
from .course_resume import fingerprint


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
    lines=['# 题目来源','',f'官网原生导出，{request.count}题，考试时限{request.minutes}分钟。','',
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
    return f"{str(analysis.get('title') or '课程')[:60]}专项训练（{request.difficulty}，{request.count}题，限时{request.minutes}分钟）"


class DownloadMemo:
    def __init__(self,questions,analysis,request,directory):
        self.questions=questions;self.request=request;self.directory=Path(directory)
        self.title=paper_title(analysis,request)
        self.precision_key=analysis.get('precision_key','')
        context={'request':request_dict(request),'title':self.title,'questions':questions}
        if request.reference_ids:context['references_key']=analysis.get('references_key','')
        if analysis.get('precision_key'):context['precision_key']=analysis['precision_key']
        self.key=fingerprint(context)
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


class OfficialPaper:
    def __init__(self,context,progress):
        self.context=context;self.page=context.new_page();self.progress=progress
    def wait_ready(self,page):
        self.wait_action(lambda:page.wait_for_function('() => !!window.ZujuanCom?.Paper?.GetQuesIDList',timeout=20000),
            '官网组卷组件未加载完成，请检查官网页面或网络后继续',page)
        check_page(page)
    def wait_action(self,action,message,page=None):
        """等待前及超时后均检查登录／验证，避免把可恢复状态显示为普通失败。"""
        from playwright.sync_api import TimeoutError as BrowserTimeout
        page=page or self.page
        check_page(page)
        try:return action()
        except (BrowserTimeout,TimeoutError):
            check_page(page)
            raise NeedAction('official_export_failed',message+'；已保留课程与选题，处理后继续此作业，无需重新选题') from None
    def paper_ids(self,page):
        return list(map(str,page.evaluate('() => window.ZujuanCom.Paper.GetQuesIDList()')))
    def frame(self,path):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            for frame in self.page.frames:
                if urlsplit(frame.url).path==path:
                    frame.locator('body').wait_for();return frame
            self.page.wait_for_timeout(100)
        check_page(self.page)
        raise NeedAction('official_export_failed','官网没有打开组卷操作窗口，请继续此作业重试')
    def prepare(self,questions,analysis):
        page=self.page;ids=[q['id'] for q in questions]
        page.goto(ORIGIN+'/zujuan/',wait_until='load',timeout=45000);self.wait_ready(page)
        draft=self.paper_ids(page)
        owned=config.HOME/'private'/'official-current-draft.json'
        known=json.loads(owned.read_text('utf-8')) if owned.exists() else {}
        if draft and set(draft)!=set(ids) and set(draft)!=set(known.get('题号',[])):
            raise NeedAction('needs_export_draft','官网组卷中心有另一份未完成草稿，请先在官网保存或处理该草稿，再继续本作业；本次未清空草稿')
        if set(draft)==set(ids):
            self.progress('官网组卷草稿与本次题号一致，直接继续下载，不重复入篮组卷')
        else:
            for i,q in enumerate(questions,1):
                self.progress(f'正在将原题加入官网试题篮：{i}/{len(questions)}')
                page.goto(q['url'],wait_until='load',timeout=45000);self.wait_ready(page)
                button=page.locator('#quesselect'+q['id'])
                self.wait_action(lambda:button.wait_for(timeout=15000),
                    '官网原题页的“加入试题篮”按钮未加载或被遮挡，可能尚未完成登录或安全验证，也可能是官网页面变化')
                if 'addques' in (button.get_attribute('class') or '').split():
                    button.click()
                    self.wait_action(lambda:page.wait_for_function('(id)=>document.querySelector("#quesselect"+id)?.classList.contains("delques") || !document.querySelector("#quesselect"+id)?.classList.contains("addques")',arg=q['id'],timeout=15000),
                        '官网尚未确认题目已加入试题篮，请检查登录或验证状态')
            page.locator('[title="试题篮"]').click()
            page.locator('.mini-ques-checkbox').first.wait_for(timeout=15000)
            boxes=page.locator('.mini-ques-checkbox')
            for i in range(boxes.count()):
                box=boxes.nth(i);key=box.locator('input').get_attribute('value')
                selected='checked' in (box.get_attribute('class') or '').split()
                if selected!=(key in ids):
                    with page.expect_response(lambda r:urlsplit(r.url).path=='/zujuan-api/sync_baskets',timeout=15000):
                        box.click(position={'x':7,'y':7})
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
        atomic_json(owned,{'题号':actual})
        return actual
    def download(self,questions,request,title,teacher,path,on_download=None):
        page=self.page
        validate_paper_ids(self.paper_ids(page),[q['id'] for q in questions])
        page.locator('[data-action="downloadPaper"]').click()
        frame=self.frame('/dialog/downloadword')
        frame.locator('[name="paperTitle"]').fill(title)
        for key in ('normal' if teacher else 'student','isNo','isShowOrigin-quesanwser' if teacher else 'notShowOrigin'):
            frame.locator('#'+key).locator('..').click()
        for key,wanted in ((('downParse',True),('downExplainQrCode',False)) if teacher else ()):
            control=frame.locator('#'+key)
            if control.is_checked()!=wanted:frame.locator(f'label[for="{key}"]').click()
        purpose=frame.locator('#tag3')
        if not purpose.is_checked():frame.locator('label[for="tag3"]').click()
        for name,value in (('papersize','A4'),('docversion','docx')):
            selector=frame.locator('.tk-selector').filter(has=frame.locator(f'select[name="{name}"]'))
            selector.locator('.selector__current').click()
            selector.locator(f'.selector__items li[value="{value}"]').click()
        button=frame.locator('#btnDownloadPaper')
        if '免费下载' not in button.inner_text():
            raise NeedAction('needs_export_permission','官网当前未提供会员免费下载；本次未购买、未扣费，已保留选题，需核对组卷网下载权益后继续')
        if 'radio--checked' not in (frame.locator('#isNo').locator('..').get_attribute('class') or ''):
            raise ValueError('官网未确认保留试题篮，已阻止下载')
        mode='normal' if teacher else 'student'
        if 'radio--checked' not in (frame.locator('#'+mode).locator('..').get_attribute('class') or ''):
            raise ValueError('官网未确认答案显示方式，已阻止下载')
        try:
            with page.expect_download(timeout=90000) as event:button.click()
            download=event.value
            if not download.suggested_filename.lower().endswith('.docx') or download.failure():
                raise ValueError('官网文档下载失败或格式不正确')
            temporary=Path(path).with_suffix('.part')
            download.save_as(temporary)
        except NeedAction:raise
        except Exception:
            check_page(page)
            raise NeedAction('official_export_failed','官网未完成Word下载，已保留课程和选题；请检查官网后继续本作业') from None
        validate_download(temporary,request.count,teacher)
        temporary.replace(path)
        paper_id=parse_qs(urlsplit(frame.url).query).get('paperId',['0'])[0]
        paper_id=paper_id if paper_id.isdigit() and int(paper_id)>0 else None
        actual=validate_paper_ids(self.paper_ids(page),[q['id'] for q in questions])
        if on_download is not None:on_download(path,paper_id,actual)
        frame.get_by_role('link',name='关闭',exact=True).click()
        validate_paper_ids(self.paper_ids(page),[q['id'] for q in questions])
        return paper_id


def export_official_paper(context,questions,analysis,request,directory,progress=lambda message:None):
    restored=restore_official_paper(questions,analysis,request,directory,progress)
    if restored is not None:return restored
    memo=DownloadMemo(questions,analysis,request,directory)
    browser=OfficialPaper(context,progress)
    from playwright.sync_api import TimeoutError as BrowserTimeout
    try:ids=browser.prepare(questions,analysis)
    except (BrowserTimeout,TimeoutError):
        check_page(browser.page)
        raise NeedAction('official_export_failed','官网组卷操作等待超时，已保留课程与选题；请检查官网页面是否需要登录、安全验证或等待加载，然后继续此作业') from None
    memo.set_order(ids)
    title=memo.title
    browser.page.locator('#pui_maintitle').fill(title)
    browser.page.locator('#pui_maintitle').press('Tab')
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    for teacher in (False,True):
        if memo.valid(teacher):
            progress('复用已下载的官网'+('教师版' if teacher else '学生卷')+'，不重复下载')
            continue
        progress('正在从官网下载'+('教师版（卷尾答案及解析）' if teacher else '学生卷（不显示答案）'))
        browser.download(questions,request,title,teacher,memo.target(teacher),
            on_download=lambda path,paper_id,actual,teacher=teacher:memo.remember(teacher,path,paper_id,actual))
    return package_downloads(memo.target(False),memo.target(True),questions,analysis,request,directory,memo.receipt())
