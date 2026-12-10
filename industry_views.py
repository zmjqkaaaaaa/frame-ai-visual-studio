"""Industry package administration and project controls."""

from html import escape
import json

import governance_views as ui
import industry_packs as packs
import views

ROOT="/workspace/admin-assets/industry/"


def library(user,rows):
    table=ui.table(["能力包","草稿版本","发布版本","状态"],[
        (f'<a href="{ROOT}{r["id"]}/">{escape(r["title"])}</a>',f'v{r["revision"]}',f'v{r["release"]}' if r["release"] else "未发布",
         ("已启用" if r["enabled"] else "已停用")+" · "+("已上架" if r["listed"] else "未上架")) for r in rows])
    return ui.shell(user,"行业能力包",f'<a class="primary-link" href="{ROOT}new/">新建能力包</a>'+table)


def detail(user,row,history,error="",saved=False):
    key=row["id"] if row else "new"
    page=f"{ROOT}{key}/"
    data=row["definition"] if row else dict(title="",description="",guidance="",prompts=[],workflows=[])
    revision=row["revision"] if row else 0
    historical=bool(row and row["viewed"]!=revision)
    ctx=views.context_input(user)+f'<input type="hidden" name="revision" value="{revision}">'
    prompts=escape(json.dumps(data["prompts"],ensure_ascii=False,indent=2))
    flows=escape(json.dumps(data["workflows"],ensure_ascii=False,indent=2))
    status=("" if not row else f'<p class="secondary-text">当前 v{revision} · 发布 {row["release"] or "无"} · '
            f'{"启用" if row["enabled"] else "停用"} · {"已上架" if row["listed"] else "未上架"}</p>')
    if historical:
        body=(f'<a href="{page}">回到当前版本</a><h2>历史 v{row["viewed"]}</h2><pre class="gov-preview">{escape(data["guidance"])}</pre>'
              f'<pre class="gov-preview">{prompts}\n{flows}</pre><form method="post" action="{page}">{ctx}'
              f'<input type="hidden" name="target" value="{row["viewed"]}"><button class="text-button" name="action" value="restore">恢复为新版本</button></form>')
    else:
        body=f"""<form class="form-stack gov-form" method="post" action="{page}">{ctx}
          <label>能力包名称<input name="title" value="{escape(data["title"])}" required maxlength="120"></label>
          <label>说明<textarea name="description" rows="3" required>{escape(data["description"])}</textarea></label>
          <label>行业指导<textarea name="guidance" rows="5" required>{escape(data["guidance"])}</textarea></label>
          <label>提示词模板 JSON（最多 12 个）<textarea name="prompts" rows="8" spellcheck="false">{prompts}</textarea></label>
          <p class="secondary-text">每项支持 title、body、variables。变量使用双花括号。</p>
          <label>工作流模板 JSON（最多 8 个）<textarea name="workflows" rows="10" spellcheck="false">{flows}</textarea></label>
          <p class="secondary-text">可从本后台的流程定义导出中复制 title、graph、rules。模板须清除私人参考图、模块引用和私人审批人。</p>
          <button class="primary-link" name="action" value="save">保存能力包</button></form>"""
        if row:
            buttons={"publish":"发布当前版本","disable" if row["enabled"] else "enable":"停用" if row["enabled"] else "启用",
                     "unlist" if row["listed"] else "list":"下架" if row["listed"] else "上架","copy":"复制草稿"}
            options="".join(f'<button class="text-button" name="action" value="{v}">{t}</button>' for v,t in buttons.items())
            body+=f'<form class="project-actions" method="post" action="{page}">{ctx}{options}</form><a href="{page}?export=1">导出定义</a>'
    versions=ui.table(["版本","操作者","时间 UTC"],[(f'<a href="{page}?version={r["revision"]}">v{r["revision"]}</a>',
        escape(r["username"] or "系统"),escape(r["created_at"])) for r in history]) if row else ""
    return ui.shell(user,data["title"] or "新建行业能力包",views.notice(error,True)+
                    views.notice("能力包已保存。" if saved else "")+status+body+versions)


def choices(available,selected=""):
    return ui.options({"":"通用创作"}|{f'{r["id"]}:{r["release"]}':r["title"]+f' · v{r["release"]}' for r in available},selected)


def project_panel(user,path,available,fixed):
    ctx=views.context_input(user)
    selected=f'{fixed["pack_id"]}:{fixed["version"]}' if fixed else ""
    current_options=available
    if fixed and not any(r["id"]==fixed["pack_id"] and r["release"]==fixed["version"] for r in available):
        current_options=[dict(id=fixed["pack_id"],release=fixed["version"],title=fixed["definition"]["title"]+"（已固定）"),*available]
    form=f"""<form class="form-stack" method="post" action="{path}">{ctx}
      <label>选择行业能力包<select name="industry">{choices(current_options,selected)}</select></label>
      <button class="text-button" name="action" value="industry">应用所选行业</button></form>"""
    if not fixed:
        return '<section class="project-section"><h2>行业能力包</h2><p>当前为通用创作。</p>'+form+'</section>'
    definition=fixed["definition"]
    available_version=next((x["release"] for x in available if x["id"]==fixed["pack_id"]),None)
    update=""
    if available_version and available_version>fixed["version"]:
        update=f"""<form method="post" action="{path}">{ctx}<input type="hidden" name="industry"
          value="{fixed["pack_id"]}:{available_version}"><button class="text-button" name="action" value="industry">
          升级到 v{available_version}</button></form>"""
    flows="".join(f"""<form method="post" action="{path}">{ctx}
      <input name="position" value="{i}" type="hidden"><input name="version" value="{fixed["version"]}" type="hidden">
      <button class="text-button" name="action" value="install-flow">安装流程 · {escape(flow["title"])}</button></form>"""
      for i,flow in enumerate(definition["workflows"]))
    return (f'<section class="project-section"><h2>行业能力包</h2><p>{escape(definition["title"])} · 固定版本 v{fixed["version"]}</p>'
            f'<p class="material-copy">{escape(definition["description"])}</p>{update}{flows}{form}</section>')
