"""Изолированные проверки поиска и карточек без запуска Linux-служб."""
import ast
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path


SOURCE=Path(__file__).resolve().parents[1]/'app.py'
TREE=ast.parse(SOURCE.read_text(encoding='utf-8'))


def load_function(name,namespace):
    """Выполнить одну чистую функцию из серверного исходника."""
    node=next(x for x in TREE.body if isinstance(x,ast.FunctionDef) and x.name==name)
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(SOURCE),'exec'),namespace)
    return namespace[name]


class Assistant53Tests(unittest.TestCase):
    def test_request_separates_title_and_release_preferences(self):
        parse=load_function('assistant_request53',{'re':re})
        x=parse('Найди сериал Теория большого взрыва 1080p с озвучкой Кураж-Бамбей','all')
        self.assertEqual((x['title'],x['kind'],x['quality'],x['voice']),
                         ('Теория большого взрыва','tv','1080p','Кураж-Бамбей'))
        self.assertEqual(parse('Матрица (1999)','movies')['year'],'1999')
        y=parse('Найди фильм Матрица 1999 года с озвучкой Дубляж','all')
        self.assertEqual((y['title'],y['year'],y['voice']),('Матрица','1999','Дубляж'))
        self.assertEqual(parse('1984','movies')['title'],'1984')

    def test_verified_metadata_respects_manual_fields(self):
        def words(value):return ' '.join(re.findall(r'\w+',str(value or '').casefold()))
        with tempfile.TemporaryDirectory() as root:
            db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
            db.execute('create table art37(path text primary key,kind text,title text,year text,poster text,wide text,overview text)')
            db.execute('create table poster45(path text primary key,previous text,chosen text)')
            db.execute('create table art_meta53(path text primary key,kind text,source_title text,year text,display_title text,original_title text,genres_json text,rating real)')
            db.execute('insert into art37 values(?,?,?,?,?,?,?)',('/film','movies','The Example','2024','/cover.jpg','','Описание'))
            db.execute('insert into art_meta53 values(?,?,?,?,?,?,?,?)',('/film','movies','The Example','2024','Пример','The Example',json.dumps(['Драма']),7.5))
            apply=load_function('library_art37',{'words36':words,'json':json,'CACHE_DB':Path(root)/'db','Path':Path,'PIN_PREFIX':'/api/poster/'})
            item=dict(path='/film',kind='movies',title='The Example',year='2024',poster='',overview='',genres=[])
            apply(db,[item])
            self.assertEqual((item['title'],item['genres'],item['rating'],item['overview']),('Пример',['Драма'],7.5,'Описание'))
            manual=dict(path='/film',kind='movies',title='The Example',year='2024',poster='/mine.jpg',genres=['Комедия'],manualMetadata=True)
            apply(db,[manual]);self.assertEqual((manual['title'],manual['genres'],manual['poster']),('The Example',['Комедия'],'/mine.jpg'))
            other=dict(path='/film',kind='movies',title='Another',year='2024',genres=[])
            apply(db,[other]);self.assertEqual(other['title'],'Another')

    def test_audio_reads_explicit_split_field(self):
        from bs4 import BeautifulSoup
        link='magnet:?xt=urn:btih:'+'a'*40
        html=f'<dl><dt>Озвучка</dt><dd>LostFilm</dd></dl><a href="{link}">Скачать</a>'
        read=load_function('page_audio52',{'re':re,'magnet34':lambda value:value,
            'audio_options33':lambda item,kind:[item['title']]})
        self.assertEqual(read(BeautifulSoup(html,'html.parser'),[link],'tv')[link],['LostFilm'])


if __name__=='__main__':unittest.main()
