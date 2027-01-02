"""Проверка разрешения постеров и резервного пути без сети."""
from check_discovery36 import setup
from PIL import Image
from unittest.mock import AsyncMock
from fastapi.responses import FileResponse
import asyncio

async def run():
    a=setup()
    low='https://static.kinoafisha.info/k/movie_posters/60/upload/movie_posters/1/abc.jpg'
    assert a.full_poster51(low)=='https://static.kinoafisha.info/upload/movie_posters/1/abc.jpg'
    for url in (low+'?token=a',low.replace('.info/','.info.example.org/')):
        assert a.full_poster51(url)==url
    small='https://image.tmdb.org/t/p/w500/demo.jpg'
    full=small.replace('w500','original')
    files={}
    for url,size in [(small,(500,750)),(full,(1200,1800))]:
        files[url]=a.MEDIA_ROOT/(url.split('/')[-2]+'.jpg')
        Image.effect_noise((150,225),55).resize(size).save(files[url])
    async def photo(url):return FileResponse(files[url])
    a.artwork=AsyncMock(side_effect=photo)
    variants=[]
    cover,score=await a.best_cover45([dict(poster=small)],public=variants)
    assert variants==[full] and score>a.poster_score45(files[small])+12
    assert a.pinned_poster(cover[len(a.PIN_PREFIX):]).path.read_bytes()==files[full].read_bytes()
    files[full].write_bytes(b'bad image')
    assert (await a.original_candidate51(small,False))[1]==small
    print('OK: original, dimensions, unchanged bytes, fallback')
asyncio.run(run())
