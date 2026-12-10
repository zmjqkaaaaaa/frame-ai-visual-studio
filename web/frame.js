"use strict";

const pageContext = document.querySelector('meta[name="frame-context"]').content;
let watchController;
let navigating = false;

async function checkSession(signal, wait = false) {
  const response = await fetch(wait ? "/session/watch/" : "/session/", {
    cache: "no-store",
    headers: { "X-Frame-Context": pageContext },
    signal,
  });
  if (signal.aborted || navigating) return;
  if (response.status === 401 || response.status === 409) {
    const { login, workspace } = await response.json();
    if (signal.aborted || navigating) return;
    navigating = true;
    document.body.classList.add("awaiting-session");
    window.location.replace(login || workspace);
  } else if (response.ok) {
    document.body.classList.remove("awaiting-session");
  } else {
    throw new Error("Session check unavailable");
  }
}

async function watchSession() {
  if (watchController || navigating) return;
  watchController = new AbortController();
  const { signal } = watchController;
  while (!signal.aborted && !navigating) {
    try {
      await checkSession(signal, true);
    } catch {
      if (!signal.aborted) await new Promise(resolve => window.setTimeout(resolve, 1000));
    }
  }
}

function resumeSessionCheck() {
  void watchSession();
  if (!navigating) checkSession(watchController.signal).catch(() => {});
}

window.addEventListener("focus", resumeSessionCheck);
window.addEventListener("online", resumeSessionCheck);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) resumeSessionCheck();
});
window.addEventListener("pagehide", () => {
  watchController?.abort();
  watchController = undefined;
  document.body.classList.add("awaiting-session");
});
window.addEventListener("pageshow", resumeSessionCheck);

const referenceUpload = document.querySelector("[data-reference-upload]");
if (referenceUpload) {
  const button = referenceUpload.querySelector("button");
  const status = referenceUpload.querySelector("[data-upload-status]");
  referenceUpload.addEventListener("submit", event => {
    if (button.disabled) {
      event.preventDefault();
      return;
    }
    button.disabled = true;
    status.textContent = referenceUpload.dataset.submitLabel || "正在上传并校验图片…";
  });
  window.addEventListener("pageshow", () => {
    button.disabled = false;
    status.textContent = "";
  });
}

const studio = document.querySelector("[data-generation-project]");
if (studio) {
  const project = studio.dataset.generationProject;
  const composer = studio.querySelector(".chat-composer");
  const bulkButton = studio.querySelector("[data-chat-bulk]");
  if (new URLSearchParams(location.search).has("annotation")) {
    try {
      const draft = JSON.parse(sessionStorage.getItem(`frame.annotation.${project}`));
      if (draft?.parent === composer.elements.parent_id?.value && typeof draft.text==="string") {
        composer.elements.requirement.value = draft.text;
        composer.elements.requirement.focus();
      }
    } catch {}
  }
  bulkButton?.addEventListener("click",()=>{
    try {
      const saved=JSON.parse(sessionStorage.getItem(`frame.bulk.${project}`));
      if (typeof saved?.canvasId==="string" && /^[a-f0-9]{32}$/.test(saved.canvasId)) {
        location.href=`/workspace/sketches/${saved.canvasId}/editor/?batch=1`;
        return;
      }
    } catch {}
    location.href="/workspace/canvas/";
  });
  const regions = { feed: studio.querySelector("[data-image-feed]"), results: studio.querySelector("[data-image-results]") };
  const liveStatus = studio.querySelector("[data-generation-status]");
  const previous = {};
  let updating = false;
  async function refreshCreation() {
    if (updating || navigating || document.hidden) return;
    updating = true;
    try {
      const response = await fetch(`/workspace/chat/status/?project=${studio.dataset.generationProject}`, { cache: "no-store" });
      if (response.redirected) return;
      if (!response.ok) throw new Error("Could not refresh generation status");
      const parts = await response.json();
      if (liveStatus) liveStatus.textContent = "";
      for (const [name, region] of Object.entries(regions)) {
        if (previous[name] !== parts[name] && !region.contains(document.activeElement)) {
          region.innerHTML = parts[name];
          previous[name] = parts[name];
        }
      }
    } catch {
      if (liveStatus) liveStatus.textContent = "暂时无法刷新任务状态，恢复连接后会继续检查。";
    } finally {
      updating = false;
    }
  }
  window.setInterval(refreshCreation, 1100);
  window.addEventListener("focus", refreshCreation);
  document.addEventListener("visibilitychange", refreshCreation);
}

