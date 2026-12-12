// Embedded with the report: no map SDK, tile service, API key, or runtime fetch.
const dayColors = ['#2c705d', '#497ba2', '#b58235', '#856496', '#b46358'];
const activityNames = {attraction:'景点', breakfast:'早餐', lunch:'午餐', dinner:'晚餐',
  accommodation:'住宿', station:'城际车站', day_origin:'从前一晚酒店出发'};
const modeNames = {walk:'步行', taxi:'出租车', metro:'地铁'};
let journey = null, routeDay = 0, focusedOrder = null, mapView = null;
const projectCoordinate = ([lon, lat]) => [lon * Math.PI / 180,
  -Math.log(Math.tan(Math.PI / 4 + Math.max(-85, Math.min(85, lat)) * Math.PI / 360))];
const projectedFeatures = (D.basemap?.features || []).map(f => {
  const g = f.geometry;
  const paths = g.type === 'Point' ? [[projectCoordinate(g.coordinates)]] :
    g.type === 'Polygon' ? g.coordinates.map(r => r.map(projectCoordinate)) :
    [g.coordinates.map(projectCoordinate)];
  const coords = paths.flat();
  return {properties:f.properties, type:g.type, paths,
    bounds:[Math.min(...coords.map(p=>p[0])), Math.min(...coords.map(p=>p[1])),
      Math.max(...coords.map(p=>p[0])), Math.max(...coords.map(p=>p[1]))]};
});
const colorForDay = day => dayColors[(day - 1) % dayColors.length];
const currentDays = () => (journey?.days || []).filter(d => !routeDay || d.day === routeDay);

function renderJourney(run) {
  journey = run.geography || {city:run.task.target_city, days:[]};
  routeDay = journey.days.find(d=>d.stops.filter(s=>s.kind==='attraction').length>=2)?.day || journey.days[0]?.day || 0;
  E('route-heading').textContent = `${journey.city} · ${run.task.days} 天路线`;
  E('route-days').innerHTML = `<button type="button" data-route-day="0">全部</button>` + journey.days.map(d =>
    `<button type="button" data-route-day="${d.day}" style="--day-color:${colorForDay(d.day)}"><i></i>D${d.day}</button>`).join('');
  E('route-overview').innerHTML = journey.days.map(d => {
    const names = d.stops.filter(s=>s.kind==='attraction').map(s=>s.name);
    const synopsis = names.length ? names.join(' → ') : d.intercity.length ? '城际抵达 / 安顿入住' : '餐饮与住宿';
    return `<button type="button" class="route-card" data-route-day="${d.day}" style="--day-color:${colorForDay(d.day)}"><strong><i></i>第 ${d.day} 天</strong><p>${esc(synopsis)}</p><p>${names.length} 个景点 · 沙盒市内交通 ${fmt(d.local_distance_km)} km</p></button>`;
  }).join('');
  const baseNote = D.basemap ? `离线底图：OpenStreetMap 道路、河流和公园，采集于 ${D.basemap.metadata?.retrieved_at?.slice(0,10)||'未记录'}。` :
    '底图未准备，仅显示坐标落点；运行 prepare_report_map.py 后重新生成报告可补齐。';
  E('map-method').textContent = `${baseNote} 地点使用 WorldEnv 原始坐标，上游未声明坐标系，可能存在偏移。连线展示活动顺序，不是道路导航或真实行走轨迹。`;
  selectRouteDay(routeDay);
}

