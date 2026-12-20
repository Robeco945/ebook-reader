(() => {
  const list = document.getElementById("downloads-list");
  const empty = document.getElementById("downloads-empty");
  const banner = document.getElementById("offline-banner");
  const count = document.getElementById("downloads-count");
  const template = document.getElementById("download-card-template");
  if (!list || !template) return;

  function showBanner(message) {
    if (!banner) return;
    banner.textContent = message;
    banner.hidden = false;
  }

  function updateBanner() {
    if (!navigator.onLine) {
      showBanner("You're offline. Downloaded books are still available below.");
      return;
    }
    if (banner) banner.hidden = true;
    fetch("/api/library", { headers: { Accept: "application/json" } })
      .then((response) => {
        if (!response.ok) {
          showBanner("Server unreachable. Downloaded books are still available below.");
        }
      })
      .catch(() => {
        showBanner("Server unreachable. Downloaded books are still available below.");
      });
  }

  function fillCover(card, book) {
    const fallback = card.querySelector(".cover-fallback");
    const image = card.querySelector("img.cover");
    fallback.style.setProperty("--hue", Shelf.hue(book.title || String(book.id)));
    fallback.querySelector("span").textContent = (book.title || "?")
      .trim()
      .charAt(0)
      .toUpperCase();
    if (!book.cover) {
      image.remove();
      return;
    }
    image.src = book.cover;
    image.addEventListener("error", () => image.remove(), { once: true });
  }

  async function render() {
    if (!window.ShelfOffline) {
      list.replaceChildren();
      if (empty) {
        empty.hidden = false;
        empty.textContent = "Offline storage is not available in this browser.";
      }
      return;
    }

    let books = [];
    let progress = [];
    try {
      [books, progress] = await Promise.all([
        ShelfOffline.listBooks(),
        ShelfOffline.listProgress(),
      ]);
    } catch (_error) {
      if (empty) {
        empty.hidden = false;
        empty.textContent = "Could not read offline storage on this device.";
      }
      return;
    }

    const progressById = new Map(progress.map((entry) => [entry.id, entry]));
    books.sort((a, b) => (b.cachedAt || 0) - (a.cachedAt || 0));

    if (!books.length) {
      list.replaceChildren();
      if (empty) {
        empty.hidden = false;
        empty.textContent =
          "No books downloaded yet. Open a book and tap the download icon to keep it on this device.";
      }
      if (count) count.textContent = "";
      return;
    }

    if (empty) empty.hidden = true;
    if (count) {
      count.textContent = ` · ${books.length} book${books.length === 1 ? "" : "s"}`;
    }

    const fragment = document.createDocumentFragment();
    for (const book of books) {
      const card = template.content.firstElementChild.cloneNode(true);
      card.dataset.id = book.id;
      card.querySelector(".library-title").textContent = book.title;
      card.querySelector(".download-author").textContent =
        book.author || "Unknown author";

      const progressLabel = card.querySelector(".download-progress");
      const saved = progressById.get(book.id);
      const totalPages = (saved && saved.page_total) || book.page_total || null;
      if (saved && saved.status === "finished") {
        progressLabel.textContent = totalPages
          ? `Finished · ${totalPages} pages`
          : "Finished";
      } else if (saved) {
        const pageLabel =
          saved.page && totalPages
            ? `Page ${saved.page} / ${totalPages} · `
            : totalPages
              ? `${totalPages} pages · `
              : "";
        progressLabel.textContent = `${pageLabel}${Math.round(
          saved.percent || 0
        )}% read`;
      } else {
        progressLabel.textContent = totalPages
          ? `${totalPages} pages · Not started`
          : "Not started";
      }

      for (const link of card.querySelectorAll(".download-open")) {
        link.href = `/offline-reader?id=${book.id}`;
      }

      fillCover(card, book);

      card
        .querySelector(".download-remove")
        .addEventListener("click", async () => {
          if (!window.confirm(`Remove “${book.title}” from this device?`)) {
            return;
          }
          try {
            await ShelfOffline.deleteBook(book.id);
            Shelf.toast("Removed from downloads");
            await render();
          } catch (_error) {
            Shelf.toast("Could not remove this download.");
          }
        });

      fragment.appendChild(card);
    }

    list.replaceChildren(fragment);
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

  updateBanner();
  window.addEventListener("online", updateBanner);
  window.addEventListener("offline", updateBanner);
  render();
})();
