"""固定本地原题对照2/3/4路核验；--live才调用现有模型，不打开官网。"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import threading
import time
from collections import defaultdict,deque
from pathlib import Path
from awe import config
from awe.course_ai import ModelClient,load_settings
from awe.course_core import CourseRequest,NeedAction,atomic_json,acquire_lease
from awe.course_precision import FIT_POLICY_VERSION,validate_fit
from awe.course_precision_jobs import fit_key,question_key
from awe.course_resume import fingerprint,usable_question
from awe.course_review_workers import ReviewWorkers


def load_fixture(directory,sample_size):
    directory=Path(directory);job=json.loads((directory/'job.json').read_text('utf-8'))
    if job['status'] in ('running','queued'):raise ValueError('请等原任务停止后再读取固定样本')
    if job.get('references'):raise ValueError('本对照工具目前只支持没有额外参考资料的任务，避免遗漏原核验上下文')
    plan=job['blueprint'];stages=directory/'precision/stages'
    records={name:json.loads((stages/(name+'.json')).read_text('utf-8'))
        for name in ('候选原题','原题核验','逐题适配')}
    bound=fingerprint({'base':job['precision_base_key'],'blueprint':plan})
    if any(row.get('key')!=bound for row in records.values()):raise ValueError('原题与当前课程方案绑定不一致')
    groups=defaultdict(deque)
    for key,record in sorted(records['逐题适配']['data'].items()):
        original=records['候选原题']['data'].get(key);source=records['原题核验']['data'].get(key,{})
        q=source.get('question')
        if not original or not q or source.get('input')!=question_key(original) or record.get('input')!=fit_key(q):continue
        if not usable_question(q):continue
        fit=validate_fit(record['fit'],q,plan)
        category=('eligible:'+fit['objective_id']) if fit['eligible'] else 'rejected:'+fit.get('rejection_kind','other')
        groups[category].append((q,fit))
    selected=[]
    while groups and len(selected)<sample_size:
        for name in list(sorted(groups)):
            if len(selected)>=sample_size:break
            selected.append(groups[name].popleft())
            if not groups[name]:groups.pop(name)
    if len(selected)!=sample_size:raise ValueError('可复用的绑定原图与核验结论不足指定样本量')
    return {'job_id':job['id'],'fit_policy_version':FIT_POLICY_VERSION,'blueprint':plan,
        'request':job['request'],'references':[],'questions':[item[0] for item in selected],
        'expected':{q['id']:fit for q,fit in selected}}


def verdict_agreement(expected,actual):
    matched=[];different=[]
    for key,reference in expected.items():
        current=actual.get(key)
        same=current is not None and current['eligible']==reference['eligible']
        if same and current['eligible']:same=current['objective_id']==reference['objective_id']
        if same:matched.append(key)
        else:different.append({'id':key,'previous_eligible':reference['eligible'],
            'actual_eligible':current.get('eligible') if current else None,
            'previous_objective':reference.get('objective_id'),'actual_objective':current.get('objective_id') if current else None})
    return {'matched':len(matched),'total':len(expected),'differences':different,
        'note':'与已存核验的适配及主目标一致性；不是人工质量真值或独立准确率。'}


class ReplayClient:
    review_batch_size=2
    def __init__(self,expected,latency=.1):self.expected=expected;self.latency=latency
    def review_client(self):return ReplayClient(self.expected,self.latency)
    def assess_questions(self,plan,questions,*args):
        time.sleep(self.latency)
        return [copy.deepcopy(self.expected[q['id']]) for q in questions]


def run_variant(fixture,concurrency,*,settings=None,live=False,max_seconds=240):
    plan=fixture['blueprint'];request=CourseRequest.from_dict(fixture['request']);fits={};drafts={};errors=[]
    model=ModelClient({**settings,'review_workers':concurrency}) if live else ReplayClient(fixture['expected'])
    started=time.monotonic();expired=threading.Event()
    def check():
        if expired.is_set() or time.monotonic()-started>=max_seconds:
            raise NeedAction('task_paused','达到本次对照时限，停止新增调用并收齐已发出的结果')
    def commit(questions,result):
        fits.update(result.fits);drafts.update(result.drafts)
        if result.error:errors.append({'status':getattr(result.error,'status',type(result.error).__name__),'message':str(result.error)})
    workers=ReviewWorkers(model,commit,check,workers=concurrency)
    def expire():expired.set();workers.cancel.set()
    timer=threading.Timer(max_seconds,expire);timer.daemon=True;timer.start()
    try:
        with workers:
            questions=fixture['questions']
            for index in range(0,len(questions),2):
                workers.submit(plan,questions[index:index+2],request,fixture['references'],{})
            workers.finish()
    except Exception as error:
        status=getattr(error,'status',type(error).__name__)
        if not errors or errors[-1]['message']!=str(error):errors.append({'status':status,'message':str(error)})
    finally:timer.cancel()
    return {'workers':concurrency,'live':live,'wall_seconds':time.monotonic()-started,
        'metrics':workers.metrics,'completed':len(fits),'expected_count':len(fixture['questions']),
        'eligible':sum(fit['eligible'] for fit in fits.values()),'errors':errors,
        'agreement':verdict_agreement(fixture['expected'],fits),'fits':fits,'drafts':drafts,
        'cost_note':'仅记录服务返回的token用量；未配置价格，不推算金额。'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home',type=Path,required=True)
    parser.add_argument('--job',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--sample',type=int,default=8)
    parser.add_argument('--workers',type=int,nargs='+',default=[2,3,4],choices=(1,2,3,4))
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--seconds',type=int,default=240)
    parser.add_argument('--total-seconds',type=int,default=390)
    parser.add_argument('--complete-comparison',action='store_true',help='已登记的各档各执行一次并保留失败；不重试或覆盖失败档')
    args=parser.parse_args()
    if not args.job.isalnum() or not 4<=args.sample<=24 or not 1<=args.seconds<=600 or not 1<=args.total_seconds<=600:parser.error('任务编号、样本量或时限无效')
    config.HOME=args.home.resolve();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    fixture_path=output/'fixture.private.json';source=config.HOME/'course-jobs'/args.job
    if fixture_path.exists():
        fixture=json.loads(fixture_path.read_text('utf-8'))
        if fixture['job_id']!=args.job or len(fixture['questions'])!=args.sample:raise ValueError('已有样本属于其他任务或题量')
    else:
        fixture=load_fixture(source,args.sample);atomic_json(fixture_path,fixture)
    fixture_hash=hashlib.sha256(fixture_path.read_bytes()).hexdigest()
    settings=load_settings() if args.live else None
    if args.live:
        jobs=config.HOME/'course-jobs'
        for path in jobs.glob('*/job.json'):
            if json.loads(path.read_text('utf-8')).get('status') in ('running','queued'):
                raise ValueError('真实对照期间须保持生产任务空闲，避免混入其他请求')
    lease=acquire_lease(config.HOME/'private'/'course-pipeline.lock') if args.live else None
    if args.live and lease is None:raise ValueError('生产流水线正在运行，未启动真实对照')
    source_files=[source/'job.json',*source.glob('precision/stages/*.json'),*(config.HOME/'out/course'/args.job).glob('*')]
    def source_hashes():
        return {str(path.relative_to(config.HOME)):hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files if path.is_file()}
    before=source_hashes()
    comparison_started=time.monotonic()
    try:
        for concurrency in args.workers:
            target=output/(('live' if args.live else 'replay')+'-'+str(concurrency)+'.json')
            if target.exists():raise ValueError('该对照已存在，请保留原报告，勿重复调用覆盖')
            remaining=args.total_seconds-(time.monotonic()-comparison_started)
            if remaining<=0:break
            result=run_variant(fixture,concurrency,settings=settings,live=args.live,max_seconds=min(args.seconds,remaining))
            result.update(fixture_sha256=fixture_hash,job_id=args.job,model=settings.get('model') if settings else 'stored-verdict-replay',
                original_data_unchanged=source_hashes()==before)
            atomic_json(target,result)
            print(json.dumps({key:result[key] for key in ('workers','live','wall_seconds','completed','eligible','errors','agreement','metrics','original_data_unchanged')},ensure_ascii=False),flush=True)
            if result['errors'] and not args.complete_comparison:break
    finally:
        if lease is not None:lease.close()


if __name__=='__main__':main()
