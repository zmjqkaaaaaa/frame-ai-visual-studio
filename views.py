"""Build the small server-rendered FRAME interface."""

from html import escape
from pathlib import Path
import re
from uuid import uuid4


WEB = Path(__file__).resolve().parent / "web"
LANDING_DESTINATIONS = {
    "chat": "/workspace/",
    "canvas": "/workspace/canvas/",
    "projects": "/workspace/projects/",
    "costs": "/workspace/costs/",
    "workflow": "/workspace/workflows/",
}
SECTIONS = {
    "/workspace/": ("首页", "通过导航浏览各工作区。"),
    "/workspace/projects/": ("项目", "管理项目背景与参考素材。"),
    "/workspace/canvas/": ("画布", ""),
    "/workspace/workflows/": ("工作流", ""),
    "/approvals/": ("审批", ""),
    "/workspace/outputs/": ("产物", ""),
    "/workspace/costs/": ("费用", ""),
    "/workspace/learning/": ("学习后台", ""),
    "/workspace/users/": ("用户", ""),
    "/workspace/password/": ("密码", ""),
    "/workspace/settings/images/": ("图片服务", ""),
    "/workspace/settings/workflow-text/": ("文案模型", ""),
    "/workspace/admin-assets/": ("管理后台", ""),
}

REASONS = {
    "required": "请登录后进入工作台。",
    "expired": "登录会话已过期，请重新登录。",
    "disabled": "账号已停用，请联系管理员。",
    "password_changed": "密码已更改，请用新密码重新登录。",
    "signed_out": "你已退出登录。",
    "initialized": "初始管理员已经创建，请登录。",
}


def template(filename, **values):
    source = (WEB / filename).read_text(encoding="utf-8")
    return re.sub(r"\{\{([a-z_]+)\}\}", lambda match: values[match[1]], source)


def notice(message, error=False):
    if not message:
        return ""
    role = 'role="alert"' if error else 'role="status"'
    style = " notice-error" if error else ""
    return f'<p class="notice{style}" {role}>{escape(message)}</p>'


def context_input(user):
    return f'<input type="hidden" name="page_context" value="{user["page_context"]}">'


def credentials(label="密码", autocomplete="new-password", username=""):
    password_rules = ' minlength="10" maxlength="128"' if autocomplete == "new-password" else ' maxlength="128"'
    return f"""
      <label>账号<input name="username" required maxlength="32" autocomplete="username"
                   autocapitalize="none" spellcheck="false" value="{escape(username)}"></label>
      <label>{label}<input type="password" name="password" required{password_rules}
                     autocomplete="{autocomplete}"></label>
    """


def auth(setup=False, message="", error=False, username="", destination="", request_id=""):
    title = "创建管理员账号" if setup else "登录 FRAME"
    description = ("首次启动，请创建本机工作台的管理员。账号可使用 3–32 位英文字母、数字或下划线，密码为 10–128 个字符。"
                   if setup else "使用管理员分配的账号或你的管理员账号登录。")
    fields = credentials(autocomplete="new-password" if setup else "current-password", username=username)
    if destination in LANDING_DESTINATIONS:
        fields += f'<input name="open" type="hidden" value="{destination}">'
    if destination == "workflow":
        fields += f'<input name="request_id" type="hidden" value="{escape(request_id or uuid4().hex)}">'
        description += " 继续后会新建一个工作流并打开设计页。"
    action = "/setup/" if setup else "/login/"
    button = "创建并进入工作台" if setup else "登录"
    return template("auth.html", title=title, description=description, feedback=notice(message, error),
                    action=action, fields=fields, button=button)


def landing(user, ready):
    destinations = {key: path if user else f"/login/?open={key}"
                    for key, path in LANDING_DESTINATIONS.items()}
    if user:
        workflow = f"""<form method="post" action="/workspace/workflows/new/" class="landing-inline">
          {context_input(user)}<input type="hidden" name="open" value="workflow">
          <input type="hidden" name="request_id" value="{uuid4().hex}">
          <button class="landing-arrow">新建工作流 <span aria-hidden="true">↗</span></button>
        </form>"""
    else:
        workflow = f'<a class="landing-arrow" href="{destinations["workflow"]}">新建工作流 <span aria-hidden="true">↗</span></a>'
    return template("index.html", chat=destinations["chat"], canvas=destinations["canvas"],
                    projects=destinations["projects"], costs=destinations["costs"], workflow=workflow,
                    entry="/workspace/" if ready else "/setup/",
                    entry_label="进入工作台" if ready else "首次启动 · 创建管理员")


