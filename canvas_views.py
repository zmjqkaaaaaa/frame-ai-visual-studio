"""Infinite canvas workspace and its native controls."""

from html import escape
import json

import views
import canvas_bulk
import generation


def page(user, sketch, default_size, workflows=()):
    canvas_id = sketch["id"]
    title = escape(sketch["title"])
    choices = "".join(f'<option value="{row["id"]}">{escape(row["title"])}</option>' for row in workflows)
    body = f"""
      <section class="canvas-editor" data-canvas-editor="{canvas_id}" data-canvas-owner="{user['id']}"
               data-project-id="{sketch['project_id']}" data-image-default="{default_size}">
        <header class="canvas-heading">
          <div><a href="/workspace/sketches/{canvas_id}/" class="text-button">返回画布详情</a>
            <h1 id="workspace-title">{title}</h1></div>
          <p class="canvas-save-status" role="status" data-editor-status>正在打开画布…</p>
          <button type="button" data-action="reload" hidden>重新加载画布</button>
        </header>
        <div class="canvas-toolbar" role="toolbar" aria-label="画布工具">
          <div class="canvas-tool-group">
            <button type="button" data-action="select" aria-pressed="true" title="V">选择</button>
            <button type="button" data-action="pan" aria-pressed="false" title="H 或空格">平移</button>
            <button type="button" data-action="all" title="Ctrl+A">全选</button>
          </div>
          <div class="canvas-tool-group">
            <button type="button" data-action="undo" title="Ctrl+Z">撤销</button>
            <button type="button" data-action="redo" title="Ctrl+Shift+Z 或 Ctrl+Y">重做</button>
          </div>
          <label class="canvas-sort">对齐与排布
            <select data-arrange>
              <option value="">选择操作</option>
              <optgroup label="边缘"><option value="left">左对齐</option><option value="right">右对齐</option>
                <option value="top">顶对齐</option><option value="bottom">底对齐</option></optgroup>
              <optgroup label="居中"><option value="center-x">水平居中对齐</option><option value="center-y">垂直居中对齐</option></optgroup>
              <optgroup label="排布"><option value="spread-x">水平方向等距</option><option value="spread-y">垂直方向等距</option>
                <option value="grid">网格排布</option></optgroup>
            </select>
          </label>
          <div class="canvas-tool-group">
            <button type="button" data-action="image-smaller" aria-label="减小图片尺寸">−</button>
            <button type="button" data-action="image-reset" title="恢复图片默认显示尺寸">100%</button>
            <button type="button" data-action="image-larger" aria-label="增大图片尺寸">＋</button>
            <label class="canvas-inline-size">图片尺寸 <input data-image-size type="number" min="80" max="1600" step="1" aria-label="图片显示尺寸"></label>
          </div>
          <div class="canvas-tool-group">
            <button type="button" data-action="group">分组</button>
            <button type="button" data-action="frame">画框</button>
            <button type="button" data-action="ungroup">解散</button>
            <button type="button" data-action="text">添加文字</button>
            <select aria-label="添加图层" data-add-layer>
              <option value="">添加图层</option><option value="rectangle">矩形</option><option value="ellipse">椭圆</option>
              <option value="note">便签</option><option value="arrow">箭头</option><option value="annotation">圈选标注</option>
              <option value="logo">透明 Logo</option>
            </select>
            <input type="file" accept="image/png,image/webp" data-logo-file hidden>
          </div>
          <div class="canvas-tool-group">
            <button type="button" data-action="image-text">添加/编辑文字</button>
            <button type="button" data-action="local-edit">局部改图</button>
            <button type="button" data-action="image-download">下载图片</button>
            <button type="button" data-action="bulk">批量 AI</button>
            <a class="text-button" href="/workspace/?project={sketch['project_id']}&amp;canvas={canvas_id}">打开聊天</a>
            <button type="button" data-action="zip">打包下载</button>
            <button type="button" data-action="delete" title="Delete">删除</button>
          </div>
        </div>
        <div class="canvas-body">
          <div class="canvas-viewport" data-viewport tabindex="0" aria-label="无限画布">
            <div class="canvas-world" data-world></div>
            <div class="canvas-overlays" data-overlays></div>
            <div class="canvas-zoom" aria-label="视野控制">
              <button type="button" data-action="zoom-out" aria-label="缩小">−</button>
              <label><span class="canvas-sr">缩放</span><select data-zoom>
                <option value="0.1">10%</option><option value="0.25">25%</option><option value="0.5">50%</option>
                <option value="0.75">75%</option><option value="1">100%</option><option value="1.5">150%</option>
                <option value="2">200%</option><option value="4">400%</option><option value="custom" hidden>自定义</option>
              </select></label>
              <button type="button" data-action="zoom-in" aria-label="放大">+</button>
              <button type="button" data-action="fit" title="Home">适应全部</button>
            </div>
            <div class="canvas-minimap">
              <button type="button" data-action="minimap" aria-expanded="true">收起小地图</button>
              <canvas width="196" height="124" tabindex="0" aria-label="小地图，方向键移动视野"></canvas>
            </div>
          </div>
          <aside class="canvas-inspector" aria-label="图层属性">
            <div class="canvas-inspector-title"><h2>图层</h2><span data-selection-count></span>
              <a class="text-button" href="/workspace/workflows/?project={sketch['project_id']}">工作流</a></div>
            <div class="canvas-layer-list" data-layers></div>
            <div class="canvas-properties" data-properties></div>
          </aside>
        </div>
        <dialog class="canvas-dialog" data-name-dialog>
          <form method="dialog"><h2 data-dialog-title></h2>
            <label>名称<input name="name" maxlength="120" required></label>
            <div class="canvas-tool-group"><button value="cancel" formnovalidate>取消</button><button value="ok">确定</button></div>
          </form>
        </dialog>
        <dialog class="canvas-dialog canvas-export-dialog" data-export-dialog>
          <h2>画框预览</h2><img alt="画框合成图">
          <p class="canvas-save-status" role="status" data-export-status></p>
          <div class="canvas-tool-group"><form method="dialog"><button>关闭</button></form><a class="primary-link" download="frame.png">下载 PNG</a></div>
        </dialog>
        <dialog class="canvas-dialog image-text-dialog" data-image-text-dialog>
          <header><h2>图片内可编辑文字</h2><button type="button" data-new-text>添加文字层</button></header>
          <p class="secondary-text" data-text-count></p>
          <div class="image-text-body">
            <div class="image-text-preview" data-text-preview><img alt="原图"><canvas></canvas></div>
            <div class="image-text-fields" data-text-fields></div>
          </div>
          <p role="status" data-image-text-status></p>
          <div class="canvas-tool-group"><button type="button" data-text-close>取消</button><button type="button" data-text-save>保存文字</button></div>
        </dialog>
        <dialog class="canvas-dialog canvas-bulk-dialog" data-bulk-dialog>
          <h2>批量处理</h2>
          <form class="form-stack" data-bulk-form>
            <label>处理方式<select name="method"><option value="ai">逐张 AI 处理</option><option value="workflow">单图输入工作流</option></select></label>
            <div data-workflow-field hidden>
              <label>使用已保存的工作流<select name="workflow">
                <option value="">{"请选择工作流" if choices else "当前项目没有已保存且启用的流程"}</option>{choices}</select></label>
              <label>运行参数 JSON<textarea name="params" rows="3" placeholder='{{"tone":"暖色"}}'></textarea></label>
              <p class="secondary-text">留空使用流程默认值；每张选中图作为一组主图运行，结果保存在本项目。</p>
            </div>
            <label data-bulk-ai-field>规格<select name="size">{"".join(f'<option value="{size}">{size}</option>' for size in generation.SIZES)}</select></label>
            <label data-bulk-ai-field>每张图的处理要求<textarea name="requirement" rows="4" required></textarea></label>
            <p data-bulk-count class="secondary-text"></p>
            <p data-bulk-error role="status"></p>
            <div class="canvas-tool-group"><button type="button" data-bulk-close>关闭</button><button type="submit">查看批量预览</button></div>
          </form>
        </dialog>
      </section>
    """
    return views.workspace(user, "/workspace/canvas/", body, title=sketch["title"], editor=True)


