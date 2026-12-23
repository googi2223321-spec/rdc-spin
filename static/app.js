(()=>{
const $=s=>document.querySelector(s),csrf=$('meta[name=csrf]').content,me=document.body.dataset.me;
const esc=v=>String(v).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),num=v=>Number(v).toLocaleString('ru-RU');
let balRaf,balTo;
const setBal=v=>{const el=$('[data-balance]');if(balTo===v)return;balTo=v;cancelAnimationFrame(balRaf);const from=+el.textContent.replace(/\D/g,''),t0=performance.now();
  const step=t=>{const k=Math.max(0,Math.min(1,(t-t0)/600));el.textContent=num(Math.round(from+(v-from)*k));if(k<1)balRaf=requestAnimationFrame(step)};balRaf=requestAnimationFrame(step)};
const calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
// Мягкий снег: создаём слой один раз, CSS анимирует частицы.
const snowLayer=$('#snow');
if(snowLayer&&!calm){
  const count=innerWidth<700?18:30;
  for(let i=0;i<count;i++){
    const flake=document.createElement('i');
    flake.style.setProperty('--x',(Math.random()*100)+'%');
    flake.style.setProperty('--d',(14+Math.random()*18)+'s');
    flake.style.setProperty('--delay',(-Math.random()*28)+'s');
    flake.style.setProperty('--s',(1.5+Math.random()*3.5)+'px');
    flake.style.setProperty('--drift',(Math.random()*100-50)+'px');
    flake.style.setProperty('--o',(.18+Math.random()*.5).toFixed(2));
    snowLayer.append(flake);
  }
}
function burst(el){if(calm)return;const r=el.getBoundingClientRect();
  for(let i=0;i<36;i++){const s=document.createElement('i');s.className='spark';s.style.cssText=`left:${r.left+r.width/2}px;top:${r.top+r.height/2}px;background:hsl(${i*37},95%,62%)`;document.body.append(s);
    const a=Math.random()*6.28,d=60+Math.random()*150;s.animate([{transform:'none',opacity:1},{transform:`translate(${Math.cos(a)*d}px,${Math.sin(a)*d+90}px) rotate(${d*5}deg)`,opacity:0}],{duration:900+Math.random()*500,easing:'cubic-bezier(.15,.6,.4,1)'}).onfinish=()=>s.remove()}}
const pop=el=>el.animate([{transform:'scale(.6)',opacity:0},{transform:'scale(1.12)',opacity:1},{transform:'none'}],350);
async function api(url,data){
  const o={cache:'no-store'};
  if(data){data=new URLSearchParams(data);data.set('_csrf',csrf);o.method='POST';o.body=data}
  const r=await fetch(url,o);let d;
  try{d=await r.json()}catch{throw Error('Обнови страницу и попробуй снова')}
  if(!r.ok)throw Error(d.message||d.error||'Ошибка');return d;
}
document.addEventListener('submit',e=>{const q=e.submitter?.dataset.confirm||e.target.dataset.confirm;if(q&&!confirm(q))e.preventDefault()});
document.querySelectorAll('.adm table').forEach(t=>{const h=[...t.querySelectorAll('th')].map(x=>x.textContent);t.querySelectorAll('tbody tr').forEach(r=>[...r.cells].forEach((c,i)=>c.dataset.label=h[i]))});
if(!me)return;
setInterval(async()=>{if(!document.hidden)try{$('#online-count').textContent=(await api('/online-ping')).online}catch{}},60000);
// колесо и монетка
const form=$('form[data-game]');
document.querySelectorAll('.chips').forEach(box=>{const boxForm=box.closest('form');[10,100,500,1000].forEach(v=>{const b=document.createElement('button');b.type='button';b.textContent=v;b.onclick=()=>{boxForm.stake.value=v;box.querySelectorAll('button').forEach(x=>x.classList.remove('is-active'));b.classList.add('is-active')};box.append(b)})});
if(form){let angle=0;const fast=$('#fast');
  try{if(fast){fast.checked=localStorage.fast==='1';fast.onchange=()=>localStorage.fast=fast.checked?'1':'0'}}catch{}
  form.onsubmit=async e=>{e.preventDefault();const btn=form.querySelector('.wide'),out=$('#result'),data=new FormData(form);btn.disabled=true;out.textContent='…';
    try{const d=await api(form.dataset.game,data),coin=$('#coin'),wheel=$('#wheel');
      // После успешного раунда сервер выдаёт новый seq — держим скрытое поле актуальным.
      const seqInput=form.querySelector('input[name="seq"]');
      if(seqInput&&d.seq!==undefined)seqInput.value=String(d.seq);
      let ms=900;
      if(wheel){const ids=wheel.dataset.ids.split(',');if(ids[d.index]!==String(d.id)){setBal(d.balance);alert(d.message+'. Колесо изменилось, обновляю.');location.reload();return}
        ms=fast.checked?1200:3500;const to=360-(d.index+.5)*360/wheel.dataset.n;const next=angle-angle%360+360*5+to;
        wheel.animate([{transform:`rotate(${angle}deg)`},{transform:`rotate(${next}deg)`}],{duration:ms,easing:'cubic-bezier(.1,.7,.1,1)',fill:'forwards'});angle=next}
      else coin.classList.add('flip');
      setTimeout(()=>{if(coin){coin.className='coin huge '+(d.side==='green'?'green':'')}out.textContent=d.message;setBal(d.balance);btn.disabled=false;pop(out);const win=coin?d.message.startsWith('Победа'):parseFloat(d.message.slice(1))>1;out.classList.toggle('good',win);if(win)burst(out)},ms);
    }catch(x){out.textContent=x.message;btn.disabled=false}};
}

})();