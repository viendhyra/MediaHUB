const fs=require('fs'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync('templates/index.html','utf8');
function fn(name){let start=html.indexOf('function '+name+'('),open=html.indexOf('{',start),depth=1,i=open+1;for(;depth;i++){if(html[i]==='{')depth++;if(html[i]==='}')depth--}return html.slice(start,i)}
let sent=[],video={currentTime:25,duration:1000,pause(){assert.equal(ctx.webPlayer.ready,false)},removeAttribute(){},load(){}};
let ctx={webPlayer:{ready:true,session:{file:'/movie.mkv',duration:1000},offset:100},Number,Math,Date,FormData,fetch:async(url,opts)=>{sent.push({url,opts});return {ok:true}},$:id=>id==='wpVideo'?video:{},URL,esc:x=>x,posterStub:()=>'',encodeURIComponent};vm.createContext(ctx);
for(let name of ['playerPosition','savePlayerProgress','stopPlayerSource','posterImg','recoverWebPlayer'])vm.runInContext(fn(name),ctx);
(async()=>{
 await ctx.savePlayerProgress();assert.equal(sent[0].opts.keepalive,true);assert.equal(sent[0].opts.body.get('position'),'125');
 ctx.stopPlayerSource();await ctx.savePlayerProgress();assert.equal(sent.length,1);
 assert(ctx.posterImg('https://example.org/a.jpg','A').includes('/api/artwork?url=https%3A'));
 assert(ctx.posterImg('/api/jellyfin/image/a','A').includes('src="/api/jellyfin/image/a"'));
 let starts=[];ctx.startPlayerSource=p=>starts.push(p);ctx.webPlayer={session:{},ready:false,lastPosition:125,wantsPlay:true};
 ctx.recoverWebPlayer();assert.deepEqual(starts,[125]);ctx.recoverWebPlayer();assert.equal(starts.length,1);
 ctx.webPlayer.lastRecovery=0;ctx.webPlayer.recoveries=3;ctx.recoverWebPlayer();assert.equal(starts.length,1);assert.equal(ctx.webPlayer.wantsPlay,false);
 for(const m of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g))new vm.Script(m[1]);
 console.log('Web playback regressions and JS syntax OK');
})().catch(e=>{console.error(e);process.exitCode=1});
