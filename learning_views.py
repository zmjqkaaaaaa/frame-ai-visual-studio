"""Render the curriculum in the workspace and as a standalone handbook."""

from collections import defaultdict
from html import escape
from textwrap import wrap

import learning as study
import views

ROOT = study.ROOT


def lesson_url(lesson):
    return f"{ROOT}lessons/{lesson.key}/"


def nav():
    return f"""<nav class="study-actions" aria-label="学习后台导航">
      <a href="{ROOT}">课程目录</a><a href="{ROOT}requirements/">完整需求文档</a>
      <a href="{ROOT}requirements/download/">同步并下载文档</a>
    </nav>"""


def shell(user, title, body):
    return views.workspace(user, ROOT,
        views.panel(title, nav() + body + '<link rel="stylesheet" href="/learning.css">'),
        title=title)


def library(user, lessons, states, query):
    chapters = defaultdict(list)
    terms = query.casefold().split()
    for lesson in lessons:
        searchable = " ".join((lesson.title, lesson.chapter, lesson.value, lesson.scope, lesson.fields,
                               lesson.rules, lesson.interface, lesson.exception, *lesson.steps)).casefold()
        if all(term in searchable for term in terms):
            state = states.get(lesson.key, "unstarted")
            chapters[lesson.chapter].append(f"""<li>
              <a href="{lesson_url(lesson)}">{escape(lesson.title)}</a>
              <span class="study-state state-{state}">{study.STATES[state]}</span>
              <p>{escape(lesson.value)}</p></li>""")
    directory = "".join(f'<section class="study-chapter"><h2>{escape(chapter)}</h2>'
                        f'<ul class="study-list">{"".join(entries)}</ul></section>'
                        for chapter, entries in chapters.items())
    done = sum(states.get(lesson.key) == "done" for lesson in lessons)
    body = f"""<form class="study-search" action="{ROOT}">
      <label>搜索功能<input name="q" type="search" maxlength="100" value="{escape(query)}"
                            placeholder="例如 版本、审批、成本"></label>
      <button class="primary-link">搜索</button>
      {'<a href="' + ROOT + '">清除搜索</a>' if query else ''}
    </form>
    <p class="secondary-text">我的进度 · {done} / {len(lessons)} 节已完成</p>
    {directory or '<p class="empty-copy">没有匹配的功能。可缩短关键词或清除搜索。</p>'}"""
    return shell(user, "学习后台", body)


