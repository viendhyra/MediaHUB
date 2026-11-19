'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('templates/index.html','utf8');
const source=html.split('<script id="gamesRuntimeSource" type="text/plain">')[1].split('</script>')[0];
function setup(controls='shooter',quality='balanced',fetcher=null,extra={}){
 const events=[],native=[],retro=[],listeners={},timers=[];
 const preferences={quality,fps:60,volume:70,muted:false,controls,touch:'on',opacity:.28,scale:1,sensitivity:1,orientation:'auto',buttons:[],customLayout:false};
 const canvas={style:{},getBoundingClientRect:()=>({left:0,top:0,width:1000,height:600}),dispatchEvent:e=>events.push(e)};
 class Event{constructor(type,options={}){this.type=type;Object.assign(this,options)}}
 const doc={title:'Half-Life',readyState:'loading',getElementById:id=>id==='mediahub-game-boot'?{textContent:JSON.stringify({gameId:'game',adapter:'profile:halflife',detectedControls:controls,preferences,portalOrigin:'https://hub.example',...extra.boot,preferences:{...preferences,...extra.boot?.preferences}})}:null,querySelector:()=>canvas,querySelectorAll:()=>[],addEventListener:()=>{}};
 const window={fetch:fetcher||(()=>Promise.reject(Error('unused'))),innerWidth:1280,innerHeight:720,devicePixelRatio:1,addEventListener:(name,callback)=>listeners[name]=callback,dispatchEvent:e=>events.push(e),requestAnimationFrame:()=>{},EJS_emulator:controls==='gamepad'?{gameManager:{simulateInput:(...args)=>retro.push(args)}}:undefined};Object.assign(window,extra.window||{});window.parent=window;
 const context={URL,Headers,Response,ReadableStream,ArrayBuffer,Uint8Array,DOMException,Event,ProgressEvent:Event,AbortController,TextDecoder,Blob,location:{href:"https://games.example/play/game/web/index.html",origin:"https://games.example"},window,document:doc,navigator:{getGamepads:()=>[],...extra.navigator},performance:{now:extra.now||(()=>100)},CustomEvent:Event,KeyboardEvent:Event,MouseEvent:Event,console,Set,Map,WeakMap,Array,Object,Math,JSON,setTimeout:callback=>{timers.push(callback);if(fetcher)queueMicrotask(callback)},clearTimeout,setInterval,clearInterval};
 // В этой минимальной DOM-модели готовый игровой экран задаётся без вызова браузерного ready().
 vm.runInNewContext(extra.playing?source.replace("started=false,editing=false,panelOpen=true", "started=true,editing=false,panelOpen=false"):source,context);return {listeners,navigator:context.navigator,api:window.MediaHubGameRuntime,events,native,retro,window,timers,doc};
}
{
 const {api,events}=setup();
 api.action('Space',true,'finger-1');api.action('Space',true,'finger-2');api.action('Space',false,'finger-1');
 assert.equal(events.filter(e=>e.type==='keydown').length,1);assert.equal(events.filter(e=>e.type==='keyup').length,0);
 api.action('Space',false,'finger-2');assert.equal(events.filter(e=>e.type==='keyup').length,1);
 assert.equal(events.find(e=>e.type==='keydown').keyCode,32);
 api.updateStick('left',1,-1);assert.deepEqual(events.filter(e=>e.type==='keydown').slice(-2).map(e=>e.code),['KeyD','KeyW']);
 api.release();assert.equal(events.filter(e=>e.type==='keyup').length,3);
}
{
 const {api,native}=setup();api.attachXash({em:{Module:{calledRun:true}},Cmd_ExecuteString:cmd=>native.push(cmd)});native.length=0;
 api.action('KeyW',true,'finger');api.action('Space',true,'finger');api.release();
 for(const cmd of ['+forward','+jump','-forward','-jump'])assert.ok(native.includes(cmd),cmd);
 const args=Array.from(api.xashArgs(['-windowed']));assert.ok(args.includes('1280'));assert.ok(args.includes('720'));assert.ok(args.includes('+fps_max'));
}
{
 const {api,events}=setup('cursor');api.action('mouse:2',true,'touch');api.action('mouse:2',false,'touch');
 assert.deepEqual(events.filter(e=>['mousedown','mouseup','contextmenu'].includes(e.type)).map(e=>[e.type,e.button,e.buttons]),[['mousedown',2,2],['mouseup',2,0],['contextmenu',2,0]]);
}
{
 const {api,retro}=setup('gamepad');api.action('pad:0',true,'touch');api.action('pad:0',false,'touch');
 assert.deepEqual(retro,[[0,8,1],[0,8,0]]);retro.length=0;api.updateStick('left',-1,0);api.release();assert.deepEqual(retro,[[0,6,1],[0,6,0]]);
}
{const {api}=setup('shooter','performance');assert.deepEqual(Array.from(api.renderSize()),[853,480]);}
{const {api,native,timers,doc}=setup();doc.title='WebXash';const engine={em:{Module:{calledRun:false}},Cmd_ExecuteString:cmd=>native.push(cmd)};api.attachXash(engine);assert.equal(native.length,0);assert.equal(timers.length,1);engine.em.Module.calledRun=true;doc.title='Half-Life';timers.shift()();assert.ok(native.includes('fps_max 60'));}
console.log('Game runtime: multi-touch owners, release, WASD, Xash commands, mouse buttons, EmulatorJS input OK');

