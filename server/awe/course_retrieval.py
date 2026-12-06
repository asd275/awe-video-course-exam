"""官方目录闭集语义映射与缺口反馈调度。"""
from __future__ import annotations
from collections import Counter
from .course_search import catalog_identity,normalized_name,route_score
from .course_resume import fingerprint
from .course_core import NeedAction

RETRIEVAL_VERSION=3


def planning_feedback(candidates,fits):
    groups={}
    for key,fit in fits.items():
        for origin in candidates.get(key,{}).get('retrieval_origins',[]):
            identity=(origin.get('kind'),origin.get('name'))
            if not identity[1]:continue
            row=groups.setdefault(identity,{'kind':identity[0],'name':identity[1],'reviewed':0,'eligible':0,'rejected_examples':[]})
            row['reviewed']+=1;row['eligible']+=int(bool(fit['eligible']))
            if not fit['eligible'] and fit.get('rejection_kind')!='unreadable' and len(row['rejected_examples'])<2:row['rejected_examples'].append(fit['reason'][:220])
    return sorted(groups.values(),key=lambda row:(-row['reviewed'],row['name']))[:16]


def catalog_nodes(catalog,analysis):
    entries={}
    for raw in catalog:
        identity=catalog_identity(raw.get('url',''))
        if not identity or identity[0]!=analysis.get('prefix') or {'zsd':'知识点','jtff':'解题方法'}.get(identity[1])!=raw.get('kind'):continue
        if not isinstance(raw.get('name'),str) or not raw['name'].strip():continue
        key=fingerprint({'identity':identity})[:16]
        entries[key]={**raw,'node_id':key,'official_id':identity[2]}
    return list(entries.values())


def catalog_options(blueprint,catalog,analysis,per_kind=12):
    """小目录全部提供；大目录保留真实上层入口供语义下钻，不用字面匹配判无节点。"""
    entries={row['node_id']:row for row in catalog_nodes(catalog,analysis)}
    if len(entries)<=240:return list(entries.values())
    groups=[]
    for goal in blueprint['objectives']:
        if not goal['target_count']:continue
        terms=goal['concepts']+[goal['title']]+[m['name'] for m in goal.get('methods',[])]
        picked=[]
        for kind in ('知识点','解题方法'):
            scored=sorted(((route_score(entry,terms,[]),key) for key,entry in entries.items() if entry['kind']==kind),key=lambda pair:(-pair[0],pair[1]))
            picked.append([key for score,key in scored[:per_kind] if score>0])
        groups.append([group[index] for index in range(max(map(len,picked),default=0)) for group in picked if index<len(group)])
    wanted=[group[index] for index in range(max(map(len,groups),default=0)) for group in groups if index<len(group)]
    # Parents keep a general topic available; method names need their tree context.
    parents={normalized_name(part) for key in wanted for part in entries[key].get('path',[])}
    roots=[key for key,entry in entries.items() if not entry.get('path')]
    parent_ids=[key for key,entry in entries.items() if normalized_name(entry['name']) in parents]
    return [entries[key] for key in dict.fromkeys(roots+parent_ids+wanted+list(entries))][:240]


def refine_options(mapping,options,nodes):
    selected={key for row in mapping.values() for key in row['node_ids']}
    parents=[row for row in options if row['node_id'] in selected]
    descendants=[]
    for parent in parents:
        path=parent.get('path',[])+[parent['name']]
        children=[row for row in nodes if row.get('path',[])[:len(path)]==path]
        children.sort(key=lambda row:(len(row.get('path',[])),row['name'],row['node_id']))
        descendants.extend(children)
    if not descendants:return options
    result={row['node_id']:row for row in parents+descendants}
    return list(result.values())[:240]


def validate_mapping(value,blueprint,options):
    if not isinstance(value,dict) or not isinstance(value.get('targets'),list):raise ValueError('须返回官方目录检索细目表targets')
    goals={g['id'] for g in blueprint['objectives'] if g['target_count']}
    entries={entry['node_id']:entry for entry in options};result={}
    for row in value['targets']:
        if not isinstance(row,dict) or not isinstance(row.get('objective_id'),str) or row['objective_id'] not in goals or row['objective_id'] in result:
            raise ValueError('检索细目表目标无效或重复；只为以下启用目标各返回一次：'+','.join(sorted(goals)))
        ids=row.get('node_ids');reason=row.get('reason')
        if ids==[] and row.get('matched') is not False:raise ValueError('无匹配须明确matched=false并说明缺口')
        matched=row.get('matched',bool(ids))
        if not isinstance(matched,bool):raise ValueError('matched须为布尔值')
        if not isinstance(ids,list) or not (1<=len(ids)<=4 if matched else len(ids)==0) or any(not isinstance(key,str) or key not in entries for key in ids) or len(ids)!=len(set(ids)):
            raise ValueError('每个目标须选择1到4个真实官方目录编号，不能编造入口')
        if not isinstance(reason,str) or not 1<=len(reason.strip())<=500:raise ValueError('须说明官方目录与教学意图的对应关系')
        result[row['objective_id']]={'node_ids':ids,'reason':reason.strip(),'matched':matched}
    if set(result)!=goals:raise ValueError('官方检索细目表未覆盖所有启用目标')
    return result


