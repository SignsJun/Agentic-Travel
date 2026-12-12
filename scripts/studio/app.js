'use strict';
const $ = id => document.getElementById(id);
const ideas = [
  '下周五，两个人从重庆坐高铁去成都玩三天，逛菜市场，找间老茶馆喝盖碗茶。想看熊猫，也想吃几家街坊常去的小馆子。',
  '下周六从上海出发，两个人坐高铁去苏州玩两天。想逛拙政园、沿平江路散步，找家苏帮菜馆，周日傍晚回上海。',
  '下周五，两个人从昆明去大理玩四天，住在古城附近。想骑车看洱海，去喜洲逛早市，留一个下午在湖边发呆。'
];
const promptBox = $('prompt');
let timer, epoch = 0, parentId = null;
for (let i=1;i<=20;i++) $('people').add(new Option(i+' 人',i));
function fields() {
  $('party').textContent = $('people').value ? $('people').value+' 人' : '同行人数';
  $('when').textContent = $('date').value ? $('date').value.slice(5).replace('-',' 月 ')+' 日' : '出发日期';
}
$('planner').onchange = fields;
$('date').onclick = () => {try { $('date').showPicker(); } catch {}};
document.querySelectorAll('.cards button').forEach((el,i)=>el.onclick=()=>{
  promptBox.value = ideas[i]; promptBox.focus(); promptBox.setSelectionRange(0,0);
});
function notify(message){
  $('feedback').textContent = message; $('feedback').hidden = false;
  clearTimeout(notify.timeout); notify.timeout=setTimeout(()=>$('feedback').hidden=true,5500);
}
async function api(path, options){
  const response = await fetch(path,options);
  const value = await response.json();
  if (!response.ok) throw Error(value.message || '请稍后再试。');
  return value;
}
function title(item) {
  return item.city ? item.city+' · '+item.days+' 日行程' : '旅行计划';
}
function savedTrip(item){
  const link=document.createElement('a');
  link.href='#trip/'+item.id;
  const image=document.createElement('i'), copy=document.createElement('div');
  const name=document.createElement('b'), meta=document.createElement('small'), note=document.createElement('p');
  const timing=document.createElement('span');
  const ready=item.state==='ready';
  if(item.cover){
    image.style.backgroundImage='url('+item.cover.url+')';
    image.style.backgroundPosition=item.cover.position;
    if(item.cover.sheet) image.style.backgroundSize='301% auto';
    if(item.cover.photo){
      image.style.backgroundImage='url('+item.cover.photo+'), url('+item.cover.url+')';
      image.style.backgroundPosition='center, '+item.cover.position;
    }
  }
  name.textContent=ready ? item.city + (item.days===1?'一日游':' '+item.days+' 日游') : item.state==='running'?'规划中':'待补充';
  const tags=[item.departure?.replaceAll('-','.')||'日期待定',item.people && item.people+' 人'];
  if(item.options.parent) tags.push('修订版');
  if(!item.options.live && ready) tags.push('旧版草案');
  meta.textContent=tags.filter(Boolean).join('　·　');
  note.textContent=ready ? item.caption||item.options.prompt : item.options.prompt;
  timing.textContent=item.timing||'';
  copy.append(meta,name,note,timing);
  link.append(image,copy);
  return link;
}
let resizePreview;
$('preview').onload=()=>{
  const frame=$('preview');
  const doc=frame.contentDocument;
  if(!doc?.body)return;
  resizePreview?.disconnect();
  resizePreview=new ResizeObserver(()=>{
    if(!frame.hidden)frame.style.height=Math.ceil(doc.body.getBoundingClientRect().height)+4+'px';
  });
  resizePreview.observe(doc.body);
  if (!frame.hidden) window.scrollTo(0,0);
  doc.querySelectorAll('nav a[href^="#day-"]').forEach(a=>a.onclick=event=>{
    event.preventDefault();
    doc.getElementById(a.hash.slice(1))?.scrollIntoView({block:'start'});
  });
};
function compose(item, retry){
  parentId=retry?item.options.parent:item.id;
  $('parentNote').hidden=!parentId;
  $('parentNote').querySelector('span').textContent='修改原行程，另存为新版本';
  $('date').value=retry?item.options.date||'':'';
  $('people').value=retry?item.options.people||'':'';
  promptBox.value=retry?item.options.prompt+'\n':'';
  promptBox.placeholder=parentId?'想怎么改？比如，把第二天上午留给博物馆，晚饭换成当地小馆。':promptBox.defaultHint;
  fields();
  if(location.hash!=='#edit/'+item.id) history.pushState(null,'','#edit/'+item.id);
  show('compose'); promptBox.focus();
  if(retry) notify(item.message);
}
promptBox.defaultHint=promptBox.placeholder;
$('planner').onsubmit=async event=>{
  event.preventDefault();
  if(!promptBox.value.trim()) return notify('先写下你想去的地方吧。');
  const options={prompt:promptBox.value,people:Number($('people').value)||null,date:$('date').value||null,parent:parentId};
  $('submit').disabled=true;
  try {
    const item=await api('/api/trips',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(options)});
    location.hash='trip/'+item.id;
  } catch(e){notify(e.message)} finally{$('submit').disabled=false}
};
function show(section){
  for(const id of ['compose','shelf','result']) $(id).hidden=section!==id;
  $('navNew').classList.toggle('active',section==='compose');
  $('navLibrary').classList.toggle('active',section!=='compose');
  window.scrollTo(0,0);
}
async function route(){
  const current=++epoch;
  clearTimeout(timer);
  const hash=location.hash;
  const trip=hash.match(/^#trip\/([a-f0-9]{32})$/);
  try{
    if(hash==='#library'){
      if($('shelf').hidden)show('shelf');
      const items=await api('/api/trips');
      if(epoch!==current)return;
      $('list').replaceChildren();
      const pending=items.filter(i=>i.state!=='ready');
      const saved=items.filter(i=>i.state==='ready');
      $('list').append(...saved.map(savedTrip));
      if(pending.length){
        const drafts=document.createElement('details');
        const label=document.createElement('summary');
        label.textContent='规划中与待补充（'+pending.length+'）';
        drafts.open=pending.some(i=>i.state==='running');
        drafts.append(label,...pending.map(savedTrip));
        $('list').prepend(drafts);
      }
      if(!items.length)$('list').textContent='还没有保存的行程。新建一份，写下想去的地方吧。';
      if(items.some(i=>i.state==='running'))timer=setTimeout(route,5000);
    } else if(trip){
      const base='/trips/'+trip[1]+'/';
      const item=await api(base+'status');
      if(epoch!==current)return;
      if($('result').hidden || $('result').dataset.trip!==trip[1])show('result');
      $('result').dataset.trip=trip[1];
      $('heading').textContent=title(item);
      const ready=item.state==='ready', retry=item.state==='error';
      $('heading').hidden=ready;
      $('backToList').hidden=!ready;
      $('progress').hidden=ready;
      $('preview').hidden=!ready;
      $('actions').hidden=!ready&&!retry;
      $('full').hidden=$('download').hidden=!ready;
      $('edit').textContent=retry?'补充或重试':'修改行程';
      $('edit').onclick=()=>compose(item,retry);
      if(ready){
        $('preview').src=$('full').href=base+'view';
        $('download').href=base+'download';
      }else{
        $('status').textContent=item.message;
        $('description').textContent=item.options.prompt;
        if(!retry)timer=setTimeout(route,2200);
      }
    }else{
      show('compose');
      if(hash.startsWith('#edit/') && /^#edit\/[a-f0-9]{32}$/.test(hash)){
        const original=await api('/trips/'+hash.slice(6)+'/status');
        if(epoch===current)compose(original,original.state==='error');
      }else{
        parentId=null; $('parentNote').hidden=true; $('planner').reset(); fields();
        promptBox.placeholder=promptBox.defaultHint;
      }
    }
  } catch(e){
    notify('暂时无法读取行程，请稍后刷新。');
    if(current===epoch)timer=setTimeout(route,5000);
  }
}
window.addEventListener('hashchange',route);
route();
