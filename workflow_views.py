"""Workflow library, designer shell, and text-model settings."""

from html import escape
import json
from uuid import uuid4

import views


ROOT = "/workspace/workflows/"
TEXT_SETTINGS = "/workspace/settings/workflow-text/"


def library(user, rows, current, selected_project, error=""):
    module = current == "module"
    tab = "modules" if module else "flows"
    query = f'&amp;project={selected_project["id"]}' if selected_project else ""
    new_label = "新建模块" if module else "新建流程"
    create = ""
    if selected_project:
        create = f"""<form method="post" action="{ROOT}new/">{views.context_input(user)}
          <input type="hidden" name="project_id" value="{selected_project["id"]}">
          <input type="hidden" name="kind" value="{current}">
          <input type="hidden" name="request_id" value="{uuid4().hex}">
          <button class="primary-link">{new_label}</button></form>"""
    cards = []
    for row in rows:
        target = f'{ROOT}{row["id"]}/'
        reuse = ""
        if module:
            reuse = f"""<form action="{target}copy/" method="post">{views.context_input(user)}
              <input type="hidden" name="request_id" value="{uuid4().hex}">
              <input type="hidden" name="kind" value="flow">
              <button class="text-button">用作流程副本</button></form>"""
        cards.append(f"""<article class="workflow-library-card"><div>
          <h3><a href="{target}">{escape(row["title"])}</a></h3>
          <p class="secondary-text">{escape(row["project"])} · v{row["revision"]} · {escape(row["updated_at"][:16])} UTC
          {(" · "+escape(row["tags"])) if row["tags"] else ""}{"" if row["enabled"] else " · 已停用"}</p>
          </div><div class="project-actions">
            <a class="text-button" href="{target}">打开设计</a>
            <form action="{target}copy/" method="post">{views.context_input(user)}
              <input type="hidden" name="request_id" value="{uuid4().hex}">
              <input type="hidden" name="kind" value="{row["kind"]}">
              <button class="text-button">复制</button></form>
            {reuse}</div></article>""")
    empty = "还没有保存的模块。" if module else "还没有保存的流程。"
    settings_link = (f'<a class="text-button" href="{TEXT_SETTINGS}">文案模型设置</a>' if user["role"]=="admin" else "")
    content = f"""<section class="workflow-library">
      <header class="studio-header"><div><h1 id="workspace-title">流程库</h1>
        <p class="secondary-text">在独立设计页编排节点、输入和输出。</p></div>{create}</header>
      <nav class="project-actions workflow-tabs" aria-label="工作流类型">
        <a href="{ROOT}?tab=flows{query}"{' aria-current="page"' if tab=="flows" else ""}>我的流程</a>
        <a href="{ROOT}?tab=modules{query}"{' aria-current="page"' if tab=="modules" else ""}>可复用模块</a>
        {settings_link}
      </nav>{views.notice(error,True)}
      {"" if selected_project else '<p class="empty-copy">先在「项目」创建或恢复一个项目。</p>'}
      <div class="workflow-library-rows">{"".join(cards) or f'<p class="empty-copy">{empty}</p>'}</div>
      <link rel="stylesheet" href="/workflow.css">
    </section>"""
    return views.workspace(user,ROOT,content)