(async()=>{let attempts=0;const {api}=setup('cursor','balanced',async()=>{attempts++;return {ok:true,headers:{get:key=>key==='content-length'?'3':null},arrayBuffer:async()=>attempts===1?new Uint8Array([1]).buffer:new Uint8Array([1,2,3]).buffer}});const bytes=await api.fetchGameFile('/test');assert.deepEqual(Array.from(bytes),[1,2,3]);assert.equal(attempts,2);console.log('Game download retry: truncated body recovered OK')})().catch(error=>{console.error(error);process.exitCode=1});

// Минимальная асинхронная модель IndexedDB: данные живут между двумя экземплярами runtime.
function persistentParts(){const data=new Map();const db={transaction(){const transaction={objectStore(){return {get(key){return operation(()=>data.get(key))},put(value,key){return operation(()=>{data.set(key,value);return key})}}}};function operation(action){const request={};queueMicrotask(()=>{request.result=action();request.onsuccess?.();queueMicrotask(()=>transaction.oncomplete?.())});return request}return transaction}};return {data,open(){const request={};queueMicrotask(()=>{request.result=db;request.onsuccess?.()});return request}}}
(async()=>{
 const store=persistentParts(),part=2097152,bytes=new Uint8Array(part+17).fill(42),calls=[];let failures=1;
 const fetcher=async input=>{const url=new URL(input,'https://games.example');if(!url.searchParams.has('offset'))return Response.json({size:bytes.length,chunkSize:part,version:'version-one',type:'application/octet-stream'});const offset=Number(url.searchParams.get('offset'));calls.push(offset);if(offset===part&&failures-->0)throw Error('network lost');return new Response(bytes.slice(offset,offset+part))};
 const extra={boot:{resourceUrl:'/resource',packageVersion:'version-one'},window:{indexedDB:store}};
 let runtime=setup('cursor','balanced',fetcher,extra);
 assert.deepEqual(new Uint8Array(await (await runtime.window.fetch('https://games.example/play/game/web/big.bin')).arrayBuffer()),bytes);
 assert.deepEqual(calls,[0,part,part]);assert.equal(store.data.size,2);
 runtime=setup('cursor','balanced',fetcher,extra);
 assert.deepEqual(new Uint8Array(await (await runtime.window.fetch('https://games.example/play/game/web/big.bin')).arrayBuffer()),bytes);
 assert.equal(calls.length,3,'Повторный запуск не скачивает сохранённые части');
 const partial=persistentParts();partial.data.set([...store.data.keys()][0],store.data.values().next().value);
 const resumed=setup('cursor','balanced',fetcher,{...extra,window:{indexedDB:partial}});
 await (await resumed.window.fetch('https://games.example/play/game/web/big.bin')).arrayBuffer();
 assert.deepEqual(calls,[0,part,part,part],'Докачка пропускает уже сохранённую первую часть');
 console.log('Game cache: 2 MiB chunks, retry, reuse after restart and partial resume OK');
})().catch(error=>{console.error(error);process.exitCode=1});

(async()=>{
 const extra={boot:{packageVersion:'one',resourceUrl:'/resource'}},calls=[];
 const {api}=setup('cursor','balanced',async url=>{calls.push(url);return Response.json({size:3,version:'one'})},extra);
 const writes=[],engine={FS:{readFile:()=> 'one',stat:()=>({size:3}),mkdirTree:()=>{},writeFile:(...args)=>writes.push(args)}};
 await api.installGameFile(engine,'/vcmi',{path:'Data/a.lod',url:'https://games.example/play/game/web/user-data/a.lod'});
 assert.equal(writes.length,0);assert.equal(calls.length,1,'Установленный VCMI-файл сверяется без скачивания');
 console.log('VCMI installed resources: same version and size reused without download OK');
})().catch(error=>{console.error(error);process.exitCode=1});

