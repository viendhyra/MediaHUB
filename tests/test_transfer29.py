"""Жизненный цикл раздачи на временном диске, без настоящего qBittorrent."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
import download_organizer as org


class Transfers(unittest.TestCase):
    def setUp(self):
        """Изолировать базу, сеть, таймеры и пути."""
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        base=Path(td.name)
        self.file=base/'inbox/anime/Example.S01E01.mkv'
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b'video')
        self.item=dict(category='anime',hash='a'*40,progress=1,state='stalledUP',amount_left=0,
                       name=self.file.name,content_path=str(self.file))
        self.events=[]
        self.failure=''
        self.legacy=False
        for ctx in (patch.multiple(org,CACHE_DB=base/'db',INBOX=base/'inbox',MOVIES=base/'movies',TV=base/'tv',ANIME=base/'anime'),
                    patch.object(org,'login',lambda:httpx.Client(transport=httpx.MockTransport(self.handle))),
                    patch.object(org.os,'system'),patch.object(org.httpx,'post'),patch.object(org.time,'sleep')):
            ctx.start();self.addCleanup(ctx.stop)
        with org.db() as db:
            db.execute("insert into download_jobs(hash,kind,media_title,season,status) values(?,'anime','Example',1,'downloading')",(self.item['hash'],))

    def handle(self,request):
        """Проверить порядок API и наличие оригинала до удаления задачи."""
        action=request.url.path.split('/')[-1]
        if action=='info':
            return httpx.Response(200,json=[self.item] if self.item else [])
        if action=='createCategory':return httpx.Response(200)
        self.assertTrue(self.file.exists())
        self.events.append(action)
        if self.failure==action:return httpx.Response(403)
        if action=='stop' and self.legacy:return httpx.Response(404)
        if action in ('stop','pause') and self.failure!='no_stop':
            self.item['state']='pausedUP' if self.legacy else 'stoppedUP'
        if action=='delete':
            self.assertIn(b'deleteFiles=false',request.content)
            self.assertIn(b'hashes='+b'a'*40,request.content)
            if self.failure!='no_delete':self.item=None
        return httpx.Response(200)

    def status(self):
        """Проверить запись после отдельного вызова организатора."""
        with org.db() as db:return db.execute("select status from download_jobs").fetchone()[0]

    def test_order(self):
        org.main()
        self.assertEqual(self.events,['stop','delete'])
        self.assertEqual(self.status(),'organized')
        self.assertEqual(next(org.ANIME.rglob('*.mkv')).read_bytes(),b'video')
        self.assertFalse(self.file.exists())

    def test_legacy(self):
        self.legacy=True
        org.main()
        self.assertEqual(self.events,['stop','pause','delete'])
        self.assertEqual(self.status(),'organized')

    def test_incomplete(self):
        for state,p,left in [('checkingUP',1,0),('stalledUP',.99999,0),('uploading',1,1),('downloading',1,0)]:
            self.item.update(state=state,progress=p,amount_left=left)
            org.main()
        self.assertFalse(self.events)
        self.assertEqual(self.status(),'downloading')

    def test_failures(self):
        for failure in ('stop','no_stop','delete','no_delete'):
            self.failure=failure
            self.item['state']='uploading'
            self.events.clear()
            org.main()
            self.assertEqual(self.status(),'transfer_error')
            self.assertTrue(self.file.exists())
            if failure in ('stop','no_stop'):self.assertNotIn('delete',self.events)

    def test_retry(self):
        with patch.object(org,'move_merge',side_effect=OSError('busy')):
            org.main()
        self.assertIsNone(self.item)
        self.assertEqual(self.status(),'transfer_error')
        self.assertTrue(self.file.exists())
        org.main()
        self.assertEqual(self.status(),'organized')
        self.assertEqual(self.events,['stop','delete'])

    def test_wrong_path(self):
        self.item['content_path']=str(org.INBOX)
        org.main()
        self.assertFalse(self.events)
        self.assertTrue(self.file.exists())

    def test_same_size_conflict_keeps_both(self):
        target=org.ANIME/'Example/Season 01'/self.file.name
        target.parent.mkdir(parents=True)
        target.write_bytes(b'other')
        org.main()
        self.assertEqual(self.status(),'transfer_error')
        self.assertEqual(target.read_bytes(),b'other')
        self.assertEqual(self.file.read_bytes(),b'video')

    def test_changed_source_after_failure(self):
        with patch.object(org,'move_merge',side_effect=OSError('busy')):
            org.main()
        self.file.write_bytes(b'replacement')
        org.main()
        self.assertEqual(self.status(),'transfer_error')
        self.assertEqual(self.file.read_bytes(),b'replacement')

    def test_manual(self):
        self.item['category']='manual'
        org.main()
        self.assertFalse(self.events)
        self.assertTrue(self.file.exists())
