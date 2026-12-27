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
function latency(i,t){
 const x=t+i*133;
 return Math.round([148,91,183,61][i]*(1+.12*Math.cos(x*.29)+.06*Math.sin(x*2.7)+.12*Math.sin(x*17)+(Math.cos(x*2.4)>.96?.48:0)));
}
function chart(){
 const i=selected;
 samples=Array.from({length:96},(_,j)=>latency(i,step-Math.round((95-j)*count()/95)));
 $("selected").textContent=services[i];
 $("start").textContent=days()===1?"24h ago":days()+"d ago";
 const avg=Math.round(samples.reduce((a,b)=>a+b)/samples.length);
 $("stats").innerHTML=[["Latest",incident===i?"503":samples.at(-1)+" ms"],["Uptime",uptime(i)],["Avg. latency",avg+" ms"]].map(([a,b])=>'<div><small>'+a+'</small><b>'+b+'</b></div>').join("");
 const points=samples.map((v,j)=>[j*960/95,142-v*.43].join(",")).join(" ");
 $("graph").innerHTML='<defs><linearGradient id="fill" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#20b88b" stop-opacity=".33"/><stop offset="1" stop-color="#20b88b" stop-opacity=".02"/></linearGradient></defs><path stroke="#d9e5e7" stroke-dasharray="5 4" d="M0 15H960 M0 65H960 M0 115H960"/><polygon points="0,144 '+points+' 960,144" fill="url(#fill)"/><polyline points="'+points+'" stroke="#078268" fill="none" stroke-width="3" vector-effect="non-scaling-stroke"/>';
 $("graph").innerHTML+='<g fill="#31565b" font-size="14"><text x="6" y="14">300 ms</text><text x="6" y="78">150 ms</text></g>';
 const now=Date.now(), width=count()*60000;
 for(const event of history.filter(e=>e.id===i&&(e.end??now)>=now-width)){
   const x=Math.max(0,960*(1-(now-event.start)/width));
   const right=960*(1-(now-(event.end??now))/width);
   $("graph").innerHTML+='<rect x="'+Math.min(955,x)+'" width="'+Math.max(5,right-x)+'" height="144" fill="#bd3144"/>';
 }
 $("graph").innerHTML+='<path id="cursor" d="M0 0V144" stroke="#134466" stroke-width="2" vector-effect="non-scaling-stroke"/>';
 inspect(cursor);
 $("graph").setAttribute("aria-label","Response time ranges from "+Math.min(...samples)+" to "+Math.max(...samples)+" milliseconds");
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
 chart();
 if($("services").dataset.view!==String(pub)){
  $("services").replaceChildren();
  $("services").dataset.view=String(pub);
 }
 services.forEach((name,i)=>{
  const down=incident===i;
  const row=$("services").children[i]||document.createElement(pub?"div":"button");row.className="row";row.dataset.service=i;
  const bars=Array.from({length:30},(_,j)=>'<i class="'+(history.some(e=>e.id===i&&e.start<=Date.now()-(29-j)*count()*2000&&(e.end??Date.now())>Date.now()-(30-j)*count()*2000)?"off":"")+'"></i>').join("");
  row.innerHTML='<strong>'+name+'</strong><span class="'+(down?"bad":"tag")+'">'+(down?"Down":"Up")+'</span><div class="ticks" aria-hidden="true">'+bars+'</div><span>'+uptime(i)+'</span>'+(pub?"":'<span>'+(down?"HTTP 503":latency(i,step)+" ms")+'</span>');
  if(!pub){row.setAttribute("aria-pressed",selected===i);row.onclick=()=>{selected=i;draw()}}
  if(!row.isConnected)$("services").append(row);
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
 const down=history.some(e=>e.id===selected&&e.start<=when&&when<=(e.end??Date.now()));
 const msg=(down?"HTTP 503 · Unavailable":samples[cursor]+" ms")+" · "+age+" min ago";
 if($("reading").textContent!==msg)$("reading").textContent=msg;
 $("graph").setAttribute("aria-valuenow",cursor);
 $("graph").setAttribute("aria-valuetext",msg);
 $("cursor").setAttribute("transform","translate("+(cursor*960/95)+" 0)");
}
$("graph").onkeydown=e=>{
 const keys={ArrowLeft:cursor-1,ArrowRight:cursor+1,Home:0,End:95,ArrowUp:cursor+1,ArrowDown:cursor-1};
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
