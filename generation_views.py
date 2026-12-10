"""Chat, confirmation and the generated-image canvas."""

from html import escape
import json
from uuid import uuid4

import generation
import costs
import artifact_views
import views
import governance_views


LABELS = {
    "waiting_confirmation": "待确认", "queued": "排队中", "running": "生成中", "completed": "完成",
    "failed": "失败", "unknown": "结果未知", "interrupted": "执行中断", "canceled": "已取消",
}


def options(values, selected):
    return "".join(
        f'<option value="{escape(value)}"{" selected" if value == selected else ""}>{escape(label)}</option>'
        for value, label in values.items()
    )


def settings_page(user, config, message="", error=False, bailian_preset=False, draft=None):
    if bailian_preset:
        config = dict(config, mode="remote", endpoint="", model="qwen-image-3.0", size="1024x1024",
                      allow_reference=True, allow_mask=False, has_secret=False, estimate_currency="CNY",
                      estimate_price="0.18", edit_price="0.20")
    if draft:
        original = config
        config = dict(config, endpoint=draft.get("endpoint", ""), model=draft.get("model", ""),
                      mode=draft.get("mode"), size=draft.get("size"),
                      allow_reference=draft.get("reference") == "1", allow_mask=draft.get("mask") == "1",
                      estimate_currency=draft.get("currency"), estimate_price=draft.get("price", ""),
                      edit_price=draft.get("edit_price", ""), id=draft.get("revision", original["id"]))
        config["has_secret"] = original["has_secret"] and config["endpoint"].rstrip("/") == original["endpoint"]
    key_hint = "•••••••• 已配置" if config["has_secret"] else "尚未配置"
    bailian_help = ("""<p class="secondary-text">已预填华北2（北京）的模型和估算价。
      服务地址请复制该密钥所属业务空间的 API Host，并以 /compatible-mode/v1 结尾。
      若使用其它地域，请按对应价格更新估算。此配置支持参考图修改，蒙版关闭。</p>"""
                    if bailian_preset else '<p><a class="text-button" href="?preset=bailian">使用百炼千问图像（北京）预设</a></p>')
    body = f"""
      {views.notice(message, error)}
      {bailian_help}
      <form class="form-stack service-form" method="post" action="/workspace/settings/images/">
        {views.context_input(user)}
        <input type="hidden" name="revision" value="{escape(str(config['id']))}">
        <label>运行模式<select name="mode">{options(generation.MODES, config["mode"])}</select></label>
        <p class="secondary-text">本地模拟无需密钥。真实模式只在用户确认后请求配置的图片服务。</p>
        <label>服务地址<input name="endpoint" value="{escape(config['endpoint'])}" placeholder="https://api.openai.com/v1"></label>
        <label>模型<input name="model" value="{escape(config['model'])}" placeholder="填写服务商的图片模型标识"></label>
        <label>API 密钥<input type="password" name="secret" autocomplete="new-password" placeholder="{key_hint}"></label>
        <p class="secondary-text">同一服务地址可留空沿用既有密钥。更换地址时请填入新服务的密钥。</p>
        <label>默认尺寸<select name="size">{options({s: s for s in generation.SIZES}, config["size"])}</select></label>
        <label class="check-label"><input type="checkbox" name="reference" value="1"{' checked' if config["mode"] == "remote" and config["allow_reference"] else ''}>模型支持一张参考图</label>
        <label class="check-label"><input type="checkbox" name="mask" value="1"{' checked' if config["mode"] == "remote" and config["allow_mask"] else ''}>模型支持带蒙版局部改图</label>
        <label>费用币种<select name="currency">{options(costs.CURRENCIES,config["estimate_currency"] or "CNY")}</select></label>
        <label>生图单次价格<input name="price" inputmode="decimal" value="{escape(config['estimate_price'])}" placeholder="未知时留空"></label>
        <label>改图单次价格<input name="edit_price" inputmode="decimal" value="{escape(config['edit_price'])}" placeholder="含参考图和蒙版改图，未知时留空"></label>
        <p class="secondary-text">本地模拟也可填写价格，用来核对费用台账中的模拟记录。真实调用与模拟费用分别汇总。</p>
        <button class="primary-link" type="submit">保存图片服务</button>
      </form>
    """
    return views.workspace(user, "/workspace/settings/images/", views.panel("图片服务", body))


