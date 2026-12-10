"""Asset governance and shared template picker markup."""

from html import escape
import json

import governance as g
import views

ROOT="/workspace/admin-assets/"
KINDS={"system":"系统提示词","general":"通用","project":"项目专用","industry":"行业"}
ACTIONS={"save":"保存","copy":"复制为草稿","restore":"恢复历史为新版本","recover":"恢复为草稿",
         "publish":"发布","disable":"停用","trash":"移入回收站","govern":"保存标签与启停","export":"导出"}
AUDIT_ACTIONS = ACTIONS | {
    "create": "创建账号", "create_admin": "创建管理员", "enable": "启用",
    "password_change": "修改密码", "image_settings_update": "修改图片服务设置",
    "workflow_text_settings_update": "修改文案模型设置", "list": "上架", "unlist": "下架",
}


def options(choices,selected):
    return "".join(f'<option value="{escape(str(v),quote=True)}"{" selected" if str(v)==str(selected) else ""}>'
                   f'{escape(str(label))}</option>' for v,label in choices.items())


def shell(user,title,body):
    navigation=f"""<nav class="project-actions" aria-label="资产管理">
      <a class="text-button" href="{ROOT}">提示词</a><a class="text-button" href="{ROOT}?tab=workflows">流程与模块</a>
      <a class="text-button" href="{ROOT}?tab=logs">操作记录</a><a class="text-button" href="{ROOT}?tab=trash">模板回收站</a>
      <a class="text-button" href="{ROOT}eval/">离线 A/B 评测</a><a class="text-button" href="{ROOT}industry/">行业能力包</a></nav>"""
    return views.workspace(user,ROOT,views.panel(title,navigation+body+'<link rel="stylesheet" href="/governance.css">'),title=title)


def table(headers,rows):
    if not rows:
        return '<p class="empty-copy">当前没有记录。</p>'
    return '<div class="gov-table"><table><thead><tr>'+''.join(f'<th scope="col">{h}</th>' for h in headers)+(
        '</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{cell}</td>' for cell in row)+'</tr>' for row in rows)+'</tbody></table></div>')


def home(user,rows,tab):
    if tab=="logs":
        records=[]
        for r in rows:
            detail=json.loads(r["detail"])
            action=AUDIT_ACTIONS.get(r["action"],r["action"])
            if "enabled_after" in detail:
                action+=(" · 启用" if detail["enabled_after"] else " · 停用")
                if detail["tags"]:
                    action+=" · "+"、".join(detail["tags"])
            if "restored_from" in detail:
                action+=f' · 来自 v{detail["restored_from"]}'
            records.append((escape(r["created_at"]),escape(r["username"]),escape(r["title"])+
                            f'<br><small>{escape(r["target"])}</small>',escape(action),
                            f'v{r["before_revision"]} → v{r["after_revision"]}' if r["before_revision"] is not None else "—"))
        return shell(user,"管理操作记录",table(["时间 UTC","操作者","对象","动作","版本变化"],records))
    if tab=="workflows":
        return shell(user,"流程与模块治理",table(["定义","成员","分类标签","状态","版本"],[
            (f'<a href="{ROOT}workflows/{r["id"]}/">{escape(r["title"])}</a><br><small>'
             +("工作流" if r["kind"]=="flow" else "可复用模块")+"</small>",escape(r["username"]),escape(r["tags"]),
             "已启用" if r["enabled"] else "已停用",f'定义 v{r["revision"]} · 治理 v{r["asset_revision"]}') for r in rows]))
    create="" if tab=="trash" else f'<a class="primary-link" href="{ROOT}prompts/new/">新建模板</a>'
    return shell(user,"模板回收站" if tab=="trash" else "提示词管理",create+table(["提示词","范围","状态","版本"],[
        (f'<a href="{ROOT}prompts/{r["id"]}/">{escape(r["title"])}</a>',
         KINDS[r["kind"]]+" "+escape(r["project"] or g.INDUSTRIES.get(r["industry"],"")),
         g.STATES[r["state"]],f'v{r["revision"]}') for r in rows]))


