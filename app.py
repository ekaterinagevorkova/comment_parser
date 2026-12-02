import re, time, json, sqlite3, hashlib
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup

SITES={'Хабр':'habr','Пикабу':'pikabu','VC.ru':'vc'}
HOST={'habr':'habr.com','pikabu':'pikabu.ru','vc':'vc.ru'}
SELECT={'habr':'.tm-comment__body-content','pikabu':'.comment__content .comment__body, .comment__body, .comment__content','vc':'.comment__text, .comment__content, .comments__item__text'}
CONTAINER={'habr':'.tm-comment','pikabu':'.comment','vc':'.comment, .comments__item'}
FIELDS=['site','article_title','article_url','article_date','comment_text','comment_date','category']
AGENT='CommentResearch/0.4'
class StopAccess(Exception): pass

def dt(value):
    try:
        if isinstance(value,(int,float)) or str(value).isdigit():
            v=float(value); return datetime.fromtimestamp(v/1000 if v>1e11 else v,timezone.utc)
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError,TypeError,OverflowError,OSError): return None

def site_of(url):
    p=urlsplit(url)
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443): return None
    return next((s for s,h in HOST.items() if p.hostname in (h,'www.'+h)),None)

def article_url(url):
    s=site_of(url); p=urlsplit(url)
    if s=='habr':
        m=re.search(r'/articles/(\d+)(?:/|$)',p.path)
        return f'https://habr.com/ru/articles/{m[1]}/' if m else None
    if s=='pikabu' and re.search(r'^/story/[^/]+_\d+/?$',p.path): return 'https://pikabu.ru'+p.path.rstrip('/')
    if s=='vc' and re.search(r'/(?:[^/]+/)?\d+(?:-[^/]+)?/?$',p.path): return 'https://vc.ru'+p.path.rstrip('/')
    return None

class Client:
    def __init__(self,log,browser=False):
        self.session=requests.Session(); self.session.headers['User-Agent']=AGENT; self.log=log; self.browser=browser; self.robots={}; self.last=0; self.delay=2
    def raw(self,url):
        time.sleep(max(0,self.delay-(time.monotonic()-self.last))); self.last=time.monotonic()
        return self.session.get(url,timeout=25,allow_redirects=False)
    def allowed(self,url):
        if not site_of(url): raise StopAccess('Адрес вне разрешенных площадок')
        p=urlsplit(url); root=f'{p.scheme}://{p.netloc}'
        if root not in self.robots:
            r=self.raw(root+'/robots.txt'); rp=RobotFileParser()
            if r.status_code==404: rp.parse([])
            elif r.status_code==200: rp.parse(r.text.splitlines())
            else: raise StopAccess(f'robots.txt: HTTP {r.status_code}')
            self.robots[root]=rp
        rp=self.robots[root]; self.delay=max(2,rp.crawl_delay(AGENT) or 0,rp.crawl_delay('*') or 0)
        if not rp.can_fetch(AGENT,url): raise StopAccess('Запрещено robots.txt: '+url)
    def check(self,status,html):
        if status in (401,403,429,451) or re.search(r'<title[^>]*>[^<]*(captcha|access denied|just a moment|проверка браузера)',html,re.I): raise StopAccess(f'Ограничение доступа HTTP {status}')
    def get(self,url):
        site=site_of(url)
        for _ in range(6):
            self.allowed(url); r=self.raw(url); self.check(r.status_code,r.text)
            self.log(f'HTTP {r.status_code}: {r.url}')
            if r.is_redirect:
                target=urljoin(url,r.headers.get('Location',''))
                if site_of(target)!=site or target==url: raise StopAccess('Непроверенный редирект: '+target)
                url=target; continue
            r.raise_for_status(); return r.text,r.url
        raise RuntimeError('Слишком много редиректов')
    def render(self,url,selector):
        self.allowed(url)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            try:
                page=browser.new_page(user_agent=AGENT)
                def route_handler(route):
                    # No cross-site requests; no automated access to disallowed paths.
                    u=route.request.url
                    if site_of(u)!=site_of(url): return route.abort()
                    try: self.allowed(u)
                    except Exception: return route.abort()
                    route.continue_()
                page.route('**/*',route_handler)
                response=page.goto(url,wait_until='domcontentloaded',timeout=45000)
                self.check(response.status if response else 0,page.content())
                if response and response.status>=400: raise RuntimeError(f'Browser HTTP {response.status}')
                try: page.locator(selector).first.wait_for(timeout=12000)
                except Exception: pass
                html=page.content(); self.check(200,html); return html
            finally: browser.close()

def text(node): return node.get_text(' ',strip=True) if node else ''
def time_of(node):
    if not node: return None
    for name in ('datetime','data-time','data-timestamp','content'):
        d=dt(node.get(name));
        if d: return d
    return None

def metadata(html,url):
    soup=BeautifulSoup(html,'html.parser'); title=soup.select_one('h1'); date=None; category=''; expected=None
    for script in soup.select('script[type="application/ld+json"]'):
        try: obj=json.loads(script.string or '')
        except (ValueError,TypeError): continue
        items=obj if isinstance(obj,list) else obj.get('@graph',[obj]) if isinstance(obj,dict) else []
        for x in items:
            if not isinstance(x,dict) or not x.get('datePublished'): continue
            date=dt(x['datePublished']) or date; category=str(x.get('articleSection') or category); expected=x.get('commentCount',expected)
    if not date:
        node=soup.select_one('meta[property="article:published_time"], .tm-article-datetime-published time, .story__datetime, .content-header time, article header time')
        date=time_of(node)
    if not title: title=soup.select_one('meta[property="og:title"]')
    try: expected=int(expected)
    except (TypeError,ValueError): expected=None
    return dict(article_title=(title.get('content') or text(title)) if title else '',article_date=date,category=category,expected=expected,article_url=url)

