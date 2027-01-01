import os, unittest
from unittest.mock import patch
from pathlib import Path
import system_setup as s
from tools import pve_disk as pve
import json

class StorageMap(unittest.TestCase):
    def test_external(self):
        def read(path,*args,**kwargs):
            return '/mnt/hub2:/mnt/hub1 /mnt/media fuse.mergerfs defaults 0 0' if str(path)=='/etc/fstab' else '1 2 3 / /mnt/media rw - fuse.mergerfs 2:1 rw'
        with patch.object(s,'load_storage_config',return_value={}),patch.object(s,'media_root',return_value=Path('/mnt/media')),patch.object(Path,'read_text',read),patch.object(os,'getxattr',side_effect=OSError):
            self.assertEqual(s._media_layout(),(['/mnt/hub1','/mnt/hub2'],True,False))
            def mount(path):return (str(path),'UUID='+str(path))
            with patch.object(s,'_workspace_mount',side_effect=mount),patch.object(s,'_mount_stats',return_value={}):
                disks=[dict(mounts=[m],mounted=True) for m in ['/mnt/hub1','/mnt/hub2','/mnt/free']]
                rows=s.workspace_disk_inventory(disks,None,Path('/mnt/media'))
                self.assertEqual([x['workspaceRole'] for x in rows],['media','media','available'])
                self.assertFalse(any(x['workspaceMounts'] for x in rows[:2]))
                with patch.object(Path,'is_dir',return_value=True),patch.object(os,'access',return_value=True):
                    with self.assertRaises(ValueError):s.configure_workspace_storage('/mnt/hub1')
    def test_pve(self):
        d=dict(path='/dev/sdz',type='disk',serial='TEST',size=1234,ro=False,model='QEMU',fstype='ext4')
        def run(*a):return 'name: MediaHab\nscsi0: local:v\nscsi1: abc\nscsi2: def' if a[0]=='qm' else json.dumps({'blockdevices':[d]})
        with patch.object(pve,'run',side_effect=run),patch.object(Path,'exists',return_value=False),patch.object(Path,'glob',lambda p,x:[Path('/dev/disk/by-id/ata-TEST')] if 'by-id' in str(p) else []),patch.object(Path,'read_text',return_value=''),patch.object(Path,'iterdir',return_value=iter([])),patch.object(os.path,'realpath',return_value='/dev/sdz'):
            self.assertEqual(pve.inspect('100')[1],'scsi3')
            self.assertTrue(pve.inspect('100')[2])
            for typ in ['zfs_member','LVM2_member','linux_raid_member','swap']:
                d['fstype']=typ
                self.assertFalse(pve.inspect('100')[2])
            d.update(fstype='ext4',mountpoints=['/'])
            self.assertFalse(pve.inspect('100')[2])
    def test_confirm(self):
        item=('/dev/disk/by-id/ata-TEST','TEST','MODEL',1234,'/dev/sdz')
        with patch.object(pve.os,'geteuid',return_value=0),patch.object(pve.sys.stdin,'isatty',return_value=True),patch.object(pve,'inspect',return_value=('test','scsi3',[item])),patch.object(pve,'run',return_value='scsi3: '+item[0]+',ro=1,backup=0') as run:
            with patch('builtins.input',side_effect=['100','1','']):
                with self.assertRaises(SystemExit):pve.main()
                self.assertEqual(run.call_count,1)
            with patch('builtins.input',side_effect=['100','1','100 TEST']):pve.main()
            run.assert_any_call('qm','set','100','-scsi3',item[0]+',ro=1,backup=0')

class ProxmoxMenu(unittest.TestCase):
    def test_change_rejected(self):
        item=('/dev/disk/by-id/ata-test','TEST','MODEL',1234,'/dev/sdz')
        key=pve.fingerprint('100','MediaHab','scsi3',item)
        with patch.object(pve.os,'geteuid',return_value=0),patch.object(pve,'inspect',return_value=('MediaHab','scsi4',[item])),patch.object(pve,'attach') as attach:
            with self.assertRaises(SystemExit):pve.menu(['--attach','100',key])
            attach.assert_not_called()
    def test_same_choice(self):
        item=('/dev/disk/by-id/ata-test','TEST','MODEL',1234,'/dev/sdz')
        key=pve.fingerprint('100','MediaHab','scsi3',item)
        with patch.object(pve.os,'geteuid',return_value=0),patch.object(pve,'inspect',return_value=('MediaHab','scsi3',[item])),patch.object(pve,'attach') as attach:
            pve.menu(['--attach','100',key])
            attach.assert_called_once_with('100','MediaHab','scsi3',item)
if __name__=='__main__':unittest.main()
