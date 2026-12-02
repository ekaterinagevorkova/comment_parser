import argparse
import csv
import re
import sys
import time
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup

FIELDS = ['id', 'text', 'date', 'parent_id', 'rating', 'method', 'article_url']
SELECTOR = '.tm-comment__body-content'

class StopAccess(Exception):
    pass

def check(status, html=''):
    if status in (401, 403, 429, 451) or re.search(r'<title>[^<]*(captcha|access denied|just a moment|проверка браузера)', html, re.I):
        raise StopAccess(f'Ограничение доступа: HTTP {status}. Сбор остановлен.')

def parse_html(html, url, method):
    rows = []
    for node in BeautifulSoup(html, 'html.parser').select(SELECTOR):
        parent = node.find_parent(id=re.compile(r'^comment_\d+$')) or node.find_parent(class_='tm-comment')
        date = parent.select_one('time') if parent else None
        text = node.get_text(' ', strip=True)
        if text:
            rows.append(dict(id=parent.get('id', '').removeprefix('comment_') if parent else '', text=text, date=date.get('datetime', '') if date else '', parent_id='', rating='', method=method, article_url=url))
    return rows

def parse_json(data, url):
    refs = data.get('commentRefs', {})
    if not isinstance(refs, dict):
        raise ValueError('Неизвестный формат commentRefs')
    rows = []
    for key, c in refs.items():
        if not isinstance(c, dict):
            continue
        text = BeautifulSoup(c.get('message') or '', 'html.parser').get_text(' ', strip=True)
        if text:
            rows.append(dict(id=str(c.get('id') or key), text=text, date=c.get('timePublished') or c.get('time') or '', parent_id=c.get('parentId'), rating=c.get('score'), method='api', article_url=url))
    return rows

def run(url):
    parsed = urlparse(url)
    match = re.search(r'/articles/(\d+)(?:/|$)', parsed.path)
    if parsed.scheme != 'https' or parsed.netloc != 'habr.com' or not match:
        raise ValueError('Нужна HTTPS-ссылка на статью habr.com')
    article = f'https://habr.com/ru/articles/{match.group(1)}/'
    comments = article + 'comments/'
    session = requests.Session()
    session.headers['User-Agent'] = 'CommentResearchDiagnostic/0.1'
    candidates = []
    for method, target in [('html', comments), ('api', f'https://habr.com/kek/v2/articles/{match.group(1)}/comments/?fl=ru&hl=ru')]:
        try:
            response = session.get(target, timeout=25, allow_redirects=False)
            if response.is_redirect:
                print(f'{method}: перенаправление {response.status_code}; {response.headers.get("Location")}')
                continue
            check(response.status_code, response.text)
            print(f'{method}: HTTP {response.status_code}, {len(response.content)} bytes')
            response.raise_for_status()
            rows = parse_html(response.text, article, method) if method == 'html' else parse_json(response.json(), article)
            print(f'{method}: {len(rows)} текстов')
            candidates.append(rows)
        except (requests.RequestException, ValueError) as exc:
            print(f'{method}: {exc}')
        time.sleep(2)
    if not any(candidates):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                response = page.goto(comments, wait_until='domcontentloaded', timeout=45000)
                check(response.status if response else 0, page.content())
                try:
                    page.locator(SELECTOR).first.wait_for(timeout=15000)
                except Exception:
                    pass
                check(200, page.content())
                rows = parse_html(page.content(), article, 'browser')
                print(f'browser: {len(rows)} текстов; URL {page.url}')
                candidates.append(rows)
            finally:
                browser.close()
    return max(candidates, key=len, default=[])

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('url', nargs='?', default='https://habr.com/ru/articles/1069160/')
    parser.add_argument('--output', default='habr_comments.csv')
    args = parser.parse_args()
    try:
        rows = run(args.url)
    except Exception as exc:
        print(f'STOP: {exc}', file=sys.stderr)
        return 1
    if not rows:
        print('Нет текстов. Полнота и доступ не подтверждены.', file=sys.stderr)
        return 2
    with open(args.output, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@', '\t', '\r')) else v for k,v in row.items()})
    print(f'Сохранено {len(rows)} комментариев: {args.output}. Полнота не проверена.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
    