(async()=>{
 class XHR {
  constructor(){this.responseType='';this.timeout=0;this.DONE=4}
  open() { this.readyState=1 }
  setRequestHeader() {}
  getResponseHeader() { return null }
  getAllResponseHeaders() { return '' }
  abort() { throw Error('Unexpected native abort') }
  send() { throw Error('Unexpected whole-file XHR') }
  dispatchEvent(event) { this['on'+event.type]?.(event);return true }
 }
 const calls=[],fetcher=async input=>{const url=new URL(input,'https://games.example');calls.push(url);return url.searchParams.has('offset')?new Response(new Uint8Array([1,2,3])):Response.json({size:url.searchParams.get('path').endsWith('huge.zip')?1073741947:3,chunkSize:2097152,version:'one',type:'application/octet-stream'})};
 setup('gamepad','balanced',fetcher,{boot:{resourceUrl:'/resource',packageVersion:'one'},window:{XMLHttpRequest:XHR}});
 const head=new XHR();head.open('HEAD','https://games.example/play/game/web/huge.zip');await new Promise((resolve,reject)=>{head.onload=resolve;head.onerror=reject;head.send()});
 assert.equal(head.status,200);assert.equal(head.readyState,head.DONE);assert.equal(head.getResponseHeader('content-length'),'1073741947');assert.equal(calls.length,1);assert.equal(head.response,'');
 const get=new XHR();get.open('GET','https://games.example/play/game/web/small.zip');get.responseType='arraybuffer';await new Promise((resolve,reject)=>{get.onload=resolve;get.onerror=reject;get.send()});
 assert.deepEqual(Array.from(new Uint8Array(get.response)),[1,2,3]);assert.equal(get.getResponseHeader('content-length'),'3');
 console.log('EmulatorJS XHR: HEAD of 1 GiB file uses metadata only; GET uses chunk transport OK');
})().catch(error=>{console.error(error);process.exitCode=1});

{let started=0;const {window}=setup('gamepad','balanced',null,{window:{EJS_onGameStart:()=>started++}});assert.equal(window.EJS_CacheLimit,0);window.EJS_onGameStart();assert.equal(started,1);console.log('EmulatorJS start hook preserves callback; whole-ROM duplicate cache disabled OK')}

{
 const original=new Map(),opened=[];
 function realm(scope){
  class Storage { get length(){return original.size} key(index){return [...original.keys()][index]??null} getItem(key){return original.get(key)??null} setItem(key,value){original.set(key,String(value))} removeItem(key){original.delete(key)} clear(){original.clear()} }
  const localStorage=new Storage(),indexedDB={open(name){opened.push(name);return name},deleteDatabase(name){opened.push('delete:'+name)}};
  const {window}=setup('gamepad','balanced',null,{boot:{saveScope:scope},window:{Storage,localStorage,indexedDB}});return window;
 }
 original.set('legacy-save','untouched');const alice=realm('alice'),bob=realm('bob');
 alice.localStorage.setItem('save','Alice');bob.localStorage.setItem('save','Bob');
 assert.equal(alice.localStorage.getItem('save'),'Alice');assert.equal(bob.localStorage.getItem('save'),'Bob');
 assert.equal(alice.localStorage.length,1);assert.equal(alice.localStorage.key(0),'save');
 alice.indexedDB.open('xash-idb');bob.indexedDB.open('xash-idb');assert.deepEqual(opened,['mh-player:alice:xash-idb','mh-player:bob:xash-idb']);
 alice.localStorage.clear();assert.equal(bob.localStorage.getItem('save'),'Bob');assert.equal(original.get('legacy-save'),'untouched');
 console.log('Player saves: separate LocalStorage and IndexedDB; clear preserves other player and legacy saves OK');
}
{
 const {api,navigator,window}=setup('gamepad','balanced',null,{boot:{preferences:{controls:'gamepad',leftSensitivity:.4,rightSensitivity:2,leftDeadzone:0,rightDeadzone:0,buttons:[]}}});
 window.EJS_onGameStart();api.updateStick('left',.5,.5);api.updateStick('right',.5,-.5);
 assert.deepEqual(Array.from(navigator.getGamepads()[0].axes),[.2,.2,1,-1]);
 const pad=api.getSettings();assert.equal(pad.leftSensitivity,.4);assert.equal(pad.rightSensitivity,2);
}

{
 const {api}=setup('shooter','balanced',null,{boot:{adapter:'recomp:maxpayne'}});let frames=0;
 const module={onFrame:()=>frames++};api.attachRecompiled(module);api.attachRecompiled(module);
 module.onFrame();module.onFrame();assert.equal(frames,2);assert.equal(module.mediahubAttached,true);
 console.log('Recompiled game: readiness hook preserves frames and attaches once OK');
}

