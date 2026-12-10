"use strict";

window.frameLayers = (() => {
  const fonts = {
    "系统字体": '"Segoe UI","Microsoft YaHei",sans-serif',
    "微软雅黑": '"Microsoft YaHei",sans-serif', "宋体": 'SimSun,serif',
    "黑体": 'SimHei,sans-serif', Arial: "Arial,sans-serif",
    Georgia: "Georgia,serif", "Courier New": '"Courier New",monospace',
  };
  const types = {
    rectangle:"矩形",ellipse:"椭圆",note:"便签",arrow:"箭头",annotation:"圈选标注",logo:"透明 Logo",
  };
  const palette = {rectangle:"#c97a5b",ellipse:"#718f86",note:"#f1d792",arrow:"#a34d37",annotation:"#a34d37"};

  function font(value) { return fonts[value] || fonts["系统字体"]; }

  function drawText(context, layers, width, height, scale=1) {
    for (const layer of layers||[]) {
      context.save();
      context.textBaseline = "top";
      context.textAlign = layer.align;
      const size = layer.font_size*scale;
      context.font = `${layer.italic?"italic ":""}${layer.bold?"bold ":""}${size}px ${font(layer.font)}`;
      context.globalAlpha *= layer.opacity ?? 1;
      context.fillStyle = layer.color;
      const x = layer.x*width, y = layer.y*height;
      if (layer.effect==="shadow" || layer.effect==="glow") {
        context.shadowColor = layer.effect_color;
        context.shadowBlur = size*(layer.effect==="shadow"?.16:.28);
        if (layer.effect==="shadow") context.shadowOffsetX = context.shadowOffsetY = size*.09;
      }
      for (const [i,line] of layer.text.split("\n").entries()) {
        const top = y+i*size*1.22;
        if (layer.effect==="outline") {
          context.strokeStyle = layer.effect_color;
          context.lineJoin = "round";
          context.lineWidth = Math.max(1,size*.075);
          context.strokeText(line,x,top);
        }
        context.fillText(line,x,top);
      }
      context.restore();
    }
  }

  function renderTextCanvas(canvas,item,layers=item.image_text,limit=1000) {
    const scale = Math.min(1,limit/Math.max(item.pixels_w,item.pixels_h));
    canvas.width = Math.max(1,Math.round(item.pixels_w*scale));
    canvas.height = Math.max(1,Math.round(item.pixels_h*scale));
    drawText(canvas.getContext("2d"),layers,canvas.width,canvas.height,scale);
  }

  function loadImage(url) {
    const image = new Image();
    image.src = url;
    return image.decode().then(()=>image);
  }

  function paintShape(context,item,x,y) {
    const {w,h} = item;
    const color = item.color || palette[item.kind] || "#191c20";
    context.save();
    context.translate(x,y);
    context.globalAlpha = item.opacity ?? 1;
    context.fillStyle = color;
    context.strokeStyle = color;
    context.lineWidth = 3;
    if (item.kind==="rectangle" || item.kind==="note") context.fillRect(0,0,w,h);
    if (item.kind==="ellipse" || item.kind==="annotation") {
      context.beginPath();
      context.ellipse(w/2,h/2,Math.max(.1,w/2-2),Math.max(.1,h/2-2),0,0,Math.PI*2);
      if (item.kind==="ellipse") context.fill(); else context.stroke();
    }
    if (item.kind==="arrow") {
      context.beginPath();
      context.moveTo(0,h*.4); context.lineTo(w*.73,h*.4); context.lineTo(w*.73,h*.15);
      context.lineTo(w,h*.5); context.lineTo(w*.73,h*.85); context.lineTo(w*.73,h*.6);
      context.lineTo(0,h*.6); context.closePath(); context.fill();
    }
    if (["text","note","annotation"].includes(item.kind) && item.text) {
      const size = item.font_size||28;
      context.font = `${size}px ${font(item.font)}`;
      context.fillStyle = item.kind==="note"?"#24241f":color;
      context.textBaseline = "top";
      context.beginPath(); context.rect(0,0,w,h); context.clip();
      item.text.split("\n").forEach((line,i)=>context.fillText(line,5,5+i*size*1.22));
    }
    context.restore();
  }

  function input(container,label,value,settings={},change) {
    const wrapper = document.createElement("label");
    wrapper.append(label);
    const element = document.createElement(settings.tag||"input");
    if (settings.options) {
      for (const [key,caption] of Object.entries(settings.options)) {
        const option = new Option(caption,key);
        element.add(option);
      }
    }
    if (settings.type) element.type=settings.type;
    for (const property of ["min","max","step","rows","maxLength"]) {
      if (settings[property]!==undefined) element[property]=settings[property];
    }
    if (settings.type==="checkbox") element.checked=value;
    else element.value=value;
    if (change) element.addEventListener("change", () => change(read(element)));
    wrapper.append(element);
    container.append(wrapper);
    return element;
  }

  function read(control) {
    return control.type==="number" ? control.valueAsNumber :
           control.type==="checkbox" ? control.checked : control.value;
  }

  function fontControls(container,item,update) {
    const picker = input(container,"字体",item.font||"系统字体",{tag:"select",options:Object.fromEntries(Object.keys(fonts).map(key=>[key,key]))},
                         value=>update("font",value));
    const size = input(container,"字号",item.font_size||28,{type:"number",min:8,max:600},value=>update("font_size",value));
    const color = input(container,"颜色",item.color||"#232522",{type:"color"},value=>update("color",value));
    const opacity = input(container,"不透明度（%）",Math.round((item.opacity??1)*100),{type:"number",min:0,max:100},
                          value=>update("opacity",value/100));
    return {picker,size,color,opacity};
  }

  function textDialog(dialog,item,id,save) {
    const pane = dialog.querySelector("[data-text-fields]");
    const image = dialog.querySelector("img");
    const canvas = dialog.querySelector("canvas");
    const preview = dialog.querySelector("[data-text-preview]");
    const count = dialog.querySelector("[data-text-count]");
    const status = dialog.querySelector("[data-image-text-status]");
    const add = dialog.querySelector("[data-new-text]");
    const close = dialog.querySelector("[data-text-close]");
    const submit = dialog.querySelector("[data-text-save]");
    const layers = structuredClone(item.image_text||[]);
    let active = 0;
    let pointer = null;
    let controls = {};
    image.src = `/workspace/artworks/${id}/thumb/`;
    preview.style.aspectRatio = `${item.pixels_w}/${item.pixels_h}`;
    preview.style.setProperty("--photo-ratio",String(item.pixels_w/item.pixels_h));
    image.style.aspectRatio = preview.style.aspectRatio;
    status.textContent = "";

    function previewText() {
      renderTextCanvas(canvas,item,layers);
      let cursor = preview.querySelector(".image-text-anchor");
      if (layers[active]) {
        if (!cursor) {
          cursor = document.createElement("span");
          cursor.className = "image-text-anchor";
          preview.append(cursor);
        }
        cursor.style.left = `${100*layers[active].x}%`;
        cursor.style.top = `${100*layers[active].y}%`;
      } else cursor?.remove();
    }
    function update(field,value) {
      if (typeof value==="number" && !Number.isFinite(value)) return;
      layers[active][field]=value;
      previewText();
    }
    function insert() {
      if (layers.length>=30) return;
      active=layers.length;
      layers.push({id:crypto.randomUUID().replaceAll("-",""),text:"文字",x:.15,y:Math.min(.9,.13+.06*active),
                   font:"系统字体",font_size:Math.min(600,Math.max(8,Math.round(item.pixels_w/13))),
                   opacity:1,color:"#ffffff",bold:false,italic:false,align:"left",effect:"none",effect_color:"#000000"});
      render();
    }
    function render() {
      pane.replaceChildren();
      count.textContent = `已添加 ${layers.length} / 30 层`;
      add.disabled=layers.length>=30;
      if (!layers.length) { previewText(); return; }
      const item=layers[active];
      input(pane,"文字层",String(active),{tag:"select",
        options:Object.fromEntries(layers.map((layer,i)=>[String(i),`${i+1} · ${layer.text.split("\n")[0].slice(0,28)||"空文字"}`]))},
        value=>{active=Number(value);render();});
      const text=input(pane,"文字内容",item.text,{tag:"textarea",rows:3,maxLength:4000},(value)=>update("text",value));
      text.addEventListener("input",()=>update("text",text.value));
      fontControls(pane,item,update);
      input(pane,"粗体",item.bold,{type:"checkbox"},value=>update("bold",value));
      input(pane,"斜体",item.italic,{type:"checkbox"},value=>update("italic",value));
      input(pane,"对齐",item.align,{tag:"select",options:{left:"左对齐",center:"居中",right:"右对齐"}},value=>update("align",value));
      input(pane,"文字特效",item.effect,{tag:"select",options:{none:"无",shadow:"阴影",outline:"描边",glow:"发光"}},value=>update("effect",value));
      input(pane,"特效颜色",item.effect_color,{type:"color"},value=>update("effect_color",value));
      controls.x=input(pane,"横向位置（%）",(item.x*100).toFixed(1),{type:"number",min:0,max:100,step:.1},v=>update("x",v/100));
      controls.y=input(pane,"纵向位置（%）",(item.y*100).toFixed(1),{type:"number",min:0,max:100,step:.1},v=>update("y",v/100));
      const remove=document.createElement("button");
      remove.textContent="删除此文字层";
      remove.onclick=()=>{layers.splice(active,1);active=Math.max(0,active-1);render();};
      pane.append(remove);
      previewText();
    }
    function relocate(event) {
      if (!layers[active]) return;
      const box=preview.getBoundingClientRect();
      const limit=n=> Math.min(1,Math.max(0,n));
      const layer=layers[active];
      layer.x=limit((event.clientX-box.left)/box.width);
      layer.y=limit((event.clientY-box.top)/box.height);
      controls.x.value=(layer.x*100).toFixed(1);
      controls.y.value=(layer.y*100).toFixed(1);
      previewText();
    }
    preview.onpointerdown=event=>{
      if (event.button!==0 || !layers.length) return;
      pointer=event.pointerId;
      preview.setPointerCapture(pointer);
      relocate(event);
    };
    preview.onpointermove=event=>{if(pointer===event.pointerId) relocate(event);};
    preview.onlostpointercapture=()=>{pointer=null;};
    add.onclick=insert;
    close.onclick=()=>dialog.close();
    submit.onclick=async()=>{
      if ([...pane.querySelectorAll("input")].some(control=>!control.reportValidity())) return;
      submit.disabled=true;
      try {
        status.textContent="正在保存文字…";
        if (await save(layers)) dialog.close();
        else status.textContent="文字保存失败，请核对画布状态。";
      } finally { submit.disabled=false; }
    };
    dialog.onclose=()=>{
      image.removeAttribute("src");
      canvas.width=canvas.height=1;
      preview.querySelector(".image-text-anchor")?.remove();
      preview.onpointerdown=preview.onpointermove=preview.onlostpointercapture=null;
      pane.replaceChildren();
    };
    if (layers.length) render(); else insert();
    dialog.showModal();
  }

  return {types,palette,font,renderTextCanvas,drawText,loadImage,paintShape,input,read,fontControls,textDialog};
})();
