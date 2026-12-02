import io
from datetime import date, datetime, time, timedelta, timezone
import pandas as pd
import streamlit as st
from collector import collect,SITES
st.set_page_config(page_title='Comment Research',layout='wide')
st.title('Comment Research')
st.caption('Экспериментальный сбор публичных комментариев · архивная полнота не гарантируется')
with st.form('settings'):
    names=st.multiselect('Площадки',list(SITES),default=list(SITES))
    a,b=st.columns(2)
    start=a.date_input('Начало периода',date.today()-timedelta(days=7)); end=b.date_input('Конец периода',date.today())
    mode=st.radio('Фильтр даты (UTC)',['posts','comments','both'],format_func=lambda x:{'posts':'Дата публикации статьи','comments':'Дата комментария','both':'Обе даты'}[x])
    lookback=st.date_input('Начало поиска старых статей (для режима даты комментария)',start-timedelta(days=30))
    keywords=st.text_input('Ключевые слова через запятую (заголовок или комментарий)')
    minimum=st.number_input('Минимум комментариев (если счетчик известен)',0,100000,0)
    pages=st.number_input('Лимит страниц ленты на площадку',1,500,5)
    anon=st.checkbox('Псевдонимизировать авторов в пределах запуска',True)
    consent=st.checkbox('Я проверил условия площадок и имею право на автоматизированный сбор')
    go=st.form_submit_button('Начать сбор',type='primary')
if go:
    if not names or start>end or (mode=='comments' and lookback>start) or not consent:
        st.error('Проверьте даты, площадки и разрешение на сбор.')
    else:
        messages=[]; status=st.empty(); logs=st.empty()
        def log(s):
            messages.append(s); logs.code('\n'.join(messages[-15:]))
        def progress(site,page,n): status.info(f'{site}: страница {page}/{pages}; комментариев: {n}')
        midnight=lambda d:datetime.combine(d,time.min,timezone.utc)
        rows,reports=collect([SITES[n] for n in names],midnight(start),midnight(end+timedelta(days=1)),int(pages),mode,midnight(lookback),[k.strip().lower() for k in keywords.split(',') if k.strip()],int(minimum),anon,log,progress)
        st.session_state['result']=(rows,reports,messages)
        status.success('Попытка сбора завершена. Проверьте отчет об ограничениях.')
if 'result' in st.session_state:
    rows,reports,messages=st.session_state['result']; df=pd.DataFrame(rows); rep=pd.DataFrame(reports)
    st.subheader('Отчет о сборе'); st.dataframe(rep,hide_index=True)
    st.download_button('Отчет CSV',rep.to_csv(index=False).encode('utf-8-sig'),'report.csv')
    with st.expander('Журнал'): st.code('\n'.join(messages) or 'Нет сообщений')
    st.metric('Получено комментариев',len(df))
    if not df.empty:
        st.bar_chart(df.groupby('site').size()); st.dataframe(df.head(1000),hide_index=True)
        st.download_button('CSV',df.to_csv(index=False).encode('utf-8-sig'),'comments.csv')
        st.download_button('JSON',df.to_json(orient='records',force_ascii=False,date_format='iso'),'comments.json')
        safe=df.copy()
        for col in safe.columns:
            safe[col]=safe[col].map(lambda v: v.isoformat() if isinstance(v,datetime) else ("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v))
        buf=io.BytesIO()
        with pd.ExcelWriter(buf,engine='openpyxl') as writer:
            for i in range(0,len(safe),1000000): safe.iloc[i:i+1000000].to_excel(writer,index=False,sheet_name=f'Comments_{i//1000000+1}')
        st.download_button('Excel',buf.getvalue(),'comments.xlsx')
