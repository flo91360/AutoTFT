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
