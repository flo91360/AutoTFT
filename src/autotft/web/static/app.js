// AutoTFT pages: small helpers. Every page works without this file; it only adds comfort.
document.documentElement.classList.add("js");

// The address always names the mode (ranked or Double Up), as every link does: reloading a tab
// keeps its own mode, whatever another tab shows.
{
  const url = new URL(location.href);
  const mode = document.documentElement.dataset.mode;
  if (mode && !url.searchParams.has("mode")) {
    url.searchParams.set("mode", mode);
    history.replaceState(history.state, "", url);
  }
}

// Copy Team Planner codes.
document.addEventListener("click", async (event) => {
  const button = event.target.closest("button.copy");
  if (!button) return;
  const code = button.dataset.code;
  try {
    await navigator.clipboard.writeText(code);
  } catch {
    // Fallback for browsers that block the clipboard API.
    const field = document.createElement("textarea");
    field.value = code;
    document.body.appendChild(field);
    field.select();
    document.execCommand("copy");
    field.remove();
  }
  const label = button.querySelector("span") || button;
  const text = label.textContent;
  label.textContent = "Copied: paste it in the Team Planner";
  button.classList.add("done");
  setTimeout(() => {
    label.textContent = text;
    button.classList.remove("done");
  }, 2500);
});

// Sort tables by clicking their headers.
document.querySelectorAll("table.sortable").forEach((table) => {
  table.querySelectorAll("th").forEach((th, column) => {
    th.addEventListener("click", () => {
      const body = table.tBodies[0];
      const rows = Array.from(body.rows);
      const ascending = th.dataset.order !== "asc";
      const value = (row) => {
        const cell = row.cells[column];
        const raw = cell.dataset.sort ?? cell.textContent.trim();
        const number = parseFloat(String(raw).replace("%", "").replace("+", ""));
        return Number.isNaN(number) ? String(raw) : number;
      };
      rows.sort((a, b) => {
        const x = value(a), y = value(b);
        if (typeof x === "number" && typeof y === "number") return ascending ? x - y : y - x;
        return ascending ? String(x).localeCompare(String(y)) : String(y).localeCompare(String(x));
      });
      rows.forEach((row) => body.appendChild(row));
      table.querySelectorAll("th").forEach((other) => delete other.dataset.order);
      th.dataset.order = ascending ? "asc" : "desc";
    });
  });
});

// Search boxes: <input data-filter="name"> keeps the [data-filter-item="name"] whose
// data-search contains every word typed, hides the groups left empty, and the
// [data-filter-hide="name"] blocks while a search is on. Accents do not matter, and
// commas separate several searches: "star power, couronne" shows both.
const fold = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[\u2018\u2019]/g, "'").toLowerCase();
document.querySelectorAll("input[data-filter]").forEach((input) => {
  const name = input.dataset.filter;
  const items = Array.from(document.querySelectorAll(`[data-filter-item="${name}"]`));
  const texts = items.map((item) => fold(item.dataset.search || item.textContent));
  const groups = document.querySelectorAll(`[data-filter-group="${name}"]`);
  const extras = document.querySelectorAll(`[data-filter-hide="${name}"]`);
  const empty = document.querySelector(`[data-filter-empty="${name}"]`);
  const apply = () => {
    const searches = fold(input.value).split(",")
      .map((part) => part.split(/\s+/).filter(Boolean))
      .filter((words) => words.length);
    let shown = 0;
    items.forEach((item, index) => {
      const match = !searches.length || searches.some((words) => words.every((word) => texts[index].includes(word)));
      item.hidden = !match;
      if (match) shown += 1;
    });
    groups.forEach((group) => {
      group.hidden = !group.querySelector(`[data-filter-item="${name}"]:not([hidden])`);
    });
    extras.forEach((extra) => { extra.hidden = searches.length > 0; });
    if (empty) empty.classList.toggle("shown", shown === 0);
  };
  input.addEventListener("input", apply);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { input.value = ""; apply(); }
  });
  if (input.value) apply();
});
// Links to another view of the same list (the augments at another stage) keep the search typed.
document.querySelectorAll("a[data-keep-search]").forEach((link) => {
  link.addEventListener("click", () => {
    const box = document.querySelector(`input[data-filter="${link.dataset.keepSearch}"]`);
    const url = new URL(link.href, location.href);
    if (box && box.value.trim()) url.searchParams.set("q", box.value.trim());
    else url.searchParams.delete("q");
    link.href = url.toString();
  });
});
// "/" jumps to the search box, as on most sites.
document.addEventListener("keydown", (event) => {
  if (event.key !== "/" || event.target.closest("input, textarea, select")) return;
  const box = document.querySelector("input[data-filter]");
  if (box) { event.preventDefault(); box.focus(); }
});

