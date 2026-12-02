import time, re, hashlib, secrets
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup

SITES = {'Хабр':'habr','VC.ru':'vc','Пикабу':'pikabu'}
AGENT='CommentResearch/0.1'

def dt(v):
    try:
        if isinstance(v,(int,float)) or (isinstance(v,str) and v.isdigit()): return datetime.fromtimestamp(float(v),timezone.utc)
        d=datetime.fromisoformat(str(v).replace('Z','+00:00'))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError,TypeError,OverflowError,OSError): return None

def clean(v): return BeautifulSoup(str(v or ''),'html.parser').get_text(' ',strip=True)

class Client:
    def __init__(self):
        self.s=requests.Session(); self.s.headers['User-Agent']=AGENT; self.robots={}; self.last=0; self.delay=1.5
    def raw(self,url,params=None,check=None):
        for hop in range(6):
            if check: check(url)
            time.sleep(max(0,self.delay-(time.monotonic()-self.last)))
            self.last=time.monotonic()
            r=self.s.get(url,params=params,timeout=25,allow_redirects=False)
            if r.status_code in (301,302,303,307,308):
                target=urljoin(r.url,r.headers.get('Location',''))
                old,new=urlparse(r.url),urlparse(target)
                if not r.headers.get('Location') or new.scheme!='https' or new.netloc!=old.netloc:
                    raise RuntimeError(f'Непроверенный редирект: {r.url} -> {target}')
                if target==r.url: raise RuntimeError(f'Циклический редирект: {target}')
                url,params=target,None
                continue
            if r.status_code != 200: raise RuntimeError(f'HTTP {r.status_code}: {r.url}; ответ: {r.text[:250]}')
            return r
        raise RuntimeError('Слишком много перенаправлений: '+url)
    def check(self,url):
        p=urlparse(url); root=f'{p.scheme}://{p.netloc}'
        if root not in self.robots:
            rp=RobotFileParser(); rp.parse(self.raw(root+'/robots.txt').text.splitlines()); self.robots[root]=rp
        rp=self.robots[root]
        if not rp.can_fetch(AGENT,url): raise RuntimeError('Запрещено robots.txt: '+url)
        self.delay=max(1.5,rp.crawl_delay(AGENT) or 0,rp.crawl_delay('*') or 0)
    def get(self,url,params=None):
        return self.raw(url,params,check=self.check)

def post(site,id,title,date,url,count=None):
    return dict(site=site,post_id=str(id),post_title=title or '',post_date=dt(date),post_url=url,expected=count)

def discover(c,site,max_pages,log):
    cursor={}; seen=set()
    for page in range(1,max_pages+1):
        batch=[]
        if site=='habr':
            j=c.get('https://habr.com/kek/v2/articles/',{'fl':'ru','hl':'ru','sort':'date','period':'monthly','page':page}).json()
            refs=j.get('publicationRefs',j.get('articleRefs'))
            if not isinstance(refs,dict): raise ValueError('Неизвестная структура ленты Хабра')
            for id in j.get('publicationIds',list(refs)):
                x=refs[str(id)]; batch.append(post(site,id,x.get('titleHtml'),x.get('timePublished'),f'https://habr.com/ru/articles/{id}/',x.get('statistics',{}).get('commentsCount')))
        elif site=='vc':
            j=c.get('https://api.vc.ru/v2.8/timeline',{'sorting':'new',**cursor}).json()['result']
            for item in j['items']:
                x=item.get('data',{}); id=x.get('id')
                if id and x.get('date') and x.get('title') is not None:
                    batch.append(post(site,id,x.get('title'),x['date'],f'https://vc.ru/{id}',x.get('counters',{}).get('comments')))
            if batch:
                last=batch[-1]; cursor={'lastId':last['post_id']}
                if last['post_date']: cursor['lastSortingValue']=int(last['post_date'].timestamp())
        else:
            response=c.get('https://pikabu.ru/new',{'page':page} if page>1 else None)
            log(f'pikabu: страница {page}: {response.url}')
            if urlparse(response.url).path.rstrip('/')!='/new':
                raise RuntimeError('Лента Свежее перенаправлена на '+response.url+'; хронология не подтверждена')
            soup=BeautifulSoup(response.text,'html.parser')
            for x in soup.select('article.story, .story[data-story-id]'):
                a=x.select_one('a.story__title-link, a[href*="/story/"]'); t=x.select_one('time[datetime], [data-time]')
                if not a: continue
                url=urljoin('https://pikabu.ru',a['href']); m=re.search(r'_(\d+)(?:[/?#]|$)',url)
                if m and urlparse(url).hostname=='pikabu.ru': batch.append(post(site,m[1],a.get_text(strip=True),t.get('datetime') or t.get('data-time') if t else None,url))
        if site=='habr': log(f'habr: страница {page}; публикаций: {len(batch)}; даты: {min((p["post_date"] for p in batch if p["post_date"]),default=None)} — {max((p["post_date"] for p in batch if p["post_date"]),default=None)}')
        fresh=[p for p in batch if p['post_id'] not in seen]
        if not fresh: log(f'{site}: пустая или повторная страница {page}; полнота не подтверждена'); return
        seen.update(p['post_id'] for p in fresh)
        yield page,fresh
        if site=='habr' and isinstance(j.get('pagesCount'),int) and page>=j['pagesCount']:
            log('habr: конец доступной ленты; историческая полнота не подтверждена'); return
    log(f'{site}: достигнут лимит страниц; архив может быть неполным')

