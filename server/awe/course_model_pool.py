"""模型请求共用的有界入口；核验线程不能各自再扩张并发。"""
from __future__ import annotations

import threading
import time
from .course_core import NeedAction

DEFAULT_REVIEW_WORKERS=2
MAX_MODEL_REQUESTS=4


def review_worker_limit(value):
    if type(value) is not int or not 1<=value<=MAX_MODEL_REQUESTS:
        raise ValueError('核验并发须为1到4之间的整数')
    return value


class ModelRequestPool:
    """All clients in this service share four slots and one cooldown.

    Active leases retain their requested ceiling, so changing configuration
    cannot expand the ceiling of a still-running, older task.
    """
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.condition=threading.Condition()
        self.active={};self.not_before=0.;self.adaptive_limit=MAX_MODEL_REQUESTS
        self.successes=0;self.peak_active=0

    def effective_limit(self,requested):
        with self.condition:
            return min(requested,self.adaptive_limit,*self.active.values())

    def acquire(self,requested,cancel=None):
        requested=review_worker_limit(requested);started=self.clock()
        with self.condition:
            while True:
                if cancel is not None and cancel.is_set():
                    raise NeedAction('task_paused','已停止新增模型请求，正在保存已完成核验')
                remaining=self.not_before-self.clock()
                if remaining<=0 and len(self.active)<self.effective_limit(requested):
                    ticket=object();self.active[ticket]=requested
                    self.peak_active=max(self.peak_active,len(self.active))
                    return ticket,max(0,self.clock()-started)
                self.condition.wait(timeout=min(.1,max(.01,remaining)) if remaining>0 else .1)

    def release(self,ticket,*,backoff=None,success=False):
        with self.condition:
            requested=self.active.pop(ticket,MAX_MODEL_REQUESTS)
            if backoff is not None:
                effective=min(requested,self.adaptive_limit,*self.active.values())
                self.adaptive_limit=max(1,effective-1);self.successes=0
                self.not_before=max(self.not_before,self.clock()+max(0,backoff))
            elif success:
                self.successes+=1
                if self.successes>=8:
                    self.adaptive_limit=min(MAX_MODEL_REQUESTS,self.adaptive_limit+1);self.successes=0
            self.condition.notify_all()


REQUEST_POOL=ModelRequestPool()