def mapping_routes(mapping,options,blueprint):
    entries={entry['node_id']:entry for entry in options};groups=[]
    for goal in blueprint['objectives']:
        if not goal['target_count']:continue
        selection=mapping[goal['id']];group=[]
        for key in selection['node_ids']:
            raw=entries[key]
            route={**{k:raw[k] for k in ('kind','name','url','path') if k in raw},'objective_id':goal['id'],
                'mapping_reason':selection['reason'],'node_id':key,'official_id':raw['official_id'],
                'official_url':raw['url'],'query_basis':'官方分类','scopes':[]}
            route['id']=fingerprint({'version':RETRIEVAL_VERSION,'node':key,'objective':goal['id']})[:20]
            group.append(route)
        groups.append(group)
    return [group[index] for index in range(max(map(len,groups),default=0)) for group in groups if index<len(group)]


def mapping_context_key(blueprint,analysis,nodes):
    from .course_guidance import GUIDANCE_VERSION
    return fingerprint({'version':RETRIEVAL_VERSION,'guidance':GUIDANCE_VERSION,'plan':blueprint,'nodes':nodes,'analysis':analysis})


def official_mapping(model,blueprint,analysis,catalog,feedback,memo):
    nodes=catalog_nodes(catalog,analysis);pool={row['node_id']:row for row in nodes}
    options=catalog_options(blueprint,catalog,analysis)
    if not options:raise NeedAction('needs_network','官方知识点与解题方法目录尚未有效读取；未改用关键词搜索')
    key=mapping_context_key(blueprint,analysis,nodes)
    saved=memo.read('官方检索细目表.json',{})
    saved_error=''
    if saved.get('input')==key:
        try:
            previous=[pool[identity] for identity in saved['option_ids']]
            return validate_mapping(saved['value'],blueprint,previous),previous,nodes
        except (ValueError,KeyError,TypeError):
            if saved.get('validation_error'):
                saved_error=str(saved['validation_error'])[:2000]
    planner=getattr(model,'plan_retrieval',None)
    if not callable(planner):raise NeedAction('needs_model','当前模型适配器未提供官方目录映射，未改用关键词搜索')
    for level in range(3):
        correction=saved_error
        for attempt in range(2):
            try:raw=planner(blueprint,analysis,options,str(feedback)+'\n'+correction)
            except NeedAction as error:
                if error.status!='selection_invalid':raise
                correction='上次输出不是有效JSON：'+str(error)+ '。请只返回完整JSON对象，使用双引号，不加Markdown、说明或尾随逗号。'
                memo.save('官方检索细目表.json',{'input':key,'value':None,'option_ids':[row['node_id'] for row in options],
                    'version':RETRIEVAL_VERSION,'validation_error':str(error),'raw_response':getattr(error,'model_output','')})
                if attempt==1:raise NeedAction('selection_invalid','官方目录映射连续返回无效JSON，已保存输出片段及资料包，可从映射断点恢复；课程无需重新分析') from None
                continue
            memo.save('官方检索细目表.json',{'input':key,'value':raw,'option_ids':[row['node_id'] for row in options],'version':RETRIEVAL_VERSION})
            try:mapping=validate_mapping(raw,blueprint,options);break
            except ValueError as error:
                correction=str(error)
                if attempt==1:raise NeedAction('selection_invalid','官方目录映射格式校验未通过：'+correction+'；已保存草稿，未猜测入口') from None
        if any(not row['matched'] for row in mapping.values()):break
        refined=refine_options(mapping,options,nodes)
        if {row['node_id'] for row in refined}<={row['node_id'] for row in options} or level==2:break
        options=refined
    return mapping,options,nodes


def route_yields(routes,candidates,fits):
    """物理入口统计不混淆读取失败与真正不适配；不因一次低命中永久排除。"""
    result={}
    for route in routes:
        ids=[key for key,q in candidates.items() if any(origin.get('kind')==route['kind'] and origin.get('name')==route['name'] for origin in q.get('retrieval_origins',[]))]
        judged=[fits[key] for key in ids if key in fits]
        result[route['id']]={'candidates':len(ids),'reviewed':len(judged),
            'eligible':sum(bool(x['eligible']) for x in judged),
            'unreadable':sum(x.get('rejection_kind')=='unreadable' for x in judged)}
    return result


def schedule_routes(routes,candidates,fits,goals):
    counts=Counter(fit['objective_id'] for fit in fits.values() if fit['eligible'])
    yields=route_yields(routes,candidates,fits);groups={}
    for route in routes:groups.setdefault(route['objective_id'],[]).append(route)
    def priority(route):
        data=yields[route['id']];judged=data['reviewed']-data['unreadable']
        # New official directories get a chance; successful routes retain evidence-based preference.
        score=(data['eligible']+1)/(judged+2)
        return (route['kind']=='关键词' and route.get('query_basis')!='题干措辞',-score)
    for group in groups.values():group.sort(key=priority)
    order=sorted(groups,key=lambda key:-(max(0,goals[key]['target_count']-counts[key])/goals[key]['target_count']))
    return [groups[key][index] for index in range(max(map(len,groups.values()),default=0)) for key in order if index<len(groups[key])]
