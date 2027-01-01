#!/usr/bin/env python3
import os,re,shutil,sqlite3,time,json,hashlib,filecmp
from pathlib import Path
from datetime import datetime,timezone
import httpx,secrets,subprocess
from contextlib import contextmanager

QBIT_URL=os.getenv("QBIT_URL","http://127.0.0.1:8080")
QBIT_USER=os.getenv("QBIT_USER","")
QBIT_PASS=os.getenv("QBIT_PASS","")
CACHE_DB=Path(os.getenv("MEDIAHUB_CACHE_DB","/var/lib/mediahub/cache.db"))
INBOX=Path(os.getenv("INBOX_ROOT","/mnt/media/inbox"))
MOVIES=Path(os.getenv("MOVIES_ROOT","/mnt/media/movies"))
TV=Path(os.getenv("TV_ROOT","/mnt/media/tv"))
ANIME=Path(os.getenv("ANIME_ROOT","/mnt/media/anime"))


def clean_title(name):
    s=Path(name).stem.replace("_"," ").replace("."," ")
    s=re.split(r'\bS\d{1,2}(?:E\d{1,3})?\b',s,maxsplit=1,flags=re.I)[0]
    s=re.split(r'\b(2160p|1080p|720p|WEB[- ]?DL|WEBRip|BluRay|BDRip|HDTV|HEVC|x264|x265|HDR|REMUX)\b',s,maxsplit=1,flags=re.I)[0]
    s=re.sub(r'\b(19|20)\d{2}\b.*$','',s).strip()
    # «Фильм (2001)» после отсечения года оставлял висящую скобку.
    return re.sub(r'\s+',' ',s).strip(" -_.([") or Path(name).stem

SEASON_WORDS={"перв":1,"втор":2,"трет":3,"четв":4,"пят":5,"шест":6,"седьм":7,
              "восьм":8,"девят":9,"десят":10}

def season_number(name):
    """Тот же разбор сезона, что и в app.py: S04E1-24, Сезон 4, 4 сезон, 4x01,
    а также «[ТВ-2]» и «второй сезон» из аниме-раздач. Без номера — 1."""
    return season_hint(name) or 1

def season_hint(name):
    """Номер сезона, только если он действительно указан в имени; иначе None."""
    text=" "+re.sub(r"[._]+"," ",name or "")+" "
    for pattern in (
        r"(?<![a-zа-я0-9])s\s*(\d{1,3})(?=\s*(?:e\s*\d|[^0-9a-zа-я]|$))",
        r"(?:seasons?|сезон)\s*(\d{1,3})(?![0-9])",
        r"(?<![a-zа-я0-9])(\d{1,3})\s*(?:-?[йяе]\w{0,2}\s*)?сезон",
        r"(?<![a-zа-я0-9])(\d{1,2})x\d{1,3}(?![0-9])",
        r"(?<![a-zа-я0-9])(?:тв|tv)\s*[-–—]?\s*(\d{1,2})(?![0-9])",
        r"(?<![a-zа-я0-9])(\d{1,2})\s*(?:-?(?:st|nd|rd|th))?\s+season",
    ):
        m=re.search(pattern,text,re.I)
        if m:
            n=int(m.group(1))
            if 0<n<=200:
                return n
    for word,value in SEASON_WORDS.items():
        if re.search(r"(?<![a-zа-я])"+word+r"\w*\s+сезон",text,re.I):
            return value
    return None

def year_of(name):
    m=re.search(r'\b((?:19|20)\d{2})\b',name or "")
    return m.group(1) if m else ""

def norm_folder_key(name):
    s=re.sub(r'\s*\((?:19|20)\d{2}\)\s*$','',(name or "").strip())
    return re.sub(r'[^0-9a-zа-яё]+','',s.casefold())

def movie_folder_name(title,year=""):
    """Имя папки фильма: «Название (Год)», как ждёт Jellyfin."""
    base=re.sub(r'\s+',' ',(title or "").strip()).strip(" -_.")
    if not base:
        return ""
    if re.search(r'\((?:19|20)\d{2}\)\s*$',base):
        return base
    inner=year_of(base)
    if inner:
        base=re.sub(r'\s*\b'+inner+r'\b\s*$','',base).strip(" -_.") or base
        year=year or inner
    year=str(year or "").strip()[:4]
    return f"{base} ({year})" if re.fullmatch(r'(?:19|20)\d{2}',year) else base

def movie_folder(title,year=""):
    """Папка фильма в медиатеке: уже существующая или новая «Название (Год)».

    Годится и папка без года, созданная прошлыми версиями, но не папка того же
    фильма с другим годом — ремейк должен лежать отдельно.
    """
    wanted=movie_folder_name(title,year)
    if not wanted:
        wanted=(title or "").strip() or "Без названия"
    want_year=year_of(wanted)
    key=norm_folder_key(wanted)
    if (MOVIES/wanted).is_dir() or not key:
        return MOVIES/wanted
    try:
        for child in MOVIES.iterdir():
            if not child.is_dir() or norm_folder_key(child.name)!=key:
                continue
            have_year=year_of(child.name)
            if not have_year or not want_year or have_year==want_year:
                return child
    except Exception:
        pass
    return MOVIES/wanted

def season_root_source(src):
    if not src.is_dir(): return False
    try:
        return any(x.is_dir() and re.match(r'^(?:season\s*\d+|s\d{1,2})\b',x.name,re.I) for x in src.iterdir())
    except Exception:return False

def _season_folder_number(name):
    """Season number when `name` itself looks like a season folder (Season 02, S2, ...)."""
    if re.match(r'^(?:season\s*\d+|s\d{1,2})\b',name,re.I):
        return season_number(name)
    return None

def _remap_season_relpath(rel):
    """Same rule as app.py: merge mismatched season-folder spellings onto
    "Season NN" instead of letting them sit as a duplicate sibling folder."""
    parts=rel.parts
    if len(parts)>1:
        n=_season_folder_number(parts[0])
        if n:
            return Path(f"Season {n:02d}",*parts[1:])
    return rel

