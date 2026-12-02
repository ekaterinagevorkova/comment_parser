import io, json, hashlib, tempfile
from pathlib import Path
from datetime import date, datetime, time, timedelta, timezone
import pandas as pd
import streamlit as st
from collector import collect, SITES, FIELDS, article_url

st.set_page_config(page_title='Comment Research',layout='wide')
st.title('Comment Research 0.4')
st.caption('Экспериментальный сбор публичных комментариев. Архивная полнота не гарантируется.')
with st.form('settings'):
    names=st.multiselect('Площадки',list(SITES),default=list(SITES))
    a,b=st.columns(2)
    start=a.date_input('Начало периода',date.today()-timedelta(days=7)); end=b.date_input('Конец периода',date.today())
    mode=st.radio('Фильтр даты (UTC)',['posts','comments','both'],format_func={'posts':'Дата публикации статьи','comments':'Дата комментария','both':'Обе даты'}.get)
    lookback=st.date_input('Начало поиска старых статей (для даты комментария)',start-timedelta(days=30))
    links=st.text_area('Ссылки на публикации (необязательно, по одной на строку)',help='Для исторического сбора можно загрузить ссылки из собственного архива. Если пусто, перебирается текущая лента.')
    upload=st.file_uploader('Или TXT со ссылками',type=['txt'])
    pages=st.number_input('Лимит страниц ленты на площадку',1,500,2)
    words=st.text_input('Ключевые слова через запятую (необязательно)')
    browser=st.checkbox('Playwright для динамических страниц (требуется Chromium)',False)
    consent=st.checkbox('Я проверил условия площадок и имею право на автоматизированный сбор')
    submitted=st.form_submit_button('Начать / продолжить сбор')
if submitted:
    if not names or start>end or (mode=='comments' and lookback>start) or not consent: st.error('Проверьте площадки, даты и разрешение на сбор.'); st.stop()
    try: raw=links.splitlines()+(upload.getvalue().decode('utf-8-sig').splitlines() if upload else [])
    except UnicodeError: st.error('TXT должен быть в UTF-8'); st.stop()
    urls=[]
    for value in raw:
        if not value.strip(): continue
        u=article_url(value.strip())
        if not u: st.error('Некорректная ссылка: '+value); st.stop()
        urls.append(u)
    urls=list(dict.fromkeys(urls)); sites=[SITES[n] for n in names]; keywords=[v.strip().casefold() for v in words.split(',') if v.strip()]
    signature=hashlib.sha256(json.dumps([sites,str(start),str(end),mode,str(lookback),urls,keywords],ensure_ascii=False).encode()).hexdigest()
    if 'workdir' not in st.session_state: st.session_state.workdir=tempfile.mkdtemp(prefix='comment-research-')
    path=str(Path(st.session_state.workdir)/(signature+'.sqlite'))
    journal=[]; live=st.empty(); status=st.empty()
    def log(msg):
        journal.append(msg); live.code('\n'.join(journal[-8:]))
    def progress(site,page,n): status.info(f'{site} | страница {page} | сохранено {n}')
    def boundary(d): return datetime.combine(d,time.min,tzinfo=timezone.utc)
    rows,reports=collect(sites,boundary(start),boundary(end+timedelta(days=1)),int(pages),mode,boundary(lookback),urls,browser,keywords,log,progress,path)
    st.session_state.result=(rows,reports,journal)
if 'result' in st.session_state:
    rows,reports,journal=st.session_state.result
    if not rows: st.error('Тексты не получены. Проверьте журнал.')
    else: st.warning('Данные получены, но полнота исторической выборки не подтверждена.')
    st.metric('Получено комментариев',len(rows)); st.subheader('Отчет о сборе'); st.dataframe(pd.DataFrame(reports),hide_index=True)
    with st.expander('Журнал'): st.code('\n'.join(journal))
    df=pd.DataFrame(rows,columns=FIELDS); st.dataframe(df,hide_index=True)
    safe=df.map(lambda x: "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@','\t','\r')) else x)
    st.download_button('CSV',safe.to_csv(index=False).encode('utf-8-sig'),'comments.csv','text/csv')
    st.download_button('JSON',df.to_json(orient='records',force_ascii=False),'comments.json','application/json')
    buf=io.BytesIO(); safe.to_excel(buf,index=False); st.download_button('Excel',buf.getvalue(),'comments.xlsx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

