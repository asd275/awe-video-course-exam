"""只使用页面实际目录入口，并为各教学目标轮流安排检索。"""
from __future__ import annotations
import re
from difflib import SequenceMatcher
from urllib.parse import urlsplit,urljoin,quote,parse_qsl
from bs4 import BeautifulSoup
from .course_resume import fingerprint

ORIGIN='https://zujuan.xkw.com'
CATALOG_VERSION=2
SEARCH_VERSION=5
CATALOG_PAGINATION_VERSION=2


def catalog_identity(url):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname!='zujuan.xkw.com' or parsed.port not in (None,443) or parsed.username or parsed.query or parsed.fragment:return None
    match=re.fullmatch(r'/(gz|cz)(yw|sx|yy|wl|hx|sw|zz|ls|dl)/(zsd|zj|jtff)(\d+)[a-z0-9/-]*',parsed.path)
    return (match.group(1)+match.group(2),match.group(3),match.group(4)) if match else None


def parse_catalog(html,prefix):
    values={};soup=BeautifulSoup(html,'html.parser')
    for anchor in soup.select('.tree-box a[href], .tree-box [data-href]'):
        raw=urljoin(ORIGIN,anchor.get('data-href') or anchor.get('href',''));identity=catalog_identity(raw)
        if not identity or identity[0]!=prefix:continue
        name=anchor.get_text(' ',strip=True)
        if not name or len(name)>80:continue
        path=[]
        for parent in reversed(anchor.find_parents('li')):
            label=parent.find('a')
            if label:
                text=label.get_text(' ',strip=True)
                if text and text!=name:path.append(text)
        value={'name':name,'url':raw,'kind':{'zsd':'知识点','zj':'章节','jtff':'解题方法'}[identity[1]]}
        if path:value['path']=path
        values.setdefault(raw.rstrip('/'),value)
    return list(values.values())[:12000]


def next_catalog_page(html,base):
    return catalog_pagination(html,base)['next_url']


def catalog_page_identity(url):
    identity=catalog_identity(url)
    if not identity:return None
    path=urlsplit(url).path
    match=re.match(r'/(?:gz|cz)[a-z]{2}/(?:zsd|zj|jtff)\d+',path)
    suffix=path[match.end():].strip('/')
    if suffix and not re.fullmatch(r'(?:[a-z]\d+)+',suffix):return None
    flags=re.findall(r'([a-z])(\d+)',suffix)
    if len({key for key,_ in flags})!=len(flags):return None
    page=int(dict(flags).get('p','1'))
    return identity,tuple(sorted((key,value) for key,value in flags if key!='p')),page


def catalog_pagination(html,base):
    current=catalog_page_identity(base)
    result={'known':False,'next_url':None,'current_page':current[2] if current else 1,'version':CATALOG_PAGINATION_VERSION}
    if not current:return result
    soup=BeautifulSoup(html,'html.parser');numbers=[];has_next=False
    for node in soup.select('a[href],a[data-href]'):
        classes=node.get('class',[])
        if node.has_attr('hidden') or any('disabled' in name for name in classes) or node.get('aria-disabled')=='true':continue
        label=node.get_text(strip=True);number=node.get('data-num') or (label if label.isdigit() else None)
        if number and str(number).isdigit() and ('pager-item' in classes or node.find_parent(class_=re.compile(r'pager|pagination'))):numbers.append(int(number))
        next_control=(label in ('下一页','下页','>','›','»') or node.get('title')=='下一页' or node.get('aria-label')=='下一页'
            or node.get('data-type')=='nextPage' or any('next' in name.lower() for name in classes))
        candidate=urljoin(base,node.get('data-href') or node.get('href',''))
        target=catalog_page_identity(candidate)
        if target and target[:2]==current[:2] and target[2]==current[2]+1:
            result.update(known=True,next_url=candidate);return result
        if next_control or (number and str(number).isdigit() and int(number)>current[2]):has_next=True
    result['known']=bool(numbers) and not has_next
    return result


def recover_catalog_pagination(pages):
    """Recheck observed pages whose old parser could not establish route end."""
    recovered=[]
    for key,record in list(pages.items()):
        if record.get('pagination_version',0)>=CATALOG_PAGINATION_VERSION:continue
        if record.get('strategy_version')!=SEARCH_VERSION or record.get('next_url') or record.get('route_exhausted'):continue
        target=record.get('page_url') or record.get('request_url')
        if not catalog_identity(target or ''):continue
        route_id=key.rsplit(':',1)[0]
        record.update(unread=True,complete=False,exhausted=False,pagination_recheck=True)
        recovered.append(route_id)
    for key,record in list(pages.items()):
        if key.rsplit(':',1)[0] not in recovered:continue
        if record.get('route_exhausted') and not record.get('page_url') and not record.get('request_url') and not record.get('ids'):
            pages.pop(key)
    return list(dict.fromkeys(recovered))