def query_timeline(db, user, project_id):
    return db.execute("""
        SELECT b.id,b.quantity,b.size,b.reference_name,b.confirmed_at,b.scenario,r.state,r.snapshot,s.mode,s.model,
               cp.id AS plan_id
        FROM image_batches b JOIN creation_requests r ON r.id=b.id JOIN projects p ON p.id=r.project_id
        JOIN image_settings s ON s.id=b.settings_id
        LEFT JOIN chat_plans cp ON cp.batch_id=b.id
        WHERE p.id=? AND p.owner_id=? AND p.trashed_at IS NULL
          AND json_extract(r.snapshot,'$.creative.workflow') IS NULL
          AND json_extract(r.snapshot,'$.creative.evaluation') IS NULL
          AND NOT EXISTS(SELECT 1 FROM canvas_batch_members m JOIN canvas_batches bulk ON bulk.id=m.plan_id
                         WHERE m.batch_id=b.id AND bulk.state='pending')
        ORDER BY b.rowid DESC
    """, (project_id, user["id"])).fetchall()


def query_results(db, user, project_id, canvas_id=None, *, batch_id=None):
    return db.execute("""
        SELECT j.id,j.batch_id,j.ordinal,j.style,j.state,j.error,j.detail,j.retryable,
               j.attempts,j.width,j.height,b.size,b.reference_name,b.reference_type,r.snapshot,s.mode,r.sketch_id,
               k.project_id,a.removed_at,e.batch_id AS masked_edit
        FROM image_jobs j JOIN image_batches b ON b.id=j.batch_id JOIN creation_requests r ON r.id=b.id
        JOIN sketches k ON k.id=r.sketch_id JOIN projects p ON p.id=k.project_id
        JOIN image_settings s ON s.id=b.settings_id
        LEFT JOIN image_archive a ON a.source_job=j.id
        LEFT JOIN local_image_edits e ON e.batch_id=b.id
        WHERE p.owner_id=? AND k.owner_id=?
          AND json_extract(r.snapshot,'$.creative.workflow') IS NULL
          AND json_extract(r.snapshot,'$.creative.evaluation') IS NULL
          AND ((? IS NULL AND p.id=? AND p.trashed_at IS NULL AND a.removed_at IS NULL)
               OR (j.batch_id=? AND r.project_id=?))
          AND (? IS NULL OR k.id=?)
        ORDER BY b.rowid DESC,j.ordinal
    """, (user["id"], user["id"], batch_id, project_id, batch_id, project_id, canvas_id, canvas_id)).fetchall()


def reference_label(row, snapshot):
    names = [item["title"] for item in snapshot["assets"] if item["kind"] == "image"]
    if row["reference_name"]:
        names.append(row["reference_name"])
    return names[0] if names else ""


def button(user, action, label, style="primary-link"):
    return f'<form method="post" action="{action}">{views.context_input(user)}<button class="{style}">{label}</button></form>'


def timeline(user, rows, plans=()):
    if not rows and not plans:
        return '<p class="empty-copy">还没有创作记录。输入要求即可开始。</p>'
    labels = {"clarifying": "正在澄清", "review": "等待你确认", "canceled": "已取消"}
    messages = [f"""<article class="chat-entry">
      <p class="chat-requirement">{escape(plan["requirement"])}</p>
      <p class="secondary-text">计划 v{plan["revision"]} · <strong>{labels[plan["state"]]}</strong></p>
      <a class="text-button" href="/workspace/plans/{plan["id"]}/">{"查看历史" if plan["state"] == "canceled" else "继续计划"}</a>
      </article>""" for plan in plans]
    for row in rows:
        snapshot = json.loads(row["snapshot"])
        batch = f"/workspace/chat/{row['id']}/"
        reference = reference_label(row, snapshot)
        thumbnail = f'<a href="{batch}reference/" class="reference-link"><img src="{batch}reference/" alt=""><span>{escape(reference)}</span></a>' if reference else ""
        details = f'{generation.MODES[row["mode"]]} · {row["quantity"]} 张 · {row["size"]}'
        actions = ""
        if row["state"] == "waiting_confirmation":
            explanation = (f'将向 {escape(row["model"])} 发送最多 {row["quantity"]} 次图片请求，可能产生费用。'
                           if row["mode"] == "remote" else "模拟图片会带独立标记，仅用于验证流程。")
            if row["quantity"] > 1:
                explanation += " 风格：" + "、".join(generation.STYLES[:row["quantity"]]) + "。"
            background = escape(snapshot["background"]) or "未填写项目背景"
            source_counts = f'启用素材 {len(snapshot["assets"])} 份，历史用户要求 {len(snapshot["recent_user_requirements"])} 条。'
            actions = f"""
              <p class="secondary-text">{explanation}</p>
              <details class="chat-context"><summary>查看提交时的上下文</summary>
                <p class="material-copy">{background}</p><p class="secondary-text">{source_counts}</p>
              </details>
              <div class="project-actions">
                {button(user, batch + "confirm/", "确认生成")}
                {button(user, batch + "cancel/", "取消提交", "text-button")}
              </div>
            """
        elif row["plan_id"]:
            actions = f'<a class="text-button" href="/workspace/plans/{row["plan_id"]}/">查看计划与进度</a>'
        messages.append(f"""
          <article class="chat-entry">
            <p class="chat-requirement">{escape(snapshot['current_requirement'])}</p>
            {thumbnail}
            <p class="secondary-text">{details} · <strong>{LABELS[row['state']]}</strong></p>
            {actions}
          </article>
        """)
    return "".join(messages)


