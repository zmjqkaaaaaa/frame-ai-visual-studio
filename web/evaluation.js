"use strict";

(() => {
  const root="/workspace/admin-assets/eval/";
  const context=document.querySelector('meta[name="frame-context"]').content;
  const el=(tag,text,cls)=>{
    const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;
  };
  const button=(text,fn)=>{
    const node=el("button",text,"text-button");node.type="button";node.addEventListener("click",fn);return node;
  };
  const label=(text,node)=>{const row=el("label",text);row.append(node);return row;};
  const link=(text,url)=>{const node=el("a",text,"text-button");node.href=url;return node;};
  async function api(path,data) {
    const response=await fetch(root+path,{cache:"no-store",method:data?"POST":"GET",headers:data?{"Content-Type":"application/json"}:{},
      body:data?JSON.stringify({...data,page_context:context}):undefined});
    if(response.redirected){location.assign(response.url);throw new Error("请重新登录。");}
    const json=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(json.error||"暂时无法处理，请稍后重试。");
    return json;
  }
  function submit(form,action) {
    form.addEventListener("submit",async event=>{
      event.preventDefault();
      const status=form.querySelector("[role=status]");
      const go=form.querySelector('button.primary-link');
      if(go.disabled)return;
      status.textContent="正在处理…";go.disabled=true;
      try {await action();}catch(error){status.textContent=error.message;}finally{go.disabled=false;}
    });
  }
  const editing=document.querySelector("[data-eval-set]");
  if(editing) {
    const list=editing.querySelector("[data-eval-samples]");
    const rows=[];
    let artwork=[];
    const updateSources=async()=>{
      const project=editing.elements.project.value;
      artwork=project?(await api("artworks/?project="+project)).artifacts:[];
      for(const row of rows){
        const active=row.image.value||row.original;
        row.image.replaceChildren(new Option("不使用输入图",""),...artwork.map(item=>new Option(item.title,item.id)));
        row.image.value=active;
        if(row.image.selectedIndex<0)row.image.selectedIndex=0;
        row.original="";
      }
    };
    const add=data=>{
      if(rows.length===12)return;
      const section=el("section",undefined,"gov-var eval-sample");
      const name=el("input");name.required=true;name.value=data.title||"";name.maxLength=120;
      const expected=el("textarea");expected.rows=2;expected.value=data.expected||"";
      const values=el("textarea");values.rows=3;values.value=JSON.stringify(data.variables||{},null,2);
      const image=el("select");
      const row={section,name,expected,values,image,original:data.artwork||"",imported:data.imported||""};
      image.append(new Option("不使用输入图",""),...artwork.map(item=>new Option(item.title,item.id)));
      image.value=row.original;if(image.selectedIndex<0)image.selectedIndex=0;
      section.append(label("样本名称",name),label("本人项目输入图",image),label("预期文本",expected),label("变量 JSON",values));
      if(row.imported){
        const imported=el("p","包含随测试集导入的冻结图片。","secondary-text");
        section.append(imported,button("移除随附图片",()=>{row.imported="";imported.textContent="随附图片已移除。";}));
      }
      section.append(button("移除样本",()=>{if(rows.length>1){rows.splice(rows.indexOf(row),1);section.remove();}}));
      rows.push(row);list.append(section);
    };
    JSON.parse(editing.dataset.samples).forEach(add);
    editing.querySelector("[data-add-sample]").addEventListener("click",()=>add({}));
    const reload=()=>void updateSources().catch(e=>{editing.querySelector("[role=status]").textContent=e.message;});
    editing.elements.project.addEventListener("change",reload);reload();
    submit(editing,async()=>{
      const samples=rows.map(row=>({title:row.name.value,expected:row.expected.value,variables:JSON.parse(row.values.value),
        artwork:row.image.value,imported:row.image.value?"":row.imported}));
      const data=await api("sets/"+editing.dataset.evalSet+"/",{title:editing.elements.title.value,
        project:Number(editing.elements.project.value),revision:Number(editing.dataset.revision),samples});
      location.assign(data.location);
    });
  }
  const imported=document.querySelector("[data-eval-import]");
  if(imported)submit(imported,async()=>{
    const file=imported.elements.file.files[0];
    if(file.size>90_000_000)throw new Error("导入文件最多 90 MB。");
    const data=JSON.parse(await file.text());
    if(data.format!=="FRAME-evaluation-set-v1")throw new Error("文件不是 FRAME 测试集。");
    const saved=await api("sets/import/",{...data,project:Number(imported.elements.project.value)});
    location.assign(saved.location);
  });
  const quote=document.querySelector("[data-eval-quote]");
  if(quote){
    const pair={},rows=[];
    const options=JSON.parse(quote.dataset.candidates);
    for(const name of ["A","B"]){
      const box=el("fieldset");box.append(el("legend","候选 "+name));
      const selected=el("select");
      selected.append(new Option("自定义提示词",""),...options.map(r=>new Option(r.title+" · v"+r.version,r.asset+":"+r.version)));
      const body=el("textarea");body.rows=5;body.required=true;
      const segment=label("候选 "+name+" 正文",body);
      selected.addEventListener("change",()=>{segment.hidden=Boolean(selected.value);body.required=!selected.value;});
      box.append(label("提示词版本",selected),segment);quote.querySelector("[data-eval-pair]").append(box);pair[name]={selected,body};
    }
    const rules={contains:"包含关键词",excludes:"不含关键词",length:"文本长度",json:"有效 JSON",filled:"无未填变量",
      image:"图片存在",pixels:"像素尺寸",ratio:"宽高比",minimum:"最小宽高"};
    function appendRule(kind="filled"){
      if(rows.length===15)return;
      const area=el("div",undefined,"gov-var");
      const type=el("select");type.append(...Object.entries(rules).map(([key,value])=>new Option(value,key)));
      type.value=kind;
      const value=el("input");value.placeholder="词语、3-100、1024x1024 或 3:2";
      const weight=el("input");Object.assign(weight,{type:"number",min:1,max:100,value:1,required:true});
      const item={type,value,weight};rows.push(item);
      area.append(label("规则",type),label("阈值 / 关键词",value),label("权重",weight),
        button("移除规则",()=>{rows.splice(rows.indexOf(item),1);area.remove();}));
      quote.querySelector("[data-eval-rules]").append(area);
    }
    appendRule();
    quote.querySelector("[data-eval-rule]").addEventListener("click",()=>appendRule());
    submit(quote,async()=>{
      const candidates=Object.fromEntries(Object.entries(pair).map(([key,entry])=>{
        if(!entry.selected.value)return [key,{body:entry.body.value}];
        const [asset,version]=entry.selected.value.split(":");return [key,{asset,version:Number(version)}];
      }));
      const form=quote.elements;
      const data=await api("sets/"+quote.dataset.evalQuote+"/quote/",{...candidates,mode:form.mode.value,
        repetitions:Number(form.repetitions.value),size:form.size.value,
        rules:rows.map(row=>({kind:row.type.value,value:row.value.value,weight:Number(row.weight.value)}))});
      location.assign(data.location);
    });
  }
  const report=document.querySelector("[data-eval-report]");
  if(!report)return;
  const run=report.dataset.evalReport,base="runs/"+run+"/";
  const stateLabels={quoted:"待确认报价",queued:"待运行",running:"评测中",completed:"已结束",stopped:"已停止",
    interrupted:"已中断",failed:"失败",skipped:"跳过",unknown:"结果未知"};
  const axes={semantics:"语义",text:"文字正确性",brand:"品牌",aesthetics:"审美"};
  let signature="",timer;
  function picture(index,type){
    const url=root+base+type+"/"+index+"/";
    const image=el("img");image.src=url;image.alt=type==="input"?"冻结输入图":"评测图片";image.loading="lazy";
    const anchor=link("",url);anchor.append(image);return anchor;
  }
  function card(unit){
    const card=el("article",undefined,"eval-card");
    card.append(el("h4",unit.candidate+" · "+(stateLabels[unit.state]||unit.state)));
    if(unit.error)card.append(el("p",unit.error,"notice notice-error"));
    if(unit.image)card.append(picture(unit.n,"result"));
    if(unit.body!==null)card.append(el("pre",unit.body,"gov-preview"));
    const detail=el("details");detail.append(el("summary","过程与填充提示词"),el("pre",unit.prompt,"gov-preview"),
      el("p",[unit.started,unit.finished].filter(Boolean).join(" → ")||"尚无时间记录","secondary-text"));
    if(unit.score){
      card.append(el("p","规则分 "+(unit.score.value===null?"无适用规则":unit.score.value+" / 100")));
      const rows=el("ul");
      unit.score.rules.forEach(rule=>rows.append(el("li",rule.kind+" · "+(rule.passed===null?"不适用":rule.passed?"通过":"未通过")+" · 权重 "+rule.weight)));
      detail.append(rows);
    }
    const bill=unit.charge;
    const source={actual:"服务回执",estimate:"配置估算",local:"本地模拟",preview:"零调用"};
    card.append(el("p",bill&&bill.amount!==null?"费用 "+bill.amount+" "+bill.currency+" · "+(source[bill.source]||"未知"):
      "费用 "+(["queued","skipped"].includes(unit.state)?"尚未发生":"未知"),"secondary-text"),detail);
    if(unit.image&&unit.state==="completed"){
      const form=el("form",undefined,"form-stack");
      const values={};
      for(const [key,title] of Object.entries(axes)){
        const input=el("input");Object.assign(input,{type:"number",min:0,max:5,required:true,value:unit.rating?.[key]??""});
        values[key]=input;form.append(label(title,input));
      }
      const review=el("textarea");review.value=unit.comment||"";
      const result=el("p");result.setAttribute("role","status");
      form.append(label("评论",review),el("button","保存人工评分","primary-link"),result);
      submit(form,async()=>{await api(base+"rate/",{n:unit.n,rating:Object.fromEntries(Object.entries(values).map(([k,v])=>[k,Number(v.value)])),comment:review.value});
        result.textContent="已保存。";});
      card.append(form);
    }
    return card;
  }
  function render(data){
    const status=report.querySelector("[role=status]"),list=report.querySelector("[data-eval-units]");
    status.textContent=(stateLabels[data.state]||data.state)+" · "+Object.entries(data.totals).map(([coin,amount])=>amount+" "+coin).join(" / ")+
      " · 未知费用 "+data.unknown+" 条";
    list.replaceChildren();
    if(data.state==="completed"){
      const actions=el("div",undefined,"project-actions");
      for(const key of ["A","B"])actions.append(button("选 "+key+" 并复制为待检查草稿",async()=>{
        try{const done=await api(base+"draft/",{candidate:key});location.assign(done.location);}catch(e){status.textContent=e.message;}
      }));
      list.append(actions);
    }
    const groups=new Map();
    for(const unit of data.units){
      const key=unit.sample+":"+unit.repetition;
      if(!groups.has(key)){
        const row=el("section",undefined,"gov-setting-card");
        const sample=data.definition.samples[unit.sample],input=data.inputs.find(x=>x.sample===unit.sample);
        row.append(el("h3",sample.title+" · 第 "+unit.repetition+" 次"));
        if(sample.expected)row.append(el("p","预期文本："+sample.expected));
        if(input)row.append(picture(unit.sample,"input"),el("p","SHA-256 "+input.hash,"secondary-text"));
        const pair=el("div",undefined,"eval-pair");row.append(pair);list.append(row);groups.set(key,pair);
      }
      groups.get(key).append(card(unit));
    }
  }
  async function poll(){
    try {
      const data=await api(base+"status/");
      const now=JSON.stringify(data);
      const focused=report.querySelector("[data-eval-units]").contains(document.activeElement);
      if(now!==signature&&!focused){signature=now;render(data);}
      if(!["queued","running"].includes(data.state)&&!focused)return;
    }catch(e){report.querySelector("[role=status]").textContent=e.message;}
    timer=window.setTimeout(poll,1200);
  }
  window.addEventListener("pagehide",()=>window.clearTimeout(timer));void poll();
})();
