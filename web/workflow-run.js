"use strict";

const runPage=document.querySelector("[data-workflow-run]");
if (runPage) {
  const key=runPage.dataset.workflowRun;
  const status=runPage.querySelector("[data-wf-run-status]");
  const list=runPage.querySelector("[data-wf-run-list]");
  const labels={queued:"排队中",running:"运行中",completed:"完成",failed:"失败",skipped:"跳过",
    interrupted:"已中断",unknown:"结果未知",paused:"暂停 · 等待确认",canceled:"已取消",blocked:"已阻断"};
  let timer,controller,last;
  function make(tag,text,className) {
    const node=document.createElement(tag);
    if (text) node.textContent=text;
    if (className) node.className=className;
    return node;
  }
  function link(text,path) {
    const anchor=make("a",text,"text-button");anchor.href=path;return anchor;
  }
  function render(data) {
    const top=new Map(data.graph.nodes.map(n=>[n.id,n]));
    const byInner=new Map(data.graph.nodes.flatMap(n=>(n.body||[]).map(child=>[child.id,child])));
    status.textContent=data.runs.filter(run=>run.state==="completed").length+" / "+data.runs.length+" 个产品完成";
    const open=new Set([...list.querySelectorAll("details[open]")].map(x=>x.dataset.key));
    list.replaceChildren();
    for (const run of data.runs) {
      const root=make("article",null,"wf-run-product");
      const title=make("header",null,"studio-header");
      title.append(make("h2",run.product),make("strong",labels[run.state]||run.state));
      root.append(title,link("打开独立画布","/workspace/sketches/"+run.canvas+"/editor/"));
      if (run.state==="paused") root.append(link("打开审批","/approvals/"));
      const products=make("div",null,"wf-run-products");
      for (const [index,image] of run.results.entries()) {
        const card=make("article",null,"wf-run-result");
        const thumb=make("img");thumb.alt="产物 "+(index+1);thumb.loading="lazy";thumb.src="/workspace/artworks/"+image+"/thumb/";
        card.append(thumb,link("查看产物 "+(index+1),"/workspace/artworks/"+image+"/"),
          link("下载产物 "+(index+1),"/workspace/artworks/"+image+"/download/"));
        products.append(card);
      }
      root.append(products);
      const details=make("details");
      details.dataset.key=run.id;details.open=open.has(run.id);
      details.append(make("summary","查看步骤与每轮产物"));
      const timeline=make("ol",null,"wf-run-steps");
      for (const step of run.steps) {
        const main=top.get(step.node);
        const child=byInner.get(step.inner);
        const name=child ? main.title+" · 第 "+step.round+" 轮 · "+child.title : main.title;
        const row=make("li",null,"wf-run-step");
        row.dataset.stepState=step.state;
        row.append(make("strong",name+" · "+(labels[step.state]||step.state)));
        if (step.branch) row.append(make("span",step.branch==="yes"?"满足":"不满足","wf-run-branch"));
        if (step.note) row.append(make("p",step.note,"secondary-text"));
        (step.images||[]).filter(image=>!image.startsWith("input:")).forEach((image,index)=>
          row.append(link("查看步骤产物 "+(index+1),"/workspace/workflow-runs/"+key+"/image/?id="+image)));
        timeline.append(row);
      }
      details.append(timeline);root.append(details);list.append(root);
    }
  }
  async function poll() {
    if (document.hidden) return;
    const task=new AbortController();controller=task;
    try {
      const response=await fetch("/workspace/workflow-runs/"+key+"/status/",{cache:"no-store",signal:task.signal});
      if (response.redirected) {location.assign(response.url);return;}
      if (!response.ok) throw new Error("暂时无法读取运行状态。");
      const data=await response.json();
      const token=JSON.stringify(data.runs);
      if (token!==last && !list.contains(document.activeElement)) {render(data);last=token;}
      if (token===last && !data.runs.some(run=>["running","queued","paused"].includes(run.state))) return;
    } catch(error) {
      if (task.signal.aborted) return;
      status.textContent=error.message+" 等待连接恢复。";
    }
    timer=window.setTimeout(poll,1000);
  }
  document.addEventListener("visibilitychange",()=>{
    window.clearTimeout(timer);controller?.abort();
    if (!document.hidden) void poll();
  });
  window.addEventListener("pagehide",()=>{window.clearTimeout(timer);controller?.abort();});
  void poll();
}
