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

  return { api, hue, toast, redirectToLogin };
})();
