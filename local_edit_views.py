"""Mask editor and saved request display."""

from html import escape
import json
from uuid import uuid4

from generation_views import LABELS, options
import generation
import views


def page(user, *, artwork=None, config=None, job=None, rejected=False):
    if job is None:
        source_url = f'/workspace/artworks/{artwork["id"]}/local-edit/source/'
        saved_mask = ""
        status_url = ""
        target = f'/workspace/artworks/{artwork["id"]}/local-edit/'
        action_context = f'{views.context_input(user)}<input type="hidden" name="request_id" value="{uuid4().hex}">'
        action_context += f'<input type="hidden" name="revision" value="{config["id"]}">'
        original = artwork["description"]
        canvas_id = artwork["canvas_id"]
        w,h = artwork["width"],artwork["height"]
        requirement = ""
        allowed = config["mode"] == "local" or config["allow_mask"] and not artwork["simulation"]
        warning = ""
        if not allowed:
            warning = views.notice("模拟产物须使用本地模拟进行局部改图。" if artwork["simulation"] else
                                   "当前图片服务未启用带蒙版改图。请联系管理员配置支持蒙版的模型。", True)
        price = (f'{config["edit_price"]} {config["estimate_currency"]}' if config["edit_price"] and
                 config["estimate_currency"] else "未知")
        mode_label = ("本地模拟。费用记录按模拟估算，实际不扣费。" if config["mode"] == "local" else
                      "真实服务。提交将发送一次请求，可能产生费用。")
        state = mode_label + " 单次改图估算 " + price + "。"
        heading = "局部改图"
        tools = f"""
          <div class="mask-tools">
            <label>画笔大小 <input type="range" min="4" max="160" step="1" value="28" data-mask-brush>
              <output data-mask-brush-value>28</output></label>
            <button class="text-button" type="button" data-mask-undo disabled>撤销画笔</button>
            <button class="text-button" type="button" data-mask-clear disabled>清空蒙版</button>
          </div>"""
        scenarios = {key: value for key, value in generation.SCENARIOS.items() if key != "ratio"}
        scenarios["ratio"] = "返回错误尺寸"
        scenario = (f'<label>模拟场景<select name="scenario">{options(scenarios,"normal")}</select></label>'
                    if config["mode"] == "local" else "")
        submit = f'<button class="primary-link" type="submit" data-mask-submit disabled>提交局部改图</button>' if allowed else ""
        result = ""
    else:
        key = job["batch_id"]
        source_url = f"/workspace/local-edits/{key}/source/"
        saved_mask = f"/workspace/local-edits/{key}/mask/"
        status_url = f'/workspace/local-edits/{key}/status/' if job["state"] in ("queued","running") else ""
        target,action_context = "", ""
        w,h = job["size"].split("x")
        requirement = json.loads(job["snapshot"])["current_requirement"]
        state = LABELS[job["state"]]
        canvas_id = job["sketch_id"]
        original = "该任务使用的原图"
        tools = '<p class="secondary-text">红色覆盖是提交时的蒙版。重试会沿用这份蒙版和要求。</p>'
        warning = views.notice(job["error"] + "。 " + (job["detail"] or ""), True) if job["error"] else ""
        heading = "局部改图记录"
        scenario = submit = ""
        result = ""
        if job["retryable"]:
            result = f"""<form class="project-actions" method="post" action="/workspace/local-edits/{key}/retry/">
              {views.context_input(user)}<input type="hidden" name="attempt" value="{job["attempts"]}">
              <button class="primary-link">按原蒙版重试</button></form>"""
        if job["state"] == "completed":
            result = f'<p><a class="primary-link" href="/workspace/artworks/{job["id"]}/">打开新版本</a></p>'
        if rejected:
            result += f'<p><a class="text-button" href="/workspace/local-edits/{key}/rejected/">查看尺寸不符的服务结果</a></p>'
    content = f"""<section class="mask-page" data-mask-editor data-mask-source="{source_url}"
        data-mask-saved="{saved_mask}" data-mask-status-url="{status_url}" data-mask-state="{job["state"] if job else ""}"
        data-mask-width="{w}" data-mask-height="{h}">
      <header class="studio-header"><div><h1 id="workspace-title">{heading}</h1>
        <p class="secondary-text">{escape(original[:120])} · {w} × {h}</p></div>
        <a class="text-button" href="/workspace/sketches/{canvas_id}/editor/">返回画布</a></header>
      {warning}<p class="secondary-text">{escape(state)}</p>
      <div class="mask-workspace"><div>
        <p data-mask-message role="status">正在加载原图…</p>{tools}
        <div class="mask-stage"><canvas aria-label="在原图上涂抹要修改的区域" tabindex="0"></canvas></div>
      </div><div>
        <form class="form-stack" {"method='post'" if target else ""} action="{target}" data-mask-form>{action_context}
          <label>修改要求<textarea name="requirement" rows="6" maxlength="32000" {"readonly" if job is not None else "required"}>{escape(requirement)}</textarea></label>
          {scenario}{submit}
        </form>
        {result}</div></div>
      <script src="/local-edit.js" defer></script></section>"""
    return views.workspace(user, "/workspace/canvas/", content, title=heading)
