/* The server owns prices, historical minima, permissions and all durable changes. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const meta = {categories:[],templates:{},units:{},liquid_rule:''};
const state = {id:null,unit:'',entryUnit:'',mode:'trial',hist:null,selected:null,edit:null,del:null,busy:false,filters:{},key:null};
let stateSeq=0, historySeq=0, quoteSeq=0, quoteTimer, filterTimer, quoteOK=false;
const cat=()=>meta.categories.find(c=>c.id===state.id);
const active=()=>meta.categories.filter(c=>!c.archived);
const editable=()=>!!cat() && !cat().archived;
const btn=(op,label,extra='',disabled=false)=>'<button type="button" class="quiet-btn '+extra+'" data-op="'+op+'"'+(disabled?' disabled':'')+'>'+esc(label)+'</button>';
const unitLabel=()=>meta.units[state.unit]?.label||'';
function options(el, pairs, value){el.replaceChildren(...pairs.map(([v,n])=>new Option(n,String(v))));el.value=String(value??'');}
function message(text=''){const el=$('app-status');el.textContent=text;el.hidden=!text;}
function formMsg(text,err=false){$('form-status').textContent=text;$('form-status').className='message'+(err?' error':'');}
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
function endpoint(base){const q=new URLSearchParams({unit:state.unit});for(const [k,v] of Object.entries(state.filters))if(v)q.set(k,v);return base+'?'+q;}
function navigate(v,focus=true){document.body.dataset.view=v;document.querySelectorAll('.mobile-nav button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===v)));if(focus&&matchMedia('(max-width:899px)').matches){scrollTo(0,0);$(v==='history'?'hist-title':'entry-title').focus({preventScroll:true});}}
function selectors(){
 const c=cat(), choices=active().map(x=>[x.id,x.name]),browse=choices.slice();if(c?.archived)browse.push([c.id,c.name+'（已移除）']);
 options($('h-cat'),browse,c?.id);options($('e-cat'),choices,editable()?c.id:'');const u=(c?.units||[]).map(k=>[k,meta.units[k].label]);options($('h-unit'),u,state.unit);options($('e-unit'),u,state.entryUnit);
 $('h-empty').hidden=!!c;$('h-panel').hidden=!c;$('e-panel').hidden=!editable();$('e-empty').hidden=editable();$('archive-note').hidden=!c?.archived;$('archive-note').textContent=c?.archived?'已移除 · '+c.name+'。仅可查历史，恢复后可继续录入。':'';
 if(!editable()){$('entry-badge').textContent=c?'只读':'暂无品类';$('e-empty-title').textContent=c?'已移除品类不能录入':'暂无可用品类';$('e-empty-note').textContent='可以新增或恢复品类，再继续试算和记实购。';$('return-active').hidden=!active().length;}
 const mixed=['gram','kilo','jin','liter','ml'].includes(state.unit);$('liquid-rule').hidden=!mixed;$('liquid-rule').textContent=mixed?'重量与容量按 '+meta.liquid_rule+' 近似换算；其他单位仅在有订单换算依据时参与比价。':'';
}
function resetFilters(){state.filters={};for(const k of ['channel','promo','from','to','product'])$('f-'+k).value='';}
function readFilters(){state.filters=Object.fromEntries(['channel','promo','from','to','product'].map(k=>[k,$('f-'+k).value.trim()]));}
function optionsWithFilter(el, values, all, selected){const vs=[...new Set([...values,...(selected?[selected]:[])])];options(el,[['',all],...vs.map(v=>[v,v])],selected||'');}
function graph(rows){
 if(!rows.length){$('chart').innerHTML='<p class="empty">暂无此单位的可比实购</p>';return;}
 const W=400,L=65,R=14,T=12,B=111,dp=meta.units[state.unit].dp;
 const [mn,mx]=rows.reduce(([lo,hi],r)=>[Math.min(lo,r.plot),Math.max(hi,r.plot)],[Infinity,-Infinity]);const pad=Math.max((mx-mn)*.22,mx*.025,10**-dp),lo=Math.max(0,mn-pad),hi=mx+pad;
 const d1=utcDay(rows[0].date),d2=utcDay(rows.at(-1).date);const x=r=>d1===d2?(L+W-R)/2:L+(W-L-R)*(utcDay(r.date)-d1)/(d2-d1),y=v=>B-(B-T)*(v-lo)/(hi-lo);
 let svg='<svg viewBox="0 0 400 140" role="group" aria-label="按购买日期排列的实购单价曲线">';for(const n of [hi,(hi+lo)/2,lo])svg+='<line class="gridline" x1="'+L+'" x2="'+(W-R)+'" y1="'+y(n)+'" y2="'+y(n)+'"/><text class="axis" x="'+(L-6)+'" y="'+(y(n)+4)+'" text-anchor="end">'+(n>=1e5?n.toExponential(1):n.toFixed(dp))+'</text>';
 if(rows.length>1)svg+='<path class="track" d="'+rows.map((r,i)=>(i?'L':'M')+x(r).toFixed(2)+' '+y(r.plot).toFixed(2)).join(' ')+'"/>';
 for(const r of rows){const label=esc([r.date,r.channel,r.promo,r.price+' '+unitLabel(),...(r.estimated?['估算']:[]),...(r.lowest?['最低价']:[])].join('，')),cl=r.lowest?'isdotmin':'dot';svg+='<g class="point" tabindex="0" role="button" data-rec="'+r.id+'" data-estimated="'+r.estimated+'" aria-label="'+label+'" transform="translate('+x(r)+' '+y(r.plot)+')"><title>'+label+'</title><circle r="22" fill="transparent"/>'+(r.lowest?'<circle class="ring" r="8"/>':'')+(r.estimated?'<path class="'+cl+'" d="M0 -6L6 0L0 6L-6 0Z"/>':'<circle class="'+cl+'" r="4.7"/>')+'</g>';}
 svg+=d1===d2?'<text class="axis" x="'+x(rows[0])+'" y="134" text-anchor="middle">'+rows[0].date+'</text>':'<text class="axis" x="'+L+'" y="134">'+rows[0].date+'</text><text class="axis" x="386" y="134" text-anchor="end">'+rows.at(-1).date+'</text>';
 $('chart').innerHTML=svg+'</svg>';
}
function selected(){
 const r=state.hist?.rows.find(r=>r.id===state.selected),el=$('selected-record');
 document.querySelectorAll('[data-rec]').forEach(n=>n.setAttribute('aria-pressed',String(Number(n.dataset.rec)===state.selected)));
 if(!r){el.textContent='当前没有购买记录。';return;}
 const rate=r.price===null?'当前比较单位不可换算':(r.estimated?'约 ':'')+r.price+' '+unitLabel();
 el.innerHTML='<div class="row-head"><strong>'+esc(r.product||cat().name)+'</strong><span class="tag">'+(r.lowest?'最低价记录':'选中记录')+(r.estimated?' · 估算':'')+'</span></div><p class="meta">'+esc([r.date,r.channel,r.promo].join(' · '))+'</p><p class="sub">'+esc(r.summary)+' · 实付 '+esc(r.amount)+' 元 · '+esc(rate)+'</p>'+(editable()?'<div class="purchase-actions">'+btn('edit-purchase','编辑此笔')+btn('delete-purchase','删除此笔','danger-text')+'</div>':'');
 if(state.del===r.id)el.insertAdjacentHTML('beforeend','<div class="inline-op"><p>删除 '+esc(r.date)+' 实付 '+esc(r.amount)+' 元的这笔实购？不能恢复。</p><div class="purchase-actions">'+btn('cancel-delete','取消')+btn('confirm-delete','确认删除此笔','danger-text')+'</div></div>');
}
function renderHistory(h,pick){
 state.hist=h;const low=h.rows.find(r=>r.id===h.low),limited=Object.values(state.filters).some(Boolean);
 $('scope-label').textContent=limited?'已筛选：'+Object.values(state.filters).filter(Boolean).join(' · '):'筛选渠道、活动、日期和商品';
 $('min-label').textContent=(limited?'筛选内最低单价':'历史最低单价')+(low?.estimated?'（估算）':'');$('min').textContent=low?.price||'—';$('min-unit').textContent=unitLabel();$('coverage').textContent='可比 '+h.comparable+' / '+h.total+' 笔实购'+(h.estimates?' · '+h.estimates+' 笔估算':'');const ties=h.rows.filter(r=>r.lowest).length;
 $('min-source').textContent=low?[low.date,low.channel,low.promo,...(ties>1?[ties+' 笔并列']:[])].join(' · '):'当前范围没有可比实购。';$('chart-unit').textContent=unitLabel()+' · 按购买日期';graph(h.rows.filter(r=>r.price!==null));
 $('chart-caption').textContent=h.estimates?'圆点为准确换算，菱形为重量与容量的近似折算。点选可查原单位和原规格。':h.total&&!h.comparable?'当前单位下没有可比数据，原订单仍在购买明细中。':h.comparable===1?'仅一笔可比实购，只显示一个点。':'每个点是一笔实购，未购买的日期不补点。';
 $('orders').innerHTML=h.rows.slice().reverse().map(r=>'<li><button type="button" data-rec="'+r.id+'"><span>'+esc(r.date+' · '+r.channel)+'<br><small>'+esc(r.promo)+'</small></span><span class="price-num">'+(r.price===null?'不参与本单位比价':(r.estimated?'约 ':'')+esc(r.price+' '+unitLabel()))+'</span></button></li>').join('');$('list-label').textContent='查看购买明细（'+h.total+' 笔）';
 optionsWithFilter($('f-channel'),h.channels,'全部渠道',state.filters.channel);optionsWithFilter($('f-promo'),h.promos,'全部活动',state.filters.promo);
 for(const [id,vals] of [['channels',['京东','拼多多','天猫',...h.channels]],['promos',['无活动','618','双十一','双十二',...h.promos]]])$(id).replaceChildren(...[...new Set(vals)].map(v=>new Option(v,v)));
 state.selected=h.rows.some(r=>r.id===pick)?pick:h.low??h.rows[0]?.id??null;state.del=null;selected();
}
function invalidateHistory(){++historySeq;++quoteSeq;clearTimeout(quoteTimer);quoteOK=false;$('go').disabled=true;state.hist=null;state.selected=null;$('min').textContent='—';$('min-source').textContent='正在读取…';$('coverage').textContent='';$('chart').replaceChildren();$('orders').replaceChildren();$('selected-record').replaceChildren();$('list-label').textContent='购买明细';}
async function refreshHistory(pick=state.selected){invalidateHistory();if(!cat())return;const seq=historySeq;try{const h=await api(endpoint('/api/history/'+state.id+'/'));if(seq!==historySeq)return;renderHistory(h,pick);scheduleQuote();}catch(e){if(seq===historySeq){$('min-source').textContent=e.message;formMsg(e.message,true);}throw e;}}
const idField=(id,label,v='',dec=false,placeholder='')=>'<label class="field">'+label+'<input id="'+id+'" type="text" inputmode="'+(dec?'decimal':'numeric')+'" maxlength="16" autocomplete="off" value="'+esc(v??'')+'" placeholder="'+esc(placeholder)+'"></label>';
function specFields(s={}){const c=cat();if(!c)return;let out='',hint='';
 if(c.template==='piece'){out=idField('pieces','总件数',s.pieces??'');hint='包装件数仅作明细；比价按本次计价单位和本次总量计算。';}
 else if(c.template==='paper'){out=idField('packs','总包数',s.packs??'')+idField('sheets','每包抽数',s.sheets??'')+'<details class="full"'+(s.grams?' open':'')+'><summary>补充总净重（选填）</summary>'+idField('paper-g','本次总净重（克）',s.grams??'',true,'已知才填')+'</details>';hint='包装信息仅作明细；比价按本次计价单位和本次总量计算。';}
 else if(c.template==='weight'){out=idField('roll-g','本次总净重（克）',s.grams??'',true)+idField('roll-count',c.roll?'总卷数（选填）':'总件数（选填）',s.count??'');hint='可补充原包装净重和数量；比价不额外乘'+(c.roll?'卷数。':'件数。');}
 else{out=idField('bottles','瓶／袋数',s.bottles??'')+idField('per-bottle','每份净含量',s.per??'',true)+'<label class="field full">包装标注单位<select id="measure"><option value="kg">千克</option><option value="g">克</option><option value="L">升</option><option value="mL">毫升</option></select></label>';hint='包装标注单位变化会同步本次计价单位；仍可单独调整，本次总量不从瓶／袋数推算。';}
 $('specs').innerHTML=out;if($('measure'))$('measure').value=s.measure||c.measure;$('spec-hint').textContent=hint;
}
function specInput(){const c=cat(),v=id=>$(id).value.trim();if(c.template==='piece')return{pieces:v('pieces')};if(c.template==='paper')return{packs:v('packs'),sheets:v('sheets'),grams:v('paper-g')};if(c.template==='weight')return{grams:v('roll-g'),count:v('roll-count')};return{bottles:v('bottles'),per:v('per-bottle'),measure:v('measure')};}
function modeUI(){const paid=state.mode==='paid';$('trial-mode').setAttribute('aria-pressed',String(!paid));$('paid-mode').setAttribute('aria-pressed',String(paid));$('paid-fields').hidden=!paid;$('editing').hidden=!state.edit;$('e-cat').disabled=!!state.edit;$('entry-badge').textContent=state.edit?'修改原单':paid?'实购录入':'不记账';$('mode-note').textContent=paid?'填本商品分摊优惠、运费后的实付总额。':'修改即试算；不保存，也不会改变最低价和曲线。';$('amount-label').textContent=paid?'最终实付（元）':'到手总价（元）';$('go').textContent=state.edit?'保存修改':paid?'保存这笔实购':'用这份报价记实购';$('go').className=paid?'action':'action secondary';}
function scheduleQuote(){
 const seq=++quoteSeq;clearTimeout(quoteTimer);quoteOK=false;$('go').disabled=true;$('quote').setAttribute('aria-busy','false');if(!editable())return;
 $('quote-label').textContent=state.mode==='paid'?'本笔折算单价':'本次试算单价';$('quote-tag').textContent=state.mode==='paid'?'保存后才入历史':'不入历史';$('q-unit').textContent=unitLabel();$('q-price').textContent='—';$('breakeven').textContent='';$('verdict').className='verdict';$('ref-scope').textContent='比较单位：'+unitLabel()+' · 对比范围：'+[cat().name,...Object.values(state.filters).filter(Boolean)].join(' · ');
 if(!$('amount').value.trim()||!$('e-quantity').value.trim()){$('verdict').textContent='填写到手总价、本次计价单位和该单位的总量后即可比较。';return;}
 $('verdict').textContent='正在试算…';$('quote').setAttribute('aria-busy','true');const url=endpoint('/api/quote/'+state.id+'/'),data={amount:$('amount').value.trim(),unit:state.entryUnit,quantity:$('e-quantity').value.trim(),spec:specInput()};
 quoteTimer=setTimeout(async()=>{try{const q=await api(url,data);if(seq!==quoteSeq)return;$('q-price').textContent=q.price??'—';if(q.estimated)$('quote-label').textContent+='（估算）';$('verdict').textContent=q.verdict;$('verdict').className='verdict '+(q.verdict.includes('便宜')?'below':q.verdict.includes('贵')?'above':'');$('breakeven').textContent=q.cap===null?'':(q.approximate_comparison?'按此估算，整单上限为 ':'不高于最低价，整单最多 ')+q.cap+' 元。';quoteOK=true;$('go').disabled=state.busy;}catch(e){if(seq===quoteSeq)$('verdict').textContent=e.message;}finally{if(seq===quoteSeq)$('quote').setAttribute('aria-busy','false');}},160);
}
async function activate(id,{keep=false,pick=null}={}){const same=state.id===id;state.id=id;const c=cat();if(!(same&&keep)){
 const defaultUnit=c?.default_unit||'';state.unit=defaultUnit;
 if(!same||!state.entryUnit)state.entryUnit=defaultUnit;
 if(!same)$('e-quantity').value='';
 state.edit=null;state.mode='trial';state.key=uuid();resetFilters();$('amount').value='';$('b-date').value=today();$('b-channel').value='';$('b-promo').value='';$('b-name').value='';if(c)specFields();formMsg('');
}selectors();if(editable())modeUI();await refreshHistory(pick);}
async function sync(preferred=state.id,{keep=true,pick=null,allowArchive=false}={}){const seq=++stateSeq;const data=await api('/api/state/');if(seq!==stateSeq)return;Object.assign(meta,data);const c=meta.categories.find(x=>x.id===preferred&&(!x.archived||allowArchive));await activate(c?.id??active()[0]?.id??null,{keep,pick});if($('cat-manager').open)managerList();}
async function changeCat(id){if(state.edit&&state.id!==id&&!confirm('放弃尚未保存的修改？')){selectors();return;}await activate(id);}
async function changeUnit(v){if(!cat()?.units.includes(v))return;state.unit=v;selectors();await refreshHistory();}
function showRow(id){if(!state.hist?.rows.some(r=>r.id===id))return;state.selected=id;state.del=null;selected();}
for(const id of ['chart','orders'])$(id).addEventListener('click',e=>{const n=e.target.closest('[data-rec]');if(n)showRow(Number(n.dataset.rec));});$('chart').onkeydown=e=>{if(e.key===' '||e.key==='Enter'){const n=e.target.closest('[data-rec]');if(n){e.preventDefault();showRow(Number(n.dataset.rec));}}};
for(const id of ['h-cat','e-cat'])$(id).onchange=run(e=>changeCat(Number(e.target.value)));$('h-unit').onchange=run(e=>changeUnit(e.target.value));$('e-unit').onchange=e=>{state.entryUnit=e.target.value;scheduleQuote();};
for(const k of ['channel','promo','from','to'])$('f-'+k).onchange=run(async()=>{readFilters();await refreshHistory();});$('f-product').oninput=()=>{readFilters();invalidateHistory();clearTimeout(filterTimer);filterTimer=setTimeout(run(()=>refreshHistory()),180);};$('clear-filters').onclick=run(async()=>{resetFilters();await refreshHistory();});
$('draft').addEventListener('input',e=>{if(e.target.id==='e-cat'||e.target.id==='e-unit')return;scheduleQuote();});$('specs').onchange=e=>{
 if(e.target.id==='measure'){const next={kg:'kilo',g:'gram',L:'liter',mL:'ml'}[e.target.value],unit=$('e-unit'),option=[...unit.options].find(x=>x.value===next);
  if(option&&state.entryUnit!==next){const hadQuantity=!!$('e-quantity').value.trim();state.entryUnit=next;unit.value=next;if(hadQuantity)$('e-quantity').value='';formMsg('本次计价单位已同步为'+option.textContent+'；'+(hadQuantity?'请按新单位重新填写本次总量。':'仍可单独调整。'));}}
 scheduleQuote();};
$('trial-mode').onclick=()=>{if(state.edit&&!confirm('放弃尚未保存的编辑，转为试算？'))return;state.edit=null;state.mode='trial';modeUI();scheduleQuote();formMsg('');};$('paid-mode').onclick=()=>{state.mode='paid';modeUI();scheduleQuote();};$('cancel-edit').onclick=run(()=>activate(state.id));
document.querySelectorAll('.mobile-nav button').forEach(b=>b.onclick=()=>navigate(b.dataset.view));$('return-active').onclick=run(()=>activate(active()[0]?.id??null));
$('selected-record').onclick=run(async e=>{const op=e.target.closest('[data-op]')?.dataset.op,r=state.hist?.rows.find(x=>x.id===state.selected);if(!r||!editable()||state.busy)return;
 if(op==='edit-purchase'){state.edit={id:r.id,version:r.version};state.mode='paid';$('amount').value=r.amount;$('b-date').value=r.date;$('b-name').value=r.product;$('b-channel').value=r.channel;$('b-promo').value=r.promo;state.entryUnit=r.entry_unit;$('e-quantity').value=r.entry_quantity;selectors();specFields(r.spec);modeUI();scheduleQuote();formMsg('保存将修改原单，不会新增一笔。');navigate('entry');}
 else if(op==='delete-purchase'||op==='cancel-delete'){state.del=op==='delete-purchase'?r.id:null;selected();}
 else if(op==='confirm-delete'&&state.del===r.id){state.busy=true;try{await api('/api/buy/'+state.id+'/'+r.id+'/',{action:'delete',confirm:true,version:r.version});state.edit=null;await sync(state.id,{keep:false});message('已删除这笔实购。');}finally{state.busy=false;scheduleQuote();}}
});
$('draft').onsubmit=async e=>{e.preventDefault();if(state.busy||!editable()||!quoteOK)return;if(state.mode==='trial'){state.mode='paid';modeUI();scheduleQuote();formMsg('补全购买日期和渠道，再确认保存。');$('b-date').focus();return;}
 const id=state.id,editing=state.edit;state.busy=true;$('go').disabled=true;formMsg('正在保存…');
 try{const data={amount:$('amount').value.trim(),unit:state.entryUnit,quantity:$('e-quantity').value.trim(),spec:specInput(),date:$('b-date').value,channel:$('b-channel').value.trim(),promo:$('b-promo').value.trim(),product:$('b-name').value.trim()};let url='/api/buy/'+id+'/';if(editing){url+=editing.id+'/';Object.assign(data,{action:'update',version:editing.version});}else data.request_id=state.key;
 const saved=await api(url,data);state.edit=null;state.key=uuid();state.mode='trial';resetFilters();await sync(id,{keep:true,pick:saved.id});modeUI();navigate('history');const note=editing?'实购修改已保存。':'实购已保存。';formMsg(note);message(note);$('hist-note').textContent=note+' 价格曲线已按全部实购重新计算。';}
 catch(err){formMsg(err.message,true);}finally{state.busy=false;scheduleQuote();}
};
let archivedTab=false, operation=null, managerBusy=false;
const hints={piece:'可选：记录包装总件数。',paper:'可选：记录总包数、每包抽数或总净重。',weight:'可选：记录整单净重与卷数／件数。',liquid:'可选：照包装填写瓶袋数和每份净含量。'};
function mgrMsg(s,bad=false){$('mgr-status').textContent=s;$('mgr-status').className='mgr-status'+(bad?' bad':'');}
function rowButton(op,c,label,danger=false,disabled=false){return '<button type="button" class="quiet-btn'+(danger?' danger-text':'')+'" data-op="'+op+'" aria-label="'+esc(label+'：'+c.name)+'"'+(disabled?' disabled':'')+'>'+label+'</button>';}
function managerList(){const cats=meta.categories.filter(c=>c.archived===archivedTab);$('list-active').textContent='可用（'+active().length+'）';$('list-archived').textContent='已移除（'+(meta.categories.length-active().length)+'）';for(const [id,yes] of [['list-active',!archivedTab],['list-archived',archivedTab]])$(id).setAttribute('aria-pressed',String(yes));$('cat-list').setAttribute('aria-label',archivedTab?'已移除品类列表':'可用品类列表');
 if(!cats.length){$('cat-list').innerHTML='<li class="hint">'+(archivedTab?'没有已移除的品类。':'没有可用品类；可新增或恢复。')+'</li>';return;}
 $('cat-list').innerHTML=cats.map(c=>{const n=esc(c.name),act=operation?.id===c.id?operation.op:null;let inline='';
 if(act==='rename')inline='<form class="inline-op" data-rename-form><label class="field">新名称<input id="rename-name" maxlength="32" autocomplete="off" value="'+n+'"></label><div class="m-actions"><button class="quiet-btn" type="submit">保存名称</button>'+rowButton('cancel',c,'取消')+'</div></form>';
 if(act==='archive')inline='<div class="inline-op"><p>将“'+n+'”移出可用列表？保留 '+c.count+' 笔实购，可查历史或恢复。</p><div class="m-actions">'+rowButton('cancel',c,'取消')+rowButton('confirm-archive',c,'确认移除',true)+'</div></div>';
 if(act==='purge')inline='<div class="inline-op purge-box"><h3 id="purge-question">彻底删除“'+n+'”？</h3><p>'+(c.count?'将一并清除 '+c.count+' 笔实购及对应的明细、最低价和价格曲线。':'0 笔实购，只会删除品类本身。')+' 此操作不能恢复。</p>'+(c.count?'<label class="field">输入完整品类名以确认<input id="purge-name" maxlength="32" autocomplete="off" autocapitalize="off" spellcheck="false" aria-describedby="purge-question purge-help"></label><p id="purge-help" class="hint" role="status">名称须完全一致，再点确认。</p>':'')+'<div class="m-actions">'+rowButton('cancel',c,'取消')+rowButton('confirm-purge',c,'确认彻底删除',true,c.count>0)+'</div></div>';
 return '<li data-cid="'+c.id+'"><div class="mrow"><div><strong>'+n+'</strong><span class="hint">'+esc(meta.templates[c.template])+' · '+c.count+' 笔实购</span></div><div class="m-actions">'+(c.archived?rowButton('view',c,'查看历史')+rowButton('restore',c,'恢复')+rowButton('purge',c,'彻底删除',true):rowButton('rename',c,'改名')+rowButton('archive',c,'移除'))+'</div></div>'+inline+'</li>';}).join('');}
function managerTab(v){archivedTab=v;operation=null;managerList();mgrMsg(v?'可恢复，或彻底删除品类及其实购。':'移除保留历史；改名不改变包装信息样式或已有记录。');}
async function openManager(){const d=$('cat-manager');operation=null;managerTab(!!cat()?.archived||!active().length);if(!d.open){d.showModal();$('mgr-close').focus({preventScroll:true});}await sync(state.id,{keep:true,pick:state.selected,allowArchive:!!cat()?.archived});}
function templateOptions(){options($('cat-template'),Object.entries(meta.templates),$('cat-template').value||'piece');$('tpl-hint').textContent=hints[$('cat-template').value]||'';}
async function mutateCat(url,data,opts){if(managerBusy)return;managerBusy=true;mgrMsg('正在保存…');try{const r=await api(url,data);operation=null;archivedTab=opts.tab;const id=opts.id==='new'?r.id:opts.id;await sync(id,{keep:true,allowArchive:!!meta.categories.find(x=>x.id===id)?.archived&&opts.allowArchive});if(opts.newName)$('cat-name').value='';managerList();mgrMsg(opts.ok);}
 catch(e){if(e.status===409||e.status===404){operation=null;try{await sync(state.id,{keep:true,allowArchive:!!cat()?.archived});}catch{}managerList();}mgrMsg(e.message,true);}finally{managerBusy=false;}}
$('manage-cats').onclick=run(openManager);document.querySelectorAll('[data-open-manager]').forEach(b=>b.onclick=run(openManager));$('mgr-close').onclick=()=>$('cat-manager').close();$('cat-manager').addEventListener('close',()=>{operation=null;});$('list-active').onclick=()=>{if(!managerBusy)managerTab(false);};$('list-archived').onclick=()=>{if(!managerBusy)managerTab(true);};$('cat-template').onchange=()=>$('tpl-hint').textContent=hints[$('cat-template').value];
$('cat-add').onsubmit=async e=>{e.preventDefault();const name=$('cat-name').value.trim();if(!name){mgrMsg('请输入品类名称。',true);$('cat-name').focus();return;}await mutateCat('/api/categories/',{name,template:$('cat-template').value},{id:'new',tab:false,newName:true,ok:'已添加“'+name+'”。'});};
$('cat-list').onsubmit=async e=>{e.preventDefault();if(!e.target.matches('[data-rename-form]')||operation?.op!=='rename')return;const name=$('rename-name').value.trim();await mutateCat('/api/category/'+operation.id+'/',{action:'rename',name,version:operation.version},{id:state.id,tab:false,ok:'品类名称已保存，原记录未改变。'});};
function checkNameInput(e){if(e.target.id!=='purge-name'||operation?.op!=='purge')return;const matches=!e.isComposing&&e.target.value===operation.name;const b=$('cat-list').querySelector('[data-op=confirm-purge]');if(b)b.disabled=!matches;e.target.setAttribute('aria-invalid',String(!!e.target.value&&!matches));$('purge-help').textContent=matches?'名称匹配，可确认彻底删除。':'名称须完全一致，再点确认。';}
$('cat-list').addEventListener('input',checkNameInput);$('cat-list').addEventListener('compositionend',checkNameInput);
$('cat-list').onclick=run(async e=>{const b=e.target.closest('[data-op]');if(!b||managerBusy)return;const id=Number(b.closest('[data-cid]').dataset.cid),c=meta.categories.find(x=>x.id===id),op=b.dataset.op;if(!c)return;const actions='/api/category/'+id+'/';
 if(op==='cancel'){operation=null;managerList();mgrMsg('已取消，数据未改动。');return;}
 if(op==='view'){if(!c.archived)return;$('cat-manager').close();await activate(id);navigate('history');return;}
 if(op==='restore'){await mutateCat(actions,{action:'restore',version:c.version},{id:state.id??id,tab:false,ok:'已恢复“'+c.name+'”。'});return;}
 if(op==='rename'||op==='archive'||op==='purge'){if((op==='purge')!==c.archived)return;operation={id,op,version:c.version,name:c.name,count:c.count};managerList();if(op==='rename'){$('rename-name').focus();$('rename-name').select();}else if(op==='purge'&&c.count)$('purge-name').focus();else $('cat-list').querySelector('[data-op=cancel]')?.focus();mgrMsg('请核对目标后操作。');return;}
 if(operation?.id!==id)return;
 if(op==='confirm-archive'&&operation.op==='archive')await mutateCat(actions,{action:'archive',version:operation.version},{id:state.id===id?null:state.id,tab:false,ok:'已移除，原实购记录仍可查。'});
 if(op==='confirm-purge'&&operation.op==='purge'&&c.archived){const typed=$('purge-name')?.value||'';if(operation.count&&typed!==operation.name)return;await mutateCat(actions,{action:'purge',version:operation.version,count:operation.count,typed_name:typed,confirm:true},{id:state.id===id?null:state.id,tab:true,ok:'已彻底删除“'+c.name+'”及其 '+operation.count+' 笔实购。'});}
});
async function boot(){try{await sync(null,{keep:false});templateOptions();message('');}catch(e){message(e.message+' 请刷新重试。');}}
boot();
})();