function selectRouteDay(day) {
  routeDay = day; focusedOrder = null; mapView = null;
  document.querySelectorAll('[data-route-day]').forEach(b => b.setAttribute('aria-pressed', String(Number(b.dataset.routeDay)===day)));
  const active = currentDays();
  E('route-summary').innerHTML = day ?
    `<div class="route-summary-heading">第 ${day} 天 · 按活动顺序</div><div class="route-summary-meta">${active[0]?.stops.length||0} 站 · ${active[0]?.stops.filter(s=>s.kind==='attraction').length||0} 个景点<br>沙盒市内交通合计 ${fmt(active[0]?.local_distance_km)} km</div>` :
    `<div class="route-summary-heading">${journey.city} · 全程足迹</div><div class="route-summary-meta">不同颜色对应不同天数。<br>选择 D1–D${journey.days.length} 查看站点编号、时间和活动详情。</div>`;
  E('intercity-ribbon').innerHTML = active.flatMap(d=>d.intercity.map(t=>
    `<div class="intercity-item">${!day?`D${d.day} · `:''}${t.type==='train'?'铁路':'航班'} ${esc(t.TrainID||t.FlightID||'')}<br><strong>${esc(t.start)} → ${esc(t.end)}</strong><br>${esc(t.start_time)} → ${esc(t.end_time)}${t.end_time<t.start_time?' · 到达钟点跨午夜':''}</div>`)).join('');
  E('route-stops').innerHTML = day ? (active[0]?.stops||[]).map(s=>
    `<li><button type="button" class="route-stop ${s.kind==='attraction'?'sight':''}" data-stop="${s.order}" aria-pressed="false" style="--day-color:${colorForDay(day)}"><span class="stop-number">${s.order}</span><span><span class="stop-name">${esc(s.name)}</span><span class="stop-meta">${esc(s.start_time||'出发点')}${s.end_time?'–'+esc(s.end_time):''} · ${esc(activityNames[s.kind]||s.kind)}${s.coordinate?'':' · 无坐标'}</span></span></button></li>`).join('') :
    active.map(d=>`<li><button type="button" class="route-stop" data-route-day="${d.day}" style="--day-color:${colorForDay(d.day)}"><span class="stop-number">D${d.day}</span><span><span class="stop-name">${esc(d.stops.filter(s=>s.kind==='attraction').map(s=>s.name).join(' → ')||'城际交通与入住')}</span><span class="stop-meta">${d.stops.length} 站 · ${fmt(d.local_distance_km)} km 沙盒市内交通</span></span></button></li>`).join('');
  E('route-stop-detail').textContent = '';
  const unmapped = active.flatMap(d=>d.unmapped);
  if (unmapped.length) E('route-stop-detail').textContent = `未定位：${unmapped.join('、')}。保留活动顺序，缺坐标处断开连线。`;
  drawRouteMap();
}

function focusStop(order) {
  const day = currentDays()[0], stop = day?.stops.find(s=>s.order===order);
  if (!routeDay || !stop) return;
  focusedOrder = order;
  E('route-stops').querySelectorAll('[data-stop]').forEach(b=>b.setAttribute('aria-pressed',String(Number(b.dataset.stop)===order)));
  const leg = day.legs.find(l=>l.to===order);
  const transport = stop.transport || [];
  const modes = [...new Set(transport.map(t=>modeNames[t.mode]||t.mode))];
  E('route-stop-detail').innerHTML = `<strong>${order}. ${esc(stop.name)}</strong><br>${esc(activityNames[stop.kind]||stop.kind)} · ${esc(stop.start_time||'延续前一晚住宿')}${stop.end_time?'–'+esc(stop.end_time):''}` +
    (modes.length?`<br>前往方式：${modes.map(esc).join(' + ')}${leg?.distance_km!=null?' · '+fmt(leg.distance_km)+' km':''}`:'') +
    (stop.kind==='attraction'?`<br>沙盒门票合计 ¥${fmt(stop.cost,2)}`:'') +
    (!stop.coordinate?'<br>此地点缺少坐标，未在地图上补画。':'<br><button type="button" class="neighborhood-button" data-neighborhood>查看地点周边 ↗</button>');
  if(stop.coordinate&&mapView) {
    const p=projectCoordinate(stop.coordinate),H=E('map-stage').clientHeight,W=E('map-stage').clientWidth;
    const scale=(H-35)/mapView.span;
    if(Math.abs(p[0]-mapView.cx)*scale>W*.42||Math.abs(p[1]-mapView.cy)*scale>H*.42){mapView.cx=p[0];mapView.cy=p[1];}
  }
  drawRouteMap();
}