def row(p,id,text,date,author=None,parent=None,rating=None,level=None):
    return {**p,'comment_id':str(id),'text':clean(text),'comment_date':dt(date),'author':author,'parent_id':str(parent) if parent not in (None,0,'0') else None,'rating':rating,'level':level}

def comments(c,p):
    site=p['site']; id=p['post_id']; out=[]
    if site=='habr':
        j=c.get(f'https://habr.com/kek/v2/articles/{id}/comments/',{'fl':'ru','hl':'ru'}).json()
        items=j['comments']; items=items.values() if isinstance(items,dict) else items
        for x in items:
            a=x.get('author') or {}; s=x.get('score'); s=s.get('total') if isinstance(s,dict) else s
            if x.get('id') is not None: out.append(row(p,x['id'],x.get('message'),x.get('timePublished'),a.get('alias'),x.get('parentId'),s,x.get('level')))
    elif site=='vc':
        j=c.get(f'https://api.vc.ru/v2.8/entry/{id}/comments',{'sorting':'date'}).json()['result']
        items=j if isinstance(j,list) else j.get('items',j.get('comments'))
        if not isinstance(items,list): raise ValueError('Неизвестная структура комментариев VC')
        for item in items:
            x=item.get('data',item); a=x.get('author') or {}; likes=x.get('likes') or {}
            if x.get('id') is not None: out.append(row(p,x['id'],x.get('text'),x.get('date'),a.get('id') or a.get('name'),x.get('replyTo') or x.get('parentId'),likes.get('summ') if isinstance(likes,dict) else likes))
    else:
        soup=BeautifulSoup(c.get(p['post_url']).text,'html.parser')
        for x in soup.select('.comment[data-id], .comment[data-comment-id]'):
            body=x.select_one('.comment__body, .comment__content'); t=x.select_one('time[datetime]'); a=x.select_one('.comment__user, .comment__username'); r=x.select_one('.comment__rating-count')
            if body: out.append(row(p,x.get('data-id') or x.get('data-comment-id'),body.get_text(' ',strip=True),t.get('datetime') if t else None,a.get_text(strip=True) if a else None,x.get('data-parent-id'),r.get_text(strip=True) if r else None,x.get('data-level')))
    return out

def collect(sites,start,end,max_pages,mode,lookback,keywords,min_comments,anon,log,progress):
    log('Версия collector: 0.3-habr'); c=Client(); rows=[]; reports=[]; salt=secrets.token_bytes(32); seen=set()
    for site in sites:
        report=dict(site=site,pages=0,found=0,processed=0,errors=0,unknown_dates=0,unverified_threads=0); reports.append(report)
        try:
            for page,batch in discover(c,site,max_pages,log):
                report['pages']=page
                for p in batch:
                    d=p['post_date']
                    if not d: report['unknown_dates']+=1; continue
                    if d>=end or d<(start if mode!='comments' else lookback): continue
                    report['found']+=1
                    if min_comments and p['expected'] is not None and p['expected']<min_comments: continue
                    try:
                        result=comments(c,p); report['processed']+=1
                        if p['expected'] is None or len(result)!=p['expected']: report['unverified_threads']+=1
                        for r in result:
                            d=r['comment_date']
                            if not d: report['unknown_dates']+=1
                            if mode in ('comments','both') and (not d or not start<=d<end): continue
                            if keywords and not any(k in (r['text']+' '+clean(p['post_title'])).lower() for k in keywords): continue
                            key=(site,r['post_id'],r['comment_id'])
                            if key in seen: continue
                            seen.add(key)
                            if anon and r['author']: r['author']=hashlib.blake2b((site+':'+str(r['author'])).encode(),key=salt,digest_size=16).hexdigest()
                            r['post_title']=clean(r['post_title']); rows.append(r)
                    except Exception as e:
                        report['errors']+=1; log(f'{site} / {p["post_id"]}: {e}')
                        if 'HTTP 429' in str(e) or 'HTTP 403' in str(e) or 'robots.txt' in str(e): raise
                progress(site,page,len(rows))
                # Conservative: stop only if all dates are known and older than the lower boundary.
                if all(p['post_date'] and p['post_date']<(lookback if mode=='comments' else start) for p in batch):
                    log(f'{site}: достигнута нижняя граница дат ленты (не гарантия полноты)'); break
        except Exception as e:
            report['errors']+=1
            log(f'{site}: остановлено: {e}')
    return rows,reports