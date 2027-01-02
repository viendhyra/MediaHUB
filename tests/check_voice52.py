"""Проверки звука на локальных HTML без загрузок и реальной сети."""
import asyncio,httpx
from bs4 import BeautifulSoup
from unittest.mock import AsyncMock
from check_discovery36 import setup

async def run():
    a=setup()
    m,n=['magnet:?xt=urn:btih:'+c*40 for c in 'ab']
    page='https://rutor.info/torrent/123'
    html=f'<p><b>Перевод:</b> Русский дубляж</p><p>Субтитры: LostFilm</p><a href="{m}">Пример</a>'
    a.web_get34=AsyncMock(return_value=httpx.Response(200,request=httpx.Request('GET',page),content=html.encode(),headers={'content-type':'text/html;charset=utf-8'}))
    base=dict(title='Пример S01 1080p',indexer='RuTor',sourcePage=page,directWeb34=True,detail52=True,protocol='torrent',seeders=1)
    rows=[dict(base,guid=m),dict(base,guid=n)]
    await a.detail_audio52(rows,'tv')
    assert a.web_get34.await_count==1 and rows[0]['pageAudio52']==['Русский дубляж'] and 'pageAudio52' not in rows[1],rows
    soup=BeautifulSoup(f'<p>Перевод: Дубляж</p><table><tr><td>Озвучка: LostFilm</td><td><a href="{n}">2</a></td></tr></table>','html.parser')
    audio=a.page_audio52(soup,[m,n],'tv')
    assert 'LostFilm' in audio[n] and not audio.get(m) and 'Русский дубляж' not in audio[n]
    a.direct34=AsyncMock(return_value=(rows+ [dict(base,guid=m,seeders=12,indexer='Зеркало')],2))
    data=await a.assistant_releases32('Пример','tv')
    assert len(data['items'])==2 and data['items'][0]['audioLabel']=='Русский дубляж' and data['items'][0]['seeders']==12,data
    print('voice52 OK')

if __name__=='__main__':asyncio.run(run())