{
 const {api,navigator,window}=setup('gamepad','balanced',null,{boot:{preferences:{controls:'gamepad',leftDeadzone:.2,rightDeadzone:0,leftCurve:2,rightCurve:1,invertLookY:true,buttons:[]}}});
 window.EJS_onGameStart();api.updateStick('left',.1,-.1);api.updateStick('right',.3,.6);
 assert.deepEqual(Array.from(navigator.getGamepads()[0].axes),[0,0,.3,-.6]);
 api.updateStick('left',.6,0);assert.ok(Math.abs(navigator.getGamepads()[0].axes[0]-.25)<1e-10);
 api.release();assert.deepEqual(Array.from(navigator.getGamepads()[0].axes),[0,0,0,0]);
 console.log('Stick tuning: dead zone, response curve, independent axes, invert Y and release OK');
}
{
 const {api,events}=setup('shooter','balanced',null,{boot:{preferences:{controls:'shooter',leftDeadzone:0,moveThreshold:.7,buttons:[]}}});
 api.updateStick('left',.6,0);assert.equal(events.filter(e=>e.type==='keydown').length,0);
 api.updateStick('left',.8,0);assert.equal(events.find(e=>e.type==='keydown').code,'KeyD');
 api.updateStick('left',0,0);assert.equal(events.find(e=>e.type==='keyup').code,'KeyD');
}
{
 const {api,navigator,window,events}=setup('pc');window.EJS_onGameStart();api.updateStick('left',1,-1);api.updateStick('right',1,1);
 assert.equal(navigator.getGamepads().length,0);assert.equal(events.filter(e=>e.type==='keydown').length,0);
 console.log('PC mode: no virtual gamepad or stick key injection OK');
}
{
 const {api,native}=setup('shooter','balanced',null,{boot:{preferences:{controls:'shooter',quality:'balanced',leftSensitivity:2,movementSpeed:.37,buttons:[]}}});
 api.attachXash({em:{Module:{calledRun:true}},Cmd_ExecuteString:cmd=>native.push(cmd)});
 assert.ok(native.includes('cl_forwardspeed 148'));assert.ok(native.includes('cl_sidespeed 148'));
 console.log('Movement speed is independent from stick sensitivity OK');
}


{
 // Обёртки воспроизводят отступы и смещение исходной оболочки Max Payne.
 const {api,window,doc,listeners,events}=setup();
 const node=parent=>{const values=new Map(),attributes=new Set(),classes=new Set();return {parentElement:parent,style:{getPropertyValue:key=>values.get(key)||'',setProperty:(key,value)=>values.set(key,value)},classList:{contains:key=>classes.has(key),add:key=>classes.add(key)},hasAttribute:key=>attributes.has(key),setAttribute:key=>attributes.add(key)}};
 doc.documentElement=node(null);doc.body=node(doc.documentElement);const stage=node(doc.body),canvas=node(stage);canvas.width=800;canvas.height=600;canvas.dispatchEvent=e=>events.push(e);doc.querySelector=()=>canvas;
 api.fitViewport();assert.equal(doc.body.style.getPropertyValue('--mh-game-width'),'1280px');assert.ok(stage.hasAttribute('data-mh-game-parent'));assert.ok(canvas.hasAttribute('data-mh-game-canvas'));
 window.innerWidth=390;window.innerHeight=844;api.fitViewport();assert.equal(doc.body.style.getPropertyValue('--mh-game-width'),'390px');assert.equal(doc.body.style.getPropertyValue('--mh-game-height'),'844px');
 window.innerWidth=844;window.innerHeight=390;api.action('KeyW',true,'touch');listeners.orientationchange();
 assert.equal(doc.body.style.getPropertyValue('--mh-game-width'),'844px');assert.equal(doc.body.style.getPropertyValue('--mh-game-height'),'390px');assert.ok(events.some(e=>e.type==='keyup'&&e.code==='KeyW'));
 window.visualViewport={width:800,height:350,offsetLeft:3,offsetTop:17};api.fitViewport();
 assert.equal(doc.body.style.getPropertyValue('--mh-game-width'),'800px');assert.equal(doc.body.style.getPropertyValue('--mh-game-top'),'17px');assert.equal(doc.body.style.getPropertyValue('--mh-game-left'),'3px');
 let scrolled=false;window.scrollY=200;window.scrollTo=(x,y)=>{assert.equal(x,0);assert.equal(y,0);scrolled=true};api.fitViewport();assert.ok(scrolled);
 assert.equal(canvas.width,800);assert.equal(canvas.height,600,'Поворот не пересоздаёт WebGL-буфер');
 console.log('Viewport guard: portrait/landscape, shifted wrappers, visual viewport, scroll reset, input release and unchanged render buffer OK');
}

