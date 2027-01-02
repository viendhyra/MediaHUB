"""Проверка оформления загрузки без сети, qBittorrent и рабочей базы."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import io
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from test_page_import import load_parser


class DownloadCardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scope = load_parser()
        self.cards = [{'title': 'Дюна', 'originalTitle': 'Dune', 'year': 2021,
                       'overview': 'История семьи Атрейдесов.', 'poster': 'https://image.test/dune.jpg',
                       'catalog': 'tmdb', 'externalId': 438631}]
        self.searches = []
        async def tmdb(title, kind, **kwargs):
            self.searches.append((title, kind))
            return self.cards
        self.scope.update(TMDB_KEY='test', tmdb_search=tmdb)

    async def test_exact_original_title_and_year_replace_tracker_artwork(self):
        result = await self.scope['enrich_page_meta']({'title': 'Dune.2021.1080p.WEB-DL',
            'poster': 'https://tracker.test/banner.jpg', 'overview': 'Download torrent for free',
            'suggestedCategory': 'movies'}, prefer_catalog=True)
        self.assertEqual((result['title'], result['year']), ('Дюна', 2021))
        self.assertEqual(result['poster'], self.cards[0]['poster'])
        self.assertEqual(result['metadataStatus'], 'matched')
        self.assertTrue(all(kind == 'movies' for _, kind in self.searches))

    async def test_similar_title_or_nearby_year_is_rejected(self):
        for title, year in [('Dune', '2020'), ('Dune Part Two', '2021')]:
            result = await self.scope['enrich_page_meta']({'title': title, 'year': year,
                'suggestedCategory': 'movies'}, prefer_catalog=True)
            self.assertFalse(result['catalogMatched'])
            self.assertNotIn('poster', result)

    async def test_ambiguous_remakes_never_take_first_result(self):
        self.cards += [{**self.cards[0], 'year': 1984, 'externalId': 841}]
        result = await self.scope['enrich_page_meta']({'title': 'Dune', 'suggestedCategory': 'movies'}, True)
        self.assertEqual(result['metadataStatus'], 'needs_choice')
        self.assertFalse(result['catalogMatched'])

    async def test_weak_poster_is_replaced_even_with_full_description(self):
        result = await self.scope['enrich_page_meta']({'title': 'Дюна', 'year': 2021,
            'overview': 'Моё описание', 'poster': 'https://tracker.test/banner.jpg',
            'posterWeak': True, 'suggestedCategory': 'movies'})
        self.assertEqual(result['poster'], self.cards[0]['poster'])
        self.assertEqual(result['overview'], 'Моё описание')

    async def test_cached_card_does_not_wait_for_unavailable_network(self):
        def cached(aliases, kind): return self.cards
        async def offline(*args): raise AssertionError('Network must not be used for a complete exact cached card')
        self.scope.update(_card_cached_candidates=cached, tmdb_search=offline, TMDB_KEY='')
        result = await self.scope['enrich_page_meta']({'title': 'Dune', 'year': 2021, 'suggestedCategory': 'movies'}, True)
        self.assertEqual(result['metadataStatus'], 'matched')
        self.assertEqual(result['metadataSource'], 'cache')
        self.assertEqual(result['title'], 'Дюна')

    async def test_partial_cache_without_year_does_not_guess_a_remake(self):
        self.scope.update(_card_cached_candidates=lambda aliases, kind: self.cards, TMDB_KEY='')
        result = await self.scope['enrich_page_meta']({'title': 'Dune', 'suggestedCategory': 'movies'}, True)
        self.assertFalse(result['catalogMatched'])
        self.assertEqual(result['metadataStatus'], 'needs_choice')

    async def test_network_failure_is_reported_as_unavailable(self):
        async def offline(*args, **kwargs): raise ConnectionError('offline')
        self.scope.update(tmdb_search=offline, _card_cached_candidates=lambda *args: [])
        result = await self.scope['enrich_page_meta']({'title': 'Dune', 'year': 2021, 'suggestedCategory': 'movies'}, True)
        self.assertEqual(result['metadataStatus'], 'unavailable')
        self.assertFalse(result['catalogMatched'])

    async def test_file_upload_persists_card_and_canonical_import_title(self):
        con = sqlite3.connect(':memory:')
        con.execute('create table download_meta(hash,title,year,poster,overview,source_url,created_at)')
        con.execute('create table download_jobs(hash,kind,media_title,season,release_title,category,status,created_at,error,season_to)')
        @contextmanager
        def db(): yield con
        class Qbit:
            polls = 0
            async def get(self, url):
                self.polls += 1
                return SimpleNamespace(json=lambda: [] if self.polls == 1 else [{'hash': 'a'*40, 'name': 'Dune.2021.1080p'}])
            async def post(self, *args, **kwargs): return SimpleNamespace(status_code=200, text='Ok.')
            async def aclose(self): pass
        async def login(): return Qbit()
        async def page(*args, **kwargs): return [], {'title': 'Wrong tracker banner'}
        self.scope.update(schedule_art45=lambda *args:None,download_request=AsyncMock(return_value={"category":"movies","savepath":"/inbox/movies"}),cache_db=db, qbit_login=login, QBIT_URL='http://qbit.test',
            torrent_links_from_page=page, _magnet_hash=lambda value: '',
            season_number=lambda name: 0, season_range_end=lambda start, end: end,
            family_mark_download=lambda digest: None, log_activity=lambda *args: None,
            datetime=datetime, timezone=timezone)
        file = self.scope['UploadFile'](filename='release.torrent', file=io.BytesIO(b'd4:infodee'))
        with patch.object(asyncio, 'sleep', AsyncMock()):
            result = await self.scope['torrent_upload'](file=file, magnet='', page_url='https://tracker.test/1',
                category='movies', media_title='Dune', media_year='2021', season=0, season_to=0,
                paused='0', selected_url='', page_token='')
        self.assertTrue(result['metadataSaved'])
        self.assertEqual(result['metadataStatus'], 'matched')
        self.assertEqual(con.execute('select title,year,poster,overview from download_meta').fetchone(),
            ('Дюна', 2021, self.cards[0]['poster'], self.cards[0]['overview']))
        self.assertEqual(con.execute('select media_title from download_jobs').fetchone(), ('Дюна',))
        con.close()


if __name__ == '__main__': unittest.main()
