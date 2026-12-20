(() => {
  const grid = document.getElementById("results");
  const resultsTitle = document.getElementById("results-title");
  const resultsCount = document.getElementById("results-count");
  const loadMoreBtn = document.getElementById("load-more");
  const searchForm = document.getElementById("search-form");
  const searchInput = document.getElementById("search-input");
  const languageSelect = document.getElementById("language-select");
  const continueSection = document.getElementById("continue-section");
  const continueRow = document.getElementById("continue-row");
  const navCount = document.getElementById("nav-library-count");
  const genreChips = document.getElementById("genre-chips");
  const genreScroll = document.getElementById("genre-scroll");

  function updateGenreScroll() {
    if (!genreChips || !genreScroll) return;
    const max = genreChips.scrollWidth - genreChips.clientWidth;
    genreScroll.classList.toggle("can-scroll-left", genreChips.scrollLeft > 1);
    genreScroll.classList.toggle(
      "can-scroll-right",
      max > 1 && genreChips.scrollLeft < max - 1
    );
  }

  const state = {
    query: "",
    language: languageSelect.value,
    topic: "",
    nextPage: null,
    loading: false,
    loadedCount: 0,
    library: new Map(),
  };

  function topicLabel() {
    if (!genreChips || !state.topic) return "";
    const chip = genreChips.querySelector(
      `.genre-chip[data-topic="${CSS.escape(state.topic)}"]`
    );
    return chip ? chip.textContent.trim() : state.topic;
  }

  function updateChips() {
    if (!genreChips) return;
    for (const chip of genreChips.querySelectorAll(".genre-chip")) {
      const active = (chip.dataset.topic || "") === state.topic;
      chip.classList.toggle("active", active);
      chip.setAttribute("aria-pressed", String(active));
    }
  }

  let activeController = null;
  let requestSeq = 0;

  function coverElement(book) {
    const wrap = document.createElement("div");
    wrap.className = "cover-wrap";

    const fallback = document.createElement("div");
    fallback.className = "cover-fallback";
    fallback.style.setProperty("--hue", Shelf.hue(book.title || String(book.id)));
    const initial = document.createElement("span");
    initial.textContent = (book.title || "?").trim().charAt(0).toUpperCase();
    fallback.appendChild(initial);
    wrap.appendChild(fallback);

    if (book.cover) {
      const image = document.createElement("img");
      image.className = "cover";
      image.src = book.cover;
      image.alt = "";
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove());
      wrap.appendChild(image);
    }

    return wrap;
  }

  function setSaveButton(button, saved) {
    if (saved) {
      button.textContent = "In library";
      button.classList.add("saved");
      button.dataset.saved = "1";
      button.title = "Open my library";
    } else {
      button.textContent = "Want to read";
      button.classList.remove("saved");
      delete button.dataset.saved;
      button.title = "Add to want-to-read shelf";
    }
  }

  function updateSaveButtons(bookId, saved) {
    for (const button of document.querySelectorAll(
      `.book-card[data-id="${bookId}"] .save-btn`
    )) {
      setSaveButton(button, saved);
    }
  }

  function makeCard(book) {
    const card = document.createElement("article");
    card.className = "book-card";
    card.dataset.id = book.id;

    const link = document.createElement("a");
    link.className = "book-link";
    link.href = `/read/${book.id}`;
    link.appendChild(coverElement(book));

    const info = document.createElement("div");
    info.className = "book-info";
    const title = document.createElement("h3");
    title.className = "book-title";
    title.textContent = book.title;
    const author = document.createElement("p");
    author.className = "book-author";
    author.textContent = book.author;
    info.append(title, author);
    link.appendChild(info);

    const saveButton = document.createElement("button");
    saveButton.type = "button";
    saveButton.className = "save-btn";
    setSaveButton(saveButton, state.library.has(book.id));
    saveButton.addEventListener("click", (event) => {
      event.preventDefault();
      if (saveButton.dataset.saved === "1") {
        window.location.href = "/library";
        return;
      }
      saveBook(book, saveButton);
    });

    card.append(link, saveButton);
    return card;
  }

  async function saveBook(book, button) {
    button.disabled = true;
    button.textContent = "Saving…";
    try {
      const data = await Shelf.api(`/api/library/${book.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: book.title,
          author: book.author,
          cover: book.cover,
          status: "want",
          percent: 0,
        }),
      });
      state.library.set(book.id, data.book);
      updateSaveButtons(book.id, true);
      updateNavCount();
      Shelf.toast("Added to your library");
    } catch (error) {
      updateSaveButtons(book.id, state.library.has(book.id));
      Shelf.toast(error.message || "Could not add this book.");
    } finally {
      button.disabled = false;
    }
  }

  function updateNavCount() {
    if (!navCount) return;
    navCount.textContent = String(state.library.size);
    navCount.hidden = state.library.size === 0;
  }

  function renderContinue(books) {
    const reading = books.filter((book) => book.status === "reading").slice(0, 10);
    if (!reading.length) {
      continueSection.hidden = true;
      continueRow.replaceChildren();
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const book of reading) {
      const link = document.createElement("a");
      link.className = "continue-card";
      link.href = `/read/${book.id}`;
      link.appendChild(coverElement(book));

      const info = document.createElement("div");
      info.className = "continue-info";
      const title = document.createElement("h3");
      title.textContent = book.title;
      const author = document.createElement("p");
      author.className = "continue-author";
      author.textContent = book.author;

      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("span");
      fill.style.width = `${book.percent}%`;
      track.appendChild(fill);

      const label = document.createElement("p");
      label.className = "continue-progress";
      const pageLabel =
        book.page && book.page_total
          ? `Page ${book.page} / ${book.page_total} · `
          : book.page_total
            ? `${book.page_total} pages · `
            : "";
      label.textContent = `${pageLabel}${Math.round(book.percent)}% read`;

      info.append(title, author, track, label);
      link.appendChild(info);
      fragment.appendChild(link);
    }
    continueRow.replaceChildren(fragment);
    continueSection.hidden = false;
  }

  async function loadLibrary() {
    try {
      const data = await Shelf.api("/api/library");
      state.library = new Map(data.books.map((book) => [book.id, book]));
      updateNavCount();
      renderContinue(data.books);
    } catch (error) {
      if (error.status !== 401) {
        console.warn("Could not load library", error);
      }
    }
  }

  function skeletons(count = 8) {
    const fragment = document.createDocumentFragment();
    for (let index = 0; index < count; index += 1) {
      const card = document.createElement("div");
      card.className = "book-card skeleton-card";
      const cover = document.createElement("div");
      cover.className = "skeleton-cover";
      const line = document.createElement("div");
      line.className = "skeleton-line";
      const shortLine = document.createElement("div");
      shortLine.className = "skeleton-line short";
      card.append(cover, line, shortLine);
      fragment.appendChild(card);
    }
    return fragment;
  }

  async function loadBooks(reset) {
    if (!reset && state.loading) return;
    const page = reset ? 1 : state.nextPage;
    if (!page) return;

    if (reset && activeController) activeController.abort();
    const controller = new AbortController();
    activeController = controller;
    const seq = ++requestSeq;

    state.loading = true;
    loadMoreBtn.disabled = true;

    if (reset) {
      grid.replaceChildren(skeletons());
      loadMoreBtn.hidden = true;
      resultsCount.textContent = "";
      state.loadedCount = 0;
      const genre = topicLabel();
      if (state.query) {
        resultsTitle.textContent = genre
          ? `Results for “${state.query}” in ${genre}`
          : `Results for “${state.query}”`;
      } else if (genre) {
        resultsTitle.textContent = genre;
      } else {
        resultsTitle.textContent = "Popular now";
      }
    }

    try {
      const params = new URLSearchParams({ page: String(page) });
      if (state.query) params.set("search", state.query);
      if (state.language) params.set("language", state.language);
      if (state.topic) params.set("topic", state.topic);

      const data = await Shelf.api(`/api/books?${params.toString()}`, {
        signal: controller.signal,
      });
      if (seq !== requestSeq) return;
      const books = Array.isArray(data.results) ? data.results : [];
      const fragment = document.createDocumentFragment();
      for (const book of books) fragment.appendChild(makeCard(book));

      if (reset) {
        grid.replaceChildren(fragment);
      } else {
        grid.appendChild(fragment);
      }

      state.nextPage = data.next_page || null;
      loadMoreBtn.hidden = !state.nextPage;
      state.loadedCount += books.length;
      resultsCount.textContent = data.count
        ? `${Number(data.count).toLocaleString()} books`
        : state.loadedCount
          ? `${state.loadedCount} books shown`
          : "";

      if (!books.length) {
        if (reset) {
          const empty = document.createElement("div");
          empty.className = "empty-state";
          empty.textContent = state.query
            ? `No books found for “${state.query}”. Try another search.`
            : "No books found.";
          grid.replaceChildren(empty);
        } else {
          Shelf.toast("No more books.");
        }
        loadMoreBtn.hidden = true;
      }
    } catch (error) {
      if (error.name === "AbortError" || seq !== requestSeq) return;
      if (reset) {
        const box = document.createElement("div");
        box.className = "error-box";
        const message = document.createElement("p");
        message.textContent =
          error.message || "Could not load the catalog. Please try again.";
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "btn";
        retry.textContent = "Try again";
        retry.addEventListener("click", () => loadBooks(true));
        box.append(message, retry);
        grid.replaceChildren(box);
      }
      Shelf.toast(error.message || "Could not load the catalog.");
    } finally {
      if (seq === requestSeq) {
        state.loading = false;
        loadMoreBtn.disabled = false;
      }
    }
  }

  searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    state.query = searchInput.value.trim();
    state.language = languageSelect.value;
    loadBooks(true);
  });

  languageSelect.addEventListener("change", () => {
    state.query = searchInput.value.trim();
    state.language = languageSelect.value;
    loadBooks(true);
  });

  if (genreChips) {
    genreChips.addEventListener("click", (event) => {
      const chip = event.target.closest(".genre-chip");
      if (!chip) return;
      const next = chip.dataset.topic || "";
      state.topic = state.topic === next ? "" : next;
      state.query = searchInput.value.trim();
      state.language = languageSelect.value;
      updateChips();
      loadBooks(true);
    });
    genreChips.addEventListener("scroll", updateGenreScroll, { passive: true });
    window.addEventListener("resize", updateGenreScroll);
    window.addEventListener("load", updateGenreScroll);
    updateChips();
    requestAnimationFrame(updateGenreScroll);
  }

  loadMoreBtn.addEventListener("click", () => loadBooks(false));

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

  (async () => {
    await loadLibrary();
    loadBooks(true);
  })();
})();
