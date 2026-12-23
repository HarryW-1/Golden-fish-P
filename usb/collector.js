'use strict';
const $=id=>document.getElementById(id);
const state={retry:'等待重试',queued:'排队中',running:'执行中',waiting:'等待下轮',stopping:'正在停止',paused:'已暂停',done:'已完成',failed:'失败'};
let feed=true,plan=null,busy=false,version=0;
const safe=s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
function message(s='',err=false){$('message').textContent=s;$('message').className=err?'error':''}
async function api(args,path='/api/collect'){
  const res=await fetch(path,args?{method:'POST',headers:{'Content-Type':'application/json','X-GF-Action':'collect'},body:JSON.stringify(args)}:{});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'服务暂不可用');
  return data;
}
async function devices(){
  const select=$('device'),old=select.value;
  try{
    const {phones}=await api(null,'/api/phones');
    select.replaceChildren(new Option(phones.length?'请选择手机':'未检测到手机',''));
    phones.forEach((id,i)=>select.add(new Option('手机 '+(i+1)+'  ·  '+id,id)));
    if(phones.includes(old))select.value=old;
    else if(!old&&phones.length===1)select.value=phones[0];
    $('online').textContent=phones.length+' 部手机在线';
  }catch(e){$('online').textContent='设备读取失败';message(e.message,true)}
}
function describe(p){
  if(p.kind==='feed')return '全国新到 · 最新 '+p.count+' 条';
  const units={'车龄':'年','里程':'万公里','价格':'万','排量':'T/L','上牌年份':'年'};
  const [lo,hi]=p.model_year||[];
  const year=!p.model_year?'':lo===hi?lo+'款':!hi?lo+'款及以后':!lo?hi+'款及以前':lo+'–'+hi+'款';
  return [p.city||'当前城市',p.query,year,p.all_ages?'不限车龄':'',...Object.entries(p.ranges).map(([k,v])=>k+' '+v.join('–')+units[k]),...Object.entries(p.options).map(([k,v])=>(k==='车身颜色'?'外观颜色':k)+' '+v)].filter(Boolean).join(' · ');
}
let lookupId=0;
async function lookupLocal(){
  const current=++lookupId;
  const query=new URLSearchParams({reuse:JSON.stringify(plan)});
  $('reuseBox').hidden=false;
  $('reuseLink').hidden=true;
  $('reuseCount').textContent='正在查询本地车源…';
  $('reuseNote').textContent=$('reuseTime').textContent='';
  try{
    const r=await api({action:'reuse',plan});
    if(current!==lookupId)return;
    $('reuseCount').textContent=r.total?'本地可查看 '+r.total+' 条':'暂无可直接复用的车源';
    $('reuseNote').textContent=r.notice;
    const batch=r.batch?r.batch.slice(0,4)+'-'+r.batch.slice(4,6)+'-'+r.batch.slice(6,8)+' · '+r.source:'';
    $('reuseTime').textContent=[batch,r.total?'3 天内核实 '+r.recent+' 条':'',r.old?'超过 7 天 '+r.old+' 条':'',r.review?'待核 '+r.review+' 条':''].filter(Boolean).join(' · ');
    $('reuseLink').href='/?'+query;
    $('reuseLink').hidden=!r.total;
  }catch(e){
    if(current===lookupId)$('reuseCount').textContent='本地查询暂不可用，仍可按原条件采集';
  }
}
let strategyVersion=0;
async function strategy(){
  const v=++strategyVersion;
  const el=$('strategy');
  el.hidden=!plan;
  if(!plan)return;
  el.textContent='正在核对同范围全量记录…';
  try{
    const r=await api({action:'strategy',plan,full_days:+$('fullDays').value});
    if(v!==strategyVersion)return;
    if(r.parts){
      el.innerHTML=r.parts.map((p,i)=>'<b>'+(i?'② 白色':'① 黑色')+' · '+({full:'预计全量',delta:'预计增量 · 最新发布',arrivals:'预计增量 · 新到'})[p.mode]+'</b><p>'+safe(p.reason)+'</p>').join('');
      $('policy').textContent=policy;
      return;
    }
    const last=r.base?' · 上次全量 '+r.base.slice(4,6)+'/'+r.base.slice(6,8)+' '+r.base.slice(9,11)+':'+r.base.slice(11,13):'';
    el.innerHTML='<b>'+({full:'预计全量',delta:'预计增量 · 最新发布',arrivals:'预计增量 · 新到'})[r.mode]+last+'</b><p>'+safe(r.reason)+'。执行时重新判断。</p>';
    $('policy').textContent=r.mode==='full'?policy:r.mode==='arrivals'?'新到增量只核实出现的车源，不累计缺失，不延长全量周期。':'仅核实出现的车源。增量未命中会继续读到底，符合全量核验条件后才计缺失。';
  }catch(e){if(v===strategyVersion)el.textContent='暂时读不到历史记录，执行时会重新核对。'}
}
let policy='';
$('fullDays').onchange=strategy;
function showPlan(){
  strategy();
  lookupLocal();
  $('preview').hidden=false;
  $('preview').textContent=(plan.options['车身颜色']==='黑色或白色'?'同一手机 · 先采黑色，再采白色，其他条件相同。':'请核对 · ')+describe(plan)+(plan.model_year?'。按配置名筛选年款，缺少年款的单独待复核。':'');
}
function reset(){
  strategyVersion++;$('strategy').hidden=true;lookupId++;$('reuseBox').hidden=true;$('reuseLink').hidden=true;
  version++;plan=null;message();$('preview').hidden=true;$('policy').hidden=true;
  $('yearOption').hidden=true;$('includeYear').checked=false;
  $('cost').textContent=$('model').value?'只在预览时向所选模型发送这段指令并产生费用。后续定时执行不再调用模型。':'先核对解析结果，再提交给手机。一次指定一个车系。';
  update();
}
function update(){
  $('submit').textContent=busy?'处理中…':!feed&&!plan?'解析并预览':$('hold').checked?'加入队列，暂不启动':+$('interval').value?'启用定时采集':'加入手机队列';
  $('submit').disabled=busy;
}
function mode(value){
  feed=value;
  $('feedFields').hidden=!feed;$('queryFields').hidden=feed;
  $('feed').setAttribute('aria-pressed',String(feed));$('query').setAttribute('aria-pressed',String(!feed));
  $('interval').value=feed?'60':'0';reset();
}
$('feed').onclick=()=>mode(true);$('query').onclick=()=>mode(false);
$('refresh').onclick=devices;
for(const id of ['body','interior'])$(id).onchange=reset;
$('command').oninput=reset;$('model').onchange=reset;$('interval').onchange=update;
document.querySelectorAll('.examples button').forEach(b=>b.onclick=()=>{$('command').value=b.textContent;reset()});
$('submit').onclick=async()=>{
  if(busy)return;
  const current=version;
  busy=true;update();message();
  try{
    if(!feed&&!plan){
      const response=await api({action:'preview',text:$('command').value,model:$('model').value,body:$('body').value,interior:$('interior').value});
      if(current!==version)return;
      if(response.plan.kind!=='search')throw Error('按车型采集需要一个车系。要采集新到车源，请切换到「全国新到」。');
      plan=response.plan;
      policy=response.policy;showPlan();
      $('policy').textContent=response.policy||'';
      $('policy').hidden=!response.policy;
      if(response.notice)message(response.notice);
      if(plan.model_year && plan.model_year[0] && !plan.model_year[1] && /款\s*(之后|以后|后)/.test($('command').value)){
        const start=plan.model_year[0];
        $('yearOption').hidden=false;
        $('yearText').textContent='也包含 '+(start-1)+' 款';
        $('includeYear').onchange=()=>{plan.model_year[0]=start-Number($('includeYear').checked);showPlan()};
      }
      return;
    }
    const serial=$('device').value;
    if(!serial)throw Error('请选择一部在线设备');
    if(feed&&!$('amount').reportValidity())return;
    if(!$('retrySec').checkValidity()||!$('retries').checkValidity()){
      $('retrySettings').open=true;
      $('retrySec').reportValidity()&&$('retries').reportValidity();return;
    }
    const req={action:'add',serial,full_days:+$('fullDays').value,hold:$('hold').checked,
      retries:+$('retries').value,retry_sec:+$('retrySec').value,plan:feed?{kind:'feed',count:+$('amount').value}:plan,minutes:+$('interval').value};
    const result=await api(req);
    if(current===version){reset();message(result.ids?.length===2?'已加入队列，先采黑色 #'+result.ids[0]+'，再采白色 #'+result.ids[1]+'。':'任务 #'+result.id+' 已提交，执行情况见任务队列。')}
    await jobs();
  }catch(e){message(e.message,true)}finally{busy=false;update()}
};
$('hold').onchange=update;
function retryText(){
  const n=+$('retries').value,sec=+$('retrySec').value;
  $('retryTitle').textContent=n?'失败重试 · 每 '+sec+' 秒，最多 '+n+' 次':'不重试 · 首次失败即告警';
  $('retryTip').textContent='含首次执行，连续失败 '+(n+1)+' 次后停止该任务并告警。';
}
$('retrySec').oninput=$('retries').oninput=retryText;
retryText();
const queued=j=>j.state==='queued';
const active=j=>['queued','waiting','running','retry','stopping'].includes(j.state);
function render(j,position,peers){
  const actual=j.phone_chips?.length?'<p>手机筛选栏 · '+safe(j.phone_chips.join(' · '))+'</p>':'';
  const warning=j.phone_chips?.includes('新到')&&!j.tagged_delta?'<p class="error">此批次额外限制了「新到」，结果不完整，请重新执行。</p>':'';
  const due=j.due&&['waiting','retry'].includes(j.state)?' · '+(j.state==='retry'?'重试 ':'下轮 ')+new Date(j.due*1000).toLocaleString('zh-CN',{hour12:false}):'';
  const act=(k,s,other='')=>'<button data-id="'+j.id+'" data-act="'+k+'" '+other+'>'+s+'</button>';
  const buttons=j.state==='stopping'?'':active(j)?act('stop',j.state==='running'?'停止任务':'暂停'):act('resume',j.state==='paused'?'恢复':'重新执行')+act('dismiss','移除');
  const move=(offset,label,icon)=>peers[position+offset]?act(offset<0?'before':'after',icon,'title="'+label+'" aria-label="'+label+'任务 '+j.id+'" data-target="'+peers[position+offset].id+'"'):'';
  const arrows=queued(j)?move(-1,'上移','↑')+move(1,'下移','↓'):'';
  const badge=queued(j)?'<span class="grip" title="拖动调整顺序">⠿ '+(position+1)+'</span>':'';
  const cycle=j.plan.kind==='feed'?'':j.full_days?' · 每 '+j.full_days+' 天全量':' · 每次全量';
  const retries=j.retries?'每 '+j.retry_sec+' 秒重试，最多 '+j.retries+' 次':'不重试';
  const failed=j.failures?'<p class="error">连续失败 '+j.failures+' 次 '+safe(j.alert)+'</p>':'';
  return '<article class="job '+(queued(j)?'movable':'')+'" data-job="'+j.id+'"><div class="jobtop">'+badge+'<h3>'+safe(describe(j.plan))+'</h3><span class="state '+j.state+'">'+state[j.state]+'</span></div>'+
    '<p>#'+j.id+' · '+(j.interval_min?'每 '+j.interval_min+' 分钟':'单次')+cycle+due+'</p>'+
    (active(j)?'<p>'+retries+'</p>':'')+actual+warning+failed+'<p>'+safe(j.message)+'</p>'+(j.run?'<p>批次 '+safe(j.run)+'</p>':'')+
    '<div class="jobfoot"><b>'+j.count+' 条 · '+j.screens+' 屏</b>'+arrows+buttons+'</div></article>';
}
function lane(serial,list,held){
  const queue=list.filter(queued);
  const current=list.filter(j=>['running','stopping','retry'].includes(j.state));
  const idle=list.filter(j=>j.state==='waiting');
  const past=list.filter(j=>!active(j));
  const part=(title,rows)=>rows.length?'<div class="group">'+title+' · '+rows.length+'</div>'+rows.map(j=>render(j,queue.indexOf(j),queue)).join(''):'';
  const toggle=held||list.some(active)?'<button data-act="'+(held?'release':'hold')+'" data-serial="'+safe(serial)+'">'+(held?'启动队列':'暂停队列')+'</button>':'';
  return '<div class="lane"><div class="lanehead"><b>'+safe(serial)+'</b>'+toggle+'</div>'+
    (held?'<p class="pause">已暂停派发，正在运行的任务会继续完成。</p>':'')+
    part('队首',current)+part('待执行',queue)+part('等待定时',idle)+part('已停止与历史',past)+'</div>';
}
let sequence=0,drag=null,saving=false,previous='';
const tasks=$('tasks');
async function jobs(){
  if(pointer||saving)return;
  const current=++sequence;
  try{
    const {jobs,held,mail}=await api();if(sequence!==current||pointer||saving)return;
    $('running').textContent=jobs.filter(j=>j.state==='running').length;
    $('timers').textContent=jobs.filter(j=>j.interval_min&&active(j)).length;
    $('mail').textContent=mail?'本机提醒和邮件告警已配置。':'仅本机提醒。邮件告警需配置 SMTP，见《GF采集说明》。';
    const issues=jobs.filter(j=>j.state==='failed');
    $('alarm').hidden=!issues.length;
    $('alarm').textContent=issues.length?'有 '+issues.length+' 个任务失败并停止 · '+issues.map(j=>'#'+j.id+' '+j.message).join(' / '):'';
    const lanes=new Map();
    for(const j of jobs){
      if(!lanes.has(j.serial))lanes.set(j.serial,[]);
      lanes.get(j.serial).push(j);
    }
    const html=jobs.length?[...lanes].map(([id,list])=>lane(id,list,held.includes(id))).join(''):'<div class="empty"><b>还没有采集任务</b>选择一部手机，勾选「先排队」可先安排顺序再启动。</div>';
    if(previous!==html){tasks.innerHTML=html;previous=html}
    $('poll').textContent='每 3 秒更新';
  }catch(e){$('poll').textContent='本地服务连接中断'}
}
async function change(body){
  if(saving)return;
  saving=true;sequence++;
  const el=$('queueMessage');
  try{
    await api(body);
    el.textContent=body.action==='move'?'执行顺序已保存':'';
    el.className='';
  }catch(e){el.textContent=e.message;el.className='error'}
  finally{saving=false;await jobs()}
}
tasks.onclick=async e=>{
  const b=e.target.closest('button[data-act]');if(!b)return;
  const {act,id,serial,target}=b.dataset;
  b.disabled=true;
  try{await change(target?{action:'move',id:+id,target:+target,side:act}:{action:act,id:+id,serial})}
  finally{b.disabled=false}
};
function clearMarks(){
  tasks.querySelectorAll('.before,.after').forEach(n=>n.classList.remove('before','after'));
}
let pointer=null,scrollFrame=0;
function cleanup(){
  cancelAnimationFrame(scrollFrame);scrollFrame=0;
  clearMarks();
  if(drag)drag.classList.remove('dragging');
  drag=pointer=null;
}
function destination(x,y){
  const t=document.elementFromPoint(x,y)?.closest('.movable');
  if(!drag||!t||t===drag||drag.closest('.lane')!==t.closest('.lane'))return;
  const r=t.getBoundingClientRect();
  return {t,side:y<r.top+r.height/2?'before':'after'};
}
function highlight(){
  clearMarks();
  const p=destination(pointer.x,pointer.y);
  if(p)p.t.classList.add(p.side);
}
function scrollOnEdge(){
  scrollFrame=0;
  if(!drag)return;
  const delta=pointer.y<45?-12:pointer.y>innerHeight-45?12:0;
  if(delta){
    window.scrollBy(0,delta);
    highlight();
    scrollFrame=requestAnimationFrame(scrollOnEdge);
  }
}
tasks.onpointerdown=e=>{
  if(e.button!==0||!e.isPrimary||saving||e.target.closest('button'))return;
  const row=e.target.closest('.movable');
  if(!row||(e.pointerType==='touch'&&!e.target.closest('.grip')))return;
  pointer={id:e.pointerId,row,x:e.clientX,y:e.clientY};
  tasks.setPointerCapture(e.pointerId);
};
tasks.onpointermove=e=>{
  if(e.pointerId!==pointer?.id)return;
  if(!drag){
    if(Math.abs(e.clientY-pointer.y)<4)return;
    drag=pointer.row;sequence++;drag.classList.add('dragging');
  }
  pointer.x=e.clientX;pointer.y=e.clientY;highlight();
  if(!scrollFrame)scrollOnEdge();
};
tasks.onpointerup=e=>{
  if(e.pointerId!==pointer?.id)return;
  const p=destination(e.clientX,e.clientY),id=drag?.dataset.job;
  cleanup();
  if(p)change({action:'move',id:+id,target:+p.t.dataset.job,side:p.side});
};
tasks.onlostpointercapture=tasks.onpointercancel=cleanup;
document.addEventListener('keydown',e=>{if(e.key==='Escape')cleanup()});
mode(true);devices();jobs();setInterval(jobs,3000);
