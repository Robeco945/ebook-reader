(() => {
  const grid = document.getElementById("library-grid");
  const empty = document.getElementById("library-empty");
  const tabs = [...document.querySelectorAll(".tab")];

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
})();
