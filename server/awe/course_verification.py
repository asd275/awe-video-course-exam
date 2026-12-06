"""等待用户人工验证后自动恢复任务；仅观察页面，不操作验证码。"""
from __future__ import annotations
import threading
from .course_core import NeedAction


class VerificationMonitor:
    def __init__(self,manager,interval=3,inspect=None,connected=None,cooldown=None):
        self.manager=manager;self.interval=interval;self.inspect=inspect;self.connected=connected
        self.cooldown=cooldown
        self.pending={};self.closed=False
    def cancel(self,identity):
        event=self.pending.pop(identity,None)
        if event:event.set()
    def close(self):
        with self.manager.lock:
            self.closed=True
            for event in self.pending.values():event.set()
            self.pending.clear()
    def start(self,identity):
        with self.manager.lock:
            if self.closed or identity in self.pending:return
            job=self.manager.store.get(identity)
            if job['status']!='needs_manual_verification' or not job.get('auto_verification_resume'):return
            event=threading.Event();self.pending[identity]=event
            threading.Thread(target=self.watch,args=(identity,event),daemon=True,name='verification-'+identity).start()
    def watch(self,identity,event):
        from .course_assistant import verification_state,status
        from .course_chrome import preference
        inspect=self.inspect or verification_state
        connected=self.connected or (lambda:preference()=='assistant' and status()['status']=='ready')
        previous=None
        try:
            while not event.wait(self.interval):
                with self.manager.lock:
                    job=self.manager.store.get(identity)
                    if self.closed or self.pending.get(identity) is not event or job['status']!='needs_manual_verification' or not job.get('auto_verification_resume') or job.get('stop_requested'):return
                    # A task can be edited/continued from another entry point.
                    # Do not inspect a tab while any worker is using the bank.
                    busy=bool(self.manager.store.active)
                if busy or not connected():previous=None;continue
                try:value=inspect(identity)
                except (NeedAction,TimeoutError,OSError,ValueError):previous=None;continue
                confirmed=(value.get('checkpoint') and value.get('page_open') and value.get('readable') and value.get('normal_content',0)>0
                    and not value.get('login_required') and not value.get('verification_signals') and value.get('visible_verification')==0 and value.get('bank_page',False))
                current=value.get('revision') if confirmed else None
                if not current or current!=previous:previous=current;continue
                from .course_access import SiteAccess
                if self.inspect is None:SiteAccess().verified(identity,current)
                remaining=self.cooldown() if self.cooldown else SiteAccess().remaining() if self.inspect is None else 0
                if remaining>0:
                    with self.manager.lock:
                        waiting=self.manager.store.get(identity)
                        if waiting['status']=='needs_manual_verification' and waiting.get('auto_verification_resume') and not event.is_set():
                            self.manager.store.update(identity,verification_phase='cooldown',
                                message='已检测到官网验证通过。为减少再次触发访问验证，等待'+str(max(1,int(remaining)))+'秒后自动继续；无需再次验证，可停止并保留进度。')
                    continue
                with self.manager.lock:
                    job=self.manager.store.get(identity)
                    if self.closed or event.is_set() or self.pending.get(identity) is not event or job['status']!='needs_manual_verification' or not job.get('auto_verification_resume') or job.get('stop_requested'):return
                    if self.manager.store.active:previous=None;continue
                    self.pending.pop(identity,None)
                    self.manager.store.update(identity,verification_phase=None)
                    # All existing leases and resume guards remain authoritative.
                    try:
                        result=self.manager.resume(identity)
                        if result['status']=='needs_manual_verification':
                            previous=None;self.pending[identity]=event;continue
                    except NeedAction:
                        previous=None
                        if not self.closed and not event.is_set():self.pending[identity]=event
                        continue
                    return
        finally:
            with self.manager.lock:
                if self.pending.get(identity) is event:self.pending.pop(identity,None)