// Tabs: [data-tabs] holds links to #panel ids; without scripts every panel stays visible.
const tabSwitchers = new Map(); // panel id -> function that shows it
document.querySelectorAll("[data-tabs]").forEach((bar) => {
  const links = Array.from(bar.querySelectorAll("a[href^='#']"));
  const panels = links.map((link) => document.getElementById(link.getAttribute("href").slice(1))).filter(Boolean);
  const key = `autotft-tab:${location.pathname}:${bar.dataset.tabs}`;
  bar.setAttribute("role", "tablist");
  const show = (id, remember) => {
    links.forEach((link) => {
      link.setAttribute("role", "tab");
      link.setAttribute("aria-selected", link.getAttribute("href") === `#${id}` ? "true" : "false");
    });
    panels.forEach((panel) => { panel.hidden = panel.id !== id; });
    if (remember) {
      try { localStorage.setItem(key, id); } catch { /* private mode */ }
    }
  };
  panels.forEach((panel) => tabSwitchers.set(panel.id, () => show(panel.id, true)));
  links.forEach((link) => link.addEventListener("click", (event) => {
    event.preventDefault();
    const id = link.getAttribute("href").slice(1);
    show(id, true);
    history.replaceState(null, "", `#${id}`);
  }));
  let first = panels[0] && panels[0].id;
  let saved = null;
  try { saved = localStorage.getItem(key); } catch { /* private mode */ }
  if (panels.some((p) => p.id === saved)) first = saved;
  if (first) show(first, false);
});
// Folded sections (My games): the ones left open stay open.
document.querySelectorAll("details[data-fold]").forEach((fold) => {
  const key = `autotft-fold:${location.pathname}:${fold.id}`;
  try { if (localStorage.getItem(key)) fold.open = true; } catch { /* private mode */ }
  fold.addEventListener("toggle", () => {
    try {
      if (fold.open) localStorage.setItem(key, "1");
      else localStorage.removeItem(key);
    } catch { /* private mode */ }
  });
});

// A link to something inside a hidden tab (an item's row, a component's card) or a folded section
// opens it first.
const revealAnchor = (id) => {
  const target = id && document.getElementById(id);
  const panel = target && target.closest(".tab-panel");
  if (panel && panel.hidden && tabSwitchers.has(panel.id)) tabSwitchers.get(panel.id)();
  const fold = target && target.closest("details[data-fold]");
  if (fold) fold.open = true;
  return target;
};
document.addEventListener("click", (event) => {
  const link = event.target.closest("a[href^='#']");
  if (!link || link.closest("[data-tabs]")) return;
  revealAnchor(decodeURIComponent(link.getAttribute("href").slice(1)));
});
if (location.hash) {
  const id = decodeURIComponent(location.hash.slice(1));
  if (tabSwitchers.has(id)) tabSwitchers.get(id)();
  else if (revealAnchor(id)) document.getElementById(id).scrollIntoView();
}

// Early picks: show the comps as soon as a champion is ticked.
document.querySelectorAll("form[data-autosubmit]").forEach((form) => {
  form.addEventListener("change", () => form.requestSubmit ? form.requestSubmit() : form.submit());
  form.querySelectorAll("[data-js-hide]").forEach((element) => { element.hidden = true; });
});

