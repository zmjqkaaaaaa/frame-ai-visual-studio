"""Offline comparison setup and reports in the administration workspace."""

from datetime import datetime
from html import escape
import json
import time

import evaluations as ev
import governance_views as ui
import views

ROOT="/workspace/admin-assets/eval/"
STATES={"quoted":"待确认报价","queued":"待运行","running":"评测中","completed":"已结束","stopped":"已停止",
        "interrupted":"已中断","failed":"失败","skipped":"跳过","unknown":"结果未知"}


def library(user,sets,runs):
    listed=ui.table(["测试集","版本"],[(f'<a href="{ROOT}sets/{r["id"]}/">{escape(r["title"])}</a>',f'v{r["revision"]}') for r in sets])
    reports=ui.table(["评测","模式","状态","时间 UTC"],[(f'<a href="{ROOT}runs/{r["id"]}/">{escape(r["title"])}</a>',
        ev.MODES[r["mode"]],STATES.get(r["state"],r["state"]),r["created_at"]) for r in runs])
    return ui.shell(user,"离线 A/B 评测",f"""<p>同一批输入分别运行 A 与 B，用于离线配对比较。</p>
      <div class="project-actions"><a class="primary-link" href="{ROOT}sets/new/">新建测试集</a>
      <a class="text-button" href="{ROOT}sets/import/">导入测试集</a></div>{listed}<h2>评测历史</h2>{reports}""")


def set_page(user,row,project_rows,candidates,mode="edit"):
    key=row["id"] if row else "new"
    project=row["project"] if row else ""
    title=row["title"] if row else ""
    choices=ui.options({"":"选择本人项目"}|{r["id"]:r["title"] for r in project_rows},project)
    scripts='<script src="/evaluation.js" defer></script>'
    if mode=="import":
        body=f"""<form class="form-stack" data-eval-import>
          <label>导入到本人项目<select name="project" required>{choices}</select></label>
          <label>测试集文件<input type="file" name="file" accept=".json,application/json" required></label>
          <button class="primary-link">导入测试集</button><p role="status"></p></form>{scripts}"""
        return ui.shell(user,"导入测试集",body)
    samples=json.loads(row["samples"]) if row else [{"title":"","expected":"","variables":{},"artwork":"","imported":""}]
    editor=f"""<form class="form-stack gov-form" data-eval-set="{key}" data-revision="{row["revision"] if row else 0}"
        data-samples="{escape(json.dumps(samples,ensure_ascii=False))}">
      <label>测试集名称<input name="title" value="{escape(title)}" maxlength="120" required></label>
      <label>本人项目<select name="project" required>{choices}</select></label>
      <div data-eval-samples></div><div class="project-actions"><button type="button" data-add-sample class="text-button">添加样本</button>
      <button class="primary-link">保存测试集</button></div><p role="status"></p></form>"""
    if row:
        source=escape(json.dumps(candidates,ensure_ascii=False))
        editor+=f"""<hr><h2>设置对比并报价</h2><a class="text-button" href="{ROOT}sets/{key}/export/">导出测试集</a>
          <form class="form-stack gov-form" data-eval-quote="{key}" data-candidates="{source}">
            <label>评测模式<select name="mode">{ui.options(ev.MODES,"preview")}</select></label>
            <label>重复次数<input type="number" name="repetitions" min="1" max="3" value="1" required></label>
            <label>图片规格<select name="size"><option>1024x1024</option><option>1536x1024</option><option>1024x1536</option></select></label>
            <div class="eval-pair" data-eval-pair></div><div data-eval-rules></div>
            <button type="button" class="text-button" data-eval-rule>添加评分规则</button>
            <p class="secondary-text">一轮为 A、B 各一次。一次最多 24 个结果。</p>
            <button class="primary-link">获取报价</button><p role="status"></p></form>"""
    return ui.shell(user,title or "新建测试集",editor+scripts)


def run_page(user,data,error=""):
    base=f'{ROOT}runs/{data["id"]}/'
    snap=data["definition"]
    ctx=views.context_input(user)
    state=STATES.get(data["state"],data["state"])
    start=""
    if data["state"]=="quoted":
        expired=time.time()>=data["expires"]
        if not expired:
            required=(f'<label>确认调用次数<input type="number" name="calls" min="0" required placeholder="{snap["calls"]}"></label>'
                      if snap["calls"] else '<input type="hidden" name="calls" value="0">')
            start=f"""<form class="form-stack" method="post" action="{base}">{ctx}{required}
                <button class="primary-link" name="action" value="confirm">确认并开始评测</button></form>"""
        start+=f'<form method="post" action="{base}">{ctx}<button class="text-button" name="action" value="requote">重新报价</button></form>'
    elif data["state"] in ("running","queued") and not data["stopping"]:
        start=f'<form method="post" action="{base}">{ctx}<button class="text-button" name="action" value="stop">停止后续单元</button></form>'
    stop_expl="<p class=\"secondary-text\">已发出的请求仍会处理，停止仅阻止后续单元。</p>"
    expense="本地模拟实际费用" if snap["simulated"] else "报价"
    deadline=datetime.fromtimestamp(data["expires"]).strftime("%Y-%m-%d %H:%M:%S")
    report=f'<a class="text-button" href="{base}report/">下载评测报告</a>'
    body=f"""{views.notice(error,True)}<p>{ev.MODES[data["mode"]]} · {state} · {snap["count"]} 个结果 · {snap["calls"]} 次调用</p>
      <p><strong>{expense} {snap["amount"]} {snap["currency"]}</strong> · 本机时间 {deadline} 前有效</p>
      <p class="secondary-text">按配置估算，实际计费以调用回执为准。结果仅用于离线配对比较。</p>
      {start}{stop_expl}{report}
      <section data-eval-report="{data["id"]}"><p role="status">正在加载比较结果…</p><div data-eval-units></div></section>
      <script src="/evaluation.js" defer></script>"""
    return ui.shell(user,snap["title"]+" · 离线比较",body)
