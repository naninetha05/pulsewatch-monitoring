// Homepage simulation. Synthetic data only: no network requests, no storage.
// Decision wording and defaults mirror app/incidents.py (2 confirmations,
// 1 recovery check, 1,000 ms slow threshold) and app/notify.py (retry backoff).
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  if (!$("console")) return;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let paused = reduce.matches;
  // Keep the remaining time for each step when the visitor pauses the replay.
  const timers = new Set();
  function arm(task) {
    task.start = performance.now();
    task.id = setTimeout(() => {
      timers.delete(task);
      task.fn();
    }, task.left);
  }
  function later(fn, left) {
    if (paused) { fn(); return; }
    const task = {fn, left};
    timers.add(task);
    arm(task);
    return task;
  }
  function cancel(task) {
    if (timers.delete(task)) clearTimeout(task.id);
  }
  function clearSteps() {
    timers.forEach(cancel);
  }
  let phase = 0;          // 0 healthy, 1 incident open, 2 recovered
  let minute = 0;         // minutes after 13:38 UTC
  let incidentId = 1041;
  let samples = [];
  let started = null;

  const stamp = (m, s = 0) => {
    const t = 13 * 60 + 38 + m;
    return String(Math.floor(t / 60) % 24).padStart(2, "0") + ":" + String(t % 60).padStart(2, "0") + ":" + String(s).padStart(2, "0");
  };
  const healthy = m => Math.round(150 + 28 * Math.sin(m * 0.7) + 16 * Math.cos(m * 2.3));
  const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  function reset() {
    minute = 24;
    samples = Array.from({length: 24}, (_, i) => ({m: i, code: 200, ms: healthy(i)}));
    started = null;
  }

  // ---- rendering -------------------------------------------------------
  const W = 600, H = 170, MAX = 1400;
  function drawChart() {
    const view = samples.slice(-30);
    const x = i => (i / Math.max(1, view.length - 1)) * W;
    const y = ms => H - 8 - Math.min(ms, MAX) / MAX * (H - 20);
    const pts = view.map((s, i) => x(i).toFixed(1) + "," + y(s.code === 200 ? s.ms : 60).toFixed(1));
    let svg = '<title id="chart-label">Checkout API response time</title>' +
      '<defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#5cd39a" stop-opacity=".22"/><stop offset="1" stop-color="#5cd39a" stop-opacity="0"/></linearGradient></defs>' +
      [350, 700].map(v => '<path class="gl" d="M0 ' + y(v) + "H" + W + '"/>').join("") +
      '<path class="thr" d="M0 ' + y(1000) + "H" + W + '"/>';
    // Shade the open incident.
    const a = view.findIndex(s => s.open);
    if (a >= 0) {
      let b = view.length - 1 - [...view].reverse().findIndex(s => s.open);
      svg += '<rect class="incident" x="' + x(a) + '" y="0" width="' + Math.max(6, x(b) - x(a) + 6) + '" height="' + H + '"/>';
    }
    svg += '<polygon class="area" points="0,' + H + " " + pts.join(" ") + " " + W + "," + H + '"/>';
    svg += '<polyline class="line" points="' + pts.join(" ") + '"/>';
    view.forEach((s, i) => {
      if (s.code !== 200) svg += '<rect class="fail" x="' + (x(i) - 3) + '" y="' + (H - 14) + '" width="6" height="14"/>';
    });
    $("chart").innerHTML = svg;
    const last = view[view.length - 1];
    $("axis-start").textContent = stamp(view[0].m).slice(0, 5);
    $("axis-end").textContent = stamp(last.m).slice(0, 5);
    const ok = view.filter(s => s.code === 200).map(s => s.ms);
    $("chart").setAttribute("aria-label", "Checkout API response time, last " + view.length + " checks. " +
      (view.length - ok.length) + " failed. Successful responses ranged from " + Math.min(...ok) + " to " + Math.max(...ok) + " ms.");
    tween($("m-latest"), last.code === 200 ? last.ms : null);
    $("m-code").textContent = last.code;
    $("m-code").className = last.code === 200 ? "" : "bad";
    $("m-latest").className = last.code !== 200 ? "bad" : last.ms > 1000 ? "warn" : "";
    const rows = samples.slice(-12).map(s => "<tr><td>" + stamp(s.m) + "</td><td>" + s.code + "</td><td>" + (s.code === 200 ? s.ms + " ms" : "—") + "</td><td>" +
      (s.code !== 200 ? "Failed" : s.ms > 1000 ? "Slow" : "Healthy") + "</td></tr>").join("");
    $("check-rows").innerHTML = rows;
    const seek = $("seek");
    seek.max = view.length - 1;
    if (document.activeElement !== seek) seek.value = seek.max;
    seek.oninput = () => {
      const point = view[Number(seek.value)];
      const text = stamp(point.m) + " · HTTP " + point.code + (point.code === 200 ? " · " + point.ms + " ms" : "");
      $("reading").textContent = text;
      seek.setAttribute("aria-valuetext", text);
    };
    seek.oninput();
  }

  let shown = 0, raf = 0;
  function tween(el, target) {
    cancelAnimationFrame(raf);
    if (target === null) { el.textContent = "—"; shown = 0; return; }
    if (paused || !shown) { shown = target; el.textContent = target.toLocaleString("en-US") + " ms"; return; }
    const from = shown, t0 = performance.now();
    const step = now => {
      const p = Math.min(1, (now - t0) / 500), v = Math.round(from + (target - from) * (1 - (1 - p) ** 3));
      el.textContent = v.toLocaleString("en-US") + " ms";
      if (p < 1) raf = requestAnimationFrame(step); else shown = target;
    };
    raf = requestAnimationFrame(step);
  }

  function node(id, cls) {
    const el = $(id);
    el.classList.remove("ok", "warn", "bad", "sent", "retry", "send", "idle");
    if (cls) el.classList.add(...cls.split(/\s+/).filter(Boolean));
  }
  function logItem(list, time, html, delay) {
    const empty = list.querySelector(".empty");
    if (empty) empty.remove();
    const li = document.createElement("li");
    li.className = "new";
    li.style.animationDelay = delay + "ms";
    li.innerHTML = "<time>" + time.slice(0, 5) + "</time><div>" + html + "</div>";
    list.append(li);
    list.scrollTop = list.scrollHeight;
  }

  // ---- scenario --------------------------------------------------------
  // Each step runs after `gap` ms. With reduced motion or paused motion the
  // sequence is applied immediately. The status line reflects the final state
  // at once, so assistive technology hears one concise summary.
  function play(steps) {
    clearSteps();
    const gap = paused ? 0 : 650;
    steps.forEach((fn, i) => {
      if (!gap) fn(0);
      else later(() => fn(0), i * gap);
    });
  }
  function sample(code, ms, text, cls, why, extra) {
    return () => {
      const m = minute++;
      const s = {m, code, ms, open: extra === "open"};
      samples.push(s);
      drawChart();
      logItem($("timeline"), stamp(m), '<b class="' + cls + '">' + esc(text) + "</b>" + (why ? '<span class="why">' + esc(why) + "</span>" : ""), 0);
      $("decision").textContent = why || text;
      node("n-check", "svc " + (code !== 200 ? "bad" : ms > 1000 ? "warn" : ""));
      $("l-check").classList.toggle("bad", code !== 200);
    };
  }
  function deliver(channel, linkId, nodeId, entries, final) {
    return () => {
      node(linkId, "link send");
      node("l-queue", "link send");
      entries.forEach(([time, html]) => logItem($("deliveries"), time, html, 0));
      later(() => {
        node(linkId, "link " + final);
        node(nodeId, "node ch " + final);
        node("l-queue", "link idle");
      }, 500);
    };
  }
  function setSignal(text, cls) {
    $("signal").textContent = text;
    $("signal").className = "state " + cls;
    $("announce").textContent = text;
  }

  function outage() {
    phase = 1;
    incidentId++;
    const id = "#" + incidentId;
    started = minute + 1;
    setSignal("Slow · Awaiting second check", "warn");
    const opened = stamp(minute + 1, 1), retryAt = stamp(minute + 2, 0), retried = stamp(minute + 2, 1);
    const body = "Opened [critical] Checkout API";
    play([
      sample(200, 1240, "200 · 1,240 ms · slow", "warn", "1 of 2 consecutive problems. Holding, no incident yet."),
      () => {
        sample(503, 0, "503 · Unexpected HTTP 503", "bad", "2 consecutive problems: Unexpected HTTP 503", "open")();
        setSignal("Down · Incident " + id + " open, critical", "bad");
      },
      () => logItem($("timeline"), stamp(minute - 1), '<b class="bad">Incident ' + id + " opened · critical</b><span class=\"why\">Reason stored with the event</span>", 0),
      deliver("slack", "l-slack", "n-slack", [[opened, '<b class="ok">slack · accepted</b><span class="why">' + body + "</span>"]], "sent"),
      deliver("hook", "l-hook", "n-hook", [[opened, '<b class="warn">webhook · retry</b><span class="why">HTTP_502 · next attempt ' + retryAt + "</span>"]], "retry"),
      sample(503, 0, "503 · still failing", "bad", "Incident " + id + " remains open. Message updated.", "open"),
      deliver("hook", "l-hook", "n-hook", [[retried, '<b class="ok">webhook · accepted</b><span class="why">Same Idempotency-Key as the first attempt</span>']], "sent"),
    ]);
    $("scenario").textContent = "Restore Checkout API";
    $("blip").disabled = true;
  }
  function recover() {
    phase = 2;
    const id = "#" + incidentId;
    setSignal("Recovered · Incident " + id + " resolved", "ok");
    const ms = 164, when = stamp(minute, 1), dur = (minute - started) * 60;
    play([
      () => { phase = 2; sample(200, ms, "200 · " + ms + " ms", "ok", "Recovery confirmed after 1 healthy check(s). Latest http: 200, " + ms + " ms")(); },
      () => logItem($("timeline"), stamp(minute - 1), '<b class="ok">Incident ' + id + " closed</b><span class=\"why\">Duration " + dur + "s</span>", 0),
      deliver("slack", "l-slack", "n-slack", [[when, '<b class="ok">slack · accepted</b><span class="why">Closed [critical] Checkout API</span>']], "sent"),
      deliver("hook", "l-hook", "n-hook", [[when, '<b class="ok">webhook · accepted</b><span class="why">Closed [critical] Checkout API</span>']], "sent"),
    ]);
    $("scenario").textContent = "Reset to healthy";
  }
  function healthyState(announce = true) {
    clearSteps();
    phase = 0;
    reset();
    $("timeline").innerHTML = "";
    $("deliveries").innerHTML = '<li class="empty">No notifications. Nothing has been confirmed.</li>';
    logItem($("timeline"), stamp(23), '<b class="ok">200 · ' + samples[23].ms + " ms</b><span class=\"why\">Healthy. No open incident.</span>", 0);
    ["n-store", "n-search"].forEach(n => node(n, "svc"));
    node("n-check", "svc");
    ["n-hook", "n-slack"].forEach(n => node(n, "node ch"));
    ["l-queue", "l-hook", "l-slack"].forEach(n => node(n, "link idle"));
    $("l-check").classList.remove("bad");
    $("decision").textContent = "Healthy. No open incident.";
    drawChart();
    if (announce) setSignal("Healthy · All checks passing", "ok");
    $("scenario").textContent = "Simulate an outage";
    $("blip").disabled = false;
  }
  function blip() {
    play([
      sample(503, 0, "503 · Unexpected HTTP 503", "bad", "1 of 2 consecutive problems. Holding, no incident."),
      sample(200, healthy(minute), "200 · healthy", "ok", "Healthy. The failure streak ended without an incident."),
    ]);
    $("announce").textContent = "One failed check recorded. No incident opened because two consecutive problems are required.";
  }

  let preview;
  function cancelPreview() {
    cancel(preview);
  }
  function previewIncident() {
    cancelPreview();
    healthyState();
    outage();
    if (paused) recover();
    else preview = later(recover, 5500);
  }
  $("watch").onclick = previewIncident;
  $("scenario").addEventListener("click", () => {
    cancelPreview();
    if (phase === 0) outage();
    else if (phase === 1) recover();
    else healthyState();
  });
  $("blip").addEventListener("click", () => { cancelPreview(); if (phase === 0) blip(); });

  const root = document.documentElement;
  function setMotion() {
    for (const task of timers) {
      if (paused && task.id != null) {
        clearTimeout(task.id);
        task.left = Math.max(0, task.left - (performance.now() - task.start));
        task.id = null;
      } else if (!paused && task.id == null) arm(task);
    }
    root.classList.toggle("motion-off", paused);
    $("pause").textContent = paused ? "Play motion" : "Pause motion";
    $("pause").setAttribute("aria-pressed", String(paused));
  }
  $("pause").addEventListener("click", () => { paused = !paused; setMotion(); });
  reduce.addEventListener("change", () => { paused = reduce.matches; setMotion(); });
  setMotion();
  healthyState(false);
  if (!paused && !location.hash) {
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      if (!paused && !phase) preview = later(previewIncident, 1600);
    });
    observer.observe($("chart"));
    for (const type of ["pointerdown", "keydown"]) {
      document.addEventListener(type, () => {
        observer.disconnect();
        if (!phase) cancelPreview();
      }, {once:true});
    }
  }

  // ---- FIG. 03 replay --------------------------------------------------
  // Same sequence as tests/test_explain.py::test_replay.
  const codes = [503, 200, 503, 200, 503, 503, 200, 200];
  function replay(open, close) {
    let down = 0, up = 0, active = false;
    const out = [];
    codes.forEach((code, i) => {
      const failed = code !== 200;
      down = failed ? down + 1 : 0;
      up = failed ? 0 : up + 1;
      let mark = "";
      if (!active && failed && down >= open) { active = true; mark = "opened"; }
      else if (active && !failed && up >= close) { active = false; mark = "closed"; }
      out.push({failed, open: active || mark === "closed", mark, i});
    });
    return out;
  }
  function renderReplay() {
    const open = Number($("r-open").value), close = Number($("r-close").value);
    const rows = replay(open, close);
    const items = $("strip").children;
    rows.forEach((r, i) => {
      items[i].className = [r.failed ? "f" : "", r.open ? "open" : "", r.mark].join(" ").trim();
      items[i].setAttribute("aria-label", "Check " + (i + 1) + ", HTTP " + codes[i] + (r.mark ? ", incident " + r.mark : ""));
    });
    const opened = rows.filter(r => r.mark === "opened");
    const n = opened.length;
    $("replay-count").textContent = n + (n === 1 ? " incident" : " incidents");
    $("replay-count").className = "tag " + (n > 1 ? "bad" : n ? "warn" : "ok");
    const list = opened.map(r => "check " + (r.i + 1)).join(", ");
    $("replay-out").textContent = n ? "This rule opens " + n + (n === 1 ? " incident" : " incidents") + " at " + list + "." : "This rule opens no incident for these checks.";
  }
  $("replay-form").addEventListener("change", renderReplay);
  renderReplay();
})();
