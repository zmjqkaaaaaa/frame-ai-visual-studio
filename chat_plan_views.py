"""Clarification, review, and execution views for a single chat plan."""

from decimal import Decimal
from html import escape

import chat_plans
import generation
import generation_views
import views


PHASES = {"clarifying": "正在澄清", "review": "等待你确认", "executed": "正在执行", "canceled": "已取消"}
SIZES = {"1024x1024": "方版 · 1:1 · 1024 × 1024",
         "1536x1024": "横版 · 3:2 · 1536 × 1024",
         "1024x1536": "竖版 · 2:3 · 1024 × 1536"}
COUNTS = {str(n): f"{n} 张" for n in range(1, 7)}


def small_notice(error="", success=""):
    return views.notice(error, True) if error else views.notice(success)


def source_count(config, count, edit):
    price = config.get("edit_price", config["estimate_price"]) if edit else config["estimate_price"]
    known = price and config["estimate_currency"]
    if config["mode"] == "local":
        estimate = f'{Decimal(price)*count:f} {config["estimate_currency"]}' if known else "未知"
        return f"本地模拟，实际不扣费。模拟费用估算 {estimate}。"
    if known:
        estimate = Decimal(price) * count
        return f"真实服务预计调用 {count} 次，估算 {estimate:f} {config['estimate_currency']}。"
    return f"真实服务预计调用 {count} 次，费用未知。确认后可能产生费用。"


def controls(user, plan, action):
    return (f'action="/workspace/plans/{plan["id"]}/{action}/" method="post">'
            f'{views.context_input(user)}<input type="hidden" name="revision" value="{plan["revision"]}">')


def form_button(user, plan, action, text, class_name="text-button"):
    return f'<form {controls(user, plan, action)}<button class="{class_name}">{text}</button></form>'


def questions(user, plan):
    content = plan["content"]
    controls_html = []
    for key in content["questions"][:3]:
        name = chat_plans.QUESTIONS[key]
        if key in ("size", "count"):
            hint = ""
            if key == "size" and content["size_conflict"]:
                hint = '<p class="secondary-text">原要求的比例有冲突或当前服务不支持。请选择最终规格。</p>'
            if key == "count" and content["count_conflict"]:
                hint = '<p class="secondary-text">原要求的张数有冲突或超出范围。请选择 1–6 张。</p>'
            options = generation_views.options(SIZES if key == "size" else COUNTS, "")
            field = f'<select name="{key}" required><option value="">请选择</option>{options}</select>'
            controls_html.append(f'<label>{name}{field}</label>{hint}')
        elif key == "style":
            controls_html.append(f"""<label>{name}
              <input name="style" list="plan-style-options" required maxlength="160" placeholder="选一项或自行填写">
              </label><datalist id="plan-style-options">
                <option value="清新自然"><option value="极简留白"><option value="温暖生活感"><option value="高级感">
              </datalist>""")
        elif key == "conflict":
            controls_html.append(f'<label>{name}<textarea name="conflict" rows="4" required maxlength="32000"></textarea></label>')
        else:
            controls_html.append(f'<label>{name}<input name="{key}" maxlength="160" required placeholder="例如，柚子气泡水"></label>')
    custom=content.get("system_prompts",{}).get("clarify",{})
    guidance=(f'<p class="secondary-text">{escape(custom["body"])}</p>' if custom.get("revision",1)>1 else "")
    return f"""<p class="material-copy plan-brief">{escape(content["initial"])}</p>{guidance}
      <form class="form-stack plan-form" {controls(user, plan, "answers")}
        {"".join(controls_html)}
        <button class="primary-link">保存并继续</button>
      </form>"""


def photo_url(plan, ref):
    return f'/workspace/plans/{plan["id"]}/reference/?revision={plan["revision"]}&amp;source={escape(ref)}'


def summary(plan):
    content = plan["content"]
    if "styles" not in content:
        return f'<p class="material-copy plan-brief">{escape(content["initial"])}</p>'
    choices = chat_plans.image_choices(content, plan["parent_id"])
    ref = content["reference"]
    photo = f'<img src="{photo_url(plan, ref)}" alt="" loading="lazy">' if ref and ref != "none" else ""
    label = choices.get(ref, "待选择参考图")
    files = [asset for key, asset in chat_plans.text_materials(content).items() if key in content["texts"]]
    documents = "".join(f'<li>{escape(asset["title"])}</li>' for asset in files)
    materials = f"<ul>{documents}</ul>" if files else '<span class="secondary-text"> 未选用文字资料</span>'
    styles = "".join(f"<li>{escape(style)}</li>" for style in content["styles"])
    steps = "".join(f"<li>{escape(step)}</li>" for step in content["steps"])
    return f"""
      <dl class="plan-fields">
        <div><dt>最终要求</dt><dd class="plan-brief">{escape(content["requirement"])}</dd></div>
        <div><dt>尺寸 / 比例</dt><dd>{SIZES[content["size"]]}</dd></div>
        <div><dt>图片数量</dt><dd>{content["count"]} 张独立作品<ol>{styles}</ol></dd></div>
        <div><dt>使用的参考素材</dt><dd>
          <span class="reference-link">{photo}<span>{escape(label)}</span></span>{materials}
        </dd></div>
        <div><dt>执行步骤</dt><dd><ol>{steps}</ol><span class="secondary-text">完成后将结果保存至画布。</span></dd></div>
      </dl>
      <details class="chat-context">
        <summary>查看当前计划版本的项目背景</summary>
        <p class="material-copy plan-brief">{escape(content["context"]["background"] or "未填写项目背景")}</p>
      </details>
      <p class="secondary-text">{escape(source_count(content["config"], content["count"], bool(ref and ref != "none")))}</p>
    """


