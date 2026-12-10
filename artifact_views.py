"""Project gallery, version comparison and the image recycle bin."""

from html import escape
from urllib.parse import urlencode

import artifacts
import views


OUTPUTS = "/workspace/outputs/"
ARCHIVE = "/workspace/artworks/"


def url(path, filters=None, **changes):
    values = (filters or {}) | changes
    query = urlencode({name: value for name,value in values.items() if value != "" and value is not None})
    return escape(path + ("?" + query if query else ""))


def action(user, image_id, verb, label, back="catalog"):
    return f"""
      <form method="post" action="{ARCHIVE}{image_id}/{verb}/">
        {views.context_input(user)}
        <input type="hidden" name="back" value="{back}">
        <button class="text-button" type="submit">{label}</button>
      </form>
    """


def card(user, row, filters=None, back="catalog"):
    image_id = row["id"]
    name = escape(row["description"][:140])
    preview = url(f"{ARCHIVE}{image_id}/",filters)
    issue = f'<p class="result-error">{escape(row["issue"])}</p>' if row["issue"] else ""
    style = " · " + escape(row["style"]) if row["style"] else ""
    badge = " · 本地模拟" if row["simulation"] else ""
    return f"""
      <article class="archive-card">
        <a href="{preview}" class="archive-tile">
          <img src="{ARCHIVE}{image_id}/thumb/" alt="{name}" loading="lazy">
          <span>{name}</span>
        </a>
        <p class="secondary-text">{artifacts.ORIGINS[row["origin"]]}{style}{badge} · {row['width']} × {row['height']}</p>
        <p class="secondary-text">{escape(row["canvas_title"])} · <time>{row["created_at"]} UTC</time></p>
        {issue}
        <div class="project-actions">
          <a class="text-button" href="{ARCHIVE}{image_id}/download/">下载</a>
          {action(user,image_id,"delete","移入产物回收站",back)}
        </div>
      </article>
    """


def cards(user, rows, filters=None, back="catalog"):
    return '<div class="archive-grid">' + "".join(card(user,row,filters,back) for row in rows) + '</div>'


def groups_for(rows, layout):
    if layout == "images":
        return [[row] for row in rows]
    by_root = {}
    for row in rows:
        by_root.setdefault(row["root_id"], []).append(row)
    return list(by_root.values())


def render_groups(user, groups, filters):
    markup = []
    for group in groups:
        first = group[0]
        others = group[1:]
        extra = ""
        if others:
            extra = f'<details class="archive-versions"><summary>展开其余 {len(others)} 张版本</summary>{cards(user,others,filters)}</details>'
        markup.append(f'<div class="archive-family">{card(user,first,filters)}{extra}</div>')
    return '<div class="archive-grid">' + "".join(markup) + '</div>'


