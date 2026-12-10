"use strict";

(() => {
  const editor = document.querySelector("[data-canvas-editor]");
  if (!editor) return;
  const viewport = editor.querySelector("[data-viewport]");
  const world = editor.querySelector("[data-world]");
  const overlays = editor.querySelector("[data-overlays]");
  const layers = editor.querySelector("[data-layers]");
  const properties = editor.querySelector("[data-properties]");
  const status = editor.querySelector("[data-editor-status]");
  const mini = editor.querySelector(".canvas-minimap canvas");
  const miniContext = mini.getContext("2d");
  const zoomInput = editor.querySelector("[data-zoom]");
  const arrangeInput = editor.querySelector("[data-arrange]");
  const nameDialog = editor.querySelector("[data-name-dialog]");
  const exportDialog = editor.querySelector("[data-export-dialog]");
  const imageTextDialog = editor.querySelector("[data-image-text-dialog]");
  const bulkDialog = editor.querySelector("[data-bulk-dialog]");
  const layerTools = window.frameLayers;
  const canvasId = editor.dataset.canvasEditor;
  const projectId = editor.dataset.projectId;
  const endpoint = `/workspace/sketches/${canvasId}/editor/`;
  const storageKey = `frame.view.${editor.dataset.canvasOwner}.${canvasId}`;
  const pageContext = document.querySelector('meta[name="frame-context"]').content;
  const labels = {image: "图片", text: "文字", group: "分组", frame: "画框", ...layerTools.types};
  const imageSizeInput = editor.querySelector("[data-image-size]");
  const quick = document.createElement("div");
  quick.className = "canvas-quick-properties";
  quick.hidden = true;
  quick.setAttribute("aria-label","快捷图层样式");
  viewport.append(quick);
  const network = new AbortController();
  const minimumZoom = .0000001;
  const nodes = new Map();
  const thumbnails = new Map();
  let scene = null;
  let items = {};
  let selected = new Set();
  let view = {x: 80, y: 64, scale: 1};
  let miniHidden = false;
  let hasView = false;
  let tool = "select";
  let space = false;
  let gesture = null;
  let mapGesture = null;
  let mapProjection = null;
  let exportDraft = null;
  let exporting = false;
  const queuedHistory = [];
  let busy = false;
  let failed = false;
  let pendingPaint = 0;
  let pendingMapPaint = 0;

  try {
    const previous = JSON.parse(localStorage.getItem(storageKey));
    if (previous) {
      if (["x", "y", "scale"].every(key => Number.isFinite(previous.view?.[key])) &&
          previous.view.scale >= minimumZoom && previous.view.scale <= 4) {
        view = previous.view;
        hasView = true;
      }
      miniHidden = previous.miniHidden === true;
    }
  } catch {
    // The editor also works when local view preferences are unavailable.
  }

  function rememberView() {
    try { localStorage.setItem(storageKey, JSON.stringify({view, miniHidden})); } catch {}
  }

  const rectangle = (x, y, w, h) => ({x, y, w, h});
  const edge = box => box.x + box.w;
  const foot = box => box.y + box.h;
  const middleX = box => box.x + box.w / 2;
  const middleY = box => box.y + box.h / 2;
  const isContainer = item => item?.kind === "group" || item?.kind === "frame";
  const intersection = (a, b) => edge(a) >= b.x && edge(b) >= a.x && foot(a) >= b.y && foot(b) >= a.y;

  function union(boxes) {
    if (!boxes.length) return null;
    const x = Math.min(...boxes.map(box => box.x));
    const y = Math.min(...boxes.map(box => box.y));
    return rectangle(x, y, Math.max(...boxes.map(edge)) - x, Math.max(...boxes.map(foot)) - y);
  }

  function members(id, source = items) {
    return Object.keys(source).filter(key => source[key].group === id);
  }

  function connectionFor(item,source=items) {
    if (item.kind!=="arrow" || !item.from_image) return null;
    const a=source[item.from_image],b=source[item.to_image];
    if (!a || !b || a.hidden || b.hidden || source[a.group]?.collapsed || source[b.group]?.collapsed) return null;
    const dx=middleX(b)-middleX(a),dy=middleY(b)-middleY(a);
    if (!dx && !dy) return null;
    const fraction=item=>Math.min(dx?item.w/(2*Math.abs(dx)):Infinity,dy?item.h/(2*Math.abs(dy)):Infinity);
    const first=Math.min(.49,fraction(a)),last=Math.min(.49,fraction(b));
    const start={x:middleX(a)+dx*first,y:middleY(a)+dy*first};
    const end={x:middleX(b)-dx*last,y:middleY(b)-dy*last};
    return {start,end,length:Math.hypot(end.x-start.x,end.y-start.y),angle:Math.atan2(dy,dx)};
  }

  function boxFor(id, source = items) {
    const item = source[id];
    if (item.kind === "group") return union(members(id, source).map(key => source[key])) || item;
    const line=connectionFor(item,source);
    if (line) return rectangle(Math.min(line.start.x,line.end.x)-12,Math.min(line.start.y,line.end.y)-12,
                               Math.abs(line.end.x-line.start.x)+24,Math.abs(line.end.y-line.start.y)+24);
    return item;
  }

  function isVisible(id, source = items) {
    const item = source[id];
    const parent = source[item.group];
    if (item.hidden || parent?.hidden || parent?.collapsed) return false;
    if (item.kind==="arrow" && item.from_image && !connectionFor(item,source)) return false;
    return item.kind !== "group" || members(id, source).some(key => !source[key].hidden);
  }

  function visibleRoots(source = items) {
    return Object.keys(source).filter(key => !source[key].group && isVisible(key, source));
  }

  function expanded(keys, source = items) {
    return [...new Set([...keys].flatMap(id => isContainer(source[id]) ? [id, ...members(id, source)] : [id]))];
  }

  function activeSelection(source = items) {
    return [...selected].filter(id => source[id] && isVisible(id, source))
      .filter(id => !selected.has(source[id].group));
  }

  function movable(keys, source = items) {
    return expanded(keys, source).every(id => source[id] && !source[id].locked && !source[source[id].group]?.locked);
  }

  function coordinates(event) {
    const bounds = viewport.getBoundingClientRect();
    return {x: event.clientX - bounds.left, y: event.clientY - bounds.top};
  }

  function toWorld(point) {
    return {x: (point.x - view.x) / view.scale, y: (point.y - view.y) / view.scale};
  }

  function toScreen(box) {
    return rectangle(box.x * view.scale + view.x, box.y * view.scale + view.y,
                     box.w * view.scale, box.h * view.scale);
  }

  function imageGeometry(item,size) {
    const ratio = Math.max(80,Math.min(1600,size))/ Math.max(item.w,item.h);
    return {w:item.w*ratio,h:item.h*ratio};
  }

  function setImageSize(size) {
    const [id] = selected;
    const item = items[id];
    if (selected.size===1 && item?.kind==="image" && movable([id]) && Number.isFinite(size)) {
      return edit({[id]:{...item,...imageGeometry(item,size)}});
    }
  }
  imageSizeInput.addEventListener("change",()=>setImageSize(imageSizeInput.valueAsNumber));

  function showStatus(message, error = false) {
    status.textContent = message;
    status.classList.toggle("canvas-error", error);
  }

  function objectElement(id, item) {
    const element = document.createElement("div");
    element.className = `canvas-object canvas-${item.kind}`;
    element.dataset.object = id;
    if (item.kind === "image" || item.kind === "logo") {
      const img = document.createElement("img");
      img.dataset.source = item.kind==="image" ? `/workspace/artworks/${id}/thumb/` : `${endpoint}logo/?id=${id}`;
      img.decoding = "async";
      img.loading = "lazy";
      img.draggable = false;
      img.addEventListener("load", () => {
        if (!pendingMapPaint) pendingMapPaint = requestAnimationFrame(()=>{
          pendingMapPaint = 0;
          renderMinimap();
        });
      });
      img.addEventListener("error", () => { element.classList.add("canvas-image-error"); });
      element.append(img);
      thumbnails.set(id, img);
    } else {
      const name = document.createElement("span");
      element.append(name);
    }
    world.append(element);
    nodes.set(id, element);
    return element;
  }

  function place(element, box) {
    element.style.left = `${box.x}px`;
    element.style.top = `${box.y}px`;
    element.style.width = `${box.w}px`;
    element.style.height = `${box.h}px`;
  }

  function drawObjects() {
    for (const [id, node] of nodes) {
      if (!items[id]) {
        node.remove();
        nodes.delete(id);
        thumbnails.delete(id);
      }
    }
    const visibleBounds = viewportBounds();
    const padding = 180/view.scale;
    const extended = rectangle(visibleBounds.x-padding,visibleBounds.y-padding,visibleBounds.w+2*padding,visibleBounds.h+2*padding);
    const ranks = Object.keys(items).sort((a, b) => items[a].z - items[b].z);
    ranks.forEach((id, index) => {
      const item = items[id];
      const box = boxFor(id);
      if (!isVisible(id) || !intersection(extended,box)) {
        nodes.get(id)?.remove();
        nodes.delete(id);
        thumbnails.delete(id);
        return;
      }
      const node = nodes.get(id) || objectElement(id,item);
      place(node, item.collapsed ? rectangle(box.x, box.y, box.w, Math.min(box.h, 36)) : box);
      const line=connectionFor(item);
      if (line) {
        place(node,rectangle(line.start.x,line.start.y-10,line.length,20));
        node.style.transformOrigin="0 50%";
        node.style.transform=`rotate(${line.angle}rad)`;
      } else node.style.transform="";
      node.title = item.name;
      node.style.zIndex = isContainer(item) ? (item.collapsed ? ranks.length + index + 1 : 1) : index + 2;
      node.classList.toggle("is-selected", selected.has(id));
      node.classList.toggle("is-collapsed", !!item.collapsed);
      if (item.kind === "image" || item.kind === "logo") {
        node.firstChild.alt = item.name;
        const displayEdge=Math.max(item.w,item.h)*view.scale;
        if (displayEdge>=16 && !node.firstChild.hasAttribute("src")) node.firstChild.src=node.firstChild.dataset.source;
        node.style.opacity = item.opacity ?? 1;
        let layer = node.querySelector("canvas");
        if (item.image_text?.length && displayEdge>=28) {
          if (!layer) {
            layer = document.createElement("canvas");
            layer.className = "canvas-image-text";
            node.append(layer);
          }
          const density=Math.min(1200,Math.max(64,Math.ceil(displayEdge/96)*96));
          const revision = density+JSON.stringify(item.image_text);
          if (revision!==layer.dataset.textVersion) {
            layerTools.renderTextCanvas(layer,item,item.image_text,density);
            layer.dataset.textVersion=revision;
          }
        } else layer?.remove();
      } else if (isContainer(item)) node.firstChild.textContent = item.collapsed ? `${item.name} · 已折叠` : item.name;
      else {
        node.firstChild.textContent = item.text;
        node.style.setProperty("--layer-color",item.color || layerTools.palette[item.kind] || "#191c20");
        node.style.fontFamily = layerTools.font(item.font);
        node.style.fontSize = `${item.font_size||28}px`;
        node.style.opacity = item.opacity ?? 1;
      }
    });
  }

  function drawOverlays() {
    overlays.replaceChildren();
    const active = activeSelection();
    if (active.length) {
      const bounds = toScreen(union(active.map(id => boxFor(id))));
      const border = document.createElement("div");
      border.className = "canvas-selection";
      place(border, bounds);
      if (movable(active) && !active.some(id => items[id].collapsed || connectionFor(items[id]))) {
        const leaf = active.length===1 && !isContainer(items[active[0]]) && items[active[0]].kind!=="image";
        for (const direction of leaf ? ["nw","n","ne","e","se","s","sw","w"] : ["se"]) {
          const handle = document.createElement("button");
          handle.type = "button";
          handle.className = "canvas-scale-handle";
          handle.setAttribute("aria-label",leaf ? `缩放手柄 ${direction}` : "等比例缩放选中对象");
          handle.dataset.resize = direction;
          border.append(handle);
        }
      }
      overlays.append(border);
    }
    if (gesture?.type === "box" && gesture.started) {
      const box = document.createElement("div");
      box.className = "canvas-marquee";
      place(box, gesture.marquee);
      overlays.append(box);
    }
    for (const [axis, value] of Object.entries(gesture?.guides || {})) {
      const guide = document.createElement("div");
      guide.className = `canvas-guide canvas-guide-${axis}`;
      if (axis === "x") guide.style.left = `${view.x + value * view.scale}px`;
      else guide.style.top = `${view.y + value * view.scale}px`;
      overlays.append(guide);
    }
  }

  function viewportBounds() {
    return rectangle(-view.x / view.scale, -view.y / view.scale,
                     viewport.clientWidth / view.scale, viewport.clientHeight / view.scale);
  }

  function imageBounds() {
    const ids = Object.keys(items).filter(id => items[id].kind !== "group");
    return ids.map(id => boxFor(id));
  }

  function renderMinimap() {
    const toggle = editor.querySelector('[data-action="minimap"]');
    toggle.textContent = miniHidden ? "展开小地图" : "收起小地图";
    toggle.setAttribute("aria-expanded", String(!miniHidden));
    mini.hidden = miniHidden;
    if (miniHidden || !viewport.clientWidth || !viewport.clientHeight) return;
    const extent = union([...imageBounds(), viewportBounds()]);
    const pad = 7;
    const scale = Math.min((mini.width - pad * 2) / Math.max(extent.w, 1),
                           (mini.height - pad * 2) / Math.max(extent.h, 1));
    mapProjection = mapGesture?.projection || {
      x: (mini.width - extent.w * scale) / 2 - extent.x * scale,
      y: (mini.height - extent.h * scale) / 2 - extent.y * scale,
      scale,
    };
    const projection = mapProjection;
    function mapped(box) {
      return rectangle(projection.x + box.x * projection.scale, projection.y + box.y * projection.scale,
                       box.w * projection.scale, box.h * projection.scale);
    }
    miniContext.fillStyle = "#f4f1e9";
    miniContext.fillRect(0, 0, mini.width, mini.height);
    for (const [id, item] of Object.entries(items)) {
      if (item.kind === "group") continue;
      const {x, y, w, h} = mapped(item);
      const img = thumbnails.get(id);
      if (img?.complete && img.naturalWidth) miniContext.drawImage(img, x, y, w, h);
      else if (item.kind === "frame") {
        miniContext.strokeStyle = "#aa8b70";
        miniContext.lineWidth = 1;
        miniContext.strokeRect(x,y,w,h);
      }
      else {
        miniContext.fillStyle = "#857866";
        miniContext.fillRect(x, y, Math.max(1, w), Math.max(1, h));
      }
    }
    const {x, y, w, h} = mapped(viewportBounds());
    mini.dataset.viewX = String(x);
    mini.dataset.viewY = String(y);
    mini.dataset.viewWidth = String(w);
    mini.dataset.viewHeight = String(h);
    miniContext.fillStyle = "rgba(159,67,44,.12)";
    miniContext.fillRect(x, y, w, h);
    miniContext.strokeStyle = "#9f432c";
    miniContext.lineWidth = 1.5;
    miniContext.strokeRect(x, y, w, h);
  }

  function renderView() {
    drawObjects();
    world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.scale})`;
    viewport.style.backgroundPosition = `${view.x % 20}px ${view.y % 20}px`;
    viewport.dataset.mode = space ? "pan" : tool;
    viewport.dataset.zoom = String(view.scale);
    const exact = [...zoomInput.options].find(option => Number(option.value) === view.scale);
    const percent = Math.round(view.scale * 1000) / 10;
    zoomInput.querySelector('[value="custom"]').textContent = percent ? `${percent}%` : "<0.1%";
    zoomInput.value = exact ? exact.value : "custom";
    drawOverlays();
    const [id] = selected;
    quick.hidden = selected.size!==1 || !id || !(items[id]?.kind in layerTools.types || items[id]?.kind==="text") ||
                   !isVisible(id) || !!gesture;
    if (!quick.hidden) {
      const box = toScreen(boxFor(id));
      quick.style.left = `${Math.max(6,Math.min(viewport.clientWidth-quick.offsetWidth-6,box.x))}px`;
      quick.style.top = `${Math.max(6,Math.min(viewport.clientHeight-quick.offsetHeight-6,box.y+box.h+12))}px`;
    }
    renderMinimap();
  }

  function repaint() {
    if (!pendingPaint) pendingPaint=requestAnimationFrame(()=>{
      pendingPaint=0;
      renderView();
    });
  }

  function addTextNode(container, tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    container.append(element);
    return element;
  }

  function actionButton(content, label, action) {
    const button = addTextNode(content, "button", label);
    button.type = "button";
    button.dataset.action = action;
    return button;
  }

  function renderPanel() {
    layers.replaceChildren();
    const order = Object.keys(items).reverse().sort((a,b) => items[b].z - items[a].z);
    if (!order.length) addTextNode(layers, "p", "暂无图层");
    for (const id of order) {
      const item = items[id];
      const button = addTextNode(layers, "button", `${labels[item.kind]} · ${item.name || "未命名"}`);
      button.type = "button";
      button.dataset.layer = id;
      button.classList.toggle("canvas-layer-child", !!item.group);
      button.setAttribute("aria-pressed", String(selected.has(id)));
      button.classList.toggle("canvas-layer-hidden", item.hidden);
    }
    editor.querySelector("[data-selection-count]").textContent = `已选 ${selected.size}`;
    properties.replaceChildren();
    quick.replaceChildren();
    if (scene) {
      try {
        sessionStorage.setItem(`frame.bulk.${projectId}`,JSON.stringify({canvasId,selected:[...selected]}));
      } catch {}
    }
    if (selected.size !== 1) return;
    const [id] = selected;
    const item = items[id];
    if (!item) return;
    const box = boxFor(id);
    const round = number => Math.round(number * 100) / 100;
    addTextNode(properties, "p", `X ${round(box.x)} · Y ${round(box.y)}`);
    addTextNode(properties, "p", `${round(box.w)} × ${round(box.h)}`);
    const name = layerTools.input(properties,"图层名称",item.name,{maxLength:120});
    const detailed = layerTools.input(properties,"图层宽度",Math.round(box.w),{type:"number",min:1,max:100000000});
    const height = layerTools.input(properties,"图层高度",Math.round(box.h),{type:"number",min:1,max:100000000});
    let text = null;
    if (["text","note","annotation"].includes(item.kind)) {
      const textLabel = addTextNode(properties, "label", "文字内容");
      text = document.createElement("textarea");
      text.rows = 4;
      text.maxLength = 4000;
      text.value = item.text;
      text.setAttribute("aria-label","文字内容");
      textLabel.append(text);
    }
    const controls = !isContainer(item) && item.kind!=="image" ? layerTools.fontControls(properties,item,()=>{}) : null;
    const arrow = {};
    if (item.kind==="arrow") {
      const options={"":"自由箭头",...Object.fromEntries(Object.entries(items)
        .filter(([,image])=>image.kind==="image").map(([key,image])=>[key,image.name]))};
      arrow.from=layerTools.input(properties,"连线起点",item.from_image||"",{tag:"select",options});
      arrow.to=layerTools.input(properties,"连线终点",item.to_image||"",{tag:"select",options});
    }
    if (controls) {
      layerTools.fontControls(quick,item,(field,value)=>{
        if (movable([id]) && (typeof value!=="number" || Number.isFinite(value))) edit({[id]:{...items[id],[field]:value}});
      });
    }
    const store = actionButton(properties,"保存更多属性","save-properties");
    store.addEventListener("click",()=>{
      if (!movable([id]) || ![detailed,height,...Object.values(controls||{})].every(control=>control.reportValidity())) return;
      let update = {...item,name:name.value};
      if (text) update.text=text.value;
      if (controls) update={...update,font:controls.picker.value,font_size:controls.size.valueAsNumber,
        color:controls.color.value,opacity:controls.opacity.valueAsNumber/100};
      if (arrow.from) update={...update,from_image:arrow.from.value,to_image:arrow.to.value};
      if (item.kind==="image") {
        const requested = detailed.valueAsNumber* Math.max(item.w,item.h)/item.w;
        if (Math.abs(detailed.valueAsNumber-Math.round(box.w))>.1) update = {...update,...imageGeometry(item,requested)};
      } else if (!isContainer(item)) {
        update.w=detailed.valueAsNumber;
        update.h=height.valueAsNumber;
      }
      edit({[id]:update});
    });
    if (isContainer(item)) detailed.disabled=height.disabled=true;
    if (item.kind==="image") height.disabled=true;
    const actions = document.createElement("div");
    actions.className = "canvas-tool-group";
    properties.append(actions);
    actionButton(actions, item.hidden ? "显示" : "隐藏", "hide");
    actionButton(actions, item.locked ? "解锁" : "锁定", "lock");
    actionButton(actions, "置前", "front");
    actionButton(actions, "置后", "back");
    if (item.kind === "annotation") {
      const images = Object.entries(items).filter(([,image])=>image.kind==="image");
      if (images.length) {
        const targetOptions = Object.fromEntries(images.map(([key,image])=>[key,image.name]));
        const target = images.find(([,image])=>intersection(item,image))?.[0] || images[0][0];
        const picker = layerTools.input(properties,"标注目标图",target,{tag:"select",options:targetOptions});
        const send = actionButton(actions,"发送标注到聊天","send-annotation");
        send.addEventListener("click", ()=> sendAnnotation(item,picker.value));
      }
    }
    if (item.kind === "frame") {
      actionButton(actions, item.collapsed ? "展开画框" : "折叠画框", "collapse");
      actionButton(actions, "导出画框", "export");
    }
  }

  function syncControls() {
    const available = !!scene && !busy && !failed;
    const active = activeSelection();
    const sourceImages = expanded(selected).filter(id => items[id]?.kind === "image");
    const single = selected.size === 1 ? items[[...selected][0]] : null;
    const state = {
      undo: scene?.undo, redo: scene?.redo, all: visibleRoots().length,
      group: active.length > 0, frame: active.length > 0, ungroup: isContainer(single),
      text: true, delete: selected.size&&movable([...selected]), zip: sourceImages.length,
      "image-smaller": single?.kind==="image"&&movable([...selected]), "image-larger": single?.kind==="image"&&movable([...selected]),
      "image-reset": single?.kind==="image"&&movable([...selected]), "image-text": single?.kind==="image"&&movable([...selected]),
      "local-edit": single?.kind==="image",
      "image-download":single?.kind==="image", bulk:sourceImages.length>=2,
    };
    for (const [action, enabled] of Object.entries(state)) {
      editor.querySelector(`[data-action="${action}"]`).disabled = !available || !enabled;
    }
    arrangeInput.disabled = !available || active.length < 2;
    imageSizeInput.value = single?.kind==="image" ? Math.round(Math.max(single.w,single.h)) : "";
    imageSizeInput.disabled = !available || !state["image-reset"];
    editor.querySelector('[data-action="image-reset"]').textContent = single?.kind==="image" ?
      `${Math.round(Math.max(single.w,single.h)/3.2)}%` : "100%";
    const locked = !!single && !movable([...selected]);
    for (const control of [...properties.querySelectorAll("button,input,textarea,select"),...quick.querySelectorAll("input,select")]) {
      control.disabled = !available || (locked && !["lock","export","send-annotation"].includes(control.dataset.action)) ||
        (single?.kind==="image" && control.type==="number" && control.parentElement.textContent==="图层高度") ||
        (isContainer(single)&&control.type==="number");
    }
    editor.querySelector('[data-action="select"]').setAttribute("aria-pressed", String(tool === "select"));
    editor.querySelector('[data-action="pan"]').setAttribute("aria-pressed", String(tool === "pan"));
    editor.querySelector('[data-action="reload"]').hidden = !failed;
  }

  function render() {
    renderPanel();
    renderView();
    syncControls();
  }

  function useScene(next) {
    scene = next;
    items = next.items;
    selected = next.selected ? new Set([next.selected]) : new Set([...selected].filter(id => items[id]));
    render();
  }

  async function api(action, data, signal) {
    const options = data ? {method: "POST", headers: {"Content-Type": "application/json"},
                            body: JSON.stringify({page_context: pageContext, ...data})} : {};
    const response = await fetch(endpoint + action, {...options, signal:signal||network.signal, cache: "no-store"});
    if (response.redirected) {
      location.replace(response.url);
      throw new Error("请重新登录。");
    }
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const error = new Error(data.error || "画布暂时不可用，请重新加载。");
      error.status = response.status;
      throw error;
    }
    return action === "zip/" ? response.blob() : response.json();
  }

  async function load(visit = false) {
    if (busy) return;
    busy = true;
    syncControls();
    try {
      const next = await api("state/", visit ? {operation: "visit"} : null);
      const first = !scene;
      failed = false;
      useScene(next);
      if (first && !hasView) fit();
      showStatus("画布已打开");
    } catch (error) {
      failed = true;
      showStatus(error.message, true);
    } finally {
      busy = false;
      syncControls();
      resumeHistory();
    }
  }

  async function save(command) {
    if (!scene || busy || failed) return;
    busy = true;
    syncControls();
    showStatus("正在保存…");
    try {
      useScene(await api("state/", {revision: scene.revision, ...command}));
      showStatus("已保存");
      return true;
    } catch (error) {
      useScene(scene);
      failed = !error.status || error.status >= 500 ||
               (error.status === 409 && error.message.includes("其他页面更新"));
      showStatus(error.message, true);
      return false;
    } finally {
      busy = false;
      syncControls();
      resumeHistory();
    }
  }

  function resumeHistory() {
    if (failed) queuedHistory.length = 0;
    if (!busy && queuedHistory.length) void save({operation: queuedHistory.shift()});
  }

  function edit(changes, remove = []) {
    const updated = Object.fromEntries(Object.entries(changes).filter(([id, value]) =>
      JSON.stringify(scene.items[id] || null) !== JSON.stringify(value)));
    if (Object.keys(updated).length || remove.length) return save({operation: "edit", changes: updated, remove});
    return Promise.resolve(true);
  }

  function centerAt(point) {
    view.x = viewport.clientWidth / 2 - point.x * view.scale;
    view.y = viewport.clientHeight / 2 - point.y * view.scale;
    renderView();
    rememberView();
  }

  function changeZoom(target, anchor = {x: viewport.clientWidth / 2, y: viewport.clientHeight / 2}) {
    const worldPoint = toWorld(anchor);
    view.scale = Math.max(minimumZoom, Math.min(4, target));
    view.x = anchor.x - worldPoint.x * view.scale;
    view.y = anchor.y - worldPoint.y * view.scale;
    renderView();
    rememberView();
  }

  function fit() {
    const bounds = union(imageBounds());
    if (!bounds) {
      view = {x: 80, y: 64, scale: 1};
      renderView();
      rememberView();
      return;
    }
    view.scale = Math.max(minimumZoom, Math.min(1.5, (viewport.clientWidth - 100) / Math.max(bounds.w, 1),
                                     (viewport.clientHeight - 100) / Math.max(bounds.h, 1)));
    centerAt({x: middleX(bounds), y: middleY(bounds)});
  }

  function translate(ids, source, dx, dy) {
    return Object.fromEntries(expanded(ids,source).map(id =>
      [id, {...source[id], x: source[id].x + dx, y: source[id].y + dy}]));
  }

  function nearest(values, candidates, threshold) {
    let best = null;
    for (const source of values) {
      for (const target of candidates) {
        const delta = target - source;
        if (Math.abs(delta) <= threshold && (!best || Math.abs(delta) < Math.abs(best.delta))) best = {delta, target};
      }
    }
    return best;
  }

  function snap(drag, dx, dy) {
    const bounds = drag.bounds;
    const shifted = rectangle(bounds.x + dx, bounds.y + dy, bounds.w, bounds.h);
    const others = drag.others;
    const x = nearest([shifted.x,middleX(shifted),edge(shifted)], others.flatMap(box => [box.x,middleX(box),edge(box)]), 6/view.scale);
    const y = nearest([shifted.y,middleY(shifted),foot(shifted)], others.flatMap(box => [box.y,middleY(box),foot(box)]), 6/view.scale);
    drag.guides = {};
    if (x) drag.guides.x = x.target;
    if (y) drag.guides.y = y.target;
    return [dx + (x?.delta || 0), dy + (y?.delta || 0)];
  }

  viewport.addEventListener("pointerdown", event => {
    if (event.target.closest(".canvas-zoom,.canvas-minimap,.canvas-quick-properties") || (event.button !== 0 && event.button !== 1)) return;
    if (!scene || gesture) return;
    const start = coordinates(event);
    const id = event.target.closest("[data-object]")?.dataset.object;
    if (event.button === 1 || tool === "pan" || space) {
      gesture = {type: "pan", start, origin: {...view}};
    } else if (busy || failed) return;
    else if (event.target.closest("[data-resize]")) {
      const targets = activeSelection();
      gesture = {type: "resize", start, targets, initial: items, bounds: union(targets.map(key => boxFor(key))),
                 direction:event.target.closest("[data-resize]").dataset.resize,
                 independent:targets.length===1 && !isContainer(items[targets[0]]) && items[targets[0]].kind!=="image"};
    } else if (id) {
      const target = items[id].group && !event.altKey ? items[id].group : id;
      if (event.shiftKey) {
        if (selected.has(target)) selected.delete(target);
        else selected.add(target);
      } else if (!selected.has(target)) selected = new Set([target]);
      const targets = activeSelection();
      if (targets.length && movable(targets) && selected.has(target)) {
        const targetIds = new Set(expanded(targets));
        const others = visibleRoots().filter(key => !targetIds.has(key) &&
          !members(key).some(child => targetIds.has(child))).map(key => boxFor(key));
        gesture = {type: "move", start, initial: items, targets, bounds: union(targets.map(key => boxFor(key))), others};
      }
      render();
    } else {
      gesture = {type: "box", start, prior: event.shiftKey ? new Set(selected) : new Set()};
      selected = new Set(gesture.prior);
      render();
    }
    if (gesture) {
      gesture.pointer = event.pointerId;
      viewport.setPointerCapture(event.pointerId);
      viewport.focus({preventScroll: true});
      event.preventDefault();
    }
  });

  viewport.addEventListener("pointermove", event => {
    if (!gesture || event.pointerId !== gesture.pointer) return;
    const point = coordinates(event);
    const dx = point.x - gesture.start.x;
    const dy = point.y - gesture.start.y;
    if (!gesture.started && Math.hypot(dx, dy) < 3) return;
    gesture.started = true;
    if (gesture.type === "pan") {
      view.x = gesture.origin.x + dx;
      view.y = gesture.origin.y + dy;
    } else if (gesture.type === "box") {
      const bounds = rectangle(Math.min(point.x,gesture.start.x), Math.min(point.y,gesture.start.y), Math.abs(dx), Math.abs(dy));
      gesture.marquee = bounds;
      const topLeft = toWorld(bounds);
      const worldBounds = rectangle(topLeft.x,topLeft.y,bounds.w/view.scale,bounds.h/view.scale);
      selected = new Set([...gesture.prior, ...visibleRoots().filter(id => intersection(worldBounds,boxFor(id)))]);
    } else if (gesture.type === "move") {
      const [x, y] = snap(gesture, dx/view.scale, dy/view.scale);
      gesture.changes = translate(gesture.targets, gesture.initial, x, y);
      items = {...gesture.initial, ...gesture.changes};
    } else if (gesture.type === "resize") {
      const box = gesture.bounds;
      const geometry = (id,item) => {
        if (gesture.independent) {
          const direction=gesture.direction;
          let w = Math.max(10,item.w+(direction.includes("w")?-dx:direction.includes("e")?dx:0)/view.scale);
          let h = Math.max(10,item.h+(direction.includes("n")?-dy:direction.includes("s")?dy:0)/view.scale);
          if (event.shiftKey) {
            const ratio=Math.abs(w/item.w-1)>=Math.abs(h/item.h-1)?w/item.w:h/item.h;
            w=item.w*ratio;
            h=item.h*ratio;
          }
          return {...item,w,h,x:direction.includes("w")?item.x+item.w-w:item.x,
                  y:direction.includes("n")?item.y+item.h-h:item.y};
        }
        return item;
      };
      const ids = expanded(gesture.targets,gesture.initial);
      const edges = ids.filter(id=>gesture.initial[id].kind==="image")
        .map(id=>Math.max(gesture.initial[id].w,gesture.initial[id].h));
      const delta = (dx * box.w + dy * box.h) / (view.scale * (box.w ** 2 + box.h ** 2));
      const factor = Math.min(Math.min(50,...edges.map(edge=>1600/edge)),
                              Math.max(Math.max(.02,...edges.map(edge=>80/edge)),1+delta));
      gesture.changes = Object.fromEntries(ids.map(id => {
        const item = gesture.initial[id];
        if (gesture.independent) return [id,geometry(id,item)];
        return [id, {...item, x: box.x + (item.x-box.x)*factor, y: box.y + (item.y-box.y)*factor,
                     w: item.w*factor, h: item.h*factor}];
      }));
      items = {...gesture.initial, ...gesture.changes};
    }
    repaint();
  });

  function finishGesture(event, cancel = false) {
    if (!gesture || event.pointerId !== gesture.pointer) return;
    const completed = gesture;
    gesture = null;
    if (completed.initial) items = completed.initial;
    if (completed.type === "pan") rememberView();
    render();
    if (!cancel && completed.changes) edit(completed.changes);
  }
  viewport.addEventListener("pointerup", finishGesture);
  viewport.addEventListener("pointercancel", event => finishGesture(event,true));
  viewport.addEventListener("lostpointercapture", event => finishGesture(event,true));
  viewport.addEventListener("wheel", event => {
    if (event.target.closest(".canvas-minimap,.canvas-zoom")) return;
    event.preventDefault();
    const units = event.deltaMode === 1 ? 15 : event.deltaMode === 2 ? viewport.clientHeight : 1;
    changeZoom(view.scale * Math.exp(-event.deltaY * units * .0018), coordinates(event));
  }, {passive: false});
  zoomInput.addEventListener("change", () => changeZoom(Number(zoomInput.value)));

  function mapPoint(event) {
    const bounds = mini.getBoundingClientRect();
    return {x: (event.clientX - bounds.left) * mini.width / bounds.width,
            y: (event.clientY - bounds.top) * mini.height / bounds.height};
  }
  function mapPosition(point, projection) {
    return {x: (point.x-projection.x)/projection.scale, y: (point.y-projection.y)/projection.scale};
  }
  mini.addEventListener("pointerdown", event => {
    if (event.button !== 0 || !mapProjection) return;
    const p = mapPosition(mapPoint(event), mapProjection);
    const bounds = viewportBounds();
    const inside = intersection(bounds, rectangle(p.x,p.y,0,0));
    mapGesture = {pointer: event.pointerId, projection: {...mapProjection},
                  dx: inside ? p.x-middleX(bounds) : 0, dy: inside ? p.y-middleY(bounds) : 0};
    mini.setPointerCapture(event.pointerId);
    if (!inside) centerAt(p);
  });
  mini.addEventListener("pointermove", event => {
    if (!mapGesture || mapGesture.pointer !== event.pointerId) return;
    const p = mapPosition(mapPoint(event),mapGesture.projection);
    centerAt({x: p.x-mapGesture.dx, y: p.y-mapGesture.dy});
  });
  for (const type of ["pointercancel","lostpointercapture","pointerup"]) {
    mini.addEventListener(type, () => { mapGesture = null; renderMinimap(); });
  }

  function arrange(operation) {
    const ids = activeSelection();
    if (ids.length < 2 || !movable(ids)) return showStatus("请解除所选图层的锁定后再排布。",true);
    const entries = ids.map(id => [id,boxFor(id)]);
    const bounds = union(entries.map(([,box]) => box));
    const changes = {};
    const move = (id, x, y) => Object.assign(changes,translate([id],items,x,y));
    if (operation.startsWith("spread")) {
      if (ids.length < 3) return showStatus("等距分布需要至少三个对象。",true);
      const horizontal = operation === "spread-x";
      const axis = horizontal ? "x" : "y", size = horizontal ? "w" : "h";
      entries.sort((a,b) => a[1][axis] - b[1][axis]);
      const gap = Math.max(0,(bounds[size] - entries.reduce((sum,[,box]) => sum+box[size],0))/(entries.length-1));
      let position = bounds[axis];
      for (const [id,box] of entries) {
        const delta = position-box[axis];
        move(id,horizontal ? delta : 0,horizontal ? 0 : delta);
        position += box[size] + gap;
      }
    } else if (operation === "grid") {
      const columns = Math.ceil(Math.sqrt(entries.length));
      const width = Math.max(...entries.map(([,box]) => box.w)) + 28;
      const height = Math.max(...entries.map(([,box]) => box.h)) + 28;
      entries.sort((a,b) => a[1].y-b[1].y || a[1].x-b[1].x);
      entries.forEach(([id,box],index) => move(id,bounds.x+width*(index%columns)-box.x,
        bounds.y+height*Math.floor(index/columns)-box.y));
    } else {
      const horizontal = {left: box => box.x, right: edge, "center-x": middleX}[operation];
      const vertical = {top: box => box.y, bottom: foot, "center-y": middleY}[operation];
      for (const [id,box] of entries) move(id,horizontal ? horizontal(bounds)-horizontal(box) : 0,
        vertical ? vertical(bounds)-vertical(box) : 0);
    }
    edit(changes);
  }
  arrangeInput.addEventListener("change", () => {
    if (arrangeInput.value) arrange(arrangeInput.value);
    arrangeInput.value = "";
  });

  function makeId() { return crypto.randomUUID().replaceAll("-", ""); }
  function newItem(kind, name, geometry) {
    return {kind, name, ...geometry, group: "", hidden: false, locked: false, collapsed: false,
            z: Math.max(0,...Object.values(items).map(item => item.z))+1};
  }
  function newLayer(kind) {
    const id = makeId(), bounds=viewportBounds();
    const size=kind==="text"?rectangle(middleX(bounds)-105,middleY(bounds)-33,210,66):
                             rectangle(middleX(bounds)-80,middleY(bounds)-55,160,110);
    const item=newItem(kind,kind==="text"?"文字图层":layerTools.types[kind],size);
    item.text={text:"文字",note:"便签",annotation:""}[kind]||"";
    item.color=layerTools.palette[kind]||"#232522";
    item.font_size=kind==="annotation"?16:28;
    selected=new Set([id]);
    edit({[id]:item});
  }

  async function postBlob(action,blob,headers) {
    const reply=await fetch(endpoint+action,{method:"POST",headers:{"Content-Type":blob.type,
      "X-Frame-Context":pageContext,...headers},body:blob,signal:network.signal});
    if(reply.redirected) { location.replace(reply.url); return {}; }
    const result=await reply.json().catch(()=>({}));
    if(!reply.ok) throw new Error(result.error||"画布文件暂时无法保存。");
    return result;
  }

  const logoInput=editor.querySelector("[data-logo-file]");
  editor.querySelector("[data-add-layer]").addEventListener("change",event=>{
    const kind=event.target.value;
    event.target.value="";
    if (!scene||busy||failed) return;
    if (kind==="logo") logoInput.click();
    else if (kind) newLayer(kind);
  });
  logoInput.addEventListener("change",async()=>{
    const file=logoInput.files[0],bounds=viewportBounds();
    logoInput.value="";
    if (!file || busy || failed) return;
    busy=true;
    syncControls();
    try {
      useScene(await postBlob("logo/",file,{"X-Canvas-Revision":String(scene.revision),
        "X-Canvas-X":String(middleX(bounds)-80),"X-Canvas-Y":String(middleY(bounds)-45)}));
      showStatus("透明 Logo 已保存");
    } catch(error) { showStatus(error.message,true); }
    finally { busy=false; syncControls(); }
  });

  function sendAnnotation(item,imageId) {
    const image=items[imageId];
    const bounds=rectangle(Math.max(item.x,image.x),Math.max(item.y,image.y),
      Math.min(edge(item),edge(image))-Math.max(item.x,image.x),Math.min(foot(item),foot(image))-Math.max(item.y,image.y));
    if (bounds.w<=0||bounds.h<=0) return showStatus("请把圈选标注移到目标图片区域内。",true);
    const percent=(value,total)=> (value/total*100).toFixed(1)+"%";
    const text=`圈选意见：${item.text||"请处理圈选区域"}\n原图相对位置：左 ${percent(bounds.x-image.x,image.w)}，上 ${percent(bounds.y-image.y,image.h)}，宽 ${percent(bounds.w,image.w)}，高 ${percent(bounds.h,image.h)}。`;
    sessionStorage.setItem(`frame.annotation.${projectId}`,JSON.stringify({parent:imageId,text}));
    location.href=`/workspace/?project=${projectId}&base=${imageId}&annotation=1`;
  }

  function downloadUrl(url) {
    if (!url) return;
    const link=document.createElement("a");
    link.href=url;
    link.download="";
    document.body.append(link);
    link.click();
    link.remove();
  }

  async function downloadImage(id,item) {
    if (!item.image_text?.length) return downloadUrl(`/workspace/artworks/${id}/download/`);
    const revision=scene.revision;
    showStatus("正在按原图尺寸合成文字…");
    try {
      const image=await layerTools.loadImage(`/workspace/artworks/${id}/file/`);
      const canvas=document.createElement("canvas");
      canvas.width=item.pixels_w;
      canvas.height=item.pixels_h;
      const context=canvas.getContext("2d");
      context.drawImage(image,0,0,canvas.width,canvas.height);
      layerTools.drawText(context,item.image_text,canvas.width,canvas.height);
      const file=await new Promise(resolve=>canvas.toBlob(resolve,"image/png"));
      canvas.width=canvas.height=1;
      if(!file) throw new Error("图片合成失败。");
      const result=await postBlob("text-export/",file,{"X-Canvas-Revision":String(revision),
        "X-Canvas-Image":id,"X-Canvas-Export":makeId()});
      downloadUrl(result.download);
      showStatus("含文字的 PNG 已保存到项目产物");
    } catch(error) { showStatus(error.message,true); }
  }

  function openBulk() {
    const ids=expanded(selected).filter(id=>items[id]?.kind==="image");
    if (ids.length<2) return showStatus("请选择至少两张图片后再查看批量计划。",true);
    const form=bulkDialog.querySelector("form");
    const failure=form.querySelector("[data-bulk-error]");
    const field=form.querySelector("[data-workflow-field]");
    const previewButton=form.querySelector('[type="submit"]');
    const plan=makeId();
    form.elements.size.value=editor.dataset.imageDefault;
    form.querySelector("[data-bulk-count]").textContent=`已选择 ${ids.length} 张独立输入图`;
    failure.textContent="";
    const adjust=()=>{
      const workflow=form.elements.method.value==="workflow";
      field.hidden=!workflow;
      for (const row of form.querySelectorAll("[data-bulk-ai-field]")) row.hidden=workflow;
      form.elements.workflow.required=workflow;
      form.elements.requirement.required=!workflow;
    };
    form.elements.method.onchange=adjust;
    adjust();
    form.querySelector("[data-bulk-close]").onclick=()=>bulkDialog.close();
    form.onsubmit=async event=>{
      event.preventDefault();
      previewButton.disabled=true;
      try {
        const data=Object.fromEntries(new FormData(form));
        const result=await api("bulk/",{...data,plan,selected:ids});
        location.href=result.location;
      } catch(error) { failure.textContent=error.message; }
      finally { previewButton.disabled=false; }
    };
    bulkDialog.showModal();
  }
  function createContainer(kind) {
    const active = activeSelection();
    if (!active.length || !movable(active)) return showStatus("请先选择可移动的图层。",true);
    if (active.some(id => items[id].group || isContainer(items[id]))) {
      return showStatus("请先解散选中的分组或画框，再重新整理。",true);
    }
    const label = labels[kind];
    nameDialog.querySelector("[data-dialog-title]").textContent = `命名${label}`;
    const input = nameDialog.querySelector("input");
    input.value = label;
    nameDialog.returnValue = "";
    nameDialog.addEventListener("close", () => {
      if (nameDialog.returnValue !== "ok") return;
      const box = union(active.map(id => boxFor(id)));
      const id = makeId();
      const margin = kind === "frame" ? 22 : 0;
      const group = newItem(kind,input.value.trim()||label,rectangle(box.x-margin,box.y-margin,box.w+2*margin,box.h+2*margin));
      const changes = Object.fromEntries(active.map(key => [key,{...items[key],group:id}]));
      selected = new Set([id]);
      edit({...changes,[id]:group});
    }, {once:true});
    nameDialog.showModal();
    input.select();
  }

  function ungroup() {
    const [id] = selected;
    if (!isContainer(items[id])) return;
    const children = members(id);
    if (!movable([id])) return showStatus("请解除所选图层的锁定后再解散。",true);
    selected = new Set(children);
    edit({...Object.fromEntries(children.map(key => [key,{...items[key],group:""}])),[id]:null});
  }

  function eraseSelection() {
    const ids = expanded(selected);
    if (!movable([...selected])) return showStatus("请解除所选图层的锁定后再删除。",true);
    const images = ids.filter(id => items[id].kind === "image");
    const changes = Object.fromEntries(ids.filter(id => items[id].kind !== "image").map(id => [id,null]));
    edit(changes,images);
  }

  async function downloadSelection() {
    const ids = expanded(selected).filter(id => items[id].kind === "image");
    if (!ids.length) return;
    showStatus("正在打包原图…");
    try {
      const packed = await api("zip/",{selected:ids});
      const url = URL.createObjectURL(packed);
      const a = document.createElement("a");
      a.href = url;
      a.download = "frame-images.zip";
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      showStatus("图片包已生成");
    } catch (error) { showStatus(error.message,true); }
  }

  async function renderFrame(id) {
    const frame = items[id];
    const revision = scene.revision;
    const ratio = Math.min(1,4096/Math.max(frame.w,frame.h));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1,Math.min(4096,Math.ceil(frame.w*ratio)));
    canvas.height = Math.max(1,Math.min(4096,Math.ceil(frame.h*ratio)));
    const context = canvas.getContext("2d");
    context.scale(ratio,ratio);
    context.fillStyle = "#fff";
    context.fillRect(0,0,frame.w,frame.h);
    showStatus("正在合成画框…");
    try {
      const contents = members(id).filter(key => !items[key].hidden).sort((a,b) => items[a].z-items[b].z);
      for (const key of contents) {
        const item = items[key];
        const x = item.x-frame.x, y = item.y-frame.y;
        if (item.kind === "image" || item.kind==="logo") {
          const src=item.kind==="image"?`/workspace/artworks/${key}/file/`:`${endpoint}logo/?id=${key}`;
          const image = await layerTools.loadImage(src);
          context.save();
          context.globalAlpha = item.opacity??1;
          context.drawImage(image,x,y,item.w,item.h);
          context.translate(x,y);
          layerTools.drawText(context,item.image_text,item.w,item.h,item.w/(item.pixels_w||item.w));
          context.restore();
        } else {
          const line=connectionFor(item);
          if (line) {
            context.save();
            context.translate(line.start.x-frame.x,line.start.y-frame.y);
            context.rotate(line.angle);
            layerTools.paintShape(context,{...item,w:line.length,h:20},0,-10);
            context.restore();
          } else layerTools.paintShape(context,item,x,y);
        }
      }
      const url = canvas.toDataURL("image/png");
      const blob = await new Promise(resolve => canvas.toBlob(resolve,"image/png"));
      if (!blob) throw new Error("PNG encoding failed");
      exportDraft = {frameId:id, blob, revision, id:makeId()};
      exportDialog.querySelector("[data-export-status]").textContent = "";
      exportDialog.querySelector("img").src = url;
      const download = exportDialog.querySelector("a");
      download.href = url;
      download.download = `${frame.name || "frame"}.png`;
      exportDialog.showModal();
      showStatus("画框预览已生成");
    } catch {
      showStatus("画框内有图片无法读取，请检查图片是否仍在画布上。",true);
    }
  }

  exportDialog.querySelector("a").addEventListener("click", async event => {
    event.preventDefault();
    if (!exportDraft || exporting) return;
    exporting = true;
    const draft = exportDraft;
    const feedback = exportDialog.querySelector("[data-export-status]");
    feedback.classList.remove("canvas-error");
    feedback.textContent = "正在保存导出产物…";
    try {
      const response = await fetch(endpoint+"export/",{method:"POST",headers:{
        "Content-Type":"image/png","X-Frame-Context":pageContext,"X-Canvas-Frame":draft.frameId,
        "X-Canvas-Export":draft.id,"X-Canvas-Revision":String(draft.revision),
      },body:draft.blob});
      if (response.redirected) return location.replace(response.url);
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "导出产物暂时无法保存。");
      const link = document.createElement("a");
      link.href = result.download;
      link.download = "";
      document.body.append(link);
      link.click();
      link.remove();
      feedback.textContent = "已保存到项目产物";
      showStatus("合成图已保存到项目产物");
    } catch (error) {
      feedback.classList.add("canvas-error");
      feedback.textContent = error.message;
      showStatus(error.message,true);
    } finally {
      exporting = false;
    }
  });

  function dispatch(action) {
    if (action === "pan" || action === "select") {
      tool = action;
      renderView();
      syncControls();
      return;
    }
    if (action === "reload") return void load();
    if (action === "fit") return fit();
    if (action === "zoom-in" || action === "zoom-out") return changeZoom(view.scale * (action === "zoom-in" ? 1.25 : .8));
    if (action === "minimap") { miniHidden = !miniHidden; renderMinimap(); rememberView(); return; }
    if ((action === "undo" || action === "redo") && scene && !failed && !gesture) {
      if (busy) queuedHistory.push(action);
      else void save({operation:action});
      return;
    }
    if (!scene || busy || failed || gesture) return;
    if (action === "all") {
      selected = new Set(visibleRoots());
      return render();
    }
    if (action === "group" || action === "frame") return createContainer(action);
    if (action === "ungroup") return ungroup();
    if (action === "delete") return eraseSelection();
    if (action === "zip") return void downloadSelection();
    if (action === "text") return newLayer("text");
    if (action === "bulk") return openBulk();
    if (selected.size !== 1) return;
    const [id] = selected;
    const item = items[id];
    if (item.kind==="image") {
      const size=Math.max(item.w,item.h);
      if (action==="image-reset") return setImageSize(320);
      if (action==="image-larger") return setImageSize(size+20);
      if (action==="image-smaller") return setImageSize(size-20);
      if (action==="image-download") return void downloadImage(id,item);
      if (action==="local-edit") return location.assign(`/workspace/artworks/${id}/local-edit/`);
      if (action==="image-text" && movable([id])) return layerTools.textDialog(imageTextDialog,item,id,
        layers=>edit({[id]:{...items[id],image_text:layers}}));
    }
    if (action === "export" && item.kind === "frame") return void renderFrame(id);
    const edited = {...item};
    if (action === "lock") edited.locked = !item.locked;
    else if (action === "hide") edited.hidden = !item.hidden;
    else if (action === "collapse") edited.collapsed = !item.collapsed;
    else if (action === "front") edited.z = Math.max(...Object.values(items).map(layer => layer.z))+1;
    else if (action === "back") edited.z = Math.min(...Object.values(items).map(layer => layer.z))-1;
    else return;
    edit({[id]:edited});
  }

  editor.addEventListener("click", event => {
    const command = event.target.closest("[data-action]")?.dataset.action;
    if (command) dispatch(command);
    const layerId = event.target.closest("[data-layer]")?.dataset.layer;
    if (layerId && !gesture && !busy) {
      if (!event.shiftKey) selected = new Set([layerId]);
      else if (selected.has(layerId)) selected.delete(layerId);
      else selected.add(layerId);
      render();
    }
  });
  viewport.addEventListener("dblclick", event => {
    const id = event.target.closest("[data-object]")?.dataset.object;
    if (id && items[id]?.kind === "text") {
      selected = new Set([id]);
      render();
      properties.querySelector("textarea")?.focus();
    }
  });

  const panKeys = {ArrowLeft: [1,0], ArrowRight: [-1,0], ArrowUp: [0,1], ArrowDown: [0,-1]};
  window.addEventListener("keydown", event => {
    if (editor.querySelector("dialog[open]") || event.target.closest?.("input,textarea,[contenteditable]")) return;
    const key = event.key.toLowerCase();
    if (event.ctrlKey || event.metaKey) {
      if (["a","z","y"].includes(key)) {
        event.preventDefault();
        dispatch(key === "a" ? "all" : key === "y" || event.shiftKey ? "redo" : "undo");
      }
      return;
    }
    if (event.target.closest?.("select")) return;
    if (event.key === " " && !event.target.closest?.("button,a")) {
      event.preventDefault();
      space = true;
      renderView();
    } else if (key === "h") dispatch("pan");
    else if (key === "v") dispatch("select");
    else if (key === "home") { event.preventDefault(); fit(); }
    else if (key === "escape") {
      selected.clear();
      render();
    } else if (key === "delete" || key === "backspace") {
      event.preventDefault();
      if (selected.size) dispatch("delete");
    } else if (panKeys[event.key]) {
      event.preventDefault();
      const [x,y] = panKeys[event.key];
      view.x += x*72;
      view.y += y*72;
      renderView();
      rememberView();
    }
  });
  window.addEventListener("keyup", event => {
    if (event.key === " " && space) { space=false; renderView(); }
  });
  window.addEventListener("blur", () => { space=false; renderView(); });
  const observer = new ResizeObserver(renderView);
  observer.observe(viewport);
  const polling = window.setInterval(async () => {
    if (!scene || busy || failed || gesture || document.hidden || properties.contains(document.activeElement) ||
        editor.querySelector("dialog[open]")) return;
    try {
      const next = await api("state/");
      if (!busy && !gesture && next.revision >= scene.revision &&
          (next.revision !== scene.revision || JSON.stringify(next.items) !== JSON.stringify(scene.items))) {
        useScene(next);
      }
    } catch {}
  }, 3500);
  window.addEventListener("pagehide",()=>{
    network.abort();
    window.clearInterval(polling);
    cancelAnimationFrame(pendingPaint);
    cancelAnimationFrame(pendingMapPaint);
    observer.disconnect();
    world.replaceChildren();
    nodes.clear();
    thumbnails.clear();
  });
  window.addEventListener("pageshow",event=>{if(event.persisted) location.reload();});
  const params = new URLSearchParams(location.search);
  let returnSelection=[];
  if (params.has("batch")) {
    try { returnSelection=JSON.parse(sessionStorage.getItem(`frame.bulk.${projectId}`))?.selected||[]; } catch {}
  }
  render();
  void load(true).then(()=>{
    if (params.has("batch") && scene) {
      selected=new Set(returnSelection.filter(id=>items[id]));
      render();
      if (expanded(selected).filter(id=>items[id].kind==="image").length>=2) openBulk();
      else showStatus("框选多张图片，再点击「批量 AI」。");
    }
  });
})();
