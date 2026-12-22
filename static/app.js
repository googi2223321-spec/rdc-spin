(()=>{
const $=s=>document.querySelector(s),csrf=$('meta[name=csrf]').content,me=document.body.dataset.me;
const esc=v=>String(v).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),num=v=>Number(v).toLocaleString('ru-RU');
let balRaf,balTo;
const setBal=v=>{const el=$('[data-balance]');if(balTo===v)return;balTo=v;cancelAnimationFrame(balRaf);const from=+el.textContent.replace(/\D/g,''),t0=performance.now();
  const step=t=>{const k=Math.max(0,Math.min(1,(t-t0)/600));el.textContent=num(Math.round(from+(v-from)*k));if(k<1)balRaf=requestAnimationFrame(step)};balRaf=requestAnimationFrame(step)};
const calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
function burst(el){if(calm)return;const r=el.getBoundingClientRect();
  for(let i=0;i<36;i++){const s=document.createElement('i');s.className='spark';s.style.cssText=`left:${r.left+r.width/2}px;top:${r.top+r.height/2}px;background:hsl(${i*37},95%,62%)`;document.body.append(s);
    const a=Math.random()*6.28,d=60+Math.random()*150;s.animate([{transform:'none',opacity:1},{transform:`translate(${Math.cos(a)*d}px,${Math.sin(a)*d+90}px) rotate(${d*5}deg)`,opacity:0}],{duration:900+Math.random()*500,easing:'cubic-bezier(.15,.6,.4,1)'}).onfinish=()=>s.remove()}}
const pop=el=>el.animate([{transform:'scale(.6)',opacity:0},{transform:'scale(1.12)',opacity:1},{transform:'none'}],350);
async function api(url,data){
  const o={cache:'no-store'};
  if(data){data=new URLSearchParams(data);data.set('_csrf',csrf);o.method='POST';o.body=data}
  const r=await fetch(url,o);let d;
  try{d=await r.json()}catch{throw Error('Обнови страницу и попробуй снова')}
  if(!r.ok)throw Object.assign(Error(d.message||d.error||'Ошибка'),{seq:d.seq});return d;
}
document.addEventListener('submit',e=>{const q=e.submitter?.dataset.confirm||e.target.dataset.confirm;if(q&&!confirm(q))e.preventDefault()});
document.querySelectorAll('.adm table').forEach(t=>{const h=[...t.querySelectorAll('th')].map(x=>x.textContent);t.querySelectorAll('tbody tr').forEach(r=>[...r.cells].forEach((c,i)=>c.dataset.label=h[i]))});
if(!me)return;
// профиль и подарки
const dlg=$('#profile'),gift=$('#p-gift');let target='';
async function openProfile(name){
  target=name;$('#p-name').textContent=name;$('#p-body').textContent='Загрузка…';$('#p-note').textContent='';
  gift.hidden=name===me;dlg.showModal();
  try{const d=await api('/profile/'+encodeURIComponent(name));
    $('#p-body').innerHTML=`<p><b>${num(d.balance)} ₽</b><small>В игре с ${esc(d.joined)}</small></p>`+d.games.map(g=>`<div class="line ${g.positive?'won':'lost'}"><span>${esc(g.title)}<small>${esc(g.detail)}, ${esc(g.date)}</small></span><b>${esc(g.result)}</b></div>`).join('');
  }catch(x){$('#p-body').textContent=x.message}
}
document.addEventListener('click',e=>{
  const p=e.target.closest('[data-player]');if(p)openProfile(p.dataset.player);
  if(e.target.closest('[data-close]')||e.target===dlg)dlg.close();
});
gift.onsubmit=async e=>{e.preventDefault();const b=gift.querySelector('button');b.disabled=true;
  try{const d=await api('/chat/gift',{recipient:target,amount:gift.amount.value});$('#p-note').textContent=d.message;setBal(d.balance);gift.reset()}catch(x){$('#p-note').textContent=x.message}b.disabled=false};
// чат
const chat=$('#chat'),list=$('#chat-list');let last=0,loading=false;
const add=m=>{if(m.id<=last)return;last=m.id;list.insertAdjacentHTML('beforeend',`<div class="msg"><button class="link" data-player="${esc(m.username)}">${esc(m.username)}</button>${m.is_admin?' · админ':''}<div>${esc(m.message)}</div></div>`);while(list.children.length>100)list.firstChild.remove();list.scrollTop=list.scrollHeight};
async function poll(){if(chat.hidden||loading||document.hidden)return;loading=true;try{(await api('/chat/messages?after='+last)).messages.forEach(add)}catch{}loading=false}
$('#chat-open').onclick=()=>{chat.hidden=!chat.hidden;poll()};$('#chat-close').onclick=()=>chat.hidden=true;
$('#chat-form').onsubmit=async e=>{e.preventDefault();const i=e.target.message,v=i.value.trim();if(!v)return;i.value='';
  try{await poll();add((await api('/chat/send',{message:v})).message)}catch(x){i.value=v;alert(x.message)}};
setInterval(poll,4000);
setInterval(async()=>{if(!document.hidden)try{$('#online-count').textContent=(await api('/online-ping')).online}catch{}},60000);
// колесо и монетка
const form=$('form[data-game]');
document.querySelectorAll('.chips').forEach(box=>{const inp=box.closest('form').stake;
  [['10',()=>10],['100',()=>100],['500',()=>500],['1000',()=>1000],['Мин',()=>1],['½',v=>v/2],['×2',v=>v*2],['Всё',()=>+$('[data-balance]').textContent.replace(/\D/g,'')]].forEach(([name,f])=>{
    const b=document.createElement('button');b.type='button';b.textContent=name;b.onclick=()=>inp.value=Math.max(1,Math.min(+inp.max,Math.floor(f(+inp.value||0))));box.append(b)})});
if(form){let angle=0;const fast=$('#fast');
  try{if(fast){fast.checked=localStorage.fast==='1';fast.onchange=()=>localStorage.fast=fast.checked?'1':'0'}}catch{}
  form.onsubmit=async e=>{e.preventDefault();const btn=form.querySelector('.wide'),out=$('#result'),data=new FormData(form);btn.disabled=true;out.textContent='…';
    try{const d=await api(form.dataset.game,data),coin=$('#coin'),wheel=$('#wheel');
      form.seq.value=d.seq;
      let ms=1500;
      if(wheel){const ids=wheel.dataset.ids.split(',');if(ids[d.index]!==String(d.id)){setBal(d.balance);alert(d.message+'. Колесо изменилось, обновляю.');location.reload();return}
        ms=fast.checked?1200:3500;const to=360-(d.index+.5)*360/wheel.dataset.n;const next=angle-angle%360+360*5+to;
        wheel.animate([{transform:`rotate(${angle}deg)`},{transform:`rotate(${next}deg)`}],{duration:ms,easing:'cubic-bezier(.1,.7,.1,1)',fill:'forwards'});angle=next}
      else{const end=Math.ceil(angle/360)*360+1800+(d.side==='green'?180:0);
        coin.animate([{transform:`rotateY(${angle}deg) scale(1)`},{transform:`rotateY(${(angle+end)/2}deg) scale(1.18)`},{transform:`rotateY(${end}deg) scale(1)`}],{duration:ms,easing:'cubic-bezier(.3,.5,.3,1)',fill:'forwards'});angle=end}
      setTimeout(()=>{out.textContent=d.message;setBal(d.balance);btn.disabled=false;pop(out);const win=coin?d.message.startsWith('Победа'):parseFloat(d.message.slice(1))>1;out.classList.toggle('good',win);if(win)burst(out)},ms);
    }catch(x){if(x.seq!=null)form.seq.value=x.seq;out.textContent=x.message;btn.disabled=false}};
}
// crash
if($('#crash')){
  const btn=$('#c-btn'),mult=$('#c-mult'),status=$('#c-status'),cf=$('#c-form');let st,offset=0,busy=false,pending=false,note='';
  const row=b=>`<div class="line ${b.status}"><span>${esc(b.username)}${b.round_id?`<small>Раунд ${b.round_id}</small>`:''}</span><b>${b.status==='won'?'+'+num(b.payout):(b.status==='lost'?'−':'')+num(b.stake)} ₽</b></div>`;
  const shown={};
  function paint(sel,items){const h=items.map(row).join('')||'<p class="muted">Пока пусто</p>';if(shown[sel]!==h){shown[sel]=h;$(sel).innerHTML=h}}
  async function load(){if(busy||document.hidden)return;busy=true;
    try{const t0=Date.now(),d=await api('/crash/state');offset=d.now-(t0+Date.now())/2000;
      if(d.round&&d.round.id<=dead){busy=false;return}st=d;if(st.round)wait(st.round.id);setBal(st.balance);
      paint('#c-bets',st.bets);paint('#c-history',st.history);$('#c-count').textContent=st.bets.length||'';}catch(x){status.textContent=x.message}busy=false}
  let dead=0,waiting=false;
  async function wait(id){if(waiting||document.hidden)return;waiting=true;
    try{const d=await api('/crash/wait/'+id);if(d.crashed){dead=id;st.round=st.mine=null;st.last={id,crash_at:d.crash_at};load()}
      else if(d.busy)await new Promise(r=>setTimeout(r,3000))}catch{await new Promise(r=>setTimeout(r,3000))}waiting=false}
  const screen=$('#c-screen'),plane=$('#plane'),trail=$('#c-trail');let flying=null;
  function boom(){plane.classList.add('broken');if(calm)return;
    const f=document.createElement('div');f.id='flash';f.innerHTML='<b>КРАШ!</b>';document.body.append(f);setTimeout(()=>f.remove(),1400);
    screen.animate([0,-14,12,-9,7,-4,0].map(x=>({transform:`translateX(${x}px)`})),500);burst(plane);navigator.vibrate?.(200)}
  function fly(r,run){
    if(flying&&(!r||r.id!==flying)){flying=null;boom()}
    if(r){flying=r.id;plane.classList.remove('broken')}
    screen.classList.toggle('flying',!!run);
    if(!r)return;
    const t=run?Date.now()/1000+offset-r.started_at:0,p=1-Math.exp(-t/6),x=12+p*66,y=84-p*40+(run?Math.sin(t*4)*1.5:0);
    plane.style.left=x+'%';plane.style.top=y+'%';plane.style.rotate=(-4-p*14+Math.sin(t*3)*3)+'deg';
    trail.setAttribute('d',run?`M0 100Q${x*.6} 100 ${x} ${y}`:'')}
  function draw(){requestAnimationFrame(draw);if(!st)return;const r=st.round,m=st.mine,now=Date.now()/1000+offset,run=r&&now>=r.started_at;
    const wait=!!r&&!run;screen.classList.toggle('counting',wait);
    mult.textContent=wait?Math.max(0,r.started_at-now).toFixed(1):(run?Math.exp((now-r.started_at)*.16):!r&&st.last?st.last.crash_at:1).toFixed(2)+'x';
    $('#c-screen').classList.toggle('crashed',!r&&!!st.last);
    status.textContent=note||(!r?(st.last?'Краш! Сделай ставку на новый раунд':'Сделай первую ставку'):run?'Раунд идёт':'До старта, секунд');
    fly(r,run);
    const cash=run&&m&&m.status==='playing';
    const label=cash?'Забрать '+num(Math.floor(m.stake*Math.exp((now-r.started_at)*.16)))+' ₽':run?'Ждём следующий раунд':m?'Ставка принята':'Поставить';
    if(btn.textContent!==label)btn.textContent=label;
    btn.disabled=pending||(!cash&&!!(run||m));cf.stake.hidden=cf.querySelector('.chips').hidden=!!(r&&(run||m));}
  cf.onsubmit=async e=>{e.preventDefault();if(pending)return;pending=true;const cash=st?.round&&st.mine?.status==='playing'&&Date.now()/1000+offset>=st.round.started_at;
    try{note=(await api(cash?'/crash/cashout':'/crash/bet',cash?{}:{stake:cf.stake.value})).message;if(cash)burst(btn)}catch(x){note=x.message}
    while(busy)await new Promise(r=>setTimeout(r,50));await load();pending=false;setTimeout(()=>note='',2500)};
  load();setInterval(load,400);draw();
}
})();
