"use strict";
const el = id => document.getElementById(id);
const ns = "http://www.w3.org/2000/svg";
const flowKey = f => f.src_mac + ">" + f.dst_mac;
const edgeKey = (a,b) => Math.min(a,b) + "-" + Math.max(a,b);
function rate(value) {
    if (!Number.isFinite(value)) return "—";
    if (value === 0) return "0";
    return value < 0.01 ? value.toLocaleString("en-US", {maximumSignificantDigits: 2}) : value.toFixed(2);
}
function usePercent(port) {
    if (Number.isFinite(port.tx_mbps) && port.capacity_mbps > 0)
        return port.tx_mbps * 100 / port.capacity_mbps;
    return port.utilization_percent;
}
const route = path => path?.length ? path.map(n => "S" + n).join(" → ") : "Pending";
let sample, previous, lastSeen, selected = "", history = [];
function hostName(mac) {
    const host = sample.hosts.hosts.find(h => h.mac === mac);
    return host ? (/^10\.0\.0\.\d+$/.test(host.ip) ? "H" + host.ip.split(".").pop() : host.ip) : mac;
}
function pair(f) { return hostName(f.src_mac) + " → " + hostName(f.dst_mac); }
function svg(tag, attrs, label) {
    const node = document.createElementNS(ns, tag);
    for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
    if (label !== undefined) node.textContent = label;
    el("map").append(node);
    return node;
}
function networkMap(flow) {
    const {switches,links} = sample.topology;
    const grid = {1:[150,90],2:[490,90],3:[830,90],4:[150,220],5:[490,220],6:[830,220]};
    const gridEdges = new Set([[1,2],[2,3],[3,6],[5,6],[2,5],[4,5],[1,4]].map(([a,b])=>edgeKey(a,b)));
    const fatEdges = new Set();
    for (let pod=0;pod<4;pod++) {
        for (const edge of [2*pod+1,2*pod+2])
            for (const agg of [9+2*pod,10+2*pod]) fatEdges.add(edgeKey(edge,agg));
        for (let index=0;index<2;index++)
            for (const core of [17+2*index,18+2*index]) fatEdges.add(edgeKey(9+2*pod+index,core));
    }
    const isGrid = switches.length===6 && switches.every(n=>grid[n]) &&
        links.every(l=>gridEdges.has(edgeKey(l.source,l.destination)));
    const fat = switches.length===20 && switches.every(n=>n>=1 && n<=20) &&
        links.every(l=>fatEdges.has(edgeKey(l.source,l.destination)));
    const generic = !isGrid && !fat;
    const points = new Map();
    el("map").replaceChildren();
    el("title").textContent=isGrid?"Grid topology":fat?"Fat-tree topology":"Network topology";
    el("empty").hidden=!!switches.length;
    el("empty").textContent="Controller connected · waiting for switches";
    el("map").toggleAttribute("hidden",!switches.length);
    if (!switches.length) return;
    const height=generic?540:fat?330:310;
    el("map").setAttribute("viewBox","0 0 980 "+height);
    el("map").style.aspectRatio="980 / "+height;
    switches.forEach((id,index)=>{
        let pos=grid[id];
        if(generic){
            const a=-Math.PI/2+2*Math.PI*index/switches.length;
            pos=switches.length===1?[490,230]:[490+350*Math.cos(a),230+175*Math.sin(a)];
        }else if(fat){
            pos=id<=8?[63+(id-1)*122,213]:id<=16?[63+(id-9)*122,122]:[190+(id-17)*200,34];
        }
        points.set(id,pos);
    });
    const path=flow?.installed_path||[], active=new Map();
    path.slice(1).forEach((b,i)=>active.set(edgeKey(path[i],b),path[i]));
    const hot=new Set(sample.bandwidth.ports.filter(p=>p.congested&&p.neighbor).map(p=>edgeKey(p.switch,p.neighbor)));
    const blue="#4741dd",gray="#a3b3cc";
    function line(a,b,color,width,attrs={}){
        svg("line",{x1:a[0],y1:a[1],x2:b[0],y2:b[1],stroke:color,"stroke-width":width,...attrs});
    }
    function segment(a,b,on,busy){
        if(on) line(a,b,"#dcdfff",10);
        line(a,b,on?blue:gray,on?6:2.2);
        if(on&&!busy)line(a,b,"#c9ceff",2.5,{class:"moving"});
        if(busy)line(a,b,"#ef5817",4,{"stroke-dasharray":"9 6"});
        if(on&&Math.hypot(b[0]-a[0],b[1]-a[1])>80){
            const angle=Math.atan2(b[1]-a[1],b[0]-a[0])*180/Math.PI;
            svg("path",{d:"M-7 -8 L7 0 -7 8 Z",fill:busy?"#ee5012":blue,stroke:"white","stroke-width":1.3,
                transform:"translate("+((a[0]+b[0])/2)+" "+((a[1]+b[1])/2)+") rotate("+angle+")"});
        }
    }
    const key=l=>edgeKey(l.source,l.destination);
    const rank=l=>2*Number(active.has(key(l)))+Number(hot.has(key(l)));
    for(const l of [...links].sort((a,b)=>rank(a)-rank(b))){
        let a=points.get(l.source),b=points.get(l.destination);
        if(!a||!b)continue;
        if(active.get(key(l))===l.destination)[a,b]=[b,a];
        segment(a,b,active.has(key(l)),hot.has(key(l)));
    }
    function device(x,y,name,on,host){
        const w=host?54:68,h=host?28:36,c=on?"white":host?"#647696":"#465799";
        if(on)svg("rect",{x:x-w/2-4,y:y-h/2-4,width:w+8,height:h+8,rx:12,fill:"#dfe1ff"});
        svg("rect",{x:x-w/2,y:y-h/2,width:w,height:h,rx:host?7:9,fill:on?blue:"white",
            stroke:on?blue:host?"#a3b3cc":"#7586ac","stroke-width":1.6});
        svg("path",{transform:"translate("+(x-(host?14:18))+" "+y+")",
            d:host?"M-6 -5h12v8H-6z M0 3v3m-4 0h8":"M-8 -4H7L3 -8 M8 4H-7L-3 8",
            fill:"none",stroke:c,"stroke-linejoin":"round","stroke-width":1.7});
        const label=svg("text",{x:x+(host?8:10),y:y+5,class:on?"active":""},name);
        if(host)label.style.fontSize="13px";
        if(name.length>3){label.setAttribute("textLength",host?30:36);label.setAttribute("lengthAdjust","spacingAndGlyphs");svg("title",{},name);}
    }
    for(const h of sample.hosts.hosts){
        const p=points.get(h.switch);
        if(!p)continue;
        const peers=sample.hosts.hosts.filter(t=>t.switch===h.switch);
        const x=p[0]+(peers.indexOf(h)-(peers.length-1)/2)*60;
        const y=generic?p[1]+66:fat?290:p[1]+(p[1]<150?-58:58);
        const src=h.mac===flow?.src_mac,dst=h.mac===flow?.dst_mac;
        segment(src?[x,y]:p,src?p:[x,y],!!path.length&&(src||dst),false);
        device(x,y,hostName(h.mac),src||dst,true);
    }
    for(const [id,[x,y]] of points)device(x,y,"S"+id,path.includes(id),false);
}
function table(id,rows,empty){
    const body=el(id);
    body.replaceChildren();
    if(!rows.length){
        const td=body.insertRow().insertCell();td.colSpan=id==="ports"?4:3;td.textContent=empty;return;
    }
    for(const row of rows){
        const tr=body.insertRow();
        row.forEach((value,i)=>{
            const td=tr.insertCell();
            if(i===row.length-1){
                const badge=document.createElement("span");
                badge.className="badge "+({Normal:"normal",Congested:"hot",Elephant:"large"}[value]||"");
                badge.textContent=value;td.append(badge);
            }else{
                if(id==="ports"&&i===2&&Number.isFinite(parseFloat(value))){
                    const meter=document.createElement("span"),bar=document.createElement("i");
                    meter.className="meter"+(row[3]==="Congested"?" alert":"");
                    bar.style.width=Math.min(100,Math.max(0,parseFloat(value)))+"%";
                    meter.append(bar);td.append(meter);
                }
                td.append(value);
            }
        });
    }
}
function showSelection(){
    const f=sample.flows.flows.find(item=>flowKey(item)===selected);
    networkMap(f);
    const detail=el("detail");
    detail.replaceChildren();
    if(!f){detail.textContent="No flow selected";return;}
    for(const [tag,name,value] of [["b","",pair(f)],["span","route",route(f.installed_path)],
        ["span","","Priority "+(f.installed_priority??"—")],["strong","",rate(f.rate_mbps)+" Mbps"]]){
        const part=document.createElement(tag);part.className=name;part.textContent=value;detail.append(part);
    }
}
function changes(old, now) {
    const edges = data=>new Set(data.topology.links.map(l=>edgeKey(l.source,l.destination)));
    const before=edges(old), after=edges(now);
    const messages=[];
    for (const key of before) if (!after.has(key)) messages.push("Link disappeared · S"+key.replace("-"," ↔ S"));
    for (const key of after) if (!before.has(key)) messages.push("Link appeared · S"+key.replace("-"," ↔ S"));
    const oldFlows=new Map(old.flows.flows.map(f=>[flowKey(f),f.installed_path]));
    for (const f of now.flows.flows) {
        const was=oldFlows.get(flowKey(f));
        if (was?.length && f.installed_path?.length && String(was)!==String(f.installed_path))
            messages.push(pair(f)+" · "+route(was)+" ⇒ "+route(f.installed_path));
    }
    return messages;
}
function render() {
    const {switches,links}=sample.topology;
    const flows=[...sample.flows.flows].sort((a,b)=>Number(b.elephant)-Number(a.elephant) ||
        (b.rate_mbps ?? -1)-(a.rate_mbps ?? -1));
    el("sw").textContent=switches.length; el("ln").textContent=links.length; el("hs").textContent=sample.hosts.hosts.length;
    const picker=el("pick");
    if (!flows.some(f=>flowKey(f)===selected)) {
        const initial=flows.find(f=>pair(f)==="H1 → H6") || flows[0];
        selected=initial ? flowKey(initial) : "";
    }
    const opts=flows.map(f=>new Option(pair(f),flowKey(f)));
    if(!opts.length)opts.push(new Option("No flows yet",""));
    if(opts.length!==picker.length||opts.some((o,i)=>o.value!==picker.options[i].value||o.text!==picker.options[i].text))picker.replaceChildren(...opts);
    picker.value=selected;
    showSelection();
    const linksPresent=new Set(links.map(l=>edgeKey(l.source,l.destination)));
    const ports=sample.bandwidth.ports.filter(p=>p.neighbor && linksPresent.has(edgeKey(p.switch,p.neighbor)))
        .sort((a,b)=>Number(b.congested)-Number(a.congested) || b.utilization_percent-a.utilization_percent);
    table("ports",ports.map(p=>["S"+p.switch+" → S"+p.neighbor,rate(p.tx_mbps),
        rate(usePercent(p))+"%",p.congested?"Congested":"Normal"]),"Waiting for port samples");
    table("flows",flows.map(f=>[pair(f),rate(f.rate_mbps),f.elephant?"Elephant":
        Number.isFinite(f.rate_mbps)?"Other":"Sampling"]),"Waiting for flow samples");
    const entries=history.length?history:["No changes observed yet."];
    el("events").replaceChildren(...entries.map(text=>{
        const li=document.createElement("li"); li.textContent=text; return li;
    }));
}
el("pick").onchange=()=>{selected=el("pick").value;showSelection();};
async function refresh() {
    try {
        const response=await fetch("/snapshot",{cache:"no-store"});
        if (!response.ok) throw new Error("Controller unavailable");
        sample=await response.json();
        const stamp=new Date().toLocaleTimeString();
        if (previous && previous.status?.network_generation !== sample.status?.network_generation) {
            history=[stamp+" · New network connected"];
            previous=null;
        }
        if (previous) history=changes(previous,sample).map(msg=>stamp+" · "+msg).concat(history).slice(0,60);
        render();
        previous=sample;
        lastSeen=stamp;
        document.body.className="live";
        el("status").textContent="Controller connected · last read "+stamp;
    } catch {
        document.body.className="offline";
        if(!el("empty").hidden)el("empty").textContent="Waiting for controller data…";
        previous=null;
        el("status").textContent=lastSeen?"Disconnected · last update "+lastSeen:"Waiting for controller · retrying";
    } finally { setTimeout(refresh,1000); }
}
refresh();
