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
FIT_POLICY_VERSION=2


def validate_paper_audit(value,questions):
    """题号允许JSON整数或字符串；只接受当前试卷中的真实题号。"""
    if not isinstance(value,dict):raise ValueError('整卷检查必须返回JSON对象')
    if not isinstance(value.get('approved'),bool):raise ValueError('approved必须是布尔值')
    if not isinstance(value.get('feedback'),str) or not value['feedback'].strip():
        raise ValueError('feedback必须是非空检查说明')
    allowed={q['id'] for q in questions}
    result={'approved':value['approved'],'feedback':value['feedback'].strip()}
    for field in ('duplicate_ids','out_of_scope_ids','incomplete_ids'):
        ids=value.get(field,[] if field=='incomplete_ids' else None)
        if not isinstance(ids,list):raise ValueError(field+'必须是题号数组，无则返回空数组')
        normalized=[]
        for raw in ids:
            if type(raw) is int:key=str(raw)
            elif isinstance(raw,str):key=raw.strip()
            else:raise ValueError(field+'中的题号必须是字符串或整数，不能是布尔值、小数或对象')
            if key not in allowed:raise ValueError(field+'包含不属于当前试卷的题号：'+key[:80])
            if key not in normalized:normalized.append(key)
        result[field]=normalized
    return result


def text(value,maximum=300,label='说明文字'):
    if not isinstance(value,str):raise ValueError(f'{label}必须是文字')
    value=value.strip()
    if not value:raise ValueError(f'{label}不能为空')
    if len(value)>maximum:raise ValueError(f'{label}为{len(value)}字，最多允许{maximum}字，请精简该字段')
    return value


def strings(value,maximum=20,required=False,label='条目'):
    if not isinstance(value,list):raise ValueError(f'{label}必须是列表')
    if len(value)>maximum:raise ValueError(f'{label}有{len(value)}项，最多允许{maximum}项')
    if required and not value:raise ValueError(f'{label}至少需要一项')
    result=[text(x,80,f'{label}第{index}项') for index,x in enumerate(value,1)]
    if len(set(result))!=len(result):raise ValueError(f'{label}不能包含重复条目')
    return result


def normalized(value):return re.sub(r'\s+','',str(value))


def spoken_text(value):
    """行首转写时间戳属于定位信息，不是老师讲述的文字。"""
    return re.sub(r'(?m)^\s*\[\d{1,3}:\d{2}(?::\d{2})?\][ \t]*','',value)


def quote_catalog(source,*,strip_timestamps=True):
    """只从原片段切取短引文，供模型选编号；不纠错或改写转写词语。"""
    value=spoken_text(source['text']) if strip_timestamps and source.get('channel')!='frame_ocr' else source['text'];parts=[];start=0
    while start<len(value):
        end=min(start+160,len(value))
        if end<len(value):
            boundary=max(value.rfind('\n',start+60,end),value.rfind('。',start+60,end))
            if boundary>=0:end=boundary+1
        part=value[start:end].strip();start=end
        if not part:continue
        if len(normalized(part))<6:
            if parts:parts[-1]+='\n'+part
            continue
        parts.append(part)
    return [{'id':f"{source['id']}q{index}",'text':part} for index,part in enumerate(parts,1)]


def answer_catalog(question):
    """官方解析只切片，不改写文字或公式，也不移除类似时间戳的数学内容。"""
    return quote_catalog({'id':'a'+str(question['id']),'text':question.get('answer_text','')},strip_timestamps=False)


def evidence_sources(material,enhanced=False):
    if enhanced:
        from .course_material_context import material_context
        result=material_context(material)['sources']
        for source in result:source['quotes']=quote_catalog(source)
        return result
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
    for source in result:source['quotes']=quote_catalog(source)
    return result


