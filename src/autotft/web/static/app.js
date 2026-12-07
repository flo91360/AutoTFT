// Copy Team Planner codes, and sort tables by clicking their headers.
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
  const label = button.textContent;
  button.textContent = "Copied: paste it in the Team Planner";
  button.classList.add("done");
  setTimeout(() => {
    button.textContent = label;
    button.classList.remove("done");
  }, 2500);
});

document.querySelectorAll("table.sortable").forEach((table) => {
  table.querySelectorAll("th").forEach((th, column) => {
    th.addEventListener("click", () => {
      const body = table.tBodies[0];
      const rows = Array.from(body.rows);
      const ascending = th.dataset.order !== "asc";
      const value = (row) => {
        const text = row.cells[column].textContent.trim();
        const number = parseFloat(text.replace("%", ""));
        return Number.isNaN(number) ? text : number;
      };
      rows.sort((a, b) => {
        const x = value(a), y = value(b);
        if (typeof x === "number" && typeof y === "number") return ascending ? x - y : y - x;
        return ascending ? String(x).localeCompare(String(y)) : String(y).localeCompare(String(x));
      });
      rows.forEach((row) => body.appendChild(row));
      th.dataset.order = ascending ? "asc" : "desc";
    });
  });
});

// "Update now": ask the background updater for a run, then refresh when it is done.
document.querySelectorAll("[data-update-now]").forEach((button) => {
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "updating…";
    const response = await fetch("/api/update", { method: "POST" });
    if (!response.ok) {
      button.textContent = "auto-update is off";
      return;
    }
    const started = Date.now();
    const poll = async () => {
      const status = await (await fetch("/api/status")).json();
      const attempt = status.last_attempt ? Date.parse(status.last_attempt) : 0;
      if (status.state !== "running" && attempt >= started - 60000) {
        window.location.reload();
        return;
      }
      setTimeout(poll, 5000);
    };
    setTimeout(poll, 3000);
  });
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
