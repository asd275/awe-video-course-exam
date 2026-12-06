"""有限并发核验：工作线程只计算，所有状态由调用线程提交。"""
from __future__ import annotations

import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from dataclasses import dataclass,field
from .course_core import NeedAction
from .course_precision import validate_fit
from .course_model_pool import MAX_MODEL_REQUESTS,review_worker_limit


@dataclass
class ReviewResult:
    fits:dict=field(default_factory=dict)
    drafts:dict=field(default_factory=dict)
    error:Exception|None=None
    calls:int=0
    seconds:float=0
    request_metrics:dict=field(default_factory=dict)


def review_batch(model,blueprint,questions,request,references,drafts,cancel):
    """A worker has no browser, store, memo, or progress callback."""
    result=ReviewResult();started=time.monotonic()
    if callable(getattr(type(model),'effective_review_concurrency',None)):model.cancel=cancel
    expected={q['id']:q for q in questions}
    result.drafts=copy.deepcopy(drafts)
    try:
        for attempt in range(3):
            if cancel.is_set():break
            missing=[q for q in questions if q['id'] not in result.fits]
            if not missing:break
            correction={q['id']:result.drafts[q['id']] for q in missing if q['id'] in result.drafts}
            plan={**blueprint,'review_feedback':{key:item.get('validation_error','') for key,item in correction.items()},
                'review_drafts':{key:item.get('value') for key,item in correction.items() if item.get('value') is not None}}
            result.calls+=1
            try:values=model.assess_questions(plan,missing,request,references)
            except NeedAction as error:
                if error.status!='selection_invalid':raise
                message=str(error)
                for q in missing:result.drafts[q['id']]={'value':result.drafts.get(q['id'],{}).get('value'),'validation_error':message}
                if attempt==2:raise
                continue
            ids={q['id'] for q in missing}
            if (not isinstance(values,list) or len(values)!=len(ids) or
                any(not isinstance(value,dict) or not isinstance(value.get('id'),str) for value in values) or
                {value['id'] for value in values}!=ids):
                message='模型逐题核验题号不完整或重复，请为每个输入题号且仅为该题号返回一次结论'
                for q in missing:result.drafts[q['id']]={'value':None,'validation_error':message}
                if attempt==2:raise NeedAction('selection_invalid',message+'；已有核验结果已保留')
                continue
            errors=[]
            for value in values:
                q=expected[value['id']];record={'value':value,'validation_error':''};result.drafts[q['id']]=record
                try:result.fits[q['id']]=validate_fit(value,q,blueprint)
                except ValueError as error:
                    record['validation_error']='题号'+q['id']+'：'+str(error);errors.append(record['validation_error'])
            if not errors:break
            if attempt==2:raise NeedAction('selection_invalid','逐题核验未通过证据与方法校验：'+errors[0]+'；已保存核验结论与出错题草稿，重试只补尚未通过的题')
    except Exception as error:result.error=error
    finally:
        result.seconds=time.monotonic()-started
        metrics=getattr(model,'request_metrics',None)
        if isinstance(metrics,dict):result.request_metrics=dict(metrics)
    return result


class ReviewWorkers:
    """Bounded submitted batches; every real client uses the shared request pool."""
    def __init__(self,model,commit,check,workers=2,observe=lambda value:None):
        self.model=model;self.commit=commit;self.check=check;self.observe=observe
        self.workers=review_worker_limit(workers);self.pool=ThreadPoolExecutor(max_workers=self.workers,thread_name_prefix='question-review')
        self.pending={};self.cancel=threading.Event();self.closed=False
        self.started=time.monotonic()
        self.metrics={'workers':self.workers,'request_ceiling':MAX_MODEL_REQUESTS,'effective_workers':self.workers,
            'peak_inflight':0,'batches':0,'model_calls':0,'worker_seconds':0.0,'elapsed_seconds':0.,
            'queue_wait_seconds':0.,'http_requests':0,'http_retries':0,'rate_limits':0,'timeouts':0,
            'request_wait_seconds':0.,'api_seconds':0.,'prompt_tokens':0,'completion_tokens':0,
            'total_tokens':0,'prompt_cache_hit_tokens':0,'prompt_cache_miss_tokens':0,'usage_responses':0,'model':type(model).__name__}

    def notify(self):
        self.metrics['elapsed_seconds']=time.monotonic()-self.started
        if callable(getattr(type(self.model),'effective_review_concurrency',None)):
            self.metrics['effective_workers']=self.model.effective_review_concurrency()
        self.observe(dict(self.metrics))

    def submit(self,plan,questions,request,references,drafts):
        self.collect(False)
        waited=time.monotonic()
        while len(self.pending)>=self.workers:self.collect(True)
        self.metrics['queue_wait_seconds']+=time.monotonic()-waited
        self.check()
        inputs=copy.deepcopy((plan,questions,request,references,drafts))
        # A separate client may share immutable provider settings, never task state.
        client=self.model.review_client() if callable(getattr(type(self.model),'review_client',None)) else self.model
        future=self.pool.submit(review_batch,client,*inputs,self.cancel)
        self.pending[future]=inputs[1]
        self.metrics['batches']+=1;self.metrics['peak_inflight']=max(self.metrics['peak_inflight'],len(self.pending))
        self.notify()

    def collect(self,block=False,checking=True):
        if checking:self.check()
        if not self.pending:return
        ready=[future for future in self.pending if future.done()]
        while not ready and block:
            wait(self.pending,timeout=.1,return_when=FIRST_COMPLETED)
            if checking:self.check()
            ready=[future for future in self.pending if future.done()]
        error=None
        for future in ready:
            questions=self.pending.pop(future)
            if future.cancelled():continue
            result=future.result()
            self.metrics['model_calls']+=result.calls;self.metrics['worker_seconds']+=result.seconds
            for name in result.request_metrics:
                if name in self.metrics:self.metrics[name]+=result.request_metrics[name]
            self.commit(questions,result)
            if result.error is not None:error=error or result.error
        self.notify()
        if error:raise error

    def finish(self):
        while self.pending:self.collect(True)

    def __enter__(self):return self

    def __exit__(self,kind,value,traceback):
        if kind is not None:self.cancel.set()
        try:
            # Preserve results of already-issued calls on a source/read failure.
            # Cancellation prevents correction calls; workers never write later.
            while self.pending:
                try:self.collect(True,checking=False)
                except Exception:
                    if kind is None:raise
        finally:
            self.cancel.set();self.pool.shutdown(wait=True,cancel_futures=True);self.closed=True
        return False
