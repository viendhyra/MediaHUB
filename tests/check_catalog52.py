from check_discovery36 import setup
a=setup()
name='Теория большого взрыва'
show=dict(title=name,year='2007',kind='tv',source='TVmaze',poster='cover')
junk=[dict(title=x,kind='movies',source='Википедия') for x in (name,name+' (телесериал)','Пенни ('+name+')','Первая пилотная серия ('+name+')','Список эпизодов '+name)]
result=a.merge_titles50(a.clean_catalog52(dict(query=name,kind='all',library=[],catalog=junk+[show,dict(show,year=''),dict(show)])))
assert result['catalog']==[show],result
assert a.rank32('Теория бо',[show])==[show]
assert len(a.clean_catalog52(dict(query=name,catalog=[show,dict(show,year='2023')]))['catalog'])==2
print('OK: one series, no articles or duplicates, remakes retained')