def editor(user,row,preview=None):
    key = row["id"]
    kind = "模块" if row["kind"]=="module" else "流程"
    query = "?tab=modules" if row["kind"]=="module" else ""
    if preview is not None:
        query = ""
    content = f"""
      <section class="workflow-designer" data-workflow-editor="{key}" data-workflow-preview="{"" if preview is None else preview}">
        <header class="workflow-heading">
          <div><a class="text-button" href="{ROOT}{key if preview is not None else ""}{"/" if preview is not None else ""}{query}" data-wf-return>返回{"当前设计" if preview is not None else "流程库"}</a>
            <h1 id="workspace-title">{kind}设计</h1></div>
          <label>{kind}名称<input data-wf-title maxlength="120" disabled></label>
          <label>所属项目<select data-wf-project disabled></select></label>
          <span class="secondary-text" data-wf-revision>正在载入…</span>
          <button class="primary-link" type="button" data-wf-action="save" disabled>保存</button>
          <button class="primary-link" type="button" data-wf-action="run" disabled>试运行</button>
        </header>
        <div class="workflow-bar" role="toolbar" aria-label="设计工具">
          <label>节点<select data-wf-add disabled aria-label="节点类型"><option value="">选择类型</option></select></label>
          <button data-wf-action="add" disabled>添加节点</button>
          <button data-wf-action="arrange" disabled>自动整理</button>
          <button data-wf-action="fit" disabled>适应画布</button>
          <button data-wf-action="delete" disabled>删除选中</button>
          <button data-wf-action="draft" disabled>一句话草稿</button>
          <button data-wf-action="history" disabled>版本历史</button>
          <button data-wf-action="check" disabled>试运行检查</button>
          <button data-wf-action="run-history" disabled>试运行记录</button>
          <button data-wf-action="recent" disabled>上次运行</button>
          <button data-wf-action="single" disabled>单独运行节点</button>
          <button data-wf-action="box" disabled aria-pressed="false">框选</button>
          <button data-wf-action="wrap" disabled>封装为循环</button>
          <button data-wf-action="pack" disabled>封装节点为模块</button>
          <button data-wf-action="insert" disabled>插入模块步骤</button>
        </div>
        <div class="workflow-feedback"><p data-wf-status role="status">正在加载流程定义…</p>
          <button class="text-button" data-wf-action="reload" hidden>重新加载</button></div>
        <div class="workflow-body">
          <div data-wf-viewport class="workflow-viewport" role="region" aria-label="节点画布" tabindex="0">
            <div data-wf-world class="workflow-world">
              <svg data-wf-wires width="1" height="1" aria-label="连线"></svg><div data-wf-nodes></div>
            </div>
            <span class="workflow-zoom" data-wf-zoom>100%</span><div class="wf-marquee" hidden data-wf-marquee></div>
          </div>
          <aside data-wf-inspector class="workflow-inspector" aria-label="节点配置">
            <h2>节点配置</h2><p class="secondary-text">选择节点查看与编辑配置。</p>
          </aside>
        </div>
        <section class="wf-live" data-wf-live aria-label="各节点运行状态" hidden></section>
        <details class="wf-rules"><summary>运行规则</summary><div data-wf-rules></div></details>
        <dialog class="workflow-dialog" data-wf-dialog><div data-wf-dialog-body></div>
          <form method="dialog"><button class="text-button">关闭</button></form></dialog>
        <link rel="stylesheet" href="/workflow.css"><script src="/workflow-input.js" defer></script><script src="/workflow.js" defer></script>
      </section>"""
    return views.workspace(user,ROOT,content,title=f"{kind}设计")


def run_page(user,batch,run):
    key=run["workflow"]
    link=f"{ROOT}{key}/?version={run['revision']}&amp;run={batch}"
    body=f"""<section class="workflow-library" data-workflow-run="{batch}">
      <header class="studio-header"><div><h1 id="workspace-title">工作流试运行</h1>
      <p class="secondary-text">{escape(run["title"])} · v{run["revision"]} · {"真实图片服务" if run.get("model",{}).get("mode")=="remote" else "本地模拟图片服务"}</p></div>
      <div class="project-actions"><a class="text-button" href="{link}">在设计画布查看运行状态</a>
      <a class="text-button" href="/workspace/workflow-runs/{batch}/report/">下载评测报告</a></div></header>
      <p data-wf-run-status role="status">正在读取运行状态…</p>
      <div class="workflow-library-rows" data-wf-run-list></div>
      <link rel="stylesheet" href="/workflow.css"><script src="/workflow-run.js" defer></script></section>"""
    return views.workspace(user,ROOT,body,title="工作流试运行")


