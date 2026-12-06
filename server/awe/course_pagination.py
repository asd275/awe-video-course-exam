"""检查任务已访问的官方分类分页；不接受任意网址或操作验证码。"""
from __future__ import annotations
from urllib.parse import urlsplit
from .course_core import NeedAction,acquire_lease,atomic_json
from .course_resume import StageMemo,fingerprint
from .course_search import catalog_identity,next_catalog_page


def pagination_snapshot(html,url):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    nodes=soup.select('.pager,.pagination,.pager-item,.el-pagination')
    result=[]
    for node in nodes[:35]:
        result.append({'tag':node.name,'text':node.get_text(' ',strip=True)[:180],
            'markup':str(node)[:9000]})
    return {'page_url':url,'normal_questions':len(soup.select('.tk-quest-item[questionid]')),
        'old_next_url':next_catalog_page(html,url),'pagination':result}


def inspection_target(job,root):
    source=fingerprint({'base':job.get('precision_base_key'),'blueprint':job.get('blueprint')})
    memo=StageMemo(root/'precision'/'stages',source)
    pages=memo.read('检索页进度.json',{})
    for record in pages.values():
        target=record.get('page_url')
        parsed=catalog_identity(target or '')
        if record.get('page_number')==1 and parsed and parsed[0]==job['analysis']['prefix']:
            return target
    raise NeedAction('needs_search_decision','没有可检查的已访问官方分类页，未打开其他网址')


def inspect_task_pagination(manager,identity):
    with manager.lock:
        job=manager.store.get(identity)
        if manager.store.active or job['status'] in ('running','queued'):raise NeedAction('browser_busy','请先停止正在运行的任务')
        root=manager.store.directory(identity);target=inspection_target(job,root)
        lease=acquire_lease(root/'run.lock')
        if lease is None:raise NeedAction('browser_busy','任务正在收尾，请稍后检查')
        pipeline=acquire_lease(manager.store.root.parent/'private'/'course-pipeline.lock')
        if pipeline is None:lease.close();raise NeedAction('browser_busy','另一任务正在使用题库')
    from .course_bank import bank_browser,QuestionBank
    try:
        with bank_browser(task_id=identity) as context:
            bank=QuestionBank(context)
            try:
                bank.visit(bank.page,target)
                bank.wait_search_results()
                if catalog_identity(bank.page.url)!=catalog_identity(target):raise NeedAction('needs_network','官网当前页不属于已记录分类，未读取其他页面')
                report=pagination_snapshot(bank.page.content(),bank.page.url)
                atomic_json(root/'分页检查.json',report)
                return report
            except (NeedAction,TimeoutError):
                preserve=getattr(context,'preserve_pages',None)
                if callable(preserve):preserve(bank.page)
                raise
    finally:pipeline.close();lease.close()