// Поверхность с настоящими обработчиками runtime, без дублирования их логики.
function touchSurface(){const handlers={},captured=new Set();return {addEventListener:(name,callback)=>(handlers[name]??=[]).push(callback),setPointerCapture:id=>captured.add(id),hasPointerCapture:id=>captured.has(id),releasePointerCapture:id=>captured.delete(id),fire(name,x,y,time=0,id=1){const e={pointerId:id,clientX:x,clientY:y,timeStamp:time,preventDefault(){},stopPropagation(){}};for(const callback of handlers[name]||[])callback(e)}}}
{
 const {api,events}=setup();
 const directions=[[1,0,['KeyD']],[1,1,['KeyD','KeyS']],[0,1,['KeyS']],[-1,1,['KeyA','KeyS']],[-1,0,['KeyA']],[-1,-1,['KeyA','KeyW']],[0,-1,['KeyW']],[1,-1,['KeyD','KeyW']]];
 for(const [x,y,expected]of directions){api.release();events.length=0;api.updateStick('left',x,y);assert.deepEqual(events.filter(e=>e.type==='keydown').map(e=>e.code).sort(),expected.sort())}
 api.release();events.length=0;api.moveDirections(1,.40,'touch');api.moveDirections(1,.43,'touch');assert.deepEqual(events.filter(e=>e.type==='keydown').map(e=>e.code),['KeyD'],'Граница сектора не дрожит');
 api.moveDirections(.7,.7,'touch');assert.ok(events.some(e=>e.type==='keydown'&&e.code==='KeyS'));
 api.release();assert.ok(events.some(e=>e.type==='keyup'&&e.code==='KeyS'));
 console.log('WASD: all 8 directions, diagonal chords and sector hysteresis OK');
}
{
 const {api,events}=setup(),surface=touchSurface();api.wireLookSurface(surface);surface.fire('pointerdown',100,100);surface.fire('pointermove',110,105,16);
 assert.deepEqual(events.filter(e=>e.type==='mousemove').map(e=>[e.movementX,e.movementY]),[[10,5]]);
 surface.fire('pointermove',110,105,32);api.runInputFrame(.016);assert.equal(events.filter(e=>e.type==='mousemove').length,1,'Неподвижный палец не вращает');
 surface.fire('pointerup',110,105,40);api.runInputFrame(.016);surface.fire('pointermove',200,200,50);assert.equal(events.filter(e=>e.type==='mousemove').length,1,'После отпускания нет инерции');
 surface.fire('pointerdown',200,200,60);surface.fire('pointermove',200.1,200,61);surface.fire('pointermove',200,200,62);assert.equal(events.filter(e=>e.type==='mousemove').length,1,'Мелкая дрожь отфильтрована');
 surface.fire('pointermove',1000,200,80);assert.ok(events.filter(e=>e.type==='mousemove').at(-1).movementX<=48,'Выброс координат ограничен');
 api.release();surface.fire('pointermove',1200,200,96);const count=events.filter(e=>e.type==='mousemove').length;api.runInputFrame(.016);assert.equal(events.filter(e=>e.type==='mousemove').length,count);
 console.log('Touch aim: relative deltas, stationary finger, instant stop, jitter and spike guard OK');
}
{
 const {api,native}=setup(),surface=touchSurface();api.attachXash({em:{Module:{calledRun:true}},Cmd_ExecuteString:cmd=>native.push(cmd)});api.wireLookSurface(surface);
 surface.fire('pointerdown',10,10);surface.fire('pointermove',20,10,16);api.runInputFrame(.016);assert.ok(native.includes('+right'));
 api.runInputFrame(.016);assert.equal(native.at(-1),'-right','Вращение останавливается без нового свайпа');
 surface.fire('pointermove',30,10,32);api.runInputFrame(.016);surface.fire('pointercancel',30,10,40);assert.equal(native.at(-1),'-right','Отмена жеста останавливает Xash немедленно');
 console.log('Xash aim: no sustained key turn or inertia after swipe/cancel OK');
}
{
 const {api,events}=setup('racing');api.updateStick('left',1,1);
 assert.deepEqual(events.filter(e=>e.type==='keydown').map(e=>e.code),['ArrowRight'],'Стик рулит, не нажимает газ');
 api.action('ArrowUp',true,'gas');api.action('Space',true,'handbrake');api.updateStick('left',-1,0);
 assert.ok(events.some(e=>e.type==='keydown'&&e.code==='ArrowLeft'));assert.ok(!events.some(e=>e.type==='keyup'&&e.code==='ArrowUp'),'Газ независим от руления');api.release();assert.ok(events.some(e=>e.type==='keyup'&&e.code==='Space'));
 const wasd=setup('racing','balanced',null,{boot:{preferences:{racingKeys:'wasd'}}});wasd.api.updateStick('left',-1,0);assert.equal(wasd.events.find(e=>e.type==='keydown').code,'KeyA');
 console.log('Racing: independent steering, throttle, handbrake, arrows/WASD OK');
}
{
 const buttons=()=>Array.from({length:17},()=>({pressed:false,value:0}));let pads=[{id:'Test controller',index:0,connected:true,mapping:'standard',axes:[.7,-.7,.5,0],buttons:buttons()}];pads[0].buttons[0]={pressed:true,value:1};
 const {api,events,navigator}=setup('shooter','balanced',null,{navigator:{getGamepads:()=>pads}});api.updatePhysical();assert.equal(api.inputDevice(),'gamepad');assert.equal(api.screenControls(),false);api.runInputFrame(.016);
 for(const code of ['KeyD','KeyW','Space'])assert.ok(events.some(e=>e.type==='keydown'&&e.code===code));
 // API может возвращать новый снимок объекта при каждом опросе.
 pads=[{...pads[0],axes:[-.8,0,0,0],buttons:buttons()}];api.updatePhysical();api.runInputFrame(.016);assert.ok(events.some(e=>e.type==='keyup'&&e.code==='Space'));assert.ok(events.some(e=>e.type==='keydown'&&e.code==='KeyA'));
 pads=[];api.updatePhysical();assert.ok(events.some(e=>e.type==='keyup'&&e.code==='KeyA'));assert.equal(api.inputDevice(),'touch');assert.equal(api.screenControls(),true);assert.equal(navigator.getGamepads().length,0);
 console.log('Physical controller: phone-capable source, fresh snapshots, bridge, disconnect release and touch fallback OK');
}
{
 const pad={id:'Native emulator pad',index:0,connected:true,mapping:'standard',axes:[0,0,0,0],buttons:[]};const {api,window,navigator,retro}=setup('gamepad','balanced',null,{navigator:{getGamepads:()=>[pad]}});window.EJS_onGameStart();api.updatePhysical();api.pollPhysical();assert.equal(navigator.getGamepads().length,1,'Виртуальный геймпад не дублирует физический');assert.equal(navigator.getGamepads()[0],pad);assert.equal(retro.length,0);
 const denied=setup('shooter','balanced',null,{navigator:{getGamepads:()=>{throw Error('SecurityError')}}});denied.api.updatePhysical();assert.match(denied.api.gamepadStatus(),/HTTPS/);assert.deepEqual(Array.from(denied.navigator.getGamepads()),[]);
 console.log('Gamepad native passthrough: no duplicate emulator input; denied API fails safely OK');
}
{
 const button={id:'fire',label:'Огонь',action:'mouse:0',x:80,y:50};const {api}=setup('shooter','balanced',null,{boot:{preferences:{buttons:[button],customLayout:true,leftMode:'buttons',rightMode:'area',leftX:24}}});
 api.rememberLayout('shooter');api.restoreLayout('racing');assert.equal(api.getSettings().customLayout,false);api.rememberLayout('racing');api.restoreLayout('shooter');const restored=api.getSettings();assert.equal(restored.leftMode,'buttons');assert.equal(restored.rightMode,'area');assert.equal(restored.leftX,24);assert.equal(restored.buttons[0].label,'Огонь');
 console.log('Genre layouts: racing preset does not erase custom shooter controls OK');
}

