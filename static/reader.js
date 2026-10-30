(() => {
  const dataElement = document.getElementById("reader-data");
  if (!dataElement) return;

  const data = JSON.parse(dataElement.textContent);
  const article = document.getElementById("book");
  const statusElement = document.getElementById("reader-status");
  const titleElement = document.getElementById("reader-title");
  const authorElement = document.getElementById("reader-author");
  const pageElement = document.getElementById("reader-page");
  const sourceElement = document.getElementById("reader-source");
  const progressFill = document.getElementById("reader-progress-fill");
  const finishButton = document.getElementById("finish-btn");
  const fontDown = document.getElementById("font-down");
  const fontUp = document.getElementById("font-up");

  const FONT_KEY = "shelf.reader.font";
  let status = data.status;
  let percent = Number(data.percent) || 0;
  let loaded = false;
  let userScrolled = false;
  let saveTimer = null;
  let metricsMax = 0;
  let pageTotal = 1;
  let lastPageLabel = "";
  let progressFrame = 0;
  let fontPx = parseInt(window.localStorage.getItem(FONT_KEY) || "19", 10);

  if (!Number.isFinite(fontPx)) fontPx = 19;

  function applyFont() {
    fontPx = Math.min(30, Math.max(15, fontPx));
    document.documentElement.style.setProperty("--reader-size", `${fontPx}px`);
    window.localStorage.setItem(FONT_KEY, String(fontPx));
  }

  function setStatusUI() {
    if (status === "finished") {
      finishButton.textContent = "Finished";
      finishButton.disabled = true;
      finishButton.classList.add("done");
    } else {
      finishButton.textContent = "Mark finished";
      finishButton.disabled = false;
      finishButton.classList.remove("done");
    }
  }

  function measureDocument() {
    const height = document.documentElement.scrollHeight;
    const viewport = Math.max(1, window.innerHeight);
    metricsMax = Math.max(0, height - viewport);
    pageTotal = Math.max(1, Math.ceil(height / viewport));
    scheduleProgressRender();
  }

  function currentPercent() {
    if (metricsMax <= 0) return status === "finished" ? 100 : 0;
    return Math.min(100, Math.max(0, (window.scrollY / metricsMax) * 100));
  }

  function renderProgress() {
    progressFrame = 0;
    const ratio = currentPercent() / 100;
    progressFill.style.transform = `scaleX(${ratio})`;
    const page = Math.min(
      pageTotal,
      Math.max(1, Math.round(ratio * (pageTotal - 1)) + 1)
    );
    const label = `Page ${page} / ${pageTotal}`;
    if (label !== lastPageLabel) {
      pageElement.textContent = label;
      lastPageLabel = label;
    }
  }

  function scheduleProgressRender() {
    if (!progressFrame) progressFrame = requestAnimationFrame(renderProgress);
  }

  function roundedPercent() {
    return Math.round(currentPercent() * 10) / 10;
  }

  async function saveProgress() {
    if (!loaded) return;
    try {
      const response = await Shelf.api(`/api/library/${data.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          author: data.author,
          cover: data.cover,
          percent: roundedPercent(),
        }),
      });
      if (response && response.book) {
        status = response.book.status;
        setStatusUI();
      }
    } catch (error) {
      console.warn("Could not save progress", error);
    }
  }

  function scheduleSave() {
    if (!loaded) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveProgress, 1200);
  }

  function saveOnExit() {
    if (!loaded) return;
    try {
      fetch(`/api/library/${data.id}`, {
        method: "PUT",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          author: data.author,
          cover: data.cover,
          percent: roundedPercent(),
        }),
      });
    } catch (_error) {
      // best effort
    }
  }

  function restoreScroll() {
    if (metricsMax <= 0) return;
    window.scrollTo(0, Math.round(metricsMax * (percent / 100)));
  }

  function waitForImages(root) {
    const images = [...root.querySelectorAll("img")];
    if (!images.length) return Promise.resolve();
    return Promise.all(
      images.map(
        (image) =>
          new Promise((resolve) => {
            if (image.complete) {
              resolve();
              return;
            }
            image.addEventListener("load", resolve, { once: true });
            image.addEventListener("error", resolve, { once: true });
          })
      )
    );
  }

  function changeFont(delta) {
    const ratio = currentPercent() / 100;
    fontPx += delta;
    applyFont();
    window.requestAnimationFrame(() => {
      measureDocument();
      if (metricsMax > 0) window.scrollTo(0, Math.round(metricsMax * ratio));
      scheduleProgressRender();
    });
  }

  applyFont();
  setStatusUI();

  fontDown.addEventListener("click", () => changeFont(-1));
  fontUp.addEventListener("click", () => changeFont(1));

  window.addEventListener(
    "scroll",
    () => {
      if (!loaded) return;
      scheduleProgressRender();
      scheduleSave();
    },
    { passive: true }
  );

  window.addEventListener(
    "resize",
    () => {
      if (loaded) measureDocument();
    },
    { passive: true }
  );

  for (const eventName of ["wheel", "touchmove", "keydown"]) {
    window.addEventListener(
      eventName,
      () => {
        userScrolled = true;
      },
      { passive: true }
    );
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") saveOnExit();
  });
  window.addEventListener("pagehide", saveOnExit);

  finishButton.addEventListener("click", async () => {
    finishButton.disabled = true;
    try {
      const response = await Shelf.api(`/api/library/${data.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          author: data.author,
          cover: data.cover,
          status: "finished",
        }),
      });
      status = response.book.status;
      setStatusUI();
      progressFill.style.transform = "scaleX(1)";
      window.scrollTo({
        top: document.documentElement.scrollHeight,
        behavior: "smooth",
      });
      Shelf.toast("Marked as finished");
    } catch (error) {
      setStatusUI();
      Shelf.toast(error.message || "Could not update this book.");
    }
  });

  function showError(message) {
    if (!statusElement) return;
    statusElement.replaceChildren();

    const box = document.createElement("div");
    box.className = "reader-error";
    const text = document.createElement("p");
    text.textContent = message;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn btn-primary";
    retry.textContent = "Try again";
    retry.addEventListener("click", () => window.location.reload());
    const link = document.createElement("a");
    link.className = "btn";
    link.href = data.gutenberg_url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "Open on Gutenberg";

    box.append(text, retry, link);
    statusElement.appendChild(box);
  }

  async function load() {
    try {
      const payload = await Shelf.api(`/api/book/${data.id}/content`);
      const book = payload.book || {};

      if (book.title) {
        data.title = book.title;
        titleElement.textContent = book.title;
        document.title = `${book.title} — Shelf`;
      }
      if (book.author) {
        data.author = book.author;
        authorElement.textContent = book.author;
      }
      if (book.cover) data.cover = book.cover;
      if (book.html_url) sourceElement.href = book.html_url;

      if (!payload.html) throw new Error("This edition appears to be empty.");

      article.innerHTML = payload.html;
      if (statusElement) statusElement.remove();
      loaded = true;

      if ("ResizeObserver" in window) {
        const observer = new ResizeObserver(() => {
          if (loaded) measureDocument();
        });
        observer.observe(article);
      }

      if (!status || status === "want") {
        try {
          const response = await Shelf.api(`/api/library/${data.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title: data.title,
              author: data.author,
              cover: data.cover,
              status: "reading",
              percent,
            }),
          });
          status = response.book.status;
          setStatusUI();
        } catch (error) {
          console.warn("Could not update library", error);
        }
      }

      window.requestAnimationFrame(() => {
        measureDocument();
        restoreScroll();
        waitForImages(article).then(() => {
          measureDocument();
          if (!userScrolled) restoreScroll();
        });
      });
    } catch (error) {
      showError(error.message || "Could not load this book.");
    }
  }

  load();
})();
