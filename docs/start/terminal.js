(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  // Each layer shares an isometric plane. The two vertical faces have independent local coordinates.
  const seq=(n,fn)=>Array.from({length:n},(_,i)=>fn(i)).join("");
  const face=(x,y,w,h,color,r=0)=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${color}"/>`;
  const pin=(x,y,r,color)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${color}"/>`;
  const label=(x,y,size,msg,color="#151615")=>`<text x="${x}" y="${y}" fill="${color}" font-family="Consolas,monospace" font-size="${size}" font-weight="bold">${msg}</text>`;
  const plane=(y,children)=>`<g transform="translate(340 ${y}) matrix(1 .54 -1 .54 0 0)">${children}</g>`;
  const front=(y,w,children)=>`<g transform="translate(${340-w} ${y}) skewY(28.37)">${children}</g>`;
  const right=(y,w,children)=>`<g transform="translate(340 ${y+w*.54}) skewY(-28.37)">${children}</g>`;
  function plate(y,w,h,top,edge){
    const a=w/2;
    return `<path d="M${340-w+6} ${y-5}q-5 3-5 8v${h-5}q0 6 7 10L330 ${y+w*.54+h-3}q10 5 20 0L${340+w-8} ${y+h+8}q7-4 7-10v${5-h}q0-5-5-8L340 ${y-w*.54}Z" fill="url(#${edge})"/>`+
      plane(y,face(-a,-a,w,w,"url(#"+top+")",13)+`<rect x="${-a+2}" y="${-a+2}" width="${w-4}" height="${w-4}" rx="12" stroke="white" stroke-opacity=".7" fill="none"/>`);
  }
  function fan(x,y){
    return `<g transform="translate(${x} ${y})">${pin(0,0,17,"#080909")}${seq(12,i=>`<path d="M4 0 Q12 -4 14 1" transform="rotate(${30*i})" fill="none" stroke="#53534e" stroke-width="2"/>`)}${pin(0,0,5,"#222321")}</g>`;
  }
  function base(y){
    return plate(y,240,54,"metal","edge")+
      front(y,240,face(8,5,222,43,"#bebfba",5)+face(12,8,216,37,"#22231f",3)+
      seq(3,i=>fan(34+i*39,26))+seq(7,i=>face(140+i*11,16,6,21,"#080808",1)+face(141+i*11,17,4,5,"#9a9c94"))+
      pin(220,26,3,"#b7fe87"))+
      right(y,240,seq(37,i=>face(15+i*5.8,9,3.4,32,"#292a26",1.7)))+
      plane(y,face(-105,-105,210,210,"#343632",7)+seq(33,i=>face(-96,-96+i*6,192,3,"#141512")));
  }
  function board(y){
    const tracks=seq(4,k=>`<g transform="rotate(${k*90})">${seq(21,i=>{
      const a=-64+i*6;
      return `<path stroke="#919283" stroke-width=".8" fill="none" d="M${a} -42v-18l8 -8v-28"/>`+pin(a+8,-96,1.4,"#efad4b");
    })}${face(-90,-87,65,15,"#151611",2)}${seq(9,i=>face(-87+i*7,-85,4,11,"#afa994"))}</g>`);
    return plate(y,225,21,"graphite","graphite")+plane(y,tracks+
      face(-61,-61,122,122,"#969789",6)+face(-56,-56,112,112,"#111210",4)+
      face(-44,-44,88,88,"url(#metal)",4)+label(-31,4,15,"PW / 01")+
      seq(4,i=>pin(i%2?97:-97,i<2?-97:97,6,"#bbbdb2")+pin(i%2?97:-97,i<2?-97:97,3,"#191b18")))+
      front(y,225,seq(30,i=>face(16+i*5,4,3,10,"#62625f"))+seq(5,i=>pin(180+i*7,9,2,i%2?"#ffd17d":"#ff692f")))+
      right(y,225,face(44,4,70,11,"#0a0b09",2)+seq(10,i=>face(49+i*6,6,3,6,"#d7af72")));
  }
  function lid(y){
    return plate(y,213,31,"glass","rim")+plane(y,
      seq(3,i=>`<rect x="${-98+i*3}" y="${-98+i*3}" width="${196-i*6}" height="${196-i*6}" rx="9" stroke="#ffe6af" stroke-opacity=".48" fill="none"/>`)+
      `<path d="M-73 2H-37L-19 -46L10 47L30 -17L40 2H73" fill="none" stroke="#c93704" stroke-width="13" stroke-linejoin="round" transform="translate(0 4)"/><path class="pulse" d="M-73 2H-37L-19 -46L10 47L30 -17L40 2H73" fill="none" stroke="white" stroke-width="12" stroke-linejoin="round"/>`+
      seq(4,i=>pin(i%2?84:-84,i<2?-84:84,4,"#ffdc9c")+pin(i%2?84:-84,i<2?-84:84,2,"#dd4810")))+
      front(y,213,label(19,18,10,"PULSEWATCH", "#fff6e4")+seq(16,i=>face(137+i*3.5,7,1.8,13,"#ffdb9e")))+
      right(y,213,label(116,17,10,"CORE  /  01","#ffeece"));
  }
  const wires=seq(4,i=>{
    const start=i*58;
    return `<path d="M-20 ${270+start}l${105+i*16} -57h70l120 66M700 ${178+start}l-104 56h-44l-128 69"/>`;
  });
  $("assembly").innerHTML=`<g fill="none" stroke="#a4a59e">${wires}</g>
    <g class="signals" fill="none" stroke="#ff5318" stroke-width="2" stroke-dasharray="14 420">${wires}</g>
    <ellipse cx="344" cy="496" rx="201" ry="56" fill="#16170f" opacity=".25" filter="url(#soft)"/>
    ${base(386)}
    <g class="bus" stroke-dasharray="4 5" stroke="#fd4e16">${seq(4,i=>`<path d="M${[146,340,534,340][i]} ${[169,275,169,66][i]}v217"/>`)}</g>
    <g class="board">${board(278)}</g>
    <g class="lid">${lid(155)}</g>`;
  const motion=matchMedia("(prefers-reduced-motion: reduce)");
  let paused=motion.matches, step=0;
  function setMotion(){
    document.body.classList.toggle("paused",paused);
    $("pause").textContent=paused?"▷  Play":"Ⅱ  Pause";
    $("pause").setAttribute("aria-label",paused?"Resume motion":"Pause motion");
  }
  $("pause").onclick=()=>{paused=!paused;setMotion()};
  motion.onchange=()=>{paused=motion.matches;setMotion()};
  setMotion();
  const log=[
    ["09:40","200 OK","Checkout responds normally."],
    ["09:41","503 error","First failure. Waiting for confirmation."],
    ["09:42","Incident opened","Second failure. Team alerted."],
    ["09:43","200 OK","Waiting for a second healthy result."],
    ["09:44","Resolved","Recovery confirmed. Team notified."]
  ];
  const bars=Array.from({length:60},()=>{
    const el=document.createElement("span");$("history").append(el);return el;
  });
  const scrub=$("scrub");
  function reading(i){
    const min=580+step*2+i-59;
    return {time:"09:"+String(min-540).padStart(2,"0"),bad:min===581||min===582,
      ms:Math.round(122+Math.cos(min*.51)*18+Math.sin(min*19.79)*25+Math.max(0,Math.sin(min*.22))**8*55)};
  }
  function inspect(){
    const n=Number(scrub.value),r=reading(n);
    bars.forEach((el,i)=>el.classList.toggle("selected",i===n));
    $("stamp").textContent=r.time;
    $("code").textContent=r.bad?"503 Service unavailable":"200 OK";
    $("latency").textContent=(r.bad?480:r.ms)+" ms";
    scrub.setAttribute("aria-valuetext",r.time+", "+$("code").textContent+", "+$("latency").textContent);
  }
  function render(){
    const state=["Operational","Incident open","Recovered"][step];
    $("status").textContent=state;
    $("caption").textContent="Sample system · "+state;
    document.body.classList.toggle("failed",step===1);
    $("simulate").innerHTML=["Simulate outage","Restore service","Replay example"][step]+" <span>→</span>";
    $("timeline").replaceChildren(...log.slice(0,step*2+1).slice(-3).map(([time,title,body])=>{
      const li=document.createElement("li");
      li.innerHTML="<time>"+time+"</time><b>"+title+"</b><p>"+body+"</p>";
      return li;
    }));
    bars.forEach((el,i)=>{
      const r=reading(i);
      el.style.height=(r.bad?100:r.ms/2.5)+"%";
      el.classList.toggle("error",r.bad);
    });
    scrub.value=59;inspect();
  }
  $("simulate").onclick=()=>{step=(step+1)%3;render()};
  scrub.oninput=inspect;
  scrub.onpointermove=e=>{
    if(e.pointerType!=="mouse")return;
    scrub.value=Math.floor((e.clientX-scrub.getBoundingClientRect().left)/scrub.clientWidth*60);
    inspect();
  };
  $("latest").onclick=()=>{scrub.value=59;inspect();scrub.focus()};
  render();
})();
