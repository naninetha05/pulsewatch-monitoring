const $=id=>document.getElementById(id);
const services=["Checkout API","Storefront","Search API","Image delivery"];
let selected=0,step=0,incident=null,history=[],samples=[];
const days=()=>Number($("period").value);
const count=()=>days()*1440;
// Measure elapsed minutes within the selected window, including a live outage.
function failures(i, now=Date.now()){
 const start=now-count()*60000;
 return history.filter(e=>e.id===i).reduce((total,e)=>
  total+Math.max(0,Math.min(now,e.end??now)-Math.max(start,e.start))/60000,0);
}
const uptime=i=>(100*(1-failures(i)/count())).toFixed(3)+"%";
// Synthetic latency: a daily traffic curve, jitter and rare slow bursts. t is minutes ago.
const BASE=[148,91,183,61];
function latency(i,t){
 const x=t+i*133;
 const daily=.22*Math.sin((x/1440)*2*Math.PI);
 const jitter=.07*Math.sin(x*2.7)+.05*Math.sin(x*17.3)+.04*Math.cos(x*.9);
 const burst=Math.cos(x*.0131)>.985?.9:Math.cos(x*2.4)>.985?.35:0;
 return Math.round(BASE[i]*(1+daily+jitter+burst));
}
const N=96;
const pct=(list,p)=>{const s=[...list].sort((a,b)=>a-b);return s[Math.min(s.length-1,Math.floor(p*s.length))]};
const fmt=v=>v.toLocaleString("en-US");
// Pick a readable axis ceiling: 100, 150, 200, 250, 300, 400, 500, ...
function ceiling(v){
 const steps=[50,100,150,200,250,300,400,500,600,800,1000,1500,2000];
 return steps.find(s=>s>=v*1.08)||Math.ceil(v/500)*500;
}
function series(i){
 return Array.from({length:N},(_,j)=>latency(i,step*5+Math.round((N-1-j)*count()/(N-1))));
}
function downAt(i,when){
 return history.some(e=>e.id===i&&e.start<=when&&when<=(e.end??Date.now()));
}
function clockLabel(minutesAgo){
 const d=new Date(Date.now()-minutesAgo*60000);
 if(days()===1)return d.toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
 return d.toLocaleDateString([], {month:"short",day:"numeric"});
}
function spark(values,w=120,h=28){
 const max=Math.max(...values),min=Math.min(...values),r=Math.max(1,max-min);
 return values.map((v,j)=>(j*w/(values.length-1)).toFixed(1)+","+(h-2-(v-min)/r*(h-4)).toFixed(1)).join(" ");
}

