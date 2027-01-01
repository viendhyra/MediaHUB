// Проверяем передачу файла браузером и отображение прогресса без DOM-библиотек.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const html=fs.readFileSync(path.join(__dirname,'../templates/index.html'),'utf8');
const source=html.slice(html.indexOf('function wsUploadFile('),html.indexOf('$("workspaceUploadInput").onchange='));
const calls=[],status={textContent:''},toasts=[];
class FakeXHR{
 constructor(){this.upload={};this.headers={}}
 open(method,url){this.method=method;this.url=url}
 setRequestHeader(key,value){this.headers[key]=value}
 send(file){calls.push({method:this.method,url:this.url,headers:this.headers,file});this.upload.onprogress({lengthComputable:true,loaded:2,total:4});this.status=200;this.responseText='{}';this.onload()}
}
const context={XMLHttpRequest:FakeXHR,URLSearchParams,wsArea:'files',wsOwner:0,wsPath:'',wsLoad:async()=>{},toast:(value)=>toasts.push(value),$:id=>id==='workspaceActionState'?status:{classList:{contains:()=>false}}};
vm.createContext(context);vm.runInContext(source,context);
(async()=>{await context.wsUploadFiles([{name:'example.txt',size:4}]);assert.equal(calls.length,1);assert.equal(calls[0].method,'POST');assert.match(calls[0].url,/name=example.txt/);assert.equal(calls[0].headers['X-MediaHub-Auth'],'1');assert.match(status.textContent,/50%/);assert.equal(toasts.length,0);console.log('Браузерная загрузка Workspace: запрос и прогресс работают')})().catch(error=>{console.error(error);process.exitCode=1});
