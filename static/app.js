window.Shelf = (() => {
  async function api(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      headers: {
        Accept: "application/json",
        ...(options.headers || {}),
      },
    });

    if (response.status === 401) {
      redirectToLogin();
      throw new Error("Login required.");
    }

    if (!response.ok) {
      let message = `Request failed (${response.status}).`;
      try {
        const data = await response.json();
        if (data && data.error) message = data.error;
      } catch (_error) {
        // keep the default message
      }
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }

    if (response.status === 204) return null;
    return response.json();
  }

  function redirectToLogin() {
    const next = window.location.pathname + window.location.search;
    window.location.href = "/login?next=" + encodeURIComponent(next);
  }

  function hue(text) {
    let total = 0;
    for (const character of String(text || "")) {
      total = (total + character.codePointAt(0)) % 360;
    }
    return total;
  }

  let toastTimer = null;

  function toast(message) {
    let element = document.getElementById("shelf-toast");
    if (!element) {
      element = document.createElement("div");
      element.id = "shelf-toast";
      element.className = "toast";
      element.setAttribute("role", "status");
      document.body.appendChild(element);
    }
    element.textContent = message;
    element.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => element.classList.remove("visible"), 2600);
  }

  function setupPwa() {
    if ("serviceWorker" in navigator) {
      const hadController = Boolean(navigator.serviceWorker.controller);
      let updateReloaded = false;
      navigator.serviceWorker.addEventListener("controllerchange", () => {
        if (!hadController || updateReloaded) return;
        updateReloaded = true;
        window.location.reload();
      });
      window.addEventListener("load", () => {
        navigator.serviceWorker
          .register("/sw.js", { scope: "/", updateViaCache: "none" })
          .then((registration) => {
            registration.update().catch(() => {});
          })
          .catch((error) => {
            console.warn("Service worker registration failed", error);
          });
      });
    }

    const installButton = document.getElementById("install-btn");
    if (!installButton) return;

    let deferredPrompt = null;
    const standalone =
      window.matchMedia("(display-mode: standalone)").matches ||
      window.navigator.standalone === true;
    if (standalone) {
      installButton.hidden = true;
      return;
    }

    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      deferredPrompt = event;
      installButton.hidden = false;
    });

    installButton.addEventListener("click", async () => {
      if (!deferredPrompt) return;
      installButton.hidden = true;
      deferredPrompt.prompt();
      try {
        await deferredPrompt.userChoice;
      } catch (_error) {
        // the prompt can be dismissed
      }
      deferredPrompt = null;
    });

    window.addEventListener("appinstalled", () => {
      installButton.hidden = true;
      deferredPrompt = null;
    });
  }

  function setupOfflineSync() {
    if (!window.ShelfOffline) return;
    const sync = () => {
      window.ShelfOffline.flush().catch(() => {});
    };
    window.addEventListener("online", sync);
    window.addEventListener("load", sync);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") sync();
    });
  }

  function cleanProfileQuery() {
    try {
      const url = new URL(window.location.href);
      if (!url.searchParams.has("profile")) return;
      url.searchParams.delete("profile");
      const query = url.searchParams.toString();
      window.history.replaceState(
        null,
        "",
        url.pathname + (query ? `?${query}` : "") + url.hash
      );
    } catch (_error) {
      // ignore malformed URLs
    }
  }

  cleanProfileQuery();
  setupPwa();
  setupOfflineSync();

  return { api, hue, toast, redirectToLogin };
})();
