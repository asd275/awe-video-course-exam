"""自动组卷共用的数据校验和持久化状态。"""
from __future__ import annotations
import json
import math
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

DIFFICULTIES={'简单':'容易','容易':'容易','中等':'适中','适中':'适中','困难':'困难','较难':'困难'}
BILI_HOSTS={'bilibili.com','www.bilibili.com','m.bilibili.com','b23.tv','bili2233.cn','bili22.cn','bili23.cn','bili33.cn'}

class NeedAction(RuntimeError):
    def __init__(self,status,message):super().__init__(message);self.status=status


def process_alive(pid):
    if not isinstance(pid,int) or pid<=0:return False
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:return False
        try:
            code=wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle,ctypes.byref(code))) and code.value==259
        finally:kernel.CloseHandle(handle)
    try:os.kill(pid,0);return True
    except OSError:return False


def acquire_lease(path):
    """取得系统文件锁；返回的文件必须保留到作业结束，进程退出时系统自动释放。"""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    descriptor=os.open(str(path),os.O_CREAT|os.O_RDWR,0o600)
    handle=os.fdopen(descriptor,'r+b')
    try:
        # Both Windows byte locks and flock can lock an empty file. Writing
        # before locking races with another opener and can fail again on close.
        handle.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        handle.close();return None
    return handle

def shared_url(value):
    match=re.search(r'https?://[^\s<>【】]+',str(value).replace('\\:',':'))
    if not match:raise ValueError('请输入B站课程链接')
    url=match.group().rstrip('。，；,;）)')
    parsed=urlsplit(url)
    if parsed.hostname not in BILI_HOSTS or parsed.username or parsed.port not in (None,80,443):
        raise ValueError('只接受B站视频或官方分享链接')
    return url

@dataclass
class CourseRequest:
    url:str
    difficulty:str='适中'
    count:int=15
    minutes:int=40
    requirements:str=''
    reference_ids:list[str]=field(default_factory=list)
    reference_purposes:dict[str,str]=field(default_factory=dict)
    question_types:list[str]=field(default_factory=list)
    scope_topics:list[str]=field(default_factory=list)
    excluded_topics:list[str]=field(default_factory=list)
    time_limit:bool=True
    student_level:str='standard'

    @classmethod
    def from_dict(cls,value):
        difficulty=DIFFICULTIES.get(value.get('difficulty','中等'))
        if not difficulty:raise ValueError('难度请选择简单、中等或困难')
        requirements=value.get('requirements','')
        if not isinstance(requirements,str) or len(requirements)>2000:
            raise ValueError('补充要求须为不超过2000字的文字')
        requirements=requirements.strip()
        references=value.get('reference_ids',[])
        if not isinstance(references,list) or len(references)>5 or any(not isinstance(x,str) or not re.fullmatch('[0-9a-f]{32}',x) for x in references) or len(set(references))!=len(references):
            raise ValueError('参考资料最多5份，编号须有效且不能重复')
        purposes=value.get('reference_purposes',{})
        if not isinstance(purposes,dict) or set(purposes)-set(references) or any(x not in ('teaching','requirements','sample') for x in purposes.values()):
            raise ValueError('请为已选资料设置有效用途')
        def texts(key,maximum):
            items=value.get(key,[])
            if not isinstance(items,list) or len(items)>maximum or any(not isinstance(x,str) or not 1<=len(x.strip())<=80 for x in items):
                raise ValueError({'question_types':'题型','scope_topics':'课程范围','excluded_topics':'排除知识'}[key]+'选项无效，请重新选择')
            return list(dict.fromkeys(x.strip() for x in items))
        types=texts('question_types',10);topics=texts('scope_topics',60);excluded=texts('excluded_topics',60)
        limited=value.get('time_limit',True)
        if not isinstance(limited,bool):raise ValueError('时长限制必须为布尔值')
        level=value.get('student_level','standard')
        if level not in ('foundation','standard','advanced'):raise ValueError('学生基础选项无效')
        def number(key,default,maximum):
            n=value.get(key,default)
            if isinstance(n,bool) or not isinstance(n,int) or not 1<=n<=maximum:
                raise ValueError(f"{'题数' if key=='count' else '最长用时'}必须为1到{maximum}之间的整数")
            return n
        return cls(shared_url(value.get('url','')),difficulty,number('count',15,60),number('minutes',40,180),requirements,list(references),dict(purposes),types,topics,excluded,limited,level)