def dest_for(src,kind,title,season,year=""):
    # У файла в запасе имя без расширения: папка «Фильм.mkv» никому не нужна.
    title=(title or "").strip() or clean_title(src.name) or (src.stem if src.is_file() else src.name)
    if kind=="movies":
        # У фильма всегда своя папка «Название (Год)»: и одиночный файл, и
        # папка раздачи переезжают в неё, поэтому в корне movies не остаётся
        # голых видеофайлов без карточки.
        folder=movie_folder(title,year_of(title) or year or year_of(src.name))
        return folder/src.name if src.is_file() else folder
    root=ANIME if kind=="anime" else TV
    if season_root_source(src): return root/title
    season_dir=root/title/f"Season {max(1,int(season or 1)):02d}"
    return season_dir/src.name if src.is_file() else season_dir

def move_merge(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    if not dst.exists():
        shutil.move(str(src),str(dst)); return
    if src.is_file():
        if dst.exists() and filecmp.cmp(src,dst,shallow=False):
            src.unlink(); return
        raise RuntimeError(f"Конфликт: {dst}")
    # preflight
    for f in src.rglob('*'):
        if not f.is_file(): continue
        t=dst/_remap_season_relpath(f.relative_to(src))
        if t.exists() and (not t.is_file() or f.stat().st_size!=t.stat().st_size):
            raise RuntimeError(f"Конфликт: {t}")
    for f in [p for p in src.rglob('*') if p.is_file()]:
        t=dst/_remap_season_relpath(f.relative_to(src)); t.parent.mkdir(parents=True,exist_ok=True)
        if t.exists():
            if not filecmp.cmp(f,t,shallow=False):raise RuntimeError(f"Конфликт: {t}")
            f.unlink()
        else: shutil.move(str(f),str(t))
    for d in sorted([p for p in src.rglob('*') if p.is_dir()],key=lambda p:len(p.parts),reverse=True):
        try:d.rmdir()
        except OSError:pass
    try:src.rmdir()
    except OSError:pass

VIDEO_EXTS={".mkv",".mp4",".avi",".m4v",".ts",".m2ts",".mts",".mov",".webm",
            ".vob",".iso",".img",".mpg",".mpeg",".m2v",".wmv",".flv",".divx",
            ".rmvb",".3gp",".ogm",".mk3d",".asf",".f4v",".wtv"}
DISC_MARKERS={"bdmv","video_ts","avchd"}
EXTRA_DIR_WORDS=("sample","extra","bonus","featurette","behind the scenes","trailer","доп.","доп ","дополнит","бонус","трейлер")

def _is_extra(f,root):
    """Сэмпл, трейлер или бонус раздачи — не отдельный фильм коллекции."""
    try:parents=f.relative_to(root).parts[:-1]
    except ValueError:parents=()
    if any(p.casefold().startswith(EXTRA_DIR_WORDS) for p in parents):return True
    return bool(re.search(r'(?<![a-zа-я])(sample|trailer|трейлер|тизер)(?![a-zа-я])',f.stem,re.I))

def _episode_like(name):
    """Похоже на серию сериала, а не на отдельный фильм."""
    return bool(re.search(r'(?<![a-z0-9])(s\d{1,2}\s*e\d{1,3}|\d{1,2}x\d{2,3}|e\d{2,3}|ep\.?\s*\d{1,3})(?![0-9])|сери[яи]|episode',name,re.I))

def part_label_title(label):
    """Название и год фильма из имени файла или папки части коллекции.

    Номер части в начале («01. », «2 - ») отбрасывается; «1917.2019» и «21.2008»
    так не режутся — после номера должна идти буква.
    """
    label=re.sub(r'^\s*\d{1,2}\s*[.)\-_]\s*(?=[^\W\d_])','',label or "")
    # Год — последнее «19xx/20xx» не в начале имени: у «1917.2019» это 2019, а не название.
    years=[m for m in re.finditer(r'(?<!\d)((?:19|20)\d{2})(?!\d)',label) if m.start()>0]
    head=label[:years[-1].start()] if years else label
    s=re.sub(r'\[(.*?)\]',' ',head.replace("_"," ").replace("."," "))
    s=re.split(r'\b(2160p|1080p|720p|WEB[- ]?DL|WEBRip|BluRay|BDRip|HDTV|HEVC|x264|x265|HDR|REMUX)\b',s,maxsplit=1,flags=re.I)[0]
    return re.sub(r'\s+',' ',s).strip(" -_.(["),years[-1].group(1) if years else ""

def collection_parts(src):
    """Фильмы раздачи-коллекции («Гарри Поттер: 8 фильмов») или [] для одного фильма.

    Коллекцией считается папка с двумя и больше полноразмерными видео, которые
    различаются названием или годом. Серии сериала, части одного фильма
    (CD1/CD2), Blu-ray-структура и сэмплы коллекцией не считаются — такие
    раздачи раскладываются как раньше, одной папкой.
    """
    if not src.is_dir():return []
    try:
        if any(d.is_dir() and d.name.casefold() in DISC_MARKERS for d in src.rglob('*')):return []
        videos=[f for f in src.rglob('*') if f.is_file() and f.suffix.lower() in VIDEO_EXTS]
        sizes={f:f.stat().st_size for f in videos}
    except OSError:
        return []
    main=[f for f in videos if not _is_extra(f,src)]
    if len(main)<2:return []
    largest=max(sizes[f] for f in main)
    # Фильм коллекции — не меньше трети самого большого файла: бонусы обычно короче.
    main=sorted((f for f in main if sizes[f]>=largest*0.3),key=lambda f:str(f).casefold())
    if len(main)<2 or sum(_episode_like(f.name) for f in main)*2>=len(main):return []
    parts=[]
    for f in main:
        # Своя подпапка у фильма — её имя обычно точнее имени файла.
        own=f.parent if f.parent!=src and sum(g.parent==f.parent for g in main)==1 else None
        title,year=part_label_title(f.stem)
        if own:
            dir_title,dir_year=part_label_title(own.name)
            if dir_year or not year:title,year=dir_title or title,dir_year or year
        parts.append({"file":f,"dir":own,"title":title,"year":year})
    keys={(re.sub(r'\d+','',norm_folder_key(p["title"])),p["year"]) for p in parts}
    if len(keys)<len(parts) or not all(norm_folder_key(p["title"]) for p in parts):return []
    return parts

def _sidecars(video,root):
    """Субтитры и внешние дорожки фильма: файлы раздачи с тем же началом имени."""
    stem=video.stem.casefold()
    out=[]
    for f in root.rglob('*'):
        if f.is_file() and f!=video and f.suffix.lower() not in VIDEO_EXTS and f.name.casefold().startswith(stem+"."):
            out.append(f)
    return out

def collection_plan(src,parts):
    """Куда переедет каждый фильм коллекции.

    Возвращает переносы [(источник, назначение)] и папки фильмов по порядку частей.
    """
    plan=[];folders=[]
    own_dirs={p["dir"] for p in parts if p["dir"]}
    for p in parts:
        folder=movie_folder(p["title"],p["year"]);folders.append(folder)
        if p["dir"]:
            plan.append((p["dir"],folder));continue
        plan.append((p["file"],folder/p["file"].name))
        plan+=[(side,folder/side.name) for side in _sidecars(p["file"],src) if side.parent not in own_dirs]
    return plan,folders

def _plan_conflicts(plan):
    """Проверить все переносы до первого: коллекция не должна разъехаться наполовину."""
    for s,d in plan:
        files=[(s,d)] if s.is_file() else [(f,d/f.relative_to(s)) for f in s.rglob('*') if f.is_file()]
        for f,t in files:
            if t.exists() and (not t.is_file() or f.stat().st_size!=t.stat().st_size):
                raise RuntimeError(f"Конфликт: {t}")

def organize_collection(src,parts,collection_title):
    """Разложить коллекцию: у каждого фильма своя папка «Название (Год)».

    Бонусы, оставшиеся после фильмов, уходят в отдельную папку
    «<коллекция> — доп. материалы», мелочь вроде .nfo остаётся во входящих.
    Возвращает список итоговых папок фильмов.
    """
    plan,folders=collection_plan(src,parts)
    _plan_conflicts(plan)
    for s,d in plan:
        if s.exists():move_merge(s,d)
    left=[f for f in src.rglob('*') if f.is_file() and f.suffix.lower() in VIDEO_EXTS]
    if left:
        name=(clean_title(collection_title+".mkv") or "Коллекция")+" — доп. материалы"
        move_merge(src,MOVIES/name)
    elif src.exists():
        # Обложка и .nfo раздачи — к первому фильму, чтобы в медиатеке не оставалась
        # пустая папка коллекции. При совпадении имён мелочь просто остаётся на месте.
        try:move_merge(src,folders[0])
        except (OSError,RuntimeError):pass
    return folders

COLLECTION_TABLES=(
    """create table if not exists library_collections(
        id integer primary key autoincrement,kind text not null,title text not null,
        created_at text,updated_at text)""",
    """create table if not exists library_collection_items(
        collection_id integer not null,path text not null,position integer not null default 0,
        primary key(collection_id,path))""",
)
COLLECTION_WORDS=r'\b(коллекция|collection|трилогия|trilogy|дилогия|квадрилогия|квадрология|антология|anthology|сага|saga|все части|complete)\b'

def collection_name(titles,fallback=""):
    """Имя коллекции: общее начало названий фильмов («Гарри Поттер»),
    иначе имя раздачи без слов «коллекция», «трилогия» и т. п."""
    words=[t.split() for t in titles if t]
    common=[]
    for group in zip(*words):
        if len({w.casefold().strip(".:,-") for w in group})!=1:break
        common.append(group[0])
    # «Гарри Поттер и …» — союз в конце общего начала не нужен.
    while common and (len(common[-1].strip(".:,-"))<=2 or common[-1].casefold().strip(".:,-") in {"and","the","of"}):
        common.pop()
    name=" ".join(common).strip(" .:,-")
    if len(name)>=3:return name
    s=re.sub(COLLECTION_WORDS,"",clean_title((fallback or "")+".mkv"),flags=re.I)
    return re.sub(r'\s+',' ',s).strip(" .:,-/") or "Коллекция"

def collection_key(path):
    """Путь проекта в том виде, в каком его хранит медиатека."""
    return str(Path(path).resolve()).rstrip("/")

def save_collection(con,kind,title,paths):
    """Создать коллекцию из папок проектов в заданном порядке; возвращает её id.

    Фильм состоит не больше чем в одной коллекции: из прежней он уходит,
    опустевшие коллекции удаляются.
    """
    for sql in COLLECTION_TABLES:con.execute(sql)
    keys=list(dict.fromkeys(collection_key(p) for p in paths if p))
    stamp=datetime.now(timezone.utc).isoformat()
    cid=con.execute("insert into library_collections(kind,title,created_at,updated_at) values(?,?,?,?)",
                    (kind,(title or "").strip() or "Коллекция",stamp,stamp)).lastrowid
    set_collection_items(con,cid,keys)
    return cid

def set_collection_items(con,cid,paths):
    """Заменить состав коллекции, сохранив порядок `paths`."""
    keys=list(dict.fromkeys(collection_key(p) for p in paths if p))
    con.execute("delete from library_collection_items where collection_id=?",(cid,))
    for path in keys:
        con.execute("delete from library_collection_items where path=?",(path,))
    con.executemany("insert into library_collection_items(collection_id,path,position) values(?,?,?)",
                    [(cid,p,i) for i,p in enumerate(keys)])
    con.execute("delete from library_collections where id not in (select distinct collection_id from library_collection_items)")

def films_word(n):
    """«1 фильм», «2 фильма», «5 фильмов»."""
    n=abs(int(n))
    if n%10==1 and n%100!=11:return f"{n} фильм"
    if 2<=n%10<=4 and not 12<=n%100<=14:return f"{n} фильма"
    return f"{n} фильмов"

def db():
    CACHE_DB.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(CACHE_DB,timeout=8); con.row_factory=sqlite3.Row
    con.execute("pragma busy_timeout=8000")
    con.execute("""create table if not exists download_jobs(
        hash text primary key,kind text not null,media_title text,season integer,
        release_title text,category text,status text,created_at text,
        completed_at text,final_path text,error text)""")
    # «По какой сезон» для раздач с несколькими сезонами; старые базы получают колонку при первом запуске.
    try:con.execute("alter table download_jobs add column season_to integer not null default 0")
    except sqlite3.OperationalError:pass
    con.execute("""create table if not exists activity_log(
        id integer primary key autoincrement,at text not null,action text not null,
        title text,details text,ok integer not null default 1)""")
    con.commit(); return con

def login():
    """Подключиться к qBittorrent.

    Установщик отключает авторизацию qBittorrent для localhost, поэтому пары
    логин/пароль обычно нет. Раньше организатор в этом случае молча выходил —
    и скачанные файлы никто не переносил в медиатеку.
    """
    c=httpx.Client(timeout=12)
    if QBIT_USER and QBIT_PASS:
        try:
            r=c.post(QBIT_URL+"/api/v2/auth/login",data={"username":QBIT_USER,"password":QBIT_PASS})
            if r.text.strip()=="Ok.":
                return c
        except Exception as e:
            print("qBittorrent login failed:",e)
        c.close(); return None
    try:
        r=c.get(QBIT_URL+"/api/v2/app/version")
        if r.status_code<300:
            return c
        print("qBittorrent requires authentication, but QBIT_USER/QBIT_PASS are empty")
    except Exception as e:
        print("qBittorrent is unreachable:",e)
    c.close(); return None

SPECIALS_RE=re.compile(r"^\W*(?:specials?|extras?\s*episodes?|ova|oad|sp|спецвыпуски?|спешл\w*)\W*$",re.I)

def season_folder_hint(name):
    """Номер сезона по имени папки: «Season 2», «Сезон 2», «[ТВ-2]», «S02»; Specials/OVA — сезон 0."""
    if SPECIALS_RE.match(name or ""):
        return 0
    return season_hint(name)

def _natural_key(name):
    return [int(x) if x.isdigit() else x.casefold() for x in re.split(r"(\d+)",name)]

def season_plan(src,season_from=0,season_to=0):
    """Раскладка раздачи с несколькими сезонами.

    Возвращает список (файл, сезон или None, путь внутри папки сезона) либо None,
    если в раздаче один сезон — тогда она раскладывается как раньше.
    Сезон берётся из папок («Сезон 2», «[ТВ-2]», «Season 02») или из имени файла
    (S02E05, 2x05). Если номеров нет, но задан диапазон «с — по» и подпапок с видео
    ровно столько, сколько сезонов, папки по порядку становятся сезонами.
    Файл без номера идёт за сезоном своей верхней папки, иначе — в корень тайтла.
    """
    if not src.is_dir():
        return None
    files=sorted((f for f in src.rglob("*") if f.is_file()),key=lambda f:_natural_key(str(f.relative_to(src))))
    videos=[f for f in files if f.suffix.lower() in VIDEO_EXTS]
    if not videos:
        return None
    found={}
    for f in files:
        parts=f.relative_to(src).parts
        hit=None
        for i,part in enumerate(parts[:-1]):
            n=season_folder_hint(part)
            if n is not None:
                hit=(n,Path(*parts[i+1:]),"folder");break
        if hit is None:
            n=season_hint(Path(parts[-1]).stem)
            hit=(n,Path(*parts),"file") if n is not None else (None,Path(*parts),"")
        found[f]=hit
    seasons={found[f][0] for f in videos if found[f][0] is not None}
    if len(seasons)<2:
        tops=sorted({f.relative_to(src).parts[0] for f in videos if len(f.relative_to(src).parts)>1},key=_natural_key)
        loose=any(len(f.relative_to(src).parts)==1 for f in videos)
        if seasons or loose or not (season_to>season_from>=0) or len(tops)!=season_to-season_from+1:
            return None
        order={name:season_from+i for i,name in enumerate(tops)}
        plan=[]
        for f in files:
            parts=f.relative_to(src).parts
            if len(parts)>1 and parts[0] in order: plan.append((f,order[parts[0]],Path(*parts[1:])))
            else: plan.append((f,None,Path(*parts)))
        return plan
    # Сезон верхней папки — по большинству её видео: туда же уходят файлы без номера.
    votes={}
    for f in videos:
        parts=f.relative_to(src).parts
        if len(parts)>1 and found[f][0] is not None:
            votes.setdefault(parts[0],{}).setdefault(found[f][0],0)
            votes[parts[0]][found[f][0]]+=1
    top_season={k:max(v,key=v.get) for k,v in votes.items()}
    # Папки, где все видео одного сезона (например «Part 1» внутри пака), в путь сезона не попадают.
    folder_seasons={}
    for f in videos:
        rel=f.relative_to(src)
        for i in range(1,len(rel.parts)):
            folder_seasons.setdefault(Path(*rel.parts[:i]),set()).add(found[f][0])
    plan=[]
    for f in files:
        n,rel,how=found[f]
        parts=f.relative_to(src).parts
        if n is None and len(parts)>1:
            n=top_season.get(parts[0])
        if how=="file":
            start=0
            for i in range(1,len(parts)):
                if folder_seasons.get(Path(*parts[:i]))=={n}: start=i
                else: break
            rel=Path(*parts[start:])
        plan.append((f,n,rel))
    return plan

def apply_season_plan(plan,base):
    """Перенести файлы по плану в папку тайтла; конфликты проверяются до первого переноса."""
    targets=[(f,base/(Path(f"Season {n:02d}")/rel if n is not None else rel)) for f,n,rel in plan]
    for f,t in targets:
        if t.exists() and (not t.is_file() or t.stat().st_size!=f.stat().st_size):
            raise RuntimeError(f"Конфликт: {t}")
    moved=0
    for f,t in targets:
        t.parent.mkdir(parents=True,exist_ok=True)
        if t.exists():
            if not filecmp.cmp(f,t,shallow=False):raise RuntimeError(f"Конфликт: {t}")
            f.unlink()
        else: shutil.move(str(f),str(t)); moved+=1
    return moved,sorted({n for _,n,_ in plan if n is not None})

def remove_empty_dirs(root):
    """Удалить опустевшие папки раздачи после переноса."""
    if not root.is_dir(): return
    for d in sorted([p for p in root.rglob("*") if p.is_dir()],key=lambda p:len(p.parts),reverse=True):
        try:d.rmdir()
        except OSError:pass
    try:root.rmdir()
    except OSError:pass

def mark_removed_jobs(con,jobs,torrents,now=None):
    """Раздачу удалили из qBittorrent вручную — снять с задачи «скачивается», иначе она висит в загрузках вечно.
    Пустой список не трогаем: qBittorrent сразу после запуска ещё не загрузил раздачи; свежие задачи ждут час."""
    present={str(t.get("hash") or "").lower() for t in torrents}
    if not present:return False
    cutoff=(now or datetime.now(timezone.utc).timestamp())-3600;changed=False
    for h,job in jobs.items():
        if job.get("status")!="downloading" or str(h).lower() in present:continue
        try:created=datetime.fromisoformat(str(job.get("created_at") or "")).timestamp()
        except ValueError:created=0
        if created<cutoff:
            con.execute("update download_jobs set status='removed',error=? where hash=?",("Раздача удалена из qBittorrent",h));changed=True
    return changed


def _complete(t):
    """Только полностью скачанные данные, не проверка и не перемещение qBit."""
    return (t.get('state') in {'uploading','forcedUP','stalledUP','queuedUP','stoppedUP','pausedUP'}
            and t.get('progress') == 1 and t.get('amount_left') == 0)


def _source(t):
    """Не переносить корень, чужую папку или ссылку вместо содержимого задачи."""
    raw=t.get('content_path') or ''
    if not raw and t.get('save_path') and t.get('name') and Path(t['name']).name==t['name']:
        raw=str(Path(t['save_path'])/t['name'])
    path=Path(raw)
    root=INBOX.resolve()
    if not path.is_absolute() or path.is_symlink() or not path.exists():
        raise ValueError('Нет доступного пути раздачи')
    path=path.resolve()
    if t.get('save_path') and path==Path(t['save_path']).resolve():
        raise ValueError('Нельзя перенести всю папку загрузок')
    if root not in path.parents or path in {root/k for k in ('movies','tv','anime','manual')}:
        raise ValueError('Ожидался файл или папка раздачи внутри входящих')
    if not (path.is_file() or path.is_dir()) or (path.is_dir() and any(f.is_symlink() for f in path.rglob('*'))):
        raise ValueError('Неподдерживаемый тип файла или ссылка')
    return path


def _fingerprint(path):
    """Различить повтор переноса и подмену содержимого после сбоя."""
    digest=hashlib.sha256()
    files=[path] if path.is_file() else sorted(f for f in path.rglob('*') if f.is_file())
    if not files:raise ValueError('Папка загрузки пуста')
    for f in files:
        st=f.stat()
        digest.update(repr((str(f),st.st_size,st.st_mtime_ns)).encode())
    return digest.hexdigest()


def _info(c,h):
    """Проверить ответ клиента, не считая ошибку API отсутствием задачи."""
    r=c.get(QBIT_URL+'/api/v2/torrents/info',params={'hashes':h})
    r.raise_for_status()
    rows=r.json()
    if not isinstance(rows,list) or len(rows)>1 or (rows and rows[0].get('hash','').lower()!=h):
        raise ValueError('Неожиданный ответ qBittorrent')
    return rows[0] if rows else None


def _detach(c,con,t,content):
    """Остановить, сохранить план, удалить только задачу и проверить результат."""
    h=t['hash']
    if t['state'] not in {'pausedUP','stoppedUP'}:
        r=c.post(QBIT_URL+'/api/v2/torrents/stop',data={'hashes':h})
        if r.status_code in (404,405):
            r=c.post(QBIT_URL+'/api/v2/torrents/pause',data={'hashes':h})
        r.raise_for_status()
    for _ in range(12):
        current=_info(c,h)
        if current and current.get('state') in {'pausedUP','stoppedUP'}:break
        time.sleep(.25)
    else:raise RuntimeError('Остановка не подтверждена')
    if not _complete(current) or current.get('category')!=t['category'] or _source(current)!=content:
        raise RuntimeError('Раздача изменилась во время остановки')
    payload=json.dumps(dict(hash=h,category=t['category'],content_path=str(content),name=t.get('name'),stamp=_fingerprint(content)))
    con.execute('insert or replace into transfer_queue(hash,payload) values(?,?)',(h,payload))
    con.execute("update download_jobs set status='detaching',error='' where hash=?",(h,))
    con.commit()
    c.post(QBIT_URL+'/api/v2/torrents/delete',data={'hashes':h,'deleteFiles':'false'}).raise_for_status()
    for _ in range(12):
        if _info(c,h) is None:return
        time.sleep(.25)
    raise RuntimeError('Удаление задачи не подтверждено')


def episode_number32(item):
    """Распознать только однозначную нумерацию, не принимать разрешение за серию."""
    name=Path(item['name']).stem
    season=item.get('season')
    folder=re.match(r'(?i)^(?:сезон|season|s)[ ._-]*(\d{1,3})(?!\d)',item.get('folder') or '')
    if season is None:season=int(folder[1]) if folder else 1
    hits=list(re.finditer(r'(?i)(?<![a-z0-9])(?:S(\d{1,3})[ ._-]*E|(\d{1,3})x)(\d{1,4})(?!\d)',name))
    if len(hits)>1:return None
    if hits:
        m=hits[0]
        if re.match(r'(?i)^[ ._]*(?:E\d|S\d+E|[-–—+&,]\s*E?\d)',name[m.end():]):return None
        number=int(m[1] or m[2])
        if (item.get('season') is not None or folder) and number!=season:return None
        return number,int(m[3])
    name=re.sub(r'\[[^]]*\]','',name).strip()
    m=re.fullmatch(r'(?i)(?:.*? - |.*?\b(?:ep(?:isode)?|серия|e)[ ._-]*)?(\d{1,3})(?:v\d+)?',name)
    return (season,int(m[1])) if m else None


def _episode_key36(f,base,default=None):
    """Проверить также сезон во вложенной папке, мультисерии и бонусы не заменять."""
    rel=f.relative_to(base)
    hints={season_folder_hint(p) for p in rel.parts[:-1]}-{None}
    if len(hints)>1 or _is_extra(f,base):raise ValueError(f'Неоднозначная серия: {f.name}')
    key=episode_number32(dict(name=f.name,season=next(iter(hints),default)))
    if not key or min(key)<1 or not f.stat().st_size:raise ValueError(f'Нет точного номера серии: {f.name}')
    return key


def _signature36(f):
    """Сигнатура для player_saved и /api/player/project."""
    st=f.stat()
    return f'{st.st_size}:{st.st_mtime_ns}'


def episode_manifest36(root,season):
    """Запомнить только подтверждённые файлы, не давать право на замену всей папки."""
    if not root.is_dir() or root.resolve()!=root:raise ValueError('Ожидалась папка без ссылок')
    out={}
    for f in root.rglob('*'):
        if f.is_symlink():raise ValueError('Ссылка внутри тайтла')
        if not f.is_file() or f.name.startswith('.') or f.suffix.lower() not in VIDEO_EXTS:continue
        s,n=_episode_key36(f,root)
        if s!=season:continue
        if str(n) in out:raise ValueError(f'Несколько версий серии {n}')
        out[str(n)]=[str(f),_signature36(f)]
    return out


def _subscription36(con,root,kind,season,h):
    """Проверить владельца загрузки и подписку; без манифеста можно только добавлять."""
    if kind not in ('anime','tv') or not con.execute(
        "select 1 from sqlite_master where type='table' and name='episode_replace36'").fetchone():return None
    return con.execute("""select w.uid,r.manifest,w.total from episode_watch32 w
        left join episode_replace36 r using(uid,path,season)
        join download_owners d on d.user_id=w.uid and d.hash=?
        join download_jobs j on j.hash=d.hash and j.kind=? and j.media_title=? and j.season=w.season
        join accounts a on a.id=w.uid
        join library_cache l on l.path=w.path and l.kind=? and l.has_file=1
        left join title_owners o on o.path=w.path
        where w.path=? and w.season=? and (o.user_id=w.uid or (o.user_id is null and a.is_admin=1))""",
        (h,kind,root.name,kind,str(root),season)).fetchone()


def _duration36(f):
    """Отклонить битый контейнер, постер вместо видео или неизвестную длину."""
    data=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file','-select_streams','V:0',
                         '-show_entries','stream=codec_name:format=duration','-of','json',str(f)],
                        timeout=15,capture_output=True,check=True)
    info=json.loads(data.stdout)
    duration=float(info['format']['duration'])
    if not info['streams'] or not 0<duration<86400:raise ValueError('Видео не проверено')
    return duration


