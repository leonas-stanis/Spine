(() => {
  const menu = document.getElementById("context-menu");
  const modal = document.getElementById("edit-modal");
  const modalBody = modal ? modal.querySelector(".modal-body") : null;
  const deleteModal = document.getElementById("delete-modal");
  const statsModal = document.getElementById("stats-modal");
  const deleteTitle = document.getElementById("delete-modal-title");
  const deleteMessage = document.getElementById("delete-modal-message");
  const deleteListButton = document.getElementById("delete-list-button");
  const deleteFullButton = document.getElementById("delete-full-button");
  const popover = document.getElementById("chip-popover");
  const optionsScript = document.getElementById("chip-options");

  let chipOptions = {};
  try {
    chipOptions = JSON.parse(optionsScript ? optionsScript.textContent : "{}");
  } catch (error) {
    chipOptions = {};
  }

  let activeChip = null;
  let deleteRow = null;

  const statusLabels = {
    unplayed: "Unplayed",
    playing: "In progress",
    completed: "Completed",
    dropped: "Dropped",
  };

  function hideMenu() {
    if (menu) menu.hidden = true;
  }

  function hidePopover() {
    if (popover) popover.hidden = true;
    activeChip = null;
  }

  function currentReturnTo() {
    return window.location.pathname + window.location.search;
  }

  function flagDownWipe() {
    try {
      sessionStorage.setItem("gamesWipeDownAt", String(Date.now()));
    } catch (error) {
      // Ignore storage failures; the wipe just stays horizontal.
    }
  }

  function flagSkipWipe() {
    try {
      sessionStorage.setItem("gamesSkipWipeAt", String(Date.now()));
    } catch (error) {
      // Ignore storage failures; the wipe still plays.
    }
  }

  function submitForm(url, fields = {}) {
    if (url.includes("/field")) flagDownWipe();
    const form = document.createElement("form");
    form.method = "POST";
    form.action = url;
    for (const [name, value] of Object.entries(fields)) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      form.appendChild(input);
    }
    document.body.appendChild(form);
    form.submit();
  }

  let toastTimer = null;

  function showToast(message, tone = "error") {
    let toast = document.getElementById("app-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "app-toast";
      toast.className = "toast";
      toast.setAttribute("role", "status");
      document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.dataset.tone = tone;
    toast.classList.add("is-visible");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toast.classList.remove("is-visible");
    }, 3500);
  }

  function rememberChipOption(chip, value) {
    if (!value) return;
    const key = chip.dataset.options;
    if (!key) return;
    const options = chipOptions[key] || (chipOptions[key] = []);
    const values =
      chip.dataset.chipField === "systems"
        ? value
            .split(",")
            .map((part) => part.trim())
            .filter(Boolean)
        : [value];
    for (const item of values) {
      if (!options.includes(item)) options.push(item);
    }
  }

  function applyChipState(chip, field, value, display) {
    chip.dataset.chipValue = value || "";
    chip.textContent = display || value || "—";
    if (field === "status") {
      chip.classList.remove(
        "status-unplayed",
        "status-playing",
        "status-completed",
        "status-dropped",
        "chip-empty"
      );
      if (value) chip.classList.add(`status-${value}`);
      else chip.classList.add("chip-empty");
    } else {
      chip.classList.toggle("chip-empty", !value);
    }
  }

  function maybeRemoveRow(chip, data) {
    const row = chip.closest("tr");
    if (!row) return;
    const firstSegment = window.location.pathname.split("/").filter(Boolean)[0] || "";
    const currentList =
      firstSegment === "completed"
        ? "completed"
        : firstSegment === "backlog"
          ? "backlog"
          : "";
    let remove = false;
    if (data.field === "status" && data.list_name && currentList) {
      remove = data.list_name !== currentList;
    }
    if (data.field === "collection") {
      const collectionFilter = new URLSearchParams(window.location.search).get("collection");
      remove = Boolean(collectionFilter && data.value !== collectionFilter);
    }
    if (!remove) return;
    row.style.transition = "opacity 0.24s ease, transform 0.24s ease";
    row.style.opacity = "0";
    row.style.transform = "translateY(-6px)";
    window.setTimeout(() => row.remove(), 260);
  }

  async function updateChip(chip, value) {
    const field = chip.dataset.chipField;
    const url = chip.dataset.chipUrl;
    if (!field || !url) return;
    chip.classList.add("is-saving");
    chip.setAttribute("aria-busy", "true");
    hidePopover();
    try {
      const response = await fetch(url, {
        method: "POST",
        body: new URLSearchParams({
          field,
          value,
          return_to: currentReturnTo(),
        }),
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      if (!response.ok || !data || data.ok === false) {
        if (data && data.error === "duplicate-collection") {
          showToast("That game is already in this collection.");
        } else {
          showToast("Could not save that tag.");
        }
        return;
      }
      applyChipState(chip, data.field || field, data.value || "", data.display);
      rememberChipOption(chip, data.value || value);
      maybeRemoveRow(chip, data);
    } catch (error) {
      showToast("Could not save that tag.");
    } finally {
      chip.classList.remove("is-saving");
      chip.removeAttribute("aria-busy");
    }
  }

  function addMenuAction(label, handler, danger = false) {
    if (!menu) return;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    if (danger) button.classList.add("danger");
    button.addEventListener("click", () => {
      hideMenu();
      handler();
    });
    menu.appendChild(button);
  }

  function openDeleteModal(row) {
    if (!deleteModal || !deleteTitle || !deleteMessage || !deleteListButton) return;
    deleteRow = row;
    const title = row.dataset.title || "this item";
    const listLabel = row.dataset.list === "completed" ? "Completed" : "Backlog";
    deleteTitle.textContent = `Delete ${title}`;
    deleteMessage.textContent = `Remove "${title}" from ${listLabel} only, or delete it permanently from the database.`;
    deleteListButton.textContent = `Remove from ${listLabel}`;
    deleteModal.showModal();
  }

  function showMenu(x, y, row) {
    if (!menu) return;
    menu.innerHTML = "";
    const title = row.dataset.title || "this item";

    if (row.dataset.statusUrl) {
      if (row.dataset.list === "completed") {
        addMenuAction("Move to Backlog", () =>
          submitForm(row.dataset.statusUrl, { field: "status", value: "unplayed" })
        );
      } else {
        addMenuAction("Mark as complete", () =>
          submitForm(row.dataset.statusUrl, { field: "status", value: "completed" })
        );
        addMenuAction("Mark as dropped", () =>
          submitForm(row.dataset.statusUrl, { field: "status", value: "dropped" })
        );
      }
    }

    if (row.dataset.moveCartUrl) {
      addMenuAction("Move to Cart", () =>
        submitForm(row.dataset.moveCartUrl, { return_to: currentReturnTo() })
      );
    }

    if (row.dataset.editUrl) {
      addMenuAction("Edit", () => openModal(row.dataset.editUrl));
    }

    if (row.dataset.deleteUrl) {
      addMenuAction(
        "Delete",
        () => {
          if (row.dataset.entity === "game") {
            openDeleteModal(row);
            return;
          }
          const fullWipe = row.dataset.entity === "library" || row.dataset.entity === "purchase";
          const message = fullWipe
            ? `Delete "${title}" from the database? This removes it from all tabs.`
            : `Delete "${title}"?`;
          if (window.confirm(message)) {
            submitForm(row.dataset.deleteUrl, { return_to: currentReturnTo() });
          }
        },
        true
      );
    }

    menu.hidden = false;
    const rect = menu.getBoundingClientRect();
    const left = Math.max(8, Math.min(x, window.innerWidth - rect.width - 8));
    const top = Math.max(8, Math.min(y, window.innerHeight - rect.height - 8));
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
  }

  document.addEventListener("contextmenu", (event) => {
    const row = event.target.closest("[data-entity]");
    if (!row) return;
    event.preventDefault();
    hidePopover();
    showMenu(event.clientX, event.clientY, row);
  });

  document.addEventListener("click", (event) => {
    if (menu && !menu.hidden && !menu.contains(event.target)) hideMenu();
    if (
      popover &&
      !popover.hidden &&
      !popover.contains(event.target) &&
      !event.target.closest("[data-chip-field]")
    ) {
      hidePopover();
    }
  });

  document.addEventListener(
    "scroll",
    (event) => {
      if (popover && popover.contains(event.target)) return;
      if (menu && menu.contains(event.target)) return;
      hideMenu();
      hidePopover();
    },
    true
  );

  window.addEventListener("resize", () => {
    hideMenu();
    hidePopover();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    hideMenu();
    hidePopover();
    if (modal && modal.open) modal.close();
    if (deleteModal && deleteModal.open) deleteModal.close();
    if (statsModal && statsModal.open) statsModal.close();
  });

  async function openModal(url) {
    if (!modal || !modalBody) return;
    modalBody.innerHTML = '<p class="muted modal-loading">Loading…</p>';
    modal.showModal();
    try {
      const separator = url.includes("?") ? "&" : "?";
      const response = await fetch(`${url}${separator}modal=1`);
      modalBody.innerHTML = await response.text();
    } catch (error) {
      modalBody.innerHTML = '<p class="alert modal-loading">Could not load the edit form.</p>';
    }
  }

  if (modal) {
    modal.addEventListener("click", (event) => {
      if (event.target === modal) modal.close();
    });
    modal.addEventListener("close", () => {
      if (modalBody) modalBody.innerHTML = "";
    });
  }

  if (deleteModal) {
    deleteModal.addEventListener("click", (event) => {
      if (event.target === deleteModal) deleteModal.close();
    });
    deleteModal.addEventListener("close", () => {
      deleteRow = null;
    });
  }

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-close-modal]") && modal && modal.open) {
      modal.close();
    }
    if (event.target.closest("[data-close-delete]") && deleteModal && deleteModal.open) {
      deleteModal.close();
    }
    if (event.target.closest("[data-open-stats]") && statsModal && !statsModal.open) {
      statsModal.showModal();
    }
    if (event.target.closest("[data-close-stats]") && statsModal && statsModal.open) {
      statsModal.close();
    }
  });

  if (deleteListButton) {
    deleteListButton.addEventListener("click", () => {
      if (!deleteRow) return;
      const url = deleteRow.dataset.deleteUrl;
      deleteModal.close();
      submitForm(url, { return_to: currentReturnTo() });
    });
  }

  if (deleteFullButton) {
    deleteFullButton.addEventListener("click", () => {
      if (!deleteRow) return;
      const url = deleteRow.dataset.deleteFullUrl;
      deleteModal.close();
      submitForm(url, { return_to: currentReturnTo() });
    });
  }

  if (modalBody) {
    modalBody.addEventListener("submit", async (event) => {
      const form = event.target.closest("form.record-form");
      if (!form) return;
      event.preventDefault();
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
        });
        if (response.redirected) {
          window.location.href = response.url;
          return;
        }
        modalBody.innerHTML = await response.text();
      } catch (error) {
        modalBody.innerHTML = '<p class="alert modal-loading">Could not save the changes.</p>';
      }
    });
  }

  function addPopoverOption(value, label, selected) {
    if (!popover) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = `popover-option${selected ? " selected" : ""}`;
    button.textContent = label;
    button.addEventListener("click", () => {
      if (!activeChip) return;
      const chip = activeChip;
      if (chip.dataset.chipField === "systems") {
        const currentValues = (chip.dataset.chipValue || "")
          .split(",")
          .map((part) => part.trim())
          .filter(Boolean);
        const nextValues = currentValues.includes(value)
          ? currentValues.filter((part) => part !== value)
          : [...currentValues, value];
        updateChip(chip, nextValues.join(", "));
        return;
      }
      if (value === chip.dataset.chipValue) {
        hidePopover();
        return;
      }
      updateChip(chip, value);
    });
    popover.querySelector(".popover-list").appendChild(button);
  }

  function openPopover(chip) {
    if (!popover) return;
    activeChip = chip;

    const field = chip.dataset.chipField;
    const current = chip.dataset.chipValue || "";
    const options = chipOptions[chip.dataset.options] || [];
    const list = popover.querySelector(".popover-list");
    const currentValues = current
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);

    list.innerHTML = "";
    for (const option of options) {
      const label = field === "status" ? statusLabels[option] || option : option;
      const selected = field === "status" ? option === current : currentValues.includes(option);
      addPopoverOption(option, label, selected);
    }

    const addBox = popover.querySelector(".popover-add");
    const addToggle = popover.querySelector(".popover-add-toggle");
    const addInput = popover.querySelector(".popover-input");
    addBox.hidden = true;
    addInput.value = "";
    addToggle.hidden = chip.dataset.add !== "1";

    popover.hidden = false;
    const rect = chip.getBoundingClientRect();
    const popRect = popover.getBoundingClientRect();
    const left = Math.max(8, Math.min(rect.left, window.innerWidth - popRect.width - 8));
    const spaceBelow = window.innerHeight - rect.bottom;
    const top =
      spaceBelow > popRect.height + 12
        ? rect.bottom + 6
        : Math.max(8, rect.top - popRect.height - 6);
    popover.style.left = `${left}px`;
    popover.style.top = `${top}px`;
  }

  function saveNewChipValue() {
    if (!activeChip || !popover) return;
    const input = popover.querySelector(".popover-input");
    const value = input.value.trim();
    if (!value) return;
    if (activeChip.dataset.chipField === "systems") {
      const currentValues = (activeChip.dataset.chipValue || "")
        .split(",")
        .map((part) => part.trim())
        .filter(Boolean);
      if (!currentValues.includes(value)) currentValues.push(value);
      updateChip(activeChip, currentValues.join(", "));
      return;
    }
    updateChip(activeChip, value);
  }

  document.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-chip-field]");
    if (chip) {
      event.preventDefault();
      event.stopPropagation();
      hideMenu();
      if (activeChip === chip && popover && !popover.hidden) {
        hidePopover();
        return;
      }
      openPopover(chip);
      return;
    }

    if (!popover || popover.hidden) return;

    if (event.target.closest(".popover-add-toggle")) {
      const addBox = popover.querySelector(".popover-add");
      addBox.hidden = !addBox.hidden;
      if (!addBox.hidden) popover.querySelector(".popover-input").focus();
      return;
    }

    if (event.target.closest(".popover-add-save")) {
      saveNewChipValue();
    }
  });

  if (popover) {
    const addInput = popover.querySelector(".popover-input");
    if (addInput) {
      addInput.addEventListener("keydown", (event) => {
        if (event.key !== "Enter") return;
        event.preventDefault();
        saveNewChipValue();
      });
    }
  }

  let popoverTypeBuffer = "";
  let popoverTypeTimer = null;

  document.addEventListener("keydown", (event) => {
    if (!popover || popover.hidden) return;
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
    const active = document.activeElement;
    if (active && active.matches("input, textarea, select, [contenteditable='true']")) return;
    if (event.key.length !== 1 || event.key === " " || event.isComposing) return;
    const char = event.key.toLowerCase();
    popoverTypeBuffer += char;
    window.clearTimeout(popoverTypeTimer);
    popoverTypeTimer = window.setTimeout(() => {
      popoverTypeBuffer = "";
    }, 700);
    const options = Array.from(popover.querySelectorAll(".popover-option"));
    let match = options.find((option) =>
      option.textContent.trim().toLowerCase().startsWith(popoverTypeBuffer)
    );
    if (!match) {
      popoverTypeBuffer = char;
      match = options.find((option) =>
        option.textContent.trim().toLowerCase().startsWith(char)
      );
    }
    if (match) {
      match.focus({ preventScroll: true });
      match.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
    event.preventDefault();
  });

  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key.length !== 1 || event.key === " " || event.isComposing) return;
    const active = document.activeElement;
    if (active) {
      if (active.matches("input, textarea, select, [contenteditable='true']")) return;
      if (active.closest("input, textarea, select, [contenteditable='true']")) return;
    }
    if (document.querySelector("dialog[open]")) return;
    if (popover && !popover.hidden) return;
    const searchInput = document.querySelector("input[data-live-search]");
    if (!searchInput) return;
    event.preventDefault();
    const end = searchInput.value.length;
    searchInput.focus();
    searchInput.value += event.key;
    searchInput.setSelectionRange(end + event.key.length, end + event.key.length);
    searchInput.dispatchEvent(new Event("input", { bubbles: true }));
  });

  const statusChoices = {
    backlog: [
      ["unplayed", "Unplayed"],
      ["playing", "In progress"],
    ],
    completed: [
      ["completed", "Completed"],
      ["dropped", "Dropped"],
    ],
  };

  function syncStatusOptions(form) {
    if (!form) return;
    const list = form.querySelector('select[name="list_name"]');
    const status = form.querySelector('select[name="status"]');
    if (!list || !status) return;
    const choices = statusChoices[list.value] || [];
    const current = status.value;
    status.innerHTML = "";
    for (const [value, label] of choices) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      if (value === current) option.selected = true;
      status.appendChild(option);
    }
    if (choices.length && !choices.some(([value]) => value === current)) {
      status.value = choices[0][0];
    }
  }

  document.addEventListener("change", (event) => {
    if (event.target.matches('select[name="list_name"]')) {
      syncStatusOptions(event.target.closest("form"));
    }
  });

  document.addEventListener("click", (event) => {
    const addLink = event.target.closest("[data-add-modal]");
    if (!addLink) return;
    event.preventDefault();
    openModal(addLink.getAttribute("href"));
  });

  const cartSummary = document.querySelector("[data-cart-summary]");
  if (cartSummary) {
    const budgetInput = cartSummary.querySelector("[data-budget-input]");
    const difference = cartSummary.querySelector("[data-cart-difference]");
    const total = Number.parseFloat(cartSummary.dataset.cartTotal || "0") || 0;
    if (budgetInput && difference) {
      const updateDifference = () => {
        const budget = Number.parseFloat(budgetInput.value) || 0;
        const value = budget - total;
        difference.textContent = `€${value.toLocaleString("en-US", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })}`;
        difference.classList.toggle("negative", value < 0);
      };
      budgetInput.addEventListener("input", updateDifference);
    }
  }

  const liveSearch = document.querySelector("input[data-live-search]");
  if (liveSearch) {
    let searchTimer = null;
    const searchBox = document.createElement("div");
    searchBox.className = "search-box";
    liveSearch.parentNode.insertBefore(searchBox, liveSearch);
    searchBox.appendChild(liveSearch);

    const clearButton = document.createElement("button");
    clearButton.type = "button";
    clearButton.className = "search-clear";
    clearButton.setAttribute("aria-label", "Clear search");
    clearButton.setAttribute("title", "Clear search");
    clearButton.textContent = "×";
    searchBox.appendChild(clearButton);

    const updateClearButton = () => {
      clearButton.hidden = !liveSearch.value;
    };
    clearButton.addEventListener("click", () => {
      if (!liveSearch.value) return;
      liveSearch.value = "";
      updateClearButton();
      liveSearch.focus();
      liveSearch.dispatchEvent(new Event("input", { bubbles: true }));
    });
    updateClearButton();

    const applySearch = () => {
      flagSkipWipe();
      const url = new URL(window.location.href);
      const value = liveSearch.value.trim();
      if (value) url.searchParams.set("q", value);
      else url.searchParams.delete("q");
      window.location.href = url.toString();
    };
    liveSearch.addEventListener("input", () => {
      updateClearButton();
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(applySearch, 300);
    });
    liveSearch.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      window.clearTimeout(searchTimer);
      applySearch();
    });
    if (liveSearch.value) {
      liveSearch.focus();
      const end = liveSearch.value.length;
      liveSearch.setSelectionRange(end, end);
    }
  }

  document.querySelectorAll("select[data-auto-filter]").forEach((select) => {
    select.addEventListener("change", () => {
      flagDownWipe();
      const url = new URL(window.location.href);
      const param = select.dataset.autoFilter;
      if (select.value) url.searchParams.set(param, select.value);
      else url.searchParams.delete(param);
      window.location.href = url.toString();
    });
  });

  if (statsModal) {
    const totalSpent = Number.parseFloat(statsModal.dataset.totalSpent || "0") || 0;
    const highestInput = statsModal.querySelector('[data-stat-input="highest"]');
    const savedValue = statsModal.querySelector("[data-stat-saved]");
    const percentValue = statsModal.querySelector("[data-stat-percent]");
    const money = (value) =>
      `€${value.toLocaleString("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })}`;

    if (highestInput && savedValue && percentValue) {
      const updateSavings = () => {
        const highest = Number.parseFloat(highestInput.value) || 0;
        const saved = highest - totalSpent;
        const negative = saved < 0;
        savedValue.textContent = money(saved);
        percentValue.textContent = `${Math.round(
          highest > 0 ? (saved / highest) * 100 : 0
        )}%`;
        savedValue.classList.toggle("stat-negative", negative);
        savedValue.classList.toggle("stat-positive", !negative);
        percentValue.classList.toggle("stat-negative", negative);
        percentValue.classList.toggle("stat-positive", !negative);
      };
      highestInput.addEventListener("input", updateSavings);
      updateSavings();
    }

    statsModal.addEventListener("click", (event) => {
      if (event.target === statsModal) statsModal.close();
    });

    if (statsModal.dataset.openOnLoad === "1") {
      statsModal.showModal();
      const url = new URL(window.location.href);
      if (url.searchParams.has("stats")) {
        url.searchParams.delete("stats");
        window.history.replaceState({}, "", url);
      }
    }
  }

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduceMotion && "IntersectionObserver" in window) {
    const rowObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          entry.target.classList.add("is-visible");
          rowObserver.unobserve(entry.target);
        }
      },
      { threshold: 0.08, rootMargin: "0px 0px -32px 0px" }
    );

    document.querySelectorAll(".table-wrap tbody tr").forEach((row, index) => {
      row.classList.add("row-reveal");
      row.style.setProperty("--row-delay", `${Math.min(index % 8, 7) * 25}ms`);
      rowObserver.observe(row);
    });
  }
})();
