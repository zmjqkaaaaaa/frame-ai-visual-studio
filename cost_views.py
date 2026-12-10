"""The workbench image call ledger."""

from html import escape
from urllib.parse import urlencode

import costs
import generation_views
import views


OUTCOMES = {"dispatching": "请求中", "completed": "完成", "failed": "失败", "unknown": "结果未知",
            "interrupted": "执行中断", "canceled": "已取消"}
OPERATIONS = {"generation": "生图", "edit": "改图", "masked_edit": "局部改图"}
SOURCES = {"actual": "服务返回", "estimate": "配置估算", "unknown": "未知"}


def page(user, data, values, error=""):
    rows, projects, models, totals, unknown, count = data
    admin = user["role"] == "admin"
    project_options = {"": "全部项目"}
    for item in projects:
        project_options[str(item["id"])] = f'{item["title"]} · {item["username"]}' if admin else item["title"]
    model_options = {"": "全部模型"} | {model: model for model in models}
    summary = "".join(
        f'<p><span>{"模拟费用" if simulation else "真实调用"} · {escape(currency)}</span>'
        f'<strong>{amount:f} {escape(currency)}</strong></p>'
        for (simulation, currency), amount in sorted(totals.items())
    )
    records = []
    for row in rows:
        amount = f'{escape(row["amount"])} {escape(row["currency"])}' if row["amount"] is not None else "未知"
        source = SOURCES.get(row["price_source"], "未知")
        operation = OPERATIONS.get(row["operation"], "历史图片调用")
        state = OUTCOMES.get(row["outcome"], row["outcome"])
        mode = "本地模拟" if row["simulated"] else "真实服务"
        owner = f'<td>{escape(row["username"])}</td>' if admin else ""
        records.append(f"""<tr><td>{row["local_time"]}</td><td>{escape(row["title"])}</td>{owner}
          <td>{escape(row["model"])}<br><small>{mode}</small></td><td>{operation}</td>
          <td>{amount}</td><td>{source}</td><td>{escape(state)}</td></tr>""")
    record_table = ""
    if records:
        owner_header = '<th scope="col">成员</th>' if admin else ""
        record_table = f"""<div class="cost-table"><table>
          <thead><tr><th scope="col">时间</th><th scope="col">项目</th>{owner_header}<th scope="col">模型</th>
          <th scope="col">类型</th><th scope="col">金额</th><th scope="col">来源</th><th scope="col">状态</th></tr></thead>
          <tbody>{"".join(records)}</tbody></table></div>"""
    elif not error:
        record_table = '<p class="empty-copy">当前筛选范围内没有图片调用记录。</p>'
    links = []
    current = values["page"]
    for label, destination, enabled in (("上一页",current-1,current>1), ("下一页",current+1,current*costs.PAGE_SIZE<count)):
        if enabled:
            query = urlencode({key: val for key,val in (values | {"page": destination}).items() if val})
            links.append(f'<a class="text-button" href="/workspace/costs/?{escape(query)}">{label}</a>')
    summary_html = f'<div class="cost-summary"><p><span>调用记录</span><strong>{count} 条</strong></p>{summary}<p><span>未知费用</span><strong>{unknown} 条</strong></p></div>'
    body = f"""<section class="cost-page">
      <header><h1 id="workspace-title">费用</h1>
      <p class="secondary-text">{"可查看所有成员的调用账目。" if admin else "仅显示自己的图片调用。"}日期按本机时间筛选。</p></header>
      {views.notice(error, True)}
      <form class="form-stack cost-filters" method="get" action="/workspace/costs/">
        <label>项目<select name="project">{generation_views.options(project_options,values["project"])}</select></label>
        <label>模型<select name="model">{generation_views.options(model_options,values["model"])}</select></label>
        <label>开始日期<input type="date" name="start" value="{escape(values["start"])}"></label>
        <label>结束日期<input type="date" name="end" value="{escape(values["end"])}"></label>
        <button class="primary-link">筛选</button>
      </form>
      {"" if error else summary_html}{record_table}
      <nav class="project-actions" aria-label="费用记录分页">{"".join(links)}</nav>
    </section>"""
    return views.workspace(user, "/workspace/costs/", body)
