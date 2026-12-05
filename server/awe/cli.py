"""独立的视频组卷命令入口。"""
from __future__ import annotations
import argparse
import json


def main(argv=None):
    parser=argparse.ArgumentParser(prog='awe',description='B站课程分析与学科网官方原题组卷')
    commands=parser.add_subparsers(dest='command',required=True)
    web=commands.add_parser('web',help='启动本机组卷网页')
    web.add_argument('--port',type=int,default=None);web.add_argument('--host',default='127.0.0.1')
    course=commands.add_parser('course',help='提交、查询或恢复课程组卷任务')
    course.add_argument('url',nargs='?');course.add_argument('--count',type=int,default=15)
    course.add_argument('--difficulty',default='适中');course.add_argument('--minutes',type=int,default=40)
    course.add_argument('--requirements',default='');course.add_argument('--reference-id',action='append',default=[])
    actions=course.add_mutually_exclusive_group();actions.add_argument('--status');actions.add_argument('--resume')
    options=parser.parse_args(argv)
    if options.command=='web':
        from .app import serve
        return serve(port=options.port,host=options.host)
    from .course_jobs import manager
    jobs=manager()
    if options.status:value=jobs.store.get(options.status)
    elif options.resume:value=jobs.resume(options.resume,background=False)
    else:
        if not options.url:parser.error('请提供课程链接，或使用 --status / --resume 任务编号')
        value=jobs.create({'url':options.url,'count':options.count,'difficulty':options.difficulty,
            'minutes':options.minutes,'requirements':options.requirements,'reference_ids':options.reference_id},background=False)
    print(json.dumps(value,ensure_ascii=False,indent=2))
    if value.get('status')!='completed':raise SystemExit(2)


if __name__=='__main__':main()
