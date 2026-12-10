"use strict";

const designer = document.querySelector("[data-workflow-editor]");
if (designer) {
  const find = selector => designer.querySelector(selector);
  const viewport = find("[data-wf-viewport]");
  const world = find("[data-wf-world]");
  const board = find("[data-wf-nodes]");
  const wires = find("[data-wf-wires]");
  const inspector = find("[data-wf-inspector]");
  const status = find("[data-wf-status]");
  const stageZoom = find("[data-wf-zoom]");
  const title = find("[data-wf-title]");
  const project = find("[data-wf-project]");
  const revisionLabel = find("[data-wf-revision]");
  const addType = find("[data-wf-add]");
  const dialog = find("[data-wf-dialog]");
  const dialogue = find("[data-wf-dialog-body]");
  dialog.addEventListener("close",()=>dialog.classList.remove("workflow-drawer"));
  const base = `/workspace/workflows/${designer.dataset.workflowEditor}/`;
  const preview = designer.dataset.workflowPreview;
  let runKey = new URLSearchParams(location.search).get("run");
  const marquee = find("[data-wf-marquee]");
  const context = document.querySelector('meta[name="frame-context"]').content;
  const svgNS = "http://www.w3.org/2000/svg";
  const cardWidth = 223;
  const outputOffset = 60;
  const settings = {};
  let snapshot, graph, revision, source, selected, selectedEdge, wireSource, wirePoint, gesture;
  let dirty = false, busy = false, view = {x: 32, y: 23, scale: 1};
  let selectedInner, selection = new Set(), boxMode = false, execution, chosenRun = 0;
  const allCards = new Map();
  const pointers = new Map();
  const uid = () => crypto.randomUUID().replaceAll("-", "");

  function el(tag, className, label) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (label !== undefined) node.textContent = label;
    return node;
  }

  function button(label, handler, disabled = false) {
    const result = el("button", "text-button", label);
    result.type = "button";
    result.disabled = disabled;
    result.addEventListener("click", handler);
    return result;
  }

  function optionList(control, choices, active) {
    control.replaceChildren(...Object.entries(choices).map(([value,label]) => new Option(label,value,false,String(active)===value)));
  }

  function field(label, value, change, rules = {}) {
    const formRow = el("label", "wf-field");
    const input = el(rules.options ? "select" : rules.type==="textarea" ? "textarea" : "input");
    formRow.append(el("span", "", label),input);
    if (rules.options) optionList(input,rules.options,value);
    else {
      if (rules.type==="textarea") input.rows = rules.rows || 3;
      else input.type = rules.type || "text";
      if (rules.limit) input.maxLength = rules.limit;
      if (rules.min!==undefined) input.min = rules.min;
      if (rules.max!==undefined) input.max = rules.max;
      if (rules.type==="checkbox") input.checked = value;
      else input.value = value;
    }
    input.readOnly = Boolean(preview);
    if (preview && (input.tagName==="SELECT" || input.type==="checkbox" || input.type==="color")) input.disabled = true;
    input.addEventListener(rules.live ? "input" : "change", () => {
      if (preview) return;
      const next = rules.type==="number" ? input.valueAsNumber : rules.type==="checkbox" ? input.checked : input.value;
      change(next);
    });
    return formRow;
  }

  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle("workflow-error",error);
  }

  function unload(event) {
    event.preventDefault();
    event.returnValue = "";
  }

  function changes(active) {
    dirty = active;
    if (dirty) window.addEventListener("beforeunload",unload);
    else window.removeEventListener("beforeunload",unload);
    revisionLabel.textContent = preview ? `历史版本 v${revision}` :
      (revision ? `v${revision}` : "新流程") + (dirty ? " · 有未保存改动" : "");
  }

  async function api(action, data = undefined, query = "") {
    const body = data instanceof FormData ? data :
      data===undefined ? undefined : JSON.stringify({...data,page_context:context});
    const response = await fetch(base + action + "/" + query,{
      method:body ? "POST" : "GET",body,cache:"no-store",
      headers:body && !(body instanceof FormData) ? {"Content-Type":"application/json"} : {},
    });
    if (response.redirected) {
      changes(false);
      location.assign(response.url);
      throw new Error("登录会话已结束。");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "暂时无法处理工作流，请重试。");
    return payload;
  }

  function lock(active) {
    busy = active;
    const ready = Boolean(graph);
    title.disabled = project.disabled = !ready || busy || Boolean(preview);
    addType.disabled = title.disabled;
    designer.querySelectorAll("[data-wf-action]").forEach(control => {
      const action = control.dataset.wfAction;
      if (action==="reload") return;
      const editable = ["save","add","arrange","delete","draft","run","single","box","wrap","pack","insert"].includes(action);
      control.disabled = !ready || busy || (editable && Boolean(preview)) ||
        (action==="delete" && !selectedEdge && (!selected || node(selected)?.type==="start")) ||
        (["wrap","pack"].includes(action) && !selection.size) ||
        (action==="run" && (!settings.enabled || settings.kind!=="flow" || !revision || dirty)) ||
        (action==="single" && (!settings.enabled || settings.kind!=="flow" || !revision || dirty || !selected ||
          node(selected)?.type==="start")) ||
        (action==="add" && !addType.value);
    });
    const packButton=find('[data-wf-action="pack"]');
    packButton.textContent=selection.size ? "封装 "+selection.size+" 个节点为模块" : "封装节点为模块";
    inspector.inert = busy;
  }

  async function perform(operation, pending) {
    if (busy) return;
    lock(true);
    if (pending) message(pending);
    try { return await operation(); }
    catch (error) { message(error.message,true); }
    finally { lock(false); }
  }

  function node(id) { return graph.nodes.find(item => item.id===id); }

  function stepState(id,inner=null) {
    const steps=execution?.runs[chosenRun]?.steps||[];
    return steps.filter(step=>step.node===id&&(inner ? step.inner===inner : !step.round));
  }

  const stateLabels={queued:"排队中",running:"运行中",completed:"完成",skipped:"跳过",failed:"失败",blocked:"已阻断",
    interrupted:"已中断",unknown:"结果未知",canceled:"已取消",paused:"暂停 · 等待确认"};

  function makeNode(kind,x,y) {
    const type=settings.types[kind];
    return {id:uid(),type:kind,title:type.label,x,y,refs:[],size:{mode:"input",width:1024,height:1024},
      config:Object.fromEntries(type.fields.map(f=>[f.key,f.default]))};
  }

  function accept(snapshotValue, refs = null) {
    snapshot = snapshotValue;
    graph = snapshot.graph;
    if (refs) settings.references = refs;
    title.value = snapshot.title;
    const choices = Object.fromEntries(settings.projects.map(p => [p.id,p.title]));
    if (!Object.hasOwn(choices,snapshot.project_id)) choices[snapshot.project_id]="原所属项目（已移入回收站）";
    optionList(project,choices,snapshot.project_id);
  }

  function portList(item) {
    const kind=item.type;
    const inputs = kind==="start" ? [] : kind==="output" ? [["in","输入"]] : [["in","主输入"],["extra","额外输入"]];
    const outputs = kind==="start" ? graph.slots.map(slot => [slot.key,slot.label || slot.key]) :
      kind==="output" ? [] : kind==="condition" ? [["yes","满足"],["no","不满足"]] :
      kind==="approval" ? [["yes","通过"],["no","驳回"]] : [["out","输出"]];
    return {inputs,outputs};
  }

  function renderPort(item, port, side, label) {
    const result = el("button","wf-port",label);
    result.type = "button";
    result.dataset.port=port;
    result.dataset.side=side;
    const kind=side==="in" ? "输入" : "输出";
    result.setAttribute("aria-label", `${item.title} · ${label} · ${kind}`);
    result.classList.toggle("is-marked",wireSource?.node===item.id && wireSource.port===port && side==="out");
    result.addEventListener("click", event => {
      if (event.detail===0) handlePort(result);
    });
    return result;
  }

  function renderBoard() {
    board.replaceChildren();
    allCards.clear();
    if (!graph) return;
    const incoming = new Set(graph.edges.filter(e => e.to_port==="in").map(e => e.target));
    for (const item of graph.nodes) {
      const card = el("article","wf-node");
      card.dataset.node = item.id;
      card.dataset.kind = item.type;
      card.dataset.group = settings.types[item.type].group;
      card.style.left = item.x + "px";
      card.style.top = item.y + "px";
      card.classList.toggle("is-selected",selection.has(item.id));
      const header = el("button","wf-node-head");
      header.type = "button";
      header.setAttribute("aria-pressed",String(selected===item.id));
      header.append(el("small","",settings.types[item.type].label),el("strong","",item.title));
      header.addEventListener("click",event => { if (event.detail===0) choose(item.id); });
      card.append(header);
      const ports = el("div","wf-node-ports");
      const {inputs,outputs}=portList(item);
      for (const [side,specs] of [["in",inputs],["out",outputs]]) {
        const column=el("div","wf-port-column");
        for (const [port,label] of specs) column.append(renderPort(item,port,side,label));
        ports.append(column);
      }
      card.append(ports);
      if (item.type!=="start" && !incoming.has(item.id)) card.append(el("span","wf-missing","未连接"));
      const states=stepState(item.id);
      if (states.length) {
        const activeInner=item.body?.some(step=>stepState(item.id,step.id).some(s=>s.state==="running"));
        card.append(el("span","wf-run-badge",activeInner?"运行中":stateLabels[states[0].state]||states[0].state));
      }
      if (item.module) card.append(el("span","wf-provenance",item.module.title+" · v"+item.module.revision));
      if (item.type==="loop") {
        const container=el("section","wf-loop-body");
        const toggle=button(item.collapsed?"展开循环":"收起循环",()=>{
          item.collapsed=!item.collapsed;
          if (!preview) changed();
          renderBoard();
        });
        container.append(toggle);
        if (!item.collapsed) item.body.forEach((step,index)=>{
          const inner=button((index+1)+". "+step.title,()=>choose(item.id,null,step.id));
          inner.dataset.inner=step.id;
          inner.classList.toggle("is-inner-selected",selectedInner===step.id);
          const rounds=stepState(item.id,step.id);
          if (rounds.length) inner.append(el("small",""," · "+rounds.map(s=>stateLabels[s.state]||s.state).join(" / ")));
          container.append(inner);
        });
        card.append(container);
      }
      board.append(card);
      allCards.set(item.id,card);
    }
    renderWires();
  }

  function toStage(clientX,clientY) {
    const bounds = viewport.getBoundingClientRect();
    return {x:clientX-bounds.left,y:clientY-bounds.top};
  }

  function toWorld(point) { return {x:(point.x-view.x)/view.scale,y:(point.y-view.y)/view.scale}; }

  function anchor(id,direction,name) {
    const ports = allCards.get(id)?.querySelectorAll(".wf-port");
    const pin = ports && Array.from(ports).find(p => p.dataset.side===direction && p.dataset.port===name);
    if (!pin) return {x:node(id).x+cardWidth/2,y:node(id).y+outputOffset};
    const box=pin.getBoundingClientRect();
    return toWorld(toStage(direction==="out" ? box.right : box.left,box.top+box.height/2));
  }

  function curve(path, from, to) {
    const tension = Math.max(50, Math.abs(to.x-from.x)*.45);
    path.setAttribute("d",`M${from.x} ${from.y} C${from.x+tension} ${from.y} ${to.x-tension} ${to.y} ${to.x} ${to.y}`);
  }

  function renderWires() {
    wires.replaceChildren();
    if (!graph) return;
    for (const edge of graph.edges) {
      const path=document.createElementNS(svgNS,"path");
      path.dataset.edge=edge.id;
      path.setAttribute("class","wf-edge"+(selectedEdge===edge.id?" is-selected":""));
      const label=`连线 ${node(edge.source).title} → ${node(edge.target).title}`;
      path.setAttribute("aria-label",label);
      path.setAttribute("role","button");
      path.setAttribute("tabindex","0");
      curve(path,anchor(edge.source,"out",edge.from_port),anchor(edge.target,"in",edge.to_port));
      path.addEventListener("click",event => { event.stopPropagation(); choose(null,edge.id); });
      path.addEventListener("keydown",event => { if (event.key===" " || event.key==="Enter") {
        event.preventDefault(); choose(null,edge.id);
      } });
      wires.append(path);
    }
    if (wireSource && wirePoint) {
      const line=document.createElementNS(svgNS,"path");
      line.setAttribute("class","wf-edge wf-preview-edge");
      curve(line,anchor(wireSource.node,"out",wireSource.port),wirePoint);
      wires.append(line);
    }
  }

  function transform() {
    world.style.transform = `translate(${view.x}px,${view.y}px) scale(${view.scale})`;
    stageZoom.textContent = Math.round(view.scale*100)+"%";
  }

  function choose(id,edge=null,inner=null,keep=false) {
    selected=id;
    selectedEdge=edge;
    selectedInner=inner;
    if (!keep) selection=id ? new Set([id]) : new Set();
    renderBoard();
    renderInspector();
    lock(busy);
  }

  function changed(redraw = false) {
    changes(true);
    lock(busy);
    if (redraw) renderBoard();
  }

  function fit() {
    if (!graph?.nodes.length || !viewport.clientWidth) return;
    const xs=graph.nodes.map(n=>n.x), ys=graph.nodes.map(n=>n.y);
    const left=Math.min(...xs),top=Math.min(...ys);
    const width=Math.max(...graph.nodes.map(n=>n.x+(allCards.get(n.id)?.offsetWidth||cardWidth)))-left;
    const bottom=Math.max(...graph.nodes.map(n=>n.y+(allCards.get(n.id)?.offsetHeight||130)));
    const height=bottom-top;
    const scale=Math.max(.15,Math.min(1.15,(viewport.clientWidth-42)/width,(viewport.clientHeight-42)/height));
    view={scale,x:(viewport.clientWidth-width*scale)/2-left*scale,y:(viewport.clientHeight-height*scale)/2-top*scale};
    transform();
  }

  function portElementAt(event) {
    return document.elementFromPoint(event.clientX,event.clientY)?.closest(".wf-port");
  }

  async function connect(target) {
    if (!wireSource || !target) return;
    const origin=wireSource;
    wireSource=wirePoint=null;
    const edge={id:uid(),source:origin.node,from_port:origin.port,
      target:target.closest("[data-node]").dataset.node,to_port:target.dataset.port};
    renderBoard();
    await perform(async () => {
      const data=await api("link",{snapshot,edge});
      accept(data.snapshot);
      changed();
      choose(edge.target);
      message("已连线，执行顺序已更新。");
    },"正在校验连线…");
  }

  function handlePort(port) {
    if (busy || preview) return;
    if (port.dataset.side==="out") {
      wireSource={node:port.closest("[data-node]").dataset.node,port:port.dataset.port};
      message("请选择目标输入端口。");
      renderBoard();
    } else if (wireSource) void connect(port);
  }

  function startGesture(event) {
    if (!graph || busy) return;
    const isTouch=event.pointerType==="touch";
    const point=toStage(event.clientX,event.clientY);
    if (isTouch) pointers.set(event.pointerId,point);
    if (pointers.size===2) {
      gesture={type:"pinch"};
      wireSource=wirePoint=null;
      for (const key of pointers.keys()) viewport.setPointerCapture(key);
      renderWires();
      return;
    }
    if (event.button===1) {
      event.preventDefault();
      gesture={type:"pan",pointer:event.pointerId,point,x:view.x,y:view.y};
      viewport.setPointerCapture(event.pointerId);
      return;
    }
    if (event.button!==0) return;
    const port=event.target.closest(".wf-port");
    const header=event.target.closest(".wf-node-head");
    if (port) {
      if (preview) return;
      if (port.dataset.side==="in") { if (wireSource) void connect(port); return; }
      wireSource={node:port.closest("[data-node]").dataset.node,port:port.dataset.port};
      gesture={type:"wire",pointer:event.pointerId,point};
      wirePoint=toWorld(point);
      renderWires();
    } else if (header) {
      const id=header.closest("[data-node]").dataset.node;
      if (event.shiftKey && !preview) {
        if (selection.has(id)) selection.delete(id); else selection.add(id);
        choose(selection.has(id)?id:[...selection].at(-1),null,null,true);
        return;
      }
      choose(id);
      if (preview) return;
      const item=node(id);
      gesture={type:"node",pointer:event.pointerId,point,x:item.x,y:item.y,id};
    } else if (!event.target.closest("[data-edge],button")) {
      const box=!preview && (boxMode || event.shiftKey);
      gesture=box ? {type:"box",pointer:event.pointerId,point,prior:event.shiftKey ? [...selection] : []}
        : {type:"pan",pointer:event.pointerId,point,x:view.x,y:view.y};
      wireSource=wirePoint=null;
      if (!box) choose(null);
    }
    if (gesture) viewport.setPointerCapture(event.pointerId);
  }

  function moveGesture(event) {
    if (!gesture) return;
    const next=toStage(event.clientX,event.clientY);
    if (gesture.type==="pinch" && pointers.has(event.pointerId)) {
      const other=[...pointers.entries()].find(([id]) => id!==event.pointerId)?.[1];
      const last=pointers.get(event.pointerId);
      pointers.set(event.pointerId,next);
      if (!other) return;
      const middle=(a,b)=>({x:(a.x+b.x)/2,y:(a.y+b.y)/2});
      const anchored=toWorld(middle(last,other));
      const factor=Math.hypot(next.x-other.x,next.y-other.y)/Math.max(1,Math.hypot(last.x-other.x,last.y-other.y));
      const center=middle(next,other);
      view.scale=Math.max(.15,Math.min(3,view.scale*factor));
      view.x=center.x-anchored.x*view.scale;
      view.y=center.y-anchored.y*view.scale;
      transform();
      return;
    }
    if (pointers.has(event.pointerId)) pointers.set(event.pointerId,next);
    if (event.pointerId!==gesture.pointer) return;
    const dx=next.x-gesture.point.x,dy=next.y-gesture.point.y;
    if (gesture.type==="wire") {
      wirePoint=toWorld(next);
      renderWires();
    } else if (gesture.type==="box") {
      const {point}=gesture;
      const x=Math.min(point.x,next.x),y=Math.min(point.y,next.y);
      const r=Math.max(point.x,next.x),b=Math.max(point.y,next.y);
      Object.assign(marquee.style,{left:x+"px",top:y+"px",width:r-x+"px",height:b-y+"px"});
      marquee.hidden=false;
      const left=toWorld({x,y}),right=toWorld({x:r,y:b});
      selection=new Set(gesture.prior);
      for (const item of graph.nodes) {
        const card=allCards.get(item.id);
        if (item.x<=right.x && item.x+card.offsetWidth>=left.x && item.y<=right.y && item.y+card.offsetHeight>=left.y)
          selection.add(item.id);
        card.classList.toggle("is-selected",selection.has(item.id));
      }
      lock(busy);
    } else if (gesture.type==="pan") {
      view.x=gesture.x+dx;
      view.y=gesture.y+dy;
      transform();
    } else if (Math.abs(dx)+Math.abs(dy)>2) {
      const item=node(gesture.id),card=allCards.get(gesture.id);
      item.x=Math.min(100000,Math.max(-100000,Math.round(gesture.x+dx/view.scale)));
      item.y=Math.min(100000,Math.max(-100000,Math.round(gesture.y+dy/view.scale)));
      card.style.left=item.x+"px";
      card.style.top=item.y+"px";
      changed();
      renderWires();
    }
  }

  function endGesture(event) {
    pointers.delete(event.pointerId);
    if (gesture?.type==="pinch") { if (pointers.size<2) gesture=null; return; }
    if (!gesture || event.pointerId!==gesture.pointer) return;
    const kind=gesture.type;
    gesture=null;
    if (kind==="box") {
      marquee.hidden=true;
      choose([...selection].at(-1),null,null,true);
    }
    if (kind==="wire") {
      const target=event.type==="pointerup" ? portElementAt(event) : null;
      wirePoint=null;
      if (target?.dataset.side==="in") void connect(target);
      else {
        renderBoard();
        message("请选择目标输入端口，或按 Esc 取消连线。");
      }
    }
  }

  viewport.addEventListener("pointerdown",startGesture);
  viewport.addEventListener("pointermove",moveGesture);
  for (const event of ["pointerup","pointercancel","lostpointercapture"]) viewport.addEventListener(event,endGesture);
  viewport.addEventListener("wheel",event => {
    if (!graph) return;
    event.preventDefault();
    if (event.ctrlKey || event.metaKey || !event.deltaX && event.deltaMode===1) {
      const center=toStage(event.clientX,event.clientY),anchored=toWorld(center);
      view.scale=Math.max(.15,Math.min(3,view.scale*Math.exp(-event.deltaY*.007)));
      view.x=center.x-anchored.x*view.scale;
      view.y=center.y-anchored.y*view.scale;
    } else {
      const m=event.deltaMode===1 ? 18 : event.deltaMode===2 ? viewport.clientHeight : 1;
      view.x-=event.deltaX*m;
      view.y-=event.deltaY*m;
    }
    transform();
  },{passive:false});
  new ResizeObserver(() => { if (graph && !gesture) renderWires(); }).observe(viewport);

  function section(label) {
    const container=el("section","wf-inspect-section");
    container.append(el("h3","",label));
    inspector.append(container);
    return container;
  }

  function keyOf(prefix,collection) {
    let n=1;
    while (collection.some(entry=>entry.key===prefix+n)) n++;
    return prefix+n;
  }

  function inputsSection() {
    const slots=section("图片输入槽位");
    slots.append(el("p","secondary-text","主图使用 main 标识。每个槽位在开始节点有自己的出口。"));
    for (const item of graph.slots) {
      const container=el("div","wf-setting-card");
      const main=item.key==="main";
      const key=field("槽位标识",item.key,value=>{
        const before=item.key;
        value=value.trim();
        if (!/^[A-Za-z_][A-Za-z0-9_]{0,31}$/.test(value) || graph.slots.some(s=>s!==item && s.key===value)) {
          message("请填写独立且有效的槽位标识。",true);
          renderInspector();
          return;
        }
        item.key=value;
        for (const edge of graph.edges) if (node(edge.source).type==="start" && edge.from_port===before) edge.from_port=value;
        changed(true);
      },{limit:32});
      if (main) key.querySelector("input").readOnly=true;
      const limits=el("div","wf-fields-row");
      limits.append(field("最少张数",item.min,v=>{item.min=v;changed();},{type:"number",min:main?1:0,max:6}),
        field("最多张数",item.max,v=>{item.max=v;changed();},{type:"number",min:1,max:6}));
      container.append(field("槽位名称",item.label,v=>{item.label=v;changed(true);},{limit:60,live:true}),key,limits);
      if (!main && !preview) container.append(button("移除槽位",()=>{
        graph.slots=graph.slots.filter(slot=>slot!==item);
        graph.edges=graph.edges.filter(edge=>node(edge.source).type!=="start" || edge.from_port!==item.key);
        changed(true); renderInspector();
      }));
      slots.append(container);
    }
    if (!preview) slots.append(button("添加图片槽位",()=>{
      graph.slots.push({key:keyOf("image",graph.slots),label:"额外图片",min:0,max:1});
      changed(true); renderInspector();
    },graph.slots.length>=6));

    const params=section("运行参数");
    params.append(el("p","secondary-text","提示词和文字可用 {{参数标识}} 引用。默认值可留空。"));
    if (!graph.params.length) params.append(el("p","secondary-text","还没有运行参数。"));
    for (const item of graph.params) {
      const container=el("div","wf-setting-card");
      container.append(
        field("参数名称",item.label,v=>{item.label=v;changed();},{limit:60,live:true}),
        field("参数标识",item.key,v=>{item.key=v.trim();changed();},{limit:32,live:true}),
        field("参数类型",item.type,v=>{
          item.type=v;
          item.default="";
          item.options=v==="select" ? ["选项一","选项二"] : [];
          changed(); renderInspector();
        },{options:{text:"文本",number:"数字",select:"选项"}}),
        field("必填",item.required,v=>{item.required=v;changed();},{type:"checkbox"})
      );
      if (item.type==="select") container.append(field("选项（每行一项）",item.options.join("\n"),v=>{
        item.options=v.split("\n").map(value=>value.trim()).filter(Boolean);changed();
      },{type:"textarea",limit:2400,live:true}));
      container.append(field("默认值",item.default,v=>{item.default=v;changed();},{limit:500,live:true}));
      if (!preview) container.append(button("移除参数",()=>{
        graph.params=graph.params.filter(param=>param!==item);
        changed(); renderInspector();
      }));
      params.append(container);
    }
    if (!preview) params.append(button("添加运行参数",()=>{
      graph.params.push({key:keyOf("param",graph.params),label:"新参数",type:"text",required:false,default:"",options:[]});
      changed(); renderInspector();
    },graph.params.length>=12));
  }

  function referencesSection(item) {
    const region=section("参考图");
    region.append(el("p","secondary-text",item.type==="logo" ? "Logo 使用本节点排在第一位的参考图。" :
      item.type==="collage" ? "拼版组合主输入、额外输入和此节点已选的参考图。" : "本流程最多 4 张，每张 5 MB。"));
    if (!graph.references.length) region.append(el("p","secondary-text","还没有上传参考图。"));
    const ordered=[...item.refs.map(ref=>ref.id),...graph.references.filter(id=>!item.refs.some(ref=>ref.id===id))];
    for (const id of ordered) {
      const reference=settings.references.find(ref=>ref.id===id);
      if (!reference) continue;
      const tile=el("div","wf-reference");
      const img=el("img");
      img.src=base+"reference/?id="+id;
      img.alt="";
      img.loading="lazy";
      const meta=el("div");
      meta.append(el("strong","",reference.name));
      const attached=item.refs.find(ref=>ref.id===id);
      if (item.type!=="start") {
        meta.append(field("用于本节点",Boolean(attached),active=>{
          if (active) item.refs.push({id,purpose:"style"});
          else item.refs=item.refs.filter(ref=>ref.id!==id);
          changed(); renderInspector();
        },{type:"checkbox"}));
      }
      if (attached) {
        meta.append(field("参考用途",attached.purpose,value=>{attached.purpose=value;changed();},{options:settings.purposes}));
        if (!preview && item.refs[0]!==attached) meta.append(button("移到第一张",()=>{
          item.refs=[attached,...item.refs.filter(ref=>ref!==attached)];changed();renderInspector();
        }));
      }
      if (!preview) meta.append(button("从流程移除",()=>{
        if (!window.confirm("从本流程移除这张参考图？历史版本仍保留引用。")) return;
        graph.references=graph.references.filter(ref=>ref!==id);
        for (const current of graph.nodes.flatMap(n=>[n,...(n.body||[])])) current.refs=current.refs.filter(ref=>ref.id!==id);
        changed(); renderInspector();
      }));
      tile.append(img,meta);region.append(tile);
    }
    if (!preview && graph.references.length<4) {
      const input=el("input");
      input.type="file";input.accept="image/png,image/jpeg,image/webp";
      const label=el("label","wf-field");
      label.append(el("span","","上传参考图"),input);
      region.append(label);
      input.addEventListener("change",async()=>{
        const file=input.files[0];
        if (!file) return;
        if (file.size>5_000_000) {message("单张参考图最多 5 MB。",true);input.value="";return;}
        await perform(async()=>{
          const form=new FormData();
          form.set("page_context",context);form.set("image",file);
          const reference=await api("reference",form);
          settings.references.push(reference);
          graph.references.push(reference.id);
          if (item.type!=="start") item.refs.push({id:reference.id,purpose:"style"});
          changed();renderInspector();
          message("参考图已上传。保存流程后会保留当前设置。");
        },"正在校验参考图…");
      });
    }
  }

  function renderInspector() {
    inspector.replaceChildren(el("h2","","节点配置"));
    const edge=graph.edges.find(item=>item.id===selectedEdge);
    if (edge) {
      inspector.append(el("p","wf-edge-detail",node(edge.source).title+" → "+node(edge.target).title));
      return;
    }
    const parent=node(selected);
    const item=parent?.body?.find(step=>step.id===selectedInner)||parent;
    if (!item) {
      inspector.append(el("p","secondary-text","点选节点编辑属性，或点击连线查看依赖。"));
      if (execution) runInspector(null,null);
      return;
    }
    const general=section(settings.types[item.type].label);
    general.append(field("节点名称",item.title,v=>{item.title=v;changed(true);},{limit:120,live:true}));
    if (item.type==="start") inputsSection();
    else {
      const config=section("节点设置");
      for (const descriptor of settings.types[item.type].fields) {
        const key=descriptor.key;
        if (item.type==="loop" && ((key==="items" && item.config.mode!=="list") ||
            (key==="max_iterations" && item.config.mode!=="fixed"))) continue;
        if (item.type==="condition" && key==="parameter" && item.config.field!=="parameter") continue;
        const redraw=item.type==="condition" && key==="field" || item.type==="loop" && key==="mode";
        config.append(field(descriptor.label,item.config[key],v=>{
          item.config[key]=v;
          changed();
          if (redraw) renderInspector();
        },{...descriptor,live:["textarea","text","color"].includes(descriptor.type)}));
      }
      if (item.type==="condition") config.append(el("p","secondary-text","方向用 landscape、portrait 或 square；宽高比可填 3:2。"));
      if (["ai","mask","text"].includes(item.type)) config.append(el("p","secondary-text","可填写 {{参数标识}}，执行时引用该参数。"));
      if (item.type==="approval") config.append(el("p","secondary-text","到达这里时暂停。审批人在「审批」处理。驳回端口可留空。"));
      const size=section("输出尺寸");
      size.append(field("选择尺寸",item.size.mode,v=>{item.size.mode=v;changed();renderInspector();},{options:settings.sizes}));
      if (item.size.mode==="custom") {
        const fields=el("div","wf-fields-row");
        fields.append(field("输出宽度",item.size.width,v=>{item.size.width=v;changed();},{type:"number",min:64,max:4096}),
          field("输出高度",item.size.height,v=>{item.size.height=v;changed();},{type:"number",min:64,max:4096}));
        size.append(fields);
      }
    }
    referencesSection(item);
    if (parent?.type==="loop") loopInspector(parent,item);
    if (parent?.module) {
      const module=section("插入来源");
      module.append(el("p","secondary-text",parent.module.title+" · v"+parent.module.revision));
      if (!preview) module.append(button("显式替换模块版本",()=>moduleDialog(parent.module)));
    }
    if (execution) runInspector(parent,item);
  }

  function add() {
    const kind=addType.value;
    if (!kind || graph.nodes.length>=128) {message("工作流最多支持 128 个节点。",true);return;}
    const index=graph.nodes.length;
    let slot=index;
    let x,y;
    do {
      x=100+slot%3*265;
      y=130+Math.floor(slot/3)*190;
      slot++;
    } while (graph.nodes.some(current=>Math.abs(current.x-x)<cardWidth && Math.abs(current.y-y)<150));
    const item=makeNode(kind,x,y);
    if (kind==="loop") Object.assign(item,{body:[makeNode("resize",0,0)],collapsed:false});
    graph.nodes.push(item);
    changed();
    choose(item.id);
    fit();
    message("已添加「"+item.title+"」。");
  }

  function erase() {
    if (selectedEdge) {
      graph.edges=graph.edges.filter(edge=>edge.id!==selectedEdge);
      message("连线已移除。断开的节点会保留，断开的输出已从最终产物移除。");
    } else if (selected && node(selected)?.type!=="start") {
      graph.nodes=graph.nodes.filter(item=>item.id!==selected);
      graph.edges=graph.edges.filter(edge=>edge.source!==selected && edge.target!==selected);
      message("节点和相关连线已移除。");
    } else return;
    wireSource=wirePoint=null;
    changed();
    choose(null);
  }

  function showDialog(heading,...content) {
    dialogue.replaceChildren(el("h2","",heading),...content);
    if (!dialog.open) dialog.showModal();
  }

  function showReport(data) {
    const notes=el("ul","wf-report");
    for (const issue of data.issues) notes.append(el("li","",issue));
    const deliverables=el("p","secondary-text",data.legacy ?
      "此旧流程导出全部已完成步骤的产物。" :
      "最终产物 "+data.outputs.length+" 项"+(data.outputs.length?" · "+data.outputs.map(x=>x.name).join("、"):""));
    const order=el("p","secondary-text","依赖顺序 "+data.order.map(id=>node(id)?.title).filter(Boolean).join(" → "));
    showDialog(data.issues.length ? "试运行已阻止" : "结构校验通过",notes,deliverables,order,el("p","secondary-text",
      "展开后 "+data.expanded+" 步。保存后可试运行，人工确认时暂停。"));
  }

  function renderRules() {
    const box=find("[data-wf-rules]");
    box.replaceChildren();
    const definition=snapshot.rules;
    const addField=(key,label,config={})=>box.append(field(label,definition[key],v=>{
      definition[key]=v;
      changed();
    },config));
    addField("mode","执行模式",{options:{parallel:"并行 · 无关分支继续",serial:"顺序 · 失败即停"}});
    addField("max_ai","总 AI 调用上限（0 不限制）",{type:"number",min:0,max:128});
    addField("retry","每节点重做上限",{type:"number",min:0,max:20});
    addField("budget","估算预算（留空不限制）",{limit:20,live:true});
    addField("currency","估算币种",{options:{CNY:"人民币（CNY）",USD:"美元（USD）"}});
    addField("min_width","输出最小宽度（0 不检查）",{type:"number",min:0,max:4096});
    addField("min_height","输出最小高度（0 不检查）",{type:"number",min:0,max:4096});
    addField("policy","违反规则时",{options:{stop:"停止",warn:"仅提醒"}});
    box.append(el("p","secondary-text","调用上限和预算包括已预留的失败及重做请求。预算是估算，实际单次账单可能超过估算。"));
  }

  function loopInspector(loop,item) {
    const controls=section("循环体");
    controls.append(el("p","secondary-text",loop.body.length+" / 8 步 · 可引用 {{loop_index}}、{{loop_total}}、{{loop_item}}"));
    if (preview) return;
    const options=el("select");
    options.setAttribute("aria-label","循环体节点类型");
    optionList(options,Object.fromEntries(settings.loop_types.map(key=>[key,settings.types[key].label])),"resize");
    controls.append(options,button("添加循环步骤",()=>{
      const step=makeNode(options.value,0,0);
      loop.body.push(step);
      changed();
      choose(loop.id,null,step.id);
    },loop.body.length>=8));
    if (item!==loop) {
      const index=loop.body.indexOf(item);
      controls.append(button("上移此步骤",()=>{
        [loop.body[index-1],loop.body[index]]=[item,loop.body[index-1]];
        changed();choose(loop.id,null,item.id);
      },index===0),button("下移此步骤",()=>{
        [loop.body[index+1],loop.body[index]]=[item,loop.body[index+1]];
        changed();choose(loop.id,null,item.id);
      },index===loop.body.length-1),button("删除此循环步骤",()=>{
        loop.body=loop.body.filter(child=>child!==item);
        changed();
        choose(loop.id);
      },loop.body.length<=1));
    }
  }

  function runInspector(parent,item) {
    const block=section("运行记录");
    const run=execution.runs[chosenRun];
    if (!run) return;
    const report=el("a","text-button","下载评测报告");
    report.href="/workspace/workflow-runs/"+runKey+"/report/";
    block.append(report);
    if (execution.runs.length>1) {
      block.append(field("产品",chosenRun,v=>{chosenRun=Number(v);renderBoard();renderInspector();},{
        options:Object.fromEntries(execution.runs.map((r,i)=>[i,r.product]))}));
      block.querySelector("select").disabled=false;
      block.querySelector("select").addEventListener("change",event=>{
        chosenRun=Number(event.target.value);renderBoard();renderInspector();
      });
    }
    if (!parent) {
      for (const [key,values] of Object.entries(run.inputs)) {
        const row=el("div","wf-setting-card");
        row.append(el("strong","",graph.slots.find(slot=>slot.key===key)?.label||key));
        for (const [index,image] of values.entries()) imageLinks(row,image,"输入 "+(index+1));
        block.append(row);
      }
      for (const [i,image] of run.results.entries()) imageLinks(block,image,"产物 "+(i+1));
      for (const s of run.steps.filter(s=>["failed","blocked","unknown","interrupted"].includes(s.state)))
        block.append(el("p","workflow-error",s.note||stateLabels[s.state]));
      return;
    }
    for (const log of stepState(parent.id,item===parent?null:item.id)) {
      const row=el("div","wf-setting-card");
      let label=(log.round ? "第 "+log.round+" 轮 · " : "")+(stateLabels[log.state]||log.state);
      if (log.branch) label+=" · "+(item.type==="approval"?(log.branch==="yes"?"通过":"驳回"):(log.branch==="yes"?"满足":"不满足"));
      row.append(el("p","",label));
      if (log.note) row.append(el("p","secondary-text",log.note));
      for (const [index,image] of (log.images||[]).entries()) {
        imageLinks(row,image,"产物 "+(index+1));
      }
      row.append(button("查看节点记录",()=>void tracePanel(run.id,log.idx)));
      block.append(row);
    }
  }

  function imageLinks(row,id,label) {
    const base="/workspace/workflow-runs/"+runKey+"/image/?id="+encodeURIComponent(id);
    const view=el("a","text-button","放大"+label);
    view.href=base;view.target="_blank";view.rel="noopener";
    const save=el("a","text-button","下载"+label);save.href=base+"&download=1";
    row.append(view,save);
  }

  async function tracePanel(run,index) {
    dialog.classList.remove("workflow-drawer");
    showDialog("节点过程记录",el("p","secondary-text","正在加载…"));
    try {
      const data=await window.FrameWorkflowInput.api("/workspace/workflow-runs/"+runKey+"/trace/?run="+run+"&idx="+index);
      const content=el("div","wf-trace");
      const first=data.events.find(event=>event.event==="started");
      const ending=[...data.events].reverse().find(event=>["completed","failed","blocked","unknown","skipped","interrupted"].includes(event.event));
      if (first&&ending) content.append(el("p","secondary-text","耗时 "+((Date.parse(ending.at)-Date.parse(first.at))/1000).toFixed(2)+" 秒"));
      const labels={started:"开始",resolved:"提示词与规格",mask:"局部蒙版",rule:"规则检查",approval_decision:"审批决定",redo:"重做",...stateLabels};
      for (const event of data.events) {
        const row=el("article","wf-setting-card");
        const detail=event.detail;
        row.append(el("strong","",event.at+" · "+(labels[event.event]||event.event)));
        if (detail.tool) row.append(el("p","",detail.tool));
        if (detail.prompt) row.append(el("p","material-copy",detail.prompt));
        if (detail.note||detail.opinion||detail.rule) row.append(el("p","secondary-text",
          [detail.rule,detail.result,detail.note,detail.opinion].filter(Boolean).join(" · ")));
        if (detail.parameters) row.append(el("p","secondary-text","解析后参数 "+JSON.stringify(detail.parameters)));
        const inputs=[...(detail.inputs||[]),...(detail.extra||[]),...Object.values(detail.slots||{}).flat()];
        inputs.forEach((image,i)=>imageLinks(row,image,"输入 "+(i+1)));
        (detail.references||[]).forEach((ref,i)=>imageLinks(row,"ref:"+ref.id,"参考图 "+(i+1)));
        (detail.images||[]).forEach((image,i)=>imageLinks(row,image,"产物 "+(i+1)));
        content.append(row);
      }
      for (const call of data.calls) content.append(el("p","secondary-text",
        "图片请求 · "+(call.outcome||"已预留")+" · "+(call.amount==null?"费用未知":call.amount+" "+call.currency)+
        " · "+({actual:"服务商返回",estimate:"配置估算",unknown:"未知"}[call.price_source]||"待记录")+
        " · 用量 "+(Object.keys(call.usage||{}).length?JSON.stringify(call.usage):"未返回")));
      for (const item of data.approvals) content.append(el("p","secondary-text",
        "审批 "+item.username+" · "+(item.decision==="yes"?"通过":item.decision==="no"?"驳回":item.state)+
        (item.opinion?" · "+item.opinion:"")));
      showDialog("节点过程记录",content);
    }catch(error){showDialog("节点过程记录",el("p","workflow-error",error.message));}
  }

  function updateLive() {
    const area=find("[data-wf-live]");
    const run=execution?.runs[chosenRun];
    if (!run) return;
    area.hidden=false;
    if (area.contains(document.activeElement)) return;
    const controls=el("div","project-actions");
    const file=el("a","text-button","下载评测报告");file.href="/workspace/workflow-runs/"+runKey+"/report/";
    controls.append(el("strong","",run.product+" · "+(stateLabels[run.state]||run.state)),file);
    if (run.state==="paused") {
      const approvals=el("a","text-button","打开审批");approvals.href="/approvals/";controls.append(approvals);
    }
    if (["failed","paused","interrupted","blocked"].includes(run.state)) controls.append(button("重做并继续",async()=>{
      if (!window.confirm("保留已完成步骤，重做未完成的步骤？旧待办将失效。")) return;
      try {
        await window.FrameWorkflowInput.api("/workspace/workflow-runs/"+runKey+"/redo/",{run:run.id,request:uid()});
        window.clearTimeout(runTimer);void watchExecution();
      }catch(error){message(error.message,true);}
    }));
    const timeline=el("div","wf-live-steps");
    for (const log of run.steps) {
      const name=node(log.node)?.body?.find(n=>n.id===log.inner)?.title||node(log.node)?.title;
      if (name) timeline.append(button(name+" · "+(stateLabels[log.state]||log.state),()=>{
        choose(log.node,null,log.inner);void tracePanel(run.id,log.idx);
      }));
    }
    area.replaceChildren(controls,timeline);
  }

  function beginRun(path) {
    runKey=path.split("/").at(-2);
    chosenRun=0;execution=null;
    const url=new URL(location.href);url.searchParams.set("run",runKey);
    history.replaceState(null,"",url);
    dialog.close();
    dialog.classList.remove("workflow-drawer");
    message("运行已提交，状态会在底部更新。");
    window.clearTimeout(runTimer);void watchExecution();
  }

  let runTimer;
  async function watchExecution() {
    if (!runKey || !/^[a-f0-9]{32}$/.test(runKey)) return;
    try {
      const response=await fetch("/workspace/workflow-runs/"+runKey+"/status/",{cache:"no-store"});
      if (response.redirected) {location.assign(response.url);return;}
      if (!response.ok) throw new Error("运行记录暂不可用。");
      const data=await response.json();
      if (data.workflow!==designer.dataset.workflowEditor || data.revision!==revision) {
        message("这条运行记录对应另一个流程版本。",true);
        return;
      }
      if (JSON.stringify(execution)!==JSON.stringify(data)) {
        execution=data;
        renderBoard();
        updateLive();
        if (!inspector.contains(document.activeElement)) renderInspector();
      }
      if (!data.runs.some(item=>["queued","running","paused"].includes(item.state))) return;
    } catch(error) { message(error.message,true); }
    runTimer=window.setTimeout(watchExecution,1000);
  }
  window.addEventListener("pagehide",()=>window.clearTimeout(runTimer));

  function moduleDialog(replacement=null) {
    void perform(async()=>{
      settings.modules=(await api("state")).modules;
      const modules=settings.modules.filter(m=>!replacement || replacement.id===m.id);
      if (!modules.length) {
        showDialog("插入模块步骤",el("p","empty-copy","没有可选模块。请先在模块库保存一个模块。"));
        return;
      }
      const form=el("form","form-stack");
      const selector=el("select");
      selector.setAttribute("aria-label","模块与版本");
      optionList(selector,Object.fromEntries(modules.map(m=>[m.id,m.title+" · v"+m.revision])),modules[0].id);
      const submit=el("button","primary-link",replacement?"替换为所选版本":"插入独立副本");
      const error=el("p","workflow-error");
      form.append(selector,el("p","secondary-text",replacement?"替换会更新这个插入实例。请核对外部连线后保存。":
        "模块步骤会成为独立副本。未选连接点时使用本流程主图。"),submit,error);
      form.addEventListener("submit",event=>{
        event.preventDefault();
        if (busy) return;
        const module=modules.find(m=>m.id===selector.value);
        void perform(async()=>{
          try {
            const data=await api("insert",{snapshot,module:module.id,module_revision:module.revision,
              anchor:replacement?null:selected,replace:replacement?.instance});
            accept(data.snapshot,data.references);changed();
            selection=new Set(data.inserted);choose(data.inserted[0],null,null,true);
            fit();dialog.close();
            message(replacement?"已显式替换模块版本。请检查后保存。":"已插入可独立修改的模块步骤。");
          } catch(e) {error.textContent=e.message;throw e;}
        },"正在处理模块…");
      });
      showDialog(replacement?"显式替换模块版本":"插入模块步骤",form);
    });
  }

  function trialDialog() {
    dialog.classList.add("workflow-drawer");
    showDialog("试运行输入",window.FrameWorkflowInput.build({
      workflow:designer.dataset.workflowEditor,
      data:{snapshot,revision,image_mode:settings.image_mode},
      onRun:beginRun,
    }));
  }

  const actions={
    save:()=>perform(async()=>{
      const data=await api("save",{snapshot,revision,source});
      revision=data.revision;
      source=undefined;
      accept(data.snapshot);
      changes(false);
      message("已保存流程 v"+revision+"。");
      choose(selected,selectedEdge);
    },"正在保存…"),
    add,fit,delete:erase,
    box:()=>{
      boxMode=!boxMode;
      const tool=find('[data-wf-action="box"]');
      tool.setAttribute("aria-pressed",String(boxMode));
      viewport.classList.toggle("is-box",boxMode);
      message(boxMode?"拖动空白画布框选节点。按 Shift 可追加。":"已返回平移选择。");
    },
    wrap:()=>perform(async()=>{
      const data=await api("wrap",{snapshot,selected:[...selection]});
      accept(data.snapshot);changed();choose(data.selected);fit();
      message("已封装为循环。");
    }),
    pack:()=>{
      const selectedNodes=[...selection];
      const form=el("form","form-stack"),titleInput=el("input"),label=el("label","","模块名称");
      titleInput.maxLength=120;titleInput.required=true;label.append(titleInput);
      const feedback=el("p","workflow-error");
      form.append(label,el("p","secondary-text","将保存 "+selectedNodes.length+" 个步骤，以及用到的槽位、参数和参考图。"),
        el("button","primary-link","保存为模块"),feedback);
      const copy=uid();
      form.addEventListener("submit",event=>{
        event.preventDefault();
        void perform(async()=>{
          try {
            const data=await api("pack",{snapshot,selected:selectedNodes,title:titleInput.value,id:copy});
            const result=el("a","text-button","打开新模块");
            result.href=data.location;result.target="_blank";result.rel="noopener";
            showDialog("模块已保存",result);
            message("已封装并保存模块。");
          } catch(error) {feedback.textContent=error.message;throw error;}
        });
      });
      showDialog("封装 "+selectedNodes.length+" 个节点为模块",form);
    },
    insert:()=>moduleDialog(),
    run:()=>perform(async()=>{
      const {report}=await api("check",{snapshot});
      if (report.issues.length) {showReport(report);return;}
      trialDialog();
    },"正在检查流程…"),
    recent:()=>perform(async()=>{
      const {runs}=await api("state");
      if (!runs.length) {message("这个流程暂无运行记录。");return;}
      if (runs[0].revision!==revision) {
        location.assign(base+"?version="+runs[0].revision+"&run="+runs[0].id);
        return;
      }
      beginRun("/workspace/workflow-runs/"+runs[0].id+"/");
      choose(null);
    }),
    single:()=>perform(async()=>{
      const authorize=settings.image_mode!=="remote"||window.confirm("单节点试运行可能产生真实图片费用。继续？");
      if (!authorize) return;
      const result=await api("run",{id:uid(),revision,single:selected,inner:selectedInner,authorize});
      beginRun(result.location);
    },"正在检查前置产物…"),
    "run-history":()=>perform(async()=>{
      const {runs}=await api("state");
      const list=el("div","wf-history");
      for (const run of runs) {
        const link=el("a","text-button","v"+run.revision+" · "+run.products+" 个产品 · "+run.created_at+" UTC");
        link.href="/workspace/workflow-runs/"+run.id+"/";
        list.append(link);
      }
      if (!runs.length) list.append(el("p","empty-copy","此流程还没有试运行。"));
      showDialog("试运行记录",list);
    }),
    arrange:()=>perform(async()=>{
      const {report}=await api("check",{snapshot});
      const columns={};
      for (const id of report.order) {
        const item=node(id), col=report.depth[id];
        const row=columns[col]||85;
        item.x=100+col*280;
        item.y=row;
        columns[col]=row+Math.max(170,(allCards.get(id)?.offsetHeight||130)+48);
      }
      changed(true);fit();
      message("已按执行依赖自动整理。");
    },"正在计算执行顺序…"),
    check:()=>perform(async()=>{
      const {report}=await api("check",{snapshot});
      showReport(report);
      message(report.issues.length?"试运行已阻止，请检查缺失项。":"结构校验通过。",Boolean(report.issues.length));
    },"正在检查流程…"),
    history:()=>perform(async()=>{
      const {versions}=await api("history");
      const list=el("div","wf-history");
      const changeType={saved:"保存",restored:"恢复",cloned:"复制",rules:"规则草稿",model:"模型草稿"};
      for (const entry of versions) {
        const row=el("article","wf-setting-card");
        const link=el("a","text-button","查看 v"+entry.revision);
        link.href=base+"?version="+entry.revision;
        row.append(el("strong","","v"+entry.revision+" · "+(changeType[entry.source]||"保存")),
          el("p","secondary-text",entry.created_at+" UTC"),link);
        if (!preview && entry.revision!==revision) row.append(button("恢复为新版本",async()=>{
          if (!window.confirm("恢复此版本并保存为新版本？未保存的修改将丢弃。")) return;
          await perform(async()=>{
            const data=await api("restore",{revision,target:entry.revision});
            revision=data.revision; source=undefined;
            accept(data.snapshot,data.references);
            changes(false);
            dialog.close();choose(graph.nodes[0].id);fit();
            message("已恢复历史定义并创建 v"+revision+"。");
          },"正在恢复…");
        }));
        list.append(row);
      }
      if (!versions.length) list.append(el("p","empty-copy","保存流程后将在此记录版本。"));
      showDialog("版本历史",list);
      message("已加载版本历史。");
    }),
    draft:()=>{
      const form=el("form","form-stack");
      const label=el("label","","描述你想要的流程");
      const input=el("textarea");
      const feedback=el("p","secondary-text");
      feedback.setAttribute("role","status");
      input.rows=4;input.required=true;input.maxLength=2400;
      input.placeholder="把产品图缩放到 1080 宽，加白色留边，再在右下角放 Logo";
      label.append(input);form.append(label);
      const selector=el("select");
      const engines=settings.has_model ? {model:"使用文案模型",rules:"使用规则"} : {rules:"使用规则"};
      optionList(selector,engines,settings.has_model?"model":"rules");
      const mode=el("label","","生成方式");mode.append(selector);form.append(mode);
      const guidance=el("p","secondary-text",settings.has_model?
        "选模型会把本次描述发给文案服务并可能产生费用。":"当前未配置文案模型，将在本机使用规则生成。");
      const submit=el("button","primary-link","生成可编辑草稿");
      form.append(guidance,submit,feedback);
      form.addEventListener("submit",async event=>{
        event.preventDefault();
        if (busy) return;
        if ((graph.nodes.length>1 || graph.slots.length>1 || graph.params.length || graph.references.length) &&
            !window.confirm("用新草稿替换当前画布定义？已保存版本仍保留。")) return;
        feedback.textContent="正在生成草稿…";
        submit.disabled=true;
        await perform(async()=>{
          try {
            const data=await api("draft",{description:input.value,engine:selector.value});
            snapshot.graph=graph=data.graph;
            source=selector.value;
            changed();
            dialog.close();
            choose(graph.nodes[0].id);fit();
            message(data.source+" · 请检查、编辑，再手动保存。");
          } catch (error) { feedback.textContent=error.message; submit.disabled=false; throw error; }
        },"正在生成草稿…");
      });
      showDialog("一句话草稿",form);
    },
    reload:()=>void load(),
  };

  designer.addEventListener("click",event=>{
    const key=event.target.closest("[data-wf-action]")?.dataset.wfAction;
    if (key && actions[key]) void actions[key]();
  });
  find("[data-wf-return]").addEventListener("click",event=>{
    if (!dirty) return;
    if (window.confirm("有未保存的改动。确认离开设计页？")) changes(false);
    else event.preventDefault();
  });
  title.addEventListener("input",()=>{snapshot.title=title.value;changed();});
  project.addEventListener("change",()=>{snapshot.project_id=Number(project.value);changed();});
  addType.addEventListener("change",()=>lock(busy));
  document.addEventListener("keydown",event=>{
    if (!graph || busy || dialog.open || event.target.closest?.("input,select,textarea,[contenteditable]")) return;
    if ((event.key==="Delete" || event.key==="Backspace") && !preview && (selectedEdge || selected && node(selected)?.type!=="start")) {
      event.preventDefault();erase();
    } else if (event.key==="Escape") {
      wireSource=wirePoint=null;choose(null);
    } else if (event.key==="Home") {
      event.preventDefault();fit();
    }
  });

  async function load() {
    message("正在加载流程定义…");
    find('[data-wf-action="reload"]').hidden=true;
    await perform(async()=>{
      const data=await api("state",undefined,preview?"?version="+preview:"");
      Object.assign(settings,data);
      revision=data.revision;
      accept(data.snapshot,data.references);
      renderRules();
      optionList(addType,{"":"选择类型",...Object.fromEntries(Object.entries(settings.types)
        .filter(([name])=>name!=="start").map(([name,type])=>[name,type.label]))},"");
      changes(false);
      choose(graph.nodes[0].id);fit();
      message(preview?"正在查看历史版本。":data.enabled?"流程已加载。":"流程已停用，可查看或修订，启用后才能发起运行。");
    });
    if (!graph) find('[data-wf-action="reload"]').hidden=false;
  }
  void load();
  if (runKey) window.addEventListener("load",async()=>{
    for(let tries=0;!graph&&tries<30;tries++) await new Promise(resolve=>setTimeout(resolve,100));
    if (graph) void watchExecution();
  });
}