def workspace(user, path, content=None, title=None, editor=False):
    navigation = []
    for target, (label, _) in SECTIONS.items():
        if target in ("/workspace/users/", "/workspace/settings/images/", "/workspace/settings/workflow-text/",
                      "/workspace/admin-assets/") and user["role"] != "admin":
            continue
        current = ' aria-current="page"' if path == target else ""
        navigation.append(f'<a href="{target}"{current}>{escape(label)}</a>')

    if title is None:
        title = SECTIONS[path][0]
    if content is None:
        content = f"""
          <div class="empty-state">
            <div class="empty-mark" aria-hidden="true"><span></span></div>
            <h1 id="workspace-title">{escape(title)}</h1>
            <p>{escape(SECTIONS[path][1])}</p>
          </div>
        """
    role = "管理员" if user["role"] == "admin" else "成员"
    return template("workspace.html", title=escape(title), content=content, role=role,
                    navigation="\n".join(navigation), account=escape(user["username"]),
                    context=user["page_context"], context_input=context_input(user),
                    editor_assets=('<link rel="stylesheet" href="/canvas-editor.css"><script src="/canvas-layers.js" defer></script><script src="/canvas-editor.js" defer></script>' if editor else ""))


def panel(title, body, description=""):
    detail = f'<p class="panel-intro">{escape(description)}</p>' if description else ""
    return f'<section class="panel"><h1 id="workspace-title">{escape(title)}</h1>{detail}{body}</section>'


def users(user, rows, message="", error=False, username=""):
    items = []
    for row in rows:
        active = row["active"]
        role = "管理员" if row["role"] == "admin" else "成员"
        if row["id"] == user["id"]:
            action = '<span class="secondary-text">当前账号</span>'
        else:
            button = "停用" if active else "重新启用"
            target = 0 if active else 1
            action = f"""
              <form method="post" action="/workspace/users/status/">
                {context_input(user)}
                <input type="hidden" name="id" value="{row['id']}">
                <button class="text-button" name="active" value="{target}"
                        aria-label="{button} {escape(row['username'])}">{button}</button>
              </form>
            """
        status = "已启用" if active else "已停用"
        items.append(f'<tr><th scope="row">{escape(row["username"])}</th><td>{role}</td><td>{status}</td><td>{action}</td></tr>')
    form = f"""
      {notice(message, error)}
      <h2>创建账号</h2>
      <p class="secondary-text">账号用 3–32 位英文字母、数字或下划线。初始密码为 10–128 个字符。</p>
      <form class="form-stack member-form" method="post" action="/workspace/users/">
        {context_input(user)}
        {credentials("初始密码", username=username)}
        <label>账号角色<select name="role"><option value="member">成员</option><option value="admin">管理员</option></select></label>
        <button class="primary-link" type="submit">创建账号</button>
      </form>
      <h2 class="member-heading">成员与权限</h2>
      <div class="table-scroll">
        <table><thead><tr><th>账号</th><th>角色</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>{"".join(items)}</tbody></table>
      </div>
    """
    return workspace(user, "/workspace/users/", panel("用户", form))


def password(user, message="", error=False):
    form = f"""
      {notice(message, error)}
      <form class="form-stack" method="post" action="/workspace/password/">
        {context_input(user)}
        <label>当前密码<input name="current" type="password" required maxlength="128" autocomplete="current-password"></label>
        <label>新密码<input name="new" type="password" required minlength="10" maxlength="128" autocomplete="new-password"></label>
        <label>确认新密码<input name="confirmation" type="password" required minlength="10" maxlength="128" autocomplete="new-password"></label>
        <button class="primary-link" type="submit">保存新密码</button>
      </form>
    """
    return workspace(user, "/workspace/password/", panel("密码", form, "新密码为 10–128 个字符。修改后，其他浏览器和设备上的会话会失效。"))


def project_background(title, background):
    description = f'<p class="material-copy">{escape(background)}</p>' if background.strip() else '<p class="empty-copy">这个项目尚未填写背景。</p>'
    return f'<details class="project-background" open><summary>项目背景 · {escape(title)}</summary>{description}</details>'