{
 const buttons=Array.from({length:17},()=>({pressed:false,value:0}));buttons[0]={pressed:true,value:1};buttons[7]={pressed:false,value:.8};let pads=[{id:'Racing pad',index:0,connected:true,mapping:'standard',axes:[-.8,0,0,0],buttons}];
 const {api,events}=setup('racing','balanced',null,{navigator:{getGamepads:()=>pads}});api.updatePhysical();api.runInputFrame(.016);
 for(const code of ['ArrowLeft','ArrowUp','Space'])assert.ok(events.some(e=>e.type==='keydown'&&e.code===code));pads=[];api.updatePhysical();for(const code of ['ArrowLeft','ArrowUp','Space'])assert.ok(events.some(e=>e.type==='keyup'&&e.code===code));
 console.log('Racing gamepad: trigger throttle, steering and handbrake stop on disconnect OK');
}
{
 const {api,native}=setup('custom','balanced',null,{boot:{detectedControls:'shooter',preferences:{inputDevice:'keyboard',controls:'custom',touch:'on',customLayout:true,buttons:[{id:'w',label:'Вперёд',action:'KeyW',x:50,y:50}]}}});
 assert.equal(api.screenControls(),true,'Свои кнопки доступны поверх клавиатурного режима');api.attachXash({em:{Module:{calledRun:true}},Cmd_ExecuteString:cmd=>native.push(cmd)});api.action('KeyW',true,'custom-button');api.release();assert.ok(native.includes('+forward'));assert.ok(native.includes('-forward'));
 api.rememberLayout('custom');api.restoreLayout('racing');assert.equal(api.getSettings().buttons.length,0);api.restoreLayout('custom');assert.equal(api.getSettings().buttons.length,1);
 console.log('Blank custom layout: optional buttons with keyboard, native action semantics and independent restoration OK');
}

