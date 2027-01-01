(() => {
  const root = document.documentElement;
  const button = document.getElementById("theme");
  const key = "pw-theme";
  function apply(dark) {
    root.dataset.theme = dark ? "Dark" : "Light";
    document.querySelector('meta[name="theme-color"]').content = dark ? "#191c1e" : "#f3f0e8";
    if (button) {
      button.textContent = dark ? "Light" : "Dark";
      button.setAttribute("aria-label", "Switch to " + button.textContent + " theme");
    }
  }
  let dark = false;
  try { dark = localStorage.getItem(key) === "Dark"; } catch {}
  apply(dark);
  if (button) button.onclick = () => {
    apply(root.dataset.theme !== "Dark");
    try { localStorage.setItem(key, root.dataset.theme); } catch {}
  };
  window.addEventListener("storage", event => {
    if (event.key === key) apply(event.newValue === "Dark");
  });
})();