function drawRouteMap() {
  if (!journey) return;
  const svg = E('route-map'), stage = E('map-stage');
  const W = stage.clientWidth, H = stage.clientHeight;
  if (!W || !H) return;
  const active = currentDays(), points = active.flatMap(d=>d.stops.filter(s=>s.coordinate).map(s=>projectCoordinate(s.coordinate)));
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  svg.setAttribute('aria-label', `${journey.city}${routeDay?'第'+routeDay+'天':'全程'}路线，箭头表示活动顺序，地点详情见下方行程列表`);
  if (!points.length) {svg.innerHTML=`<text x="20" y="50" fill="#66796f" font-size="13">没有可定位的行程地点</text>`;return;}
  if (!mapView) {
    const xs=points.map(p=>p[0]), ys=points.map(p=>p[1]);
    const minX=Math.min(...xs), maxX=Math.max(...xs), minY=Math.min(...ys), maxY=Math.max(...ys);
    const span=Math.max(maxY-minY,(maxX-minX)*H/W,.00018)*1.38;
    mapView={cx:(minX+maxX)/2,cy:(minY+maxY)/2,span,baseSpan:span};
  }
  const scale=(H-35)/mapView.span, px=p=>[(p[0]-mapView.cx)*scale+W/2,(p[1]-mapView.cy)*scale+H/2];
  const left=mapView.cx-W/2/scale,right=mapView.cx+W/2/scale,top=mapView.cy-H/2/scale,bottom=mapView.cy+H/2/scale;
  let markup=`<title>${esc(journey.city)}${routeDay?'第'+routeDay+'天':'全程'}行程地图</title><defs><clipPath id="map-clip"><rect width="${W}" height="${H}"/></clipPath>`;
  for(const d of active) markup+=`<marker id="arrow-day-${d.day}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="${colorForDay(d.day)}"/></marker>`;
  markup+='</defs><g clip-path="url(#map-clip)">';
  const visible=projectedFeatures.filter(f=>f.bounds[2]>=left&&f.bounds[0]<=right&&f.bounds[3]>=top&&f.bounds[1]<=bottom);
  const geometryPath=f=>f.paths.map(r=>r.map((p,i)=>{const q=px(p);return `${i?'L':'M'}${q[0].toFixed(1)},${q[1].toFixed(1)}`}).join('')+(f.type==='Polygon'?'Z':'')).join('');
  for(const [kind,fill,stroke,width] of [['park','#dfe9d7','#d6e2ce',.5],['water','#c2dbe0','#b4d0d6',2]]) {
    const features=visible.filter(f=>f.properties.kind===kind);
    for(const polygon of [true,false]) markup+=`<path d="${features.filter(f=>(f.type==='Polygon')===polygon).map(geometryPath).join('')}" fill="${polygon?fill:'none'}" stroke="${stroke}" stroke-width="${width}" stroke-linejoin="round"/>`;
  }
  for(const [classes,width] of [[['tertiary'],1.2],[['secondary'],1.9],[['primary','trunk','motorway'],2.7]]) {
    const path=visible.filter(f=>f.properties.kind==='road'&&classes.includes(f.properties.class)).map(geometryPath).join('');
    markup+=`<path d="${path}" fill="none" stroke="#d9dccf" stroke-width="${width+1.1}" stroke-linejoin="round"/><path d="${path}" fill="none" stroke="#fffef7" stroke-width="${width}" stroke-linejoin="round"/>`;
  }
  const occupied=[];
  function labelFits(x,y,w,h) {
    if(x<8||y<10||x+w>W-8||y+h>H-23||occupied.some(b=>x<b.x+b.w+5&&x+w+5>b.x&&y<b.y+b.h+4&&y+h+4>b.y))return false;
    occupied.push({x,y,w,h});return true;
  }
  const districtPositions=[];
  for(const f of visible.filter(f=>f.properties.kind==='district')) {
    const p=px(f.paths[0][0]),name=f.properties.name,w=name.length*13;
    if(districtPositions.length>=6||districtPositions.some(q=>Math.hypot(p[0]-q[0],p[1]-q[1])<110))continue;
    if(labelFits(p[0]-w/2,p[1]-14,w,16)){districtPositions.push(p);markup+=`<text class="map-district" x="${p[0]}" y="${p[1]}" text-anchor="middle">${esc(name)}</text>`;}
  }
  // A handful of real road labels gives local context without obscuring stops.
  const roadNames=new Set();
  for(const f of visible.filter(f=>f.properties.kind==='road'&&f.properties.name&&f.properties.class!=='tertiary')) {
    const name=f.properties.name;if(roadNames.has(name)||roadNames.size>=8)continue;
    const path=f.paths[0],p=px(path[Math.floor(path.length/2)]),w=name.length*10;
    if(labelFits(p[0]-w/2,p[1]-10,w,12)) {roadNames.add(name);markup+=`<text class="map-road-label" x="${p[0]}" y="${p[1]}" text-anchor="middle">${esc(name)}</text>`;}
  }
  const markerGroups=[];
  for(const day of active) {
    const color=colorForDay(day.day),stops=day.stops;
    for(const leg of day.legs) {
      if(!leg.drawable)continue;
      const a=px(projectCoordinate(stops.find(s=>s.order===leg.from).coordinate));
      const b=px(projectCoordinate(stops.find(s=>s.order===leg.to).coordinate));
      const dx=b[0]-a[0],dy=b[1]-a[1],length=Math.hypot(dx,dy);if(length<28)continue;
      const radius=routeDay?17:7, ux=dx/length,uy=dy/length;
      const start=[a[0]+ux*radius,a[1]+uy*radius],end=[b[0]-ux*(radius+3),b[1]-uy*(radius+3)];
      const bend=Math.min(length*.06,9)+(routeDay?0:day.day*2),mid=[(a[0]+b[0])/2-uy*bend,(a[1]+b[1])/2+ux*bend];
      const path=`M${start} Q${mid} ${end}`;
      markup+=`<path class="route-leg" data-day="${day.day}" data-from="${leg.from}" data-to="${leg.to}" d="${path}" fill="none" stroke="#fffffff0" stroke-width="5.5"/><path d="${path}" fill="none" stroke="${color}" stroke-width="${routeDay?2.3:1.7}" opacity="${routeDay ? 0.9 : 0.7}" marker-end="url(#arrow-day-${day.day})"/>`;
    }
    const groups=[];
    for(const stop of stops.filter(s=>s.coordinate)) {
      const p=px(projectCoordinate(stop.coordinate));
      if(p[0]<-20||p[0]>W+20||p[1]<-20||p[1]>H+20)continue;
      const existing=groups.find(g=>Math.hypot(g.p[0]-p[0],g.p[1]-p[1])<(routeDay?25:9));
      if(existing)existing.stops.push(stop);else groups.push({p,stops:[stop],day:day.day});
    }
    markerGroups.push(...groups);
  }
  // Markers are drawn above all days' lines. Close visits share one marker,
  // while the numbered list always retains every original activity.
  occupied.length=0;
  for(const group of markerGroups) {
    const {p,stops,day}=group,color=colorForDay(day),sight=stops.some(s=>s.kind==='attraction');
    const focused=stops.some(s=>s.order===focusedOrder),radius=routeDay?(stops.length>1?16:13):5;
    const orders=stops.map(s=>s.order),consecutive=orders.every((n,i)=>i===0||n===orders[i-1]+1);
    const label=orders.length>2&&consecutive?`${orders[0]}–${orders.at(-1)}`:orders.join('·');
    const href=routeDay?'#route-stop-detail':'#route-explorer';
    markup+=`<a class="map-marker" href="${href}" data-map-day="${day}" data-map-order="${stops[0].order}" aria-label="第${day}天 ${esc(stops.map(s=>s.order+'. '+s.name).join('，'))}"><title>${esc(stops.map(s=>s.order+'. '+s.name).join('\n'))}</title>`;
    if(focused)markup+=`<circle cx="${p[0]}" cy="${p[1]}" r="${radius+6}" fill="none" stroke="${color}" stroke-width="2" opacity=".4"/>`;
    markup+=`<circle cx="${p[0]}" cy="${p[1]}" r="${radius+3}" fill="#fffffff0"/><circle cx="${p[0]}" cy="${p[1]}" r="${radius}" fill="${sight?color:'#fffef9'}" stroke="${color}" stroke-width="1.8"/>`;
    if(routeDay)markup+=`<text x="${p[0]}" y="${p[1]+3.8}" text-anchor="middle" font-size="${label.length>4?9:11}" fill="${sight?'#fff':color}" font-weight="500">${label}</text>`;
    markup+='</a>';
    occupied.push({x:p[0]-radius,y:p[1]-radius,w:radius*2,h:radius*2});
  }
  if(routeDay)for(const group of markerGroups) {
    const stop=group.stops.find(s=>s.kind==='attraction')||group.stops.find(s=>s.order===focusedOrder);
    if(!stop)continue;
    const text=stop.name.length>13?stop.name.slice(0,12)+'…':stop.name,w=text.length*11;
    for(const [x,y] of [[group.p[0]+22,group.p[1]-6],[group.p[0]-w-22,group.p[1]-6],[group.p[0]-w/2,group.p[1]+25]]) {
      if(labelFits(x,y-10,w,14)){markup+=`<text class="map-label" x="${x}" y="${y}">${esc(text)}</text>`;break;}
    }
  }
  markup+='</g>';
  const centerLatitude=(2*Math.atan(Math.exp(-mapView.cy))-Math.PI/2)*180/Math.PI;
  const metersPerPixel=6371008.8*Math.cos(centerLatitude*Math.PI/180)/scale;
  const target=75*metersPerPixel;
  const unit=10**Math.floor(Math.log10(target)),meters=[1,2,5,10].map(v=>v*unit).filter(v=>v<=target).pop()||unit;
  const bar=meters/metersPerPixel;
  markup+=`<path d="M18 ${H-35} v5 h${bar} v-5" fill="none" stroke="#66796f" stroke-width="1.5"/><text x="18" y="${H-40}" font-size="10" fill="#66796f">${meters>=1000?meters/1000+' km':meters+' m'}</text>`;
  svg.innerHTML=markup;
  E('map-scale').textContent=routeDay?`D${routeDay} · ${active[0]?.stops.filter(s=>s.coordinate).length||0} 个活动已定位`:`${journey.days.length} 天 · 颜色区分每日路线`;
}

