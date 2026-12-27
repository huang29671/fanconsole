'use strict';
const $=id=>document.getElementById(id), text=(id,v)=>$(id).textContent=v;
const labels={auto:'自动',manual:'手动',full:'全速',off:'限时停转'};
const fields=[['start_temp','启动温度',40,55,49],['stop_temp','停转温度',32,52,45],['min_duty','最低输出',22,60,22]];
const modes=[...document.querySelectorAll('[data-mode]')];
let data=null,hist=[],dirty=false,busy=false,offline=true,seq=0,editing=false,timer,showCurve=false,polling=false;
const fmt=v=>v==null?'--':v.toFixed(1), pc=v=>v==null?'--':v+'%', deg=v=>fmt(v)+' °C';
const reason={sensor:'温度读数异常，已请求全速',hot:'检测到高温，已请求全速',cooling:'等待温度稳定后解除保护',full:'持续请求全速输出',off:'临时停止输出',manual:'按手动设定输出',rest:'刚停止输出，避免频繁启停',idle:'温度较低，无需主动散热',spinup:'短暂提高输出，帮助风扇起转',hold:'保持最短运行时间',curve:'按自动曲线调节输出',warm:'温度偏高，已提高最低输出',rising:'检测到升温，提前提高输出',fault:'计算异常，已请求全速'};
$('rotor').innerHTML=Array.from({length:7},(_,i)=>'<path transform="rotate('+i*360/7+' 50 50)" d="M44 37 Q23 14 49 4 C68 -1 69 9 59 20 Q53 27 54 36Z"/>').join('')+'<circle cx="50" cy="50" r="11"/>';
$('fields').innerHTML=fields.map(([id,name,min,max])=>'<div class="field"><label for="'+id+'">'+name+'</label><div class="step"><button type="button" aria-label="降低'+name+'" data-step="-1">−</button><input type="number" inputmode="numeric" required step="1" min="'+min+'" max="'+max+'" id="'+id+'"><span>'+(id==='min_duty'?'%':'°C')+'</span><button type="button" aria-label="提高'+name+'" data-step="1">+</button></div></div>').join('');
function toast(msg){
 clearTimeout(timer);text('toast',msg);$('toast').hidden=false;timer=setTimeout(()=>$('toast').hidden=true,3000);
}
let csrf='';
async function api(name,body){
 const ctrl=new AbortController(),t=setTimeout(()=>ctrl.abort(),4200);
 try{
   const opt={cache:'no-store',signal:ctrl.signal,mode:'same-origin',credentials:'same-origin'};
   if(body)Object.assign(opt,{method:'POST',body:JSON.stringify(body),headers:{'Content-Type':'application/json','X-Fan-CSRF':csrf}});
   const r=await fetch('/app/fanconsole/api/'+name,opt);
   if([401,403].includes(r.status)||r.redirected)throw Error('请登录飞牛管理员账号，再从应用列表打开风扇控制台');
   let j;
   try{j=await r.json()}catch{throw Error('未收到风扇数据，请重新登录飞牛后打开应用')}
   if(name==='status'&&j.csrf){csrf=j.csrf;delete j.csrf}
   if(!r.ok||j.ok===false)throw Error(j.msg||'指令未确认');
   return j;
 }finally{clearTimeout(t)}
}
function values(){return Object.fromEntries(fields.map(([id])=>[id,Number($(id).value)]))}
function valid(){
 const v=values();
 return fields.every(([id,,lo,hi])=>Number.isInteger(v[id])&&v[id]>=lo&&v[id]<=hi)&&v.start_temp-v.stop_temp>=3;
}
function updateForm(){
 const okay=valid(),v=values();
 dirty=!!data&&fields.some(([id])=>v[id]!==data.config[id]);
 $('save').disabled=busy||offline||!dirty||!okay;
 text('edited',!data?'读取参数中':!okay?'请检查范围，启停温差至少 3°C':dirty?'有未保存的更改':'启停温差 '+(v.start_temp-v.stop_temp)+'°C');
 $('edited').classList.toggle('bad',!okay&&!!data);
}
function controls(){
 const blocked=offline||busy||!data;
 modes.forEach(b=>b.disabled=blocked);
 $('slider').disabled=blocked;
 $('preset').disabled=blocked;
 document.querySelectorAll('.step input,.step button').forEach(b=>b.disabled=busy||!data);
 $('confirm').disabled=blocked;
 updateForm();
}
function paint(d){
 if(d.state.age>7 || !Number.isFinite(d.state.age))throw Error('采样已过期');
 data=d;offline=false;
 const s=d.state,c=d.config;
 $('link').dataset.ok='yes';text('link','已连接');text('ver','FanConsole  '+d.version);
 text('temp',fmt(s.temp));text('cpu',deg(s.cpu));text('gpu',deg(s.gpu));text('target',pc(s.target));
 text('duty',s.duty??'--');text('flag',!s.pwm_ok?'未确认':s.protected?'保护中':s.duty?'输出中':'待机');
 $('arc').setAttribute('stroke-dasharray',(s.duty||0)+' 100');
 $('rotor').style.animationPlayState=s.duty?'running':'paused';
 $('rotor').style.animationDuration=(4.3-0.032*(s.duty||0))+'s';
 const waiting=s.reason==='idle'&&s.temp>=c.start_temp;
 text('reason',!s.pwm_ok?'无法确认 PWM 输出':waiting?'平滑温度 '+deg(s.ema)+'，达到 '+c.start_temp+'°C 时启动':reason[s.reason]||'正在采样');
 const message=[s.err,s.warning].filter(Boolean).join(' · ');
 $('alert').hidden=!message;text('alert',message);
 modes.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===s.mode)));
 text('modeState',s.protected?'保护优先':labels[s.mode]+'模式');
 $('manualBox').hidden=s.mode!=='manual';
 if(!editing){$('slider').value=c.manual_duty;text('percent',pc(c.manual_duty))}
 const hints={auto:'按较高温度调节。平滑温度达到 '+c.start_temp+'°C 时启动，降至 '+c.stop_temp+'°C 后停转。最短运行 45 秒，快速升温时提前介入。',
 manual:'达到 60°C 时，保护逻辑可提高输出。',
 full:'持续以 100% 输出。需要恢复温控时，请切回自动模式。',
 off:'剩余 '+Math.floor(s.remaining/60)+' 分 '+(s.remaining%60)+' 秒。到时或温度达到 60°C 将恢复自动控制。'};
 text('hint',hints[s.mode]);
 if(!dirty&&!$('fields').contains(document.activeElement))fields.forEach(([id])=>$(id).value=c[id]);
 controls();draw();
}
function lost(msg){
 offline=true;$('link').dataset.ok='no';text('link','已断开');text('flag','数据过期');
 text('alert',msg&&msg.includes('飞牛')?msg:'未收到最新采样，已暂停操作。正在重新连接…');$('alert').hidden=false;
 text('modeState','等待同步');text('reason','当前温度和输出未知');
 for(const id of ['cpu','gpu','temp','target','duty'])text(id,'--');
 $('arc').setAttribute('stroke-dasharray','0 100');$('rotor').style.animationPlayState='paused';
 modes.forEach(b=>b.setAttribute('aria-pressed','false'));
 text('hint','连接恢复后会自动更新。');$('manualBox').hidden=true;controls();
}
let lastHistory=0;
async function poll(){
 if(polling||busy||document.hidden)return;
 const n=seq;polling=true;
 try{
   const d=await api('status');
   if(n!==seq)return;
   paint(d);
   if(Date.now()-lastHistory>3900){
     try{const rows=await api('history');if(n===seq){hist=rows;lastHistory=Date.now();draw()}}catch{}
   }
 }catch(e){if(n===seq)lost(e.message)}finally{polling=false}
}
async function post(url,body,msg){
 if(busy||offline)return;
 seq++;busy=true;controls();text('modeState','正在确认…');
 try{
   const d=await api(url,body);
   if(url==='config'){dirty=false;fields.forEach(([id])=>$(id).value=d.config[id])}
   paint(d);toast(d.state.protected?'保护策略生效，已按温度调节':msg);lastHistory=0;
 }catch(e){toast(e.message==='Failed to fetch'?'未收到确认，正在重新同步':e.message)}
 finally{busy=false;controls();setTimeout(poll,100)}
}
function modal(confirm){
 $('confirmBox').hidden=!confirm;$('dlgContent').hidden=confirm;
 text('dlgTitle',confirm?'暂停风扇输出？':'设备详情');$('dialog').showModal();
}
modes.forEach(b=>b.onclick=()=>{
 const mode=b.dataset.mode;
 if(mode===data.state.mode)return;
 if(mode==='off'){modal(true);return}
 post('mode',{mode},'已切换为'+labels[mode]+'模式');
});
$('confirm').onclick=()=>{$('dialog').close();post('mode',{mode:'off'},'已启用限时停转')};
$('cancel').onclick=$('close').onclick=()=>$('dialog').close();
$('details').onclick=async()=>{
 text('dlgContent','正在读取设备状态…');modal(false);
 try{
   const d=await api('sysinfo'),s=d.state;
   const rows=[['访问方式','飞牛统一网关 · 管理员'],['应用版本',d.app.version],['温控引擎',d.app.engine_version],['PWM 通道',d.pwm.ready?'回读正常 · 25 kHz':'未确认'],['引导配置',d.overlay.boot_cfg_ok?'已就绪':'需要检查'],['平滑温度',deg(s.ema)],['系统负载 · 1 / 5 / 15 分钟',s.load.map(n=>n.toFixed(2)).join(' / ')],['引擎运行时间',Math.floor(s.uptime_s/3600)+' 小时 '+Math.floor(s.uptime_s%3600/60)+' 分钟'],['最近采样',new Date(s.ts*1000).toLocaleTimeString()]];
   $('dlgContent').replaceChildren();
   for(const [k,v] of rows){const r=document.createElement('div'),b=document.createElement('b');r.className='between';r.append(k,b);b.textContent=v;$('dlgContent').append(r)}
   const p=document.createElement('p');p.textContent='任一温区异常时请求全速。控制台只有 PWM 回读，无法确认叶片是否转动。';$('dlgContent').append(p);
 }catch{text('dlgContent','无法读取设备信息，请检查连接。')}
};
$('slider').oninput=e=>{editing=true;text('percent',pc(e.target.value))};
$('slider').onchange=e=>{editing=false;post('duty',{duty:Number(e.target.value)},'已更新手动输出')};
$('slider').onpointercancel=()=>editing=false;
$('fields').onclick=e=>{
 const n=Number(e.target.dataset.step);if(!n)return;
 const el=e.target.parentNode.querySelector('input');el.value=Math.min(+el.max,Math.max(+el.min,+el.value+n));updateForm();draw();
};
$('fields').oninput=()=>{updateForm();draw()};
$('preset').onclick=()=>{fields.forEach(([id,,,,v])=>$(id).value=v);updateForm();draw()};
$('settings').onsubmit=e=>{e.preventDefault();if(valid()&&dirty)post('config',values(),'已保存自动参数')};
function chartMode(on){
 showCurve=on;text('plotTitle',on?'自动曲线':'温度趋势');
 $('trendTab').setAttribute('aria-pressed',String(!on));$('curveTab').setAttribute('aria-pressed',String(on));draw()
}
$('curveTab').onclick=()=>chartMode(true);$('trendTab').onclick=()=>chartMode(false);
function draw(){
 const el=$('chart'),w=el.clientWidth,h=el.clientHeight;
 if(!w||!h||!data)return;
 const s=data.state,curve=showCurve,preview=dirty&&valid(),c=preview?values():data.config;
 const end=s.ts,begin=end-600,rows=hist.filter(r=>r[0]>=begin&&r[0]<=end+2);
 const points=[[c.start_temp,c.min_duty],...[[52,34],[56,48],[60,62],[64,78],[68,90],[70,100]].filter(p=>p[0]>c.start_temp).map(([x,y])=>[x,Math.max(c.min_duty,y)])];
 const ts=rows.flatMap(r=>r.slice(1,3)).filter(Number.isFinite);
 const lo=curve?0:Math.floor((Math.min(40,...ts)-2)/5)*5;
 const hi=curve?100:Math.max(lo+15,Math.ceil((Math.max(45,...ts)+2)/5)*5);
 const x0=curve?Math.min(35,c.stop_temp-1):begin,x1=curve?75:end,l=36,r=w-14,t=10,b=h-25;
 const X=x=>l+(r-l)*(x-x0)/(x1-x0),Y=y=>b-(b-t)*(y-lo)/(hi-lo);
 let out='';
 function line(x,y,u,v,col='#e4ebeb',dash=''){return '<line x1="'+x+'" y1="'+y+'" x2="'+u+'" y2="'+v+'" stroke="'+col+'" stroke-width="1" stroke-dasharray="'+dash+'"/>'}
 function label(x,y,txt,align='middle'){return '<text x="'+x+'" y="'+y+'" text-anchor="'+align+'" font-size="11" fill="#6c8287">'+txt+'</text>'}
 function dot(x,y,col,rad=4){return '<circle cx="'+X(x)+'" cy="'+Y(y)+'" r="'+rad+'" fill="'+col+'" stroke="white" stroke-width="1.5"/>'}
 const n=curve?4:Math.min(5,Math.round((hi-lo)/5));
 for(let i=0;i<=n;i++){let v=lo+i*(hi-lo)/n;out+=line(l,Y(v),r,Y(v))+label(l-7,Y(v)+4,Math.round(v)+(curve?'%':'°'),'end')}
 const teal='#098579',blue='#547edb';
 let ticks=curve?[40,50,60,70]:w>360?[10,8,6,4,2,0]:[10,5,0];
 for(const v of ticks)out+=label(X(curve?v:end-v*60),h-4,curve?v+'°C':v?'-'+v+' 分':'现在');
 if(curve){
   out+=line(X(c.stop_temp),t,X(c.stop_temp),b,'#729ad7','3 4');
   const xy=[[c.stop_temp,0],[c.start_temp,0],...points,[75,100]].map(([x,y])=>X(x)+','+Y(y)).join(' ');
   out+='<polyline points="'+xy+'" stroke="'+teal+'" stroke-width="2.5"/>';
   for(const [x,y] of points)out+=dot(x,y,teal,3.5);
   if(s.temp>=x0&&s.temp<=75&&s.duty!=null)out+=dot(s.temp,s.duty,blue,5.5);
   $('legend').innerHTML='<i style="color:'+teal+'"></i>'+(preview?'待保存曲线':'设定曲线')+'<i style="color:'+blue+'"></i>当前输出';
   text('chartNote','虚线为 '+c.stop_temp+'°C 停转阈值。起转、升温和保护期间，实际输出可高于曲线。');
 }else{
   for(const [idx,col] of [[2,blue],[1,teal]]){
     let path='',prev=null;
     for(const row of rows){
       if(row[idx]==null){prev=null;continue}
       path+=(prev&&row[0]-prev[0]<10?'L':'M')+X(Math.min(row[0],end))+','+Y(row[idx]);prev=row;
     }
     out+='<path d="'+path+'" stroke="'+col+'" stroke-width="2"/>';
     if(prev)out+=dot(Math.min(prev[0],end),prev[idx],col);
   }
   $('legend').innerHTML='<i style="color:'+teal+'"></i>CPU<i style="color:'+blue+'"></i>GPU';
   text('chartNote',rows.length<2?'正在收集温度样本…':'每 4 秒采样 · 最高 '+(ts.length?deg(Math.max(...ts)):'--')+' · 平滑温度 '+deg(s.ema));
 }
 el.setAttribute('aria-label',curve?'自动控制曲线，横轴为温度，纵轴为输出':'近十分钟 CPU 与 GPU 温度');
 el.innerHTML=out;$('tip').hidden=true;
 el.onpointermove=e=>{
   if(curve||!rows.length)return;
   const x=e.clientX-el.getBoundingClientRect().left;
   const row=rows.reduce((a,z)=>Math.abs(X(z[0])-x)<Math.abs(X(a[0])-x)?z:a);
   if(Math.abs(X(row[0])-x)>15){$('tip').hidden=true;return}
   text('tip',new Date(row[0]*1000).toLocaleTimeString()+'\nCPU  '+deg(row[1])+'\nGPU  '+deg(row[2])+'\nPWM  '+pc(row[3]));
   $('tip').hidden=false;$('tip').style.left=Math.max(0,Math.min(w-$('tip').offsetWidth,x+8))+'px';
 };
 el.onpointerleave=()=>$('tip').hidden=true;
}
new ResizeObserver(draw).observe($('chart'));
document.addEventListener('visibilitychange',()=>{if(!document.hidden)poll()});
controls();poll();setInterval(poll,2000);
