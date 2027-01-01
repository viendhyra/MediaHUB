const fs=require('fs'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync('templates/index.html','utf8');
function fn(name){let start=html.indexOf('function '+name+'('),open=html.indexOf('{',start),depth=1,i=open+1;for(;depth;i++){if(html[i]==='{')depth++;if(html[i]==='}')depth--}return html.slice(start,i)}
let sent=[],video={currentTime:25,duration:1000,pause(){assert.equal(ctx.webPlayer.ready,false)},removeAttribute(){},load(){}};
let ctx={webPlayer:{ready:true,session:{file:'/movie.mkv',duration:1000},offset:100},Number,Math,Date,FormData,fetch:async(url,opts)=>{sent.push({url,opts});return {ok:true,text:async()=>''}},$:id=>id==='wpVideo'?video:{},URL,esc:x=>x,posterStub:()=>'',encodeURIComponent};vm.createContext(ctx);
for(let name of ['playerPosition','savePlayerProgress','stopPlayerSource','posterImg','recoverWebPlayer'])vm.runInContext(fn(name),ctx);
(async()=>{
 // Обычное сохранение без keepalive: иначе Chrome исчерпывает квоту 64 КБ и позиция перестаёт записываться.
 await ctx.savePlayerProgress();assert.equal(sent[0].opts.keepalive,false);assert.equal(sent[0].opts.body.get('position'),'125');
 await ctx.savePlayerProgress(false,true);assert.equal(sent[1].opts.keepalive,true);sent.length=1;
 ctx.stopPlayerSource();await ctx.savePlayerProgress();assert.equal(sent.length,1);
 assert(ctx.posterImg('https://example.org/a.jpg','A').includes('/api/artwork?url=https%3A'));
 assert(ctx.posterImg('/api/jellyfin/image/a','A').includes('src="/api/jellyfin/image/a"'));
 let starts=[];ctx.startPlayerSource=p=>starts.push(p);ctx.webPlayer={session:{},ready:false,lastPosition:125,wantsPlay:true};
 ctx.recoverWebPlayer();assert.deepEqual(starts,[125]);ctx.recoverWebPlayer();assert.equal(starts.length,1);
 ctx.webPlayer.lastRecovery=0;ctx.webPlayer.recoveries=3;ctx.recoverWebPlayer();assert.equal(starts.length,1);assert.equal(ctx.webPlayer.wantsPlay,false);
 // Второй обрыв за серию переключает совместимый поток на 480p.
 let q={value:'auto',disabled:false},c={checked:false},b={value:'8000'},toasts=[];ctx.toast=t=>toasts.push(t);ctx.$=id=>({wpQuality:q,wpCompatible:c,wpBitrate:b}[id]||(id==='wpVideo'?video:{}));
 ctx.webPlayer={session:{},ready:false,lastPosition:10,wantsPlay:true,stalls:1};ctx.recoverWebPlayer();assert.equal(q.value,'480');assert.equal(c.checked,true);assert.equal(b.value,'0');assert.equal(toasts.length,1);
 // Подпись серии в шапке и списке берётся из имени файла без номера и тегов релиза.
 for(let name of ['playerClock','playerEpisodeName'])vm.runInContext(fn(name),ctx);
 assert.equal(ctx.playerClock(67),'01:07');assert.equal(ctx.playerClock(3725),'1:02:05');
 assert.equal(ctx.playerEpisodeName({name:'Show.S02E05.The.Big.Day.1080p.WEB-DL.x264.mkv'}),'The Big Day');
 assert.equal(ctx.playerEpisodeName({name:'Сериал - s01e04 - Длинное название.mkv'}),'Длинное название');
 assert.equal(ctx.playerEpisodeName({name:'[SubsPlease] Frieren - 05 (1080p).mkv'}),'');
 for(const m of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g))new vm.Script(m[1]);
 console.log('Web playback regressions and JS syntax OK');
})().catch(e=>{console.error(e);process.exitCode=1});