const artworkPreview = document.querySelector("[data-artwork-preview]");
const planProgress = document.querySelector("[data-plan-progress]");
if (planProgress) {
  const progressNetwork = document.querySelector("[data-plan-network]");
  let timer;
  let request;
  async function updatePlan() {
    if (document.hidden || navigating) return;
    const current = new AbortController();
    request = current;
    try {
      const response = await fetch(planProgress.dataset.planProgress, {cache: "no-store", signal: current.signal});
      if (response.redirected || response.status === 403) {
        location.reload();
        return;
      }
      if (!response.ok) throw new Error("Plan progress unavailable");
      const {html, active} = await response.json();
      if (current.signal.aborted) return;
      if (progressNetwork) progressNetwork.textContent = "";
      const focused = planProgress.contains(document.activeElement);
      if (!focused && planProgress.dataset.lastHtml !== html) {
        planProgress.innerHTML = html;
        planProgress.dataset.lastHtml = html;
      }
      if (!active && !focused) return;
    } catch {
      if (current.signal.aborted) return;
      if (progressNetwork) progressNetwork.textContent = "暂时无法更新进度，恢复连接后会继续检查。";
    }
    timer = window.setTimeout(updatePlan, 1100);
  }
  window.addEventListener("pageshow", () => { void updatePlan(); });
  window.addEventListener("pagehide", () => { window.clearTimeout(timer); request?.abort(); });
  document.addEventListener("visibilitychange", () => {
    window.clearTimeout(timer);
    request?.abort();
    if (!document.hidden) void updatePlan();
  });
}

if (artworkPreview) {
  document.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.target.closest?.("input, textarea, select, [contenteditable]")) return;
    const direction = event.key === "ArrowLeft" ? "previous" : event.key === "ArrowRight" ? "next" : null;
    if (!direction) return;
    const navigation = artworkPreview.querySelector(`[data-preview-${direction}]`);
    if (navigation) {
      event.preventDefault();
      navigation.click();
    }
  });
}

function readPoints(raw) {
  try {
    const points = JSON.parse(raw);
    return Array.isArray(points) && points.length <= 256 && points.every(
      point => Array.isArray(point) && point.length === 2 && point.every(
        value => Number.isInteger(value) && value >= 0 && value <= 1000
      )
    ) ? points : [];
  } catch {
    return [];
  }
}

function drawStroke(board, points) {
  const context = board.getContext("2d");
  context.clearRect(0, 0, board.width, board.height);
  if (!points.length) return;
  context.strokeStyle = "#a73927";
  context.fillStyle = "#a73927";
  context.lineWidth = 5;
  context.lineCap = "round";
  context.lineJoin = "round";
  const [first, ...rest] = points.map(([x, y]) => [x * board.width / 1000, y * board.height / 1000]);
  context.beginPath();
  if (rest.length === 0) {
    context.arc(...first, 3, 0, 2 * Math.PI);
    context.fill();
    return;
  }
  context.moveTo(...first);
  for (const point of rest) context.lineTo(...point);
  context.stroke();
}

const savedBoard = document.querySelector("[data-saved-stroke]");
if (savedBoard) drawStroke(savedBoard, readPoints(savedBoard.dataset.savedStroke));

const sketchForm = document.querySelector(".sketch-form");
if (sketchForm) {
  const board = sketchForm.querySelector("canvas");
  const input = sketchForm.elements.stroke;
  const status = sketchForm.querySelector("[data-draw-status]");
  let points = readPoints(input.value);
  let pointer = null;
  drawStroke(board, points);

  function updateStroke() {
    input.value = points.length ? JSON.stringify(points) : "";
    drawStroke(board, points);
  }

  function addPoint(event) {
    const rect = board.getBoundingClientRect();
    const scale = (position, offset, length) => Math.max(0, Math.min(1000, Math.round(1000 * (position - offset) / length)));
    const point = [scale(event.clientX, rect.left, rect.width), scale(event.clientY, rect.top, rect.height)];
    const last = points.at(-1);
    if (last && Math.hypot(point[0] - last[0], point[1] - last[1]) < 3) return;
    if (points.length === 256) {
      points = points.filter((_, index) => index % 2 === 0);
    }
    points.push(point);
    updateStroke();
  }

  board.addEventListener("pointerdown", event => {
    if (pointer !== null || event.button !== 0) return;
    pointer = event.pointerId;
    points = [];
    board.setPointerCapture(pointer);
    addPoint(event);
    status.textContent = "新的一笔将替换上一笔草稿。";
  });
  board.addEventListener("pointermove", event => {
    if (event.pointerId === pointer) addPoint(event);
  });
  board.addEventListener("lostpointercapture", () => {
    pointer = null;
    status.textContent = "草稿已绘制，可以保存。";
  });
  board.addEventListener("keydown", event => {
    if (event.key !== " " || pointer !== null) return;
    event.preventDefault();
    points = [[500, 500]];
    updateStroke();
    status.textContent = "已在中央绘制一个点，可以保存。";
  });
  sketchForm.querySelector("[data-clear-stroke]").addEventListener("click", () => {
    points = [];
    updateStroke();
    status.textContent = "草稿已清空。";
  });
  sketchForm.addEventListener("submit", event => {
    if (points.length) return;
    event.preventDefault();
    status.textContent = "请先在画布上画一笔。";
    board.focus();
  });
}
