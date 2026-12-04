"""教学目标、原文证据和逐题适配的校验协议。"""
from __future__ import annotations
import copy
import math
import re
from collections import Counter
from .course_core import validate_selection
from .course_resume import fingerprint

VERSION=1
POLICY='允许换情境、换问法，所需知识和方法必须已教过'


def text(value,maximum=300):
    if not isinstance(value,str) or not value.strip() or len(value)>maximum:raise ValueError('说明文字为空或超过长度限制')
    return value.strip()


def strings(value,maximum=20,required=False):
    if not isinstance(value,list) or len(value)>maximum or (required and not value):raise ValueError('条目列表无效')
    result=[text(x,80) for x in value]
    if len(set(result))!=len(result):raise ValueError('列表不能包含重复条目')
    return result


def normalized(value):return re.sub(r'\s+','',str(value))


def evidence_sources(material):
    result=[];transcript=material.get('transcript','')
    offsets=list(range(0,len(transcript),1800))
    if len(offsets)>28:offsets=[offsets[round(i*(len(offsets)-1)/27)] for i in range(28)]
    for offset in offsets:
        part=transcript[offset:offset+1800]
        stamp=re.search(r'\[\d{1,3}:\d{2}(?::\d{2})?\]',part)
        result.append({'id':f'v{len(result)+1}','location':f"视频转写片段{offset//1800+1}"+(f'，起始标记{stamp.group()}' if stamp else '，无精确时间标记'),
            'text':part,'kind':'video'})
    frames=list(enumerate(material.get('frames',[])))
    if len(frames)>100:frames=[frames[round(i*(len(frames)-1)/99)] for i in range(100)]
    allowance=max(1,(80000-sum(len(x['text']) for x in result))//max(1,len(frames)))
    for index,frame in frames:
        if frame.get('text','').strip():result.append({'id':f'f{index+1}','location':f"视频画面约{frame.get('second',0)}秒",'text':frame['text'][:min(1800,allowance)],'kind':'video'})
    return result


def evidence(value,sources):
    if not isinstance(value,list) or not 1<=len(value)<=5:raise ValueError('教学目标和方法必须有视频依据')
    pool={x['id']:x for x in sources};result=[]
    for item in value:
        if not isinstance(item,dict) or not isinstance(item.get('source_id'),str) or item['source_id'] not in pool:raise ValueError('引用的视频片段不存在')
        quote=text(item.get('quote'),300);source=pool[item['source_id']]
        if len(normalized(quote))<6 or normalized(quote) not in normalized(source['text']):raise ValueError('引用内容未在对应视频片段中找到')
        result.append({'source_id':source['id'],'location':source['location'],'quote':quote})
    return result


def validate_blueprint(value,sources,request):
    if not isinstance(value,dict) or not isinstance(value.get('objectives'),list) or not 1<=len(value['objectives'])<=12:raise ValueError('组卷目标须为1到12项')
    result={'version':VERSION,'policy':POLICY,'objectives':[],
        'excluded_topics':strings(value.get('excluded_topics',[])),
        'excluded_methods':strings(value.get('excluded_methods',[]))}
    identities=set();method_ids=set();total=0
    for item in value['objectives']:
        if not isinstance(item,dict):raise ValueError('教学目标结构无效')
        identity=text(item.get('id'),30)
        if not re.fullmatch(r'o\d{1,3}',identity) or identity in identities:raise ValueError('教学目标编号无效或重复')
        identities.add(identity);count=item.get('target_count')
        if isinstance(count,bool) or not isinstance(count,int) or not 0<=count<=request.count:raise ValueError('目标题量无效')
        total+=count;kind=item.get('kind')
        if kind not in ('概念','方法'):raise ValueError('目标类型须为概念或方法')
        methods=item.get('methods',[])
        if not isinstance(methods,list) or len(methods)>12 or (kind=='方法' and not methods):raise ValueError('方法目标必须列出已教方法')
        checked=[]
        for method in methods:
            if not isinstance(method,dict):raise ValueError('方法结构无效')
            key=text(method.get('id'),30)
            if not re.fullmatch(r'm\d{1,3}',key) or key in method_ids:raise ValueError('方法编号无效或重复')
            method_ids.add(key)
            checked.append({'id':key,'name':text(method.get('name'),120),'evidence':evidence(method.get('evidence'),sources)})
        result['objectives'].append({'id':identity,'title':text(item.get('title'),100),'kind':kind,'target_count':count,
            'concepts':strings(item.get('concepts'),12,True),'methods':checked,'evidence':evidence(item.get('evidence'),sources),
            'search_terms':strings(item.get('search_terms'),4,True),'question_types':strings(item.get('question_types',[]),10),
            'focus':str(item.get('focus','')).strip()[:200]})
    if total!=request.count:raise ValueError(f'各目标题量之和必须等于{request.count}题')
    return result


def edit_blueprint(original,value,sources,request):
    if not isinstance(value,dict) or set(value)-{'objectives','excluded_topics','excluded_methods'}:raise ValueError('只能调整配额、题型、侧重和排除项')
    changed=copy.deepcopy(original);edits=value.get('objectives')
    if not isinstance(edits,list) or len(edits)!=len(original['objectives']):raise ValueError('必须保留所有已分析的目标')
    pool={x['id']:x for x in changed['objectives']};seen=set()
    for item in edits:
        if not isinstance(item,dict) or set(item)-{'id','target_count','question_types','focus'}:raise ValueError('不能通过编辑添加未教方法或修改视频证据')
        key=item.get('id')
        if not isinstance(key,str) or key not in pool or key in seen:raise ValueError('教学目标编号无效或重复')
        seen.add(key)
        pool[key].update({k:v for k,v in item.items() if k!='id'})
    for key in ('excluded_topics','excluded_methods'):
        if key in value:
            additions=strings(value[key]);changed[key]=list(dict.fromkeys(original[key]+additions))
    return validate_blueprint(changed,sources,request)


def validate_fit(value,question,blueprint):
    if not isinstance(value,dict) or value.get('id')!=question['id'] or not isinstance(value.get('eligible'),bool):raise ValueError('逐题核验缺少对应题号和适配结论')
    reason=text(value.get('reason'),600)
    if not value['eligible']:return {'id':question['id'],'eligible':False,'reason':reason}
    pool={x['id']:x for x in blueprint['objectives'] if x['target_count']>0}
    identity=value.get('objective_id')
    if not isinstance(identity,str) or identity not in pool:raise ValueError('题目没有对应的教学目标')
    methods=strings(value.get('method_ids'),24)
    known={m['id'] for x in blueprint['objectives'] for m in x['methods']}
    if set(methods)-known or (pool[identity]['kind']=='方法' and not methods):raise ValueError('题目依赖未确认已教的方法')
    method_names={m['id']:m['name'] for x in blueprint['objectives'] for m in x['methods']}
    if any(normalized(excluded) in normalized(method_names[key]) for excluded in blueprint['excluded_methods'] for key in methods):raise ValueError('题目使用了明确排除的方法')
    if value.get('unlearned_methods')!=[] or value.get('out_of_scope_topics')!=[]:raise ValueError('题目含未教方法或超出课程范围的内容')
    quote=text(value.get('answer_evidence'),400)
    if len(normalized(quote))<6 or normalized(quote) not in normalized(question.get('answer_text','')):raise ValueError('逐题判断缺少可核对的官方解析依据')
    estimate=value.get('estimated_minutes')
    if isinstance(estimate,bool) or not isinstance(estimate,(int,float)) or not math.isfinite(estimate) or not 0<estimate<=180:raise ValueError('逐题作答时间无效')
    return {'id':question['id'],'eligible':True,'objective_id':identity,'method_ids':methods,'reason':reason,
        'answer_evidence':quote,'estimated_minutes':estimate,'duplicate_key':text(value.get('duplicate_key'),160),
        'unlearned_methods':[],'out_of_scope_topics':[]}


def check_assembly(ids,questions,fits,blueprint,request):
    selected=validate_selection(ids,questions,request.count,request.difficulty)
    counts=Counter();duplicate_keys=set();bodies=set();minutes=0;result=[]
    pool={x['id']:x for x in blueprint['objectives']}
    from bs4 import BeautifulSoup
    for question in selected:
        fit=fits.get(question['id'])
        if not fit or fit.get('eligible') is not True:raise ValueError('所选题尚未通过教学适配核验')
        objective=pool.get(fit['objective_id'])
        if not objective or not objective['target_count']:raise ValueError('题目不属于启用的目标')
        if objective['question_types'] and question['type'] not in objective['question_types']:raise ValueError('题型与目标要求不一致')
        body=normalized(BeautifulSoup(question['body_html'],'html.parser').get_text())
        body_key=fingerprint({'text':body,'images':sorted(question.get('media_sha256',{}).values())})
        duplicate=normalized(fit['duplicate_key'])
        if body_key in bodies or duplicate in duplicate_keys:raise ValueError('所选题中存在相同题干或重复思维情境')
        bodies.add(body_key);duplicate_keys.add(duplicate);counts[objective['id']]+=1;minutes+=fit['estimated_minutes']
        result.append({**question,'selection_reason':fit['reason'],'teaching_fit':fit})
    if any(counts[x['id']]!=x['target_count'] for x in blueprint['objectives']):raise ValueError('整卷知识点题量未达到目标分配')
    if minutes>request.minutes:raise ValueError(f'逐题预计用时合计{minutes:g}分钟，超过{request.minutes}分钟')
    return result,minutes