def evidence(value,sources,label='视频依据'):
    if not isinstance(value,list) or not 1<=len(value)<=5:raise ValueError(f'{label}须包含1到5条真实视频引文')
    pool={x['id']:x for x in sources};result=[]
    for index,item in enumerate(value,1):
        location=f'{label}第{index}条'
        if not isinstance(item,dict) or not isinstance(item.get('source_id'),str) or item['source_id'] not in pool:raise ValueError(f'{location}的视频片段编号不存在')
        source=pool[item['source_id']]
        if 'quote_id' in item:
            catalog={entry['id']:entry['text'] for entry in quote_catalog(source)}
            identity=item['quote_id']
            if not isinstance(identity,str) or identity not in catalog:raise ValueError(f'{location}的原文短引文编号不存在，请只选择该视频片段提供的quote_id')
            quote=catalog[identity]
            if 'quote' in item and item['quote']!=quote:raise ValueError(f'{location}不得改写已选择的原文短引文')
        else:quote=item.get('quote')
        quote=text(quote,300,location+'引用文字')
        compare=(lambda value:value) if source.get('channel')=='frame_ocr' else spoken_text
        if len(normalized(compare(quote)))<6:raise ValueError(f'{location}的引用文字至少需要6个非空白字符')
        if normalized(compare(quote)) not in normalized(compare(source['text'])):raise ValueError(f'{location}的引用内容未在对应视频片段中找到，必须逐字引用')
        result.append({'source_id':source['id'],'location':source['location'],'quote':quote,
            **({'channel':source['channel']} if source.get('channel') else {})})
    return result


def blueprint_conflict(value):
    """冲突必须由明确布尔字段声明，避免把“无冲突”等说明误作真值。"""
    if not isinstance(value,dict):raise ValueError('组卷方案必须是JSON对象')
    message=value.get('conflict','')
    if 'has_conflict' not in value:
        if message in ('',None,False):return None  # 兼容既有无冲突方案。
        raise ValueError('请明确返回has_conflict布尔值；无冲突时has_conflict=false、conflict=""，不能只返回“无冲突”等说明文字')
    flag=value['has_conflict']
    if not isinstance(flag,bool):raise ValueError('has_conflict必须是布尔值true或false')
    if flag:return text(message,1000,'冲突原因')
    if message not in ('',None,False):raise ValueError('has_conflict=false时conflict必须为空字符串，请将非冲突的说明移到focus')
    return None