let scale=300;
function chart(){
 const i=selected;
 samples=series(i);
 $("selected").textContent=services[i];
 $("start").textContent=days()===1?"24h ago":days()+"d ago";
 const avg=Math.round(samples.reduce((a,b)=>a+b)/samples.length);
 const p50=pct(samples,.5),p95=pct(samples,.95),peak=Math.max(...samples);
 const opened=history.filter(e=>e.id===i).length;
 const down=incident===i;
 const kpis=[
  ["Latest",down?"503":fmt(samples.at(-1))+" ms",down?"bad":""],
  ["p50",fmt(p50)+" ms",""],
  ["p95",fmt(p95)+" ms",p95>BASE[i]*1.5?"warn":""],
  ["Uptime",uptime(i),failures(i)>0?"bad":""],
  ["Incidents",String(opened),opened?"bad":""]
 ];
 $("stats").innerHTML=kpis.map(([a,b,c])=>'<div><small>'+a+'</small><b class="'+c+'">'+b+'</b></div>').join("");

 scale=ceiling(peak);
 const H=144,W=960,y=v=>H-(v/scale)*(H-6),x=j=>j*W/(N-1);
 const points=samples.map((v,j)=>x(j).toFixed(1)+","+y(v).toFixed(1)).join(" ");
 let svg='<defs><linearGradient id="fill" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#0c6548" stop-opacity=".22"/><stop offset="1" stop-color="#0c6548" stop-opacity="0"/></linearGradient>'+
  '<pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#fae7de"/><path d="M0 0V6" stroke="#b93a0c" stroke-width="1.6" opacity=".55"/></pattern></defs>';
 // Horizontal gridlines at quarter steps; labels live in HTML so they never stretch.
 for(let k=1;k<4;k++)svg+='<path class="gl" d="M0 '+y(scale*k/4)+'H'+W+'"/>';
 // p50–p95 band shows the normal spread.
 svg+='<rect class="band" x="0" width="'+W+'" y="'+y(p95)+'" height="'+(y(p50)-y(p95))+'"/>';
 const now=Date.now(),width=count()*60000;
 for(const e of history.filter(e=>e.id===i&&(e.end??now)>=now-width)){
  const a=Math.max(0,W*(1-(now-e.start)/width)),b=W*(1-(now-(e.end??now))/width);
  svg+='<rect x="'+Math.min(W-4,a)+'" width="'+Math.max(4,b-a)+'" y="0" height="'+H+'" fill="url(#hatch)"/>';
 }
 svg+='<polygon points="0,'+H+' '+points+' '+W+','+H+'" fill="url(#fill)"/>';
 svg+='<polyline class="line" points="'+points+'"/>';
 svg+='<path class="p95" d="M0 '+y(p95)+'H'+W+'"/>';
 svg+='<g id="cursor"><path d="M0 0V'+H+'" class="cur"/></g>';
 $("graph").innerHTML=svg;
 $("yaxis").innerHTML=[4,3,2,1,0].map(k=>'<span style="top:'+(y(scale*k/4)/H*100)+'%">'+fmt(scale*k/4)+'</span>').join("");
 $("xaxis").innerHTML=[0,.25,.5,.75].map(f=>'<span style="left:'+(f*100)+'%">'+clockLabel(Math.round((1-f)*count()))+'</span>').join("")+'<span style="left:100%">Now</span>';
 $("legend").innerHTML='<span><i class="k-line"></i>Response time</span><span><i class="k-band"></i>p50–p95 '+fmt(p50)+'–'+fmt(p95)+' ms</span><span><i class="k-inc"></i>Simulated outage</span>';
 inspect(cursor);
 $("graph").setAttribute("aria-label",services[i]+" response time. Median "+p50+" ms, 95th percentile "+p95+" ms, peak "+peak+" ms.");
}

function row(i,pub){
 const down=incident===i;
 const now=Date.now(),span=count()*60000/90;
 const vals=series(i);
 const threshold=BASE[i]*1.6;
 const bars=Array.from({length:90},(_,j)=>{
  const t0=now-(90-j)*span,t1=t0+span;
  const bad=history.some(e=>e.id===i&&e.start<=t1&&(e.end??now)>=t0);
  const v=vals[Math.floor(j*(N-1)/89)];
  return '<i class="'+(bad?"off":v>threshold?"slow":"")+'"></i>';
 }).join("");
 const p95=pct(vals,.95);
 return '<strong><span class="led '+(down?"bad":"")+'" aria-hidden="true"></span>'+services[i]+'</strong>'+
  '<span class="'+(down?"bad":"tag")+'">'+(down?"Down":"Up")+'</span>'+
  '<div class="ticks" aria-hidden="true">'+bars+'</div>'+
  '<span class="num">'+uptime(i)+'</span>'+
  (pub?"":'<svg class="spark" viewBox="0 0 120 28" aria-hidden="true"><polyline points="'+spark(vals.slice(-40))+'"/></svg><span class="num">'+(down?"HTTP 503":fmt(latency(i,step*5))+" ms")+'<small>p95 '+fmt(p95)+'</small></span>');
}

