'use strict';
const code=location.hash.slice(1),form=document.querySelector('form'),panel=document.querySelector('section'),message=document.querySelector('#msg');
history.replaceState(null,'','/tv-login');
async function post(path,body){
 const res=await fetch('/api/auth/'+path,{method:'POST',headers:{'X-MediaHub-Auth':'1'},body,redirect:'error',cache:'no-store'});
 if(!res.ok)throw res.status;
 return res.json()
}
async function check(approve=0){
 panel.hidden=form.hidden=true;
 try{
  const result=await post('tv/confirm',new URLSearchParams({code,approve}));
  if(result.approved){message.textContent='Вход подтверждён. Вернись к телевизору.';return}
  message.textContent='Аккаунт: '+result.login;
  panel.querySelector('strong').textContent=result.display;
  panel.hidden=false
 }catch(e){
  form.hidden=e!==401;
  message.textContent=e===401?'Войди в MediaHUB, затем подтверди код.':e===410?'Код истёк или уже использован. Запроси новый QR на ТВ.':'Не удалось проверить запрос. Открой новый QR на ТВ.'
 }
}
form.onsubmit=async e=>{
 e.preventDefault();const button=form.querySelector('button');button.disabled=true;
 try{await post('login',new FormData(form));form.reset();await check()}
 catch(e){message.textContent=e===401?'Проверь логин и пароль.':'Вход недоступен. Попробуй позже.'}
 finally{button.disabled=false}
};
panel.querySelector('button').onclick=()=>check(1);
if(/^[a-f0-9]{32}$/.test(code))check();else message.textContent='Отсканируй новый QR на телевизоре.';
window.addEventListener('hashchange',()=>{if(location.hash)location.reload()});