def bulk_page(user,plan):
    inputs = json.loads(plan["inputs"])
    amount,enabled = canvas_bulk.estimate(plan)
    workflow = plan["method"]=="workflow"
    quote = json.loads(plan["workflow_quote"]) if workflow and plan["workflow_quote"] else None
    label = f'单图输入工作流 · {escape(quote["title"])} v{plan["workflow_revision"]}' if quote else (
        "单图输入工作流" if workflow else "逐张 AI 处理")
    call_count = str(quote["calls"]) if quote else "未知" if workflow else str(len(inputs))
    path = f'/workspace/canvas-batches/{plan["id"]}/'
    cards = "".join(f'<article class="archive-card"><img class="generated-picture" src="/workspace/artworks/{row["id"]}/thumb/" alt=""><p>{escape(row["name"])}</p><small>{row["width"]} × {row["height"]}</small></article>' for row in inputs)
    explanation = ("按各节点和循环计算首次执行的调用上限，未命中的分支不会调用。实际金额以服务回执为准。"
                   if quote else "旧计划缺少可运行的流程定义，请返回画布重新选择。"
                   if workflow else "费用按已配置的单次调用估算价计算，实际金额以服务商账单为准。")
    if plan["state"]=="pending":
        confirm = (f'<form method="post" action="{path}confirm/">{views.context_input(user)}<button class="primary-link">确认执行</button></form>'
                   if enabled else '<button class="primary-link" disabled>确认执行</button>')
        actions = f'{confirm}<form method="post" action="{path}cancel/">{views.context_input(user)}<button class="text-button">取消计划</button></form>'
    else:
        if plan["state"]=="confirmed":
            actions = '<p role="status">已确认，子任务各自排队。</p>'
            if quote:
                actions += f'<a class="primary-link" href="/workspace/workflow-runs/{plan["id"]}/">查看工作流运行和产物</a>'
        else:
            actions = '<p role="status">已取消。</p>'
    body = f"""
      <p>{label} · {len(inputs)} 张输入 · 每张最多 1 个最终产物 · 输出 {escape(plan['specification'])}</p>
      <p>{"首次执行最多调用" if workflow else "预计调用"} {call_count} 次 · 费用估算 <strong>{escape(amount)}</strong></p>
      <p class="secondary-text">{explanation}</p>
      <p class="material-copy">{escape(json.dumps(quote["params"],ensure_ascii=False) if quote and quote["params"] else plan['requirement'])}</p>
      <div class="archive-grid">{cards}</div>
      <div class="project-actions">{actions}</div>
      <div class="project-actions">
        <a class="text-button" href="/workspace/sketches/{plan['canvas_id']}/editor/">返回画布</a>
        <a class="text-button" href="/workspace/?project={plan['project_id']}">查看聊天和子任务</a>
      </div>
    """
    return views.workspace(user,"/workspace/canvas/",views.panel("批量确认",body))
