#!/usr/bin/env python3
"""Run interactively on one standalone PVE host. Only read-only passthrough."""
import json, os, re, subprocess, sys, hashlib
from pathlib import Path

def run(*args):
    return subprocess.check_output(args, text=True, timeout=20)

def check(value, msg):
    if not value:
        raise SystemExit(msg)

def inspect(vm):
    check(re.fullmatch('[1-9][0-9]{2,8}', vm), 'Неверный VMID')
    check(not Path('/etc/pve/corosync.conf').exists(), 'Кластеры не поддерживаются')
    conf = run('qm','config',vm)
    check(not re.search(r'^(lock:|template: 1)',conf,re.M),'ВМ заблокирована или шаблон')
    name = re.search('^name: (.*)$',conf,re.M)
    check(name,'Нет имени ВМ')
    slot = next((f'scsi{i}' for i in range(1,31) if not re.search(f'^scsi{i}:',conf,re.M)),None)
    check(slot,'Нет свободного SCSI')
    refs='\n'.join(p.read_text() for p in Path('/etc/pve/nodes').glob('*/*/*.conf'))
    refs+='\n'+Path('/etc/fstab').read_text()+'\n'+Path('/etc/pve/storage.cfg').read_text()
    for path in re.findall(r'/dev/[A-Za-z0-9_./:+-]+',refs):
        refs+='\n'+os.path.realpath(path)
    rows=json.loads(run('lsblk','-Jbp','-o','PATH,TYPE,SIZE,MODEL,SERIAL,FSTYPE,UUID,PARTUUID,MOUNTPOINTS,RO'))['blockdevices']
    choices=[]
    for d in rows:
        path=d['path']
        if d['type']!='disk' or not d.get('serial') or not d.get('size') or d['ro']:continue
        nodes=[d]+d.get('children',[])
        if any(n.get('type') not in ('disk','part') or n is not d and n.get('children') or
               any(n.get('mountpoints') or []) or (n.get('fstype') or '').lower() not in ('','ext4','ntfs','xfs','exfat','vfat') or
               any(str(n[k]) in refs for k in ('path','uuid','partuuid') if n.get(k)) or
               any((Path('/sys/class/block')/Path(n['path']).name/'holders').iterdir()) for n in nodes):continue
        ids=sorted(p for p in Path('/dev/disk/by-id').glob('*') if re.fullmatch(r'(ata|nvme|wwn|usb)-[a-zA-Z0-9._:+-]+',p.name) and os.path.realpath(p)==path)
        if not ids or any(p.name in refs for p in ids):continue
        choices.append((str(ids[0]),d['serial'],d['model'],d['size'],path))
    return name[1],slot,choices

def fingerprint(vm,name,slot,item):
    return hashlib.sha256(json.dumps([vm,name,slot,item]).encode()).hexdigest()

def menu(args):
    check(os.geteuid()==0,'Нужен администратор узла')
    if args==['--vms']:
        result=[]
        for line in run('qm','list').splitlines():
            cols=line.split()
            if len(cols)>=3 and cols[0].isdecimal():
                result.append(dict(id=cols[0],name=cols[1],state=cols[2]))
        print(json.dumps(result))
        return
    check(len(args) in (2,3),'Неполная команда')
    vm=args[1]
    name,slot,items=inspect(vm)
    options=[dict(id=fingerprint(vm,name,slot,item),model=item[2],serial=item[1],gb=round(item[3]/10**9,1),slot=slot) for item in items]
    if args[0]=='--choices':
        print(json.dumps(options))
        return
    check(len(args)==3 and args[0]=='--attach','Неверное действие')
    match=[i for i in items if fingerprint(vm,name,slot,i)==args[2]]
    check(len(match)==1,'Состав дисков или ВМ изменился. Начни заново.')
    attach(vm,name,slot,match[0])

def main():
    check(os.geteuid()==0 and sys.stdin.isatty(),'Запусти в Shell узла Proxmox от root')
    print(run('qm','list'))
    vm=input('VMID MediaHUB: ').strip()
    name,slot,items=inspect(vm)
    print('ВМ',vm,name,'·',slot,'· только чтение')
    for i,(ident,serial,model,size,path) in enumerate(items,1):
        print(i,model,serial,round(size/10**9,1),'GB',ident)
    check(items,'Нет подходящих свободных дисков. Занятые диски и ZFS исключены.')
    idx=input('Номер диска в списке, Enter — отмена: ')
    check(idx.isdecimal() and 1<=int(idx)<=len(items),'Отмена')
    item=items[int(idx)-1]
    attach(vm,name,slot,item)

def attach(vm,name,slot,item):
    cmd=['qm','set',vm,'-'+slot,item[0]+',ro=1,backup=0']
    print('ВМ',vm,name,'·',slot,'·',item[2],item[1], '· только чтение')
    print(' '.join(cmd))
    print('Диск не входит в бэкап ВМ. Проверь, что диск не нужен другим системам. Локальная привязка ограничит миграцию.')
    token=vm+' '+item[1]
    check(input('Для подтверждения введи '+token+': ')==token,'Отмена')
    name2,slot2,items2=inspect(vm)
    check((name,slot)==(name2,slot2) and item in items2,'Состав изменился. Отмена')
    print(run(*cmd))
    line=next((x for x in run('qm','config',vm).splitlines() if x.startswith(slot+': ')),'')
    check(item[0] in line and 'ro=1' in line,'Проверь конфигурацию ВМ вручную. Не повторяй команду.')
    print(line,'\nПроверь диск в Debian. ВМ не перезапускалась.')
if __name__=='__main__':
    if len(sys.argv)>1: menu(sys.argv[1:])
    else: main()
