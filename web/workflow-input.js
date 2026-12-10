"use strict";

window.FrameWorkflowInput = (() => {
  const context = document.querySelector('meta[name="frame-context"]').content;
  const uuid = () => crypto.randomUUID().replaceAll("-", "");
  function el(tag,text,className) {
    const out=document.createElement(tag);
    if (text) out.textContent=text;
    if (className) out.className=className;
    return out;
  }
  function row(form,label,input) {
    const wrapper=el("label",label);
    wrapper.append(input);
    form.append(wrapper);
    return input;
  }
  function select(choices,initial="") {
    const control=el("select");
    for (const [value,label] of choices) control.add(new Option(label,value,false,String(value)===String(initial)));
    return control;
  }
  function file(multiple,required) {
    const input=el("input");
    Object.assign(input,{type:"file",accept:"image/png,image/jpeg,image/webp",multiple,required});
    return input;
  }
  async function api(path,body) {
    const multipart=body instanceof FormData;
    const response=await fetch(path,{cache:"no-store",method:body?"POST":"GET",
      body:!body||multipart?body:JSON.stringify({...body,page_context:context}),
      headers:body&&!multipart?{"Content-Type":"application/json"}:{}});
    if (response.redirected) {
      location.assign(response.url);
      throw new Error("会话已结束。");
    }
    const data=await response.json().catch(()=>({}));
    if (!response.ok) throw new Error(data.error||"暂时无法处理请求。");
    return data;
  }
  function build({data, workflow, canvases, canvas, onRun}) {
    const form=el("form",null,"form-stack wf-run-form");
    const graph=data.snapshot.graph;
    const mainSlot=graph.slots.find(slot=>slot.key==="main");
    const main=row(form,canvases?"主图（"+mainSlot.min+"–"+mainSlot.max+" 张）":"主图（1–20 张，每张建独立画布）",
      file(canvases?mainSlot.max>1:true,true));
    let target;
    if (canvases) {
      target=row(form,"当前画布",select([["","请选择画布"],...canvases.map(card=>[card.id,card.title])],canvas));
      target.required=true;
    }
    const names=el("div",null,"wf-setting-card");
    names.hidden=true;
    form.append(names);
    let products=[];
    main.addEventListener("change",()=>{
      names.replaceChildren();products=[];
      names.hidden=canvases||!main.files.length;
      if (canvases) return;
      for (const item of main.files) {
        const field=el("input");
        field.value=item.name.replace(/[.][^.]+$/,"").slice(0,100);field.required=true;field.maxLength=100;
        products.push(row(names,"产品名称",field));
      }
    });
    const slotInputs=new Map();
    for (const slot of graph.slots.filter(slot=>slot.key!=="main")) {
      slotInputs.set(slot,row(form,slot.label+"（"+slot.min+"–"+slot.max+" 张）",file(slot.max>1,slot.min>0)));
    }
    const masks=new Map();
    for (const node of graph.nodes.filter(n=>n.type==="mask")) {
      const input=file(false,true);input.accept="image/png";
      masks.set(node.id,row(form,node.title+" · 透明 PNG 蒙版",input));
    }
    const params=new Map();
    for (const p of graph.params) {
      const input=p.type==="select"?select([["","请选择"],...p.options.map(o=>[o,o])],p.default):el("input");
      if (p.type!=="select") {
        input.value=p.default;input.maxLength=500;
        if (p.type==="number") input.inputMode="decimal";
      }
      input.required=p.required;params.set(p.key,row(form,p.label,input));
    }
    let authorize;
    if (data.image_mode==="remote") {
      authorize=el("input");authorize.type="checkbox";authorize.required=true;
      const label=el("label",null,"check-label");
      label.append(authorize,el("span","我授权真实图片请求，服务商可能计费。估算预算不等同于账单上限。"));
      form.append(label);
    }
    const status=el("p",null,"secondary-text");status.setAttribute("role","status");
    const go=el("button","开始试运行","primary-link");
    form.append(el("p",canvases?"流程在选中的画布执行。":"槽位和运行参数在本批复用。流程到达审批节点时暂停。","secondary-text"),status,go);
    const id=uuid(),cached=new Map(),base="/workspace/workflows/"+workflow+"/";
    async function push(item) {
      if (item.size>5_000_000) throw new Error("输入图片不超过 5 MB："+item.name);
      if (cached.has(item)) return cached.get(item);
      const body=new FormData();body.set("page_context",context);body.set("image",item);
      status.textContent="正在保存 "+item.name+"…";
      const done=await api(base+"run-upload/",body);
      cached.set(item,done.id);
      return done.id;
    }
    form.addEventListener("submit",async event=>{
      event.preventDefault();
      if (go.disabled) return;
      go.disabled=true;
      try {
        const min=canvases?mainSlot.min:1,max=canvases?mainSlot.max:20;
        if (main.files.length<min||main.files.length>max) throw new Error("主图需要 "+min+"–"+max+" 张。");
        const inputs=[],slots={},maskValues={};
        if (canvases) {
          const images=[];
          for (const item of main.files) images.push(await push(item));
          inputs.push({name:"聊天工作流",images});
        } else for (const [index,item] of Array.from(main.files).entries()) {
          inputs.push({id:await push(item),name:products[index].value});
        }
        for (const [slot,input] of slotInputs) {
          if (input.files.length<slot.min||input.files.length>slot.max) throw new Error("请补充 "+slot.label+" 的图片，核对张数。");
          slots[slot.key]=[];
          for (const item of input.files) slots[slot.key].push(await push(item));
        }
        for (const [node,input] of masks) maskValues[node]=await push(input.files[0]);
        const result=await api(base+"run/",{id,revision:data.revision,products:inputs,slots,masks:maskValues,
          canvas:target?.value,authorize:Boolean(authorize?.checked),
          params:Object.fromEntries([...params].map(([key,field])=>[key,field.value]))});
        onRun(result.location);
      } catch(error) {status.textContent=error.message;}
      finally {go.disabled=false;}
    });
    return form;
  }
  return {api,build,el,select,uuid};
})();