// "12 min ago": keep relative times true while the page stays open, and show local times.
const relative = (date) => {
  const minutes = (Date.now() - date.getTime()) / 60000;
  if (minutes < 1) return "just now";
  if (minutes < 59.5) return `${Math.round(minutes)} min ago`;
  const hours = minutes / 60;
  if (hours < 23.5) return `${Math.round(hours)} h ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
};
const refreshTimes = () => {
  document.querySelectorAll("time[data-ago]").forEach((element) => {
    const date = new Date(element.getAttribute("datetime"));
    if (Number.isNaN(date.getTime())) return;
    element.textContent = relative(date);
    element.title = date.toLocaleString();
  });
};
document.querySelectorAll("time[data-local]").forEach((element) => {
  const date = new Date(element.getAttribute("datetime"));
  if (Number.isNaN(date.getTime())) return;
  const options = element.dataset.local === "date"
    ? { day: "numeric", month: "short" }
    : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };
  element.textContent = date.toLocaleString(undefined, options);
  element.title = date.toLocaleString();
});
refreshTimes();
setInterval(refreshTimes, 60000);

// "Update now": ask the background updater for a run, then refresh when it is done.
document.querySelectorAll("[data-update-now]").forEach((button) => {
  button.addEventListener("click", async () => {
    button.disabled = true;
    const label = button.querySelector("span") || button;
    label.textContent = "Updating…";
    let response = null;
    try {
      response = await fetch("/api/update", { method: "POST" });
    } catch {
      // AutoTFT is not answering: let the player try again.
    }
    if (!response) {
      label.textContent = "AutoTFT is not answering";
      setTimeout(() => { label.textContent = "Update now"; button.disabled = false; }, 4000);
      return;
    }
    if (!response.ok) {
      label.textContent = "Auto-update is off";
      return;
    }
    const started = Date.now();
    const poll = async () => {
      try {
        const status = await (await fetch("/api/status")).json();
        const attempt = status.last_attempt ? Date.parse(status.last_attempt) : 0;
        if (status.state !== "running" && attempt >= started - 60000) {
          window.location.reload();
          return;
        }
        if (status.progress) button.title = status.progress;
      } catch {
        // the app is restarting: try again
      }
      setTimeout(poll, 5000);
    };
    setTimeout(poll, 3000);
  });
});

// "Refresh my games": read the player's finished games now, then reload once they are in.
document.querySelectorAll("form[data-refresh-me]").forEach((form) => {
  const button = form.querySelector("button");
  const label = button.querySelector("span") || button;
  const note = form.querySelector("[data-refresh-note]");
  const idle = "Refresh my games";
  const show = (text, bad) => {
    if (!note) return;
    note.textContent = text;
    note.classList.toggle("bad", Boolean(bad));
  };
  const fail = (text) => {
    show(text, true);
    label.textContent = idle;
    button.disabled = false;
  };
  const poll = async () => {
    try {
      const status = await (await fetch("/api/me/refresh")).json();
      if (status.state === "idle") { window.location.reload(); return; }
      if (status.state === "error") { fail(status.error || "Refresh failed"); return; }
    } catch {
      // the app is restarting: try again
    }
    setTimeout(poll, 2000);
  };
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    label.textContent = "Reading your games…";
    show("Fetching your last games from Riot…");
    let response = null;
    try {
      response = await fetch(form.action, { method: "POST", headers: { Accept: "application/json" } });
    } catch {
      // AutoTFT is not answering
    }
    if (!response) { fail("AutoTFT is not answering"); return; }
    const status = await response.json().catch(() => ({}));
    if (!response.ok) { fail(status.error || status.detail || "Refresh failed"); return; }
    setTimeout(poll, 1500);
  });
  if (button.disabled) setTimeout(poll, 1500); // opened while a refresh runs
});

// First run: show the update's progress, and reload once it is done.
document.querySelectorAll("[data-progress]").forEach((line) => {
  const poll = async () => {
    try {
      const status = await (await fetch("/api/status")).json();
      if (status.state === "idle" || status.state === "error") {
        window.location.reload();
        return;
      }
      if (status.progress) line.textContent = status.progress;
    } catch {
      // the app is restarting: try again
    }
    setTimeout(poll, 4000);
  };
  setTimeout(poll, 4000);
});

// Augment texts in English or in the game's language: [data-lang-group] holds a
// [data-lang="en"] text and maybe a [data-lang="local"] one. The choice is remembered.
const langButtons = document.querySelectorAll("[data-text-lang]");
if (langButtons.length) {
  const showTexts = (lang, remember) => {
    document.querySelectorAll("[data-lang-group]").forEach((group) => {
      const local = group.querySelector('[data-lang="local"]');
      const english = group.querySelector('[data-lang="en"]');
      const useLocal = lang === "local" && local !== null;
      if (local) local.hidden = !useLocal;
      if (english) english.hidden = useLocal;
    });
    langButtons.forEach((button) => button.setAttribute("aria-pressed", button.dataset.textLang === lang ? "true" : "false"));
    if (remember) {
      try { localStorage.setItem("autotft-text-lang", lang); } catch { /* private mode */ }
    }
  };
  langButtons.forEach((button) => button.addEventListener("click", () => showTexts(button.dataset.textLang, true)));
  let saved = null;
  try { saved = localStorage.getItem("autotft-text-lang"); } catch { /* private mode */ }
  if (saved === "local") showTexts("local", false);
}

// A hotfix: start a new patch now, or at the day the stats point to.
document.querySelectorAll("[data-hotfix]").forEach((button) => {
  button.addEventListener("click", async () => {
    button.disabled = true;
    const label = button.querySelector("span") || button;
    const before = label.textContent;
    const body = new URLSearchParams();
    if (button.dataset.hotfix) body.set("at_ms", button.dataset.hotfix);
    let response = null;
    try {
      response = await fetch("/api/hotfix", { method: "POST", body });
    } catch {
      // AutoTFT is not answering.
    }
    if (response && response.ok) {
      const data = await response.json();
      label.textContent = `New patch: ${data.patch}`;
      setTimeout(() => window.location.reload(), 1500);
      return;
    }
    label.textContent = response ? "Not started: the time is before the current patch" : "AutoTFT is not answering";
    setTimeout(() => { label.textContent = before; button.disabled = false; }, 4000);
  });
});

// A new patch started by mistake: its games go back to the patch before.
document.querySelectorAll("[data-hotfix-undo]").forEach((button) => {
  button.addEventListener("click", async () => {
    button.disabled = true;
    const label = button.querySelector("span") || button;
    const before = label.textContent;
    let response = null;
    try {
      response = await fetch("/api/hotfix/undo", { method: "POST" });
    } catch {
      // AutoTFT is not answering.
    }
    if (response) {
      const data = response.ok ? await response.json() : null;
      label.textContent = data ? `Undone: back to ${data.patch}` : "Nothing to undo any more";
      setTimeout(() => window.location.reload(), 1500);
      return;
    }
    label.textContent = "AutoTFT is not answering";
    setTimeout(() => { label.textContent = before; button.disabled = false; }, 4000);
  });
});
