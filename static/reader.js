(() => {
  const dataElement = document.getElementById("reader-data");
  if (!dataElement) return;

  const data = JSON.parse(dataElement.textContent);
  const offlineMode = Boolean(data.offline);
  if (offlineMode) {
    data.id =
      Number(new URLSearchParams(window.location.search).get("id")) || 0;
  }

  const article = document.getElementById("book");
  const statusElement = document.getElementById("reader-status");
  const titleElement = document.getElementById("reader-title");
  const authorElement = document.getElementById("reader-author");
  const pageElement = document.getElementById("reader-page");
  const sourceElement = document.getElementById("reader-source");
  const progressFill = document.getElementById("reader-progress-fill");
  const finishButton = document.getElementById("finish-btn");
  const downloadButton = document.getElementById("download-btn");
  const fontDown = document.getElementById("font-down");
  const fontUp = document.getElementById("font-up");

  const FONT_KEY = "shelf.reader.font";
  const WORDS_PER_PAGE = 300;
  let status = data.status || null;
  let percent = Number(data.percent) || 0;
  let storedHtml = "";
  let loaded = false;
  let userScrolled = false;
  let saveTimer = null;
  let metricsMax = 0;
  let pageTotal = 1;
  let currentPage = 1;
  let pageMarkers = [];
  let markerTops = [];
  let headerHeight = 0;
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

  function buildPageMarkers(root) {
    for (const oldMarker of root.querySelectorAll(".page-mark")) {
      oldMarker.remove();
    }
    pageMarkers = [];
    markerTops = [];
    pageTotal = 1;

    const textNodes = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.nodeValue && node.nodeValue.trim()) textNodes.push(node);
    }

    const wordPattern = /\S+/g;
    let wordsOnPage = 0;
    let page = 1;

    for (const original of textNodes) {
      let node = original;
      while (node && node.nodeValue) {
        const text = node.nodeValue;
        let boundary = -1;
        wordPattern.lastIndex = 0;

        let match;
        while ((match = wordPattern.exec(text)) !== null) {
          wordsOnPage += 1;
          if (wordsOnPage >= WORDS_PER_PAGE) {
            boundary = match.index + match[0].length;
            break;
          }
        }

        if (boundary < 0) break;

        const remainder = node.splitText(boundary);
        page += 1;

        const marker = document.createElement("span");
        marker.className = "page-mark";
        marker.dataset.page = String(page);
        marker.setAttribute("aria-hidden", "true");
        remainder.parentNode.insertBefore(marker, remainder);
        pageMarkers.push(marker);

        wordsOnPage = 0;
        node = remainder;
      }
    }

    if (page > 1 && wordsOnPage === 0) {
      const lastMarker = pageMarkers.pop();
      if (lastMarker) lastMarker.remove();
      page -= 1;
    }

    pageTotal = page;
  }

  function measureDocument() {
    const height = document.documentElement.scrollHeight;
    const viewport = Math.max(1, window.innerHeight);
    metricsMax = Math.max(0, height - viewport);

    const bar = document.querySelector(".reader-bar");
    headerHeight = bar ? bar.offsetHeight : 0;

    const scrollTop = window.scrollY;
    markerTops = pageMarkers.map(
      (marker) => marker.getBoundingClientRect().top + scrollTop
    );
    scheduleProgressRender();
  }

  function pageForScroll() {
    if (pageTotal <= 1) return 1;
    if (metricsMax <= 0) return status === "finished" ? pageTotal : 1;
    if (window.scrollY >= metricsMax - 2) return pageTotal;

    const target = window.scrollY + headerHeight + 6;
    let low = 0;
    let high = markerTops.length - 1;
    let found = -1;
    while (low <= high) {
      const middle = (low + high) >> 1;
      if (markerTops[middle] <= target) {
        found = middle;
        low = middle + 1;
      } else {
        high = middle - 1;
      }
    }
    return Math.min(pageTotal, found + 2);
  }

  function currentPercent() {
    if (metricsMax <= 0) return status === "finished" ? 100 : 0;
    return Math.min(100, Math.max(0, (window.scrollY / metricsMax) * 100));
  }

  function renderProgress() {
    progressFrame = 0;
    const ratio = currentPercent() / 100;
    progressFill.style.transform = `scaleX(${ratio})`;
    currentPage = pageForScroll();
    const label = `Page ${currentPage} / ${pageTotal}`;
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

  function buildLocalProgress(overrides = {}) {
    const value =
      overrides.percent !== undefined ? overrides.percent : roundedPercent();
    let nextStatus =
      overrides.status !== undefined ? overrides.status : status;
    if (!nextStatus) nextStatus = "reading";
    if (nextStatus !== "finished" && value >= 99.5) nextStatus = "finished";
    const finished = nextStatus === "finished";
    return {
      id: data.id,
      title: overrides.title || data.title,
      author: overrides.author || data.author,
      cover: overrides.cover || data.cover,
      percent: finished ? 100 : value,
      status: nextStatus,
      page: finished ? pageTotal : currentPage,
      page_total: pageTotal,
      updatedAt: Date.now(),
      pending: overrides.pending !== false,
    };
  }

  async function saveLocalProgress(overrides = {}) {
    if (!window.ShelfOffline || !data.id) return null;
    try {
      return await ShelfOffline.saveProgress(buildLocalProgress(overrides));
    } catch (error) {
      console.warn("Could not save local progress", error);
      return null;
    }
  }

  async function hydrateLocalProgress() {
    if (!window.ShelfOffline || !data.id) return;
    try {
      const local = await ShelfOffline.getProgress(data.id);
      if (!local) return;
      if (offlineMode || local.pending) {
        const localPercent = Number(local.percent);
        if (Number.isFinite(localPercent)) percent = localPercent;
        if (local.status) status = local.status;
        setStatusUI();
      }
    } catch (_error) {
      // local progress is best effort
    }
  }

  async function saveProgress() {
    if (!loaded) return;
    const local = await saveLocalProgress();
    if (offlineMode || !navigator.onLine) return;

    try {
      const response = await Shelf.api(`/api/library/${data.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          author: data.author,
          cover: data.cover,
          percent: roundedPercent(),
          page: currentPage,
          page_total: pageTotal,
        }),
      });
      if (response && response.book) {
        status = response.book.status;
        setStatusUI();
        if (window.ShelfOffline && local) {
          try {
            await ShelfOffline.saveProgress({
              ...local,
              percent: response.book.percent,
              status: response.book.status,
              page: response.book.page,
              page_total: response.book.page_total,
              pending: false,
              updatedAt: Date.now(),
            });
          } catch (_error) {
            // keep the pending entry for a later retry
          }
        }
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
    if (window.ShelfOffline && data.id) {
      ShelfOffline.saveProgress(buildLocalProgress()).catch(() => {});
    }
    if (offlineMode || !navigator.onLine) return;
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
          page: currentPage,
          page_total: pageTotal,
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

  function attachResizeObserver() {
    if (!("ResizeObserver" in window)) return;
    const observer = new ResizeObserver(() => {
      if (loaded) measureDocument();
    });
    observer.observe(article);
  }

  function queueInitialLayout() {
    window.requestAnimationFrame(() => {
      measureDocument();
      restoreScroll();
      waitForImages(article).then(() => {
        measureDocument();
        if (!userScrolled) restoreScroll();
      });
    });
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

  function setDownloadedUI() {
    if (!downloadButton) return;
    downloadButton.classList.add("downloaded");
    downloadButton.disabled = true;
    downloadButton.title = "Downloaded — available offline";
    downloadButton.setAttribute("aria-label", downloadButton.title);
  }

  async function downloadCurrentBook() {
    if (
      !downloadButton ||
      !storedHtml ||
      downloadButton.classList.contains("downloaded")
    ) {
      return;
    }
    if (!window.ShelfOffline) {
      Shelf.toast("Offline storage is not available in this browser.");
      return;
    }

    downloadButton.disabled = true;
    try {
      await ShelfOffline.saveBook({
        id: data.id,
        title: data.title,
        author: data.author,
        cover: data.cover,
        html: storedHtml,
        gutenberg_url: sourceElement.href,
        cachedAt: Date.now(),
      });
      await saveLocalProgress({ pending: true });
      await ShelfOffline.requestPersistence();
      ShelfOffline.flush().catch(() => {});
      setDownloadedUI();
      Shelf.toast("Downloaded — ready for offline reading");
    } catch (error) {
      downloadButton.disabled = false;
      Shelf.toast(error.message || "Could not save this book offline.");
    }
  }

  async function setupDownloadButton() {
    if (!downloadButton || offlineMode) return;
    downloadButton.addEventListener("click", downloadCurrentBook);
    if (!window.ShelfOffline) return;
    try {
      const existing = await ShelfOffline.getBook(data.id);
      if (existing) setDownloadedUI();
    } catch (_error) {
      // the download button can still try
    }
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

  article.addEventListener(
    "error",
    (event) => {
      if (event.target instanceof HTMLImageElement) {
        event.target.style.display = "none";
      }
    },
    true
  );

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") saveOnExit();
  });
  window.addEventListener("pagehide", saveOnExit);

  finishButton.addEventListener("click", async () => {
    finishButton.disabled = true;
    const local = await saveLocalProgress({ status: "finished", percent: 100 });
    status = "finished";
    setStatusUI();
    progressFill.style.transform = "scaleX(1)";
    window.scrollTo({
      top: document.documentElement.scrollHeight,
      behavior: "smooth",
    });

    if (offlineMode || !navigator.onLine) {
      Shelf.toast("Finished — will sync when online");
      return;
    }

    try {
      const response = await Shelf.api(`/api/library/${data.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: data.title,
          author: data.author,
          cover: data.cover,
          status: "finished",
          page: pageTotal,
          page_total: pageTotal,
        }),
      });
      status = response.book.status;
      setStatusUI();
      if (window.ShelfOffline && local) {
        try {
          await ShelfOffline.saveProgress({
            ...local,
            status: response.book.status,
            percent: 100,
            pending: false,
            updatedAt: Date.now(),
          });
        } catch (_error) {
          // the pending entry will retry
        }
      }
      Shelf.toast("Marked as finished");
    } catch (_error) {
      Shelf.toast("Finished — will sync when online");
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
    if (offlineMode) {
      link.href = "/downloads";
      link.textContent = "Back to downloads";
    } else {
      link.href = data.gutenberg_url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "Open on Gutenberg";
    }

    box.append(text, retry, link);
    statusElement.appendChild(box);
  }

  async function load() {
    try {
      await hydrateLocalProgress();

      if (offlineMode) {
        if (!window.ShelfOffline) {
          throw new Error("Offline storage is not available in this browser.");
        }
        if (!data.id) throw new Error("No book was selected.");
        const book = await ShelfOffline.getBook(data.id).catch(() => null);
        if (!book) throw new Error("This book is not downloaded on this device.");

        data.title = book.title || "Downloaded book";
        data.author = book.author || "Unknown author";
        data.cover = book.cover || "";
        titleElement.textContent = data.title;
        authorElement.textContent = data.author;
        document.title = `${data.title} — Shelf`;
        if (book.gutenberg_url) sourceElement.href = book.gutenberg_url;

        storedHtml = book.html || "";
        if (!storedHtml) {
          throw new Error("The downloaded copy of this book is empty.");
        }

        article.innerHTML = storedHtml;
        buildPageMarkers(article);
        if (statusElement) statusElement.remove();
        loaded = true;
        setStatusUI();
        attachResizeObserver();
        queueInitialLayout();
        return;
      }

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

      storedHtml = payload.html || "";
      if (!storedHtml) throw new Error("This edition appears to be empty.");

      article.innerHTML = storedHtml;
      buildPageMarkers(article);
      if (statusElement) statusElement.remove();
      loaded = true;
      setStatusUI();
      attachResizeObserver();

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

      setupDownloadButton();
      queueInitialLayout();
    } catch (error) {
      showError(error.message || "Could not load this book.");
    }
  }

  load();
})();