def keyword_page_identity(url):
    """保留关键词、难度及其他筛选；页码单独核验。"""
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname!='zujuan.xkw.com' or parsed.username or parsed.port not in (None,443) or parsed.fragment:return None
    match=re.fullmatch(r'/quessearch/(d[123])(?:/?p(\d+))?/',parsed.path)
    if not match:return None
    query=parse_qsl(parsed.query,keep_blank_values=True)
    if len([key for key,_ in query if key=='keyword'])!=1:return None
    pages=[value for key,value in query if key in ('page','p')]
    if len(pages)>1 or (pages and (not pages[0].isdigit() or int(pages[0])<1)):return None
    page=int(pages[0]) if pages else int(match.group(2) or 1)
    if match.group(2) and pages and int(match.group(2))!=page:return None
    return match.group(1),tuple(sorted((key,value) for key,value in query if key not in ('page','p'))),page


def keyword_pagination(html,base):
    identity=keyword_page_identity(base)
    if not identity:return {'known':False,'next_url':None,'past_end':False}
    soup=BeautifulSoup(html,'html.parser');items=soup.select('.pager-item')
    numbers=[int(node.get_text(strip=True)) for node in items if 'page-num' in node.get('class',[]) and node.get_text(strip=True).isdigit()]
    if not numbers:return {'known':False,'next_url':None,'past_end':False}
    higher=False;next_url=None;unknown_next=False
    for node in items:
        classes=node.get('class',[]);label=node.get_text(strip=True)
        if any('disabled' in name for name in classes) or node.get('aria-disabled')=='true':continue
        is_next=label in ('下一页','下页','>','›','»') or any('next' in name.lower() for name in classes)
        is_higher=label.isdigit() and int(label)>identity[2]
        if not (is_next or is_higher):continue
        higher=True
        target=urljoin(ORIGIN,node.get('href',''));candidate=keyword_page_identity(target)
        if candidate and candidate[:2]==identity[:2] and candidate[2]==identity[2]+1:next_url=target
        elif is_next:unknown_next=True
    return {'known':not unknown_next and (not higher or next_url is not None),'next_url':next_url,
        'past_end':identity[2]>max(numbers) and not higher}


def difficulty_catalog_url(html,base,difficulty):
    identity=catalog_identity(base)
    if not identity:return None
    for anchor in BeautifulSoup(html,'html.parser').select('a[href],a[data-href]'):
        if anchor.get_text(strip=True)!=difficulty:continue
        url=urljoin(ORIGIN,anchor.get('data-href') or anchor.get('href',''))
        if catalog_identity(url)==identity:return url
    return None


def normalized_name(value):
    return re.sub(r'[^\u4e00-\u9fff]','',str(value)).replace('的','')


def candidate_relevance(question,scopes,route=None):
    """只决定先后次序；不确定或跨主题候选仍保留补搜断点。"""
    if not scopes:return 1
    scopes=[normalized_name(scope) for scope in scopes if normalized_name(scope)]
    origins=list(question.get('retrieval_origins') or [])+([route] if route else [])
    if any(origin.get('kind') in ('知识点','解题方法','章节') and
        (any(scope in normalized_name(origin.get('name','')) for scope in scopes) or
         set(scopes)&{normalized_name(scope) for scope in origin.get('scopes',[])}) for origin in origins):return 2
    knowledge=normalized_name(question.get('knowledge',''))
    body=normalized_name(str(question.get('text',''))+' '+str(question.get('image_text','')))
    if any(scope in knowledge or scope in body for scope in scopes):return 2
    if knowledge and len(body)>=20:return 0
    return 1


def course_scopes(analysis,catalog):
    """仅从实际目录名识别课题主题，不从解题动作猜测网站分类。"""
    if not analysis:return []
    title=normalized_name(analysis.get('title',''))
    names={normalized_name(x['name']) for x in catalog if x.get('kind')=='知识点'}
    found=[x for x in names if 2<=len(x)<=12 and x in title]
    # 优先更具体的完整主题；“函数”不替代“二次函数”。
    return sorted([x for x in found if not any(x!=other and x in other for other in found)],key=lambda x:(-len(x),x))[:4]


def same_scope(entry,scopes):
    return not scopes or any(scope in normalized_name(entry['name']) or
        any(scope==normalized_name(part) for part in entry.get('path',[])) for scope in scopes)