def editor(user, plan, fields):
    content = plan["content"]
    fields = fields or {}
    revision_matches = not fields or fields.get("revision") == str(plan["revision"])
    fields = fields if revision_matches else {}
    choices = chat_plans.image_choices(content, plan["parent_id"])
    ref = fields.get("reference", content["reference"])
    blank = '<option value="">请选择参考图</option>' if not ref or ref not in choices else ""
    image_field = "" if plan["parent_id"] else (
        '<label>上传或替换参考图<input type="file" name="image" accept="image/png,image/jpeg,image/webp"></label>'
        if content["config"]["allow_reference"] else "")
    size = generation_views.options(SIZES, fields.get("size", content["size"]))
    count = generation_views.options(COUNTS, str(fields.get("count", content["count"])))
    styles = fields.get("styles", "\n".join(content["styles"]))
    steps = fields.get("steps", "\n".join(content["steps"]))
    texts = []
    for key, asset in chat_plans.text_materials(content).items():
        selected = fields.get(f"text_{key}") == "1" if fields else key in content["texts"]
        checked = " checked" if selected else ""
        texts.append(f'<label class="check-label"><input type="checkbox" name="text_{key}" value="1"{checked}>'
                     f'{escape(asset["title"])}</label>')
    materials = f'<fieldset><legend>参考文字资料</legend>{"".join(texts)}</fieldset>' if texts else ""
    return f"""
      <form class="form-stack plan-form" enctype="multipart/form-data" {controls(user, plan, "save")}
        <label>最终要求<textarea name="requirement" rows="5" required maxlength="32000">{escape(fields.get("requirement",content["requirement"]))}</textarea></label>
        <div class="compose-options"><label>尺寸 / 比例<select name="size">{size}</select></label>
          <label>图片数量<select name="count">{count}</select></label></div>
        <label>每张的风格（每行一张）<textarea name="styles" rows="4" required maxlength="1205">{escape(styles)}</textarea></label>
        <label>参考图<select name="reference">{blank}{generation_views.options(choices, ref)}</select></label>
        {image_field}{materials}
        <label>执行步骤（每行一步）<textarea name="steps" rows="4" required maxlength="5010">{escape(steps)}</textarea></label>
        <div class="project-actions"><button class="primary-link">保存</button>
          <a class="text-button" href="/workspace/plans/{plan["id"]}/">返回计划</a></div>
      </form>"""


def progress(user, plan, rows):
    completed = sum(row["state"] == "completed" for row in rows)
    state = plan["execution_state"]
    label = "正在执行" if state in ("queued", "running") else generation_views.LABELS[state]
    detail = f'{label} · {completed}/{len(rows)} 张完成'
    return f'<p class="plan-status" role="status">{detail}</p>' + generation_views.results(user, rows)


def page(user, project, plan, *, rows=(), edit=False, changed=False, error="", notice="", fields=None):
    state = plan["state"]
    key = plan["id"]
    if state == "clarifying":
        body = questions(user, plan)
    elif state == "review" and edit:
        body = editor(user, plan, fields)
    else:
        body = summary(plan)
    if state in ("review", "clarifying"):
        actions = []
        if changed:
            body += ('<p class="empty-copy">项目背景、素材或图片服务配置已更新。'
                     '重新校验将建立新的计划版本，请核对后再继续。</p>')
            actions.append(form_button(user, plan, "refresh", "重新校验上下文"))
        if state == "review" and not edit:
            if not changed and plan["content"]["reference"] and (
                    plan["content"]["config"]["allow_reference"] or plan["content"]["reference"] == "none"):
                actions.append(form_button(user, plan, "confirm", "确认执行", "primary-link"))
            actions.append(f'<a class="text-button" href="/workspace/plans/{key}/?edit=1">修改</a>')
            actions.append(form_button(user, plan, "keep", "保存，稍后继续"))
        actions.append(form_button(user, plan, "cancel", "取消计划"))
        body += f'<div class="project-actions plan-actions">{"".join(actions)}</div>'
    if state == "executed":
        body += (f'<p class="secondary-text" data-plan-network role="status"></p>'
                 f'<section data-plan-progress="/workspace/plans/{key}/status/" aria-label="任务进度">{progress(user, plan, rows)}</section>')
    title = PHASES[state]
    if state == "executed":
        title = "计划执行记录"
    content = f"""
      <div class="plan-workspace">
        <header class="studio-header"><div>
          <h1 id="workspace-title">{title}</h1>
          <p class="secondary-text">计划 v{plan["revision"]} · {escape(project["title"])}</p>
        </div><a class="text-button" href="/workspace/?project={project["id"]}">返回聊天</a></header>
        {small_notice(error, notice)}{body}
      </div>"""
    return views.workspace(user, "/workspace/", content, title="创作计划")
