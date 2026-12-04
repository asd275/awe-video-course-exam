"""只使用页面实际目录入口，并为各教学目标轮流安排检索。"""
from __future__ import annotations
import re
from urllib.parse import urlsplit,urljoin,quote
from bs4 import BeautifulSoup
from .course_resume import fingerprint

ORIGIN='https://zujuan.xkw.com'


def catalog_identity(url):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname!='zujuan.xkw.com' or parsed.port not in (None,443) or parsed.username or parsed.query or parsed.fragment:return None
    match=re.fullmatch(r'/(gz|cz)(yw|sx|yy|wl|hx|sw|zz|ls|dl)/(zsd|zj)(\d+)[a-z0-9/]*',parsed.path)
    return (match.group(1)+match.group(2),match.group(3),match.group(4)) if match else None


def parse_catalog(html,prefix):
    values={}
    for anchor in BeautifulSoup(html,'html.parser').select('a[href], .tree-box [data-href]'):
        raw=urljoin(ORIGIN,anchor.get('data-href') or anchor.get('href',''));identity=catalog_identity(raw)
        if not identity or identity[0]!=prefix:continue
        name=anchor.get_text(' ',strip=True)
        if not name or len(name)>80:continue
        values.setdefault(raw,{'name':name,'url':raw,'kind':'知识点' if identity[1]=='zsd' else '章节'})
    return list(values.values())[:4000]


def next_catalog_page(html,base):
    identity=catalog_identity(base)
    if not identity:return None
    for anchor in BeautifulSoup(html,'html.parser').select('a[href]'):
        if anchor.get_text(strip=True) not in ('下一页','下页','>','›','»'):continue
        url=urljoin(ORIGIN,anchor['href'])
        if url!=base and catalog_identity(url)==identity:return url
    return None


def difficulty_catalog_url(html,base,difficulty):
    identity=catalog_identity(base)
    if not identity:return None
    for anchor in BeautifulSoup(html,'html.parser').select('a[href],a[data-href]'):
        if anchor.get_text(strip=True)!=difficulty:continue
        url=urljoin(ORIGIN,anchor.get('data-href') or anchor.get('href',''))
        if catalog_identity(url)==identity:return url
    return None


def plan_routes(blueprint,catalog,targets=None):
    groups=[]
    for objective in blueprint['objectives']:
        if not objective['target_count'] or (targets is not None and objective['id'] not in targets):continue
        names=set(objective['concepts']+[objective['title']])
        matched=[x for x in catalog if x['name'] in names or any(len(n)>=4 and n in x['name'] and len(n)/len(x['name'])>=.35 for n in names)]
        matched.sort(key=lambda x:(x['name'] not in names,len(x['name'])))
        routes=[{**x,'objective_id':objective['id']} for x in matched[:2]]
        routes.extend({'kind':'关键词','keyword':term,'name':term,'objective_id':objective['id']} for term in objective['search_terms'])
        for route in routes:route['id']=fingerprint(route)[:20]
        groups.append(routes)
    # 每个目标取一条入口后再轮到其下一条，避免先搜的目标占满候选池。
    return [group[index] for index in range(max(map(len,groups),default=0)) for group in groups if index<len(group)]


def keyword_url(keyword,difficulty,page):
    code={'容易':1,'适中':2,'困难':3}[difficulty]
    suffix=f'd{code}'+(f'p{page}' if page>1 else '')
    return ORIGIN+'/quessearch/'+suffix+'/?keyword='+quote(keyword)
