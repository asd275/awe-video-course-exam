"""用户确认后的有限自动执行；不放宽题量、教学范围或成品检查。"""
from __future__ import annotations

import time
from .course_core import NeedAction


DEFAULT_POLICY={'version':1,'enabled':True,'max_rounds':3,'max_candidates':240,
                'max_seconds':2700,'max_recoveries':2,'flexible_allocation':False}


def execution_policy(value=None):
    if value is None:return None  # Old jobs and callers keep their original contract.
    if not isinstance(value,dict) or set(value)-{'enabled','flexible_allocation'}:
        raise ValueError('自动执行设置无效')
    if any(not isinstance(item,bool) for item in value.values()):raise ValueError('自动执行选项须为布尔值')
    return {**DEFAULT_POLICY,**value,'enabled':value.get('enabled',False)}


def policy_for(job):
    policy=job.get('execution_policy')
    return policy if isinstance(policy,dict) and policy.get('version')==1 and policy.get('enabled') is True else None


def used_seconds(store,identity,job):
    seconds=job.get('processing_seconds',0)
    with store.lock:
        timer=store.processing_runs.get(identity)
        if timer:seconds=timer[1]+max(0,time.monotonic()-timer[0])
    return max(0,seconds-job.get('execution_baseline_seconds',0))


def check_budget(manager,identity,job):
    policy=policy_for(job)
    if policy and used_seconds(manager.store,identity,job)>=policy['max_seconds']:
        raise NeedAction('execution_budget_reached','已达到本次自动运行45分钟预算，已保存进度；请查看缺口后决定是否调整要求。')


def full_coverage_offer(job,root):
    """Only an explicitly permitted redistribution, with every active goal covered."""
    policy=policy_for(job)
    if not policy or not policy['flexible_allocation'] or job.get('quota_locked'):return None
    from .course_existing import existing_plan
    plan=existing_plan(job,root)
    if plan['count']!=job['request']['count']:return None
    actual={goal['id']:goal['target_count'] for goal in plan['blueprint']['objectives']}
    if any(goal['target_count']>0 and actual.get(goal['id'],0)<1 for goal in job['blueprint']['objectives']):return None
    return plan


def recover(manager,identity):
    """One persisted decision between attempts; manual resume never resets counters."""
    with manager.lock:
        job=manager.store.get(identity);policy=policy_for(job)
        if not policy or job.get('stop_requested'):return False
        if used_seconds(manager.store,identity,job)>=policy['max_seconds']:return False
        status=job['status'];changes={};reason=''
        if status=='generation_authorized' and job.get('existing_generation') and policy['flexible_allocation']:
            reason='全部启用考点已覆盖，按允许的配比调整进入整卷复核'
        elif status=='needs_search_decision':
            from .course_workflow import search_state
            if not search_state(job)['can_continue']:return False
            progress=job.get('precision_progress') or {}
            completed=job.get('search_rounds_completed',0)
            if completed>=policy['max_rounds'] or progress.get('candidates',0)>=policy['max_candidates']:return False
            changes={'search_round_limit':policy['max_rounds'],'existing_generation':None}
            reason='保留总题量和已通过题目，自动补齐整卷复核后的缺口'
        elif status in ('needs_network','official_export_failed') and job.get('auto_retryable'):
            attempts=job.get('automatic_retry_count',0)
            if attempts>=policy['max_recoveries']:return False
            changes={'automatic_retry_count':attempts+1}
            reason='临时故障，自动恢复未完成步骤（'+str(attempts+1)+'/'+str(policy['max_recoveries'])+'）'
        else:return False
        events=job.get('execution_events',[])
        manager.store.update(identity,**changes,status='running',message=reason,auto_retryable=False,
            execution_events=events+[{'from_status':status,'reason':reason,
                'round':(job.get('precision_progress') or {}).get('round',0)}])
        return True