function draw(){
 const pub=location.hash==="#status";
 for(const id of ["actions","detail"])$(id).hidden=pub;
 $("hint").textContent=pub?"Sample uptime · "+days()+(days()===1?" day":" days"):"Updated "+clock()+" · Choose a service";
 $("heading").textContent=pub?"Public status":"Service overview";
 $(pub?"status":"dash").setAttribute("aria-current","page");
 $(pub?"dash":"status").removeAttribute("aria-current");
 $("simulate").textContent=incident===null?"Simulate confirmed outage":"Restore "+services[incident];
 $("summary").className=incident===null?"":"bad";
 const message=incident===null?"All four services operational":services[incident]+" is down · Critical incident open";
 if($("summary").textContent!==message)$("summary").textContent=message;
 document.body.classList.toggle("public",pub);
 chart();
 if($("services").dataset.view!==String(pub)){
  $("services").replaceChildren();
  $("services").dataset.view=String(pub);
 }
 services.forEach((name,i)=>{
  const row_=$("services").children[i]||document.createElement(pub?"div":"button");
  row_.className="row";row_.dataset.service=i;
  row_.innerHTML=row(i,pub);
  if(!pub){row_.setAttribute("aria-pressed",selected===i);row_.onclick=()=>{selected=i;draw()};
  row_.onkeydown=e=>{
    if(!["ArrowDown","ArrowUp","Home","End"].includes(e.key))return;
    e.preventDefault();
    const next=e.key==="Home"?0:e.key==="End"?services.length-1:(i+(e.key==="ArrowDown"?1:-1)+services.length)%services.length;
    $("services").children[next].focus();
  }}
  if(!row_.isConnected)$("services").append(row_);
 });
 $("events").innerHTML=history.length?history.slice(0,8).map(e=>'<div class="row"><strong>'+services[e.id]+'</strong><span class="'+(e.closed?"tag":"bad")+'">'+(e.closed?"Resolved":"Critical")+'</span><small>'+e.time+' · Simulated outage · '+Math.ceil(((e.end??Date.now())-e.start)/1000)+'s'+(e.closed?" · Recovered "+e.closed:"")+'</small></div>').join(""):'<div class="row">No incidents recorded in this demo session.</div>';
}
const clock=()=>new Date().toLocaleTimeString();
$("simulate").onclick=()=>{
 if(incident===null){incident=selected;history.unshift({id:selected,step,start:Date.now(),time:clock()})}
 else{history[0].end=Date.now();history[0].closed=clock();incident=null}
 draw();
};
$("reset").onclick=()=>{selected=step=0;incident=null;history=[];$("period").value="1";draw()};
$("period").onchange=draw;
let cursor=95;
function inspect(j){
 cursor=Math.min(95,Math.max(0,j));
 const age=Math.round((95-cursor)*count()/95);
 const when=Date.now()-age*60000;
 const down=downAt(selected,when);
 const value=samples[cursor];
 const ago=age<60?age+" min ago":age<2880?Math.round(age/60)+" h ago":Math.round(age/1440)+" d ago";
 const msg=(down?"HTTP 503 · Unavailable":value+" ms")+" · "+ago;
 if($("reading").textContent!==msg)$("reading").textContent=msg;
 $("graph").setAttribute("aria-valuenow",cursor);
 $("graph").setAttribute("aria-valuetext",msg);
 const xp=cursor*960/95;
 $("cursor").setAttribute("transform","translate("+xp+" 0)");
 const tip=$("tip"),left=cursor/95*100;
 tip.hidden=false;
 tip.style.left=left+"%";
 tip.style.top=(100-Math.min(value,scale)/scale*100)+"%";
 tip.className=down?"bad":"";
 tip.dataset.side=left>75?"left":"right";
 tip.innerHTML="<b>"+(down?"503":fmt(value)+" ms")+"</b><span>"+ago+"</span>";
}
$("graph").onkeydown=e=>{
 const keys={PageUp:cursor+10,PageDown:cursor-10,ArrowLeft:cursor-1,ArrowRight:cursor+1,Home:0,End:95,ArrowUp:cursor+1,ArrowDown:cursor-1};
 if(Object.hasOwn(keys,e.key)){e.preventDefault();inspect(keys[e.key])}
};
$("graph").onfocus=()=>inspect(cursor);
$("graph").onpointerdown=$("graph").onpointermove=e=>{
 const box=$("graph").getBoundingClientRect();
 inspect(Math.round((e.clientX-box.left)*95/box.width));
};
window.onhashchange=draw;
draw();
setInterval(()=>{if(!document.hidden&&document.activeElement!==$("graph")){step++;draw()}},8000);