def request_dict(request):
    """未上传资料时保持旧作业缓存键一致。"""
    value=asdict(request)
    if not value['reference_ids']:value.pop('reference_ids')
    # Preserve cache keys for jobs created before the guided workflow.
    for key in ('reference_purposes','question_types','scope_topics','excluded_topics'):
        if not value[key]:value.pop(key)
    if value['time_limit']:value.pop('time_limit')
    if value['student_level']=='standard':value.pop('student_level')
    return value

def validate_selection(ids,candidates,count,difficulty):
    if not isinstance(ids,list) or len(ids)!=count or len(set(map(str,ids)))!=count:
        raise ValueError('题量不足或题号重复，不能生成正式试卷')
    pool={str(q['id']):q for q in candidates}
    selected=[]
    for identity in ids:
        if not isinstance(identity,str) or identity not in pool:raise ValueError('模型返回了候选范围之外的题号')
        q=pool[identity]
        if q.get('difficulty')!=difficulty:raise ValueError('题目难度与要求不一致')
        parsed=urlsplit(q.get('url',''))
        if parsed.hostname!='zujuan.xkw.com' or not re.fullmatch(r'/\d+q'+re.escape(identity)+r'\.html',parsed.path):
            raise ValueError('缺少可核对的原题来源链接')
        if not q.get('source') or not q.get('body_html') or not q.get('answer_html'):
            raise ValueError('题目缺少题干、来源或官方答案')
        from bs4 import BeautifulSoup
        if q.get('answer_verified') is not True:
            raise ValueError('官方答案尚未通过内容核验')
        for fragment in [q['body_html'],q['answer_html']]:
            parsed_fragment=BeautifulSoup(fragment,'html.parser')
            if not parsed_fragment.get_text(strip=True) and not parsed_fragment.find('img'):
                raise ValueError('题干或官方答案内容为空')
            for im in parsed_fragment.find_all('img'):
                key=im.get('src','');path=q.get('media',{}).get(key)
                if not path or not Path(path).is_file():raise ValueError('题目公式或配图缺失')
        selected.append(q)
    return selected

def atomic_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf-8');temp.replace(path)

class JobStore:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.active=set();self.processing_runs={}

    def directory(self,identity):
        if not re.fullmatch(r'[0-9a-f]{12}',identity):raise ValueError('作业编号无效')
        return self.root/identity

    def create(self,request):
        identity=uuid.uuid4().hex[:12]
        value={'id':identity,'request':asdict(request),'status':'created','stage':'等待运行',
               'message':'','files':{},'processing_seconds':0.0,'processing_time_complete':True,
               'updated_at':datetime.now(timezone.utc).isoformat()}
        atomic_json(self.directory(identity)/'job.json',value)
        return value

    def get(self,identity):
        with self.lock:
            value=json.loads((self.directory(identity)/'job.json').read_text('utf-8'))
            owner=value.get('owner_pid')
            running_elsewhere=owner!=os.getpid() and process_alive(owner)
            if value['status'] in ('queued','running') and identity not in self.active and not running_elsewhere:
                value['status']='interrupted';value['message']='上次运行已中断，可以继续'
                if 'processing_seconds' in value:value['processing_time_complete']=False
            return value

    def begin_processing(self,identity):
        """单调时钟只统计worker实际执行的区间；每次状态保存均落盘累计值。"""
        with self.lock:
            if identity in self.processing_runs:return self.get(identity)
            value=self.get(identity);elapsed=value.get('processing_seconds')
            recorded=type(elapsed) in (int,float) and math.isfinite(elapsed) and elapsed>=0
            self.processing_runs[identity]=(time.monotonic(),elapsed if recorded else 0.0)
            return self.update(identity,status='running',completed_at=None,
                processing_time_complete=recorded and value.get('processing_time_complete') is True)

    def update(self,identity,**changes):
        with self.lock:
            value=self.get(identity);value.update(changes)
            timer=self.processing_runs.get(identity)
            if timer:
                started,previous=timer
                value['processing_seconds']=previous+max(0,time.monotonic()-started)
                if 'status' in changes and changes['status'] not in ('queued','running'):
                    self.processing_runs.pop(identity,None)
            if changes.get('status')=='completed':
                value['completed_at']=datetime.now(timezone.utc).isoformat()
            if changes.get('status') in ('queued','running'):
                self.active.add(identity);value['owner_pid']=os.getpid()
            elif 'status' in changes:self.active.discard(identity)
            value['updated_at']=datetime.now(timezone.utc).isoformat()
            atomic_json(self.directory(identity)/'job.json',value)
            return value

    def recent(self):
        return [self.get(p.parent.name) for p in sorted(self.root.glob('*/job.json'),key=lambda x:x.stat().st_mtime,reverse=True)[:20]]