{
 let clock=100;
 const {api,events,doc}=setup('shooter','balanced',null,{playing:true,now:()=>clock,boot:{remote:{role:'receiver'}}});
 const packet=(seq,actions)=>({seq,actions,axes:[0,0,0,0],padAxes:[0,0,0,0],look:[0,0],lookActive:false,serverTime:Date.now()});
 api.applyRemoteInput(packet(1,['KeyW','Space']));
 assert.deepEqual(events.filter(e=>e.type==='keydown').map(e=>e.code),['KeyW','Space']);
 api.applyRemoteInput(packet(1,[]));assert.equal(events.filter(e=>e.type==='keyup').length,0,'Duplicate snapshot cannot release newer state');
 clock=500;api.frame(clock);assert.deepEqual(events.filter(e=>e.type==='keyup').map(e=>e.code),['KeyW','Space'],'Missing fresh packets releases held input');
 api.applyRemoteInput(packet(2,['KeyD']));api.applyRemoteInput({...packet(3,['KeyA']),serverTime:Date.now()-2000});
 assert.equal(events.filter(e=>e.type==='keydown'&&e.code==='KeyA').length,0,'Stale movement never reaches engine');
 assert.ok(events.some(e=>e.type==='keyup'&&e.code==='KeyD'));
 doc.hidden=true;api.applyRemoteInput(packet(4,['KeyW']));assert.equal(events.filter(e=>e.type==='keydown'&&e.code==='KeyW').length,1,'Hidden receiver cannot hold input');
 console.log('Remote controller: ordered snapshots, stale input, deadman release and hidden receiver OK');
}

{
 const {api,events}=setup('shooter','balanced',null,{playing:true,window:{matchMedia:()=>({matches:true})}});
 assert.equal(api.fitMode(),'contain','Phone keeps proportions by default');
 api.typeText('h');api.typeText('ж');
 assert.deepEqual(events.filter(e=>e.type==='keypress').map(e=>[e.key,e.charCode]),[['h',104],['ж',1078]]);
 assert.equal(events.find(e=>e.type==='keydown'&&e.key==='h').code,'KeyH');
 assert.equal(api.backPressed(),true,'Back opens game menu first');
 const desk=setup('shooter','balanced',null,{playing:true,window:{matchMedia:()=>({matches:false})},boot:{preferences:{fit:'auto'}}});
 assert.equal(desk.api.fitMode(),'contain');
 console.log('Screen fit, text keyboard and back button OK');
}

{
 const {api,doc,window}=setup('shooter','balanced',null,{playing:true});
 const node=parent=>{const values=new Map(),attributes=new Set(),classes=new Set();return {parentElement:parent,style:{getPropertyValue:key=>values.get(key)||'',setProperty:(key,value)=>values.set(key,value)},classList:{contains:key=>classes.has(key),add:key=>classes.add(key)},hasAttribute:key=>attributes.has(key),setAttribute:key=>attributes.add(key)}};
 doc.documentElement=node(null);doc.body=node(doc.documentElement);const canvas=node(doc.body);canvas.width=800;canvas.height=600;doc.querySelector=()=>canvas;
 window.innerWidth=2800/2;window.innerHeight=1260/2;api.fitViewport();const v=k=>doc.body.style.getPropertyValue(k);
 assert.deepEqual([v('--mh-canvas-width'),v('--mh-canvas-height'),v('--mh-canvas-left'),v('--mh-canvas-top')],['840px','630px','280px','0px'],'4:3 on 20:9 phone: full height, centred, no distortion');
 canvas.width=1400;canvas.height=630;api.fitViewport();assert.equal(v('--mh-canvas-width'),'1400px','Engine rendering at screen size fills the screen');
 console.log('Aspect fit: phone 20:9 letterbox and native fill OK');
}

