(() => {
  const dataElement = document.getElementById("reader-data");
  if (!dataElement) return;

  window.addEventListener("error", (event) => {
    window.__shelfError = `${event.message || ""} @ ${event.filename || ""}:${event.lineno || ""}`;
  });
  window.addEventListener("unhandledrejection", (event) => {
    window.__shelfError = String(event.reason);
  });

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
  const saveProgressButton = document.getElementById("save-progress-btn");
  const finishButton = document.getElementById("finish-btn");
  const downloadButton = document.getElementById("download-btn");
  const fontDown = document.getElementById("font-down");
  const fontUp = document.getElementById("font-up");
  const autoReadBtn = document.getElementById("auto-read-btn");
  const autoReadRpmInput = document.getElementById("auto-read-rpm");
  const bookmarkBtn = document.getElementById("bookmark-btn");
  const bookmarkJumpBtn = document.getElementById("bookmark-jump-btn");
  const bookmarkBanner = document.getElementById("bookmark-mode-banner");
  const bookmarkCancelBtn = document.getElementById("bookmark-cancel-btn");
  const rsvpBtn = document.getElementById("rsvp-btn");
  const searchBtn = document.getElementById("search-btn");
  const highlightsBtn = document.getElementById("highlights-btn");
  const highlightsCountBadge = document.getElementById("highlights-count");
  const readerDrawer = document.getElementById("reader-drawer");
  const drawerCloseBtn = document.getElementById("drawer-close-btn");
  const drawerTabSearch = document.getElementById("drawer-tab-search");
  const drawerTabHighlights = document.getElementById("drawer-tab-highlights");
  const drawerPanelSearch = document.getElementById("drawer-panel-search");
  const drawerPanelHighlights = document.getElementById("drawer-panel-highlights");
  const bookSearchForm = document.getElementById("book-search-form");
  const bookSearchInput = document.getElementById("book-search-input");
  const bookSearchSummary = document.getElementById("book-search-summary");
  const bookSearchResults = document.getElementById("book-search-results");
  const highlightsSummary = document.getElementById("highlights-summary");
  const highlightsListEl = document.getElementById("highlights-list");
  const exportHighlightsBtn = document.getElementById("export-highlights-btn");
  const selectionPopover = document.getElementById("selection-popover");
  const selNoteBtn = document.getElementById("sel-note-btn");
  const selDefineBtn = document.getElementById("sel-define-btn");
  const selRsvpBtn = document.getElementById("sel-rsvp-btn");
  const selectionNoteBox = document.getElementById("selection-note-box");
  const selectionNoteInput = document.getElementById("selection-note-input");
  const selectionNoteSave = document.getElementById("selection-note-save");
  const selectionDictBox = document.getElementById("selection-dict-box");
  const rsvpModal = document.getElementById("rsvp-modal");
  const rsvpCloseBtn = document.getElementById("rsvp-close-btn");
  const rsvpProgressMeta = document.getElementById("rsvp-progress-meta");
  const rsvpLeft = document.getElementById("rsvp-left");
  const rsvpPivot = document.getElementById("rsvp-pivot");
  const rsvpRight = document.getElementById("rsvp-right");
  const rsvpContext = document.getElementById("rsvp-context");
  const rsvpPrevBtn = document.getElementById("rsvp-prev-btn");
  const rsvpPlayBtn = document.getElementById("rsvp-play-btn");
  const rsvpNextBtn = document.getElementById("rsvp-next-btn");
  const rsvpRpmInput = document.getElementById("rsvp-rpm-input");
  const rsvpBookmarkCloseBtn = document.getElementById("rsvp-bookmark-close-btn");

  const FONT_KEY = "shelf.reader.font";
  const RPM_KEY = "shelf.reader.rpm";
  const WORDS_PER_PAGE = 300;
  let progressRevision = Number(data.progress_revision) || 0;
  let status = data.status || null;
  let percent = Number(data.percent) || 0;
  let savedPage = Number(data.page) || 0;
  let bookmarkWord =
    data.bookmark_word !== null &&
    data.bookmark_word !== undefined &&
    Number.isFinite(Number(data.bookmark_word))
      ? Number(data.bookmark_word)
      : null;
  let bookmarkText = data.bookmark_text || null;
  let storedHtml = "";
  let loaded = false;
  let userScrolled = false;
  let saveTimer = null;
  let metricsMax = 0;
  let pageTotal = 1;
  let currentPage = 1;
  let totalWords = 0;
  let textNodeIndex = [];
  let pageMarkers = [];
  let markerTops = [];
  let headerHeight = 0;
  let lastPageLabel = "";
  let progressFrame = 0;
  let pickingBookmark = false;
  let overlayLayer = null;
  let highlightsLayerEl = null;
  let bookmarkHighlightEl = null;
  let bookmarkHoverEl = null;
  let highlights = [];
  let activeSelection = null;
  let pendingHighlightColor = "amber";
  let rsvpOpen = false;
  let rsvpPlaying = false;
  let rsvpWordIndex = 0;
  let rsvpTimer = null;
  let autoReading = false;
  let autoReadFrame = 0;
  let autoReadLastTs = 0;
  let autoScrollCarry = 0;
  let isAutoScrollTick = false;
  let autoSaveLastTs = 0;
  let settleUntil = 0;
  let lastMeasuredHeight = -1;
  let fontPx = parseInt(window.localStorage.getItem(FONT_KEY) || "19", 10);
  let rpm = parseInt(window.localStorage.getItem(RPM_KEY) || "200", 10);

  if (!Number.isFinite(fontPx)) fontPx = 19;
  if (!Number.isFinite(rpm) || rpm < 1) rpm = 200;
  if (autoReadRpmInput) autoReadRpmInput.value = String(rpm);
  if (rsvpRpmInput) rsvpRpmInput.value = String(rpm);

  const sharedRange = document.createRange();

  if ("scrollRestoration" in history) {
    try {
      history.scrollRestoration = "manual";
    } catch (_error) {
      // ignore
    }
  }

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
    if (overlayLayer && overlayLayer.parentNode) {
      overlayLayer.remove();
    }
    for (const oldMarker of root.querySelectorAll(".page-mark")) {
      oldMarker.remove();
    }
    pageMarkers = [];
    markerTops = [];
    textNodeIndex = [];
    totalWords = 0;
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
        let wordsInSegment = 0;
        wordPattern.lastIndex = 0;

        let match;
        while ((match = wordPattern.exec(text)) !== null) {
          wordsOnPage += 1;
          wordsInSegment += 1;
          if (wordsOnPage >= WORDS_PER_PAGE) {
            boundary = match.index + match[0].length;
            break;
          }
        }

        if (boundary < 0) {
          if (wordsInSegment > 0) {
            textNodeIndex.push({
              node,
              startWord: totalWords,
              wordCount: wordsInSegment,
            });
            totalWords += wordsInSegment;
          }
          break;
        }

        const remainder = node.splitText(boundary);
        if (wordsInSegment > 0) {
          textNodeIndex.push({
            node,
            startWord: totalWords,
            wordCount: wordsInSegment,
          });
          totalWords += wordsInSegment;
        }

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
    ensureOverlayLayer(root);
  }

  function ensureOverlayLayer(root) {
    if (!overlayLayer) {
      overlayLayer = document.createElement("div");
      overlayLayer.className = "bookmark-overlay-layer";
      overlayLayer.setAttribute("aria-hidden", "true");

      highlightsLayerEl = document.createElement("div");
      highlightsLayerEl.className = "highlights-overlay-layer";

      bookmarkHoverEl = document.createElement("div");
      bookmarkHoverEl.className = "bookmark-line-hover";
      bookmarkHoverEl.hidden = true;

      bookmarkHighlightEl = document.createElement("div");
      bookmarkHighlightEl.className = "bookmark-line-highlight";
      bookmarkHighlightEl.hidden = true;

      const badge = document.createElement("div");
      badge.className = "bookmark-line-badge";
      const badgeLabel = document.createElement("span");
      badgeLabel.textContent = "Bookmarked line";
      const clearBtn = document.createElement("button");
      clearBtn.type = "button";
      clearBtn.className = "bookmark-clear-inline";
      clearBtn.title = "Remove line bookmark";
      clearBtn.setAttribute("aria-label", "Remove line bookmark");
      clearBtn.textContent = "\u00d7";
      clearBtn.addEventListener("click", (event) => {
        event.stopPropagation();
        clearBookmark();
      });
      badge.append(badgeLabel, clearBtn);
      bookmarkHighlightEl.appendChild(badge);

      overlayLayer.append(highlightsLayerEl, bookmarkHoverEl, bookmarkHighlightEl);
    }
    root.appendChild(overlayLayer);
  }

  function locateWord(wordIndex) {
    if (
      !Number.isFinite(wordIndex) ||
      wordIndex < 0 ||
      wordIndex >= totalWords ||
      !textNodeIndex.length
    ) {
      return null;
    }

    let low = 0;
    let high = textNodeIndex.length - 1;
    let entry = null;
    while (low <= high) {
      const mid = (low + high) >> 1;
      const candidate = textNodeIndex[mid];
      if (wordIndex < candidate.startWord) {
        high = mid - 1;
      } else if (wordIndex >= candidate.startWord + candidate.wordCount) {
        low = mid + 1;
      } else {
        entry = candidate;
        break;
      }
    }
    if (!entry || !entry.node || !entry.node.nodeValue) return null;

    const targetInNode = wordIndex - entry.startWord;
    const pattern = /\S+/g;
    let current = 0;
    let match;
    while ((match = pattern.exec(entry.node.nodeValue)) !== null) {
      if (current === targetInNode) {
        return {
          wordIndex,
          node: entry.node,
          startOffset: match.index,
          endOffset: match.index + match[0].length,
          word: match[0],
        };
      }
      current += 1;
    }
    return null;
  }

  function wordBoundingRect(loc) {
    if (!loc) return null;
    sharedRange.setStart(loc.node, loc.startOffset);
    sharedRange.setEnd(loc.node, loc.endOffset);
    return sharedRange.getBoundingClientRect();
  }

  function containingBlock(node) {
    const el = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    if (!el) return article;
    return (
      el.closest(
        "p, pre, li, blockquote, h1, h2, h3, h4, h5, h6, tr, td, th, dd, dt, div, section, article"
      ) || article
    );
  }

  function hasHardNewlineBetween(locA, locB) {
    if (locA.node !== locB.node) return false;
    const text = locA.node.nodeValue || "";
    const start = Math.min(locA.endOffset, locB.startOffset);
    const end = Math.max(locA.endOffset, locB.startOffset);
    return text.slice(start, end).includes("\n");
  }

  function findVisualLineForWord(wordIndex) {
    const centerLoc = locateWord(wordIndex);
    if (!centerLoc) return null;
    const centerRect = wordBoundingRect(centerLoc);
    if (!centerRect || centerRect.height === 0) return null;

    const block = containingBlock(centerLoc.node);
    const tolerance = Math.max(6, centerRect.height * 0.45);
    let firstLoc = centerLoc;
    let lastLoc = centerLoc;

    for (let step = 1; step <= 45; step += 1) {
      const prevLoc = locateWord(wordIndex - step);
      if (!prevLoc || containingBlock(prevLoc.node) !== block) break;
      if (hasHardNewlineBetween(prevLoc, firstLoc)) break;
      const rect = wordBoundingRect(prevLoc);
      if (!rect || Math.abs(rect.top - centerRect.top) > tolerance) break;
      firstLoc = prevLoc;
    }

    for (let step = 1; step <= 45; step += 1) {
      const nextLoc = locateWord(wordIndex + step);
      if (!nextLoc || containingBlock(nextLoc.node) !== block) break;
      if (hasHardNewlineBetween(lastLoc, nextLoc)) break;
      const rect = wordBoundingRect(nextLoc);
      if (!rect || Math.abs(rect.top - centerRect.top) > tolerance) break;
      lastLoc = nextLoc;
    }

    sharedRange.setStart(firstLoc.node, firstLoc.startOffset);
    sharedRange.setEnd(lastLoc.node, lastLoc.endOffset);
    const lineRect = sharedRange.getBoundingClientRect();
    const rawText = sharedRange.toString().replace(/\s+/g, " ").trim();

    return {
      startWord: firstLoc.wordIndex,
      endWord: lastLoc.wordIndex,
      rect: lineRect,
      text: rawText.slice(0, 140),
    };
  }

  function findWordIndexInNode(textNode, charOffset) {
    let low = 0;
    let high = textNodeIndex.length - 1;
    while (low <= high) {
      const mid = (low + high) >> 1;
      const entry = textNodeIndex[mid];
      if (entry.node === textNode) {
        const pattern = /\S+/g;
        let idx = 0;
        let bestIdx = 0;
        let bestDist = Infinity;
        let match;
        while ((match = pattern.exec(textNode.nodeValue)) !== null) {
          const start = match.index;
          const end = start + match[0].length;
          const dist =
            charOffset < start
              ? start - charOffset
              : charOffset > end
                ? charOffset - end
                : 0;
          if (dist < bestDist) {
            bestDist = dist;
            bestIdx = idx;
          }
          idx += 1;
        }
        return entry.startWord + bestIdx;
      }
      const pos = entry.node.compareDocumentPosition(textNode);
      if (pos & Node.DOCUMENT_POSITION_FOLLOWING) {
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    return null;
  }

  function findWordAtPoint(clientX, clientY) {
    if (!textNodeIndex.length) return null;

    let caretNode = null;
    let caretOffset = 0;
    if (document.caretPositionFromPoint) {
      const pos = document.caretPositionFromPoint(clientX, clientY);
      if (pos && pos.offsetNode) {
        caretNode = pos.offsetNode;
        caretOffset = pos.offset || 0;
      }
    } else if (document.caretRangeFromPoint) {
      const range = document.caretRangeFromPoint(clientX, clientY);
      if (range && range.startContainer) {
        caretNode = range.startContainer;
        caretOffset = range.startOffset || 0;
      }
    }

    if (caretNode && caretNode.nodeType === Node.TEXT_NODE && article.contains(caretNode)) {
      const directWord = findWordIndexInNode(caretNode, caretOffset);
      if (directWord !== null) {
        const line = findVisualLineForWord(directWord);
        if (
          line &&
          clientY >= line.rect.top - 14 &&
          clientY <= line.rect.bottom + 14
        ) {
          return line;
        }
      }
    }

    let low = 0;
    let high = textNodeIndex.length - 1;
    let PivotIndex = 0;
    while (low <= high) {
      const mid = (low + high) >> 1;
      const entry = textNodeIndex[mid];
      const parentRect = entry.node.parentElement
        ? entry.node.parentElement.getBoundingClientRect()
        : null;
      if (!parentRect) break;
      PivotIndex = mid;
      if (clientY < parentRect.top) {
        high = mid - 1;
      } else if (clientY > parentRect.bottom) {
        low = mid + 1;
      } else {
        break;
      }
    }

    const startEntry = Math.max(0, PivotIndex - 12);
    const endEntry = Math.min(textNodeIndex.length - 1, PivotIndex + 12);
    let bestWord = null;
    let bestVerticalDist = Infinity;

    for (let i = startEntry; i <= endEntry; i += 1) {
      const entry = textNodeIndex[i];
      const parentEl = entry.node.parentElement;
      if (!parentEl) continue;
      const parentRect = parentEl.getBoundingClientRect();
      if (parentRect.bottom < clientY - 40 || parentRect.top > clientY + 40) {
        continue;
      }
      const pattern = /\S+/g;
      let localIdx = 0;
      let match;
      while ((match = pattern.exec(entry.node.nodeValue)) !== null) {
        sharedRange.setStart(entry.node, match.index);
        sharedRange.setEnd(entry.node, match.index + match[0].length);
        const rect = sharedRange.getBoundingClientRect();
        if (rect.height > 0) {
          const vDist =
            clientY < rect.top
              ? rect.top - clientY
              : clientY > rect.bottom
                ? clientY - rect.bottom
                : 0;
          if (vDist < bestVerticalDist) {
            bestVerticalDist = vDist;
            bestWord = entry.startWord + localIdx;
            if (vDist === 0) break;
          }
        }
        localIdx += 1;
      }
      if (bestVerticalDist === 0) break;
    }

    if (bestWord !== null && bestVerticalDist <= 28) {
      return findVisualLineForWord(bestWord);
    }
    return null;
  }

  function positionOverlayBox(element, lineRect) {
    if (!element || !lineRect) return;
    const articleRect = article.getBoundingClientRect();
    const top = lineRect.top - articleRect.top - 2;
    const left = Math.max(0, lineRect.left - articleRect.left - 6);
    const width = Math.min(
      articleRect.width - left,
      Math.max(lineRect.width + 12, 80)
    );
    const height = Math.max(lineRect.height + 4, 22);

    element.style.top = `${Math.round(top)}px`;
    element.style.left = `${Math.round(left)}px`;
    element.style.width = `${Math.round(width)}px`;
    element.style.height = `${Math.round(height)}px`;
    element.hidden = false;
  }

  function renderBookmarkOverlay() {
    if (!loaded || !bookmarkHighlightEl) return;
    const hasBookmark = bookmarkWord !== null && bookmarkWord >= 0;
    if (bookmarkBtn) {
      bookmarkBtn.classList.toggle("has-bookmark", hasBookmark);
    }
    if (bookmarkJumpBtn) {
      bookmarkJumpBtn.hidden = !hasBookmark;
      if (hasBookmark && bookmarkText) {
        bookmarkJumpBtn.title = `Jump to bookmarked line: “${bookmarkText}”`;
      }
    }
    if (!hasBookmark) {
      bookmarkHighlightEl.hidden = true;
      return;
    }
    const line = findVisualLineForWord(bookmarkWord);
    if (!line) {
      bookmarkHighlightEl.hidden = true;
      return;
    }
    if (!bookmarkText && line.text) {
      bookmarkText = line.text;
    }
    positionOverlayBox(bookmarkHighlightEl, line.rect);
  }

  function setBookmarkPickingMode(active) {
    pickingBookmark = Boolean(active);
    document.body.classList.toggle("bookmark-picking", pickingBookmark);
    if (bookmarkBtn) {
      bookmarkBtn.classList.toggle("active", pickingBookmark);
      bookmarkBtn.setAttribute("aria-pressed", String(pickingBookmark));
    }
    if (bookmarkBanner) {
      bookmarkBanner.hidden = !pickingBookmark;
    }
    if (!pickingBookmark && bookmarkHoverEl) {
      bookmarkHoverEl.hidden = true;
    }
  }

  function setLineBookmark(line) {
    if (!line) return;
    bookmarkWord = line.startWord;
    bookmarkText = line.text || null;
    setBookmarkPickingMode(false);
    renderBookmarkOverlay();
    saveProgress();
    Shelf.toast(
      bookmarkText
        ? `Line bookmarked: “${bookmarkText.slice(0, 48)}${bookmarkText.length > 48 ? "…" : ""}”`
        : "Line bookmarked"
    );
  }

  function clearBookmark() {
    bookmarkWord = null;
    bookmarkText = null;
    renderBookmarkOverlay();
    saveProgress();
    Shelf.toast("Line bookmark removed");
  }

  function scrollToBookmark(smooth = true) {
    if (bookmarkWord === null) return false;
    const line = findVisualLineForWord(bookmarkWord);
    if (!line) return false;
    renderBookmarkOverlay();
    const targetTop = Math.max(
      0,
      Math.round(window.scrollY + line.rect.top - headerHeight - 90)
    );
    window.scrollTo({
      top: targetTop,
      behavior: smooth ? "smooth" : "auto",
    });
    if (bookmarkHighlightEl) {
      bookmarkHighlightEl.classList.remove("pulse");
      void bookmarkHighlightEl.offsetWidth;
      bookmarkHighlightEl.classList.add("pulse");
    }
    return true;
  }

  function measureDocument() {
    const height = document.documentElement.scrollHeight;
    lastMeasuredHeight = height;
    const viewport = Math.max(1, window.innerHeight);
    metricsMax = Math.max(0, height - viewport);

    const bar = document.querySelector(".reader-bar");
    headerHeight = bar ? bar.offsetHeight : 0;

    const scrollTop = window.scrollY;
    markerTops = pageMarkers.map(
      (marker) => marker.getBoundingClientRect().top + scrollTop
    );
    renderBookmarkOverlay();
    renderHighlightsOverlay();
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
    if (!nextStatus || nextStatus === "want") nextStatus = "reading";
    const finished = nextStatus === "finished";
    return {
      id: data.id,
      progress_revision: overrides.progress_revision ?? progressRevision,
      title: overrides.title || data.title,
      author: overrides.author || data.author,
      cover: overrides.cover || data.cover,
      percent: finished ? 100 : value,
      status: nextStatus,
      page: overrides.page ?? (finished ? pageTotal : currentPage),
      page_total: overrides.page_total ?? pageTotal,
      bookmark_word:
        overrides.bookmark_word !== undefined
          ? overrides.bookmark_word
          : bookmarkWord,
      bookmark_text:
        overrides.bookmark_text !== undefined
          ? overrides.bookmark_text
          : bookmarkText,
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
      const localRevision = Number(local.progress_revision) || 0;
      if (localRevision < progressRevision) return;
      if (offlineMode || localRevision > progressRevision) {
        progressRevision = localRevision;
        const localPercent = Number(local.percent);
        if (Number.isFinite(localPercent)) percent = localPercent;
        if (Number(local.page) > 0) savedPage = Number(local.page);
        if (local.status) status = local.status;
        if (local.bookmark_word !== undefined) {
          bookmarkWord = local.bookmark_word;
          bookmarkText = local.bookmark_text || null;
        }
        setStatusUI();
        return;
      }
      if (!local.pending) return;
      const localPercent = Number(local.percent);
      const statusRank = { finished: 2, reading: 1, want: 0 };
      const localRank = statusRank[local.status] ?? 0;
      const serverRank = statusRank[status] ?? 0;
      if (Number.isFinite(localPercent) && localPercent > percent) {
        percent = localPercent;
      }
      if (localRank > serverRank) {
        if (local.status) status = local.status;
      }
      if (
        Number(local.page) > savedPage &&
        (!local.status || localRank >= serverRank)
      ) {
        savedPage = Number(local.page);
      }
      if (local.bookmark_word !== undefined) {
        bookmarkWord =
          local.bookmark_word !== null &&
          Number.isFinite(Number(local.bookmark_word))
            ? Number(local.bookmark_word)
            : bookmarkWord;
        bookmarkText = local.bookmark_text || bookmarkText;
      }
      setStatusUI();
    } catch (_error) {
      // local progress is best effort
    }
  }

  async function saveProgress() {
    if (!loaded) return;
    renderProgress();
    const entry = buildLocalProgress();
    const local = await saveLocalProgress(entry);
    if (offlineMode || !navigator.onLine) return Boolean(local);

    try {
      const response = await Shelf.api(`/api/library/${data.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(entry),
      });
      if (response && response.book &&
          serverRevision(response.book) >= progressRevision) {
        if (serverRevision(response.book) > progressRevision) {
          adoptServerProgress(response.book);
        } else {
          progressRevision = serverRevision(response.book);
          status = response.book.status;
          setStatusUI();
        }
        if (window.ShelfOffline && local) {
          try {
            await ShelfOffline.markProgressSynced(local, response.book);
          } catch (_error) {
            // keep the pending entry for a later retry
          }
        }
      }
      return true;
    } catch (error) {
      console.warn("Could not save progress", error);
      return Boolean(local);
    }
  }

  function scheduleSave() {
    if (!loaded) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveProgress, 1200);
  }

  function saveOnExit() {
    if (!loaded) return;
    renderProgress();
    const entry = buildLocalProgress();
    if (window.ShelfOffline && data.id) {
      ShelfOffline.saveProgress(entry).catch(() => {});
    }
    if (offlineMode || !navigator.onLine) return;
    try {
      fetch(`/api/library/${data.id}`, {
        method: "PUT",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(entry),
      });
    } catch (_error) {
      // best effort
    }
  }

  function serverRevision(book) {
    return Number(book && book.progress_revision) || 0;
  }

  // A newer revision means another tab/device deliberately corrected the
  // progress. Adopt that position here, otherwise this tab would keep saving
  // its stale (further) position into the new revision and undo the correction.
  function adoptServerProgress(book, options = {}) {
    if (!book) return;
    progressRevision = serverRevision(book);
    if (book.status) status = book.status;
    const serverPercent = Number(book.percent);
    if (Number.isFinite(serverPercent)) percent = serverPercent;
    const serverPage = Number(book.page);
    if (Number.isFinite(serverPage) && serverPage > 0) savedPage = serverPage;
    const serverTotal = Number(book.page_total);
    if (Number.isFinite(serverTotal) && serverTotal > 0) pageTotal = serverTotal;
    if (book.bookmark_word === null || book.bookmark_word === undefined) {
      bookmarkWord = null;
      bookmarkText = null;
    } else {
      bookmarkWord = Number(book.bookmark_word);
      bookmarkText = book.bookmark_text || null;
    }
    userScrolled = false;
    setStatusUI();
    renderBookmarkOverlay();
    clearTimeout(saveTimer);
    window.requestAnimationFrame(() => {
      measureDocument();
      if (bookmarkWord !== null && scrollToBookmark(false)) {
        renderProgress();
        return;
      }
      if (metricsMax <= 0) return;
      if (savedPage > 1 && markerTops.length) {
        const index = Math.min(savedPage, pageTotal) - 2;
        if (index >= 0 && index < markerTops.length) {
          window.scrollTo(
            0,
            Math.max(
              0,
              Math.min(metricsMax, Math.round(markerTops[index] - headerHeight - 6))
            )
          );
          renderProgress();
          return;
        }
      }
      window.scrollTo(0, Math.round(metricsMax * (percent / 100)));
      renderProgress();
    });
    if (!options.silent) {
      Shelf.toast("Reading position updated from another device");
    }
  }

  function restoreScroll() {
    const dbg = {
      savedPage,
      pageTotal,
      percent,
      metricsMax,
      headerHeight,
      markers: markerTops.length,
      scrollY: window.scrollY,
      markerTop: null,
      target: null,
      branch: "",
      error: "",
    };
    window.__shelfScrollDebug = dbg;
    try {
      if (bookmarkWord !== null && scrollToBookmark(false)) {
        dbg.branch = "bookmark";
        return;
      }
      if (metricsMax <= 0) {
        dbg.branch = "early-metrics";
        return;
      }
      if (savedPage > 1 && markerTops.length) {
        const targetPage = Math.min(savedPage, pageTotal);
        const index = targetPage - 2;
        if (index >= 0 && index < markerTops.length) {
          dbg.markerTop = markerTops[index];
          const target = Math.max(
            0,
            Math.min(metricsMax, Math.round(markerTops[index] - headerHeight - 6))
          );
          dbg.target = target;
          dbg.branch = "page";
          window.scrollTo(0, target);
          dbg.scrollAfter = window.scrollY;
          if (target > 0) return;
        }
      }
      const fallback = Math.round(metricsMax * (percent / 100));
      dbg.target = fallback;
      dbg.branch = "percent";
      window.scrollTo(0, fallback);
      dbg.scrollAfter = window.scrollY;
    } catch (error) {
      dbg.error = String(error);
    }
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
      if (!loaded) return;
      measureDocument();
      if (!userScrolled && Date.now() < settleUntil) {
        restoreScroll();
      }
    });
    observer.observe(article);
  }

  function queueInitialLayout() {
    settleUntil = Date.now() + 8000;
    window.requestAnimationFrame(() => {
      measureDocument();
      restoreScroll();

      const settle = () => {
        if (userScrolled || Date.now() > settleUntil) return;
        if (document.documentElement.scrollHeight !== lastMeasuredHeight) {
          measureDocument();
        }
        restoreScroll();
        window.setTimeout(settle, 120);
      };
      window.setTimeout(settle, 120);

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
        page_total: pageTotal,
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

  function setRpmValue(nextValue) {
    const parsed = parseInt(nextValue, 10);
    if (!Number.isFinite(parsed) || parsed < 1) return;
    rpm = Math.min(2000, Math.max(1, parsed));
    window.localStorage.setItem(RPM_KEY, String(rpm));
    if (autoReadRpmInput && document.activeElement !== autoReadRpmInput) {
      autoReadRpmInput.value = String(rpm);
    }
    if (rsvpRpmInput && document.activeElement !== rsvpRpmInput) {
      rsvpRpmInput.value = String(rpm);
    }
  }

  function localHighlightsKey() {
    return `shelf.highlights.${data.id}`;
  }

  function saveLocalHighlightsCache() {
    if (!data.id) return;
    try {
      window.localStorage.setItem(
        localHighlightsKey(),
        JSON.stringify(highlights)
      );
    } catch (_error) {
      // ignore storage quota errors
    }
  }

  async function loadHighlights() {
    if (!data.id) return;
    try {
      const cached = window.localStorage.getItem(localHighlightsKey());
      if (cached) {
        const parsed = JSON.parse(cached);
        if (Array.isArray(parsed)) highlights = parsed;
      }
    } catch (_error) {
      highlights = [];
    }

    if (!offlineMode && navigator.onLine) {
      try {
        const resp = await Shelf.api(`/api/book/${data.id}/highlights`);
        if (resp && Array.isArray(resp.highlights)) {
          highlights = resp.highlights;
          saveLocalHighlightsCache();
        }
      } catch (_error) {
        // use cached highlights when offline
      }
    }
    renderHighlightsOverlay();
    renderHighlightsList();
  }

  function renderHighlightsOverlay() {
    if (!loaded || !highlightsLayerEl) return;
    highlightsLayerEl.replaceChildren();
    if (highlightsCountBadge) {
      highlightsCountBadge.textContent = String(highlights.length);
      highlightsCountBadge.hidden = highlights.length === 0;
    }
    if (!highlights.length) return;

    const articleRect = article.getBoundingClientRect();
    const fragment = document.createDocumentFragment();
    const notePills = [];

    for (const item of highlights) {
      const startLoc = locateWord(item.start_word);
      const endLoc = locateWord(item.end_word);
      if (!startLoc || !endLoc) continue;

      sharedRange.setStart(startLoc.node, startLoc.startOffset);
      sharedRange.setEnd(endLoc.node, endLoc.endOffset);
      const rects = sharedRange.getClientRects();
      let firstBoxTop = null;
      let firstBoxRight = null;

      for (const rect of rects) {
        if (rect.width < 1 || rect.height < 1) continue;
        const box = document.createElement("div");
        const color = item.color || "amber";
        box.className = `hl-box hl-${color}`;
        const top = rect.top - articleRect.top;
        const left = rect.left - articleRect.left;
        box.style.top = `${Math.round(top)}px`;
        box.style.left = `${Math.round(left)}px`;
        box.style.width = `${Math.round(rect.width)}px`;
        box.style.height = `${Math.round(rect.height)}px`;
        if (firstBoxTop === null) {
          firstBoxTop = top;
          firstBoxRight = rect.right;
        }
        fragment.appendChild(box);
      }

      if (item.note && firstBoxTop !== null) {
        const tag = document.createElement("button");
        tag.type = "button";
        tag.className = `hl-note-pill hl-pill-${item.color || "amber"}`;
        tag.style.top = `${Math.max(0, Math.round(firstBoxTop - 2))}px`;
        tag.textContent = "Note";
        tag.title = item.note;
        tag.addEventListener("click", (event) => {
          event.stopPropagation();
          openDrawer("highlights");
        });
        notePills.push({ tag, firstBoxRight });
        fragment.appendChild(tag);
      }
    }

    highlightsLayerEl.appendChild(fragment);
    const viewportWidth = document.documentElement.clientWidth;
    for (const { tag, firstBoxRight } of notePills) {
      if (articleRect.right + 54 <= viewportWidth - 4) continue;
      const pillWidth = tag.getBoundingClientRect().width;
      const desiredLeft = Math.max(articleRect.left, firstBoxRight + 4);
      const left = Math.min(desiredLeft, viewportWidth - 4 - pillWidth);
      tag.style.right = "auto";
      tag.style.left = `${Math.round(left - articleRect.left)}px`;
    }
  }

  function scrollToWordIndex(wordIndex, smooth = true) {
    const line = findVisualLineForWord(wordIndex);
    if (!line) return false;
    const targetTop = Math.max(
      0,
      Math.round(window.scrollY + line.rect.top - headerHeight - 90)
    );
    window.scrollTo({
      top: targetTop,
      behavior: smooth ? "smooth" : "auto",
    });
    if (bookmarkHoverEl) {
      positionOverlayBox(bookmarkHoverEl, line.rect);
      setTimeout(() => {
        if (!pickingBookmark && bookmarkHoverEl) bookmarkHoverEl.hidden = true;
      }, 1100);
    }
    return true;
  }

  function renderHighlightsList() {
    if (!highlightsListEl) return;
    highlightsListEl.replaceChildren();
    if (exportHighlightsBtn) {
      exportHighlightsBtn.hidden = highlights.length === 0;
    }
    if (highlightsSummary) {
      highlightsSummary.textContent = highlights.length
        ? `${highlights.length} highlight${highlights.length === 1 ? "" : "s"} in this book`
        : "Select any text in the book to highlight or add a note.";
    }
    if (!highlights.length) return;

    const fragment = document.createDocumentFragment();
    for (const item of highlights) {
      const card = document.createElement("div");
      card.className = `drawer-card hl-border-${item.color || "amber"}`;

      const head = document.createElement("div");
      head.className = "drawer-card-head";
      const pageNum =
        item.page || Math.floor(item.start_word / WORDS_PER_PAGE) + 1;
      const pageSpan = document.createElement("span");
      pageSpan.className = "drawer-page-badge";
      pageSpan.textContent = `Page ${pageNum}`;

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "drawer-link-btn";
      jumpBtn.textContent = "Jump to passage";
      jumpBtn.addEventListener("click", () => {
        scrollToWordIndex(item.start_word, true);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "drawer-delete-btn";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => deleteHighlight(item.id));

      head.append(pageSpan, jumpBtn, delBtn);

      const quoteEl = document.createElement("blockquote");
      quoteEl.className = "drawer-quote";
      quoteEl.textContent = `“${item.quote}”`;
      quoteEl.addEventListener("click", () => {
        scrollToWordIndex(item.start_word, true);
      });

      const noteInput = document.createElement("textarea");
      noteInput.className = "drawer-note-input";
      noteInput.rows = 2;
      noteInput.placeholder = "Add a margin note…";
      noteInput.value = item.note || "";
      noteInput.addEventListener("change", () => {
        updateHighlight(item.id, { note: noteInput.value.trim() });
      });

      card.append(head, quoteEl, noteInput);
      fragment.appendChild(card);
    }
    highlightsListEl.appendChild(fragment);
  }

  async function createHighlight(color, noteText = "") {
    if (!activeSelection) return;
    const { startWord, endWord, quote } = activeSelection;
    const page = Math.floor(startWord / WORDS_PER_PAGE) + 1;
    const optimistic = {
      id: Date.now(),
      book_id: data.id,
      start_word: startWord,
      end_word: endWord,
      color: color || "amber",
      quote,
      note: noteText,
      page,
      created_at: new Date().toISOString(),
    };

    hideSelectionPopover();
    const sel = window.getSelection();
    if (sel) sel.removeAllRanges();

    if (!offlineMode && navigator.onLine) {
      try {
        const resp = await Shelf.api(`/api/book/${data.id}/highlights`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            start_word: startWord,
            end_word: endWord,
            color: color || "amber",
            quote,
            note: noteText,
            page,
          }),
        });
        if (resp && resp.highlight) {
          highlights.push(resp.highlight);
          highlights.sort((a, b) => a.start_word - b.start_word);
          saveLocalHighlightsCache();
          renderHighlightsOverlay();
          renderHighlightsList();
          Shelf.toast(noteText ? "Highlight and note saved" : "Passage highlighted");
          return;
        }
      } catch (_error) {
        // fallback to local cache
      }
    }

    highlights.push(optimistic);
    highlights.sort((a, b) => a.start_word - b.start_word);
    saveLocalHighlightsCache();
    renderHighlightsOverlay();
    renderHighlightsList();
    Shelf.toast(noteText ? "Highlight and note saved" : "Passage highlighted");
  }

  async function updateHighlight(highlightId, changes) {
    const idx = highlights.findIndex((h) => h.id === highlightId);
    if (idx < 0) return;
    highlights[idx] = { ...highlights[idx], ...changes };
    saveLocalHighlightsCache();
    renderHighlightsOverlay();

    if (!offlineMode && navigator.onLine) {
      try {
        const resp = await Shelf.api(
          `/api/book/${data.id}/highlights/${highlightId}`,
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(changes),
          }
        );
        if (resp && resp.highlight) {
          highlights[idx] = resp.highlight;
          saveLocalHighlightsCache();
        }
      } catch (_error) {
        // keep local update
      }
    }
    Shelf.toast("Note saved");
  }

  async function deleteHighlight(highlightId) {
    highlights = highlights.filter((h) => h.id !== highlightId);
    saveLocalHighlightsCache();
    renderHighlightsOverlay();
    renderHighlightsList();

    if (!offlineMode && navigator.onLine) {
      try {
        await Shelf.api(`/api/book/${data.id}/highlights/${highlightId}`, {
          method: "DELETE",
        });
      } catch (_error) {
        // best effort
      }
    }
    Shelf.toast("Highlight removed");
  }

  function exportHighlightsMarkdown() {
    if (!highlights.length) return;
    const lines = [
      `# ${data.title} — Highlights & Notes`,
      `Author: ${data.author || "Unknown"}`,
      "",
    ];
    for (const h of highlights) {
      const page = h.page || Math.floor(h.start_word / WORDS_PER_PAGE) + 1;
      lines.push(`### Page ${page}`);
      lines.push(`> ${h.quote}`);
      if (h.note) {
        lines.push("");
        lines.push(`**Note:** ${h.note}`);
      }
      lines.push("");
    }
    const blob = new Blob([lines.join("\n")], {
      type: "text/markdown;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${(data.title || "book").toLowerCase().replace(/[^a-z0-9]+/g, "-")}-notes.md`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  function resolveSelectionWord(container, offset, isEnd) {
    if (!container) return null;
    if (container.nodeType === Node.TEXT_NODE) {
      return findWordIndexInNode(
        container,
        isEnd ? Math.max(0, offset - 1) : offset
      );
    }
    const walker = document.createTreeWalker(article, NodeFilter.SHOW_TEXT);
    let candidate = null;
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (!node.nodeValue || !node.nodeValue.trim()) continue;
      if (container.contains(node)) {
        candidate = node;
        if (!isEnd) break;
      }
    }
    if (candidate) {
      return findWordIndexInNode(
        candidate,
        isEnd ? candidate.nodeValue.length : 0
      );
    }
    return null;
  }

  function hideSelectionPopover() {
    if (!selectionPopover) return;
    selectionPopover.hidden = true;
    if (selectionNoteBox) selectionNoteBox.hidden = true;
    if (selectionDictBox) {
      selectionDictBox.hidden = true;
      selectionDictBox.replaceChildren();
    }
    if (selectionNoteInput) selectionNoteInput.value = "";
  }

  function handleTextSelection() {
    if (!loaded || pickingBookmark || !selectionPopover) return;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) {
      hideSelectionPopover();
      return;
    }
    const range = sel.getRangeAt(0);
    if (
      !article.contains(range.startContainer) ||
      !article.contains(range.endContainer)
    ) {
      hideSelectionPopover();
      return;
    }
    const quote = range.toString().replace(/\s+/g, " ").trim();
    if (!quote) {
      hideSelectionPopover();
      return;
    }

    const startWord = resolveSelectionWord(
      range.startContainer,
      range.startOffset,
      false
    );
    const endWord = resolveSelectionWord(
      range.endContainer,
      range.endOffset,
      true
    );
    if (startWord === null || endWord === null) {
      hideSelectionPopover();
      return;
    }

    activeSelection = {
      startWord: Math.min(startWord, endWord),
      endWord: Math.max(startWord, endWord),
      quote: quote.slice(0, 1400),
    };

    const rect = range.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      hideSelectionPopover();
      return;
    }

    if (selectionNoteBox) selectionNoteBox.hidden = true;
    if (selectionDictBox) {
      selectionDictBox.hidden = true;
      selectionDictBox.replaceChildren();
    }
    selectionPopover.hidden = false;

    const popWidth = selectionPopover.offsetWidth || 260;
    const left = Math.min(
      window.innerWidth - popWidth - 12,
      Math.max(12, rect.left + rect.width / 2 - popWidth / 2)
    );
    const top =
      rect.top > 120
        ? window.scrollY + rect.top - selectionPopover.offsetHeight - 10
        : window.scrollY + rect.bottom + 10;

    selectionPopover.style.left = `${Math.round(left)}px`;
    selectionPopover.style.top = `${Math.round(top)}px`;
  }

  async function lookupSelectedWord() {
    if (!activeSelection || !selectionDictBox) return;
    const firstToken = activeSelection.quote
      .split(/\s+/)[0]
      .replace(/^[^a-zA-Z]+|[^a-zA-Z]+$/g, "");
    selectionDictBox.hidden = false;
    selectionDictBox.textContent = firstToken
      ? `Looking up “${firstToken}”…`
      : "Select a word to define.";
    if (!firstToken) return;

    try {
      const result = await Shelf.api(
        `/api/define?word=${encodeURIComponent(firstToken)}`
      );
      selectionDictBox.replaceChildren();
      const head = document.createElement("div");
      head.className = "dict-head";
      const wordEl = document.createElement("strong");
      wordEl.textContent = result.word || firstToken;
      head.appendChild(wordEl);
      if (result.phonetic) {
        const phon = document.createElement("span");
        phon.className = "dict-phonetic";
        phon.textContent = result.phonetic;
        head.appendChild(phon);
      }
      selectionDictBox.appendChild(head);

      for (const meaning of result.meanings || []) {
        const group = document.createElement("div");
        group.className = "dict-meaning";
        if (meaning.partOfSpeech) {
          const pos = document.createElement("span");
          pos.className = "dict-pos";
          pos.textContent = meaning.partOfSpeech;
          group.appendChild(pos);
        }
        for (const def of meaning.definitions || []) {
          const p = document.createElement("p");
          p.className = "dict-def";
          p.textContent = def.definition;
          group.appendChild(p);
        }
        selectionDictBox.appendChild(group);
      }
    } catch (error) {
      selectionDictBox.textContent =
        error.message || "Could not find a definition for this word.";
    }
  }

  function openDrawer(tabName) {
    if (!readerDrawer) return;
    readerDrawer.hidden = false;
    const isSearch = tabName === "search";
    if (drawerTabSearch) drawerTabSearch.classList.toggle("active", isSearch);
    if (drawerTabHighlights) {
      drawerTabHighlights.classList.toggle("active", !isSearch);
    }
    if (drawerPanelSearch) drawerPanelSearch.hidden = !isSearch;
    if (drawerPanelHighlights) drawerPanelHighlights.hidden = isSearch;
    if (isSearch && bookSearchInput) {
      setTimeout(() => bookSearchInput.focus(), 40);
    } else {
      renderHighlightsList();
    }
  }

  function closeDrawer() {
    if (readerDrawer) readerDrawer.hidden = true;
  }

  function runInBookSearch(query) {
    if (!bookSearchResults || !bookSearchSummary) return;
    bookSearchResults.replaceChildren();
    const cleaned = (query || "").trim();
    if (cleaned.length < 2) {
      bookSearchSummary.textContent = "Enter at least 2 characters to search.";
      return;
    }

    const needle = cleaned.toLowerCase();
    const matches = [];
    const maxMatches = 100;

    for (let i = 0; i < textNodeIndex.length; i += 1) {
      const entry = textNodeIndex[i];
      const text = entry.node.nodeValue || "";
      const lower = text.toLowerCase();
      let searchFrom = 0;

      while (searchFrom < lower.length) {
        const hitIndex = lower.indexOf(needle, searchFrom);
        if (hitIndex < 0) break;

        const wordIdx = findWordIndexInNode(entry.node, hitIndex);
        if (wordIdx !== null) {
          const snippetStart = Math.max(0, hitIndex - 45);
          const snippetEnd = Math.min(
            text.length,
            hitIndex + cleaned.length + 55
          );
          const prefix =
            (snippetStart > 0 ? "…" : "") +
            text.slice(snippetStart, hitIndex).replace(/\s+/g, " ");
          const matchText = text
            .slice(hitIndex, hitIndex + cleaned.length)
            .replace(/\s+/g, " ");
          const suffix =
            text
              .slice(hitIndex + cleaned.length, snippetEnd)
              .replace(/\s+/g, " ") + (snippetEnd < text.length ? "…" : "");

          matches.push({
            wordIndex: wordIdx,
            page: Math.floor(wordIdx / WORDS_PER_PAGE) + 1,
            prefix,
            matchText,
            suffix,
          });
          if (matches.length >= maxMatches) break;
        }
        searchFrom = hitIndex + cleaned.length;
      }
      if (matches.length >= maxMatches) break;
    }

    if (!matches.length) {
      bookSearchSummary.textContent = `No matches found for “${cleaned}”.`;
      return;
    }

    bookSearchSummary.textContent =
      matches.length >= maxMatches
        ? `Showing first ${maxMatches} matches for “${cleaned}”`
        : `${matches.length} match${matches.length === 1 ? "" : "es"} for “${cleaned}”`;

    const fragment = document.createDocumentFragment();
    for (const m of matches) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "drawer-search-hit";

      const pageBadge = document.createElement("span");
      pageBadge.className = "drawer-page-badge";
      pageBadge.textContent = `Page ${m.page}`;

      const snippet = document.createElement("p");
      snippet.className = "drawer-hit-snippet";
      const mark = document.createElement("mark");
      mark.textContent = m.matchText;
      snippet.append(
        document.createTextNode(m.prefix),
        mark,
        document.createTextNode(m.suffix)
      );

      item.append(pageBadge, snippet);
      item.addEventListener("click", () => {
        scrollToWordIndex(m.wordIndex, true);
      });
      fragment.appendChild(item);
    }
    bookSearchResults.appendChild(fragment);
  }

  function findFirstVisibleWordIndex() {
    const line = findWordAtPoint(
      window.innerWidth / 2,
      Math.max(headerHeight + 48, 90)
    );
    if (line) return line.startWord;
    if (bookmarkWord !== null) return bookmarkWord;
    return Math.min(
      Math.max(0, totalWords - 1),
      Math.max(0, (currentPage - 1) * WORDS_PER_PAGE)
    );
  }

  function renderRsvpWord() {
    if (!rsvpModal || totalWords <= 0) return;
    rsvpWordIndex = Math.min(totalWords - 1, Math.max(0, rsvpWordIndex));
    const loc = locateWord(rsvpWordIndex);
    const word = loc ? loc.word : "";
    const len = word.length;
    const pivotIdx =
      len <= 1 ? 0 : len <= 5 ? 1 : len <= 9 ? 2 : len <= 13 ? 3 : 4;

    if (rsvpLeft) rsvpLeft.textContent = word.slice(0, pivotIdx);
    if (rsvpPivot) rsvpPivot.textContent = word.charAt(pivotIdx) || "";
    if (rsvpRight) rsvpRight.textContent = word.slice(pivotIdx + 1);

    const page = Math.floor(rsvpWordIndex / WORDS_PER_PAGE) + 1;
    const pct = Math.round((rsvpWordIndex / Math.max(1, totalWords - 1)) * 100);
    if (rsvpProgressMeta) {
      rsvpProgressMeta.textContent = `Page ${page} / ${pageTotal} · ${pct}%`;
    }

    if (rsvpContext) {
      const ctxWords = [];
      for (
        let w = Math.max(0, rsvpWordIndex - 6);
        w <= Math.min(totalWords - 1, rsvpWordIndex + 6);
        w += 1
      ) {
        const wLoc = locateWord(w);
        if (wLoc) {
          ctxWords.push(w === rsvpWordIndex ? `[${wLoc.word}]` : wLoc.word);
        }
      }
      rsvpContext.textContent = ctxWords.join(" ");
    }
  }

  function scheduleNextRsvpTick() {
    clearTimeout(rsvpTimer);
    if (!rsvpPlaying || !rsvpOpen) return;
    const loc = locateWord(rsvpWordIndex);
    const word = loc ? loc.word : "";
    let delayMs = Math.max(40, Math.round(60000 / Math.max(30, rpm)));

    if (/[.!?]["')\]]*$/.test(word)) {
      delayMs = Math.round(delayMs * 1.85);
    } else if (/[,;:—–]["')\]]*$/.test(word)) {
      delayMs = Math.round(delayMs * 1.35);
    } else if (word.length >= 10) {
      delayMs = Math.round(delayMs * 1.2);
    }

    rsvpTimer = setTimeout(() => {
      if (!rsvpPlaying || !rsvpOpen) return;
      if (rsvpWordIndex >= totalWords - 1) {
        pauseRsvp();
        return;
      }
      rsvpWordIndex += 1;
      renderRsvpWord();
      scheduleNextRsvpTick();
    }, delayMs);
  }

  function playRsvp() {
    if (!totalWords) return;
    stopAutoRead();
    rsvpPlaying = true;
    if (rsvpPlayBtn) rsvpPlayBtn.textContent = "Pause";
    scheduleNextRsvpTick();
  }

  function pauseRsvp() {
    rsvpPlaying = false;
    clearTimeout(rsvpTimer);
    if (rsvpPlayBtn) rsvpPlayBtn.textContent = "Play";
  }

  function openRsvp(startWordIndex) {
    if (!loaded || !rsvpModal || totalWords <= 0) return;
    stopAutoRead();
    hideSelectionPopover();
    rsvpOpen = true;
    rsvpWordIndex =
      typeof startWordIndex === "number"
        ? startWordIndex
        : findFirstVisibleWordIndex();
    if (rsvpRpmInput) rsvpRpmInput.value = String(rpm);
    rsvpModal.hidden = false;
    renderRsvpWord();
  }

  function closeRsvp(bookmarkCurrentLine = false) {
    if (!rsvpOpen) return;
    pauseRsvp();
    rsvpOpen = false;
    if (rsvpModal) rsvpModal.hidden = true;
    scrollToWordIndex(rsvpWordIndex, false);
    if (bookmarkCurrentLine) {
      const line = findVisualLineForWord(rsvpWordIndex);
      if (line) setLineBookmark(line);
    } else {
      scheduleSave();
    }
  }
  function computeAutoScrollPxPerSec() {
    const articleHeight = Math.max(1, article.offsetHeight);
    const rawPxPerWord = articleHeight / Math.max(1, totalWords);
    const fallbackPxPerWord = (fontPx * 1.75) / 11;
    const pxPerWord = Number.isFinite(rawPxPerWord) && totalWords > 50
      ? Math.min(fontPx * 0.6, Math.max(fontPx * 0.12, rawPxPerWord))
      : fallbackPxPerWord;
    return (rpm / 60) * pxPerWord;
  }

  function updateAutoReadUI() {
    if (!autoReadBtn) return;
    const playIcon = autoReadBtn.querySelector(".icon-play");
    const pauseIcon = autoReadBtn.querySelector(".icon-pause");
    autoReadBtn.classList.toggle("active", autoReading);
    autoReadBtn.setAttribute("aria-pressed", String(autoReading));
    autoReadBtn.title = autoReading ? "Pause auto reader" : "Start auto reader";
    autoReadBtn.setAttribute("aria-label", autoReadBtn.title);
    if (playIcon) playIcon.hidden = autoReading;
    if (pauseIcon) pauseIcon.hidden = !autoReading;
  }

  function stopAutoRead() {
    autoReading = false;
    if (autoReadFrame) {
      cancelAnimationFrame(autoReadFrame);
      autoReadFrame = 0;
    }
    autoReadLastTs = 0;
    autoScrollCarry = 0;
    updateAutoReadUI();
  }

  function autoReadStep(timestamp) {
    if (!autoReading) return;
    if (!loaded) {
      autoReadFrame = requestAnimationFrame(autoReadStep);
      return;
    }
    if (!autoReadLastTs) {
      autoReadLastTs = timestamp;
      autoSaveLastTs = timestamp;
    }
    const dtSeconds = Math.min(0.1, Math.max(0, (timestamp - autoReadLastTs) / 1000));
    autoReadLastTs = timestamp;

    if (metricsMax > 0 && window.scrollY >= metricsMax - 1) {
      stopAutoRead();
      saveProgress();
      return;
    }

    const pxPerSecond = computeAutoScrollPxPerSec();
    const deltaPx = pxPerSecond * dtSeconds + autoScrollCarry;
    const stepPx = Math.trunc(deltaPx);
    if (Math.abs(stepPx) >= 1) {
      autoScrollCarry = deltaPx - stepPx;
      isAutoScrollTick = true;
      window.scrollBy(0, stepPx);
    } else {
      autoScrollCarry = deltaPx;
    }

    if (timestamp - autoSaveLastTs > 4000) {
      autoSaveLastTs = timestamp;
      saveProgress();
    }

    autoReadFrame = requestAnimationFrame(autoReadStep);
  }

  function toggleAutoRead() {
    if (autoReading) {
      stopAutoRead();
      saveProgress();
    } else {
      if (metricsMax > 0 && window.scrollY >= metricsMax - 2) {
        window.scrollTo(0, 0);
      }
      autoReading = true;
      autoReadLastTs = 0;
      autoScrollCarry = 0;
      updateAutoReadUI();
      autoReadFrame = requestAnimationFrame(autoReadStep);
    }
  }

  applyFont();
  setStatusUI();
  updateAutoReadUI();

  fontDown.addEventListener("click", () => changeFont(-1));
  fontUp.addEventListener("click", () => changeFont(1));

  if (autoReadBtn) {
    autoReadBtn.addEventListener("click", toggleAutoRead);
  }

  if (autoReadRpmInput) {
    autoReadRpmInput.addEventListener("input", () => {
      setRpmValue(autoReadRpmInput.value);
    });
    autoReadRpmInput.addEventListener("change", () => {
      setRpmValue(autoReadRpmInput.value);
      autoReadRpmInput.value = String(rpm);
    });
  }

  if (rsvpRpmInput) {
    rsvpRpmInput.addEventListener("input", () => {
      setRpmValue(rsvpRpmInput.value);
    });
    rsvpRpmInput.addEventListener("change", () => {
      setRpmValue(rsvpRpmInput.value);
      rsvpRpmInput.value = String(rpm);
    });
  }

  if (rsvpBtn) {
    rsvpBtn.addEventListener("click", () => openRsvp());
  }
  if (rsvpCloseBtn) {
    rsvpCloseBtn.addEventListener("click", () => closeRsvp(false));
  }
  if (rsvpBookmarkCloseBtn) {
    rsvpBookmarkCloseBtn.addEventListener("click", () => closeRsvp(true));
  }
  if (rsvpPlayBtn) {
    rsvpPlayBtn.addEventListener("click", () => {
      if (rsvpPlaying) pauseRsvp();
      else playRsvp();
    });
  }
  if (rsvpPrevBtn) {
    rsvpPrevBtn.addEventListener("click", () => {
      rsvpWordIndex = Math.max(0, rsvpWordIndex - 15);
      renderRsvpWord();
    });
  }
  if (rsvpNextBtn) {
    rsvpNextBtn.addEventListener("click", () => {
      rsvpWordIndex = Math.min(totalWords - 1, rsvpWordIndex + 15);
      renderRsvpWord();
    });
  }

  if (searchBtn) {
    searchBtn.addEventListener("click", () => {
      if (
        readerDrawer &&
        !readerDrawer.hidden &&
        drawerPanelSearch &&
        !drawerPanelSearch.hidden
      ) {
        closeDrawer();
      } else {
        openDrawer("search");
      }
    });
  }

  if (highlightsBtn) {
    highlightsBtn.addEventListener("click", () => {
      if (
        readerDrawer &&
        !readerDrawer.hidden &&
        drawerPanelHighlights &&
        !drawerPanelHighlights.hidden
      ) {
        closeDrawer();
      } else {
        openDrawer("highlights");
      }
    });
  }

  if (drawerCloseBtn) {
    drawerCloseBtn.addEventListener("click", closeDrawer);
  }
  if (drawerTabSearch) {
    drawerTabSearch.addEventListener("click", () => openDrawer("search"));
  }
  if (drawerTabHighlights) {
    drawerTabHighlights.addEventListener("click", () =>
      openDrawer("highlights")
    );
  }
  if (bookSearchForm) {
    bookSearchForm.addEventListener("submit", (event) => {
      event.preventDefault();
      runInBookSearch(bookSearchInput ? bookSearchInput.value : "");
    });
  }
  if (exportHighlightsBtn) {
    exportHighlightsBtn.addEventListener("click", exportHighlightsMarkdown);
  }

  if (selectionPopover) {
    for (const swatch of selectionPopover.querySelectorAll("[data-hl-color]")) {
      swatch.addEventListener("click", () => {
        pendingHighlightColor = swatch.dataset.hlColor || "amber";
        if (selectionNoteBox && !selectionNoteBox.hidden) {
          return;
        }
        createHighlight(pendingHighlightColor, "");
      });
    }
  }

  if (selNoteBtn) {
    selNoteBtn.addEventListener("click", () => {
      if (!selectionNoteBox) return;
      selectionNoteBox.hidden = !selectionNoteBox.hidden;
      if (!selectionNoteBox.hidden && selectionNoteInput) {
        selectionNoteInput.focus();
      }
    });
  }

  if (selectionNoteSave) {
    selectionNoteSave.addEventListener("click", () => {
      const noteText = selectionNoteInput
        ? selectionNoteInput.value.trim()
        : "";
      createHighlight(pendingHighlightColor, noteText);
    });
  }

  if (selDefineBtn) {
    selDefineBtn.addEventListener("click", lookupSelectedWord);
  }

  if (selRsvpBtn) {
    selRsvpBtn.addEventListener("click", () => {
      if (activeSelection) {
        openRsvp(activeSelection.startWord);
        playRsvp();
      }
    });
  }

  document.addEventListener("mouseup", (event) => {
    if (selectionPopover && selectionPopover.contains(event.target)) return;
    setTimeout(handleTextSelection, 10);
  });

  document.addEventListener(
    "touchend",
    (event) => {
      if (selectionPopover && selectionPopover.contains(event.target)) return;
      setTimeout(handleTextSelection, 60);
    },
    { passive: true }
  );

  document.addEventListener("mousedown", (event) => {
    if (
      selectionPopover &&
      !selectionPopover.hidden &&
      !selectionPopover.contains(event.target)
    ) {
      hideSelectionPopover();
    }
  });

  if (bookmarkBtn) {
    bookmarkBtn.addEventListener("click", () => {
      setBookmarkPickingMode(!pickingBookmark);
    });
  }

  if (bookmarkCancelBtn) {
    bookmarkCancelBtn.addEventListener("click", () => {
      setBookmarkPickingMode(false);
    });
  }

  if (bookmarkJumpBtn) {
    bookmarkJumpBtn.addEventListener("click", () => {
      scrollToBookmark(true);
    });
  }

  article.addEventListener("mousemove", (event) => {
    if (!pickingBookmark || !loaded || !bookmarkHoverEl) return;
    const line = findWordAtPoint(event.clientX, event.clientY);
    if (line) {
      positionOverlayBox(bookmarkHoverEl, line.rect);
    } else {
      bookmarkHoverEl.hidden = true;
    }
  });

  article.addEventListener("mouseleave", () => {
    if (bookmarkHoverEl) bookmarkHoverEl.hidden = true;
  });

  article.addEventListener("click", (event) => {
    if (!pickingBookmark || !loaded) return;
    if (event.target.closest(".bookmark-clear-inline")) return;
    event.preventDefault();
    event.stopPropagation();
    const line = findWordAtPoint(event.clientX, event.clientY);
    if (line) {
      setLineBookmark(line);
    } else {
      Shelf.toast("Tap directly on a line of text to bookmark it.");
    }
  });

  window.addEventListener("keydown", (event) => {
    if (rsvpOpen) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeRsvp(false);
      } else if (
        event.key === " " &&
        document.activeElement !== rsvpRpmInput
      ) {
        event.preventDefault();
        if (rsvpPlaying) pauseRsvp();
        else playRsvp();
      } else if (
        event.key === "ArrowLeft" &&
        document.activeElement !== rsvpRpmInput
      ) {
        event.preventDefault();
        rsvpWordIndex = Math.max(0, rsvpWordIndex - 15);
        renderRsvpWord();
      } else if (
        event.key === "ArrowRight" &&
        document.activeElement !== rsvpRpmInput
      ) {
        event.preventDefault();
        rsvpWordIndex = Math.min(totalWords - 1, rsvpWordIndex + 15);
        renderRsvpWord();
      }
      return;
    }

    if (event.key === "Escape") {
      if (pickingBookmark) {
        setBookmarkPickingMode(false);
      } else if (readerDrawer && !readerDrawer.hidden) {
        closeDrawer();
      } else if (selectionPopover && !selectionPopover.hidden) {
        hideSelectionPopover();
      }
    }
  });

  window.addEventListener(
    "scroll",
    () => {
      if (!loaded) return;
      if (
        !userScrolled &&
        savedPage > 1 &&
        Date.now() < settleUntil &&
        window.scrollY < 24
      ) {
        window.requestAnimationFrame(() => {
          if (!userScrolled) restoreScroll();
        });
      }
      scheduleProgressRender();
      if (isAutoScrollTick) {
        isAutoScrollTick = false;
      } else {
        scheduleSave();
      }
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

  for (const eventName of [
    "wheel",
    "touchmove",
    "touchstart",
    "pointerdown",
    "keydown",
  ]) {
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
    if (document.visibilityState === "hidden") {
      autoReadLastTs = 0;
      saveOnExit();
    }
  });
  window.addEventListener("pagehide", saveOnExit);
  window.addEventListener("pageshow", (event) => {
    if (!loaded) return;
    if (event.persisted || !userScrolled) {
      window.requestAnimationFrame(() => {
        measureDocument();
        restoreScroll();
      });
    }
  });

  saveProgressButton.addEventListener("click", async () => {
    if (!loaded) return;
    clearTimeout(saveTimer);
    stopAutoRead();
    renderProgress();
    progressRevision = Math.max(Date.now(), progressRevision + 1);
    status = "reading";
    percent = roundedPercent();
    savedPage = currentPage;
    bookmarkWord = null;
    bookmarkText = null;
    setStatusUI();
    renderBookmarkOverlay();
    saveProgressButton.disabled = true;
    try {
      const saved = await saveProgress();
      Shelf.toast(saved
        ? `Progress saved at page ${savedPage}`
        : "Could not save progress. Please try again.");
    } finally {
      saveProgressButton.disabled = false;
    }
  });

  finishButton.addEventListener("click", async () => {
    if (!loaded) return;
    clearTimeout(saveTimer);
    const entry = buildLocalProgress({ status: "finished", percent: 100 });
    finishButton.disabled = true;
    status = "finished";
    setStatusUI();
    progressFill.style.transform = "scaleX(1)";
    window.scrollTo({
      top: document.documentElement.scrollHeight,
      behavior: "smooth",
    });

    const local = await saveLocalProgress(entry);
    if (entry.progress_revision !== progressRevision) return;
    if (offlineMode || !navigator.onLine) {
      Shelf.toast("Finished — will sync when online");
      return;
    }

    try {
      const response = await Shelf.api(`/api/library/${data.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(entry),
      });
      if (serverRevision(response.book) < entry.progress_revision) return;
      if (serverRevision(response.book) > entry.progress_revision) {
        adoptServerProgress(response.book);
      } else {
        progressRevision = serverRevision(response.book);
        status = response.book.status;
        setStatusUI();
      }
      if (window.ShelfOffline && local) {
        try {
          await ShelfOffline.markProgressSynced(local, response.book);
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
        await loadHighlights();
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
      queueInitialLayout();

      await loadHighlights();

      try {
        const revisionAtSave = progressRevision;
        const response = await Shelf.api(`/api/library/${data.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: data.title,
            author: data.author,
            cover: data.cover,
            status: !status || status === "want" ? "reading" : status,
            percent,
            progress_revision: progressRevision,
            page: savedPage > 0 ? savedPage : currentPage,
            page_total: pageTotal,
          }),
        });
        if (response && response.book) {
          if (serverRevision(response.book) > revisionAtSave) {
            adoptServerProgress(response.book, { silent: true });
          } else {
            progressRevision = serverRevision(response.book);
            status = response.book.status;
            if (
              bookmarkWord === null &&
              response.book.bookmark_word !== null &&
              response.book.bookmark_word !== undefined
            ) {
              bookmarkWord = Number(response.book.bookmark_word);
              bookmarkText = response.book.bookmark_text || null;
            }
            setStatusUI();
            renderBookmarkOverlay();
          }
        }
      } catch (error) {
        console.warn("Could not update library", error);
      }

      setupDownloadButton();
    } catch (error) {
      showError(error.message || "Could not load this book.");
    }
  }

  if (new URLSearchParams(window.location.search).has("debug")) {
    const debugEl = document.createElement("div");
    debugEl.id = "reader-debug";
    debugEl.style.cssText =
      "position:fixed;bottom:8px;right:8px;z-index:9999;background:#000d;color:#8f8;font:12px/1.4 monospace;padding:6px 8px;border-radius:6px;white-space:pre;pointer-events:none";
    document.body.appendChild(debugEl);
    window.setInterval(() => {
      debugEl.textContent = [
        `scrollY=${Math.round(window.scrollY)}`,
        `savedPage=${savedPage}`,
        `page=${pageElement ? pageElement.textContent : ""}`,
        `metricsMax=${Math.round(metricsMax)}`,
        `markers=${markerTops.length}`,
        `settleLeft=${Math.max(0, Math.round((settleUntil - Date.now()) / 1000))}`,
        `userScrolled=${userScrolled}`,
        `loaded=${loaded}`,
      ].join("\n");
    }, 200);
  }

  load();
})();
