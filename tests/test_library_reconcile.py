import ast,re,unittest
from pathlib import Path
scope={'re':re}
tree=ast.parse(Path('app.py').read_text(encoding='utf-8'))
exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='reconcile_library_cards'],type_ignores=[]),'app.py','exec'),scope)
class ReconcileTests(unittest.TestCase):
    def test_orphan_matches_one_real_folder(self):
        old=dict(title='Курьер',originalTitle='Runner',year='2026',path='/old',poster='/poster')
        live=dict(title='Runner',year='2026',path='/real')
        result=scope['reconcile_library_cards']([old,live],{'/real'})
        self.assertEqual(result,[live]);self.assertEqual(live['poster'],'/poster');self.assertEqual(live['path'],'/real')
    def test_different_year_ambiguous_and_real_copies_survive(self):
        old=dict(title='Фильм',year='2000',path='/old')
        a=dict(title='Фильм',year='2001',path='/a')
        self.assertEqual(len(scope['reconcile_library_cards']([old,a],{'/a'})),2)
        a['year']='2000';b=dict(a,path='/b')
        self.assertEqual(len(scope['reconcile_library_cards']([old,a,b],{'/a','/b'})),3)
    def test_no_real_folder_preserves_card(self):
        old=dict(title='Фильм',year='2000',path='/old')
        self.assertEqual(scope['reconcile_library_cards']([old],set()),[old])
if __name__=='__main__':unittest.main()
