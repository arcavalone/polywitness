(() => {
  const button = document.querySelector("#install");
  const status = document.querySelector("#state");
  const standalone = matchMedia("(display-mode: standalone)");
  function refresh() {
    button.hidden = standalone.matches || !!navigator.standalone;
  }
  refresh();
  standalone.addEventListener("change", refresh);
  let offer;
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    offer = event;
  });
  window.addEventListener("appinstalled", () => {
    button.hidden = true;
  });
  button.onclick = async () => {
    if (offer) {
      const prompt = offer;
      offer = null;
      try {
        await prompt.prompt();
        return;
      } catch {}
    }
    document.querySelector("#instructions").textContent =
      "On iPhone or iPad, open this page in Safari and choose Share → Add to Home Screen. On Android, use Chrome’s menu → Add to Home screen. On desktop, look for Install in the browser menu. If unavailable, bookmark this page.";
    document.querySelector("#setup").showModal();
  };
  async function prepare() {
    try {
      const registration = await navigator.serviceWorker.register("./sw.js");
      const notify = () => {
        if (registration.waiting && navigator.serviceWorker.controller)
          status.textContent = "Update ready. Close all Polywitness tabs and reopen the app.";
      };
      registration.addEventListener("updatefound", () => {
        registration.installing?.addEventListener("statechange", notify);
      });
      await navigator.serviceWorker.ready;
      status.textContent =
        "The sample wallet is available offline. Public lookups need a connection.";
      notify();
    } catch {
      status.textContent =
        "Offline storage is unavailable. Keep this page open to use the demo.";
    }
  }
  prepare();
  function appearance() {
    const mode = document.documentElement.dataset.theme;
    document.querySelector("meta[name=theme-color]").content =
      mode === "dark" ? "#111b29" : "#ffffff";
    try {
      localStorage.setItem("pw-demo-theme", mode);
    } catch {}
  }
  try {
    const saved = localStorage.getItem("pw-demo-theme");
    if (
      ["dark", "light"].includes(saved) &&
      saved !== document.documentElement.dataset.theme
    )
      document.querySelector("#mode").click();
  } catch {}
  appearance();
  document.querySelector("#mode").addEventListener("click", appearance);
})();
