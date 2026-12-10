"use strict";

const maskEditor = document.querySelector("[data-mask-editor]");
if (maskEditor) {
  const canvas = maskEditor.querySelector("canvas");
  const context = canvas.getContext("2d");
  const form = maskEditor.querySelector("[data-mask-form]");
  const message = maskEditor.querySelector("[data-mask-message]");
  const brush = maskEditor.querySelector("[data-mask-brush]");
  const undo = maskEditor.querySelector("[data-mask-undo]");
  const clear = maskEditor.querySelector("[data-mask-clear]");
  const submit = maskEditor.querySelector("[data-mask-submit]");
  const w = Number(maskEditor.dataset.maskWidth), h = Number(maskEditor.dataset.maskHeight);
  const scale = Math.min(1, 1280 / Math.max(w, h));
  const strokes = [];
  const overlay = document.createElement("canvas");
  let loaded = false, busy = false, active, original;
  canvas.width = overlay.width = Math.max(1, Math.round(w * scale));
  canvas.height = overlay.height = Math.max(1, Math.round(h * scale));
  const ink = overlay.getContext("2d");

  function loadImage(url) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = reject;
      image.src = url;
    });
  }

  function redraw() {
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.drawImage(original, 0, 0, canvas.width, canvas.height);
    context.globalAlpha = .55;
    context.drawImage(overlay, 0, 0);
    context.globalAlpha = 1;
  }

  function controls() {
    if (!submit) return;
    submit.disabled = !loaded || busy || !strokes.length;
    undo.disabled = clear.disabled = !loaded || busy || !strokes.length;
  }

  function drawSegment(target, stroke, index) {
    const end = stroke.points[index];
    target.fillStyle = target.strokeStyle = "#bb3029";
    target.lineWidth = stroke.width;
    target.lineCap = "round";
    target.beginPath();
    if (index === 0) {
      target.arc(end.x, end.y, stroke.width / 2, 0, Math.PI * 2);
      target.fill();
    } else {
      const start = stroke.points[index - 1];
      target.moveTo(start.x, start.y);
      target.lineTo(end.x, end.y);
      target.stroke();
    }
  }

  function paint(target) {
    for (const stroke of strokes) stroke.points.forEach((_, index) => drawSegment(target, stroke, index));
  }

  function recalculate() {
    ink.clearRect(0, 0, overlay.width, overlay.height);
    paint(ink);
    redraw();
    controls();
  }

  function point(event) {
    const rect = canvas.getBoundingClientRect();
    return {
      x: (event.clientX - rect.left) * canvas.width / rect.width,
      y: (event.clientY - rect.top) * canvas.height / rect.height,
    };
  }

  if (submit) {
    brush.addEventListener("input", () => { maskEditor.querySelector("[data-mask-brush-value]").value = brush.value; });
    undo.addEventListener("click", () => { strokes.pop(); recalculate(); });
    clear.addEventListener("click", () => { strokes.length = 0; recalculate(); });
    canvas.addEventListener("keydown", event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z" && !undo.disabled) {
        event.preventDefault();
        undo.click();
      }
    });
    canvas.addEventListener("pointerdown", event => {
      if (!loaded || busy || active || event.button !== 0) return;
      const stroke = {width: brush.valueAsNumber, points: [point(event)]};
      strokes.push(stroke);
      active = {pointer: event.pointerId, stroke};
      canvas.setPointerCapture(event.pointerId);
      drawSegment(ink, stroke, 0);
      redraw();
      controls();
    });
    canvas.addEventListener("pointermove", event => {
      if (event.pointerId !== active?.pointer) return;
      const {stroke} = active;
      stroke.points.push(point(event));
      drawSegment(ink, stroke, stroke.points.length - 1);
      redraw();
    });
    for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
      canvas.addEventListener(event, e => { if (e.pointerId === active?.pointer) active = undefined; });
    }
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (busy || !strokes.length) return;
      busy = true;
      controls();
      message.textContent = "正在保存蒙版并提交…";
      const native = document.createElement("canvas");
      native.width = w;
      native.height = h;
      const pixels = native.getContext("2d");
      pixels.scale(w / overlay.width, h / overlay.height);
      paint(pixels);
      try {
        const blob = await new Promise(resolve => native.toBlob(resolve, "image/png"));
        if (!blob || blob.size > 5_000_000) throw new Error("无法保存蒙版，或蒙版超过 5 MB。");
        const data = new FormData(form);
        data.set("mask_image", blob, "mask.png");
        const response = await fetch(form.action, {method: "POST", body: data});
        if (response.redirected) return location.assign(response.url);
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "提交失败，请重试。");
        location.assign(result.location);
      } catch (error) {
        message.textContent = error instanceof SyntaxError ? "服务暂时无法处理请求，蒙版仍在此页。" : error.message;
      } finally {
        native.width = native.height = 1;
        busy = false;
        controls();
      }
    });
  }

  const statusUrl = maskEditor.dataset.maskStatusUrl;
  let request, timer;
  async function poll() {
    if (!statusUrl || document.hidden) return;
    const controller = new AbortController();
    request = controller;
    try {
      const response = await fetch(statusUrl, {signal: controller.signal, cache: "no-store"});
      if (response.redirected || response.status === 403) return location.reload();
      if (!response.ok) throw new Error("状态不可用");
      const data = await response.json();
      if (data.state !== maskEditor.dataset.maskState) return location.reload();
    } catch (error) {
      if (controller.signal.aborted) return;
      if (loaded) message.textContent = "暂时无法更新任务状态，将继续尝试。";
    }
    timer = window.setTimeout(poll, 1100);
  }
  window.addEventListener("pagehide", () => { request?.abort(); window.clearTimeout(timer); });
  document.addEventListener("visibilitychange", () => {
    request?.abort();
    window.clearTimeout(timer);
    if (!document.hidden) void poll();
  });
  void poll();
  (async () => {
    try {
      original = await loadImage(maskEditor.dataset.maskSource);
      if (maskEditor.dataset.maskSaved) {
        const saved = await loadImage(maskEditor.dataset.maskSaved);
        ink.drawImage(saved, 0, 0, overlay.width, overlay.height);
      }
      redraw();
      loaded = true;
      message.textContent = submit ? "涂抹要修改的区域。" : "";
      controls();
    } catch {
      message.textContent = "无法加载原图或蒙版。请确认原图是受支持的单帧图片，然后重试。";
    }
  })();
}