def gallery(user, project, canvases, rows, filters, pending, notice="", error=False):
    if project is None:
        empty = '<a class="text-button" href="/workspace/projects/">先创建或恢复一个项目</a>'
        return views.workspace(user, OUTPUTS, views.panel("项目产物", empty))
    group = filters["layout"] == "versions"
    older = filters["sort"] == "old"
    canvas_options = "".join(
        f'<option value="{row["id"]}"{" selected" if row["id"] == filters["canvas"] else ""}>{escape(row["title"])}</option>'
        for row in canvases
    )
    limit = filters["page"] * artifacts.PAGE_SIZE
    all_groups = groups_for(rows,filters["layout"])
    selected = all_groups[:limit]
    listings = []
    for simulated, title in ((False,"作品"),(True,"本地模拟结果")):
        subset = [[row for row in family if bool(row["simulation"]) == simulated] for family in selected]
        subset = [family for family in subset if family]
        if subset:
            listings.append(f'<section class="archive-section"><h2>{title}</h2>{render_groups(user,subset,filters)}</section>')
    empty = '<p class="empty-copy">这个项目没有符合条件的产物。</p>'
    load = f'<a class="primary-link" href="{url(OUTPUTS,filters,page=filters["page"]+1)}">加载更多</a>' if len(all_groups) > limit else ""
    upload_form = upload_block(user,project,canvases)
    body = f"""
      {views.notice(notice,error)}
      <div class="archive-tools project-actions">
        <a class="text-button" href="/workspace/projects/{project['id']}/">返回项目</a>
        <a class="text-button" href="{url(ARCHIVE+'trash/', project=project['id'])}">产物回收站</a>
        <a class="text-button" href="{url(OUTPUTS,filters)}">刷新产物</a>
      </div>
      <p class="secondary-text">生成中与排队任务 {pending} 个</p>
      <form method="get" action="{OUTPUTS}" class="archive-filters form-stack">
        <input type="hidden" name="project" value="{project['id']}">
        <label>画布<select name="canvas"><option value="">全部画布</option>{canvas_options}</select></label>
        <label>搜索<input name="q" value="{escape(filters['q'])}" placeholder="描述、风格或图中文字"></label>
        <label>时间<select name="sort"><option value="new">最新优先</option>
          <option value="old"{' selected' if older else ''}>最早优先</option></select></label>
        <label>展示方式<select name="layout"><option value="versions">按版本折叠</option>
          <option value="images"{' selected' if not group else ''}>全部图片</option></select></label>
        <button class="primary-link">应用筛选</button>
      </form>
      {upload_form}
      {"".join(listings) or empty}
      <div class="archive-more">{load}</div>
    """
    return views.workspace(user, OUTPUTS, views.panel("项目产物",body,project["title"]))


def upload_block(user, project, canvases):
    if not canvases:
        return ""
    options = "".join(f'<option value="{row["id"]}">{escape(row["title"])}</option>' for row in canvases)
    return f"""
      <details class="archive-upload"><summary>上传作品到画布</summary>
        <form class="form-stack" method="post" action="{ARCHIVE}upload/" enctype="multipart/form-data"
              data-reference-upload data-submit-label="正在校验并保存作品…">
          {views.context_input(user)}
          <input type="hidden" name="project_id" value="{project['id']}">
          <label>所属画布<select name="canvas_id">{options}</select></label>
          <label>作品图片<input name="image" type="file" required accept="image/png,image/jpeg,image/webp"></label>
          <label>描述<input name="description" placeholder="留空时使用文件名"></label>
          <button class="primary-link">保存上传作品</button>
          <p class="secondary-text" role="status" data-upload-status></p>
        </form>
      </details>
    """


def trash(user, project, rows, message="", error=False):
    items = "".join(f"""
      <li><div><strong>{escape(row["description"][:140])}</strong>
        <p class="secondary-text">{artifacts.ORIGINS[row["origin"]]} · {escape(row["canvas_title"])}
        · {row["width"]} × {row["height"]} · {row["removed_at"]} UTC</p></div>
        {action(user,row["id"],"restore","恢复产物")}
      </li>
    """ for row in rows)
    content = f'<ul class="project-list">{items}</ul>' if items else '<p class="empty-copy">这个项目的产物回收站是空的。</p>'
    project_id = project["id"] if project else ""
    body = f"""
      {views.notice(message,error)}
      <a class="text-button" href="{url(OUTPUTS,project=project_id)}">返回项目产物</a>
      {content}
    """
    return views.workspace(user,OUTPUTS,views.panel("产物回收站",body,project["title"] if project else ""))


