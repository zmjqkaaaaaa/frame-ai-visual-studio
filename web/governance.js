"use strict";

(() => {
  const form=document.querySelector("[data-gov-edit]");
  const el=(tag,text,cls)=>{
    const item=document.createElement(tag);
    if (text!==undefined) item.textContent=text;
    if (cls) item.className=cls;
    return item;
  };
  const field=(label,input)=>{const item=el("label",label);item.append(input);return item;};
  function button(text,fn,kind="text-button") {
    const item=el("button",text,kind);item.type="button";item.addEventListener("click",fn);return item;
  }
  if (form?.elements.variables) {
    const hidden=form.elements.variables;
    let definitions;
    try { definitions=JSON.parse(hidden.value); if (!Array.isArray(definitions)) definitions=[]; }
    catch { definitions=[]; }
    const root=form.querySelector("[data-gov-vars]");
    const preview=el("pre","","gov-preview");
    const input=form.elements.body;
    const pattern=/\{\{\s*([^{}]+?)\s*\}\}/g;
    const placeholders=()=>[...new Set([...input.value.matchAll(pattern)].map(m=>m[1]))];
    const state=new Map(definitions.map(d=>[d.key,d]));
    const write=()=>{hidden.value=JSON.stringify(placeholders().map(key=>state.get(key)||{key}));};
    function draw() {
      root.replaceChildren(el("h2","变量"));
      const keys=placeholders();
      if (!keys.length) root.append(el("p","在正文里输入 {{变量名}} 即可添加。","secondary-text"));
      for (const key of keys) {
        const old=state.get(key)||{key,label:key,default:"",required:false};
        state.set(key,old);
        const row=el("section",undefined,"gov-var");
        const label=el("input");label.value=old.label;label.maxLength=80;
        const fallback=el("input");fallback.value=old.default;fallback.maxLength=2000;
        const required=el("input");required.type="checkbox";required.checked=old.required;
        label.addEventListener("input",()=>{old.label=label.value;write();});
        fallback.addEventListener("input",()=>{old.default=fallback.value;write();});
        required.addEventListener("change",()=>{old.required=required.checked;write();});
        row.append(el("strong",key),field("显示名称",label),field("默认值",fallback),field("必填",required));
        root.append(row);
      }
      root.append(button("纯文本预览",()=>{
        preview.hidden=false;
        preview.textContent=input.value.replace(pattern,(_,key)=>state.get(key)?.default||"〔"+(state.get(key)?.label||key)+"〕");
      }),preview);
      write();
    }
    const scope=()=>{
      form.querySelector("[data-gov-project]").hidden=form.elements.kind.value!=="project";
      form.querySelector("[data-gov-industry]").hidden=form.elements.kind.value!=="industry";
    };
    preview.hidden=true;
    input.addEventListener("input",draw);
    form.elements.kind.addEventListener("change",scope);
    form.addEventListener("submit",write);
    draw();scope();
  }

  const picker=document.querySelector("[data-template-picker]");
  if (!picker) return;
  const project=Number(picker.dataset.templatePicker);
  const chat=picker.dataset.templateMode==="chat";
  const target=document.querySelector('.chat-composer textarea[name="requirement"]');
  const open=picker.querySelector("[data-template-open]");
  const dialog=picker.querySelector("dialog");
  const root=picker.querySelector("[data-template-content]");
  const context=document.querySelector('meta[name="frame-context"]').content;
  const store="frame.template."+project;
  if (chat && target) {
    target.closest("label").after(open);
    try {
      const handoff=sessionStorage.getItem(store);
      if (handoff!==null) {
        target.value=handoff;
        sessionStorage.removeItem(store);
        target.focus();
      }
    } catch {}
  }
  let last="",refreshTimer;
  async function api(path,body) {
    const response=await fetch(path,{cache:"no-store",method:body?"POST":"GET",
      body:body?JSON.stringify({...body,page_context:context}):undefined,
      headers:body?{"Content-Type":"application/json"}:{}});
    if (response.redirected) {
      location.assign(response.url);
      throw new Error("登录会话已结束。");
    }
    const data=await response.json().catch(()=>({}));
    if (!response.ok) throw new Error(data.error || "暂时无法读取模板，请重试。");
    return data;
  }
  function edit(item) {
    const area=el("section",undefined,"gov-fill");
    area.append(el("h3",item.title));
    const inputs=Object.create(null);
    for (const def of item.variables) {
      const input=el("input");
      input.value=def.default;input.maxLength=2000;input.required=def.required;
      inputs[def.key]=input;
      area.append(field(def.label+(def.required?"（必填）":""),input));
    }
    const preview=el("pre","","gov-preview");preview.hidden=true;
    const status=el("p","","secondary-text");status.setAttribute("role","status");
    async function fill(mode) {
      for (const input of Object.values(inputs)) if (!input.reportValidity()) return;
      status.textContent="正在核对模板…";
      try {
        const {text}=await api("/workspace/templates/"+item.id+"/render/",{project,revision:item.revision,
          values:Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.value]))});
        status.textContent="";
        if (mode==="preview") {preview.hidden=false;preview.textContent=text;return;}
        if (chat && target) {
          const next=mode==="append"&&target.value?target.value+"\n\n"+text:text;
          if (next.length>32000) throw new Error("填充后超过 32,000 字，请缩短内容。");
          target.value=next;dialog.close();target.focus();
        } else {
          sessionStorage.setItem(store,text);
          location.assign("/workspace/?project="+project);
        }
      } catch(error) {status.textContent=error.message;}
    }
    area.append(button("预览文本",()=>void fill("preview")),button(chat?"填入聊天":"带到聊天",()=>void fill("insert"),"primary-link"));
    if(chat) area.append(button("追加到聊天",()=>void fill("append")));
    area.append(status,preview);
    return area;
  }
  async function refresh() {
    if (!dialog.open) return;
    try {
      const data=await api("/workspace/templates/?project="+project);
      if (!dialog.open) return;
      const signature=JSON.stringify(data.templates);
      if(signature!==last) {
        last=signature;
        const list=el("div",undefined,"gov-template-list");
        const detail=el("div");
        for (const item of data.templates) list.append(button(item.title+" · "+item.group,()=>detail.replaceChildren(edit(item))));
        if (!data.templates.length) list.append(el("p","当前没有可用模板。","empty-copy"));
        root.replaceChildren(el("h2","选择提示词模板"),list,detail);
      }
    } catch(error) {
      last="";root.replaceChildren(el("p",error.message,"notice notice-error"));
    }
    if (dialog.open) refreshTimer=window.setTimeout(refresh,1300);
  }
  open.addEventListener("click",()=>{
    if(dialog.open)return;
    last="";root.replaceChildren(el("p","正在加载模板…"));dialog.showModal();void refresh();
  });
  dialog.addEventListener("close",()=>window.clearTimeout(refreshTimer));
})();
