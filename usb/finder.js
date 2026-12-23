'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const icon = id => '<svg class="pin" aria-hidden="true"><use href="#'+id+'"/></svg>';
const fmt = n => n.toLocaleString('zh-CN',{maximumFractionDigits:4});
const price = n => n==null ? '—' : fmt(n);
const label = r => (r.family || r.title) + (r.badge ? ' '+r.badge+' TFSI' : r.variant && !r.family.includes(r.variant) ? ' '+r.variant : '');
const subtitle = r => [r.model_year ? r.model_year+'款' : '',r.badge && /quattro/i.test(r.variant)?'Quattro':'',r.trim,r.body&&'外观 '+r.body,r.interior&&'内饰 '+r.interior].filter(Boolean).join(' · ');
const day = run => run.slice(0,4)+'-'+run.slice(4,6)+'-'+run.slice(6,8)+' '+run.slice(9,11)+':'+run.slice(11,13);
const savedKey='gf.favorites.1';
const reusePlan=new URLSearchParams(location.search).get('reuse');
let saved = new Set();
try { saved=new Set(JSON.parse(localStorage.getItem(savedKey)||'[]')); } catch {}
let data, visible=[], current=new Map(), favorites=false, page=1, seq=0, applied;
const size=25;
let providers=[], busy=false, lastAI=null;
function mode() {
  const id=$('model').value;
  const provider=providers.find(x=>x.id===id);
  $('ready').textContent=!id?'离线 · 免费':provider?.ready?'密钥已配置':'待配置密钥';
  if(id==='auto' && provider?.ready){
    const available=provider.available||[];
    $('ready').textContent=available.length===2?'双模型已配置':available.includes('terra')?'仅 Terra 可用':'仅 DeepSeek 可用';
  }
  $('submit').textContent=id?'AI 找车':'找车';
  $('notice').hidden=!id;
  $('notice').textContent=id==='auto'?'明确的里程区间和车型优先本地解析。复杂需求由 DeepSeek High 解析，必要时交给 OpenAI Terra 复核。最多 4 次计费请求，请勿输入联系方式。':'明确的里程区间和车型优先本地解析。需要 AI 时仅调用所选模型解析需求或生成推荐理由。最多 2 次计费请求，请勿输入联系方式。';
  $('filters').querySelector('.primary').textContent=id?'应用并 AI 找车':'应用筛选';
  if(data&&!$('results').hidden) receipt();
}
async function statusModels(){
  try {
    const res=await fetch('/api/models');
    if(res.ok) providers=await res.json();
  } catch {}
  mode();
}
$('model').onchange=statusModels;
$('keys').onclick=async()=>{
  await statusModels();
  show('<h2>配置模型密钥</h2><p>双击项目目录的 <b>setup-ai.bat</b>，在对应密码框粘贴完整密钥，确认字符数后点保存。不需要的服务留空。请勿把密钥放进找车输入框。</p>'+
    providers.filter(p=>p.id!=='auto').map(p=>'<p>'+esc(p.name)+' · '+(p.ready?'已配置，调用时验证权限':'未配置')+'</p>').join('')+
    '<p>密钥由 Windows 当前用户加密保存。设置后重新选择模型即可。只有主动提交 AI 找车才会产生 API 请求。快捷示例、查看全部和刷新只查本机。</p>');
};
window.addEventListener('focus',statusModels);
function star(r){
  return '<button class="star icon" data-star="'+esc(r.id)+'" aria-label="收藏 '+esc(r.city+' '+r.title)+'" aria-pressed="'+saved.has(r.id)+'">'+icon('heart')+'</button>';
}
function diff(r) {
  if(r.saving==null) return '同组不足 3 条，暂不比价';
  if(!r.saving) return '与同组中位价持平';
  return '比同组中位价'+(r.saving>0?'低 ':'高 ')+fmt(Math.abs(r.saving))+' 万';
}
function facts(r){
  return '<div class="facts"><span>'+r.year+' 年</span><span>'+fmt(r.km)+' 公里</span><span>'+icon('pin')+esc(r.city)+'</span></div>';
}
function ageNote(r){
  if(!r.age_note)return '';
  return '<span class="age-note'+(r.age_level==='old'?' overdue':'')+'" title="'+esc(r.verified_at||'')+'">'+esc(r.age_note)+'</span>';
}
function card(r,i){
  return '<article class="pick" data-id="'+esc(r.id)+'"><div class="cardtop"><span class="rank">'+['首选','推荐 02','推荐 03'][i]+'</span><button class="name" title="'+esc(r.title)+'">'+esc(label(r))+'</button>'+star(r)+'</div>'+
    '<div class="subtitle">'+esc(subtitle(r))+'</div><div class="money">'+price(r.price)+'<small>万</small></div>'+facts(r)+ageNote(r)+
    '<div class="reason">'+diff(r)+(r.caution?' <span class="warn">低价待核实</span>':'')+'</div>'+
    (r.ai_reason?'<div class="explain"><b>AI 推荐理由</b> · '+esc(r.ai_reason)+'</div>':'')+'</article>';
}
function row(r) {
  const flag=[r.accident?'事故车 · 不推荐':'',r.review || (r.caution?'低价待核实':'')].filter(Boolean).join(' · ');
  return '<tr data-id="'+esc(r.id)+'"><td><button class="name">'+esc(label(r))+'</button><small>'+esc(subtitle(r))+(flag?' <span class="warn">'+esc(flag)+'</span>':'')+ageNote(r)+'</small></td>'+
    '<td><b>'+price(r.price)+'</b></td><td>'+r.year+'</td><td>'+fmt(r.km)+'</td><td>'+esc(r.city)+'</td><td>'+esc(r.time.slice(0,16))+'</td><td>'+star(r)+'</td></tr>';
}
function chips(f){
  const labels=[data.series_name,f.badge && f.badge+' TFSI',f.drive,f.transmission&&'自动挡',f.city,f.body&&'外观 '+f.body,f.interior&&'内饰 '+f.interior,f.electric && 'e-tron',
    f.model_year && f.model_year+'款',f.year && '上牌 '+f.year+'年',f.age && '采集车龄 ≤ '+f.age+' 年',
    ...(f.terms||[]),...(f.exclude_terms||[]).map(t=>'排除 '+t),
    ({km:'低里程优先',price:'低价优先',year:'新年款优先'})[f.priority],
    ({history:'全部历史',pending:'待核 1/2',delisted:'推定下架 2/2'})[applied.get('scope')]];
  for (const [k,t,u] of [['min_price','≥ ',' 万'],['max_price','≤ ',' 万'],['min_km','≥ ',' 公里'],['max_km','≤ ',' 公里'],['min_year','≥ ',' 年'],['max_year','≤ ',' 年']]){
    if(k in f) labels.push(t+fmt(f[k])+u);
  }
  return labels.filter(Boolean).map(s=>'<span>'+esc(s)+'</span>').join('') || '<span>全部车源</span>';
}
function paginate(to){
  const last=Math.max(1,Math.ceil(visible.length/size));
  page=Math.max(1,Math.min(to,last));
  const start=(page-1)*size;
  $('rows').innerHTML=visible.slice(start,start+size).map(row).join('');
  $('range').textContent='第 '+(start+1)+'–'+Math.min(start+size,visible.length)+' 条';
  $('page').textContent=page+' / '+last;
  $('prev').disabled=page===1;
  $('next').disabled=page===last;
}
function reviewInfo(a){
  const label=id=>({terra:'Terra',deepseek:'DeepSeek High',sol:'Sol',luna:'Luna'})[id]||id;
  const route=(a.steps||[]).map(s=>label(s.alias)+(s.stage==='intent'?' 解析':' 理由')+(s.ok?'':'（失败）'));
  return [route.join(' → ')||'本地规则',...(a.reviews||[]),a.calls+' 次请求',a.elapsed+' 秒',
    '输入 '+a.input_tokens+' / 输出 '+a.output_tokens+' tokens',a.reasoning_tokens?'输出含思考 '+a.reasoning_tokens+' tokens':'',a.warning].filter(Boolean).join('  ·  ');
}
function receipt(){
  const a=data.ai;
  $('receipt').hidden=favorites||(!a&&!$('model').value);
  $('receipt').textContent=a?reviewInfo(a):'当前结果来自本地规则。点击 AI 找车可用所选模型重新分析。';
  if(a&&a.alias!==$('model').value)$('receipt').textContent+='  ·  模式已切换，重新找车后生效。';
}
function render(to=1){
  receipt();
  $('reuseBanner').hidden=!data.reuse;
  if(data.reuse){
    const r=data.reuse;
    $('reuseTitle').textContent='本地复用 · '+r.label;
    $('reuseScope').textContent=r.notice;
    $('reuseScope').className=r.covered?'':'partial';
    $('reuseVerified').textContent=[r.batch?'覆盖批次 '+day(r.batch)+' · '+r.source:'',
      r.latest?'最近核实 '+r.latest:'',r.total?'3 天内核实 '+r.recent+' 条':'',r.old?'超过 7 天 '+r.old+' 条':''].filter(Boolean).join(' · ');
  }
  visible=favorites?data.rows.filter(r=>saved.has(r.id)):data.rows;
  current=new Map(visible.map(r=>[r.id,r]));
  $('count').textContent=saved.size;
  $('db').textContent='本地车源库 · '+fmt(data.inventory)+' 条';
  $('db').parentElement.title='查看采集批次和时间';
  $('tags').innerHTML=chips(data.filters);
  const series=data.filters.series;
  $('broaden').hidden=!!reusePlan || !series || data.series_counts[series]===data.total;
  if(series) $('broaden').textContent='查看全部 '+data.series_name+' ('+data.series_counts[series]+') →';
  $('highlights').hidden=favorites || !data.recommendations.length;
  $('picks').innerHTML=favorites?'':data.recommendations.map(id=>current.get(id)).map(card).join('');
  $('total').textContent=fmt(visible.length)+' 条';
  const scope=applied.get('scope');
  const audit=scope==='pending'||scope==='delisted';
  $('pendingStock').setAttribute('aria-pressed',String(scope==='pending'));
  $('goneStock').setAttribute('aria-pressed',String(scope==='delisted'));
  $('listname').textContent=favorites?'我的收藏':({pending:'首次缺失 · 待核',delisted:'推定下架',history:'历史匹配'})[scope]||'全部匹配';
  $('summary').textContent=favorites?'仅显示历史库内可查的收藏':audit?'不参与推荐和比价，可打开车源核查':[
    data.median!=null?'中位价 '+fmt(data.median)+' 万':'',data.review?data.review+' 条待复核':''].filter(Boolean).join(' · ');
  $('empty').hidden=!!visible.length;
  $('empty').textContent=!data.inventory?'暂无已采集到底的数据。请先运行 search-usb.bat。':favorites?'这里还没有可显示的收藏。点击车源右侧的心形图标即可收藏。':'没有匹配的本地车源。可清空条件，或先采集更大范围的列表。';
  if(audit&&!data.inventory)$('empty').textContent=scope==='pending'?'目前没有首次缺失的车源。首次完整核查未找到时，车源会出现在这里。':'目前没有推定下架的车源。连续两次有效核查都未找到才会标记，再次确认出现后自动恢复。';
  if(data.reuse&&!visible.length)$('empty').textContent=data.inventory?'附加条件下没有匹配，清空附加条件可恢复本地结果。':data.reuse.notice;
  if((data.filters.body||data.filters.interior)&&!favorites){
    const hint='指定颜色的字段为未知时不计入匹配。';
    if(visible.length) $('summary').textContent+=' '+hint;
    else $('empty').textContent+=' '+hint;
  }
  $('pages').hidden=$('download').disabled=!visible.length;
  $('results').hidden=false;
  paginate(to);
}
function request(){
  const p=favorites?new URLSearchParams({scope:'history'}):new URLSearchParams(new FormData($('filters')));
  if(!favorites) p.set('q',$('q').value);
  for(const k of [...p.keys()]) if(!p.get(k)) p.delete(k);
  return p;
}
async function run(p=request(), model='', to=1){
  if(busy)return;
  if(reusePlan&&!favorites){p.set('reuse',reusePlan);model=''}
  const ticket=++seq;
  p.set('sort',model?'rank':$('sort').value);
  if(model){
    busy=true;
    $('sort').value='rank';
    for(const e of document.querySelectorAll('#hero button,#hero input,#model,#filters input,#filters select,#filters button,#tools button,nav button,#refresh')) e.disabled=true;
  }
  $('message').textContent=model?'正在解析需求、筛选本地车源并生成推荐理由…':'正在读取本地车源…';
  $('receipt').hidden=true;
  $('results').hidden=true;
  $('tags').textContent='';
  $('broaden').hidden=true;
  try {
    const res=await (model ? fetch('/api/ai-search',{method:'POST',headers:{'Content-Type':'application/json','X-GF-Action':'search'},
      body:JSON.stringify({...Object.fromEntries(p),model})}):fetch('/api/search?'+p));
    const d=await res.json();
    if(ticket!==seq) return;
    if(!res.ok) throw Error(d.error+(d.ai?'　'+reviewInfo(d.ai):''));
    data=d;
    if(!favorites) lastAI=d.ai?{data:d,applied:p}:null;
    applied=p;
    const old=$('city').value;
    $('city').replaceChildren(new Option('不限',''),...d.cities.map(c=>new Option(c,c)));
    $('city').value=old;
    $('message').textContent='';
    render(to);
  } catch(e){
    if(ticket===seq) $('message').textContent=e instanceof TypeError?'本地服务未连接，请双击 find-usb.bat 后刷新。':e.message;
  } finally {
    if(model){
      busy=false;
      for(const e of document.querySelectorAll('#hero button,#hero input,#model,#filters input,#filters select,#filters button,#tools button,nav button,#refresh')) e.disabled=false;
      statusModels();
    }
  }
}
function show(html){
  $('detail').innerHTML=html;
  if(!$('popup').open)$('popup').showModal();
}
let marking=false;
async function markAccident(r){
  if(marking||busy||locating){$('markStatus').textContent='正在处理其他操作，请稍后再试。';return}
  const btn=$('accident'),status=$('markStatus'),original=data,params=new URLSearchParams(applied);
  const marked=!r.accident;
  marking=true;
  btn.disabled=true;
  status.textContent='正在保存…';
  let savedMark=false;
  try{
    const res=await fetch('/api/accident',{method:'POST',headers:{'Content-Type':'application/json','X-GF-Action':'accident'},
      body:JSON.stringify({run:r.run,id:r.id,marked})});
    const result=await res.json();
    if(!res.ok)throw Error(result.error||'标记保存失败');
    savedMark=true;
    lastAI=null;
    if(original===data&&original.ai&&!favorites){
      const changed=await fetch('/api/rerank',{method:'POST',headers:{'Content-Type':'application/json','X-GF-Action':'search'},
        body:JSON.stringify({filters:original.filters,scope:params.get('scope')||'latest'})});
      const ranked=await changed.json();
      if(!changed.ok)throw Error(ranked.error);
      if(original===data&&!favorites){
        ranked.ai={...original.ai,warning:'已沿用原筛选条件在本地重新排名，未再次调用 AI。'};
        lastAI={data:ranked,applied:params};
        data=ranked;
        sortAI(page);
      }
    }else if(original===data){
      await run(params,'',page);
    }
    if($('popup').open&&btn.isConnected){
      const updated=current.get(r.id);
      if(updated&&updated.accident===marked){
        details(updated);
        $('markStatus').textContent=marked?'已标记为事故车，不再推荐或参与比价。':'已撤销事故车标记。';
        $('accident').focus({preventScroll:true});
      }else{
        status.textContent='标记已保存，请刷新查看最新车源。';
      }
    }
  }catch(e){
    if(savedMark){$('highlights').hidden=true;status.textContent='标记已保存，请刷新重新排名。'}
    else status.textContent=e.message||'无法保存，请重试。';
  }finally{marking=false;btn.disabled=false}
}
function details(r){
  const source=data.runs.find(s=>s.run===r.run);
  const items=[['外观颜色',r.body||'未知'],['内饰颜色',r.interior||'未知'],['列表年份',r.year+' 年'],['里程',fmt(r.km)+' 公里'],['城市',r.city],['列表时间',r.time],['同组比较',diff(r)+'（'+r.peers+' 条可比）'],['来源',day(r.run)+' · CSV 第 '+r.row+' 条'],['采集条件',source.filters],['批次目录',r.run]];
  items.unshift(['在售核查',r.availability+'（'+r.misses+'/2）']);
  items.unshift(['最近核实',r.verified_at||'时间待确认']);
  if(r.accident)items.find(([key])=>key==='同组比较')[1]='事故车，不参与比价';
  if(r.first_miss)items.push(['首次未找到',day(r.first_miss)]);
  if(r.second_miss)items.push(['再次未找到',day(r.second_miss)]);
  show('<h2>'+esc(r.title)+'</h2><div class="detail-price"><div class="money">'+price(r.price)+'<small>万</small></div>'+
    '<button id="accident" type="button" class="accident-btn'+(r.accident?' marked':'')+'" title="仅保存在本机，不影响平台车源">'+
    (r.accident?'撤销事故车标记':'标记为事故车')+'</button></div>'+
    '<p id="markStatus" role="status">'+(r.accident?'已标记为事故车，不再推荐或参与比价。':'')+'</p>'+
    ageNote(r)+
    (r.ai_reason?'<p>AI 推荐理由 · '+esc(r.ai_reason)+'</p>':'')+
    (r.review||r.caution?'<p class="warn">'+esc(r.review||r.caution)+'</p>':'')+
      (r.published_at?'<p>详情发布时间 '+esc(r.published_at)+' · 已按更新时间定位</p>':'')+
      '<dl>'+items.map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>'+
    '<section class="phone"><b>'+(r.code?'车源编号 '+esc(r.code):'原始记录没有车源编号')+'</b>'+
    '<p>手机请停在车源应用找车首页或列表。定位会切换至'+esc(r.city)+'，核对车型、年份和里程。若列表时间变晚，将先询问你是否打开。联系车商由你操作。</p>'+
    '<select aria-label="定位手机" id="locDevice"><option value="">单机自动选择 · 多机请指定</option></select><p role="status" id="phoneStatus"></p><div id="phoneActions"></div></section>'+
    (r.accident?'':'<p>按列表标价、里程和年款做乐观比较。车况、手续和在售状态尚未核实。</p>'));
  $('accident').onclick=()=>markAccident(r);
  phonePanel(r);
}
let locating=false;
function phonePanel(r){
  const actions=$('phoneActions'),status=$('phoneStatus');
  const device=$('locDevice');
  fetch('/api/phones').then(res=>res.json()).then(({phones})=>{
    for(const id of phones||[])device.add(new Option(id,id));
    if(phones?.length===1)device.value=phones[0];
  }).catch(()=>{});
  function button(label,code,confirm){
    const b=document.createElement('button');
    b.className='primary';
    b.textContent=label;
    b.onclick=async()=>{
      if(marking){status.textContent='正在保存标记，请稍后再试。';return}
      if(locating){status.textContent='手机正在定位另一条车源，请稍后再试。';return}
      locating=true;
      actions.querySelectorAll('button').forEach(el=>el.disabled=true);
      status.textContent='正在手机上核对城市、车型、里程和列表时间，请保持亮屏，暂时不要操作手机…';
      try{
        const res=await fetch('/api/locate',{method:'POST',headers:{'Content-Type':'application/json','X-GF-Action':'locate'},
          body:JSON.stringify({run:r.run,id:r.id,code,confirm,serial:device.value||undefined})});
        const result=await res.json();
        if(!res.ok)throw new Error(result.error||'定位失败，请核对手机画面');
        status.textContent=result.message+(result.code?' 编号 '+result.code+' · '+result.time+'。'+result.summary:'');
        if(result.status==='absent'){
          lastAI=null;
          draw();
          await run(request());
        }else if(result.status==='confirm'){
          actions.replaceChildren();
          for(const c of result.options){
            const p=document.createElement('p');
            p.textContent='原列表时间 '+c.old_time+' → '+c.time+'。'+c.summary;
            actions.append(p);
            button('确认打开这条详情',code,c.confirm);
          }
          const cancel=document.createElement('button');
          cancel.textContent='暂不打开';
          cancel.className='primary';
          cancel.onclick=()=>{draw();status.textContent='已取消，手机停在列表。'};
          actions.append(cancel);
        }else if(result.status!=='matched'){
          const choices=result.choices||[result];
          r.candidates=[...new Set([...choices.map(c=>c.code),...(r.candidates||[])])];
          draw(choices);
        }else draw();
        if(result.code && r.misses){lastAI=null;await run(request())}
      }catch(e){if(confirm)draw();status.textContent=e.message}
      finally{locating=false;actions.querySelectorAll('button').forEach(el=>el.disabled=false)}
    };
    actions.append(b);
  }
  function draw(choices=[]){
    actions.replaceChildren();
    button(r.code?'在手机上定位原车源':'在手机上查找候选');
    if(!r.code)for(const code of r.candidates||[]){
      const c=choices.find(v=>v.code===code);
      button('打开候选 '+code+(c?' · '+c.time+' · '+c.summary:''),code);
    }
  }
  draw();
}
$('why').onclick=()=>show('<h2>如何选出推荐车源</h2><p>在本次匹配结果中，按车系和动力标号分组。没有标号时按车型分组。不同年款和选装可能在同一组。</p><p>默认标价越低占 60%，里程越少占 25%，年款越新占 15%。各项按组内排名计算，同值取平均名次，再从各组综合排序取前三条。若 AI 提取了低价、低里程或新年款偏好，Python 先按偏好排序，综合排名用于打破平局。</p><p>待复核记录保留在清单中，不参与推荐或同组比价。同组少于 3 条不显示价差。低于同组中位价超过 20% 时提醒核实。标记为事故车的车源只在清单中显示，不参与推荐、同组比价和中位价计算，可在详情中撤销。</p><p>乐观估计假设车况相同，仅供确定看车顺序，不判断实际价值或成交价。AI 文字仅作参考，请核对列表数据。</p>');
$('sources').onclick=()=>{if(data) show('<h2>本地采集批次</h2><p>默认每组条件取最新完整批次，加上最近 24 小时的全国新到增量，跨批次按采集指纹去重。记录可能已下架或重复发布。</p>'+data.runs.map(s=>'<p><b>'+esc(day(s.run))+'</b> '+(s.incremental?'新到增量 ':'')+(s.warning?'需核对批次':'')+'<br>'+esc(s.filters)+'</p>').join(''))};
$('close').onclick=()=>$('popup').close();
$('popup').onclick=e=>{if(e.target===$('popup')) $('popup').close()};
$('results').onclick=e=>{
  const el=e.target.closest('[data-id]');
  if(!el)return;
  const id=el.dataset.id;
  if(!e.target.closest('[data-star]'))return details(current.get(id));
  const next=new Set(saved);
  if(next.has(id))next.delete(id);else next.add(id);
  try {localStorage.setItem(savedKey,JSON.stringify([...next]));saved=next;render(page);}
  catch {show('<h2>无法保存收藏</h2><p>请允许浏览器使用本地存储。</p>')}
};
function view(mode) {
  if(busy)return;
  favorites=mode;
  $('hero').hidden=$('tools').hidden=mode;
  $('home').classList.toggle('on',!mode);
  $('saved').classList.toggle('on',mode);
  collapse();
  if(!mode&&lastAI&&data){
    const history=new Map(data.rows.map(r=>[r.id,r]));
    if(lastAI.data.rows.every(r=>history.get(r.id)?.misses===r.misses&&history.get(r.id)?.stale===r.stale&&history.get(r.id)?.accident===r.accident)){
      ++seq;
      data=lastAI.data; applied=lastAI.applied;
      $('message').textContent='';
      sortAI();
      return;
    }
  }
  run();
}
function collapse(){
  $('filters').hidden=true;
  $('adjust').setAttribute('aria-expanded','false');
}
function example(q,keepScope=false){
  const scope=$('filters').elements.scope;
  const before=scope.value;
  $('filters').reset();
  if(keepScope)scope.value=before;
  $('q').value=q;
  $('sort').value='rank';
  collapse();
  run();
}
$('home').onclick=()=>view(false);
$('saved').onclick=()=>view(true);
for(const [id,scope] of [['pendingStock','pending'],['goneStock','delisted']]){
  $(id).onclick=()=>{
    $('filters').elements.scope.value=applied?.get('scope')===scope?'latest':scope;
    example('',true);
  };
}
function sortAI(to=1){
  const key=$('sort').value;
  const rows=[...lastAI.data.rows];
  if(key!=='rank'){
    const sign=['year','time'].includes(key)?-1:1;
    rows.sort((a,b)=>sign*(a[key]===b[key]?0:a[key]<b[key]?-1:1));
  }
  data={...lastAI.data,rows};
  render(to);
}
$('ask').onsubmit=e=>{e.preventDefault();if($('filters').reportValidity())run(request(),$('model').value)};
$('filters').onsubmit=e=>{e.preventDefault();collapse();run(request(),$('model').value)};
$('sort').onchange=()=>data.ai?sortAI():run(new URLSearchParams(applied));
$('refresh').onclick=()=>{statusModels();run()};
$('adjust').onclick=()=>{
  $('filters').hidden=!$('filters').hidden;
  $('adjust').setAttribute('aria-expanded',String(!$('filters').hidden));
};
$('reset').onclick=()=>example('');
$('broaden').onclick=()=>example(data.series_name,true);
document.querySelectorAll('.examples button').forEach(b=>b.onclick=()=>example(b.textContent));
for(const [id,step] of [['prev',-1],['next',1]]) $(id).onclick=()=>{
  paginate(page+step);
  document.querySelector('.listhead').scrollIntoView();
};
$('download').onclick=()=>{
  const fields=['run','row','title','price','year','km','city','time','family','model_year','variant','trim','engine','tags','review','caution','median','saving'];
  const cell=v=>{
    let s=String(v??'');
    if(typeof v==='string' && /^[\s]*[=+\-@]/.test(s)) s="'"+s;
    return '"'+s.replaceAll('"','""')+'"';
  };
  fields.push('ai_reason','code','candidates','availability','misses','first_miss','second_miss','verified_at','age_note','accident','body','interior');
  const csv=['批次,原序号,车辆配置名,价格(万元),年份,里程(公里),城市,列表时间,车系,年款,车型,配置版本,动力,标签,复核提示,价差提示,同组中位价(万元),低于同组中位价(万元),AI推荐理由,车源编号,手机候选编号,在售核查,连续缺失次数,首次缺失批次时间,再次缺失批次时间,最近核实,时效提醒,事故车标记,外观颜色,内饰颜色',...visible.map(r=>fields.map(k=>cell(k==='accident'?(r.accident?'已标记':''):r[k])).join(','))];
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob(['\ufeff'+csv.join('\r\n')],{type:'text/csv;charset=utf-8'}));
  a.download='GF_'+(favorites?'收藏':'匹配')+'_'+visible.length+'条.csv';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),2000);
};
if(reusePlan){
  document.body.classList.add('reuse');
  $('reuseBanner').hidden=false;
  $('model').value='';
  $('q').value='';
  $('q').placeholder='例如 55 TFSI、四驱、30 万以内';
  $('hero').querySelector('h1').textContent='在本地结果中继续筛选';
  $('filters').elements.scope.parentElement.hidden=true;
  $('pendingStock').hidden=$('goneStock').hidden=true;
  $('reset').textContent='清空附加条件';
}
// Opening a shared search only runs local filters, even with an AI mode selected.
const initialQuery=new URLSearchParams(location.hash.slice(1)).get('q');
if(!reusePlan && initialQuery) $('q').value=initialQuery;
mode();
if(!reusePlan)statusModels();
run();
