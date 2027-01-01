// Проверяем, что сохранение и очистка диска не смешаны в настройках.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const html=fs.readFileSync(path.join(__dirname,'../templates/index.html'),'utf8');
const source=html.slice(html.indexOf('function renderWorkspaceDisks('),html.indexOf('$("workspaceScanDisks").onclick='));
const elements={workspaceDiskList:{innerHTML:'',querySelectorAll:()=>[]},workspaceCandidates:{textContent:''}};
const context={$:id=>elements[id],esc:value=>String(value).replaceAll('<','&lt;').replaceAll('>','&gt;'),fmt:value=>String(value)};
vm.createContext(context);vm.runInContext(source,context);
const disk={path:'/dev/sdc',name:'sdc',model:'HDD 6 TB',sizeText:'6 TB',serial:'SERIAL',eligible:true,workspaceRole:'unmounted',partitions:[{path:'/dev/sdc1',fstype:'ext4',mounts:[]}]};
context.renderWorkspaceDisks({disks:[disk],configured:false,localInstallAllowed:true});
assert.match(elements.workspaceDiskList.innerHTML,/Очистить для личных файлов/);
assert.doesNotMatch(elements.workspaceDiskList.innerHTML,/Сохранить данные ·/);
context.renderWorkspaceDisks({disks:[{...disk,eligible:false,workspaceRole:'available',workspaceMounts:[{mount:'/mnt/files',filesystem:'ext4'}]}],configured:false,localInstallAllowed:true});
assert.match(elements.workspaceDiskList.innerHTML,/Сохранить данные · \/mnt\/files/);
assert.doesNotMatch(elements.workspaceDiskList.innerHTML,/Очистить для личных файлов/);
context.renderWorkspaceDisks({disks:[disk],configured:true,localInstallAllowed:true});
assert.doesNotMatch(elements.workspaceDiskList.innerHTML,/Очистить для личных файлов/);
console.log('Выбор дисков Workspace: сохранение и очистка разделены');
