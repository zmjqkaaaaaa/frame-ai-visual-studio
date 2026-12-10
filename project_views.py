"""Screens for project settings, reference materials and the recycle bin."""

from html import escape

import views
import governance_views
import industry_views


BASE = "/workspace/projects/"


def action_button(user, path, action, label, style="text-button"):
    return f"""
      <form method="post" action="{path}">
        {views.context_input(user)}
        <button class="{style}" name="action" value="{action}">{label}</button>
      </form>
    """


def project_fields(title, background):
    return f"""
      <label>项目名称<input name="title" required maxlength="120" value="{escape(title)}"></label>
      <label>长期背景<textarea name="background" rows="5" placeholder="填写品牌定位、配色、目标人群等创作背景">{escape(background)}</textarea></label>
    """


def project_list(user, projects, selected, message="", error=False, draft=None, industry=()):
    links = []
    for project in projects:
        path = f"{BASE}{project['id']}/"
        name = escape(project["title"])
        current = '<span class="secondary-text">当前项目</span>' if selected and selected["id"] == project["id"] else ""
        links.append(f'<li>{action_button(user, path, "select", name, "text-button project-select")}{current}</li>')
    listing = f'<ul class="project-list">{"".join(links)}</ul>' if links else '<p class="empty-copy">还没有可用的项目。</p>'
    draft = draft or {}
    body = f"""
      {views.notice(message, error)}
      <a href="{BASE}trash/" class="text-button">查看回收站</a>
      {listing}
      <h2 class="member-heading">新建项目</h2>
      <form class="form-stack project-form" method="post" action="{BASE}">
        {views.context_input(user)}
        {project_fields(draft.get("title", ""), draft.get("background", ""))}
        <label>行业能力包<select name="industry">{industry_views.choices(industry,draft.get("industry",""))}</select></label>
        <button class="primary-link" name="action" value="create">创建项目</button>
      </form>
    """
    return views.workspace(user, BASE, views.panel("项目与素材", body))


def asset_cards(user, path, assets):
    cards = []
    for asset in assets:
        asset_path = f"{path}assets/{asset['id']}/"
        status = "启用中" if asset["enabled"] else "已停用"
        action, label = ("disable", "停用") if asset["enabled"] else ("enable", "重新启用")
        if asset["kind"] == "image":
            preview = f"""
              <a href="{asset_path}file/"><img src="{asset_path}file/" alt="{escape(asset['title'])}" loading="lazy"></a>
              <p class="secondary-text">{asset['width']} × {asset['height']} 像素</p>
            """
            if asset["description"]:
                preview += f'<p class="material-copy">{escape(asset["description"])}</p>'
        else:
            preview = f'<details><summary>查看文字资料</summary><p class="material-copy">{escape(asset["description"])}</p></details>'
        cards.append(f"""
          <article class="asset-card">
            <h3>{escape(asset['title'])}</h3>
            <p class="secondary-text">{status}</p>
            {preview}
            <div class="project-actions">
              {action_button(user, asset_path, action, label)}
              {action_button(user, asset_path, "trash", "移入回收站")}
            </div>
          </article>
        """)
    return f'<div class="asset-grid">{"".join(cards)}</div>' if cards else '<p class="empty-copy">还没有添加素材。</p>'


