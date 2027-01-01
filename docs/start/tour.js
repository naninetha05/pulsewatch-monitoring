(() => {
  const el = id => document.getElementById(id);
  // Avoid starting a second dashboard and its chart timers during first paint.
  const frame = document.querySelector(".preview iframe");
  function loadDemo() {
    if (!frame.hasAttribute("src")) frame.src = frame.dataset.src;
  }
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        observer.disconnect();
        loadDemo();
      }
    }, {rootMargin: "240px"});
    observer.observe(frame);
    frame.addEventListener("focus", loadDemo, {once:true});
  } else loadDemo();

  let name, limit, streak, open, checks;
  el("lab").onsubmit = e => {
    e.preventDefault();
    name = el("service").value.trim();
    limit = Number(el("limit").value);
    streak = 0;
    checks = [];
    open = false;
    el("events").replaceChildren();
    el("lab-title").textContent = name;
    el("lab-result").textContent = "Ready · Alert after " + limit + (limit === 1 ? " failure" : " failures");
    el("public-result").textContent = name + " · Awaiting first check";
    el("report").disabled = true;
    el("fail").disabled = el("pass").disabled = false;
    el("fail").focus();
  };
  function record(ok) {
    streak = ok ? 0 : streak + 1;
    const previous = open;
    open = streak >= limit;
    const message = previous !== open ? (open ? "Opened · simulated alert delivered" : "Closed · simulated recovery delivered")
      : open ? "Still down · no duplicate alert" : ok ? "Healthy" : "Holding · " + streak + " of " + limit;
    const code = ok ? 200 : 503;
    checks.push([checks.length + 1, code, open ? "down" : "up", message]);
    const entry = document.createElement("li");
    entry.textContent = "#" + checks.length + " · " + code + " · " + message;
    el("events").prepend(entry);
    if (el("events").children.length > 5) el("events").lastChild.remove();
    el("lab-result").textContent = entry.textContent;
    el("public-result").textContent = name + (open ? " · Outage" : " · No confirmed outage");
    el("report").disabled = false;
  }
  el("fail").onclick = () => record(false);
  el("pass").onclick = () => record(true);
  el("report").onclick = () => {
    const csv = ["check,http,incident_status,decision", ...checks.map(row => row.join(","))].join("\r\n");
    const a = document.createElement("a");
    a.download = "pulsewatch-simulation.csv";
    a.href = URL.createObjectURL(new Blob([csv], {type:"text/csv;charset=utf-8"}));
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const instructions = [
    ["py", el("shell").textContent],
    ["python3", "Terminal · Install Git, Python 3 and Docker Engine with the Compose v2 plugin. Check docker compose version."],
    ["python3", "Terminal · Start Docker Desktop. Check git --version and python3 --version."]
  ];
  el("platform").onchange = e => {
    const [launcher, hint] = instructions[e.target.selectedIndex];
    el("launcher").textContent = launcher;
    el("shell").textContent = hint;
  };
  el("stats").onclick = async () => {
    el("stats").disabled = true;
    el("counts").textContent = "Reading GitHub…";
    try {
      const res = await fetch("https://api.github.com/repos/naninetha05/pulsewatch-monitoring", {
        credentials:"omit", referrerPolicy:"no-referrer", signal:AbortSignal.timeout(7000), cache:"no-store"
      });
      if (!res.ok) throw Error();
      const data = await res.json();
      if (![data.stargazers_count, data.forks_count].every(Number.isInteger)) throw Error();
      el("counts").textContent = data.stargazers_count + " stars · " + data.forks_count + " forks · GitHub at " + new Date().toLocaleTimeString();
    } catch {
      el("counts").textContent = "GitHub unavailable. Try again or use the repository links above.";
    } finally { el("stats").disabled = false; }
  };
})();