def flow(lesson):
    """Draw the main path and its explicitly selected exception branch."""
    main = [wrap(step, width=18) for step in lesson.steps]
    exception = wrap(lesson.exception, width=19)
    y = 58
    nodes = []
    arrows = []
    centers = []
    for lines in main:
        height = max(46, 24 + len(lines) * 22)
        centers.append(y + height // 2)
        nodes.append(flow_box(22, y, 320, height, lines, "#fffdf8", "#322b25"))
        y += height + 34
        if len(centers) < len(main):
            arrows.append(f'<path d="M182 {y-34} V{y-5}" marker-end="url(#arrow)"/>')
    selected = centers[lesson.branch]
    branch_lines = ["异常处理", *exception]
    branch_height = 24 + 22 * len(branch_lines)
    branch_y = max(56, selected - branch_height // 2)
    arrows.append(f'<path d="M342 {selected} H398" marker-end="url(#arrow)"/>')
    nodes.append(flow_box(404, branch_y, 316, branch_height, branch_lines, "#fff1e8", "#8d402c"))
    height = max(y - 12, branch_y + branch_height + 24)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="744" height="{height}"
      viewBox="0 0 744 {height}" role="img" aria-label="{escape(lesson.title)}业务流程">
      <title>{escape(lesson.title)}业务流程</title>
      <defs><marker id="arrow" orient="auto" markerWidth="10" markerHeight="10" refX="8" refY="5">
        <path d="M1 1 L9 5 L1 9" fill="none" stroke="#a4583f" stroke-width="1.3"/>
      </marker></defs>
      <rect width="744" height="{height}" fill="#f8f4ed" rx="10"/>
      <text x="22" y="35" fill="#6b5545" font-family="system-ui, sans-serif" font-size="15">主流程</text>
      <g fill="none" stroke="#a4583f" stroke-width="1.6">{"".join(arrows)}</g>
      {"".join(nodes)}</svg>"""


def flow_box(x, y, width, height, lines, background, color):
    center = x + width // 2
    start = y + (height - (len(lines) - 1) * 22) // 2 + 5
    text = "".join(f'<tspan x="{center}" y="{start + i * 22}">{escape(line)}</tspan>'
                   for i, line in enumerate(lines))
    return f"""<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="8"
      fill="{background}" stroke="#c6aa96"/>
      <text fill="{color}" text-anchor="middle" font-family="system-ui, sans-serif" font-size="15">{text}</text>"""


def content(lesson, diagram, case_origin="", heading="h2"):
    rows = [
        ("角色", lesson.role), ("前置条件", lesson.precondition),
        ("主流程", lesson.steps), ("异常流程", lesson.exception),
        ("关键字段", lesson.fields), ("权限", lesson.permission),
        ("状态", lesson.states), ("约束", lesson.rules), ("验收标准", lesson.acceptance),
    ]
    fields = []
    for name, value in rows:
        if isinstance(value, tuple):
            rendered = "<ol>" + "".join(f"<li>{escape(step)}</li>" for step in value) + "</ol>"
        else:
            rendered = escape(value)
        fields.append(f"<dt>{name}</dt><dd>{rendered}</dd>")
    future = (f'<p><strong>设计目标／未来建议</strong> {escape(lesson.future)}</p>'
              if lesson.future else "")
    return f"""<div class="study-content">
      <section><{heading}>用户需求与价值</{heading}><p>{escape(lesson.value)}</p>
        <{heading}>功能边界</{heading}><p>{escape(lesson.scope)}</p></section>
      <section><{heading}>正式需求与业务规则</{heading}><dl class="study-rules">{"".join(fields)}</dl></section>
      <section><{heading}>页面结构与交互</{heading}><p>{escape(lesson.interface)}</p></section>
      <section><{heading}>业务流程图</{heading}>{diagram}</section>
      <section><{heading}>与当前实现的一致性</{heading}><p><strong>实现与验证</strong> {escape(lesson.evidence)}</p>{future}</section>
      <section><{heading}>可运行案例</{heading}><p>{escape(lesson.case)}</p>
        <a href="{case_origin}{escape(lesson.path)}">打开功能</a>
        <{heading}>动手练习</{heading}><p>{escape(lesson.exercise)}</p></section>
    </div>"""


def editor(user, lesson, fields, *, error="", edited=None, submitted="", submitted_revision="", saved=""):
    forms = []
    for field, title in study.FIELDS.items():
        value, revision = fields[field]
        if field == edited:
            value = submitted
            revision = submitted_revision
        if field == "state":
            options = "".join(f'<option value="{key}"{" selected" if key == value else ""}>{label}</option>'
                              for key, label in study.STATES.items())
            control = f'<select id="study-{field}" name="value">{options}</select>'
        else:
            control = (f'<textarea id="study-{field}" name="value" rows="{5 if field == "notes" else 4}" '
                       f'maxlength="{study.MAX_TEXT}">{escape(value)}</textarea>')
        feedback = views.notice(error, True) if field == edited else (
            views.notice("已保存。") if field == saved else "")
        forms.append(f"""<form class="study-entry form-stack" method="post" action="{lesson_url(lesson)}save/"
          data-study-field="{field}">
          {views.context_input(user)}<input type="hidden" name="field" value="{field}">
          <input type="hidden" name="revision" value="{escape(str(revision))}">
          <div class="study-control"><label for="study-{field}">{title}</label>{control}</div>
          <button class="primary-link">保存{title}</button>
          <div data-study-feedback>{feedback}</div>
          <p role="status" data-study-status></p>
          <details hidden data-study-conflict><summary>查看另一个会话的已保存版本</summary>
            <pre></pre><button type="button" class="text-button">以该版本为基准，保留当前输入</button>
          </details>
        </form>""")
    return '<section class="study-record"><h2>我的学习记录</h2>' + "".join(forms) + "</section>"


def detail(user, lesson, fields, siblings, **feedback):
    url = lesson_url(lesson)
    preview = f"""<figure class="study-diagram">
      <a href="{url}flow.svg"><img src="{url}flow.svg" alt="{escape(lesson.title)}业务流程图"></a>
      <figcaption class="study-actions"><a href="{url}flow.svg">打开流程图</a>
        <a href="{url}flow.svg?download=1">下载流程图（SVG）</a></figcaption></figure>"""
    index = siblings.index(lesson)
    adjacent = []
    for other, label in ((siblings[index - 1] if index else None, "上一节"),
                         (siblings[index + 1] if index + 1 < len(siblings) else None, "下一节")):
        if other:
            adjacent.append(f'<a href="{lesson_url(other)}">{label} · {escape(other.title)}</a>')
    body = f"""<p class="study-kicker">{escape(lesson.chapter)}</p>
      {content(lesson, preview)}
      {editor(user, lesson, fields, **feedback)}
      <nav class="study-actions" aria-label="相邻课节">{"".join(adjacent)}</nav>
      <script src="/learning.js" defer></script>"""
    return shell(user, lesson.title, body)


def requirements_body(lessons, origin=""):
    chapters = defaultdict(list)
    for lesson in lessons:
        chapters[lesson.chapter].append(lesson)
    toc = "".join(f'<li><strong>{escape(chapter)}</strong><ul>' + "".join(
        f'<li><a href="#{lesson.key}">{escape(lesson.title)}</a></li>' for lesson in entries
    ) + "</ul></li>" for chapter, entries in chapters.items())
    sections = []
    for chapter, entries in chapters.items():
        items = []
        for lesson in entries:
            if origin:
                # Unique marker references keep each inline SVG standalone in the handbook.
                drawing = flow(lesson).replace('id="arrow"', f'id="arrow-{lesson.key}"').replace(
                    "url(#arrow)", f"url(#arrow-{lesson.key})")
            else:
                url = lesson_url(lesson) + "flow.svg"
                drawing = (f'<figure class="study-diagram"><img src="{url}" loading="lazy" alt="{escape(lesson.title)}业务流程图">'
                           f'<figcaption><a href="{url}?download=1">下载流程图（SVG）</a></figcaption></figure>')
            items.append(f'<article class="study-document-lesson" id="{lesson.key}"><h3>{escape(lesson.title)}</h3>'
                         f'{content(lesson, drawing, origin, "h4")}</article>')
        sections.append(f'<section class="study-document-chapter"><h2>{escape(chapter)}</h2>{"".join(items)}</section>')
    return f'<nav class="study-toc" aria-label="文档目录"><ul>{toc}</ul></nav>' + "".join(sections)


def document(user, lessons):
    return shell(user, "FRAME 完整需求文档", requirements_body(lessons))


def export(lessons, origin):
    css = (views.WEB / "learning.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>FRAME 完整需求文档</title><style>{css}</style></head>
      <body class="study-export"><main><h1>FRAME 完整需求文档</h1>
      {requirements_body(lessons, origin)}</main></body></html>"""