def results(user, rows, back="studio"):
    sections = []
    for mode, label in (("remote", "真实服务画布"), ("local", "本地模拟画布")):
        cards = []
        for row in rows:
            if row["mode"] != mode:
                continue
            snapshot = json.loads(row["snapshot"])
            source = reference_label(row, snapshot)
            image_id = row["id"]
            status = LABELS[row["state"]]
            category = f'<p class="result-error">{escape(row["error"])}</p>' if row["error"] else ""
            detail = f'<p class="secondary-text">{escape(row["detail"])}</p>' if row["detail"] else ""
            if row["removed_at"]:
                display = '<p class="secondary-text">作品在产物回收站。</p>'
                actions = ""
            elif row["state"] == "completed":
                preview = f"/workspace/artworks/{image_id}/"
                display = f"""
                  <a href="{preview}"><img class="generated-picture" src="/workspace/images/{image_id}/file/"
                    alt="{escape(snapshot['current_requirement'])}" loading="lazy"></a>
                  <p class="secondary-text">实际 {row['width']} × {row['height']} · 要求 {row['size']}</p>
                """
                actions = (
                    f'<a class="text-button" href="/workspace/?project={row["project_id"]}&amp;base={image_id}">在这个基础上改</a>'
                    + artifact_views.action(user,image_id,"delete","移入产物回收站",back)
                )
            else:
                display = ""
                actions = ""
            retry = ""
            if row["retryable"] and not row["masked_edit"]:
                retry = f"""
                  <form method="post" action="/workspace/images/{image_id}/retry/">
                    {views.context_input(user)}
                    <input type="hidden" name="attempt" value="{row['attempts']}">
                    <button class="text-button">重试这张</button>
                  </form>
                """
            reference = (f'<a class="text-button" href="/workspace/chat/{row["batch_id"]}/reference/">参考图：{escape(source)}</a>'
                         if source else "")
            style = "局部改图" if row["masked_edit"] else escape(row["style"]) if row["style"] else "单张作品"
            movement = f'<a class="text-button" href="/workspace/sketches/{row["sketch_id"]}/editor/">打开画布</a>'
            if row["masked_edit"]:
                movement += f'<a class="text-button" href="/workspace/local-edits/{row["masked_edit"]}/">查看蒙版与记录</a>'
            cards.append(f"""
              <article class="result-card" data-state="{row['state']}">
                <header><strong>{style}</strong><span>{status}</span></header>
                <p class="secondary-text result-caption" title="{escape(snapshot['current_requirement'])}">{escape(snapshot['current_requirement'])}</p>
                {display}{category}{detail}
                <div class="project-actions">{reference}{movement}{actions}{retry}</div>
              </article>
            """)
        if cards:
            sections.append(f'<section class="image-group"><h3>{label}</h3><div class="result-grid">{"".join(cards)}</div></section>')
    return "".join(sections) if sections else '<p class="empty-copy">确认提交后，任务状态和生成图片会显示在这里。</p>'


