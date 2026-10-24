"""Раздачи с несколькими сезонами: каждый файл попадает в свой «Season NN»."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path


def load_organizer():
    """download_organizer.py без запуска самого организатора."""
    spec=importlib.util.spec_from_file_location("organizer_under_test",Path(__file__).parents[1]/"download_organizer.py")
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class SeasonPackTests(unittest.TestCase):
    def setUp(self):
        """Временная раздача и папка тайтла."""
        self.org=load_organizer()
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.src=self.root/"Show.S01-S03.1080p";self.dest=self.root/"tv"/"Show"

    def tearDown(self):
        self.temp.cleanup()

    def make(self,*names):
        """Создать файлы раздачи с разным размером, чтобы не путались при переносе."""
        for i,name in enumerate(names):
            f=self.src/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(b"x"*(i+1))

    def layout(self,season_from=0,season_to=0):
        """Применить план и вернуть пути внутри папки тайтла."""
        plan=self.org.season_plan(self.src,season_from,season_to)
        if plan is None:return None
        self.org.apply_season_plan(plan,self.dest);self.org.remove_empty_dirs(self.src)
        return sorted(str(p.relative_to(self.dest)).replace(os.sep,"/") for p in self.dest.rglob("*") if p.is_file())

    def test_russian_season_folders(self):
        """Папки «Сезон 1», «2 сезон», «[ТВ-3]» раскладываются по своим сезонам."""
        self.make("Сезон 1/e01.mkv","2 сезон/e01.mkv","[ТВ-3]/e01.mkv")
        self.assertEqual(self.layout(),["Season 01/e01.mkv","Season 02/e01.mkv","Season 03/e01.mkv"])
        self.assertFalse(self.src.exists())

    def test_flat_folder_with_episode_tags(self):
        """Все серии в одной папке: сезон берётся из S02E05 и 3x01."""
        self.make("Show.S01E01.mkv","Show.S02E05.mkv","Show 3x01.mkv")
        self.assertEqual(self.layout(),["Season 01/Show.S01E01.mkv","Season 02/Show.S02E05.mkv","Season 03/Show 3x01.mkv"])

    def test_external_audio_keeps_its_folder(self):
        """Озвучка в подпапке студии остаётся рядом с серией своего сезона."""
        self.make("Show.S01E01.mkv","Show.S02E01.mkv","Sound [Cuba77]/Show.S02E01.mka","Show.nfo")
        self.assertEqual(self.layout(),["Season 01/Show.S01E01.mkv","Season 02/Show.S02E01.mkv","Season 02/Sound [Cuba77]/Show.S02E01.mka","Show.nfo"])

    def test_part_folders_are_not_kept(self):
        """Папка, где все серии одного сезона («Part 1»), в путь сезона не попадает."""
        self.make("Part 1/Show.S01E01.mkv","Part 2/Show.S02E01.mkv")
        self.assertEqual(self.layout(),["Season 01/Show.S01E01.mkv","Season 02/Show.S02E01.mkv"])

    def test_range_maps_unnamed_folders_in_order(self):
        """Без номеров, но с диапазоном 2–4: три папки по порядку становятся сезонами 2, 3, 4."""
        self.make("Книга первая/01.mkv","Книга вторая/01.mkv","Книга третья/01.mkv")
        plan=self.org.season_plan(self.src,2,4)
        names={f.parent.name:n for f,n,_ in plan}
        self.assertEqual(sorted(names.values()),[2,3,4])

    def test_specials_folder_is_season_zero(self):
        """Specials — «Season 00», как ждёт медиатека."""
        self.make("Show.S01E01.mkv","Specials/Show OVA.mkv")
        self.assertEqual(self.layout(),["Season 00/Show OVA.mkv","Season 01/Show.S01E01.mkv"])

    def test_single_season_keeps_old_layout(self):
        """Обычная раздача одного сезона и раздача без номеров не трогаются новым правилом."""
        self.make("Show.S02E01.mkv","Show.S02E02.mkv")
        self.assertIsNone(self.org.season_plan(self.src))
        self.make("01.mkv")
        self.assertIsNone(self.org.season_plan(self.src,1,3))

    def test_conflict_is_checked_before_moving(self):
        """Чужой файл с тем же именем в медиатеке останавливает перенос до первого файла."""
        self.make("Сезон 1/e01.mkv","Сезон 2/e01.mkv")
        (self.dest/"Season 02").mkdir(parents=True);(self.dest/"Season 02"/"e01.mkv").write_bytes(b"other")
        plan=self.org.season_plan(self.src)
        with self.assertRaises(RuntimeError):self.org.apply_season_plan(plan,self.dest)
        self.assertTrue((self.src/"Сезон 1"/"e01.mkv").exists())

    def test_season_number_still_defaults_to_one(self):
        """Прежний разбор сезона по названию раздачи не изменился."""
        self.assertEqual(self.org.season_number("Show [ТВ-2] 1080p"),2)
        self.assertEqual(self.org.season_number("Show 1080p"),1)
        self.assertIsNone(self.org.season_hint("Show 1080p"))


if __name__=="__main__":
    unittest.main()
