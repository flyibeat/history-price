import {createOrderPage} from './orders.js';

/* The server owns prices, historical minima, permissions and all durable changes. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const meta = {categories:[],templates:{},units:{},liquid_rule:''};
const state = {id:null,unit:'',entryUnit:'',quoteUnit:'',mode:'trial',hist:null,selected:null,edit:null,del:null,busy:false,filters:{},key:null};
// Only view preferences live in this browser. Prices, history and permissions stay on the server.
const prefsKey='pricebook:prefs:'+(document.body.dataset.user||'');
function readPrefs(){try{const p=JSON.parse(localStorage.getItem(prefsKey));if(p&&p.v===1&&(p.category===null||Number.isInteger(p.category))&&p.units&&typeof p.units==='object')return p;}catch(e){}return {v:1,category:null,units:{}};}
function savePrefs(p){try{localStorage.setItem(prefsKey,JSON.stringify(p));}catch(e){}}
function rememberPrefs(){const c=cat();if(!c)return;const p=readPrefs();p.units[c.id]={unit:state.unit,quote:state.quoteUnit,entry:state.entryUnit};if(!c.archived)p.category=c.id;savePrefs(p);}
let stateSeq=0, historySeq=0, quoteSeq=0, quoteTimer, filterTimer, quoteOK=false;
const cat=()=>meta.categories.find(c=>c.id===state.id);
const active=()=>meta.categories.filter(c=>!c.archived);
const editable=()=>!!cat() && !cat().archived;
const btn=(op,label,extra='',disabled=false)=>'<button type="button" class="quiet-btn '+extra+'" data-op="'+op+'"'+(disabled?' disabled':'')+'>'+esc(label)+'</button>';
const unitLabel=()=>meta.units[state.unit]?.label||'';
const quoteUnit=()=>state.quoteUnit||state.unit;
function options(el, pairs, value){el.replaceChildren(...pairs.map(([v,n])=>new Option(n,String(v))));el.value=String(value??'');}
function message(text=''){const el=$('app-status');el.textContent=text;el.hidden=!text;}
function formMsg(text,err=false){
 const el=$('form-status');el.removeAttribute('data-unit-notice');
 el.textContent=text;el.className='message'+(err?' error':'');
}
function utcDay(s){return Date.parse(s+'T00:00:00Z');}
function today(){const d=new Date();return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');}
function uuid(){if(crypto.randomUUID)return crypto.randomUUID();const b=crypto.getRandomValues(new Uint8Array(16));b[6]=b[6]&15|64;b[8]=b[8]&63|128;const s=Array.from(b,x=>x.toString(16).padStart(2,'0')).join('');return [s.slice(0,8),s.slice(8,12),s.slice(12,16),s.slice(16,20),s.slice(20)].join('-');}
async function api(url, data){
 const o={method:data===undefined?'GET':'POST',credentials:'same-origin',headers:{Accept:'application/json'}};
 if(data!==undefined){o.headers['Content-Type']='application/json';o.headers['X-CSRFToken']=document.querySelector('[name=csrfmiddlewaretoken]').value;o.body=JSON.stringify(data);}
 const r=await fetch(url,o);if(r.status===401){location.assign('/login/');throw Error('请重新登录。');}
 let obj;try{obj=await r.json();}catch{throw Error(r.status===403?'安全校验未通过，请刷新并重新登录。':'服务暂时不可用，请稍后重试。');}
 if(!r.ok){const e=Error(obj.error||'操作未完成。');e.status=r.status;throw e;}return obj;
}
const run=fn=>(...args)=>Promise.resolve().then(()=>fn(...args)).catch(e=>message(e.message));
function endpoint(base,unit=state.unit){const q=new URLSearchParams({unit});for(const [k,v] of Object.entries(state.filters))if(v)q.set(k,v);return base+'?'+q;}
function navigate(v,focus=true){document.body.dataset.view=v;document.querySelectorAll('.mobile-nav button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===v)));if(focus&&matchMedia('(max-width:899px)').matches){scrollTo(0,0);$(v==='history'?'hist-title':'entry-title').focus({preventScroll:true});}}
const pinyin=new Intl.Collator('zh-CN-u-co-pinyin',{numeric:true});
// Chinese collation boundaries provide initials offline, without sending category names to a service.
const initials='abcdefghjklmnopqrstwxyz', boundaries=Array.from('阿八嚓哒妸发旮哈击喀垃妈拏噢趴七呥仨他挖昔压匝');
function categoryKey(text){
 return Array.from(text.normalize('NFKC').toLowerCase(),ch=>{
  if(!/\p{Script=Han}/u.test(ch))return ch;
  let i=boundaries.length-1;
  while(i>0&&pinyin.compare(ch,boundaries[i])<0)i--;
  return initials[i];
 }).join('').replace(/[^a-z0-9]/g,'');
}
const customSelect=CSS.supports('(appearance:base-select) and selector(::picker(select))');
function categoryPicker(select){
 const field=select.parentElement,label=field.querySelector('label');
 const search=document.createElement('button'),trigger=document.createElement('button');
 search.type=trigger.type='button';search.className='find-category';search.textContent='搜索';
 search.id=select.id+'-find';search.setAttribute('aria-label','搜索品类');
 trigger.id=select.id+'-trigger';trigger.className='category-trigger';trigger.hidden=true;
 trigger.append(document.createElement('span'));
 const panel=document.createElement('div'),input=document.createElement('input'),list=document.createElement('div');
 panel.className='category-popup';panel.hidden=true;
 input.type='search';input.placeholder='汉字或首字母';input.autocomplete='off';input.maxLength=32;
 input.id=select.id+'-query';input.setAttribute('aria-label','按名称或拼音首字母搜索品类');
 list.id=select.id+'-list';list.className='category-menu';list.setAttribute('role','group');list.setAttribute('aria-label','品类');
 for(const button of [trigger,search])button.setAttribute('aria-controls',list.id);
 panel.append(input,list);field.append(search,trigger,panel);
 let opener,items=[];
 function close(){
  panel.hidden=true;input.value='';
  for(const button of [trigger,search])button.setAttribute('aria-expanded','false');
 }
 function choose(item){
  close();opener.focus({preventScroll:true});
  if(item.value===select.value||select.disabled)return;
  select.value=item.value;select.dispatchEvent(new Event('change',{bubbles:true}));
 }
 function render(){
  const q=input.value.trim().normalize('NFKC').toLowerCase();
  const matches=items.filter(o=>o.name.includes(q)||o.key.includes(q));
  list.replaceChildren(...matches.map(item=>{
   const button=document.createElement('button');button.type='button';button.textContent=button.title=item.label;
   button.setAttribute('aria-pressed',String(item.value===select.value));button.onclick=()=>choose(item);return button;
  }));
  if(!matches.length){const empty=document.createElement('p');empty.textContent='没有匹配的品类';empty.role='status';list.append(empty);}
  list.scrollTop=0;
 }
 function open(button,query=''){
  if(select.disabled)return;
  opener=button;input.value=query;render();panel.hidden=false;button.setAttribute('aria-expanded','true');
  panel.scrollIntoView({block:'nearest'});
  const picked=list.querySelector('[aria-pressed=true]');
  if(button===trigger&&picked)picked.focus();else input.focus({preventScroll:true});
 }
 input.oninput=render;
 for(const button of [trigger,search])button.onclick=()=>panel.hidden?open(button):close();
 field.addEventListener('keydown',e=>{
  if(e.isComposing||e.ctrlKey||e.altKey||e.metaKey||select.disabled)return;
  if(panel.hidden){
   if(/^[a-z0-9]$/i.test(e.key)){e.preventDefault();open(search,e.key);}
   else if(e.target===trigger&&['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();open(trigger);}
   return;
  }
  if(e.key==='Escape'||e.key==='Tab'){if(e.key==='Escape')e.preventDefault();close();opener.focus();return;}
  const first=list.querySelector('button');
  if(e.target===input){
   if(e.key==='Enter'){e.preventDefault();first?.click();}
   if(e.key==='ArrowDown'){e.preventDefault();first?.focus();}
   return;
  }
  const next={ArrowDown:e.target.nextElementSibling,ArrowUp:e.target.previousElementSibling||input,Home:first,End:list.lastElementChild};
  if(Object.hasOwn(next,e.key)){e.preventDefault();next[e.key]?.focus();}
 });
 const dismiss=e=>{if(!panel.hidden&&!field.contains(e.target))close();};
 document.addEventListener('pointerdown',dismiss);document.addEventListener('focusin',dismiss);
 return (pairs,value)=>{
  close();options(select,pairs,value);
  items=Array.from(select.options,o=>({value:o.value,label:o.label,name:o.label.normalize('NFKC').toLowerCase(),key:categoryKey(o.label)}));
  select.title=select.selectedOptions[0]?.label||'';
  select.hidden=!customSelect&&pairs.length>6;trigger.hidden=!select.hidden;
  label.htmlFor=select.hidden?trigger.id:select.id;trigger.firstChild.textContent=trigger.title=select.title;
  if(customSelect)select.insertAdjacentHTML('afterbegin','<button type="button"><selectedcontent></selectedcontent></button>');
 };
}
const historyCategories=categoryPicker($('h-cat')),entryCategories=categoryPicker($('e-cat'));

function pinnedCategories(p=readPrefs()){
 return new Set(Array.isArray(p.pins)?p.pins.filter(Number.isInteger):[]);
}
function categoryOrder(pinned){
 const priority=c=>Number(!c.archived&&pinned.has(c.id));
 return (a,b)=>priority(b)-priority(a)||pinyin.compare(a.name,b.name);
}
function syncQuantityUnit(){
 const label=$('e-unit').selectedOptions[0]?.textContent||'';
 $('quantity-unit').textContent=label.replace(/^元\//,'');
}
function selectors(){
 // Sort menu copies only: the initial category and saved choices are independent of display order.
 const c=cat(), menu=meta.categories.filter(x=>!x.archived||x.id===state.id).sort(categoryOrder(pinnedCategories()));
 const browse=menu.map(x=>[x.id,x.archived?x.name+'（已移除）':x.name]);
 const choices=menu.filter(x=>!x.archived).map(x=>[x.id,x.name]);
 historyCategories(browse,c?.id);
 entryCategories(choices,editable()?c.id:'');
 const u=(c?.units||[]).map(k=>[k,meta.units[k].label]);
 options($('h-unit'),u,state.unit);options($('q-unit'),u,quoteUnit());
 // 公斤 and 千克 share one stored unit. Keep historical labels and conversion factors unchanged.
 options($('e-unit'),u.map(([k,label])=>[k,k==='kilo'?'元/公斤':label]),state.entryUnit);
 syncQuantityUnit();
 $('h-empty').hidden=!!c;$('h-panel').hidden=!c;$('e-panel').hidden=!editable();$('e-empty').hidden=editable();$('archive-note').hidden=!c?.archived;$('archive-note').textContent=c?.archived?'已移除 · '+c.name+'。仅可查历史，恢复后可继续录入。':'';
 if(!editable()){$('entry-badge').textContent=c?'只读':'暂无品类';$('e-empty-title').textContent=c?'已移除品类不能录入':'暂无可用品类';$('e-empty-note').textContent='可以新增或恢复品类，再继续试算和记实购。';$('return-active').hidden=!active().length;}
 const mixed=['gram','kilo','jin','liter','ml'].includes(state.unit);$('liquid-rule').hidden=!mixed;$('liquid-rule').textContent=mixed?'重量与容量按 '+meta.liquid_rule+' 近似换算；其他单位仅在有订单换算依据时参与比价。':'';
}
function presetFrom(end,months){
 if(!months)return '';
 const [y,m,day]=end.split('-').map(Number);
 const last=new Date(Date.UTC(y,m-months,0)).getUTCDate();
 return new Date(Date.UTC(y,m-1-months,Math.min(day,last))).toISOString().slice(0,10);
}
function markDatePreset(){
 const todayISO=today();
 for(const b of $('quick-dates').children){
  const n=Number(b.dataset.months);
  b.setAttribute('aria-pressed',String($('f-to').value===(n?todayISO:'')&&$('f-from').value===presetFrom(todayISO,n)));
 }
}
$('quick-dates').onclick=run(async e=>{
 const b=e.target.closest('button[data-months]');if(!b)return;
 const n=Number(b.dataset.months),end=today();
 $('f-from').value=presetFrom(end,n);$('f-to').value=n?end:'';readFilters();await refreshHistory();
});
function resetFilters(){state.filters={};for(const k of ['channel','promo','from','to','product'])$('f-'+k).value='';}
function readFilters(){state.filters=Object.fromEntries(['channel','promo','from','to','product'].map(k=>[k,$('f-'+k).value.trim()]));}
function optionsWithFilter(el, values, all, selected){const vs=[...new Set([...values,...(selected?[selected]:[])])];options(el,[['',all],...vs.map(v=>[v,v])],selected||'');}
function renderStats(h){
 $('price-stats').hidden=!h.total;
 $('stat-count').textContent=h.total+' 笔';
 for(const key of ['average','latest','highest']){
  const stat=h.stats?.[key];
  $('stat-'+key).textContent=stat?(stat.estimated?'约 ':'')+stat.price:'—';
 }
}
function showComparison(id,text){
 const line=$(id);line.textContent=text||'';
 line.className='verdict '+(text?.includes('便宜')?'below':text?.includes('贵')?'above':'');
}
// Zoom over purchase dates (not row indices): never split records on the same day.
function initChart(h){
 const days=[...new Set(h.points.map(p=>p.date))];
 h.window={days,start:0,size:days.length};
 $('chart-tools').hidden=days.length<2;
 drawWindow(0);
}
function drawWindow(start){
 const h=state.hist,{days,size}=h.window;
 const max=days.length-size,first=Math.max(0,Math.min(max,Math.round(start)));
 h.window.start=first;
 $('chart-in').disabled=size<=Math.min(2,days.length-1);
 $('chart-reset').disabled=$('chart-out').disabled=!max;
 $('chart-pan').hidden=!max;
 $('chart').classList.toggle('pannable',!!max);
 $('chart-range').max=max;$('chart-range').value=first;
 $('chart-span').textContent=max?size+' / '+days.length+' 个购买日':'全部日期';
 const from=days[first],to=days[first+size-1];
 $('chart-range').setAttribute('aria-valuetext',size?from+' 至 '+to:'');
 const visible=max?h.points.filter(r=>r.date>=from&&r.date<=to):h.points;
 graph(visible);
 markSelected();
}
function zoomChart(factor){
 const h=state.hist,{days,start,size}=h.window;
 const picked=days.indexOf(h.lookup.get(state.selected)?.date);
 const center=picked>=start&&picked<start+size?picked:start+(size-1)/2;
 const newSize=Math.max(Math.min(2,days.length-1),Math.min(days.length,Math.ceil(size*factor)));
 h.window.size=newSize;drawWindow(center-(newSize-1)/2);
}
$('chart-in').onclick=()=>zoomChart(.5);
$('chart-out').onclick=()=>zoomChart(2);
$('chart-reset').onclick=()=>zoomChart(Infinity);
$('chart-range').oninput=e=>drawWindow(Number(e.target.value));

// Pointer capture belongs to the stable wrapper, not the SVG redrawn while dragging.
const chart=$('chart');
let pan=null;
chart.onpointerdown=e=>{
 if(!state.hist||!e.isPrimary||e.button!==0||!chart.classList.contains('pannable'))return;
 pan={id:e.pointerId,x:e.clientX,start:state.hist.window.start,drag:false};
};
chart.onpointermove=e=>{
 if(!pan||pan.id!==e.pointerId)return;
 const dx=e.clientX-pan.x;
 if(!pan.drag&&Math.abs(dx)<6)return;
 if(!pan.drag){pan.drag=true;chart.setPointerCapture(e.pointerId);}
 const next=pan.start-Math.round(dx*state.hist.window.size/(chart.clientWidth*.8));
 if(next!==state.hist.window.start)drawWindow(next);
};
chart.onpointerup=chart.onpointercancel=chart.onlostpointercapture=e=>{if(pan?.id===e.pointerId)pan=null;};
chart.onpointerleave=e=>{if(!pan?.drag)pan=null;};

function graph(rows){
 $('chart-tip').hidden=true;
 if(!rows.length){$('chart').innerHTML='<p class="empty">暂无此单位的可比实购</p>';return;}
 const W=400,L=65,R=14,T=12,B=111,dp=meta.units[state.unit].dp;
 const [mn,mx]=rows.reduce(([lo,hi],r)=>[Math.min(lo,r.plot),Math.max(hi,r.plot)],[Infinity,-Infinity]);const pad=Math.max((mx-mn)*.22,mx*.025,10**-dp),lo=Math.max(0,mn-pad),hi=mx+pad;
 const d1=utcDay(rows[0].date),d2=utcDay(rows.at(-1).date);const x=r=>d1===d2?(L+W-R)/2:L+(W-L-R)*(utcDay(r.date)-d1)/(d2-d1),y=v=>B-(B-T)*(v-lo)/(hi-lo);
 let svg='<svg viewBox="0 0 400 140" role="group" aria-label="按购买日期排列的实购单价曲线">';for(const n of [hi,(hi+lo)/2,lo])svg+='<line class="gridline" x1="'+L+'" x2="'+(W-R)+'" y1="'+y(n)+'" y2="'+y(n)+'"/><text class="axis" x="'+(L-6)+'" y="'+(y(n)+4)+'" text-anchor="end">'+(n>=1e5||(n>0&&Number(n.toFixed(dp))===0)?n.toExponential(1):n.toFixed(dp))+'</text>';
 if(rows.length>1)svg+='<path class="track" d="'+rows.map((r,i)=>(i?'L':'M')+x(r).toFixed(2)+' '+y(r.plot).toFixed(2)).join(' ')+'"/>';
 const groups=new Map();
 for(const r of rows){
  const key=r.date+':'+r.plot;
  if(!groups.has(key))groups.set(key,[]);groups.get(key).push(r);
 }
 // Keep the generous tap areas behind the visible marks. Their paint order must not pick the order.
 const points=Array.from(groups.values(),group=>{
  const r=group[0];
  return {group,x:x(r),y:y(r.plot)};
 });
 svg+='<g class="point-hits" aria-hidden="true">'+points.map(p=>'<circle cx="'+p.x+'" cy="'+p.y+'" r="22"/>').join('')+'</g>';
 for(const {group,x:cx,y:cy} of points){
  const r=group[0],multiple=group.length>1;
  if(multiple)for(const item of group)state.hist.overlap.set(item.id,group);
  const label=esc([r.date,multiple?group.length+' 笔同价':r.channel,r.price+' '+unitLabel(),group.some(item=>item.estimated)?'含估算':'',r.lowest?'最低价':''].filter(Boolean).join('，'));
  const cl=r.lowest?'isdotmin':'dot';
  svg+='<g class="point" tabindex="0" role="button" data-rec="'+r.id+'" data-estimated="'+r.estimated+'" aria-label="'+label+'" transform="translate('+cx+' '+cy+')">'+(r.lowest?'<circle class="ring" r="8"/>':'')+(r.estimated?'<path class="'+cl+'" d="M0 -6L6 0L0 6L-6 0Z"/>':'<circle class="'+cl+'" r="4.7"/>');
  if(multiple)svg+='<text x="0" y="4" class="point-count" text-anchor="middle">'+group.length+'</text>';
  svg+='</g>';
 }
 svg+=d1===d2?'<text class="axis" x="'+x(rows[0])+'" y="134" text-anchor="middle">'+rows[0].date+'</text>':'<text class="axis" x="'+L+'" y="134">'+rows[0].date+'</text><text class="axis" x="386" y="134" text-anchor="end">'+rows.at(-1).date+'</text>';
 $('chart').innerHTML=svg+'</svg>';
 const plot=chart.querySelector('svg'),tip=$('chart-tip');
 const marks=plot.querySelectorAll('.point');
 points.forEach((point,i)=>point.mark=marks[i]);
 function closest(e){
  const mark=e.target.closest('.point');
  if(!mark&&!e.target.closest('.point-hits'))return;
  if(mark&&e.detail===0&&e.clientX===0&&e.clientY===0)return points.find(p=>p.mark===mark);
  const matrix=plot.getScreenCTM();if(!matrix)return;
  const at=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
  let nearest,distance=Infinity;
  for(const point of points){
   const d=(point.x-at.x)**2+(point.y-at.y)**2;
   if(d<distance){nearest=point;distance=d;}
  }
  return nearest;
 }
 let highlighted;
 function preview(point){
  if(point===highlighted)return;
  highlighted?.mark.classList.remove('hovering');highlighted=point;tip.hidden=!point;
  if(!point){tip.replaceChildren();return;}
  point.mark.classList.add('hovering');
  const r=point.group[0], count=point.group.length;
  const heading=(r.product||cat().name)+(count>1?' · 同价 '+count+' 笔，点选切换':'');
  const price=(r.estimated?'约 ':'')+r.price+' '+unitLabel();
  tip.innerHTML='<strong>'+esc(heading)+'</strong><span>'+esc([r.date,r.channel,r.promo].filter(Boolean).join(' · '))+'</span><b>实付 '+esc(r.amount)+' 元 · '+esc(price)+'</b>';
  const pos=new DOMPoint(point.x,point.y).matrixTransform(plot.getScreenCTM());
  const bounds=plot.closest('figure').getBoundingClientRect();
  const top=pos.y-bounds.top,spaceAbove=pos.y-plot.getBoundingClientRect().top;
  tip.style.left=Math.max(0,Math.min(bounds.width-tip.offsetWidth,pos.x-bounds.left-tip.offsetWidth/2))+'px';
  tip.style.top=(spaceAbove<tip.offsetHeight+12?top+12:top-tip.offsetHeight-12)+'px';
 }
 plot.onpointermove=e=>{if(e.pointerType!=='touch')preview(closest(e));};
 plot.onpointerleave=e=>{if(e.pointerType!=='touch')preview(null);};
 plot.onfocusin=e=>{if(e.target.matches('.point:focus-visible'))preview(points.find(p=>p.mark===e.target));};
 plot.onfocusout=()=>{if(!matchMedia('(max-width:899px)').matches)preview(null);};
 plot.addEventListener('dismiss-tip',()=>preview(null));
 plot.onkeydown=e=>{if(e.key==='Escape')preview(null);};
 // A touch immediately after a pan can end without a compatibility click.
 // Handle that tap on release; the following click may refresh the tip, not fetch twice.
 let tapId=null;
 function pickPoint(e){
  const point=closest(e);preview(point);
  if(point)showRow(point.group[0].id);
 }
 plot.onpointerdown=()=>{tapId=null;};
 plot.onpointerup=e=>{
  if(e.pointerType!=='touch'||!e.isPrimary||pan?.drag)return;
  tapId=e.pointerId;pickPoint(e);
 };
 plot.onclick=e=>{
  if(tapId!==null&&e.pointerId===tapId){tapId=null;preview(closest(e));return;}
  pickPoint(e);
 };
}
document.addEventListener('click',e=>{
 if(!chart.contains(e.target)&&!$('chart-tip').hidden)chart.querySelector('svg')?.dispatchEvent(new Event('dismiss-tip'));
});
function purchaseTotal(r){
 const unit=meta.units[r.entry_unit].label.replace('元/','');
 return '实付 '+r.amount+' 元 · '+r.entry_quantity+' '+unit;
}
function markSelected(){
 const group=state.hist?.overlap.get(state.selected);
 document.querySelectorAll('[data-rec]').forEach(n=>{
  const id=Number(n.dataset.rec);const match=id===state.selected||(n.classList.contains('point')&&id===group?.[0].id);
  n.setAttribute('aria-pressed',String(match));
 });
}
function selected(){
 const r=state.hist?.lookup.get(state.selected),el=$('selected-record');
 const group=state.hist?.overlap.get(state.selected);$('same-day').hidden=!group;
 if(group)options($('same-orders'),group.map((item,i)=>{
  const row=state.hist.lookup.get(item.id);
  const text=[i+1,row?.product,item.channel,row&&purchaseTotal(row)].filter(Boolean).join(' · ');
  return [item.id,text+(item.estimated?'（估算）':'')];
 }),state.selected);
 markSelected();
 if(!r){el.textContent='当前没有购买记录。';return;}
 const rate=r.price===null?'当前比较单位不可换算':(r.estimated?'约 ':'')+r.price+' '+unitLabel();
 el.innerHTML='<div class="row-head"><strong>'+esc(r.product||cat().name)+'</strong><span class="tag">'+(r.lowest?'最低价记录':'选中记录')+(r.estimated?' · 估算':'')+'</span></div><p class="meta">'+esc([r.date,r.channel,r.promo].filter(Boolean).join(' · '))+'</p><p class="sub">'+esc(r.summary)+' · 实付 '+esc(r.amount)+' 元 · '+esc(rate)+'</p>'+(editable()?'<div class="purchase-actions">'+btn('repeat-purchase','再买一笔','repeat')+btn('edit-purchase','编辑此笔')+btn('delete-purchase','删除此笔','danger-text')+'</div>':'');
 if(state.del===r.id)el.insertAdjacentHTML('beforeend','<div class="inline-op"><p>将 '+esc(r.date)+' 实付 '+esc(r.amount)+' 元的这笔实购移入回收站？可随时恢复。</p><div class="purchase-actions">'+btn('cancel-delete','取消')+btn('confirm-delete','确认移入回收站','danger-text')+'</div></div>');
}
function renderPreview(h){
 const rows=h.rows.slice(-3);
 for(const r of rows)h.lookup.set(r.id,r);
 const list=rows.slice().reverse().map(r=>{
  const rate=r.price===null?'不参与本单位比价':(r.estimated?'约 ':'')+r.price+' '+unitLabel();
  return '<li><button type="button" data-rec="'+r.id+'">'+
   '<span class="row-head"><strong>'+esc(r.product||cat().name)+'</strong><span class="price-num">'+esc(rate)+'</span></span>'+
   '<span class="order-total">'+esc(purchaseTotal(r))+'</span>'+
   '<span class="meta">'+esc([r.date,r.channel,r.promo].filter(Boolean).join(' · '))+'</span>'+
   '</button></li>';
 }).join('');
 $('orders').innerHTML=list||'<li class="hint">当前没有符合条件的实购。</li>';
 $('list-label').textContent='查看购买明细（共 '+h.total+' 笔）';
 const button=$('more-orders');button.hidden=false;
 button.textContent='查看全部订单（'+h.total+' 笔） →';
}
async function fetchDetails(h,params){
 const start=endpoint('/api/history/'+state.id+'/');
 try{
  const page=await api(start+'&'+new URLSearchParams({...params,revision:h.revision}));
  if(h!==state.hist||state.busy)return null;
  if(page.revision===h.revision)return page.rows;
 }catch(e){
  if(h!==state.hist||state.busy)return null;
  if(e.status!==409)throw e;
 }
 await refreshHistory();message('记录已有更新，已重新读取历史。');return null;
}
function renderHistory(h,pick){
 renderStats(h);
 state.hist=h;h.lookup=new Map(h.pinned.map(r=>[r.id,r]));
 renderPreview(h);
 const low=h.lookup.get(h.low),limited=Object.values(state.filters).some(Boolean);
 h.lowRecord=low;h.overlap=new Map();
 $('min-label').textContent=(limited?'筛选内最低单价':'历史最低单价')+(low?.estimated?'（估算）':'');$('min').textContent=low?.price||'—';$('min-unit').textContent=unitLabel();$('coverage').textContent='可比 '+h.comparable+' / '+h.total+' 笔实购'+(h.estimates?' · '+h.estimates+' 笔估算':'');const ties=h.ties;
 $('min-source').textContent=low?[low.date,low.channel,low.promo,...(ties>1?[ties+' 笔并列']:[])].filter(Boolean).join(' · '):'当前范围没有可比实购。';$('chart-unit').textContent=unitLabel()+' · 按购买日期';initChart(h);
 $('chart-caption').textContent=h.estimates?'圆点为准确换算，菱形为重量与容量的近似折算。点选可查原单位和原规格。':h.total&&!h.comparable?'当前单位下没有可比数据，原订单仍在购买明细中。':h.comparable===1?'仅一笔可比实购，只显示一个点。':'按实购日期显示，未购买的日期不补点。';
 if(h.overlap.size)$('chart-caption').textContent+=' 同日同价的点显示笔数，点选后可切换原单。';
 optionsWithFilter($('f-channel'),h.channels,'全部渠道',state.filters.channel);optionsWithFilter($('f-promo'),h.promos,'全部活动',state.filters.promo);
 for(const [id,vals] of [['products',h.products],['promos',['无活动','618','双十一','双十二',...h.promos]]])$(id).replaceChildren(...[...new Set(vals)].map(v=>new Option(v,v)));
 state.selected=h.lookup.has(pick)?pick:h.low??h.rows[0]?.id??null;state.del=null;selected();
}
function clearQuote(){
 ++quoteSeq;clearTimeout(quoteTimer);quoteOK=false;$('go').disabled=true;
 $('quote').setAttribute('aria-busy','false');$('q-price').textContent='—';$('q-unit').value=quoteUnit();
 $('verdict').className='verdict';$('verdict').textContent='';$('breakeven').textContent='';$('ref-scope').textContent='';
 showComparison('vs-average');showComparison('vs-latest');
 $('quote-label').textContent=state.mode==='paid'?'本笔折算单价':'本次试算单价';
}
let lastHistoryError=null;
function historyError(e){
 lastHistoryError=e.message;clearQuote();
 $('min-source').textContent=e.message;$('verdict').textContent='请核对筛选条件或重新加载历史。';
 formMsg(e.message,true);
 if(!state.busy&&e.status!==400){$('retry-history').hidden=false;$('retry-history').disabled=false;}
}
function clearHistoryError(){
 if(!lastHistoryError)return;
 if($('app-status').textContent===lastHistoryError)message();
 if($('form-status').textContent===lastHistoryError)formMsg('');
 $('retry-history').hidden=true;lastHistoryError=null;
}
function invalidateHistory(){
 $('chart-tip').hidden=true;$('chart-tip').replaceChildren();chart.classList.remove('pannable');
 pan=null;$('chart-tools').hidden=$('chart-pan').hidden=true;
 $('price-stats').hidden=true;
 markDatePreset();$('products').replaceChildren();
 clearHistoryError();const limited=Object.values(state.filters).some(Boolean);
 $('scope-label').textContent=limited?'已筛选：'+Object.values(state.filters).filter(Boolean).join(' · '):'筛选渠道、活动、日期和商品';
 $('more-orders').hidden=true;
 $('same-day').hidden=true;$('same-orders').replaceChildren();
 ++historySeq;clearQuote();state.hist=null;state.selected=null;state.del=null;
 $('min').textContent='—';$('min-label').textContent='历史最低单价';$('min-unit').textContent=unitLabel();
 $('min-source').textContent='正在读取…';$('list-label').textContent='购买明细';
 for(const id of ['chart','orders','coverage','chart-unit','chart-caption','selected-record'])$(id).replaceChildren();
 $('hist-note').textContent='最低价与曲线使用同一批实购记录。';
}
async function refreshHistory(pick=state.selected){
 clearTimeout(filterTimer);invalidateHistory();if(!cat())return;const seq=historySeq;
 try{
  const url=endpoint('/api/history/'+state.id+'/')+'&preview=1'+(pick?'&pick='+pick:'');
  const h=await api(url);if(seq!==historySeq)return;
  renderHistory(h,pick);scheduleQuote();
 }catch(e){
  if(seq!==historySeq)return;
  historyError(e);throw e;
 }
}
const idField=(id,label,v='',dec=false,placeholder='')=>'<label class="field">'+label+'<input id="'+id+'" type="text" inputmode="'+(dec?'decimal':'numeric')+'" maxlength="16" autocomplete="off" value="'+esc(v??'')+'" placeholder="'+esc(placeholder)+'"></label>';
function specFields(s={}){const c=cat();if(!c)return;let out='',hint='';
 if(c.template==='piece'){out=idField('pieces','总件数',s.pieces??'');hint='包装件数仅作明细；比价按本次计价单位和本次总量计算。';}
 else if(c.template==='paper'){out=idField('packs','总包数',s.packs??'')+idField('sheets','每包抽数',s.sheets??'')+'<details class="full"'+(s.grams?' open':'')+'><summary>补充总净重（选填）</summary>'+idField('paper-g','本次总净重（克）',s.grams??'',true,'已知才填')+'</details>';hint='包装信息仅作明细；比价按本次计价单位和本次总量计算。';}
 else if(c.template==='weight'){out=idField('roll-g','本次总净重（克）',s.grams??'',true)+idField('roll-count',c.roll?'总卷数（选填）':'总件数（选填）',s.count??'');hint='可补充原包装净重和数量；比价不额外乘'+(c.roll?'卷数。':'件数。');}
 else{out=idField('bottles','瓶／袋数',s.bottles??'')+idField('per-bottle','每份净含量',s.per??'',true)+'<label class="field full">包装标注单位<select id="measure"><option value="kg">千克</option><option value="g">克</option><option value="L">升</option><option value="mL">毫升</option></select></label>';hint='包装标注单位变化会同步本次计价单位；仍可单独调整，本次总量不从瓶／袋数推算。';}
 $('specs').innerHTML=out;if($('measure'))$('measure').value=s.measure||c.measure;$('spec-hint').textContent=hint;
}
function specInput(){const c=cat(),v=id=>$(id).value.trim();if(c.template==='piece')return{pieces:v('pieces')};if(c.template==='paper')return{packs:v('packs'),sheets:v('sheets'),grams:v('paper-g')};if(c.template==='weight')return{grams:v('roll-g'),count:v('roll-count')};return{bottles:v('bottles'),per:v('per-bottle'),measure:v('measure')};}
function modeUI(){const paid=state.mode==='paid';$('trial-mode').setAttribute('aria-pressed',String(!paid));$('paid-mode').setAttribute('aria-pressed',String(paid));$('paid-fields').hidden=!paid;$('editing').hidden=!state.edit;$('e-cat').disabled=!!state.edit;$('e-cat-trigger').disabled=$('e-cat-find').disabled=!!state.edit;$('entry-badge').textContent=state.edit?'修改原单':paid?'实购录入':'不记账';$('mode-note').textContent=paid?'填本商品分摊优惠、运费后的实付总额。':'修改即试算；不保存，也不会改变最低价和曲线。';$('amount-label').textContent=paid?'最终实付（元）':'到手总价（元）';$('go').textContent=state.edit?'保存修改':paid?'保存这笔实购':'用这份报价记实购';$('go').className=paid?'action':'action secondary';}
function scheduleQuote(){
 clearQuote();if(!editable()||!state.hist||state.busy)return;const seq=quoteSeq;
 $('quote-tag').textContent=state.mode==='paid'?'保存后才入历史':'不入历史';
 const target=quoteUnit();$('ref-scope').textContent='显示单位：'+(meta.units[target]?.label||'')+(target!==state.unit?'（上方最低价仍按 '+unitLabel()+'）':'')+' · 对比范围：'+[cat().name,...Object.values(state.filters).filter(Boolean)].join(' · ');
 if(!$('amount').value.trim()||!$('e-quantity').value.trim()){$('verdict').textContent='填写到手总价、本次计价单位和该单位的总量后即可比较。';return;}
 $('verdict').textContent='正在试算…';$('quote').setAttribute('aria-busy','true');const url=endpoint('/api/quote/'+state.id+'/',target),data={amount:$('amount').value.trim(),unit:state.entryUnit,quantity:$('e-quantity').value.trim(),spec:specInput()};
 if(state.edit)Object.assign(data,{edit_id:state.edit.id,version:state.edit.version});
 quoteTimer=setTimeout(async()=>{
  try{
   const q=await api(url,data);if(seq!==quoteSeq)return;
   if(q.revision!==state.hist.revision||(target===state.unit&&q.minimum!==(state.hist.lowRecord?.price??null))){
    const pick=state.selected;invalidateHistory();$('verdict').textContent='实购记录有更新，正在重新核对…';
    await sync(state.id,{pick});return;
   }
   $('q-price').textContent=q.price??'—';if(q.estimated)$('quote-label').textContent+='（估算）';
   showComparison('verdict',q.verdict);showComparison('vs-average',q.versus_average);showComparison('vs-latest',q.versus_latest);
   $('breakeven').textContent=q.cap===null?'':(q.approximate_comparison?'按此估算，整单上限为 ':'不高于最低价，整单最多 ')+q.cap+' 元。';
   quoteOK=true;$('go').disabled=false;
  }catch(e){if(seq===quoteSeq)$('verdict').textContent=e.message;else if(lastHistoryError===e.message)message(e.message);}
  finally{if(seq===quoteSeq)$('quote').setAttribute('aria-busy','false');}
 },160);
}
function resetDraft(){
 state.edit=null;state.mode='trial';state.key=uuid();
 for(const name of ['amount','e-quantity','b-channel','b-promo','b-name'])$(name).value='';
 const date=$('b-date');date.value=date.defaultValue=today();
 if(cat())specFields();
}
async function activate(id,{keep=false,pick=null}={}){++stateSeq;const same=state.id===id;state.id=id;const c=cat();if(!(same&&keep)){
 const defaultUnit=c?.default_unit||'';const saved=c&&readPrefs().units[c.id];
 state.unit=saved&&c.units.includes(saved.unit)?saved.unit:defaultUnit;state.quoteUnit=saved&&c.units.includes(saved.quote)?saved.quote:'';
 if(!same||!state.entryUnit)state.entryUnit=saved&&c.units.includes(saved.entry)?saved.entry:defaultUnit;
 resetDraft();resetFilters();formMsg('');
}if(c&&!c.archived)rememberPrefs();selectors();if(editable())modeUI();await refreshHistory(pick);}
async function sync(preferred=state.id,{keep=true,pick=null,allowArchive=false}={}){
 const seq=++stateSeq;let data;
 try{data=await api('/api/state/');}
 catch(e){
  if(seq!==stateSeq)return;
  if(!state.hist&&!state.busy)historyError(e);
  throw e;
 }
 if(seq!==stateSeq)return;Object.assign(meta,data);
 const known=new Set(meta.categories.map(c=>c.id)),p=readPrefs();let pruned=false;
 for(const k of Object.keys(p.units))if(!known.has(Number(k))){delete p.units[k];pruned=true;}
 if(Array.isArray(p.pins)&&p.pins.some(id=>!known.has(id))){p.pins=p.pins.filter(id=>known.has(id));pruned=true;}
 if(p.category!==null&&!known.has(p.category)){p.category=null;pruned=true;}if(pruned)savePrefs(p);
 showTrashCount(meta.categories.reduce((n,c)=>n+c.trash_count,0));
 const c=meta.categories.find(x=>x.id===preferred&&(!x.archived||allowArchive));
 await activate(c?.id??active()[0]?.id??null,{keep,pick});
 if($('cat-manager').open)managerList();
}
function hasDraft(includeTrial=false){
 const full=includeTrial||state.mode==='paid';
 const fields=full?$('draft'):$('paid-fields');
 const changed=Array.from(fields.querySelectorAll('input:not([type=search])')).some(el=>el.value.trim()!==el.defaultValue);
 return changed||(full&&$('measure')&&$('measure').value!==cat().measure);
}
function confirmCategorySwitch(id){
 if(id===state.id||!editable())return true;
 if(state.edit)return confirm('放弃尚未保存的修改？');
 return !hasDraft()||confirm('“'+cat().name+'”有尚未保存的实购内容。切换品类会清空这些内容，确定切换吗？');
}
async function changeCat(id){
 if(id===state.id)return;
 if(!confirmCategorySwitch(id)){selectors();return;}
 await activate(id);
}
async function changeUnit(v){if(!cat()?.units.includes(v))return;state.unit=v;rememberPrefs();selectors();await refreshHistory();}
const showRow=run(async id=>{
 const h=state.hist;if(!h||state.busy)return;
 state.selected=id;state.del=null;
 if(!h.lookup.has(id)){
  $('selected-record').textContent='正在读取原单…';$('same-day').hidden=true;
  const rows=await fetchDetails(h,{record:id});
  if(!rows||h!==state.hist||id!==state.selected)return;
  if(rows.length)h.lookup.set(id,rows[0]);
 }
 const {days,start,size}=h.window,row=h.lookup.get(id);
 const i=days.indexOf(row?.date);
 if(row?.price!=null&&i>=0&&(i<start||i>=start+size))drawWindow(i-Math.floor(size/2));
 selected();
});
$('same-orders').onchange=e=>showRow(Number(e.target.value));
$('orders').addEventListener('click',e=>{const n=e.target.closest('[data-rec]');if(n)showRow(Number(n.dataset.rec));});
$('chart').onkeydown=e=>{if(e.key===' '||e.key==='Enter'){const n=e.target.closest('[data-rec]');if(n){e.preventDefault();showRow(Number(n.dataset.rec));}}};
for(const id of ['h-cat','e-cat'])$(id).onchange=run(e=>changeCat(Number(e.target.value)));$('h-unit').onchange=run(e=>changeUnit(e.target.value));$('q-unit').onchange=e=>{const v=e.target.value;if(!cat()?.units.includes(v))return;state.quoteUnit=v===state.unit?'':v;rememberPrefs();scheduleQuote();};
function clearUnitNotice(){
 if($('form-status').hasAttribute('data-unit-notice'))formMsg('');
}
function setEntryUnit(next,fromPackaging=false){
 if(state.entryUnit===next||!cat()?.units.includes(next))return;
 const unit=$('e-unit'),qty=$('e-quantity'),hadQuantity=!!qty.value.trim();
 state.entryUnit=unit.value=next;qty.value='';syncQuantityUnit();rememberPrefs();
 clearUnitNotice();
 if(!hadQuantity&&!fromPackaging)return;
 const lead=fromPackaging?'本次计价单位已同步为'+unit.selectedOptions[0].textContent+'；':'计价单位已更改，';
 formMsg(lead+(hadQuantity?'请按新单位重新填写本次总量。':'仍可单独调整。'));
 $('form-status').setAttribute('data-unit-notice','');
}
$('e-unit').onchange=e=>{setEntryUnit(e.target.value);scheduleQuote();};
for(const k of ['channel','promo','from','to'])$('f-'+k).onchange=run(async()=>{readFilters();await refreshHistory();});$('f-product').oninput=()=>{readFilters();invalidateHistory();clearTimeout(filterTimer);filterTimer=setTimeout(run(()=>refreshHistory()),180);};$('clear-filters').onclick=run(async()=>{resetFilters();await refreshHistory();});
$('draft').addEventListener('input',e=>{
 if(e.target.id==='e-quantity'&&e.target.value.trim())clearUnitNotice();
 if(['amount','e-quantity'].includes(e.target.id)||e.target.closest('#specs'))scheduleQuote();
});
$('specs').onchange=e=>{
 if(e.target.id==='measure')setEntryUnit({kg:'kilo',g:'gram',L:'liter',mL:'ml'}[e.target.value],true);
 scheduleQuote();
};
$('trial-mode').onclick=()=>{if(state.edit&&!confirm('放弃尚未保存的编辑，转为试算？'))return;state.edit=null;state.mode='trial';modeUI();scheduleQuote();formMsg('');};$('paid-mode').onclick=()=>{state.mode='paid';modeUI();scheduleQuote();};$('cancel-edit').onclick=run(()=>activate(state.id));
document.querySelectorAll('.mobile-nav button').forEach(b=>b.onclick=()=>navigate(b.dataset.view));$('return-active').onclick=run(()=>activate(active()[0]?.id??null));
// Acknowledged writes are final. A failed read may only retry the read.
let committed=null;
function lockWrite(busy){
 state.busy=busy;
 for(const el of document.querySelectorAll('.topbar,.workbench,.mobile-nav'))el.inert=busy;
 if(busy){++stateSeq;clearQuote();}else scheduleQuote();
}
async function finishWrite(){
 const retry=$('retry-history');retry.hidden=true;retry.disabled=true;
 const {id,pick,note,allowArchive=false}=committed;
 try{
  await sync(id,{keep:true,pick,allowArchive});
 }catch(e){
  const warning=note+' 历史刷新失败，请重新加载历史，不要重复提交。';
  message(warning);formMsg(warning,true);retry.hidden=false;retry.disabled=false;retry.focus();return;
 }
 committed=null;lockWrite(false);message(note);formMsg(note);navigate('history');
 $('hist-note').textContent=note+' 历史已按当前筛选范围刷新。';
}
$('retry-history').onclick=run(async()=>{
 if(committed)return finishWrite();
 if(state.busy)return;
 await sync(state.id,{pick:state.selected,allowArchive:!!cat()?.archived});templateOptions();
});
async function writePurchase(url,data,note){
 const id=state.id;lockWrite(true);message();formMsg('正在保存…');
 let saved;
 try{saved=await api(url,data);}
 catch(e){
  lockWrite(false);
  const warning=e.status?e.message:'未确认保存结果，请先核对历史；重试时请保留原表单。';
  formMsg(warning,true);message(warning);return;
 }
 committed={id,pick:saved.id??null,note};
 resetDraft();resetFilters();invalidateHistory();modeUI();formMsg(note);message(note);
 await finishWrite();
}
function fillPurchase(r,repeat){
 if(repeat)resetDraft();else state.edit={id:r.id,version:r.version};
 state.mode='paid';state.entryUnit=r.entry_unit;
 $('amount').value=r.amount;$('e-quantity').value=r.entry_quantity;
 $('b-name').value=r.product;$('b-channel').value=r.channel;
 if(!repeat){$('b-date').value=r.date;$('b-promo').value=r.promo;}
 selectors();specFields(r.spec);modeUI();scheduleQuote();navigate('entry');
 formMsg(repeat?'已带入上次实购。请核对本次价格、日期和活动，保存后新增一笔。':'保存将修改原单，不会新增一笔。');
 if(repeat){$('amount').focus();$('amount').select();}
}
$('selected-record').onclick=run(async e=>{const op=e.target.closest('[data-op]')?.dataset.op,r=state.hist?.lookup.get(state.selected);if(!r||!editable()||state.busy)return;
 if(op==='edit-purchase'||op==='repeat-purchase'){
  const repeat=op==='repeat-purchase';
  if(repeat&&(state.edit||hasDraft(true))&&!confirm('当前表单有未保存的内容。确定用这笔购买替换吗？'))return;
  fillPurchase(r,repeat);
 }
 else if(op==='delete-purchase'||op==='cancel-delete'){state.del=op==='delete-purchase'?r.id:null;selected();}
 else if(op==='confirm-delete'&&state.del===r.id)await writePurchase('/api/buy/'+state.id+'/'+r.id+'/',{action:'delete',confirm:true,version:r.version},'已移入回收站，可在页面顶部恢复。');
});
$('draft').onsubmit=async e=>{e.preventDefault();if(state.busy||!editable()||!quoteOK)return;if(state.mode==='trial'){state.mode='paid';modeUI();scheduleQuote();formMsg('请核对购买日期和实付金额，再确认保存。');$('b-date').focus();return;}
 const id=state.id,editing=state.edit;
 const data={amount:$('amount').value.trim(),unit:state.entryUnit,quantity:$('e-quantity').value.trim(),spec:specInput(),date:$('b-date').value,channel:$('b-channel').value.trim(),promo:$('b-promo').value.trim(),product:$('b-name').value.trim()};let url='/api/buy/'+id+'/';if(editing){url+=editing.id+'/';Object.assign(data,{action:'update',version:editing.version});}else data.request_id=state.key;
 await writePurchase(url,data,editing?'实购修改已保存。':'实购已保存。');
};
const bin=$('trash');
let trashPage=1,trashSeq=0,trashRows=new Map();
function showTrashCount(count){
 $('open-trash').textContent=count?'回收站（'+count+'）':'回收站';
}
function trashRow(item){
 const title=item.product?item.category_name+' · '+item.product:item.category_name;
 const details=[item.date,item.channel,item.promo].filter(Boolean).join(' · ');
 const actions=item.archived?
  '<p class="hint">原品类已移除，请先恢复品类。</p>'+btn('manage-archived','去管理品类'):
  btn('restore-order','恢复原单','restore-order')+btn('purge-order','彻底删除','danger-text');
 return [
  '<li data-order="'+item.id+'"><div class="row-head"><strong>'+esc(title)+'</strong><span class="price-num">¥'+esc(item.amount)+'</span></div>',
  '<p class="sub">'+esc(details)+'</p><p class="sub">'+esc(item.summary)+'</p>',
  '<time class="hint">移入时间：'+esc(item.deleted)+'</time>',
  '<div class="m-actions">'+actions+'</div></li>'
 ].join('');
}
async function loadTrash(page){
 const seq=++trashSeq;trashRows.clear();
 $('trash-status').textContent='正在读取回收站…';$('trash-list').replaceChildren();
 $('trash-nav').hidden=true;$('trash-reload').hidden=true;$('trash-body').scrollTop=0;
 try{
  const data=await api('/api/trash/?page='+page);if(!bin.open||seq!==trashSeq)return;
  trashPage=data.page;showTrashCount(data.total);
  for(const item of data.rows)trashRows.set(item.id,item);
  $('trash-status').textContent=data.total?'共 '+data.total+' 笔 · 最近移入的在前':'回收站为空。';
  $('trash-list').innerHTML=data.rows.map(trashRow).join('');
  $('trash-page').textContent=data.page+' / '+data.pages;
  $('trash-prev').disabled=data.page<=1;$('trash-next').disabled=data.page>=data.pages;$('trash-nav').hidden=data.pages<=1;
 }catch(e){
  if(!bin.open||seq!==trashSeq)return;
  $('trash-status').textContent=e.message;$('trash-reload').hidden=false;
 }
}
$('open-trash').onclick=()=>{if(state.busy||managerBusy)return;bin.showModal();loadTrash(1);};
$('trash-close').onclick=()=>bin.close();
bin.oncancel=e=>{if(state.busy)e.preventDefault();};
bin.onclose=()=>{++trashSeq;trashRows.clear();$('trash-list').replaceChildren();};
$('trash-prev').onclick=()=>loadTrash(trashPage-1);
$('trash-next').onclick=()=>loadTrash(trashPage+1);
$('trash-reload').onclick=()=>loadTrash(trashPage);
function confirmPurge(row,item){
 const actions=row.querySelector('.m-actions');
 const warning='彻底删除 '+item.date+(item.channel?' 在'+item.channel:'')+' 实付 '+item.amount+' 元的订单？删除后无法从回收站恢复。';
 actions.hidden=true;row.insertAdjacentHTML('beforeend','<div class="inline-op" role="alert"><p>'+esc(warning)+'</p><div class="m-actions">'+
  btn('cancel-purge','取消')+btn('confirm-order-purge','确认彻底删除','danger-text')+'</div></div>');
 row.querySelector('[data-op=cancel-purge]').focus();
}
$('trash-list').onclick=run(async e=>{
 const button=e.target.closest('[data-op]');if(!button||state.busy)return;
 const row=button.closest('[data-order]'),item=trashRows.get(Number(row.dataset.order));if(!item)return;
 const op=button.dataset.op;
 if(op==='manage-archived'){bin.close();await openManager();managerTab(true);return;}
 if(op==='cancel-purge'){row.querySelector('.inline-op').remove();row.querySelector('.m-actions').hidden=false;row.querySelector('[data-op=purge-order]').focus();return;}
 if(op==='purge-order'){confirmPurge(row,item);return;}
 if(!['confirm-order-purge','restore-order'].includes(op))return;
 const restore=op==='restore-order';
 lockWrite(true);bin.inert=true;
 $('trash-status').textContent=restore?'正在恢复…':'正在彻底删除…';
 try{
  await api('/api/trash/'+item.category+'/'+item.id+'/',{version:item.version,action:restore?'restore':'purge',confirm:!restore});
 }catch(err){
  bin.inert=false;lockWrite(false);trashRows.clear();$('trash-list').replaceChildren();$('trash-nav').hidden=true;
  $('trash-status').textContent=err.message+' 请重新加载后核对。';$('trash-reload').hidden=false;$('trash-reload').focus();return;
 }
 bin.inert=false;bin.close();
 const note=restore?'已恢复至“'+item.category_name+'”。':'已彻底删除这笔订单。';
 // Keep drafts and filters intact when managing an order in another category.
 if(!state.hist)resetFilters();
 const pick=restore&&item.category===state.id?item.id:state.selected;
 committed={id:state.id,pick,note,allowArchive:!!cat()?.archived};invalidateHistory();message(note);
 await finishWrite();
});
let archivedTab=false, operation=null, managerBusy=false;
const hints={piece:'可选：记录包装总件数。',paper:'可选：记录总包数、每包抽数或总净重。',weight:'可选：记录整单净重与卷数／件数。',liquid:'可选：照包装填写瓶袋数和每份净含量。'};
function mgrMsg(s,bad=false){$('mgr-status').textContent=s;$('mgr-status').className='mgr-status'+(bad?' bad':'');}
function rowButton(op,c,label,danger=false,disabled=false){return '<button type="button" class="quiet-btn'+(danger?' danger-text':'')+'" data-op="'+op+'" aria-label="'+esc(label+'：'+c.name)+'"'+(disabled?' disabled':'')+'>'+label+'</button>';}
function managerList(){const pins=pinnedCategories(),cats=meta.categories.filter(c=>c.archived===archivedTab).sort(categoryOrder(pins));$('list-active').textContent='可用（'+active().length+'）';$('list-archived').textContent='已移除（'+(meta.categories.length-active().length)+'）';for(const [id,yes] of [['list-active',!archivedTab],['list-archived',archivedTab]])$(id).setAttribute('aria-pressed',String(yes));$('cat-list').setAttribute('aria-label',archivedTab?'已移除品类列表':'可用品类列表');
 if(!cats.length){$('cat-list').innerHTML='<li class="hint">'+(archivedTab?'没有已移除的品类。':'没有可用品类；可新增或恢复。')+'</li>';return;}
 $('cat-list').innerHTML=cats.map(c=>{const n=esc(c.name),act=operation?.id===c.id?operation.op:null;let inline='';
 if(act==='rename')inline='<form class="inline-op" data-rename-form><label class="field">新名称<input id="rename-name" maxlength="32" autocomplete="off" value="'+n+'"></label><div class="m-actions"><button class="quiet-btn" type="submit">保存名称</button>'+rowButton('cancel',c,'取消')+'</div></form>';
 const total=c.count+c.trash_count;
 const counts=c.count+' 笔实购'+(c.trash_count?'，回收站 '+c.trash_count+' 笔':'');
 if(act==='archive')inline='<div class="inline-op"><p>将“'+n+'”移出可用列表？保留 '+counts+'，可查历史或恢复。</p><div class="m-actions">'+rowButton('cancel',c,'取消')+rowButton('confirm-archive',c,'确认移除',true)+'</div></div>';
 if(act==='purge')inline='<div class="inline-op purge-box"><h3 id="purge-question">彻底删除“'+n+'”？</h3><p>'+(total?'将一并清除 '+counts+'，共 '+total+' 笔订单及对应的明细、最低价和价格曲线。':'0 笔实购，只会删除品类本身。')+' 此操作不能恢复。</p>'+(total?'<label class="field">输入完整品类名以确认<input id="purge-name" maxlength="32" autocomplete="off" autocapitalize="off" spellcheck="false" aria-describedby="purge-question purge-help"></label><p id="purge-help" class="hint" role="status">名称须完全一致，再点确认。</p>':'')+'<div class="m-actions">'+rowButton('cancel',c,'取消')+rowButton('confirm-purge',c,'确认彻底删除',true,total>0)+'</div></div>';
 return '<li data-cid="'+c.id+'"><div class="mrow"><div><strong>'+n+'</strong><span class="hint">'+esc(meta.templates[c.template])+' · '+counts+'</span></div><div class="m-actions">'+(c.archived?rowButton('view',c,'查看历史')+rowButton('restore',c,'恢复')+rowButton('purge',c,'彻底删除',true):rowButton('pin',c,pins.has(c.id)?'取消置顶':'置顶',false,!!operation)+rowButton('rename',c,'改名')+rowButton('archive',c,'移除'))+'</div></div>'+inline+'</li>';}).join('');}
function managerTab(v){archivedTab=v;operation=null;managerList();mgrMsg(v?'可恢复，或彻底删除品类及其实购。':'移除保留历史；改名不改变包装信息样式或已有记录。');}
async function openManager(){const d=$('cat-manager');operation=null;managerTab(!!cat()?.archived||!active().length);if(!d.open){d.showModal();$('mgr-close').focus({preventScroll:true});}await sync(state.id,{keep:true,pick:state.selected,allowArchive:!!cat()?.archived});}
function templateOptions(){options($('cat-template'),Object.entries(meta.templates),$('cat-template').value||'piece');$('tpl-hint').textContent=hints[$('cat-template').value]||'';}
async function mutateCat(url,data,opts){if(managerBusy||!confirmCategorySwitch(opts.id))return;managerBusy=true;mgrMsg('正在保存…');try{const r=await api(url,data);operation=null;archivedTab=opts.tab;const id=opts.id==='new'?r.id:opts.id;await sync(id,{keep:true,allowArchive:!!meta.categories.find(x=>x.id===id)?.archived&&opts.allowArchive});if(opts.newName)$('cat-name').value='';managerList();mgrMsg(opts.ok);}
 catch(e){if(e.status===409||e.status===404){operation=null;try{await sync(state.id,{keep:true,allowArchive:!!cat()?.archived});}catch{}managerList();}mgrMsg(e.message,true);}finally{managerBusy=false;}}
$('manage-cats').onclick=run(openManager);document.querySelectorAll('[data-open-manager]').forEach(b=>b.onclick=run(openManager));$('mgr-close').onclick=()=>$('cat-manager').close();$('cat-manager').addEventListener('close',()=>{operation=null;});$('list-active').onclick=()=>{if(!managerBusy)managerTab(false);};$('list-archived').onclick=()=>{if(!managerBusy)managerTab(true);};$('cat-template').onchange=()=>$('tpl-hint').textContent=hints[$('cat-template').value];
$('cat-add').onsubmit=async e=>{e.preventDefault();const name=$('cat-name').value.trim();if(!name){mgrMsg('请输入品类名称。',true);$('cat-name').focus();return;}await mutateCat('/api/categories/',{name,template:$('cat-template').value},{id:'new',tab:false,newName:true,ok:'已添加“'+name+'”。'});};
$('cat-list').onsubmit=async e=>{e.preventDefault();if(!e.target.matches('[data-rename-form]')||operation?.op!=='rename')return;const name=$('rename-name').value.trim();await mutateCat('/api/category/'+operation.id+'/',{action:'rename',name,version:operation.version},{id:state.id,tab:false,ok:'品类名称已保存，原记录未改变。'});};
function checkNameInput(e){if(e.target.id!=='purge-name'||operation?.op!=='purge')return;const matches=!e.isComposing&&e.target.value===operation.name;const b=$('cat-list').querySelector('[data-op=confirm-purge]');if(b)b.disabled=!matches;e.target.setAttribute('aria-invalid',String(!!e.target.value&&!matches));$('purge-help').textContent=matches?'名称匹配，可确认彻底删除。':'名称须完全一致，再点确认。';}
$('cat-list').addEventListener('input',checkNameInput);$('cat-list').addEventListener('compositionend',checkNameInput);
$('cat-list').onclick=run(async e=>{const b=e.target.closest('[data-op]');if(!b||managerBusy)return;const id=Number(b.closest('[data-cid]').dataset.cid),c=meta.categories.find(x=>x.id===id),op=b.dataset.op;if(!c)return;const actions='/api/category/'+id+'/';
 if(op==='pin'&&!c.archived){
  const prefs=readPrefs(),pins=pinnedCategories(prefs),add=!pins.has(id);
  if(add)pins.add(id);else pins.delete(id);
  prefs.pins=[...pins];savePrefs(prefs);
  if(pinnedCategories().has(id)!==add){mgrMsg('未能保存置顶，请检查浏览器是否允许本地存储。',true);return;}
  selectors();managerList();
  $('cat-list').querySelector('[data-cid="'+id+'"] [data-op=pin]').focus();
  mgrMsg('“'+c.name+'”已'+(add?'置顶':'取消置顶')+'，仅当前浏览器的本账号生效。');return;
 }
 if(op==='cancel'){operation=null;managerList();mgrMsg('已取消，数据未改动。');return;}
 if(op==='view'){if(!c.archived||!confirmCategorySwitch(id))return;$('cat-manager').close();await activate(id);navigate('history');return;}
 if(op==='restore'){await mutateCat(actions,{action:'restore',version:c.version},{id:state.id??id,tab:false,ok:'已恢复“'+c.name+'”。'});return;}
 if(op==='rename'||op==='archive'||op==='purge'){if((op==='purge')!==c.archived)return;operation={id,op,version:c.version,name:c.name,count:c.count,trashed:c.trash_count};managerList();if(op==='rename'){$('rename-name').focus();$('rename-name').select();}else if(op==='purge'&&(c.count||c.trash_count))$('purge-name').focus();else $('cat-list').querySelector('[data-op=cancel]')?.focus();mgrMsg('请核对目标后操作。');return;}
 if(operation?.id!==id)return;
 if(op==='confirm-archive'&&operation.op==='archive')await mutateCat(actions,{action:'archive',version:operation.version},{id:state.id===id?null:state.id,tab:false,ok:'已移除，原实购记录仍可查。'});
 if(op==='confirm-purge'&&operation.op==='purge'&&c.archived){const typed=$('purge-name')?.value||'';if((operation.count||operation.trashed)&&typed!==operation.name)return;await mutateCat(actions,{action:'purge',version:operation.version,count:operation.count,trash_count:operation.trashed,typed_name:typed,confirm:true},{id:state.id===id?null:state.id,tab:true,ok:'已彻底删除“'+c.name+'”及其 '+(operation.count+operation.trashed)+' 笔订单。'});}
});
// Keep draft and filter values in the live home document, never in the URL or browser storage.
const homeTitle=document.title;
let homeScroll=0,returnFocus=null,dirtyHome=false,pendingEntry=null;
const orderPage=createOrderPage({
 api,esc,options,optionsWithFilter,today,presetFrom,meta,
 categories:()=>meta.categories.slice().sort(categoryOrder(pinnedCategories())),
 editingId:()=>state.edit?.id,
 onSelect(row,repeat){
  if((state.edit||hasDraft(true))&&!confirm('首页有尚未保存的内容。确定用这笔购买替换吗？'))return;
  pendingEntry={row,repeat};leaveOrders();
 },
 onDeleted(){
  dirtyHome=true;
  if(!orderPage.visible())run(refreshHome)();
 }
});
async function refreshHome(){
 await sync(state.id,{keep:true,pick:state.selected,allowArchive:!!cat()?.archived});dirtyHome=false;
}
function showOrders(fromHome){
 if(document.body.dataset.page!=='orders'){homeScroll=window.scrollY;returnFocus=document.activeElement;}
 document.title='全部订单 · 买价簿';document.body.dataset.page='orders';
 const params=new URLSearchParams(location.search);
 const category=Number(params.get('category'))||null;
 const c=meta.categories.find(item=>item.id===category);
 orderPage.open(category,fromHome?state.unit:c?.default_unit||state.unit,fromHome?state.filters:{});
 window.scrollTo(0,0);
}
function enterOrders(){
 if(state.busy)return;
 const path='/orders/'+(state.id?'?category='+state.id:'');
 history.pushState({fromBook:true},'',path);showOrders(true);
}
async function showHome(){
 orderPage.close();document.title=homeTitle;document.body.dataset.page='home';
 const entry=pendingEntry;pendingEntry=null;
 if(entry){
  const {row,repeat}=entry;
  lockWrite(true);
  try{
   await sync(row.category,{keep:true,pick:row.id});dirtyHome=false;
   if(state.id!==row.category||!editable()){message('该品类已移除或不可用，请重新核对。');return;}
  }finally{lockWrite(false);}
  fillPurchase(row,repeat);$('amount').focus();$('amount').select();return;
 }
 if(dirtyHome)await refreshHome();
 if(orderPage.visible())return;
 returnFocus?.focus({preventScroll:true});window.scrollTo(0,homeScroll);
}
function leaveOrders(){
 if(history.state?.fromBook){history.back();return;}
 history.replaceState(null,'','/');run(showHome)();
}
history.scrollRestoration='manual';
$('orders-back').onclick=e=>{e.preventDefault();leaveOrders();};
$('more-orders').onclick=$('browse-all').onclick=enterOrders;
window.addEventListener('popstate',run(async()=>{
 if(location.pathname==='/orders/')showOrders(!!history.state?.fromBook);
 else if(orderPage.visible())await showHome();
}));
async function boot(){
 try{
  await sync(readPrefs().category,{keep:false});templateOptions();message();
  if(location.pathname==='/orders/')showOrders(false);
 }catch(e){
  if(orderPage.visible())$('order-state').textContent=e.message;else message(e.message);
 }
}
document.addEventListener('visibilitychange',run(async()=>{
 if(document.hidden||state.busy||managerBusy||$('cat-manager').open)return;
 if(orderPage.visible()){dirtyHome=true;await orderPage.refresh();return;}
 if(bin.open){await loadTrash(trashPage);return;}
 if(!state.hist)return;
 const pick=state.selected;invalidateHistory();
 await sync(state.id,{keep:true,pick,allowArchive:!!cat()?.archived});
}));
boot();
})();
