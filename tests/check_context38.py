"""Контекстный поиск на временной БД с недоступным и доступным внешним каталогом."""
from check_discovery36 import setup
from datetime import datetime,timezone
import json,asyncio,httpx
from unittest.mock import AsyncMock


async def run():
    """Проверить реальные маршруты выбора карточек без сетевых обращений."""
    a=setup()
    year=datetime.now(timezone.utc).year
    assert all(not a.context_intent38(q) for q in ('Дюна', 'Старый фильмограф', 'Назад в будущее', 'фильм Дюна 2021', 'сериал Новый папа'))
    assert all(a.context_intent38(q) for q in ('новые корейские сериалы','интересные корейские сериалы','старый фильм про путешествия во времени'))
    with a.cache_db() as db:
        for i,(title,y,country,desc) in enumerate([('В Сеуле',year,'KR','Друзья'),('Ложный след',year,'JP','Поездка в Южную Корею'),('Старая история',1998,'KR','Старая история'),('Анонс',year+1,'KR','История')]):
            db.execute("insert into catalog(kind,mode,rank,title,year,external_id,overview,extra_json) values('tv','new',?,?,?,?,?,?)",(i+50,title,str(y),i+100,desc,json.dumps({'origin_country':[country]})))
        db.commit()
    a.context_feed38=AsyncMock(side_effect=TimeoutError)
    a.assistant_web32=AsyncMock()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',cookies={'mh_session':'offline-test'}) as client:
        async def query(q):
            """Запросить карточки через основной поиск."""
            response=await client.get('/api/assistant/search',params=dict(q=q,kind='all'))
            assert response.status_code==200,response.text[:250]
            data=response.json()
            assert not data['library'] and '/hidden' not in response.text
            return [x['title'] for x in data['catalog']]
        cards=await query('новые корейские сериалы')
        assert 'В Сеуле' in cards and not {'Ложный след','Старая история','Анонс'}.intersection(cards),cards
        assert 'Старая история' in await query('интересные корейские сериалы')
        assert 'Назад в будущее' in await query('старый фильм про путешествия во времени')
        assert not await query('старый фильм про фиолетовых крокодилов')
        a.context_feed38=AsyncMock(return_value=[dict(title='Тайна маяка',kind='movies',year=1981,overview='Космонавт ищет заброшенный маяк')])
        assert await query('старый фильм про космонавта и маяк')==['Тайна маяка']
        a.assistant_web32.assert_not_called()
    print('context38 OK')


if __name__=='__main__':asyncio.run(run())