def _stage36(src,dst):
    """Подготовить соседний файл, в том числе на другом диске в mergerfs."""
    try:os.link(src,dst)
    except OSError:
        with src.open('rb') as inp,dst.open('xb') as out:
            try:
                shutil.copyfileobj(inp,out,1024*1024)
                out.flush();os.fsync(out.fileno())
                shutil.copystat(src,dst)
            except Exception:
                dst.unlink()
                raise


def _episode_batch36(con,root,kind,season,h,src,multi):
    """Публикация новых файлов и отпечатков истории единым пакетом с откатом при ошибке."""
    approval=_subscription36(con,root,kind,season,h)
    if not approval:
        yield False
        return
    if multi:raise ValueError('Для обновления выберите раздачу одного сезона')
    manifest=json.loads(approval['manifest'] or '{}')
    current=episode_manifest36(root,season)
    fingerprint=_fingerprint(src)
    incoming=[src] if src.is_file() else sorted(f for f in src.rglob('*') if f.is_file())
    planned=[];numbers=set();targets=set();retained=set()
    for f in incoming:
        rel=f.relative_to(src) if f!=src else Path(f.name)
        if any(p.startswith('.') for p in rel.parts):raise ValueError('Скрытые файлы в раздаче')
        if len(rel.parts)>1 and season_folder_hint(rel.parts[0])==season:rel=Path(*rel.parts[1:])
        dst=root/f'Season {season:02d}'/rel
        if dst.resolve()!=dst:raise ValueError('Недопустимый путь назначения')
        old=None
        if f.suffix.lower() in VIDEO_EXTS:
            s,n=_episode_key36(f,src if f!=src else src.parent,season)
            if s!=season or n in numbers or (approval['total'] and n>approval['total']):
                raise ValueError(f'Проверьте сезон и номер серии: {f.name}')
            numbers.add(n)
            existing=current.get(str(n))
            if existing:
                dst=Path(existing[0]);old=existing[1]
                if filecmp.cmp(f,dst,shallow=False):continue
                if str(n) not in manifest:
                    # Отдельная версия или серия, появившаяся после подписки извне.
                    retained.add(f)
                    continue
                if existing!=manifest[str(n)]:raise ValueError('Файл изменился. Подтвердите замену заново')
                if f.suffix.lower()!=dst.suffix.lower():raise ValueError('Для замены нужен тот же контейнер')
                duration=_duration36(dst)
                if abs(_duration36(f)-duration)>max(1,duration*.08):raise ValueError('Отличается длительность серии')
            else:_duration36(f)
        elif dst.exists() and dst.is_file() and not dst.is_symlink() and filecmp.cmp(f,dst,shallow=False):continue
        if dst.resolve()!=dst or dst in targets or (not old and dst.exists()):raise ValueError(f'Конфликт: {dst}')
        targets.add(dst)
        planned.append((f,dst,old))
    if not numbers:raise ValueError('Нет серий для обновления')
    temporary=[];published=[];ok=False
    try:
        staged=[]
        for f,dst,old in planned:
            dst.parent.mkdir(parents=True,exist_ok=True)
            tmp=dst.with_name('.mh-'+secrets.token_hex(12)+'.new')
            _stage36(f,tmp);temporary.append(tmp)
            if tmp.stat().st_size!=f.stat().st_size:raise ValueError('Неполная копия')
            staged.append((tmp,dst,old))
        if _fingerprint(src)!=fingerprint:raise ValueError('Файлы раздачи изменились')
        con.execute('begin immediate')
        if _subscription36(con,root,kind,season,h)!=approval or episode_manifest36(root,season)!=current:
            raise ValueError('Настройки или файлы изменились во время проверки')
        for tmp,dst,old in staged:
            if dst.resolve()!=dst:raise ValueError('Путь изменился')
            backup=None
            if old:
                if _signature36(dst)!=old:raise ValueError('Файл изменился')
                backup=tmp.with_suffix('.old')
                os.link(dst,backup)
                try:os.replace(tmp,dst)
                except Exception:
                    backup.unlink()
                    raise
            else:os.link(tmp,dst)
            published.append((dst,backup))
            if old:
                for table in ('account_playback_history','playback_history'):
                    con.execute(f'update {table} set signature=? where path=? and project=? and signature=?',
                                (_signature36(dst),str(dst),str(root),old))
        after=episode_manifest36(root,season)
        added=after.keys()-current.keys()
        if added:con.execute('delete from account_watched where project=?',(str(root),))
        # Не принимать за одобренные серии, подменённые сторонним приложением.
        approved={n:v for n,v in after.items() if n not in current or
                  (manifest.get(n)==current[n] and (int(n) in numbers or current[n]==v))}
        con.execute('update episode_replace36 set manifest=? where uid=? and path=? and season=?',
                    (json.dumps(approved),approval['uid'],str(root),season))
        if retained:
            con.execute("""insert into activity_log(at,action,title,details,ok)
                values(?,'episode-skipped',?,?,1)""",(datetime.now(timezone.utc).isoformat(),root.name,
                f'Сохранены прежние версии серий. Вариантов осталось во входящих: {len(retained)}'))
        yield 'added' if added else 'replaced'
        con.commit()
        ok=True
    finally:
        if not ok:
            con.rollback()
            for dst,backup in reversed(published):
                if backup:os.replace(backup,dst)
                else:dst.unlink()
        for f in temporary+([b for _,b in published if b] if ok else []):
            try:f.unlink(missing_ok=True)
            except OSError:print('Не удалось удалить временный файл:',f)
    try:
        if _fingerprint(src)==fingerprint:
            for f in incoming:
                if f not in retained:f.unlink()
            remove_empty_dirs(src)
    except (OSError,ValueError):print('Проверьте оставшиеся файлы раздачи:',src)


