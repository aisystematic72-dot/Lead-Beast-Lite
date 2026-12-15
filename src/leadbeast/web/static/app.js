// LeadBeast Lite: small helpers. HTMX does the rest.
(function () {
  // Error state for any HTMX list: a plain message and a Retry button.
  document.body.addEventListener("htmx:responseError", function (e) { showError(e, "The server had a problem."); });
  document.body.addEventListener("htmx:sendError", function (e) { showError(e, "Could not reach the server."); });
  function showError(e, msg) {
    var target = e.detail.target;
    if (!target || !e.detail.requestConfig) return;
    var cfg = e.detail.requestConfig;
    var text = msg;
    try { var body = JSON.parse(e.detail.xhr.responseText); if (body && body.message) text = body.message; } catch (_) {}
    if (cfg.verb === "get") {
      target.innerHTML = "";
      var box = document.createElement("div"); box.className = "state"; box.setAttribute("role", "alert");
      var p = document.createElement("p"); p.textContent = text; box.appendChild(p);
      var b = document.createElement("button"); b.type = "button"; b.textContent = "Retry";
      b.addEventListener("click", function () { htmx.ajax("GET", cfg.path, { target: target, swap: "innerHTML" }); });
      box.appendChild(b); target.appendChild(box);
    } else {
      var n = document.getElementById("flash");
      if (n) { n.className = "notice err"; n.textContent = text; n.hidden = false; }
    }
  }
  // Table rows: whole row clickable and keyboard usable.
  document.addEventListener("keydown", function (e) {
    var tr = e.target.closest && e.target.closest("tr.click");
    if (tr && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); tr.click(); }
  });
  document.body.addEventListener("click", function (e) {
    var tr = e.target.closest("tr.click");
    if (tr) { tr.parentElement.querySelectorAll("tr.selected").forEach(function (r) { r.classList.remove("selected"); r.setAttribute("aria-selected", "false"); });
      tr.classList.add("selected"); tr.setAttribute("aria-selected", "true"); }
    var copy = e.target.closest("[data-copy]");
    if (copy) {
      var src = document.getElementById(copy.getAttribute("data-copy"));
      if (src && navigator.clipboard) { navigator.clipboard.writeText(src.innerText).then(function () { copy.textContent = "Copied"; setTimeout(function () { copy.textContent = "Copy"; }, 1500); }); }
    }
    var open = e.target.closest("[data-open-dialog]");
    if (open) { var d = document.getElementById(open.getAttribute("data-open-dialog")); if (d) d.showModal(); }
    var close = e.target.closest("[data-close-dialog]");
    if (close) { var dd = close.closest("dialog"); if (dd) dd.close(); }
  });
})();