def chat_page(user, project, config, chunks=None, message="", draft=None, base=None,canvas_id=""):
    if project is None:
        content = views.panel("聊天创作", '<a class="text-button" href="/workspace/projects/">先创建或恢复一个项目</a>')
        return views.workspace(user, "/workspace/", content, title="聊天创作")
    draft = draft or {}
    sim = config["mode"] == "local"
    scenarios = f'<label>模拟场景<select name="scenario">{options(generation.SCENARIOS, draft.get("scenario", "normal"))}</select></label>' if sim else ""
    reference = '<label>上传参考图<input type="file" name="image" accept="image/png,image/jpeg,image/webp"></label>' if config["allow_reference"] else ""
    button_label = "发送创作要求"
    if base:
        reference = f"""
          <input type="hidden" name="parent_id" value="{base['id']}">
          <a href="/workspace/artworks/{base['id']}/" class="reference-link">
            <img src="/workspace/artworks/{base['id']}/thumb/" alt="">原图 · {escape(base['description'][:100])}
          </a>
          <a href="/workspace/?project={project['id']}" class="text-button">清除原图选择</a>
        """
        button_label = "发送修改要求"
    notice = ("本地模拟 · 图像带有永久模拟标记。"
              if sim else f'真实服务 · {escape(config["model"])} · 发起前需要你的费用授权。')
    counts = {"auto": "从要求识别"} | {str(i): str(i) + " 张" for i in range(1, 7)}
    sizes = {"": "从要求识别"} | {value: f"{name} · {value}" for value, name in generation.SIZES.items()}
    def quote(amount):
        return f'{amount} {config["estimate_currency"]}' if amount and config["estimate_currency"] else "未知"
    estimate = (f'改图 {quote(config["edit_price"])}' if base else
                f'生图 {quote(config["estimate_price"])}，改图 {quote(config["edit_price"])}')
    consent = "" if sim else f"""
      <label class="check-label"><input type="checkbox" name="authorize_direct" value="1">
        明确的单张需求可直接执行。我授权发送 1 次真实请求（{escape(estimate)}，按服务商计费）。</label>
    """
    content = f"""
      <div class="creation-studio" data-generation-project="{project['id']}" data-chat-canvas="{escape(canvas_id)}">
        <section class="chat-column">
          <header class="studio-header">
            <h1 id="workspace-title">聊天创作</h1>
            <a class="text-button" href="/workspace/projects/{project['id']}/">{escape(project['title'])}</a>
          </header>
          <p class="secondary-text">{notice}</p>
          <button type="button" class="text-button" data-chat-bulk data-editor-project="{project['id']}">从画布批量处理</button>
          {views.notice(message, True)}
          <form class="form-stack chat-composer" method="post" enctype="multipart/form-data"
                action="/workspace/chat/prepare/" data-reference-upload data-submit-label="正在判断是否需要澄清…">
            {views.context_input(user)}
            <input type="hidden" name="project_id" value="{project['id']}">
            <input type="hidden" name="request_id" value="{escape(draft.get('request_id', '') or uuid4().hex)}">
            <input type="hidden" name="config_revision" value="{config["id"]}">
            <label>创作要求<textarea name="requirement" rows="4" required placeholder="例如，为春季上新生成 3 个风格的海报">{escape(draft.get('requirement',''))}</textarea></label>
            <button type="button" class="text-button" data-chat-workflow>@ 工作流</button>
            {reference}
            <p class="secondary-text">每次最多使用 1 张参考图，项目中启用的图片也计入上限。</p>
            <div class="compose-options">
              <label>尺寸<select name="size">{options(sizes, draft.get("size") or "")}</select></label>
              <label>张数<select name="count">{options(counts, draft.get("count") or "auto")}</select></label>
              {scenarios}
            </div>
            {consent}
            <button class="primary-link" type="submit">{button_label}</button>
            <p class="secondary-text" data-upload-status role="status"></p>
          </form>
          {governance_views.picker(project["id"],"chat")}
          <div class="chat-timeline" id="chat-timeline" data-image-feed>{chunks["feed"]}</div>
          <div data-chat-runs></div>
          <dialog class="workflow-dialog workflow-drawer" data-chat-workflow-dialog>
            <div data-chat-workflow-body></div><form method="dialog"><button class="text-button">关闭</button></form></dialog>
        </section>
        <section class="result-column">
          <header class="studio-header"><h2>生成画布</h2></header>
          <p class="secondary-text" data-generation-status role="status"></p>
          <div class="image-results" data-image-results>{chunks["results"]}</div>
        </section>
      </div>
      <link rel="stylesheet" href="/workflow.css"><script src="/workflow-input.js" defer></script>
    """
    return views.workspace(user, "/workspace/", content, title="聊天创作")