episode_batch36=contextmanager(_episode_batch36)


def main():
    """Разложить завершённые загрузки qBittorrent по медиатеке."""
    for p in [INBOX/"movies",INBOX/"tv",INBOX/"anime",INBOX/"manual",MOVIES,TV,ANIME]: p.mkdir(parents=True,exist_ok=True)
    c=login()
    if not c:
        print("qBittorrent is not reachable; organizer skipped")
        return

    # Keep category save paths deterministic.
    for cat,path in {"movies":INBOX/"movies","tv":INBOX/"tv","anime":INBOX/"anime","manual":INBOX/"manual"}.items():
        r=c.post(QBIT_URL+"/api/v2/torrents/createCategory",data={"category":cat,"savePath":str(path)})
        if r.status_code>=300:
            c.post(QBIT_URL+"/api/v2/torrents/editCategory",data={"category":cat,"savePath":str(path)})

    try:
        response=c.get(QBIT_URL+"/api/v2/torrents/info")
        response.raise_for_status()
        torrents=response.json()
        if not isinstance(torrents,list):raise ValueError("Некорректный список задач")
    except Exception as e:
        print("qBittorrent list failed:",e); c.close(); return

    with db() as con:
        jobs={r["hash"]:dict(r) for r in con.execute("select * from download_jobs").fetchall()}
        # Год карточки, если торрент добавляли со страницы тайтла: он попадёт в имя
        # папки фильма, даже когда в названии раздачи года нет.
        meta_years={}
        try:
            for r in con.execute("select hash,year from download_meta").fetchall():
                if r["year"]: meta_years[r["hash"]]=str(r["year"])[:4]
        except Exception:
            pass
        changed=False
        organized_any=False
        con.execute("create table if not exists transfer_queue(hash text primary key,payload text not null)")
        pending={r["hash"]:json.loads(r["payload"]) for r in con.execute("select * from transfer_queue")}
        live={t["hash"].lower():t for t in torrents if re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}",t.get("hash") or "")}
        for h,t in {**pending,**live}.items():
            cat=t.get("category") or ""
            if cat not in {"movies","tv","anime"}:continue
            if h in live and not _complete(t):continue
            job=jobs.get(h,{})
            if job.get("status")=="organized":continue
            t=dict(t,hash=h)
            title=job.get("media_title") or t.get("name") or ""
            try:
                content=_source(t)
                if h in pending and (pending[h]["category"]!=cat or pending[h]["content_path"]!=str(content) or pending[h]["stamp"]!=_fingerprint(content)):
                    raise RuntimeError("Состав файлов изменился. Проверьте входящие и библиотеку")
                if h not in live and _info(c,h) is not None:continue
                title=(job.get("media_title") or "").strip() or clean_title(t.get("name") or content.name)
                season=int(job.get("season") or 0) or season_number(t.get("name") or content.name)
                # Несколько фильмов в одной раздаче — у каждого своя карточка, а не одна
                # «папка с восемью сериями» под именем того фильма, со страницы которого скачали.
                parts=collection_parts(content) if cat=="movies" else []
                # Пак из нескольких сезонов: каждый файл — в свой «Season NN», а не все в первый.
                seasons=season_plan(content,season,int(job.get("season_to") or 0)) if cat in {"tv","anime"} else None
                dest=None if parts else ((ANIME if cat=="anime" else TV)/title if seasons else dest_for(content,cat,title,season,meta_years.get(h,"")))
                if title in ('.','..') or Path(title).name!=title or not title:
                    raise ValueError("Недопустимое название папки")
                if dest and {'movies':MOVIES,'anime':ANIME,'tv':TV}[cat].resolve() not in dest.resolve().parents:
                    raise ValueError("Путь вне библиотеки")
                con.execute("insert or ignore into download_jobs(hash,kind,media_title,season,release_title,category,status,created_at) values(?,?,?,?,?,?,?,?)",
                            (h,cat,title,season,t.get("name"),cat,"downloading",datetime.now(timezone.utc).isoformat()))
                con.commit()
                for other_hash,other in live.items():
                    if other_hash==h or not other.get("content_path"):continue
                    other_path=Path(other["content_path"]).resolve()
                    if content==other_path or content in other_path.parents or other_path in content.parents:
                        raise RuntimeError("Раздачи используют общие файлы")
                if h in live:
                    _detach(c,con,t,content)
                if _source(t)!=content:
                    raise RuntimeError("Источник изменился после остановки")
                con.execute("update download_jobs set status='moving',error='' where hash=?",(h,))
                con.commit()
                project=(ANIME if cat=='anime' else TV)/title
                with episode_batch36(con,project,cat,season,h,content,seasons) as updated:
                    if updated:
                        dest=project
                    elif parts:
                        folders=organize_collection(content,parts,t.get("name") or content.name)
                        # Карточка со страницы (постер, описание) относится к одному фильму —
                        # привязываем её только к нему, а не ко всей коллекции.
                        want=norm_folder_key(title)
                        dest=next((f for f in folders if norm_folder_key(f.name)==want),None)
                        # Фильмы раздачи сразу собраны в коллекцию библиотеки — видно, что это одна серия.
                        save_collection(con,"movies",collection_name([p["title"] for p in parts],t.get("name") or content.name),folders)
                        print("collection:",", ".join(f.name for f in folders))
                    elif seasons:
                        moved,numbers=apply_season_plan(seasons,dest)
                        remove_empty_dirs(content)
                        print("seasons:",", ".join(str(n) for n in numbers))
                    else:
                        move_merge(content,dest)
                    con.execute("delete from transfer_queue where hash=?",(h,))
                    stamp=datetime.now(timezone.utc).isoformat()
                    if updated=='replaced':
                        con.execute('insert or replace into meta(key,value) values(?,?)',('episode-replaced:'+h,stamp))
                    con.execute("insert or replace into download_jobs(hash,kind,media_title,season,release_title,category,status,created_at,completed_at,final_path,error) values(?,?,?,?,?,?,?,?,?,?,?)",
                                (h,cat,title,season,t.get("name") or "",cat,"organized",job.get("created_at") or stamp,stamp,str(dest or ""),""))
                    details=(f"Коллекция: {films_word(len(folders))} — "+", ".join(f.name for f in folders)) if parts else                     (f"Сезоны {', '.join(str(n) for n in numbers)} — {dest}" if seasons else str(dest))
                    con.execute("insert into activity_log(at,action,title,details,ok) values(?,?,?,?,1)",(stamp,"organized",title,details));changed=True;organized_any=True
                    print(f"organized: {t.get('name')} -> {dest}")
            except Exception as e:
                stamp=datetime.now(timezone.utc).isoformat()
                con.rollback()
                con.execute("update download_jobs set status='transfer_error',error=? where hash=?",(str(e),h))
                if job.get("error")!=str(e):
                    con.execute("insert into activity_log(at,action,title,details,ok) values(?,?,?,?,0)",(stamp,"organizer-error",title,str(e)))
                changed=True
                print("organize failed:",e)
            con.commit()
        changed=mark_removed_jobs(con,{h:j for h,j in jobs.items() if h not in pending},torrents) or changed
        if changed: con.commit()
    c.close()

    # Refresh Jellyfin and local cache best-effort — only when something actually
    # moved. Refreshing on every idle minute risked colliding with the next run's
    # refresh and cancelling Jellyfin's own post-scan cleanup mid-flight, which is
    # how a removed title could keep reappearing in its library instead of being
    # purged for good.
    if organized_any:
        try:httpx.post("http://127.0.0.1:8090/api/refresh-jellyfin",timeout=5)
        except Exception:pass
        os.system("systemctl start mediahub-local-cache.service >/dev/null 2>&1 || true")

if __name__=="__main__":
    main()