const wfChat=document.querySelector("[data-generation-project]");
if (wfChat) {
  const {api,build,el,select}=window.FrameWorkflowInput;
  const dialog=wfChat.querySelector("[data-chat-workflow-dialog]");
  const content=wfChat.querySelector("[data-chat-workflow-body]");
  const output=wfChat.querySelector("[data-chat-runs]");
  const field=wfChat.querySelector('textarea[name="requirement"]');
  const project=wfChat.dataset.generationProject;
  let busy=false;
  const labels={queued:"排队中",running:"运行中",paused:"等待人工确认",completed:"完成",failed:"失败",
    interrupted:"已中断",unknown:"结果未知",blocked:"被规则阻断"};
  function follow(path) {
    const block=el("article",null,"chat-entry");
    const status=el("p","工作流已提交…");
    const links=el("div",null,"project-actions");
    const ref=el("a","查看运行记录","text-button");ref.href=path;
    block.append(status,ref,links);output.prepend(block);
    async function update() {
      try {
        const data=await api(path+"status/");
        const run=data.runs[0];
        status.textContent=data.title+" · "+(labels[run.state]||run.state);
        const rows=run.results.map((image,index)=>{
          const link=el("a","产物 "+(index+1),"text-button");link.href="/workspace/artworks/"+image+"/";return link;
        });
        const canvas=el("a","打开当前画布","text-button");canvas.href="/workspace/sketches/"+run.canvas+"/editor/";
        links.replaceChildren(canvas,...rows);
        if (!["queued","running","paused"].includes(run.state)) return;
      } catch(error) {status.textContent=error.message;}
      window.setTimeout(update,1300);
    }
    void update();
  }
  async function open() {
    if (busy||dialog.open) return;
    busy=true;content.replaceChildren(el("p","正在加载本项目流程…"));dialog.showModal();
    try {
      const data=await api("/workspace/chat/workflows/?project="+project);
      content.replaceChildren(el("h2","@ 调用工作流"));
      if (!data.flows.length||!data.canvases.length) {
        content.append(el("p",data.flows.length?"请先在当前项目创建画布。":"当前项目还没有已保存的流程。","empty-copy"));
        return;
      }
      const control=select([["","选择流程"],...data.flows.map(item=>[item.id,item.title])]);
      control.setAttribute("aria-label","选择流程");
      const fields=el("div");
      content.append(control,fields);
      control.addEventListener("change",async()=>{
        if (!control.value) {fields.replaceChildren();return;}
        const workflow=control.value;
        fields.replaceChildren(el("p","正在读取输入定义…"));
        try {
          const config=await api("/workspace/workflows/"+workflow+"/state/");
          if (control.value!==workflow) return;
          fields.replaceChildren(build({data:config,workflow,canvases:data.canvases,canvas:wfChat.dataset.chatCanvas,
            onRun(path){
              dialog.close();follow(path);
              try{sessionStorage.setItem("frame.chat.run."+project,path);}catch{}
              if (field.value.trim()==="@") field.value="";
            }}));
        }catch(error){fields.replaceChildren(el("p",error.message,"workflow-error"));}
      });
    } catch(error) {content.replaceChildren(el("p",error.message,"workflow-error"));}
    finally{busy=false;}
  }
  wfChat.querySelector("[data-chat-workflow]").addEventListener("click",open);
  field.addEventListener("input",event=>{if(event.data==="@" && field.value.slice(0,field.selectionStart).endsWith("@"))void open();});
  try {
    const last=sessionStorage.getItem("frame.chat.run."+project);
    if (last&&new RegExp("^/workspace/workflow-runs/[a-f0-9]{32}/$").test(last)) follow(last);
  } catch {}
}
