window.ShelfOffline = (() => {
  const DB_VERSION = 1;
  const BOOKS = "books";
  const PROGRESS = "progress";

  function resolveProfileId() {
    const params = new URLSearchParams(window.location.search);
    const fromUrl = Number(params.get("profile"));
    const meta = document.querySelector('meta[name="shelf-profile-id"]');
    const fromMeta = meta ? Number(meta.content) : 0;
    const stored = Number(window.localStorage.getItem("shelf.profileId"));

    let profileId = 1;
    if (Number.isFinite(fromUrl) && fromUrl > 0) {
      profileId = fromUrl;
    } else if (Number.isFinite(fromMeta) && fromMeta > 0) {
      profileId = fromMeta;
    } else if (Number.isFinite(stored) && stored > 0) {
      profileId = stored;
    }

    window.localStorage.setItem("shelf.profileId", String(profileId));
    return profileId;
  }

  const PROFILE_ID = resolveProfileId();
  const DB_NAME = `shelf-offline-${PROFILE_ID}`;
  let dbPromise = null;
  let flushPromise = null;

  function openDb() {
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      if (!("indexedDB" in window)) {
        reject(new Error("Offline storage is not available in this browser."));
        return;
      }
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(BOOKS)) {
          db.createObjectStore(BOOKS, { keyPath: "id" });
        }
        if (!db.objectStoreNames.contains(PROGRESS)) {
          db.createObjectStore(PROGRESS, { keyPath: "id" });
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () =>
        reject(request.error || new Error("Could not open offline storage."));
    });
    return dbPromise;
  }

  async function read(storeName, key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, "readonly");
      const request = transaction.objectStore(storeName).get(key);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  async function readAll(storeName) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, "readonly");
      const request = transaction.objectStore(storeName).getAll();
      request.onsuccess = () => resolve(request.result || []);
      request.onerror = () => reject(request.error);
    });
  }

  async function write(storeName, value) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, "readwrite");
      transaction.objectStore(storeName).put(value);
      transaction.oncomplete = () => resolve(value);
      transaction.onerror = () => reject(transaction.error);
      transaction.onabort = () =>
        reject(transaction.error || new Error("Offline storage write failed."));
    });
  }

  async function remove(storeName, key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, "readwrite");
      transaction.objectStore(storeName).delete(key);
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error);
    });
  }

  async function saveBook(book) {
    const value = {
      ...book,
      id: Number(book.id),
      cachedAt: book.cachedAt || Date.now(),
    };
    await write(BOOKS, value);
    return value;
  }

  async function saveProgress(entry) {
    const value = {
      ...entry,
      id: Number(entry.id),
      updatedAt: entry.updatedAt || Date.now(),
      pending: entry.pending !== false,
    };
    const db = await openDb();
    await new Promise((resolve, reject) => {
      const transaction = db.transaction(PROGRESS, "readwrite");
      const store = transaction.objectStore(PROGRESS);
      const request = store.get(value.id);
      request.onsuccess = () => {
        const current = request.result;
        if (!current || (current.progress_revision || 0) <= (value.progress_revision || 0)) {
          store.put(value);
        }
      };
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error);
      transaction.onabort = () => reject(transaction.error);
    });
    return value;
  }

  async function flush() {
    if (!navigator.onLine) return;
    if (flushPromise) return flushPromise;

    flushPromise = (async () => {
      let entries = [];
      try {
        entries = await readAll(PROGRESS);
      } catch (_error) {
        return;
      }

      for (const entry of entries) {
        if (!entry.pending || !entry.id) continue;
        let response;
        try {
          response = await fetch(`/api/library/${entry.id}`, {
            method: "PUT",
            headers: {
              "Content-Type": "application/json",
              Accept: "application/json",
            },
            body: JSON.stringify({
              title: entry.title,
              author: entry.author,
              cover: entry.cover,
              progress_revision: entry.progress_revision || 0,
              percent: entry.percent,
              status: entry.status || undefined,
              page: entry.page,
              page_total: entry.page_total,
              bookmark_word:
                entry.bookmark_word !== undefined
                  ? entry.bookmark_word
                  : undefined,
              bookmark_text:
                entry.bookmark_text !== undefined
                  ? entry.bookmark_text
                  : undefined,
            }),
          });
        } catch (_error) {
          return;
        }

        const contentType = response.headers.get("Content-Type") || "";
        if (!response.ok || !contentType.includes("application/json")) return;

        let payload;
        try {
          payload = await response.json();
        } catch (_error) {
          return;
        }

        if (payload.book) {
          await markProgressSynced(entry, payload.book);
        }
      }
    })().finally(() => {
      flushPromise = null;
    });

    return flushPromise;
  }

  async function markProgressSynced(entry, book) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(PROGRESS, "readwrite");
      const store = transaction.objectStore(PROGRESS);
      const request = store.get(Number(entry.id));
      request.onsuccess = () => {
        const current = request.result;
        // A response for an older save must not overwrite a newer correction.
        if (!current || current.updatedAt !== entry.updatedAt ||
            (current.progress_revision || 0) !== (entry.progress_revision || 0)) return;
        store.put({
          ...current,
          percent: book.percent,
          status: book.status,
          page: book.page,
          page_total: book.page_total,
          progress_revision: book.progress_revision || 0,
          bookmark_word: book.bookmark_word,
          bookmark_text: book.bookmark_text,
          pending: false,
        });
      };
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error);
      transaction.onabort = () => reject(transaction.error);
    });
  }

  async function requestPersistence() {
    if (!navigator.storage || !navigator.storage.persist) return false;
    try {
      return await navigator.storage.persist();
    } catch (_error) {
      return false;
    }
  }

  return {
    profileId: PROFILE_ID,
    saveBook,
    getBook: (id) => read(BOOKS, Number(id)),
    listBooks: () => readAll(BOOKS),
    deleteBook: (id) => remove(BOOKS, Number(id)),
    saveProgress,
    markProgressSynced,
    getProgress: (id) => read(PROGRESS, Number(id)),
    listProgress: () => readAll(PROGRESS),
    flush,
    requestPersistence,
  };
})();