def parse_comments(html,site):
    soup=BeautifulSoup(html,'html.parser'); rows=[]; seen=set()
    for node in soup.select(SELECT[site]):
        # Prefer innermost matching body to avoid repeated wrapper text.
        if node.select_one(SELECT[site]): continue
        parent=node.find_parent(lambda n: n.name and (('tm-comment' in n.get('class',[])) if site=='habr' else bool(set(n.get('class',[])) & {'comment','comments__item'})))
        parent=parent or node.parent; value=text(node)
        date=time_of(parent.select_one('time[datetime], [data-time], [data-timestamp]')) if parent else None
        key=(value,date)
        if value and key not in seen: seen.add(key); rows.append((value,date))
    return rows

def feed(site,page):
    return {'habr':f'https://habr.com/ru/articles/page{page}/','pikabu':f'https://pikabu.ru/new?page={page}' if page>1 else 'https://pikabu.ru/new','vc':f'https://vc.ru/new?page={page}' if page>1 else 'https://vc.ru/new'}[site]

def discover(html,site,url):
    soup=BeautifulSoup(html,'html.parser'); out={}
    for a in soup.select('a[href]'):
        u=article_url(urljoin(url,a['href']))
        if u and site_of(u)==site: out[u]=None
    return list(out)

def collect(sites,start,end,pages,mode,lookback,links,browser,keywords,log,progress,db_path):
    c=Client(log,browser); db=sqlite3.connect(db_path)
    db.execute('create table if not exists records (key text primary key, payload text)'); db.execute('create table if not exists done (url text primary key)'); db.commit()
    reports=[]
    try:
        for site in sites:
            report=dict(site=site,pages=0,found=0,processed=0,errors=0,unknown_dates=0,unverified_threads=0,oldest='',status='partial'); reports.append(report); seen=set(); oldest=None
            try:
                for page in range(1,(1 if links else pages)+1):
                    if links: batch=[u for u in links if site_of(u)==site]
                    else:
                        html,final=c.get(feed(site,page))
                        if site=='pikabu' and urlsplit(final).path.rstrip('/')!='/new': raise RuntimeError('Лента Свежее перенаправлена; хронология не подтверждена. Используйте список ссылок.')
                        batch=discover(html,site,final)
                        if not batch and browser: batch=discover(c.render(final,'a[href]'),site,final)
                    report['pages']+=1; batch=[u for u in dict.fromkeys(batch) if u not in seen]; seen.update(batch)
                    if not batch: log(f'{site}: нет новых ссылок, покрытие не подтверждено'); break
                    for url in batch:
                        report['found']+=1
                        if db.execute('select 1 from done where url=?',(url,)).fetchone(): continue
                        try:
                            html,_=c.get(url); meta=metadata(html,url); d=meta['article_date']
                            if not d: report['unknown_dates']+=1
                            else:
                                oldest=min(oldest,d) if oldest else d; report['oldest']=oldest.isoformat()
                                if d>=end or d<(lookback if mode=='comments' else start): continue
                            if not d and mode!='comments': continue
                            target=url+'comments/' if site=='habr' else url
                            body=c.get(target)[0] if site=='habr' else html
                            rows=parse_comments(body,site)
                            # Browser fallback only for missing/partial public content, never after explicit access denial.
                            if browser and (not rows or (meta['expected'] is not None and len(rows)<meta['expected'])):
                                alt=parse_comments(c.render(target,SELECT[site]),site)
                                if len(alt)>len(rows): rows=alt
                            if not rows or meta['expected']!=len(rows): report['unverified_threads']+=1
                            if not rows: log(f'{site}: нет извлеченных текстов: {url}'); continue
                            for value,date in rows:
                                if not date: report['unknown_dates']+=1
                                if mode in ('comments','both') and (not date or not start<=date<end): continue
                                if keywords and not any(k in (value+' '+meta['article_title']).casefold() for k in keywords): continue
                                record=dict(site=site,article_title=meta['article_title'],article_url=url,article_date=d.isoformat() if d else '',comment_text=value,comment_date=date.isoformat() if date else '',category=meta['category'])
                                key=hashlib.sha256(json.dumps(record,ensure_ascii=False,sort_keys=True).encode()).hexdigest(); db.execute('insert or ignore into records values (?,?)',(key,json.dumps(record,ensure_ascii=False)))
                            # Only mark verified threads as done; incomplete threads may be retried.
                            if meta['expected']==len(rows): db.execute('insert or ignore into done values (?)',(url,))
                            db.commit(); report['processed']+=1
                        except StopAccess: raise
                        except Exception as e: report['errors']+=1; log(f'{site}: {url}: {e}')
                        progress(site,page,db.execute('select count(*) from records').fetchone()[0])
                report['status']='links_processed' if links else 'page_limit_or_end'; log(f'{site}: покрытие периода не доказано; самая ранняя дата: {report["oldest"] or "неизвестна"}')
            except Exception as e: report['errors']+=1; report['status']='stopped'; log(f'{site}: STOP {e}')
        return [json.loads(x[0]) for x in db.execute('select payload from records')],reports
    finally: db.close()