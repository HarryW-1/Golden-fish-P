'use strict';
const $=id=>document.getElementById(id);
const state={queued:'排队中',running:'执行中',waiting:'等待下轮',stopping:'正在停止',paused:'已暂停',done:'已完成',failed:'失败'};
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
  return [p.city||'当前城市',p.query,year,p.all_ages?'不限车龄':'',...Object.entries(p.ranges).map(([k,v])=>k+' '+v.join('–')+units[k]),...Object.values(p.options)].filter(Boolean).join(' · ');
}
function showPlan(){
  $('preview').hidden=false;
  $('preview').textContent='请核对 · '+describe(plan)+(plan.model_year?'。采集到列表底部后按配置名筛选年款，缺少年款的单独待复核。':plan.kind==='search'?' · 采集至底部':'');
}
function reset(){
  version++;plan=null;message();$('preview').hidden=true;$('policy').hidden=true;
  $('yearOption').hidden=true;$('includeYear').checked=false;
  $('cost').textContent=$('model').value?'只在预览时向所选模型发送这段指令并产生费用。后续定时执行不再调用模型。':'先核对解析结果，再提交给手机。一次指定一个车系。';
  update();
}
function update(){
  $('submit').textContent=busy?'处理中…':!feed&&!plan?'解析并预览':+$('interval').value?'启用定时采集':'立即采集';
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
$('command').oninput=reset;$('model').onchange=reset;$('interval').onchange=update;
document.querySelectorAll('.examples button').forEach(b=>b.onclick=()=>{$('command').value=b.textContent;reset()});
$('submit').onclick=async()=>{
  if(busy)return;
  const current=version;
  busy=true;update();message();
  try{
    if(!feed&&!plan){
      const response=await api({action:'preview',text:$('command').value,model:$('model').value});
      if(current!==version)return;
      if(response.plan.kind!=='search')throw Error('按车型采集需要一个车系。要采集新到车源，请切换到「全国新到」。');
      plan=response.plan;
      showPlan();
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
    const req={action:'add',serial,plan:feed?{kind:'feed',count:+$('amount').value}:plan,minutes:+$('interval').value};
    const result=await api(req);
    if(current===version){reset();message('任务 #'+result.id+' 已提交，执行情况见任务队列。')}
    await jobs();
  }catch(e){message(e.message,true)}finally{busy=false;update()}
};
function render(j){
  const actual=j.phone_chips?.length?'<p>手机筛选栏 · '+safe(j.phone_chips.join(' · '))+'</p>':'';
  const warning=j.phone_chips?.includes('新到')?'<p class="error">此批次额外限制了「新到」，结果不完整，请重新执行。</p>':'';
  const running=['queued','waiting','running'].includes(j.state);
  const due=j.state==='waiting'&&j.due?' · 下轮 '+new Date(j.due*1000).toLocaleString('zh-CN',{hour12:false}):'';
  const act=(k,s)=>'<button data-id="'+j.id+'" data-act="'+k+'">'+s+'</button>';
  const buttons=j.state==='stopping'?'':running?act('stop',j.state==='running'?'停止任务':'暂停'):act('resume',j.state==='paused'?'恢复':'重新执行')+act('dismiss','移除');
  return '<article class="job"><div class="jobtop"><h3>'+safe(describe(j.plan))+'</h3><span class="state '+j.state+'">'+state[j.state]+'</span></div>'+
    '<p>#'+j.id+' · '+safe(j.serial)+' · '+(j.interval_min?'每 '+j.interval_min+' 分钟':'单次')+due+'</p>'+
    actual+warning+'<p>'+safe(j.message)+'</p>'+(j.run?'<p>批次 '+safe(j.run)+'</p>':'')+'<div class="jobfoot"><b>'+j.count+' 条 · '+j.screens+' 屏</b>'+buttons+'</div></article>';
}
let sequence=0;
async function jobs(){
  const current=++sequence;
  try{
    const {jobs}=await api();if(sequence!==current)return;
    $('running').textContent=jobs.filter(j=>j.state==='running').length;
    $('timers').textContent=jobs.filter(j=>j.interval_min&&['queued','running','waiting'].includes(j.state)).length;
    const html=jobs.length?jobs.map(render).join(''):'<div class="empty"><svg viewBox="0 0 32 32"><rect x="6" y="5" width="20" height="24" rx="3"/><rect x="11" y="2" width="10" height="6" rx="2" fill="white"/><path d="M10 15h12m-12 5h8"/></svg><b>还没有采集任务</b>选择一部手机，提交一次采集或启用定时任务。</div>';
    if($('tasks').innerHTML!==html)$('tasks').innerHTML=html;
    $('poll').textContent='每 3 秒更新';
  }catch(e){$('poll').textContent='本地服务连接中断'}
}
$('tasks').onclick=async e=>{
  const b=e.target.closest('button[data-act]');if(!b)return;
  b.disabled=true;
  try{await api({action:b.dataset.act,id:+b.dataset.id});message();await jobs()}
  catch(e){message(e.message,true)}finally{b.disabled=false}
};
mode(true);devices();jobs();setInterval(jobs,3000);