def prompt(user,row,history,projects,message="",error="",fields=None):
    current=row["revision"] if row else 0
    viewing=row["viewed_revision"] if row else 0
    data=row["definition"] if row else dict(kind="general",title="",body="",variables=[],state="draft",project_id=None,industry="")
    draft=fields if fields and fields.get("action","save")=="save" else {}
    form_revision=draft.get("revision",str(current))
    historical=viewing!=current
    key=row["id"] if row else "new"
    path=f"{ROOT}prompts/{key}/"
    title=data["title"] or "新建模板"
    system=data["kind"]=="system"
    variables=draft.get("variables",json.dumps(data["variables"],ensure_ascii=False))
    ctx=views.context_input(user)
    current_input=f'<input type="hidden" name="revision" value="{current}">'
    meta=""
    if not system:
        meta=f"""<label>模板名称<input name="title" maxlength="120" value="{escape(draft.get("title",data["title"]))}" required></label>
        <label>模板范围<select name="kind">{options({k:v for k,v in KINDS.items() if k!="system"},draft.get("kind",data["kind"]))}</select></label>
        <label data-gov-project>所属项目<select name="project_id">{options({"":"选择项目"}|projects,draft.get("project_id",data["project_id"]))}</select></label>
        <label data-gov-industry>行业<select name="industry">{options({"":"选择行业"}|g.INDUSTRIES,draft.get("industry",data["industry"]))}</select></label>"""
    if historical or data["state"]=="trashed":
        editor=f'<pre class="gov-preview">{escape(data["body"])}</pre>'
    else:
        controls="" if system else f'<input type="hidden" name="variables" value="{escape(variables)}"><div data-gov-vars></div>'
        editor=f"""<form class="form-stack gov-form" method="post" action="{path}" data-gov-edit>{ctx}
          <input type="hidden" name="revision" value="{escape(form_revision)}">{meta}
          <label>提示词正文<textarea name="body" maxlength="12000" rows="8" required>{escape(draft.get("body",data["body"]))}</textarea></label>
          {controls}<button class="primary-link" name="action" value="save">保存</button></form>"""
    actions=[]
    if row and not system and not historical:
        by_state={"draft":["publish","copy","trash"],"published":["disable","copy","trash"],
                  "disabled":["publish","copy","trash"],"trashed":["recover","copy"]}
        actions=by_state[data["state"]]
    action_html="".join(f'<button class="text-button" name="action" value="{a}">{ACTIONS[a]}</button>' for a in actions)
    if historical and row["state"]!="trashed":
        action_html=f'<input name="target" type="hidden" value="{viewing}"><button class="text-button" name="action" value="restore">恢复此版本</button>'
    action_form=f'<form class="project-actions" method="post" action="{path}">{ctx}{current_input}{action_html}</form>' if action_html else ""
    records=table(["版本","操作者","时间 UTC"],[(f'<a href="{path}?version={r["revision"]}">v{r["revision"]}</a>',
                     escape(r["username"] or "系统"),escape(r["created_at"])) for r in history]) if row else ""
    status=f'<p class="secondary-text">{g.STATES[data["state"]]} · v{viewing}</p>' if row else '<p class="secondary-text">保存后进入草稿。</p>'
    return shell(user,title,status+views.notice(error,True)+views.notice(message)+
                 (f'<a class="text-button" href="{path}">打开当前版本</a>' if historical or error else "")+
                 editor+action_form+records+'<script src="/governance.js" defer></script>')


def workflow(user,row,history,error="",message=""):
    path=f'{ROOT}workflows/{row["id"]}/'
    ctx=views.context_input(user)+f'<input type="hidden" name="revision" value="{row["revision"]}">'
    ctx+=f'<input type="hidden" name="asset_revision" value="{row["asset_revision"]}">'
    options_html=options({"1":"已启用","0":"已停用"},row["enabled"])
    body=f"""{views.notice(error,True)}{views.notice(message)}
      <p class="secondary-text">{escape(row["username"])} · 定义 v{row["revision"]} · 治理 v{row["asset_revision"]}</p>
      <form class="form-stack gov-form" method="post" action="{path}">{ctx}
        <label>分类标签<input name="tags" value="{escape(row["tags"])}" maxlength="320" placeholder="用逗号分隔"></label>
        <label>资产状态<select name="enabled">{options_html}</select></label>
        <button class="primary-link" name="action" value="save">保存治理设置</button>
      </form>
      <form method="post" action="{path}">{ctx}<button class="text-button" name="action" value="export">导出定义 JSON</button></form>"""
    records=[]
    for r in history:
        restore=(f'<form method="post" action="{path}">{ctx}<input name="target" type="hidden" value="{r["revision"]}">'
                 '<button class="text-button" name="action" value="restore">恢复为新版本</button></form>')
        records.append((f'v{r["revision"]}',escape(r["created_at"]),restore if r["revision"]!=row["revision"] else "当前版本"))
    return shell(user,row["title"],body+table(["定义版本","时间 UTC","操作"],records))


def picker(project,mode):
    return f"""<div data-template-picker="{project}" data-template-mode="{mode}">
      <button class="text-button" type="button" data-template-open>{"模板" if mode=="chat" else "使用行业与项目模板"}</button>
      <dialog class="workflow-dialog gov-dialog"><div data-template-content></div>
        <form method="dialog"><button class="text-button">关闭</button></form></dialog>
      </div><link rel="stylesheet" href="/governance.css"><script src="/governance.js" defer></script>"""