def project_page(user, project, selected, assets, canvases, message="", error=False, draft=None, recent=None, industry=(), fixed=None):
    path = f"{BASE}{project['id']}/"
    active = bool(selected and selected["id"] == project["id"])
    chosen = '<p class="secondary-text">当前项目</p>' if active else action_button(user, path, "select", "切换到此项目")
    draft = draft or {}
    updated = draft.get("action") == "update"
    title = draft.get("title", project["title"]) if updated else project["title"]
    background = draft.get("background", project["background"]) if updated else project["background"]
    conflict = f'<details><summary>查看当前已保存的背景</summary><p class="material-copy">{escape(project["background"])}</p></details>' if updated and draft.get("revision") != str(project["revision"]) else ""
    canvas_list = views.canvas_list(canvases, "这个项目还没有画布。")
    resume = (f'<a class="text-button" href="/workspace/sketches/{recent["id"]}/editor/">继续编辑 · {escape(recent["title"])}</a>'
              if recent else "")
    image_count = sum(asset["kind"] == "image" and asset["enabled"] for asset in assets)
    text_count = sum(asset["kind"] == "text" and asset["enabled"] for asset in assets)
    text_title = escape(draft.get("title", "")) if draft.get("action") == "text" else ""
    text = escape(draft.get("description", "")) if draft.get("action") == "text" else ""
    image_title = escape(draft.get("title", "")) if draft.get("action") == "image" else ""
    image_description = escape(draft.get("description", "")) if draft.get("action") == "image" else ""
    body = f"""
      {views.notice(message, error)}
      <div class="project-actions">
        <a href="{BASE}" class="text-button">返回项目列表</a>
        <a href="{BASE}trash/" class="text-button">查看回收站</a>
        {chosen}
      </div>
      {governance_views.picker(project["id"],"project")}
      {industry_views.project_panel(user,path,industry,fixed)}
      <form class="form-stack project-form" method="post" action="{path}">
        {views.context_input(user)}
        <input type="hidden" name="revision" value="{project['revision']}">
        {project_fields(title, background)}
        {conflict}
        <button class="primary-link" name="action" value="update">保存项目背景</button>
      </form>
      <section class="project-section" id="materials">
        <h2>参考素材</h2>
        <p class="secondary-text">启用中的参考图 {image_count} / 4 张，文字资料 {text_count} / 20 份。</p>
        <div class="project-forms">
          <form class="form-stack" method="post" action="{path}assets/" enctype="multipart/form-data" data-reference-upload>
            {views.context_input(user)}
            <input type="hidden" name="action" value="image">
            <h3>上传参考图</h3>
            <label>图片文件<input type="file" name="image" required accept="image/png,image/jpeg,image/webp"></label>
            <p class="secondary-text">PNG、JPEG 或 WebP，单张最多 5 MB 和 3200 万像素。</p>
            <label>图片名称<input name="title" value="{image_title}" placeholder="留空时使用文件名"></label>
            <label>图片说明<textarea name="description" rows="2">{image_description}</textarea></label>
            <button class="primary-link" type="submit">上传参考图</button>
            <p class="secondary-text" data-upload-status role="status"></p>
          </form>
          <form class="form-stack" method="post" action="{path}assets/">
            {views.context_input(user)}
            <input type="hidden" name="action" value="text">
            <h3>添加文字资料</h3>
            <label>资料名称<input name="title" required value="{text_title}"></label>
            <label>文字资料<textarea name="description" required rows="5" placeholder="最多 4000 字">{text}</textarea></label>
            <button class="primary-link" type="submit">添加文字资料</button>
          </form>
        </div>
        {asset_cards(user, path, assets)}
      </section>
      <section class="project-section">
        <h2>项目画布</h2>
        {action_button(user, path, "new_canvas", "新建画布")}
        {resume}
        {canvas_list}
      </section>
      <section class="project-section">
        <h2>项目产物</h2>
        <a class="text-button" href="/workspace/outputs/?project={project['id']}">查看项目产物</a>
        <a class="text-button" href="/workspace/?project={project['id']}">查看聊天与生成画布</a>
      </section>
      <section class="project-section">
        <h2>回收项目</h2>
        <p class="secondary-text">项目移入回收站后，恢复项目即可重新访问其中的画布与素材。</p>
        {action_button(user, path, "trash", "将项目移入回收站")}
      </section>
    """
    return views.workspace(user, BASE, views.panel(project["title"], body), title=project["title"])


def recycle_bin(user, projects, assets, message="", error=False):
    project_rows = "".join(
        f'<li><span>{escape(project["title"])}</span>{action_button(user, f"{BASE}{project["id"]}/", "restore", "恢复项目")}</li>'
        for project in projects
    )
    asset_rows = []
    for asset in assets:
        title = escape(asset["title"])
        parent = escape(asset["project_title"])
        path = f"{BASE}{asset['project_id']}/assets/{asset['id']}/"
        action = '<span class="secondary-text">请先恢复所属项目</span>' if asset["project_trashed"] else action_button(user, path, "restore", "恢复素材")
        asset_rows.append(f'<li><span>{title} <small class="secondary-text">· {parent}</small></span>{action}</li>')
    occupied = f'<ul class="project-list">{project_rows}</ul>' if project_rows else '<p class="empty-copy">暂无回收的项目。</p>'
    references = f'<ul class="project-list">{"".join(asset_rows)}</ul>' if asset_rows else '<p class="empty-copy">暂无单独回收的素材。</p>'
    body = f"""
      {views.notice(message, error)}
      <a class="text-button" href="{BASE}">返回项目列表</a>
      <h2 class="member-heading">项目</h2>
      {occupied}
      <h2 class="member-heading">参考素材</h2>
      {references}
    """
    return views.workspace(user, BASE, views.panel("回收站", body), title="回收站")