{
 const buttons=()=>Array.from({length:17},()=>({pressed:false,value:0}));let pads=[{id:'GameSir X5 Lite',index:0,connected:true,mapping:'standard',axes:[0,0,0,0],buttons:buttons()}];
 const prince=setup('shooter','balanced',null,{playing:true,navigator:{getGamepads:()=>pads},boot:{adapter:'recomp:prince_pop_runtime',title:'Prince of Persia - The Sands of Time'}});
 assert.equal(prince.api.padMap()[1],'KeyC','Prince of Persia: B — присесть на C');
 assert.ok(prince.api.roles().crouch[0]==='KeyC');
 assert.equal(setup('shooter').api.padMap()[1],'ControlLeft','Half-Life keeps Ctrl crouch');
 pads[0].buttons[1]={pressed:true,value:1};prince.api.updatePhysical();prince.api.runInputFrame(.016);
 assert.ok(prince.events.some(e=>e.type==='keydown'&&e.code==='KeyC'));
 // Своя раскладка игрока: B назначен на клавишу V.
 const own=Array(16).fill('');own[1]='KeyV';
 const custom=setup('shooter','balanced',null,{playing:true,navigator:{getGamepads:()=>pads},boot:{preferences:{padMap:own}}});custom.api.updatePhysical();custom.api.runInputFrame(.016);
 assert.ok(custom.events.some(e=>e.type==='keydown'&&e.code==='KeyV'));assert.ok(!custom.events.some(e=>e.type==='keydown'&&e.code==='ControlLeft'));
 // Назначение нажатием: следующий нажатый на геймпаде индекс уходит в обработчик один раз.
 let picked=null;custom.api.armPadCapture(i=>picked=i);pads=[{...pads[0],buttons:buttons()}];pads[0].buttons[5]={pressed:true,value:1};custom.api.frame(16);assert.equal(picked,5);
 picked=null;custom.api.frame(32);assert.equal(picked,null);
 console.log('Gamepad: game presets, custom remap and press-to-assign OK');
}

{
 const buttons=()=>Array.from({length:17},()=>({pressed:false,value:0}));const pads=[{id:'Pad',index:0,connected:true,mapping:'standard',axes:[0,0,-.9,0],buttons:buttons()}];
 const {api,events}=setup('shooter','balanced',null,{playing:true,navigator:{getGamepads:()=>pads},boot:{adapter:'recomp:test',title:'Test',preferences:{rightStick:'arrows'}}});
 api.updatePhysical();api.runInputFrame(.016);
 assert.ok(events.some(e=>e.type==='keydown'&&e.code==='ArrowLeft'),'Right stick as arrows');assert.ok(!events.some(e=>e.type==='mousemove'),'No camera movement when right stick is arrows');
 console.log('Right stick: arrows mode OK');
}

{
 const own=Array(16).fill('');own[1]='ControlLeft';own[11]='ControlLeft';
 const {api}=setup('shooter','balanced',null,{boot:{preferences:{roleKeys:{jump:'KeyJ'},padMap:own}}});
 assert.equal(api.roles().jump[0],'KeyJ','Shared/personal role key applies');
 api.setRoleKey('crouch','KeyC');assert.equal(api.roles().crouch[0],'KeyC');
 assert.deepEqual([api.padMap()[1],api.padMap()[11]],['KeyC','KeyC'],'Gamepad buttons follow the action to its new key');
 console.log('Game actions: role keys and gamepad follow-up OK');
}

{
 const buttons=()=>Array.from({length:17},()=>({pressed:false,value:0}));let pads=[{id:'GameSir X5 Lite',index:0,connected:true,mapping:'standard',axes:[.9,0,0,0],buttons:buttons()}];
 const {api,events}=setup('shooter','balanced',null,{playing:true,navigator:{getGamepads:()=>pads},boot:{preferences:{padMouse:true}}});
 api.updatePhysical();assert.equal(api.padMouse(),true);api.runInputFrame(.016);
 assert.ok(events.some(e=>e.type==='mousemove'),'Left stick moves the mouse cursor');assert.ok(!events.some(e=>e.type==='keydown'&&e.code==='KeyD'),'No WASD in mouse mode');
 pads[0].buttons[0]={pressed:true,value:1};pads[0].buttons[4]={pressed:true,value:1};api.runInputFrame(.016);
 assert.ok(events.some(e=>e.type==='mousedown'),'A is left click');assert.ok(events.some(e=>e.type==='wheel'),'LB is the wheel');
 pads=[{...pads[0],axes:[.9,0,0,0],buttons:buttons()}];pads[0].buttons[10]={pressed:true,value:1};pads[0].buttons[11]={pressed:true,value:1};api.updatePhysical();api.runInputFrame(.016);
 assert.equal(api.padMouse(),false,'L3+R3 returns to game controls');
 pads[0].buttons[10]=pads[0].buttons[11]={pressed:false,value:0};events.length=0;api.runInputFrame(.016);assert.ok(events.some(e=>e.type==='keydown'&&e.code==='KeyD'),'Left stick moves the player again');
 console.log('Gamepad mouse: sticks cursor, clicks, wheel and L3+R3 toggle OK');
}
