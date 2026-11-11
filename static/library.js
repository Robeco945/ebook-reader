(() => {
  const grid = document.getElementById("library-grid");
  const empty = document.getElementById("library-empty");
  const tabs = [...document.querySelectorAll(".tab")];
  const uploadBtn = document.getElementById("upload-book-btn");
  const uploadInput = document.getElementById("upload-book-input");
  const syncNowBtn = document.getElementById("sync-now-btn");
  const syncStatusLabel = document.getElementById("sync-status-label");
  const syncPanel = document.getElementById("sync-panel");
  const syncDot = document.getElementById("sync-dot");
  const syncStateText = document.getElementById("sync-state-text");
  const syncStateBadge = document.getElementById("sync-state-badge");
  const syncDeviceList = document.getElementById("sync-device-list");
  const syncError = document.getElementById("sync-error");
  let syncBusy = false;

  function relativeTime(iso) {
    if (!iso) return "";
    const stamp = Date.parse(iso);
    if (!Number.isFinite(stamp)) return "";
    const minutes = Math.round((Date.now() - stamp) / 60000);
    if (minutes < 1) return "just now";
    if (minutes < 60) return `${minutes}m ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 24) return `${hours}h ago`;
    return `${Math.round(hours / 24)}d ago`;
  }

  function renderSyncStatus(data) {
    if (!syncPanel || !data) return;
    syncPanel.hidden = false;
    const state = data.state || "idle";
    const devices = Array.isArray(data.devices) ? data.devices : [];
    const labels = {
      synced: "Synced",
      local: "Saved locally — push failed",
      error: "Sync error",
      syncing: "Syncing…",
      idle: "Not synced yet",
    };

    if (syncDot) syncDot.className = `sync-dot ${state}`;
    if (syncStateText) {
      syncStateText.textContent = `${labels[state] || state}${
        devices.length
          ? ` · ${devices.length} device${devices.length === 1 ? "" : "s"}`
          : ""
      }`;
    }
    if (syncStateBadge) {
      const last = data.last_synced_at ? relativeTime(data.last_synced_at) : "";
      syncStateBadge.textContent = last;
      syncStateBadge.hidden = !last;
    }

    if (syncDeviceList) {
      syncDeviceList.replaceChildren();
      const sorted = [...devices].sort((a, b) =>
        String(b.exported_at || "").localeCompare(String(a.exported_at || ""))
      );
      for (const device of sorted) {
        const item = document.createElement("li");
        item.className = "sync-device";
        if (device.device_id === data.device_id) {
          item.classList.add("current");
        }
        const name = document.createElement("span");
        name.className = "sync-device-name";
        name.textContent =
          device.device_id === data.device_id
            ? `${device.device_id} (this device)`
            : device.device_id;
        const meta = document.createElement("span");
        meta.className = "sync-device-meta";
        const parts = [];
        if (device.books !== undefined) parts.push(`${device.books} books`);
        const when = relativeTime(device.exported_at || device.file_modified_at);
        if (when) parts.push(when);
        if (device.error) parts.push(device.error);
        meta.textContent = parts.join(" · ");
        item.append(name, meta);
        syncDeviceList.appendChild(item);
      }
    }

    if (syncError) {
      const message =
        data.last_push_error ||
        data.last_error ||
        data.last_pull_error ||
        "";
      syncError.textContent = message;
      syncError.hidden = !message;
    }

    if (syncStatusLabel) {
      const count = devices.length;
      syncStatusLabel.textContent = count
        ? `${labels[state] || state} · ${count} device${count === 1 ? "" : "s"}`
        : labels[state] || state;
    }
  }

  async function triggerSync(manual = false) {
    if (syncBusy) return;
    syncBusy = true;
    if (syncNowBtn && manual) {
      syncNowBtn.disabled = true;
      syncNowBtn.textContent = "Syncing…";
    }
    try {
      const result = await Shelf.api("/api/sync", { method: "POST" });
      renderSyncStatus(result);
      if (result && (result.merged_books > 0 || result.merged_highlights > 0)) {
        Shelf.toast("Pulled latest reading progress from your other laptop");
        setTimeout(() => window.location.reload(), 400);
        return;
      }
      if (manual) {
        Shelf.toast(result.message || "Reading history synced");
      }
    } catch (error) {
      if (manual) {
        Shelf.toast(error.message || "Could not sync right now.");
      }
    } finally {
      syncBusy = false;
      if (syncNowBtn && manual) {
        syncNowBtn.disabled = false;
        syncNowBtn.textContent = "Sync devices";
      }
    }
  }

  if (syncNowBtn) {
    syncNowBtn.addEventListener("click", () => triggerSync(true));
  }

  const lastAutoSync = Number(window.sessionStorage.getItem("shelf.lastAutoSync") || "0");
  if (Date.now() - lastAutoSync > 60000) {
    window.sessionStorage.setItem("shelf.lastAutoSync", String(Date.now()));
    triggerSync(false);
  } else {
    Shelf.api("/api/sync/status")
      .then((res) => renderSyncStatus(res))
      .catch(() => {});
  }

  window.setInterval(() => {
    if (!document.hidden && navigator.onLine) triggerSync(false);
  }, 5 * 60 * 1000);
  window.addEventListener("online", () => triggerSync(false));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && navigator.onLine) {
      triggerSync(false);
    }
  });

  if (uploadBtn && uploadInput) {
    uploadBtn.addEventListener("click", () => uploadInput.click());
    uploadInput.addEventListener("change", async () => {
      const file = uploadInput.files && uploadInput.files[0];
      if (!file) return;
      const originalLabel = uploadBtn.textContent;
      uploadBtn.disabled = true;
      uploadBtn.textContent = "Uploading…";
      try {
        const formData = new FormData();
        formData.append("file", file);
        const response = await fetch("/api/library/upload", {
          method: "POST",
          body: formData,
          headers: { Accept: "application/json" },
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) {
          throw new Error(payload.error || "Could not upload this file.");
        }
        Shelf.toast(`Added “${payload.book.title}” (${payload.book.page_total} pages)`);
        setTimeout(() => window.location.reload(), 450);
      } catch (error) {
        Shelf.toast(error.message || "Could not upload this file.");
        uploadBtn.disabled = false;
        uploadBtn.textContent = originalLabel;
      } finally {
        uploadInput.value = "";
      }
    });
  }

  if (!grid) return;

  const cards = [...grid.querySelectorAll(".library-card")];
  const validStatuses = ["all", "reading", "finished", "want"];

  function activeStatus() {
    const status = window.location.hash.replace("#", "");
    return validStatuses.includes(status) ? status : "all";
  }

  function applyFilter() {
    const status = activeStatus();
    for (const tab of tabs) {
      tab.classList.toggle("active", tab.dataset.status === status);
    }

    let visible = 0;
    for (const card of cards) {
      const show = status === "all" || card.dataset.status === status;
      card.hidden = !show;
      if (show) visible += 1;
    }

    if (!empty) return;
    if (!cards.length) {
      empty.hidden = false;
      return;
    }
    if (!visible) {
      empty.textContent = "No books in this shelf yet.";
      empty.hidden = false;
    } else {
      empty.hidden = true;
    }
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      window.location.hash = tab.dataset.status;
      applyFilter();
    });
  }
  window.addEventListener("hashchange", applyFilter);
  applyFilter();

  for (const select of grid.querySelectorAll("select[data-action]")) {
    select.dataset.previous = select.value;
  }

  document.addEventListener(
    "error",
    (event) => {
      if (
        event.target instanceof HTMLImageElement &&
        event.target.classList.contains("cover")
      ) {
        event.target.remove();
      }
    },
    true
  );

  grid.addEventListener("change", async (event) => {
    const select = event.target.closest("select[data-action]");
    if (!select) return;

    const card = select.closest(".library-card");
    const previous = select.dataset.previous;
    const action = select.dataset.action;
    select.disabled = true;

    try {
      const data = await Shelf.api(`/api/library/${card.dataset.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          action === "status"
            ? { status: select.value }
            : { rating: select.value }
        ),
      });
      select.dataset.previous = select.value;

      if (action === "status") {
        window.location.reload();
        return;
      }

      if (data.book.status === "finished") {
        Shelf.toast("Rating saved");
      } else {
        Shelf.toast("Saved");
      }
    } catch (error) {
      select.value = previous;
      Shelf.toast(error.message || "Could not save changes.");
    } finally {
      select.disabled = false;
    }
  });

  grid.addEventListener("click", async (event) => {
    const button = event.target.closest(".remove-btn");
    if (!button) return;

    const card = button.closest(".library-card");
    const title = card.querySelector(".library-title").textContent;
    if (!window.confirm(`Remove “${title}” from your library?`)) return;

    button.disabled = true;
    try {
      await Shelf.api(`/api/library/${card.dataset.id}`, { method: "DELETE" });
      window.location.reload();
    } catch (error) {
      button.disabled = false;
      Shelf.toast(error.message || "Could not remove this book.");
    }
  });

  async function resolveMissingPageTotals() {
    const pendingCards = cards.filter(
      (card) => card.dataset.needsPages === "1"
    );
    for (const card of pendingCards) {
      const bookId = card.dataset.id;
      const metaEl = card.querySelector("[data-page-meta]");
      if (!bookId || !metaEl) continue;
      try {
        const data = await Shelf.api(`/api/library/${bookId}/pages`, {
          method: "POST",
        });
        const book = data && data.book;
        if (book && book.page_total) {
          delete card.dataset.needsPages;
          const pct = Math.round(Number(book.percent) || 0);
          if (book.page && book.page_total) {
            metaEl.textContent = `Page ${book.page} / ${book.page_total} · ${pct}% read`;
          } else {
            const unit = book.page_total === 1 ? "page" : "pages";
            metaEl.textContent = `${book.page_total} ${unit} · ${pct}% read`;
          }
        }
      } catch (_error) {
        // best effort background resolution
      }
    }
  }

  resolveMissingPageTotals();
})();