def validate_blueprint(value,sources,request):
    if not isinstance(value,dict) or not isinstance(value.get('objectives'),list) or not 1<=len(value['objectives'])<=12:raise ValueError('组卷目标须为1到12项')
    result={'version':VERSION,'policy':POLICY,'objectives':[],
        'excluded_topics':list(dict.fromkeys(strings(value.get('excluded_topics',[]),80,label='排除知识')+request.excluded_topics)),
        'excluded_methods':strings(value.get('excluded_methods',[]),label='排除方法')}
    identities=set();method_ids=set();total=0
    for index,item in enumerate(value['objectives'],1):
        location=f'第{index}个目标'
        if not isinstance(item,dict):raise ValueError('教学目标结构无效')
        identity=text(item.get('id'),30,location+'编号')
        if not re.fullmatch(r'o\d{1,3}',identity) or identity in identities:raise ValueError('教学目标编号无效或重复')
        identities.add(identity);count=item.get('target_count')
        if isinstance(count,bool) or not isinstance(count,int) or not 0<=count<=request.count:raise ValueError('目标题量无效')
        total+=count;kind=item.get('kind');concepts=strings(item.get('concepts'),12,True,location+'的知识点')
        if count and any(normalized(excluded) in normalized(' '.join([str(item.get('title',''))]+concepts)) for excluded in request.excluded_topics):
            raise ValueError('组卷目标包含用户已取消的课程知识点')
        if kind not in ('概念','方法'):raise ValueError('目标类型须为概念或方法')
        methods=item.get('methods',[])
        if not isinstance(methods,list) or len(methods)>12 or (kind=='方法' and not methods):raise ValueError('方法目标必须列出已教方法')
        checked=[]
        for method_index,method in enumerate(methods,1):
            method_location=f'{location}的第{method_index}个方法'
            if not isinstance(method,dict):raise ValueError('方法结构无效')
            key=text(method.get('id'),30,method_location+'编号')
            if not re.fullmatch(r'm\d{1,3}',key) or key in method_ids:raise ValueError('方法编号无效或重复')
            method_ids.add(key)
            checked.append({'id':key,'name':text(method.get('name'),120,method_location+'名称'),'evidence':evidence(method.get('evidence'),sources,method_location+'的视频依据')})
        types=strings(item.get('question_types',[]),10,label=location+'的题型')
        if count and request.question_types:
            if set(types)-set(request.question_types):raise ValueError('目标题型超出用户选择')
            if not types:types=list(request.question_types)
        result['objectives'].append({'id':identity,'title':text(item.get('title'),100,location+'标题'),'kind':kind,'target_count':count,
            'concepts':concepts,'methods':checked,'evidence':evidence(item.get('evidence'),sources,location+'的视频依据'),
            'search_terms':strings(item.get('search_terms'),4,True,location+'的检索词'),'question_types':types,
            'focus':str(item.get('focus','')).strip()[:200]})
    if total!=request.count:raise ValueError(f'各目标题量之和必须等于{request.count}题')
    if any(source.get('channel') for source in sources):
        for goal in result['objectives']:
            quotes=goal['evidence']+[entry for method in goal['methods'] for entry in method['evidence']]
            unique={(entry['source_id'],entry['quote']):entry for entry in quotes}.values()
            counts=Counter(entry.get('channel') for entry in unique)
            goal['evidence_support']={'transcript_quotes':counts['transcript'],'frame_ocr_quotes':counts['frame_ocr'],
                'diagram_understood':False}
        uncertain=value.get('material_uncertainties',[])
        if not isinstance(uncertain,list) or len(uncertain)>12:raise ValueError('材料不确定项必须是最多12条说明的数组')
        result['material_uncertainties']=[text(item,400,'材料不确定项') for item in uncertain]
    return result