def canvas_list(rows, empty):
    groups = {None: [], "remote": [], "local": []}
    for row in rows:
        groups[row["mode"]].append(f'<li><a href="/workspace/sketches/{row["id"]}/">{escape(row["title"])}</a></li>')
    sections = []
    for mode, heading in ((None, "草图"), ("remote", "真实服务画布"), ("local", "本地模拟画布")):
        if groups[mode]:
            label = f'<p class="secondary-text">{heading}</p>' if mode else ""
            sections.append(f'{label}<ul class="sketch-list">{"".join(groups[mode])}</ul>')
    return "".join(sections) if sections else f'<p class="empty-copy">{escape(empty)}</p>'


def sketches(user, path, project, rows, message="", request_id=None, title="", stroke="", recent=None):
    if project is None:
        body = '<p class="empty-copy">请先创建或恢复一个项目。</p><a class="text-button" href="/workspace/projects/">打开项目与素材</a>'
        return workspace(user, path, panel(SECTIONS[path][0], body))
    listing = canvas_list(rows, "这个项目还没有保存作品。")
    background = project_background(project["title"], project["background"])
    studio = f'<a class="text-button" href="/workspace/?project={project["id"]}">打开聊天与生成画布</a>'
    if path == "/workspace/outputs/":
        return workspace(user, path, panel("产物", background + studio + listing))
    request_id = request_id or uuid4().hex
    resume = (f'<a class="primary-link" href="/workspace/sketches/{recent["id"]}/editor/">继续编辑 · {escape(recent["title"])}</a>'
              if recent else "")
    editor = f"""
      {notice(message, error=True)}
      {background}
      {studio}
      {resume}
      <form class="form-stack sketch-form" method="post" action="/workspace/canvas/">
        {context_input(user)}
        <label>作品名称<input name="title" required maxlength="80" value="{escape(title)}"></label>
        <canvas class="sketch-board" width="800" height="320" tabindex="0" aria-label="绘制区。用鼠标或触屏画一笔，也可按空格在中心画一个点。"></canvas>
        <input type="hidden" name="project_id" value="{project['id']}">
        <input type="hidden" name="request_id" value="{escape(request_id)}">
        <input type="hidden" name="stroke" value="{escape(stroke)}">
        <p class="secondary-text" data-draw-status aria-live="polite">在绘制区画一笔，再保存为作品。</p>
        <button type="button" class="text-button" data-clear-stroke>清空草稿</button>
        <button class="primary-link" type="submit">保存作品</button>
      </form>
      <h2 class="member-heading">我的作品</h2>
      {listing}
    """
    return workspace(user, path, panel("画布", editor))


def sketch_detail(user, sketch, projects, message="", error=False, generated="", archive=""):
    title = sketch["title"]
    options = "".join(
        f'<option value="{project["id"]}"{" selected" if project["id"] == sketch["project_id"] else ""}>{escape(project["title"])}</option>'
        for project in projects
    )
    picture = "" if sketch["kind"] == "generation" else f"""
      <canvas class="sketch-board" width="800" height="320" role="img" aria-label="已保存的草图"
              data-saved-stroke="{escape(sketch['stroke'])}"></canvas>
    """
    body = f"""
      {notice(message, error)}
      <a class="primary-link" href="/workspace/sketches/{sketch['id']}/editor/">打开无限画布</a>
      {project_background(sketch["project_title"], sketch["project_background"])}
      <form class="form-stack move-form" method="post" action="/workspace/sketches/{sketch['id']}/">
        {context_input(user)}
        <input type="hidden" name="source" value="{sketch['project_id']}">
        <label>所属项目<select name="destination">{options}</select></label>
        <button class="primary-link" type="submit">保存所属项目</button>
      </form>
      {picture}
      {generated}
      {archive}
      <form method="post" action="/workspace/projects/{sketch['project_id']}/">
        {context_input(user)}
        <button class="text-button" name="action" value="select">返回所属项目</button>
      </form>
    """
    return workspace(user, "/workspace/outputs/", panel(title, body), title=title)


def denied(user, message, status):
    title = {400: "请求无效", 403: "权限不足", 404: "页面不存在", 409: "状态已变更"}.get(status, "暂时无法完成")
    body = notice(message, error=True) + '<a class="text-button" href="/workspace/">返回工作台</a>'
    return workspace(user, "", panel(title, body), title=title)