E('route-explorer').addEventListener('click',event=>{
  const dayButton=event.target.closest('[data-route-day]');
  if(dayButton){selectRouteDay(Number(dayButton.dataset.routeDay));return;}
  const stopButton=event.target.closest('[data-stop]');
  if(stopButton){focusStop(Number(stopButton.dataset.stop));return;}
  if(event.target.closest('[data-neighborhood]')) {
    const stop=currentDays()[0]?.stops.find(s=>s.order===focusedOrder);
    if(stop?.coordinate&&mapView){const p=projectCoordinate(stop.coordinate);mapView.cx=p[0];mapView.cy=p[1];mapView.span=Math.min(mapView.span,mapView.baseSpan/4);drawRouteMap();}
    return;
  }
  const marker=event.target.closest('[data-map-order]');
  if(marker){event.preventDefault();if(!routeDay)selectRouteDay(Number(marker.dataset.mapDay));focusStop(Number(marker.dataset.mapOrder));}
});
E('map-zoom-in').addEventListener('click',()=>{if(mapView){mapView.span=Math.max(mapView.baseSpan/8,mapView.span/1.7);drawRouteMap();}});
E('map-zoom-out').addEventListener('click',()=>{if(mapView){mapView.span=Math.min(mapView.baseSpan*4,mapView.span*1.7);drawRouteMap();}});
E('map-fit').addEventListener('click',()=>{mapView=null;drawRouteMap();});
// Dragging the map is optional; vertical touch gestures still scroll the page.
let drag=null;
E('route-map').addEventListener('pointerdown',event=>{
  if(event.pointerType!=='mouse'||event.target.closest('.map-marker')||!mapView)return;
  drag={x:event.clientX,y:event.clientY,cx:mapView.cx,cy:mapView.cy};
  E('route-map').setPointerCapture(event.pointerId);
});
E('route-map').addEventListener('pointermove',event=>{
  if(!drag)return;
  const scale=(E('map-stage').clientHeight-35)/mapView.span;
  mapView.cx=drag.cx-(event.clientX-drag.x)/scale;mapView.cy=drag.cy-(event.clientY-drag.y)/scale;drawRouteMap();
});
E('route-map').addEventListener('pointerup',()=>{drag=null;});
E('route-map').addEventListener('pointercancel',()=>{drag=null;});
new ResizeObserver(()=>{if(journey)drawRouteMap();}).observe(E('map-stage'));