def generated_blueprint(value,sources,request):
    """只校正模型初稿的配额算术；用户编辑仍须经过严格的原始校验。"""
    candidate=copy.deepcopy(value);allocation=None
    goals=candidate.get('objectives') if isinstance(candidate,dict) else None
    if isinstance(goals,list) and 1<=len(goals)<=12 and all(isinstance(goal,dict) for goal in goals):
        counts=[goal.get('target_count') for goal in goals]
        if all(type(count) is int and 0<=count<=50 for count in counts):
            active=[index for index,count in enumerate(counts) if count>0]
            if sum(counts)!=request.count and active:
                if len(active)>request.count:
                    raise ValueError('启用的教学目标数超过题量，不能自动删除考点，请合并目标或调整配额')
                # 每个已启用目标保留至少一题，零配额不重新启用；其余按建议比例分配。
                weights=[counts[index]-1 for index in active]
                if not sum(weights):weights=[counts[index] for index in active]
                remaining=request.count-len(active);total=sum(weights)
                parts=[divmod(remaining*weight,total) for weight in weights]
                adjusted=[0]*len(counts)
                for index,(whole,_) in zip(active,parts):adjusted[index]=1+whole
                order=sorted(range(len(active)),key=lambda index:(-parts[index][1],index))
                for index in order[:request.count-sum(adjusted)]:adjusted[active[index]]+=1
                allocation={'model_total':sum(counts),'requested_total':request.count,
                    'rule':'启用目标至少一题，其余按模型建议比例和最大余数分配；零配额保持关闭',
                    'before':[{'id':goal.get('id'),'count':count} for goal,count in zip(goals,counts)],
                    'after':[{'id':goal.get('id'),'count':count} for goal,count in zip(goals,adjusted)]}
                for goal,count in zip(goals,adjusted):goal['target_count']=count
    # 视频证据、已教方法、题型和范围始终按原规则核验。
    return validate_blueprint(candidate,sources,request),allocation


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
    if not value['eligible']:
        kinds={'outside_scope','unlearned_method','unreadable','question_type','requirements','other'}
        kind=value.get('rejection_kind')
        extra={'rejection_kind':kind} if isinstance(kind,str) and kind in kinds else {}
        return {'id':question['id'],'eligible':False,'reason':reason,**extra}
    pool={x['id']:x for x in blueprint['objectives'] if x['target_count']>0}
    identity=value.get('objective_id')
    if not isinstance(identity,str) or identity not in pool:raise ValueError('题目没有对应的教学目标')
    if pool[identity]['question_types'] and question.get('type') not in pool[identity]['question_types']:
        raise ValueError('题型与目标要求不一致')
    methods=strings(value.get('method_ids'),24)
    known={m['id'] for x in blueprint['objectives'] for m in x['methods']}
    if set(methods)-known or (pool[identity]['kind']=='方法' and not methods):raise ValueError('题目依赖未确认已教的方法')
    method_names={m['id']:m['name'] for x in blueprint['objectives'] for m in x['methods']}
    if any(normalized(excluded) in normalized(method_names[key]) for excluded in blueprint['excluded_methods'] for key in methods):raise ValueError('题目使用了明确排除的方法')
    if value.get('unlearned_methods')!=[] or value.get('out_of_scope_topics')!=[]:raise ValueError('题目含未教方法或超出课程范围的内容')
    alignment=value.get('alignment_mode','direct')
    if alignment not in ('direct','one_official_path','taught_path'):raise ValueError('解法匹配方式无效')
    chosen_path=[]
    taught_path=[];solved_answer=None
    if alignment=='taught_path':
        if value.get('covers_all_parts') is not True or value.get('official_answer_consistent') is not True:
            raise ValueError('课堂方法必须完整作答并与官方答案一致')
        raw_path=value.get('taught_solution_path')
        if not isinstance(raw_path,list) or not 1<=len(raw_path)<=8:raise ValueError('须列出1到8步课堂方法论证')
        taught={goal['id'] for goal in blueprint['objectives']};used=set()
        for index,step in enumerate(raw_path,1):
            if not isinstance(step,dict):raise ValueError('课堂方法步骤结构无效')
            method_ids=strings(step.get('method_ids',[]),24,label='课堂步骤的方法编号')
            objective_ids=strings(step.get('objective_ids',[]),12,label='课堂步骤的目标编号')
            if not method_ids and not objective_ids:raise ValueError('每步课堂论证须引用已教目标或方法')
            if set(method_ids)-set(methods) or set(objective_ids)-taught:raise ValueError('课堂论证使用了未知目标或方法')
            used.update(method_ids)
            taught_path.append({'step':text(step.get('step'),350,f'课堂论证第{index}步'),
                'method_ids':method_ids,'objective_ids':objective_ids})
        if used!=set(methods):raise ValueError('课堂论证没有覆盖声明的全部方法')
        solved_answer=text(value.get('solved_answer'),200,'课堂方法所得答案')
        official_answer=text(value.get('official_answer'),200,'官网答案')
        if normalized(solved_answer)!=normalized(official_answer):raise ValueError('课堂方法答案与官网答案不一致')
        if question.get('type') in ('单选题','多选题'):
            prefix=re.split(r'详解|解析|分析',question.get('answer_text',''),maxsplit=1)[0]
            match=re.search(r'答案[:：\[\]【】（(Nn〇○]*([A-D]+)(?![A-D])',re.sub(r'\s+','',prefix),re.I)
            if not match or ''.join(sorted(set(re.sub(r'[^A-D]','',solved_answer.upper()))))!=''.join(sorted(set(match[1].upper()))):
                raise ValueError('课堂方法的选项答案无法与本题官网答案逐项核对')
        elif normalized(official_answer) not in normalized(question.get('answer_text','')):
            raise ValueError('课堂方法所核对的答案不在本题官方原文中')
    if alignment=='one_official_path':
        if value.get('covers_all_parts') is not True:raise ValueError('所选官方解法必须覆盖整题全部小问')
        raw_path=value.get('official_solution_path')
        if not isinstance(raw_path,list) or not 1<=len(raw_path)<=8:raise ValueError('须列出1到8步完整官方解法及逐步证据')
        catalog={entry['id']:entry['text'] for entry in answer_catalog(question)}
        used=set()
        for index,step in enumerate(raw_path,1):
            if not isinstance(step,dict):raise ValueError('官方解法步骤结构无效')
            method_ids=strings(step.get('method_ids',[]),24,label='解法步骤的方法编号')
            objective_ids=strings(step.get('objective_ids',[]),12,label='解法步骤的知识目标编号')
            if not method_ids and not objective_ids:raise ValueError('每步官方解法须对应已教知识或方法')
            taught={goal['id'] for goal in blueprint['objectives']}
            if set(method_ids)-set(methods) or any(key not in taught for key in objective_ids):raise ValueError('官方解法步骤依赖未确认的知识或方法')
            ids=strings(step.get('answer_evidence_ids'),2,True,'解法步骤的官方解析编号')
            if any(key not in catalog or len(normalized(catalog[key]))<6 for key in ids):raise ValueError('官方解法步骤没有本题真实解析证据')
            used.update(method_ids)
            chosen_path.append({'step':text(step.get('step'),240,f'官方解法第{index}步'),'method_ids':method_ids,
                'objective_ids':objective_ids,'answer_evidence_ids':ids})
        if used!=set(methods):raise ValueError('官方解法步骤没有覆盖声明的全部方法')
    evidence_ids=None
    if 'answer_evidence_ids' in value:
        evidence_ids=strings(value['answer_evidence_ids'],2,True,'官方解析依据编号')
        catalog={entry['id']:entry['text'] for entry in answer_catalog(question)}
        if any(key not in catalog for key in evidence_ids):raise ValueError('官方解析依据编号不存在或不属于本题，请只选择本题原文目录中的编号')
        order={key:index for index,key in enumerate(catalog)};evidence_ids.sort(key=order.__getitem__)
        pieces=[catalog[key] for key in evidence_ids]
        if any(len(normalized(piece))<6 or normalized(piece) not in normalized(question.get('answer_text','')) for piece in pieces):
            raise ValueError('官方解析依据无法在本题原文中核对')
        quote='\n[…]\n'.join(pieces)
        if 'answer_evidence' in value and value['answer_evidence']!=quote:raise ValueError('不得改写已选中的官方解析原文片段')
    else:
        quote=text(value.get('answer_evidence'),400,'官方解析依据')
        if len(normalized(quote))<6 or normalized(quote) not in normalized(question.get('answer_text','')):raise ValueError('逐题判断缺少可核对的官方解析依据，须逐字引用本题answer_text原文，不能改写公式或说明')
    estimate=value.get('estimated_minutes')
    if isinstance(estimate,bool) or not isinstance(estimate,(int,float)) or not math.isfinite(estimate) or not 0<estimate<=180:raise ValueError('逐题作答时间无效')
    return {'id':question['id'],'eligible':True,'objective_id':identity,'method_ids':methods,'reason':reason,
        'answer_evidence':quote,'estimated_minutes':estimate,'duplicate_key':text(value.get('duplicate_key'),160),
        'unlearned_methods':[],'out_of_scope_topics':[],**({'answer_evidence_ids':evidence_ids} if evidence_ids is not None else {}),
        **({'alignment_mode':alignment} if 'alignment_mode' in value else {}),
        **({'taught_solution_path':taught_path,'covers_all_parts':True,'official_answer_consistent':True,
            'solved_answer':solved_answer,'official_answer':value['official_answer'],
            'solution_notice':'程序生成的课堂方法适配论证，不是官网解析；原题与官方答案保持原样'} if taught_path else {}),
        **({'official_solution_path':chosen_path,'covers_all_parts':True} if chosen_path else {})}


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
    if request.time_limit and minutes>request.minutes:raise ValueError(f'逐题预计用时合计{minutes:g}分钟，超过{request.minutes}分钟')
    return result,minutes
