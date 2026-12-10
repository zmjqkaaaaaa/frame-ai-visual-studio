"use strict";

(() => {
  const editors = [...document.querySelectorAll("[data-study-field]")];
  if (!editors.length) return;
  let guardAttached = false;
  const records = editors.map(form => ({form, control: form.elements.value, saved: form.elements.value.value}));

  function warnBeforeLeaving(event) {
    event.preventDefault();
    event.returnValue = "";
  }

  function syncGuard() {
    const dirty = records.some(record => record.control.value !== record.saved);
    if (dirty === guardAttached) return;
    guardAttached = dirty;
    if (dirty) window.addEventListener("beforeunload", warnBeforeLeaving);
    else window.removeEventListener("beforeunload", warnBeforeLeaving);
  }

  for (const record of records) {
    const {form, control} = record;
    const submit = form.querySelector('button:not([type="button"])');
    const status = form.querySelector("[data-study-status]");
    const feedback = form.querySelector("[data-study-feedback]");
    const conflict = form.querySelector("[data-study-conflict]");
    let newerRevision = null;
    function describe(message, error = false) {
      status.textContent = message;
      status.className = error ? "notice notice-error" : "secondary-text";
    }
    control.addEventListener("input", () => {
      syncGuard();
      if (conflict.hidden && !submit.disabled) describe(control.value === record.saved ? "" : "有未保存的修改。");
    });
    conflict.querySelector("button").addEventListener("click", () => {
      if (newerRevision === null) return;
      form.elements.revision.value = String(newerRevision);
      conflict.hidden = true;
      describe("当前输入已保留。核对或合并后，点保存才会创建新修订。");
    });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = true;
      feedback.replaceChildren();
      const sentValue = control.value;
      describe("正在保存…");
      try {
        const response = await fetch(form.action, {
          method: "POST",
          headers: {"Accept": "application/json"},
          body: new URLSearchParams(new FormData(form)),
        });
        if (response.redirected) {
          describe("登录会话已失效。当前输入已保留，请重新登录。", true);
          return;
        }
        const result = await response.json();
        if (!response.ok) {
          describe(result.error || "保存失败，请重试。", true);
          if (response.status === 409 && result.current) {
            newerRevision = result.current.revision;
            conflict.querySelector("pre").textContent = result.current.value || "（空）";
            conflict.hidden = false;
            conflict.open = true;
          }
          return;
        }
        record.saved = sentValue;
        form.elements.revision.value = result.revision;
        conflict.hidden = true;
        describe(control.value === record.saved ? "已保存。" : "已保存发送的版本，当前输入还有未保存的修改。");
      } catch {
        describe("暂时无法保存。当前输入已保留，请稍后重试。", true);
      } finally {
        submit.disabled = false;
        syncGuard();
      }
    });
  }
})();
