// A dedicated, paged view. The home DOM (including unsaved inputs) remains mounted.
export function createOrderPage({api, esc, options, optionsWithFilter, today, presetFrom, meta,
                                categories, onSelect, onDeleted, editingId}) {
 const $ = id => document.getElementById(id);
 const field = key => $('o-'+key);
 const keys = ['channel','promo','product','from','to'];
 const table = $('order-table'), status = $('order-state'), pages = $('order-pages');
 const form = $('order-filters'), dates = $('order-dates');
 let seq=0, page=1, lastPage=1, rows=new Map(), opened=null, changing=false, searchTimer;
 const visible=()=>document.body.dataset.page==='orders';
 const label=unit=>meta.units[unit].label;

 function notice(text,problem=false){
  const n=$('order-notice');n.hidden=!text;n.textContent=text;n.classList.toggle('error',problem);
 }
 function filters(values={}){
  for(const k of keys)field(k).value=values[k]||'';
 }
 function markDates(){
  const end=today();
  for(const b of dates.children){
   const n=Number(b.dataset.months);
   b.setAttribute('aria-pressed',String(field('from').value===presetFrom(end,n)&&field('to').value===(n?end:'')));
  }
 }
 function open(category,unit,initial){
  const cats=categories().map(c=>[c.id,c.name+(c.archived?'（已移除）':'')]);
  options(field('category'),[['','全部品类'],...cats],category||'');
  options(field('unit'),Object.entries(meta.units).map(([k,v])=>[k,v.label]),unit||'sheet');
  field('size').value='20';field('sort').value='-date';
  optionsWithFilter(field('channel'),[],'全部渠道',initial.channel);
  optionsWithFilter(field('promo'),[],'全部活动',initial.promo);
  delete table.dataset.choices;
  filters(initial);
  $('order-advanced').open=matchMedia('(min-width:900px)').matches;
  $('order-title').focus({preventScroll:true});load(1);
 }
 function close(){
  clearTimeout(searchTimer);++seq;opened=null;
 }
 function rowMarkup(r,unit){
  const title=esc(r.product||r.category_name), category=esc(r.category_name);
  const qty=esc(r.entry_quantity+' '+label(r.entry_unit).replace('元/',''));
  const price=r.price===null?'不可比':esc((r.estimated?'约 ':'')+r.price);
  const tag=r.archived?'<span class="archived-mark">已移除</span>':'';
  return [
   `<tbody data-id="${r.id}"><tr class="order-line">`,
   `<td class="ord-day">${esc(r.date)}</td>`,
   `<td class="ord-name"><strong>${title}</strong><small>${r.product?category:''}${tag}</small></td>`,
   `<td class="ord-shop">${esc(r.channel||'未填写')}</td><td class="ord-promo">${esc(r.promo)}</td>`,
   `<td class="ord-qty">${qty}</td><td class="ord-amount">¥${esc(r.amount)}</td>`,
   `<td class="ord-rate${r.price===null?' unavailable':''}">${price}<small>${r.price===null?'':esc(label(unit))}</small></td>`,
   `<td class="ord-action"><button type="button" class="order-toggle" data-action="toggle" aria-expanded="false" aria-controls="order-detail-${r.id}">详情</button></td>`,
   `</tr><tr class="order-detail" id="order-detail-${r.id}" hidden><td colspan="8"></td></tr></tbody>`
  ].join('');
 }
 function details(r){
  const value=r.price===null?'当前单位不可换算':(r.estimated?'约 ':'')+r.price+' '+label(field('unit').value);
  const facts=[
   ['商品名称',r.product||r.category_name],['品类',r.category_name],['购买日期',r.date],['购买渠道',r.channel||'未填写'],
   ['活动名称',r.promo],['包装规格',r.packaging],['原始数量',r.entry_quantity+' '+label(r.entry_unit).replace('元/','')],
   ['实付金额',r.amount+' 元'],['原单单价',r.original_price+' '+label(r.entry_unit)],['比较单价',value]
  ];
  const list=facts.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('');
  const actions=r.archived?'<p class="hint">品类已移除，恢复后才能复购、编辑或删除。</p>':[
   '<div class="purchase-actions"><button class="quiet-btn repeat" data-action="repeat">再买一笔</button>',
   '<button class="quiet-btn" data-action="edit">编辑此笔</button>',
   '<button class="quiet-btn danger-text" data-action="delete">删除此笔</button></div>',
   '<div class="inline-op" hidden><p>确认将这笔实购移入回收站？之后可在首页恢复。</p>',
   '<div class="purchase-actions"><button class="quiet-btn" data-action="cancel">取消</button>',
   '<button class="quiet-btn danger-text" data-action="confirm">确认移入回收站</button></div></div>'
  ].join('');
  return `<dl class="order-facts">${list}</dl>${actions}`;
 }
 function toggle(body,show){
  const detail=body.querySelector('.order-detail'),button=body.querySelector('.order-toggle');
  button.textContent=show?'收起':'详情';button.setAttribute('aria-expanded',String(show));
  detail.hidden=!show;detail.firstChild.innerHTML=show?details(rows.get(Number(body.dataset.id))):'';
  body.classList.toggle('expanded',show);opened=show?body:null;
 }
 function render(data){
  page=data.page;lastPage=data.pages;rows=new Map(data.rows.map(r=>[r.id,r]));
  $('order-total').textContent='共 '+data.total+' 笔';
  $('order-price-head').textContent='单价（'+label(data.unit)+'）';
  const notes=[];
  if(data.rows.some(r=>r.estimated))notes.push('“约”表示重量与容量之间的估算。');
  if(data.sort.endsWith('price'))notes.push('无法换算的订单排在末尾。');
  else if(data.rows.some(r=>r.price===null))notes.push('不可比表示该笔无法换算到所选单位。');
  $('order-hint').textContent=notes.join('');
  const first=(page-1)*data.size+1;
  $('order-position').textContent='第 '+first+'–'+(first+rows.size-1)+' 笔，共 '+data.total+' 笔';
  field('page').max=lastPage;field('page').value=page;$('order-page-count').textContent='/ '+lastPage+' 页';
  $('order-prev').disabled=page<=1;$('order-next').disabled=page>=lastPage;
  table.insertAdjacentHTML('beforeend',data.rows.map(r=>rowMarkup(r,data.unit)).join(''));
  table.hidden=!rows.size;pages.hidden=!rows.size;status.hidden=!!rows.size;
  if(!rows.size)status.textContent='没有符合条件的订单。可以清除筛选或切换品类。';
 }

 async function load(number=1,{scroll=false,note=''}={}){
  if(!visible()||changing)return;
  clearTimeout(searchTimer);markDates();notice(note);
  const token=++seq,params=new URLSearchParams({page:number});
  for(const key of ['category','unit','sort','size',...keys]){
   const value=field(key).value.trim();if(value)params.set(key,value);
  }
  if(!table.dataset.choices||table.dataset.choices!==('c'+field('category').value))params.set('choices','1');
  const summary=[field('category').selectedOptions[0]?.textContent,...keys.map(k=>params.get(k)).filter(Boolean)];
  $('order-scope').textContent=summary.join(' · ');
  const applied=['channel','promo','from','to'].filter(k=>params.has(k)).length;
  $('order-filter-label').textContent='渠道、活动与购买日期'+(applied?'（已选 '+applied+' 项）':'');
  $('order-total').textContent='';$('order-hint').textContent='';$('order-retry').hidden=true;
  table.hidden=pages.hidden=true;opened=null;rows.clear();
  for(const body of Array.from(table.tBodies))body.remove();
  status.hidden=false;status.textContent='正在读取订单…';
  try{
   const data=await api('/api/orders/?'+params);
   if(token!==seq)return;
   if(data.channels){
    optionsWithFilter(field('channel'),data.channels,'全部渠道',params.get('channel'));
    optionsWithFilter(field('promo'),data.promos,'全部活动',params.get('promo'));
    $('order-products').replaceChildren(...data.products.map(v=>new Option(v,v)));
    table.dataset.choices='c'+field('category').value;
   }
   render(data);
   if(scroll)$('order-table').closest('section').scrollIntoView({block:'start'});
  }catch(e){
   if(token!==seq)return;status.hidden=false;status.textContent=e.message;$('order-retry').hidden=false;
  }
 }

 form.onsubmit=e=>{e.preventDefault();load();};
 field('category').onchange=()=>{
  const c=meta.categories.find(c=>c.id===Number(field('category').value));
  if(c)field('unit').value=c.default_unit;
  filters();load();
 };
 for(const k of ['channel','promo','from','to','sort','unit','size'])field(k).onchange=()=>load();
 field('product').oninput=e=>{
  clearTimeout(searchTimer);
  if(!e.isComposing)searchTimer=setTimeout(()=>load(),250);
 };
 $('order-clear').onclick=()=>{
  filters();if(matchMedia('(max-width:899px)').matches)$('order-advanced').open=false;
  load();
 };
 dates.replaceChildren(...Array.from($('quick-dates').children,b=>b.cloneNode(true)));
 dates.onclick=e=>{const b=e.target.closest('button[data-months]');if(!b)return;
  const n=Number(b.dataset.months),end=today();field('from').value=presetFrom(end,n);field('to').value=n?end:'';load();
 };
 $('order-retry').onclick=()=>load();
 $('order-prev').onclick=()=>load(page-1,{scroll:true});$('order-next').onclick=()=>load(page+1,{scroll:true});
 field('page').onchange=e=>{
  const n=Math.max(1,Math.min(lastPage,Math.trunc(Number(e.target.value)||page)));
  e.target.value=n;if(page!==n)load(n,{scroll:true});
 };
 field('page').onkeydown=e=>{if(e.key==='Enter')e.target.blur();};

 async function remove(row){
  changing=true;form.inert=true;table.inert=true;pages.inert=true;
  const toolbar=$('order-page').querySelector('.order-toolbar');toolbar.inert=true;
  notice('正在移入回收站…');
  try{
   await api('/api/buy/'+row.category+'/'+row.id+'/',{action:'delete',version:row.version,confirm:true});
  }catch(e){
   if(visible()){notice(e.message+' 请重新加载订单，核对后再操作。',true);$('order-retry').hidden=false;}
   return;
  }finally{changing=false;form.inert=table.inert=pages.inert=toolbar.inert=false;}
  onDeleted();delete table.dataset.choices;
  if(visible())await load(page,{note:'已移入回收站，可在首页恢复。'});
 }
 table.onclick=e=>{
  const button=e.target.closest('button[data-action]');if(!button||changing)return;
  const body=button.closest('tbody'),row=rows.get(Number(body.dataset.id)),op=button.dataset.action;
  if(!row)return;
  if(op==='toggle'){
   if(opened&&opened!==body)toggle(opened,false);
   toggle(body,opened!==body);return;
  }
  if(body!==opened||row.archived)return;
  if(op==='edit'||op==='repeat'){onSelect(row,op==='repeat');return;}
  if(op==='delete'&&row.id===editingId()){notice('这笔实购正在首页编辑，请先保存或取消编辑。',true);return;}
  const confirmBox=body.querySelector('.inline-op');
  if(op==='confirm'&&!confirmBox.hidden){remove(row);return;}
  confirmBox.hidden=op!=='delete';body.querySelector('.purchase-actions').hidden=!confirmBox.hidden;
  body.querySelector(confirmBox.hidden?'[data-action=delete]':'[data-action=cancel]').focus();
 };
 return {open,close,visible,refresh(){delete table.dataset.choices;return load(page);}};
}