def preview(user, row, versions, filters, neighbors, compared=None, message="", error=False, sources=()):
    image_id = row["id"]
    path = f"{ARCHIVE}{image_id}/"
    title = escape(row["description"][:140])
    previous, following = neighbors
    arrows = "".join(
        f'<a class="text-button" data-preview-{direction} href="{url(f"{ARCHIVE}{target}/",filters)}">{label}</a>' if target
        else f'<span class="secondary-text">{label}</span>'
        for target,direction,label in ((previous,"previous","上一张"),(following,"next","下一张"))
    )
    parent = ""
    if row["parent_id"]:
        if row["parent_removed"]:
            parent = '<p class="secondary-text">来源原图在产物回收站，版本关系已保留。</p>'
        else:
            parent = f'<p>来源原图 <a class="text-button" href="{url(f"{ARCHIVE}{row["parent_id"]}/",filters)}">{escape(row["parent_description"][:100])}</a></p>'
    if len(sources) > 1:
        links = []
        for source in sources:
            name = escape(source["description"][:100])
            if source["removed_at"]:
                links.append(f'<li>{name} · 已回收</li>')
            else:
                links.append(f'<li><a class="text-button" href="{ARCHIVE}{source["id"]}/">{name}</a></li>')
        parent = f'<details><summary>画框来源图片（{len(sources)} 张）</summary><ul>{"".join(links)}</ul></details>'
    format_name=artifacts.MIME_SUFFIX[row["media_type"]].upper()
    issue = f'<p class="result-error">{escape(row["issue"])}</p>' if row["issue"] else ""
    simulated = " · 本地模拟" if row["simulation"] else ""
    second = ""
    if compared:
        other_mode = " · 本地模拟" if compared["simulation"] else ""
        second = f"""
          <figure><img src="{ARCHIVE}{compared["id"]}/file/" alt="{escape(compared["description"][:140])}">
          <figcaption>对比版本 · {artifacts.ORIGINS[compared["origin"]]}{other_mode} · {compared["width"]} × {compared["height"]}</figcaption></figure>
        """
    comparison = ""
    if versions:
        choices = "".join(
            f'<option value="{r["id"]}"{" selected" if compared and r["id"]==compared["id"] else ""}>{artifacts.ORIGINS[r["origin"]]} · {escape(r["description"][:80])}</option>'
            for r in versions
        )
        fields = "".join(f'<input type="hidden" name="{name}" value="{escape(str(value))}">' for name,value in filters.items())
        comparison = f"""
          <form class="form-stack archive-compare" method="get" action="{path}">
            {fields}
            <label>选择对比版本<select name="compare"><option value="">仅看当前图片</option>{choices}</select></label>
            <button class="primary-link">查看对比</button>
          </form>
        """
    body = f"""
      {views.notice(message,error)}
      <div class="project-actions preview-toolbar" data-artwork-preview>
        <a class="text-button" href="{url(OUTPUTS,filters)}">返回项目产物</a>
        {arrows}
        <a class="text-button" href="{path}download/">下载原图</a>
        <a class="text-button" href="/workspace/sketches/{row['canvas_id']}/editor/">打开所属画布</a>
        <a class="primary-link" href="{url('/workspace/',project=row['project_id'],base=image_id)}">在这个基础上改</a>
      </div>
      {comparison}
      <div class="preview-images">
        <figure><a href="{path}file/"><img src="{path}file/" alt="{title}"></a>
          <figcaption>当前图片 · {artifacts.ORIGINS[row['origin']]}{simulated} · {row['width']} × {row['height']} · {format_name}</figcaption></figure>
        {second}
      </div>
      {issue}
      <p class="material-copy">{escape(row['description'])}</p>
      <p class="secondary-text">项目 {escape(row['project_title'])} · 画布 {escape(row['canvas_title'])}
        · 创建于 <time>{row['created_at']} UTC</time></p>
      {parent}
      <div class="project-actions">
        {action(user,image_id,"export","保存 PNG 导出副本","preview")}
        {action(user,image_id,"delete","移入产物回收站","preview")}
      </div>
      <form class="form-stack" method="post" action="{path}text/">
        {views.context_input(user)}
        <input type="hidden" name="revision" value="{row['text_revision']}">
        <label>图中文字<textarea name="text" rows="3" placeholder="填写可用于搜索的图片文字">{escape(row['text_content'])}</textarea></label>
        <button class="primary-link">保存文字档案</button>
      </form>
    """
    return views.workspace(user,OUTPUTS,views.panel("产物预览",body))