def approvals_page(user,rows):
    cards=[]
    labels={"pending":"待确认","decided":"已处理","superseded":"已失效"}
    for row in rows:
        cards.append(f"""<article class="workflow-library-card"><div>
          <strong>{labels[row["state"]]}</strong>
          <p>{escape(row["reason"] or "确认工作流产物")}</p>
          <p class="secondary-text">运行者 {escape(row["username"])} · {escape(row["created_at"])} UTC</p></div>
          <a class="text-button" href="/approvals/{row["id"]}/">打开审批</a></article>""")
    body=f"""<section class="workflow-library"><h1 id="workspace-title">我的审批</h1>
      <div class="workflow-library-rows">{"".join(cards) or '<p class="empty-copy">当前没有分配给你的审批。</p>'}</div>
      <link rel="stylesheet" href="/workflow.css"></section>"""
    return views.workspace(user,"/approvals/",body)


def approval_page(user,row,error=""):
    key=row["id"]
    tiles=[]
    if row["state"]!="superseded":
        for index,_ in enumerate(json.loads(row["targets"])):
            url=f"/approvals/{key}/image/?index={index}"
            tiles.append(f'<a href="{url}"><img loading="lazy" src="{url}" alt="审批产物 {index+1}"></a>')
    if row["state"]=="pending":
        actions=f"""<form class="form-stack" method="post" action="/approvals/{key}/decide/">
          {views.context_input(user)}
          <label>审批意见<textarea name="opinion" rows="4" maxlength="2000" placeholder="驳回时必填"></textarea></label>
          <div class="project-actions"><button class="primary-link" name="decision" value="yes">通过</button>
            <button class="text-button" name="decision" value="no">驳回</button></div></form>"""
    elif row["state"]=="decided":
        label="已通过" if row["decision"]=="yes" else "已驳回"
        actions=f'<p class="notice">{label} · {escape(row["decided_at"])} UTC</p><p>{escape(row["opinion"] or "")}</p>'
    else:
        actions='<p class="notice">此待办已失效。运行者重做后会创建新待办。</p>'
    body=f"""<section class="workflow-library">
      <header class="studio-header"><h1 id="workspace-title">工作流审批</h1><a class="text-button" href="/approvals/">返回审批列表</a></header>
      {views.notice(error,True)}<p>{escape(row["reason"] or "请确认以下产物。")}</p>
      <div class="wf-approval-pictures">{"".join(tiles)}</div>{actions}
      <link rel="stylesheet" href="/workflow.css"></section>"""
    return views.workspace(user,"/approvals/",body,title="工作流审批")


def text_settings(user, config, message="", error=False):
    hint = "•••••••• 已配置" if config["has_secret"] else "尚未配置"
    body = f"""{views.notice(message,error)}
      <form class="form-stack service-form" method="post" action="{TEXT_SETTINGS}">{views.context_input(user)}
        <input type="hidden" name="revision" value="{config["id"]}">
        <label class="check-label"><input type="checkbox" name="enabled" value="1"{' checked' if config["enabled"] else ''}>启用文案模型生成流程草稿</label>
        <label>服务地址<input name="endpoint" value="{escape(config["endpoint"])}" placeholder="https://服务商域名/v1"></label>
        <label>文案模型<input name="model" value="{escape(config["model"])}"></label>
        <label>API 密钥<input type="password" name="secret" autocomplete="new-password" placeholder="{hint}"></label>
        <label>文本评测单次估算价<input name="eval_price" inputmode="decimal" value="{escape(config["eval_price"])}" placeholder="留空将无法为文本评测报价"></label>
        <label>评测币种<select name="eval_currency"><option value="CNY"{" selected" if config["eval_currency"]=="CNY" else ""}>人民币 CNY</option>
          <option value="USD"{" selected" if config["eval_currency"]=="USD" else ""}>美元 USD</option></select></label>
        <p class="secondary-text">草稿请求只发送本次描述与节点字段。模型生成前会提示可能产生费用。规则生成在本机运行。</p>
        <button class="primary-link">保存文案模型</button>
      </form>"""
    return views.workspace(user,TEXT_SETTINGS,views.panel("文案模型",body))