def route_score(entry,terms,scopes):
    def focus(value):
        value=normalized_name(value)
        for scope in scopes:value=value.replace(scope,'')
        # 区分准线/切线、焦点/交点，不能只凭“方程”“坐标”这样的共有后缀匹配。
        return re.sub(r'标准方程|方程|坐标|关系|公式|结论|形式|问题|根据|利用|解决|有关|求|与|或','',value)
    name=focus(entry['name'])
    if len(name)<2:return 0
    grams={name[i:i+2] for i in range(len(name)-1)};scores=[]
    for term in terms:
        term=focus(term)
        if len(term)<2:continue
        overlap=len(grams & {term[i:i+2] for i in range(len(term)-1)})
        common=SequenceMatcher(None,name,term,autojunk=False).find_longest_match().size
        contained=term in name or name in term
        if common<3 and overlap<2 and not contained:continue
        scores.append(4*common+4*overlap+12*(name==term)+2*contained)
    scores.sort(reverse=True)
    return scores[0]+sum(scores[1:3])*.15 if scores else 0


def fallback_terms(objective,scopes):
    values=[]
    for value in objective.get('search_terms',[])+objective.get('concepts',[]):
        value=re.sub(r'\s+','',value)
        # 公式、变量、长教学指令不送入普通关键词搜索。
        if not re.fullmatch(r'[\u4e00-\u9fff]{2,16}',value):continue
        if re.search(r'^(?:由|根据|利用|求)|反求|结论|坐标形式|倾斜角形式',value):continue
        if scopes and not any(scope in normalized_name(value) for scope in scopes):value=scopes[0]+value
        if value not in values:values.append(value)
    return values[:2]


def plan_routes(blueprint,catalog,targets=None,analysis=None):
    scopes=course_scopes(analysis,catalog)
    groups=[]
    for objective in blueprint['objectives']:
        if not objective['target_count'] or (targets is not None and objective['id'] not in targets):continue
        terms=objective['concepts']+[objective['title']]
        scored=[(route_score(x,terms,scopes),x) for x in catalog if same_scope(x,scopes)]
        scored=[(score,x) for score,x in scored if score>0]
        scored.sort(key=lambda pair:(-pair[0],{'知识点':0,'解题方法':1,'章节':2}.get(pair[1]['kind'],3),len(pair[1]['name']),pair[1]['url']))
        threshold=max(12,scored[0][0]*.6) if scored else 12
        routes=[{**x,'objective_id':objective['id']} for score,x in scored[:3] if score>=threshold]
        if routes:
            # Keep official vocabulary as a complementary route. Directory
            # filters carry the scope that literal keyword search may miss.
            keywords=[];seen=set()
            for entry in routes:
                term=entry['name']
                if not 2<=len(term)<=80:continue
                if scopes and not any(scope in normalized_name(term) for scope in scopes):term=scopes[0]+term
                if term in seen:continue
                seen.add(term)
                keywords.append({'kind':'关键词','keyword':term,'name':term,'objective_id':objective['id'],
                    'official_name':entry['name'],'official_url':entry['url']})
            routes=keywords+routes
        else:
            routes=[{'kind':'关键词','keyword':term,'name':term,'objective_id':objective['id']} for term in fallback_terms(objective,scopes)]
        for route in routes:
            route['scopes']=list(scopes)
            route['id']=fingerprint({key:value for key,value in route.items() if key!='scopes'})[:20]
        groups.append([route for route in routes if route['kind']!='关键词']+[route for route in routes if route['kind']=='关键词'])
    # 每个目标取一条入口后再轮到其下一条，避免先搜的目标占满候选池。
    interleaved=[group[index] for index in range(max(map(len,groups),default=0)) for group in groups if index<len(group)]
    return interleaved


def keyword_url(keyword,difficulty,page):
    code={'容易':1,'适中':2,'困难':3}[difficulty]
    suffix=f'd{code}'+(f'p{page}' if page>1 else '')
    return ORIGIN+'/quessearch/'+suffix+'/?keyword='+quote(keyword)


def next_route_page(pages,route,round_index):
    """新目录即便在后续轮次加入，也必须从第一页开始。"""
    for prior_round in range(round_index,0,-1):
        previous=pages.get(f"{route['id']}:{prior_round}",{})
        if not previous:continue
        if previous.get('route_exhausted'):
            return previous.get('page_number',1),None,True
        if previous.get('unread'):
            return previous.get('page_number',1),previous.get('page_url') or previous.get('request_url') or route.get('url'),False
        number=previous.get('page_number',prior_round)+1
        if route['kind']=='关键词':return number,previous.get('next_url'),False
        target=previous.get('next_url')
        return number,target,not bool(target)
    return 1,None,False
