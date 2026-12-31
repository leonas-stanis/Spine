(() => {
  const menu = document.getElementById("context-menu");
  const modal = document.getElementById("edit-modal");
  const modalBody = modal ? modal.querySelector(".modal-body") : null;
  const deleteModal = document.getElementById("delete-modal");
  const statsModal = document.getElementById("stats-modal");
  const listStatsModal = document.getElementById("list-stats-modal");
  const detailModal = document.getElementById("detail-modal");
  const ratingModal = document.getElementById("rating-modal");
  const artModal = document.getElementById("art-modal");
  const selectToggle = document.querySelector("[data-select-toggle]");
  const bulkBar = document.querySelector("[data-bulk-bar]");
  let selectMode = false;
  const detailModalBody = detailModal ? detailModal.querySelector(".modal-body") : null;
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
  let detailRequestId = 0;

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

  function dismissAlert(alert) {
    if (!alert.isConnected || alert.classList.contains("is-dismissing")) return;
    alert.classList.add("is-dismissing");
    window.setTimeout(() => alert.remove(), 200);
  }

  function setupDismissableAlerts() {
    document.querySelectorAll(".alert.is-success").forEach((alert) => {
      if (alert.dataset.dismissable) return;
      alert.dataset.dismissable = "true";
      alert.style.setProperty("--alert-duration", "8000ms");
      const closeButton = document.createElement("button");
      closeButton.type = "button";
      closeButton.className = "alert-close";
      closeButton.setAttribute("aria-label", "Dismiss notification");
      closeButton.innerHTML = "&times;";
      closeButton.addEventListener("click", () => dismissAlert(alert));
      alert.appendChild(closeButton);
      const progress = document.createElement("div");
      progress.className = "alert-progress";
      progress.setAttribute("aria-hidden", "true");
      progress.addEventListener("animationend", () => dismissAlert(alert));
      alert.appendChild(progress);
    });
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

  function syncRatingWidget(widget, numeric) {
    if (!widget) return;
    const value = Number(numeric) || 0;
    widget.querySelectorAll("[data-rating-star]").forEach((star) => {
      const starValue = Number(star.dataset.ratingStar);
      const active = Math.abs(starValue - value) < 0.001;
      star.setAttribute("aria-pressed", active ? "true" : "false");
    });
    widget.querySelectorAll(".star-slot").forEach((slot, index) => {
      const n = index + 1;
      let width = 0;
      if (value >= n) width = 100;
      else if (value >= n - 0.5) width = 50;
      const fill = slot.querySelector(".star-fill");
      if (fill) fill.style.width = `${width}%`;
    });
  }

  function ensureStarSlots(widget) {
    if (!widget || widget.querySelector(".star-slot")) return;
    for (let n = 1; n <= 5; n += 1) {
      const left = n - 0.5;
      const right = n;
      const slot = document.createElement("span");
      slot.className = "star-slot";
      const glyph = document.createElement("span");
      glyph.className = "star-glyph";
      glyph.setAttribute("aria-hidden", "true");
      glyph.textContent = "★";
      const fill = document.createElement("span");
      fill.className = "star-fill";
      fill.setAttribute("aria-hidden", "true");
      fill.textContent = "★";
      const leftButton = document.createElement("button");
      leftButton.type = "button";
      leftButton.className = "star-half star-half-left";
      leftButton.dataset.ratingStar = String(left);
      leftButton.setAttribute("aria-label", `Rate ${left} out of 5`);
      leftButton.setAttribute("aria-pressed", "false");
      const rightButton = document.createElement("button");
      rightButton.type = "button";
      rightButton.className = "star-half star-half-right";
      rightButton.dataset.ratingStar = String(right);
      rightButton.setAttribute("aria-label", `Rate ${right} out of 5`);
      rightButton.setAttribute("aria-pressed", "false");
      slot.append(glyph, fill, leftButton, rightButton);
      widget.append(slot);
    }
    syncRatingWidget(widget, Number(widget.dataset.ratingValue || 0));
  }

  function updateRatingEverywhere(gameId, next) {
    if (!gameId) return;
    document
      .querySelectorAll(`[data-rating-widget][data-rating-game="${gameId}"]`)
      .forEach((widget) => {
        widget.dataset.ratingValue = next;
        syncRatingWidget(widget, Number(next) || 0);
      });
    document
      .querySelectorAll(`[data-detail-url$="/games/${gameId}"]`)
      .forEach((row) => {
        row.dataset.rating = next;
      });
  }

  function openRatingModal(row) {
    if (!ratingModal) return;
    const widget = ratingModal.querySelector("[data-rating-widget]");
    const titleEl = ratingModal.querySelector("[data-rating-modal-title]");
    if (!widget || !row.dataset.statusUrl) return;
    const match = /\/games\/(\d+)/.exec(
      row.dataset.detailUrl || row.dataset.statusUrl || ""
    );
    const gameId = match ? match[1] : "";
    widget.dataset.ratingUrl = row.dataset.statusUrl;
    widget.dataset.ratingGame = gameId;
    widget.dataset.ratingValue = row.dataset.rating || "";
    if (titleEl) {
      titleEl.textContent = `Rate "${row.dataset.title || "game"}"`;
    }
    ensureStarSlots(widget);
    syncRatingWidget(widget, Number(row.dataset.rating || 0));
    ratingModal.showModal();
  }

  async function saveRating(widget, value) {
    const url = widget.dataset.ratingUrl;
    if (!url) return;
    widget.classList.add("is-saving");
    widget.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(url, {
        method: "POST",
        body: new URLSearchParams({
          field: "rating",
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
        throw new Error("rating failed");
      }
      const next = data.value || "";
      widget.dataset.ratingValue = next;
      const gameId = widget.dataset.ratingGame || "";
      if (gameId) {
        updateRatingEverywhere(gameId, next);
      } else {
        syncRatingWidget(widget, Number(next) || 0);
        const ratingRow = widget.closest("[data-rating]");
        if (ratingRow) ratingRow.dataset.rating = next;
      }
    } catch (error) {
      showToast("Could not save rating.");
    } finally {
      widget.classList.remove("is-saving");
      widget.removeAttribute("aria-busy");
    }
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

    if (selectMode || row.classList.contains("is-selected")) {
      if (selectMode && !row.classList.contains("is-selected")) {
        clearSelection();
        setRowSelected(row, true);
        updateBulkBar();
      }
      const count = selectedRows().length;
      const variant = bulkBar ? bulkBar.dataset.bulkVariant : "";
      addMenuAction(`Delete ${count} selected`, () => runBulk("delete"), true);
      if (variant === "backlog") {
        addMenuAction("Move selected to Completed", () =>
          runBulk("status", "completed")
        );
        addMenuAction("Mark selected as Dropped", () =>
          runBulk("status", "dropped")
        );
      } else if (variant === "completed") {
        addMenuAction("Move selected to Backlog", () =>
          runBulk("status", "unplayed")
        );
      } else if (variant === "wishlist") {
        addMenuAction("Add selected to Cart", () =>
          runBulk("move_cart")
        );
        addMenuAction("Move selected to Waitlist", () =>
          runBulk("waitlist")
        );
      } else if (variant === "library") {
        addMenuAction("Change collection…", () => {
          const value = window.prompt("Collection for selected games:");
          if (value && value.trim()) runBulk("collection", value.trim());
        });
        addMenuAction("Change system…", () => {
          const value = window.prompt("System for selected games:");
          if (value && value.trim()) runBulk("system", value.trim());
        });
      }
      menu.hidden = false;
      positionMenu(x, y);
      return;
    }

    const title = row.dataset.title || "this item";

    if (row.dataset.statusUrl) {
      if (row.dataset.entity === "library") {
        addMenuAction("Add to Backlog", () =>
          submitForm(row.dataset.statusUrl, {
            field: "status",
            value: "unplayed",
            return_to: currentReturnTo(),
          })
        );
        addMenuAction("Add to Completed", () =>
          submitForm(row.dataset.statusUrl, {
            field: "status",
            value: "completed",
            return_to: currentReturnTo(),
          })
        );
        addMenuAction("Mark as Dropped", () =>
          submitForm(row.dataset.statusUrl, {
            field: "status",
            value: "dropped",
            return_to: currentReturnTo(),
          })
        );
      } else if (row.dataset.list === "completed") {
        addMenuAction("Set rating…", () => openRatingModal(row));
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
      addMenuAction("Add to Cart", () =>
        submitForm(row.dataset.moveCartUrl, { return_to: currentReturnTo() })
      );
    }

    if (row.dataset.waitlistUrl) {
      addMenuAction("Move to Waitlist", () =>
        submitForm(row.dataset.waitlistUrl)
      );
    }

    let coverBase = row.dataset.coverBase || "";
    if (!coverBase && row.dataset.detailUrl) {
      const coverMatch = /\/games\/(\d+)/.exec(row.dataset.detailUrl);
      if (coverMatch) coverBase = `/games/${coverMatch[1]}`;
    }
    if (coverBase) {
      addMenuAction("Search SteamGridDB…", () =>
        openCoverArt(coverBase, title, "sgdb")
      );
      addMenuAction("Pull IGDB cover", () =>
        openCoverArt(coverBase, title, "igdb")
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
    positionMenu(x, y);
  }

  function positionMenu(x, y) {
    const rect = menu.getBoundingClientRect();
    const left = Math.max(8, Math.min(x, window.innerWidth - rect.width - 8));
    const top = Math.max(8, Math.min(y, window.innerHeight - rect.height - 8));
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
  }

  function setRowSelected(row, selected) {
    row.classList.toggle("is-selected", selected);
    const button = row.querySelector("[data-capsule-select]");
    if (button) {
      button.setAttribute("aria-pressed", selected ? "true" : "false");
    }
    const checkbox = row.querySelector("[data-row-select]");
    if (checkbox) checkbox.checked = selected;
  }

  function selectedRows() {
    return Array.from(document.querySelectorAll("[data-bulk-id].is-selected"));
  }

  function syncSelectAll() {
    const rows = document.querySelectorAll("[data-bulk-id]");
    const selected = selectedRows().length;
    document.querySelectorAll("[data-select-all]").forEach((checkbox) => {
      checkbox.checked = rows.length > 0 && selected === rows.length;
      checkbox.indeterminate = selected > 0 && selected < rows.length;
    });
  }

  function updateBulkBar() {
    if (!bulkBar) return;
    const rows = selectedRows();
    const count = rows.length;
    bulkBar.hidden = !(selectMode || count > 0);
    const label = bulkBar.querySelector("[data-bulk-count]");
    if (label) label.textContent = String(count);
    const totalLabel = bulkBar.querySelector("[data-bulk-total]");
    if (totalLabel) {
      const variant = bulkBar.dataset.bulkVariant || "";
      if ((variant === "wishlist" || variant === "cart") && count > 0) {
        const total = rows.reduce((sum, row) => {
          const price = Number.parseFloat(row.dataset.price || "");
          return sum + (Number.isFinite(price) ? price : 0);
        }, 0);
        totalLabel.hidden = false;
        totalLabel.textContent = `Total: €${total.toLocaleString("en-US", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })}`;
      } else {
        totalLabel.hidden = true;
        totalLabel.textContent = "";
      }
    }
    bulkBar
      .querySelectorAll("[data-bulk-action], [data-bulk-select]")
      .forEach((control) => {
        control.disabled = count === 0;
      });
    syncSelectAll();
  }

  function clearSelection() {
    document.querySelectorAll("[data-bulk-id].is-selected").forEach((row) => {
      setRowSelected(row, false);
    });
    updateBulkBar();
  }

  function setSelectMode(enabled) {
    selectMode = enabled;
    document.documentElement.classList.toggle("select-mode", enabled);
    if (selectToggle) {
      selectToggle.classList.toggle("active", enabled);
      selectToggle.setAttribute("aria-pressed", enabled ? "true" : "false");
      selectToggle.textContent = enabled ? "Done" : "Select";
    }
    if (!enabled) clearSelection();
    updateBulkBar();
  }

  async function runBulk(action, value = "") {
    const rows = selectedRows();
    if (!rows.length || !bulkBar) return;
    if (action === "delete") {
      const entity = bulkBar.dataset.bulkEntity || "";
      const noun = rows.length === 1 ? "item" : "items";
      let message = `Delete ${rows.length} selected ${noun}?`;
      if (entity === "cart") {
        message = `Remove ${rows.length} selected ${noun} from the cart?`;
      } else if (entity === "wishlist") {
        message = `Delete ${rows.length} selected wishlist ${noun}?`;
      } else {
        message = `Delete ${rows.length} selected ${noun}? This removes them from all tabs.`;
      }
      if (!window.confirm(message)) return;
    }
    const params = new URLSearchParams({
      entity: bulkBar.dataset.bulkEntity || "",
      action,
    });
    rows.forEach((row) => params.append("ids", row.dataset.bulkId || ""));
    if (value) params.set("value", value);
    bulkBar.classList.add("is-busy");
    try {
      const response = await fetch("/bulk", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: params,
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data || !data.ok) throw new Error("Bulk failed");
      window.location.reload();
    } catch (error) {
      bulkBar.classList.remove("is-busy");
      showToast("Could not apply the bulk action.");
    }
  }

  document.addEventListener(
    "click",
    (event) => {
      if (!selectMode) return;
      if (event.target.closest("[data-select-toggle], [data-bulk-bar]")) return;
      const row = event.target.closest("[data-entity][data-bulk-id]");
      if (!row) return;
      if (
        event.target.closest(
          "button, input, select, textarea, label, [data-chip-field]"
        )
      ) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      setRowSelected(row, !row.classList.contains("is-selected"));
      updateBulkBar();
    },
    true
  );

  document.addEventListener("mouseover", (event) => {
    const star = event.target.closest("[data-rating-star]");
    if (!star) return;
    const widget = star.closest("[data-rating-widget]");
    if (!widget || widget.classList.contains("is-saving")) return;
    widget.classList.add("is-previewing");
    widget.querySelectorAll(".star-slot.is-hovered").forEach((slot) => {
      slot.classList.remove("is-hovered");
    });
    const slot = star.closest(".star-slot");
    if (slot) slot.classList.add("is-hovered");
    syncRatingWidget(widget, Number(star.dataset.ratingStar || 0));
  });

  document.addEventListener("mouseout", (event) => {
    const star = event.target.closest("[data-rating-star]");
    if (!star) return;
    const widget = star.closest("[data-rating-widget]");
    if (!widget) return;
    const related = event.relatedTarget;
    if (related && widget.contains(related)) return;
    widget.classList.remove("is-previewing");
    widget.querySelectorAll(".star-slot.is-hovered").forEach((slot) => {
      slot.classList.remove("is-hovered");
    });
    syncRatingWidget(widget, Number(widget.dataset.ratingValue || 0));
  });

  document.addEventListener("click", (event) => {
    const ratingStar = event.target.closest("[data-rating-star]");
    if (ratingStar) {
      event.preventDefault();
      const widget = ratingStar.closest("[data-rating-widget]");
      if (!widget || widget.classList.contains("is-saving")) return;
      const selected = ratingStar.dataset.ratingStar || "";
      const current = Number(widget.dataset.ratingValue || 0);
      const numeric = Number(selected);
      saveRating(
        widget,
        Math.abs(current - numeric) < 0.001 ? "" : selected
      );
      return;
    }

    const capsuleSelect = event.target.closest("[data-capsule-select]");
    if (capsuleSelect) {
      event.preventDefault();
      const row = capsuleSelect.closest("[data-bulk-id]");
      if (row) {
        setRowSelected(row, !row.classList.contains("is-selected"));
        updateBulkBar();
      }
      return;
    }

    const toggle = event.target.closest("[data-select-toggle]");
    if (toggle) {
      setSelectMode(!selectMode);
      return;
    }
    if (!bulkBar) return;
    if (event.target.closest("[data-bulk-exit]")) {
      setSelectMode(false);
      return;
    }
    if (event.target.closest("[data-bulk-clear]")) {
      clearSelection();
      return;
    }
    if (event.target.closest("[data-bulk-select-all]")) {
      document.querySelectorAll("[data-bulk-id]").forEach((row) => {
        setRowSelected(row, true);
      });
      updateBulkBar();
      return;
    }
    const actionButton = event.target.closest("[data-bulk-action]");
    if (actionButton) {
      let value = actionButton.dataset.bulkValue || "";
      if (actionButton.dataset.bulkValueFrom) {
        const select = bulkBar.querySelector(
          `[data-bulk-select="${actionButton.dataset.bulkValueFrom}"]`
        );
        value = select ? select.value : "";
        if (!value) {
          showToast("Choose a value first.");
          return;
        }
      }
      runBulk(actionButton.dataset.bulkAction, value);
    }
  });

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
    if (listStatsModal && listStatsModal.open) listStatsModal.close();
    if (detailModal && detailModal.open) detailModal.close();
    if (artModal && artModal.open) artModal.close();
  });

  async function openModal(url) {
    if (!modal || !modalBody) return;
    modalBody.innerHTML = '<p class="muted modal-loading">Loading…</p>';
    modal.showModal();
    try {
      const separator = url.includes("?") ? "&" : "?";
      const response = await fetch(`${url}${separator}modal=1`);
      modalBody.innerHTML = await response.text();
      const firstField = modalBody.querySelector(
        "select, input:not([type='hidden']), textarea"
      );
      if (firstField) firstField.focus({ preventScroll: true });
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

  function detailModalSkeleton() {
    return `
      <div class="modal-head">
        <span class="skeleton detail-skeleton-title"></span>
        <button type="button" class="modal-close" data-close-detail aria-label="Close">×</button>
      </div>
      <div class="detail-modal-body detail-skeleton">
        <div class="detail-skeleton-meta">
          <span class="skeleton detail-skeleton-pill"></span>
          <span class="skeleton detail-skeleton-pill"></span>
          <span class="skeleton detail-skeleton-pill"></span>
          <span class="skeleton detail-skeleton-pill detail-skeleton-pill-wide"></span>
        </div>
        <div class="detail-skeleton-layout">
          <span class="skeleton detail-skeleton-cover"></span>
          <div class="detail-skeleton-info">
            <span class="skeleton detail-skeleton-line detail-skeleton-heading"></span>
            <span class="skeleton detail-skeleton-line"></span>
            <span class="skeleton detail-skeleton-line"></span>
            <span class="skeleton detail-skeleton-line detail-skeleton-line-short"></span>
            <span class="skeleton detail-skeleton-divider"></span>
            <div class="detail-skeleton-facts">
              <span class="skeleton detail-skeleton-fact"></span>
              <span class="skeleton detail-skeleton-fact"></span>
              <span class="skeleton detail-skeleton-fact"></span>
              <span class="skeleton detail-skeleton-fact"></span>
            </div>
          </div>
        </div>
        <div class="detail-skeleton-review">
          <span class="skeleton detail-skeleton-line detail-skeleton-line-short"></span>
          <span class="skeleton detail-skeleton-review-box"></span>
        </div>
      </div>
    `;
  }

  async function openDetailModal(url) {
    if (!detailModal || !detailModalBody) return;
    detailRequestId += 1;
    const requestId = detailRequestId;
    detailModalBody.innerHTML = detailModalSkeleton();
    detailModal.showModal();
    try {
      const separator = url.includes("?") ? "&" : "?";
      const response = await fetch(`${url}${separator}modal=1`, {
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      if (!response.ok) throw new Error("Could not load the game.");
      const html = await response.text();
      if (requestId !== detailRequestId || !detailModal.open) return;
      detailModalBody.innerHTML = html;
    } catch (error) {
      if (requestId !== detailRequestId || !detailModal.open) return;
      detailModalBody.innerHTML =
        '<p class="alert modal-loading">Could not load the game details.</p>';
    }
  }

  if (detailModal) {
    detailModal.addEventListener("click", (event) => {
      if (event.target === detailModal) detailModal.close();
    });
    detailModal.addEventListener("close", () => {
      detailRequestId += 1;
      if (detailModalBody) detailModalBody.innerHTML = "";
    });
    detailModal.addEventListener("submit", async (event) => {
      const form = event.target.closest("form[data-game-detail-form]");
      if (!form) return;
      event.preventDefault();
      const submit = form.querySelector('button[type="submit"]');
      if (submit) submit.disabled = true;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (response.redirected) {
          window.location.href = response.url;
          return;
        }
        if (!response.ok) throw new Error("Could not save changes.");
        if (form.hasAttribute("data-close-on-save")) {
          if (detailModal.open) detailModal.close();
          return;
        }
        const html = await response.text();
        if (detailModal.open && detailModalBody) {
          detailModalBody.innerHTML = html;
        } else if (submit) {
          submit.disabled = false;
        }
      } catch (error) {
        if (submit) submit.disabled = false;
        showToast("Could not save changes.");
      }
    });
  }

  if (ratingModal) {
    ratingModal.addEventListener("click", (event) => {
      if (event.target === ratingModal) ratingModal.close();
    });
  }

  if (artModal) {
    artModal.addEventListener("click", (event) => {
      if (event.target === artModal) artModal.close();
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
    const coverArtButton = event.target.closest("[data-cover-art]");
    if (coverArtButton) {
      event.preventDefault();
      openCoverArt(
        coverArtButton.dataset.coverArtBase || "",
        coverArtButton.dataset.coverArtTitle || "",
        coverArtButton.dataset.coverArtMode || "sgdb"
      );
      return;
    }
    if (event.target.closest("[data-close-rating]") && ratingModal && ratingModal.open) {
      ratingModal.close();
    }
    if (event.target.closest("[data-rating-modal-clear]") && ratingModal && ratingModal.open) {
      const widget = ratingModal.querySelector("[data-rating-widget]");
      if (widget && widget.dataset.ratingUrl) saveRating(widget, "");
      return;
    }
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
    if (
      event.target.closest("[data-open-list-stats]") &&
      listStatsModal &&
      !listStatsModal.open
    ) {
      listStatsModal.showModal();
    }
    if (
      event.target.closest("[data-close-list-stats]") &&
      listStatsModal &&
      listStatsModal.open
    ) {
      listStatsModal.close();
    }
    if (event.target.closest("[data-close-detail]") && detailModal && detailModal.open) {
      detailModal.close();
    }
    if (event.target.closest("[data-close-art]") && artModal && artModal.open) {
      artModal.close();
    }
    const detailLink = event.target.closest("a[data-game-detail]");
    if (
      detailLink &&
      detailModal &&
      event.button === 0 &&
      !event.metaKey &&
      !event.ctrlKey &&
      !event.shiftKey &&
      !event.altKey
    ) {
      event.preventDefault();
      hideMenu();
      hidePopover();
      openDetailModal(detailLink.getAttribute("href"));
      return;
    }

    const detailRow = event.target.closest("[data-detail-url]");
    if (
      detailRow &&
      detailModal &&
      event.button === 0 &&
      !event.metaKey &&
      !event.ctrlKey &&
      !event.shiftKey &&
      !event.altKey &&
      !event.target.closest("a, button, input, select, textarea, label, [data-chip-field]")
    ) {
      event.preventDefault();
      hideMenu();
      hidePopover();
      openDetailModal(detailRow.dataset.detailUrl);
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

  function syncTitleQueue(form) {
    const list = form.querySelector("[data-title-queue]");
    const hidden = form.querySelector('textarea[name="titles"]');
    if (!list || !hidden) return [];
    const titles = Array.from(list.querySelectorAll("li > span"))
      .map((item) => item.textContent.trim())
      .filter(Boolean);
    hidden.value = titles.join("\n");
    const count = form.querySelector("[data-queue-count]");
    if (count) count.textContent = String(titles.length);
    const empty = form.querySelector("[data-queue-empty]");
    if (titles.length && empty) empty.hidden = true;
    return titles;
  }

  function addQueuedTitle(form, value) {
    const title = value.trim();
    const list = form.querySelector("[data-title-queue]");
    if (!title || !list) return false;
    const item = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = title;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "clear";
    remove.dataset.queueRemove = "";
    remove.setAttribute("aria-label", `Remove ${title}`);
    remove.textContent = "×";
    item.append(label, remove);
    list.append(item);
    syncTitleQueue(form);
    return true;
  }

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target.closest("form[data-title-queue-form]");
      if (!form) return;
      const input = form.querySelector("[data-queue-input]");
      if (input && input.value.trim()) {
        addQueuedTitle(form, input.value);
        input.value = "";
      }
      const titles = syncTitleQueue(form);
      if (titles.length) return;
      event.preventDefault();
      event.stopPropagation();
      const empty = form.querySelector("[data-queue-empty]");
      if (empty) empty.hidden = false;
      if (input) input.focus();
    },
    true
  );

  document.addEventListener("click", (event) => {
    const addButton = event.target.closest("[data-queue-add]");
    if (addButton) {
      const form = addButton.closest("[data-title-queue-form]");
      const input = form ? form.querySelector("[data-queue-input]") : null;
      if (form && input) {
        addQueuedTitle(form, input.value);
        input.value = "";
        input.focus();
      }
      return;
    }

    const removeButton = event.target.closest("[data-queue-remove]");
    if (removeButton) {
      const form = removeButton.closest("[data-title-queue-form]");
      const item = removeButton.closest("li");
      if (item) item.remove();
      if (form) syncTitleQueue(form);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    const input = event.target.closest("[data-queue-input]");
    if (!input) return;
    event.preventDefault();
    const form = input.closest("[data-title-queue-form]");
    if (!form) return;
    addQueuedTitle(form, input.value);
    input.value = "";
  });

  function cartQueueEntryData(form) {
    const list = form.querySelector("[data-cart-queue]");
    if (!list) return [];
    return [...list.querySelectorAll("[data-cart-queue-item]")].map((item) => ({
      title: item.dataset.title || "",
      price: item.dataset.price || "",
      platform: item.dataset.platform || "",
    }));
  }

  function syncCartQueue(form) {
    if (!form) return;
    const items = cartQueueEntryData(form);
    const hidden = form.querySelector("[data-cart-queue-items]");
    if (hidden) hidden.value = JSON.stringify(items);
    const count = form.querySelector("[data-cart-queue-count]");
    if (count) count.textContent = String(items.length);
    const total = items.reduce((sum, item) => {
      const value = Number.parseFloat(item.price);
      return sum + (Number.isFinite(value) ? value : 0);
    }, 0);
    const totalEl = form.querySelector("[data-cart-queue-total]");
    if (totalEl) totalEl.textContent = `€${total.toFixed(2)}`;
    const submit = form.querySelector("[data-cart-queue-submit]");
    if (submit) {
      submit.textContent = `Add ${items.length} item${
        items.length === 1 ? "" : "s"
      } to cart`;
      submit.disabled = items.length === 0;
    }
    const empty = form.querySelector("[data-cart-queue-empty]");
    if (empty) empty.hidden = items.length > 0;
  }

  function addCartQueueItem(form) {
    if (!form) return false;
    const titleInput = form.querySelector("[data-cart-entry-title]");
    const priceInput = form.querySelector("[data-cart-entry-price]");
    const platformInput = form.querySelector("[data-cart-entry-platform]");
    const list = form.querySelector("[data-cart-queue]");
    const title = (titleInput?.value || "").trim();
    if (!title || !list) {
      titleInput?.focus();
      return false;
    }
    const price = (priceInput?.value || "").trim();
    if (price) {
      const parsed = Number.parseFloat(price);
      if (!Number.isFinite(parsed) || parsed < 0) {
        priceInput?.focus();
        return false;
      }
    }
    const platform = platformInput?.value || "";
    const item = document.createElement("li");
    item.dataset.cartQueueItem = "";
    item.dataset.title = title;
    item.dataset.price = price;
    item.dataset.platform = platform;

    const main = document.createElement("div");
    main.className = "cart-queue-main";
    const titleEl = document.createElement("span");
    titleEl.className = "cart-queue-title";
    titleEl.textContent = title;
    const meta = document.createElement("span");
    meta.className = "cart-queue-meta";
    const priceLabel = price
      ? `€${Number.parseFloat(price).toFixed(2)}`
      : "No price";
    meta.textContent = platform ? `${priceLabel} · ${platform}` : priceLabel;
    main.append(titleEl, meta);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "clear";
    remove.dataset.cartQueueRemove = "";
    remove.setAttribute("aria-label", `Remove ${title}`);
    remove.textContent = "×";
    item.append(main, remove);
    list.append(item);

    if (titleInput) titleInput.value = "";
    if (priceInput) priceInput.value = "";
    titleInput?.focus();
    syncCartQueue(form);
    return true;
  }

  function updateBundlePreview(form) {
    if (!form) return;
    const priceInput = form.querySelector("[data-cart-bundle-price]");
    const titlesInput = form.querySelector("[data-cart-bundle-titles]");
    const preview = form.querySelector("[data-cart-bundle-preview]");
    if (!preview || !titlesInput) return;
    const titles = titlesInput.value
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    const price = Number.parseFloat(priceInput?.value || "");
    if (!titles.length) {
      preview.textContent = "Add at least one game.";
      return;
    }
    if (!Number.isFinite(price) || price < 0) {
      preview.textContent = `${titles.length} game${
        titles.length === 1 ? "" : "s"
      } · enter a bundle price.`;
      return;
    }
    const each = price / titles.length;
    preview.textContent = `${titles.length} game${
      titles.length === 1 ? "" : "s"
    } · about €${each.toFixed(2)} each · €${price.toFixed(
      2
    )} total. Cents are split exactly.`;
  }

  document.addEventListener("click", (event) => {
    const addButton = event.target.closest("[data-cart-queue-add]");
    if (addButton) {
      addCartQueueItem(addButton.closest("[data-cart-queue-form]"));
      return;
    }
    const removeButton = event.target.closest("[data-cart-queue-remove]");
    if (removeButton) {
      const form = removeButton.closest("[data-cart-queue-form]");
      removeButton.closest("[data-cart-queue-item]")?.remove();
      syncCartQueue(form);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    const field = event.target.closest("[data-cart-entry-field]");
    if (!field) return;
    event.preventDefault();
    addCartQueueItem(field.closest("[data-cart-queue-form]"));
  });

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target.closest("form[data-cart-queue-form]");
      if (!form) return;
      const titleInput = form.querySelector("[data-cart-entry-title]");
      if (titleInput && titleInput.value.trim()) {
        addCartQueueItem(form);
      }
      syncCartQueue(form);
      if (!cartQueueEntryData(form).length) {
        event.preventDefault();
        event.stopPropagation();
        titleInput?.focus();
      }
    },
    true
  );

  const progressModal = document.getElementById("progress-modal");
  const progressTitle = progressModal?.querySelector("[data-progress-title]");
  const progressStatus = progressModal?.querySelector("[data-progress-status]");
  const progressCount = progressModal?.querySelector("[data-progress-count]");
  const progressBar = progressModal?.querySelector("[data-progress-bar]");
  const progressFill = progressModal?.querySelector("[data-progress-fill]");
  const progressActions = progressModal?.querySelector("[data-progress-actions]");
  let progressTimer = null;
  let progressActive = false;

  function stopProgressPolling() {
    if (progressTimer) {
      clearTimeout(progressTimer);
      progressTimer = null;
    }
  }

  function showProgress(label) {
    if (!progressModal) return;
    stopProgressPolling();
    progressActive = true;
    progressTitle.textContent = label || "Working...";
    progressStatus.textContent = "Starting...";
    progressStatus.classList.remove("is-error");
    progressCount.textContent = "";
    progressBar.classList.remove("is-indeterminate");
    progressFill.style.width = "0%";
    progressActions.hidden = true;
    if (!progressModal.open) progressModal.showModal();
  }

  function renderProgress(job) {
    if (!progressModal) return;
    if (job.label) progressTitle.textContent = job.label;
    progressStatus.textContent = job.message || "";
    if (job.error) {
      progressActive = false;
      stopProgressPolling();
      progressStatus.classList.add("is-error");
      progressBar.classList.remove("is-indeterminate");
      progressCount.textContent = "";
      progressActions.hidden = false;
      return;
    }
    progressStatus.classList.remove("is-error");
    if (job.total > 0) {
      const current = Math.max(0, Math.min(job.current || 0, job.total));
      progressBar.classList.remove("is-indeterminate");
      progressFill.style.width = `${(current / job.total) * 100}%`;
      progressCount.textContent = `${current} / ${job.total}`;
    } else {
      progressBar.classList.add("is-indeterminate");
      progressCount.textContent = "";
    }
  }

  async function pollProgress(jobId) {
    try {
      const response = await fetch(`/jobs/${encodeURIComponent(jobId)}`);
      const job = await response.json().catch(() => null);
      if (!response.ok || !job) throw new Error("bad job response");
      renderProgress(job);
      if (job.error) return;
      if (job.done) {
        if (job.redirect) {
          window.location.href = job.redirect;
        } else {
          window.location.reload();
        }
        return;
      }
      progressTimer = window.setTimeout(() => pollProgress(jobId), 400);
    } catch (error) {
      renderProgress({
        label: progressTitle.textContent,
        message: "Lost connection to the progress job.",
        error: "connection",
      });
    }
  }

  async function startProgressForm(form) {
    const label = form.dataset.progressLabel || "Working...";
    if (!progressModal) {
      form.submit();
      return;
    }
    showProgress(label);
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: {
          Accept: "application/json",
          "X-Requested-With": "XMLHttpRequest",
        },
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data) throw new Error("bad start response");
      if (data.redirect) {
        window.location.href = data.redirect;
        return;
      }
      if (!data.job_id) throw new Error("missing job id");
      pollProgress(data.job_id);
    } catch (error) {
      renderProgress({
        label,
        message: "Could not start. Try again.",
        error: "start",
      });
    }
  }

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target.closest("form[data-progress-form]");
      if (!form) return;
      event.preventDefault();
      startProgressForm(form);
    },
    true
  );

  if (progressModal) {
    progressModal.addEventListener("cancel", (event) => {
      if (progressActive) event.preventDefault();
    });
    progressModal
      .querySelector("[data-close-progress]")
      ?.addEventListener("click", () => {
        progressActive = false;
        stopProgressPolling();
        progressModal.close();
      });
  }

  document.addEventListener("input", (event) => {
    const form = event.target.closest("form[data-cart-bundle-form]");
    if (form) updateBundlePreview(form);
  });

  if (modalBody) {
    const modalRefreshObserver = new MutationObserver(() => {
      modalBody
        .querySelectorAll("form[data-cart-queue-form]")
        .forEach(syncCartQueue);
      modalBody
        .querySelectorAll("form[data-cart-bundle-form]")
        .forEach(updateBundlePreview);
    });
    modalRefreshObserver.observe(modalBody, { childList: true });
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

  document.addEventListener("change", (event) => {
    const rowCheckbox = event.target.closest("[data-row-select]");
    if (rowCheckbox) {
      const row = rowCheckbox.closest("[data-bulk-id]");
      if (row) {
        setRowSelected(row, rowCheckbox.checked);
        updateBulkBar();
      }
      return;
    }
    const allCheckbox = event.target.closest("[data-select-all]");
    if (allCheckbox) {
      document.querySelectorAll("[data-bulk-id]").forEach((row) => {
        setRowSelected(row, allCheckbox.checked);
      });
      updateBulkBar();
    }
  });

  document.addEventListener("click", (event) => {
    const addLink = event.target.closest("[data-add-modal]");
    if (!addLink) return;
    event.preventDefault();
    openModal(addLink.getAttribute("href"));
  });

  document.addEventListener("click", (event) => {
    const editLink = event.target.closest("[data-edit-modal]");
    if (!editLink) return;
    event.preventDefault();
    openModal(editLink.getAttribute("href"));
  });

  function formatMoney(value) {
    const number = Number.parseFloat(value) || 0;
    return `€${number.toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`;
  }

  function updateCartTotals(oldValue, newValue, storeName) {
    const summary = document.querySelector("[data-cart-summary]");
    if (!summary) return;
    const oldPrice = Number.parseFloat(oldValue) || 0;
    const newPrice = Number.parseFloat(newValue) || 0;
    const delta = newPrice - oldPrice;
    const totalNow = Number.parseFloat(summary.dataset.cartTotal || "0") || 0;
    const nextTotal = totalNow + delta;
    summary.dataset.cartTotal = String(nextTotal);
    const totalDisplay = summary.querySelector("[data-cart-total-display]");
    if (totalDisplay) totalDisplay.textContent = formatMoney(nextTotal);

    const budgetInput = summary.querySelector("[data-budget-input]");
    const difference = summary.querySelector("[data-cart-difference]");
    if (budgetInput && difference) {
      const budget = Number.parseFloat(budgetInput.value) || 0;
      const value = budget - nextTotal;
      difference.textContent = formatMoney(value);
      difference.classList.toggle("negative", value < 0);
    }

    const storeTotals = summary.querySelectorAll("[data-store-total]");
    storeTotals.forEach((item) => {
      if (item.dataset.storeTotal !== storeName) return;
      const current = Number.parseFloat(item.dataset.storeTotalValue || "0") || 0;
      const next = current + delta;
      item.dataset.storeTotalValue = String(next);
      const strong = item.querySelector("strong");
      if (strong) strong.textContent = formatMoney(next);
    });
  }

  document.querySelectorAll("[data-cart-price-input]").forEach((input) => {
    const form = input.closest("[data-cart-price-form]");
    const row = input.closest("[data-store]");
    input.dataset.savedValue = input.value;
    let saving = false;

    const savePrice = async () => {
      if (saving || !form) return;
      const next = input.value.trim();
      const previous = input.dataset.savedValue || "";
      if (next === previous.trim()) return;
      saving = true;
      input.classList.add("is-saving");
      input.setAttribute("aria-busy", "true");
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new URLSearchParams({
            field: "price",
            value: next,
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
          showToast((data && data.error) || "Could not save price.");
          input.value = previous;
          return;
        }
        const stored = data.value || "";
        const numeric = Number.parseFloat(stored) || 0;
        input.value = stored ? numeric.toFixed(2) : "";
        input.dataset.savedValue = input.value;
        if (row) row.dataset.price = stored;
        updateCartTotals(previous, input.value, row ? row.dataset.store : "");
        updateBulkBar();
      } catch (error) {
        input.value = previous;
        showToast("Could not save price.");
      } finally {
        saving = false;
        input.classList.remove("is-saving");
        input.removeAttribute("aria-busy");
      }
    };

    input.addEventListener("change", savePrice);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        savePrice();
      } else if (event.key === "Escape") {
        input.value = input.dataset.savedValue || "";
        input.blur();
      }
    });
  });

  const cartSummary = document.querySelector("[data-cart-summary]");
  if (cartSummary) {
    const budgetInput = cartSummary.querySelector("[data-budget-input]");
    const difference = cartSummary.querySelector("[data-cart-difference]");
    if (budgetInput && difference) {
      const updateDifference = () => {
        const budget = Number.parseFloat(budgetInput.value) || 0;
        const total = Number.parseFloat(cartSummary.dataset.cartTotal || "0") || 0;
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
    const searchBox = document.createElement("div");
    searchBox.className = "search-box";
    liveSearch.parentNode.insertBefore(searchBox, liveSearch);
    searchBox.appendChild(liveSearch);

    const searchButton = document.createElement("button");
    searchButton.type = "button";
    searchButton.className = "button secondary search-submit";
    searchButton.textContent = "Search";
    searchBox.parentNode.insertBefore(searchButton, searchBox.nextSibling);

    const clearButton = document.createElement("button");
    clearButton.type = "button";
    clearButton.className = "search-clear";
    clearButton.setAttribute("aria-label", "Clear search");
    clearButton.setAttribute("title", "Clear search");
    clearButton.textContent = "×";
    searchBox.appendChild(clearButton);

    let resultsContainer = document.querySelector("[data-results]");
    let searchTimer = null;
    let searchController = null;
    let searchRequestId = 0;

    const updateClearButton = () => {
      clearButton.hidden = !liveSearch.value;
    };

    const patchViewLinks = (params) => {
      const query = params.get("q") || "";
      document.querySelectorAll(".view-toggle a").forEach((link) => {
        const url = new URL(link.getAttribute("href"), window.location.href);
        if (query) url.searchParams.set("q", query);
        else url.searchParams.delete("q");
        link.href = url.toString();
      });
    };

    const updateCounts = (doc) => {
      const currentCounts = document.querySelectorAll("[data-result-count]");
      const nextCounts = doc.querySelectorAll("[data-result-count]");
      currentCounts.forEach((item, index) => {
        if (nextCounts[index]) item.textContent = nextCounts[index].textContent;
      });
      const currentTotals = document.querySelectorAll("[data-result-total]");
      const nextTotals = doc.querySelectorAll("[data-result-total]");
      currentTotals.forEach((item, index) => {
        if (nextTotals[index]) item.textContent = nextTotals[index].textContent;
      });
    };

    const applySearch = () => {
      window.clearTimeout(searchTimer);
      const url = new URL(window.location.href);
      const value = liveSearch.value.trim();
      if (value) url.searchParams.set("q", value);
      else url.searchParams.delete("q");
      patchViewLinks(url.searchParams);
      window.history.replaceState({}, "", url.toString());
      if (!resultsContainer) {
        window.location.href = url.toString();
        return;
      }

      const requestId = searchRequestId + 1;
      searchRequestId = requestId;
      if (searchController) searchController.abort();
      searchController = new AbortController();
      resultsContainer.classList.add("is-search-loading");

      fetch(url.toString(), {
        headers: { "X-Requested-With": "XMLHttpRequest" },
        signal: searchController.signal,
      })
        .then((response) => {
          if (!response.ok) throw new Error("Search failed");
          return response.text();
        })
        .then((html) => {
          if (requestId !== searchRequestId) return;
          const doc = new DOMParser().parseFromString(html, "text/html");
          const next = doc.querySelector("[data-results]");
          if (!next) {
            window.location.href = url.toString();
            return;
          }
          resultsContainer.replaceWith(next);
          resultsContainer = next;
          resultsContainer.classList.remove("is-search-loading");
          updateCounts(doc);
          initCoverImages(next);
          clearSelection();
        })
        .catch((error) => {
          if (error.name === "AbortError") return;
          if (requestId !== searchRequestId) return;
          if (resultsContainer) {
            resultsContainer.classList.remove("is-search-loading");
          }
          window.location.href = url.toString();
        });
    };

    const scheduleSearch = () => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(applySearch, 250);
    };

    clearButton.addEventListener("click", () => {
      if (!liveSearch.value) return;
      liveSearch.value = "";
      updateClearButton();
      liveSearch.focus();
      applySearch();
    });
    updateClearButton();

    liveSearch.addEventListener("input", () => {
      updateClearButton();
      scheduleSearch();
    });
    liveSearch.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      applySearch();
    });
    searchButton.addEventListener("click", applySearch);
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

  function setGridStatus(picker, message) {
    const status = picker.querySelector("[data-grid-status]");
    if (status) status.textContent = message;
  }

  function gridGameYear(value) {
    const timestamp = Number(value);
    if (!timestamp) return "";
    const date = new Date(timestamp * 1000);
    if (Number.isNaN(date.getTime())) return "";
    return String(date.getFullYear());
  }

  async function searchGridGames(picker, query) {
    const base =
      picker.dataset.gridBase || `/games/${picker.dataset.gridGameId}`;
    const results = picker.querySelector("[data-grid-results]");
    if (!base || !results) return;
    results.innerHTML = "";
    results.classList.add("is-games");
    setGridStatus(picker, "Searching SteamGridDB…");
    try {
      const response = await fetch(
        `${base}/sgdb-games?q=${encodeURIComponent(query || "")}`
      );
      const data = await response.json();
      if (!response.ok || data.status !== "ok") {
        setGridStatus(picker, data.message || "Could not search SteamGridDB.");
        return;
      }
      const games = data.games || [];
      if (!games.length) {
        setGridStatus(picker, "No matching game was found on SteamGridDB.");
        return;
      }
      if (games.length === 1) {
        loadGridOptions(picker, games[0].id, games[0].name);
        return;
      }
      setGridStatus(picker, `${games.length} matching games — choose one.`);
      for (const game of games) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "grid-game-choice";
        button.dataset.gridGameChoice = "";
        button.dataset.gridGameChoiceId = game.id;
        button.dataset.gridGameChoiceName = game.name || "";
        const name = document.createElement("span");
        name.className = "grid-game-name";
        name.textContent = game.name || `Game ${game.id}`;
        const meta = document.createElement("span");
        meta.className = "grid-game-meta";
        const details = [];
        const year = gridGameYear(game.release_date);
        if (year) details.push(year);
        if (Array.isArray(game.types) && game.types.length) {
          details.push(game.types.join(", "));
        }
        meta.textContent = details.join(" · ");
        button.append(name, meta);
        results.append(button);
      }
    } catch (error) {
      setGridStatus(picker, "Could not search SteamGridDB.");
    }
  }

  async function loadGridOptions(picker, gameId, gameName) {
    const base =
      picker.dataset.gridBase || `/games/${picker.dataset.gridGameId}`;
    const results = picker.querySelector("[data-grid-results]");
    if (!base || !results) return;
    results.innerHTML = "";
    results.classList.remove("is-games");
    setGridStatus(picker, "Loading grids…");
    try {
      const response = await fetch(
        `${base}/grids?sgdb_game_id=${encodeURIComponent(gameId)}`
      );
      const data = await response.json();
      if (!response.ok || data.status !== "ok") {
        setGridStatus(
          picker,
          data.message || "Could not load SteamGridDB grids."
        );
        return;
      }
      const artContainer = picker.closest("[data-game-detail]");
      const currentImage = artContainer
        ? artContainer.querySelector("[data-detail-cover]")
        : null;
      const currentSrc = currentImage ? currentImage.getAttribute("src") : "";
      setGridStatus(
        picker,
        `${data.grids.length} grids for ${
          data.game_name || gameName || "this game"
        } — search again to pick another game.`
      );
      for (const grid of data.grids) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "grid-choice";
        button.dataset.gridChoice = "";
        button.dataset.gridUrl = grid.url;
        button.dataset.gridThumb = grid.thumb || grid.url;
        button.dataset.gridWidth = grid.width;
        button.dataset.gridHeight = grid.height;
        button.dataset.sgdbGameId = data.game_id;
        button.title = `Score ${grid.score}`;
        if (currentSrc && (grid.url === currentSrc || grid.thumb === currentSrc)) {
          button.classList.add("selected");
        }
        const image = document.createElement("img");
        image.src = grid.thumb || grid.url;
        image.alt = "";
        image.loading = "lazy";
        button.append(image);
        results.append(button);
      }
    } catch (error) {
      setGridStatus(picker, "Could not load SteamGridDB grids.");
    }
  }

  async function saveGridChoice(button) {
    const picker = button.closest("[data-grid-picker]");
    if (!picker) return;
    const base =
      picker.dataset.gridBase || `/games/${picker.dataset.gridGameId}`;
    const body = new URLSearchParams({
      url: button.dataset.gridUrl || "",
      thumb: button.dataset.gridThumb || "",
      width: button.dataset.gridWidth || "",
      height: button.dataset.gridHeight || "",
      sgdb_game_id: button.dataset.sgdbGameId || "",
    });
    setGridStatus(picker, "Saving…");
    try {
      const response = await fetch(`${base}/cover`, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body,
      });
      const data = await response.json();
      if (!response.ok || data.status !== "ok") {
        setGridStatus(picker, data.message || "Could not save this cover.");
        return;
      }
      const artContainer = picker.closest("[data-game-detail]");
      const art = artContainer
        ? artContainer.querySelector("[data-detail-art]")
        : null;
      if (art) {
        const link = document.createElement("a");
        link.href = data.url;
        link.target = "_blank";
        link.rel = "noopener";
        const image = document.createElement("img");
        image.src = data.url;
        image.alt = "";
        image.dataset.detailCover = "";
        link.append(image);
        const credit = document.createElement("p");
        credit.className = "detail-credit";
        credit.append("Cover from ");
        if (button.dataset.sgdbGameId) {
          const creditLink = document.createElement("a");
          creditLink.href = `https://www.steamgriddb.com/game/${button.dataset.sgdbGameId}`;
          creditLink.target = "_blank";
          creditLink.rel = "noopener";
          creditLink.textContent = "SteamGridDB";
          credit.append(creditLink);
        } else {
          credit.append("SteamGridDB");
        }
        art.replaceChildren(link, credit);
      }
      picker
        .querySelectorAll(".grid-choice")
        .forEach((choice) => choice.classList.toggle("selected", choice === button));
      updateRowCover(base, data.thumb || data.url);
      setGridStatus(picker, "Saved.");
    } catch (error) {
      setGridStatus(picker, "Could not save this cover.");
    }
  }

  function updateRowCover(base, url) {
    document
      .querySelectorAll(
        `[data-cover-base="${base}"], [data-detail-url="${base}"]`
      )
      .forEach((row) => {
        const image = row.querySelector(".capsule-cover img");
        if (!image) return;
        image.addEventListener(
          "load",
          () => {
            image.classList.remove("is-loading");
            image.classList.add("is-loaded");
          },
          { once: true }
        );
        image.src = url;
      });
    document
      .querySelectorAll(`img[data-edit-art-preview][data-cover-base="${base}"]`)
      .forEach((image) => {
        image.src = url;
      });
  }

  function setArtMode(mode) {
    if (!artModal) return;
    artModal.dataset.mode = mode;
    artModal.querySelectorAll("[data-art-mode]").forEach((button) => {
      button.classList.toggle("active", button.dataset.artMode === mode);
    });
    artModal.querySelectorAll("[data-art-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.artPanel !== mode;
    });
    if (mode === "igdb") loadIgdbCover();
  }

  async function loadIgdbCover() {
    if (!artModal) return;
    const base = artModal.dataset.artBase;
    const status = artModal.querySelector("[data-art-igdb-status]");
    const preview = artModal.querySelector("[data-art-igdb-preview]");
    const save = artModal.querySelector("[data-art-igdb-save]");
    if (!base || !status || !preview || !save) return;
    preview.replaceChildren();
    save.hidden = true;
    save.disabled = false;
    status.textContent = "Loading…";
    try {
      const response = await fetch(`${base}/igdb-cover`);
      const data = await response.json();
      if (!response.ok || data.status !== "ok") {
        status.textContent = data.message || "No IGDB cover was found.";
        return;
      }
      const image = document.createElement("img");
      image.src = data.thumb || data.url;
      image.alt = `${artModal.dataset.title || "Game"} IGDB cover`;
      preview.append(image);
      save.hidden = false;
      status.textContent = `IGDB cover for ${data.game_name || artModal.dataset.title}`;
    } catch (error) {
      status.textContent = "Could not load an IGDB cover.";
    }
  }

  async function saveIgdbCover(button) {
    if (!artModal) return;
    const base = artModal.dataset.artBase;
    const status = artModal.querySelector("[data-art-igdb-status]");
    if (!base || !status) return;
    button.disabled = true;
    status.textContent = "Saving…";
    try {
      const response = await fetch(`${base}/igdb-cover`, {
        method: "POST",
      });
      const data = await response.json();
      if (!response.ok || data.status !== "ok") {
        status.textContent = data.message || "Could not save this cover.";
        button.disabled = false;
        return;
      }
      button.hidden = true;
      updateRowCover(base, data.thumb || data.url);
      status.textContent = "Saved.";
    } catch (error) {
      status.textContent = "Could not save this cover.";
      button.disabled = false;
    }
  }

  function openCoverArt(base, title, mode) {
    if (!artModal) return;
    const picker = artModal.querySelector("[data-grid-picker]");
    const query = artModal.querySelector("[data-grid-query]");
    const results = artModal.querySelector("[data-grid-results]");
    const status = artModal.querySelector("[data-grid-status]");
    artModal.dataset.artBase = base;
    artModal.dataset.title = title || "";
    if (picker) {
      picker.dataset.gridBase = base;
      picker.dataset.gridGameId = "";
      picker.dataset.gridTitle = title || "";
      picker.dataset.loaded = "";
    }
    if (query) query.value = title || "";
    if (results) results.replaceChildren();
    if (status) status.textContent = "";
    artModal.showModal();
    setArtMode(mode);
    if (mode === "sgdb" && picker) {
      searchGridGames(picker, title || "");
    }
  }

  document.addEventListener("click", (event) => {
    const modeButton = event.target.closest("[data-art-mode]");
    if (modeButton) {
      setArtMode(modeButton.dataset.artMode);
      return;
    }

    const igdbSave = event.target.closest("[data-art-igdb-save]");
    if (igdbSave) {
      saveIgdbCover(igdbSave);
      return;
    }

    const toggle = event.target.closest("[data-grid-picker-toggle]");
    if (toggle) {
      const artContainer = toggle.closest("[data-game-detail]");
      const picker = artContainer
        ? artContainer.querySelector("[data-grid-picker]")
        : null;
      if (!picker) return;
      picker.hidden = !picker.hidden;
      if (!picker.hidden) {
        picker.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      if (!picker.hidden && !picker.dataset.loaded) {
        picker.dataset.loaded = "1";
        const query = picker.querySelector("[data-grid-query]");
        searchGridGames(picker, query ? query.value : "");
      }
      return;
    }

    const search = event.target.closest("[data-grid-search]");
    if (search) {
      const picker = search.closest("[data-grid-picker]");
      if (!picker) return;
      const query = picker.querySelector("[data-grid-query]");
      searchGridGames(picker, query ? query.value : "");
      return;
    }

    const gameChoice = event.target.closest("[data-grid-game-choice]");
    if (gameChoice) {
      const picker = gameChoice.closest("[data-grid-picker]");
      if (picker) {
        loadGridOptions(
          picker,
          gameChoice.dataset.gridGameChoiceId,
          gameChoice.dataset.gridGameChoiceName
        );
      }
      return;
    }

    const choice = event.target.closest("[data-grid-choice]");
    if (choice) {
      saveGridChoice(choice);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    const query = event.target.closest("[data-grid-query]");
    if (!query) return;
    event.preventDefault();
    const picker = query.closest("[data-grid-picker]");
    if (picker) searchGridGames(picker, query.value);
  });

  let coverObserver = null;

  function loadCover(image) {
    const url = image.dataset.coverUrl;
    if (!url) return;
    fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(async (response) => {
        const data = await response.json().catch(() => null);
        if (!response.ok || !data || !data.url) throw new Error("No cover");
        image.addEventListener(
          "load",
          () => {
            image.classList.remove("is-loading");
            image.classList.add("is-loaded");
          },
          { once: true }
        );
        image.addEventListener("error", () => image.classList.add("is-failed"), {
          once: true,
        });
        image.src = data.url;
      })
      .catch(() => image.classList.add("is-failed"));
  }

  function initCoverImages(root) {
    const images = root.querySelectorAll("img[data-cover-url]");
    if (!images.length) return;
    if ("IntersectionObserver" in window) {
      if (!coverObserver) {
        coverObserver = new IntersectionObserver(
          (entries) => {
            for (const entry of entries) {
              if (!entry.isIntersecting) continue;
              coverObserver.unobserve(entry.target);
              loadCover(entry.target);
            }
          },
          { rootMargin: "300px 0px" }
        );
      }
      images.forEach((image) => {
        if (image.dataset.coverObserved) return;
        image.dataset.coverObserved = "1";
        coverObserver.observe(image);
      });
    } else {
      images.forEach(loadCover);
    }
  }

  initCoverImages(document);

  if (listStatsModal) {
    listStatsModal.addEventListener("click", (event) => {
      if (event.target === listStatsModal) listStatsModal.close();
    });
    if (listStatsModal.dataset.openOnLoad === "1") {
      listStatsModal.showModal();
      const url = new URL(window.location.href);
      if (url.searchParams.has("stats")) {
        url.searchParams.delete("stats");
        window.history.replaceState({}, "", url);
      }
    }
  }

  const capsuleTextToggle = document.querySelector("[data-capsule-text-toggle]");
  if (capsuleTextToggle) {
    const setTextHidden = (hidden, persist) => {
      document.documentElement.classList.toggle("capsule-text-hidden", hidden);
      capsuleTextToggle.setAttribute("aria-pressed", hidden ? "true" : "false");
      capsuleTextToggle.textContent = hidden ? "Show text" : "Hide text";
      if (!persist) return;
      try {
        localStorage.setItem(
          "games:capsule-text-hidden",
          hidden ? "1" : "0"
        );
      } catch (error) {
      }
    };
    setTextHidden(
      document.documentElement.classList.contains("capsule-text-hidden"),
      false
    );
    capsuleTextToggle.addEventListener("click", () => {
      setTextHidden(
        !document.documentElement.classList.contains("capsule-text-hidden"),
        true
      );
    });
  }

  const capsuleColumns = document.querySelector("[data-capsule-columns]");
  if (capsuleColumns) {
    const output = document.querySelector("[data-capsule-columns-value]");
    const mobileQuery = window.matchMedia("(max-width: 760px)");
    const rangeFor = () =>
      mobileQuery.matches
        ? { min: 2, max: 6, fallback: 2 }
        : { min: 4, max: 12, fallback: 6 };
    let range = rangeFor();
    const applyRange = () => {
      capsuleColumns.min = String(range.min);
      capsuleColumns.max = String(range.max);
    };
    applyRange();
    const normalize = (value) => {
      const parsed = Number.parseInt(value, 10);
      if (!Number.isFinite(parsed)) return range.fallback;
      return Math.min(range.max, Math.max(range.min, parsed));
    };
    const setColumns = (value, persist) => {
      const columns = normalize(value);
      document.documentElement.style.setProperty(
        "--capsule-columns",
        String(columns)
      );
      document.documentElement.style.setProperty(
        "--capsule-fill",
        `${((columns - range.min) / (range.max - range.min)) * 100}%`
      );
      capsuleColumns.value = String(columns);
      if (output) output.textContent = String(columns);
      if (!persist) return;
      try {
        localStorage.setItem("games:capsule-columns", String(columns));
      } catch (error) {
      }
    };
    const computed = window
      .getComputedStyle(document.documentElement)
      .getPropertyValue("--capsule-columns");
    setColumns(computed, false);
    capsuleColumns.addEventListener("input", () => {
      setColumns(capsuleColumns.value, true);
    });
    const handleRangeChange = () => {
      range = rangeFor();
      applyRange();
      setColumns(capsuleColumns.value, false);
    };
    if (mobileQuery.addEventListener) {
      mobileQuery.addEventListener("change", handleRangeChange);
    } else if (mobileQuery.addListener) {
      mobileQuery.addListener(handleRangeChange);
    }
  }

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-hltb-fetch]");
    if (!button) return;
    event.preventDefault();
    const form = button.closest("form");
    const input = form
      ? form.querySelector('input[name="time_to_beat"]')
      : null;
    const status = form ? form.querySelector("[data-hltb-status]") : null;
    if (!input || !status) return;

    const originalLabel = button.textContent;
    button.disabled = true;
    button.textContent = "Searching...";
    status.textContent = "Searching HowLongToBeat...";

    try {
      const response = await fetch(button.dataset.hltbUrl, {
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data) throw new Error("bad response");
      if (data.status !== "ok") {
        status.textContent = data.message || "No HowLongToBeat match found.";
        return;
      }

      if (data.suggested_value) input.value = data.suggested_value;
      status.textContent = "";
      const label = document.createElement("span");
      label.append("HLTB: ");
      if (data.url) {
        const link = document.createElement("a");
        link.href = data.url;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = data.name || "match";
        label.append(link);
      } else {
        label.append(data.name || "match");
      }
      label.append(" - ");
      status.append(label);

      if (!Array.isArray(data.options) || data.options.length === 0) {
        status.append(data.message || "No completion times found.");
        return;
      }
      const options = document.createElement("div");
      options.className = "hltb-options";
      for (const option of data.options) {
        const choice = document.createElement("button");
        choice.type = "button";
        choice.className = "hltb-option";
        choice.textContent = `${option.label} ${option.value}`;
        if (option.value === input.value) choice.classList.add("is-active");
        choice.addEventListener("click", () => {
          input.value = option.value;
          input.dispatchEvent(new Event("input", { bubbles: true }));
          options
            .querySelectorAll(".hltb-option")
            .forEach((item) =>
              item.classList.toggle("is-active", item === choice)
            );
        });
        options.append(choice);
      }
      status.append(options);
    } catch (error) {
      status.textContent = "Could not reach HowLongToBeat.";
    } finally {
      button.disabled = false;
      button.textContent = originalLabel;
    }
  });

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

    document.querySelectorAll(".capsule-card").forEach((card) => {
      card.classList.add("card-reveal");
      rowObserver.observe(card);
    });
  }

  const randomModal = document.getElementById("random-modal");
  const randomCover = randomModal?.querySelector("[data-random-cover]");
  const randomImage = randomModal?.querySelector("[data-random-image]");
  const randomFallback = randomModal?.querySelector("[data-random-fallback]");
  const randomTitle = randomModal?.querySelector("[data-random-title]");
  const randomHltb = randomModal?.querySelector("[data-random-hltb]");
  const randomCoverCache = new Map();
  let randomRaf = null;
  let randomLastId = null;
  let randomToken = 0;

  function randomCandidates() {
    const script = document.getElementById("random-games");
    if (!script) return [];
    try {
      const parsed = JSON.parse(script.textContent || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (error) {
      return [];
    }
  }

  function cancelRandomSpin() {
    if (randomRaf) {
      cancelAnimationFrame(randomRaf);
      randomRaf = null;
    }
    randomToken += 1;
  }

  function pickRandomCandidate(candidates) {
    let pool = candidates;
    if (candidates.length > 1 && randomLastId !== null) {
      const filtered = candidates.filter((item) => item.id !== randomLastId);
      if (filtered.length) pool = filtered;
    }
    return pool[Math.floor(Math.random() * pool.length)];
  }

  function settleRandom(candidate, token) {
    if (token !== randomToken || !randomModal) return;
    if (randomTitle) randomTitle.textContent = candidate.title || "Unknown";
    if (randomFallback) randomFallback.textContent = candidate.title || "Unknown";
    if (randomHltb) randomHltb.textContent = candidate.time || "No HLTB time";
    randomModal.classList.remove("is-spinning");
    randomModal.classList.add("is-revealed");
    if (randomImage) {
      randomImage.alt = `${candidate.title} cover art`;
      randomImage.hidden = true;
    }
    if (randomCover) randomCover.classList.remove("is-loaded");

    const applyCover = (url) => {
      if (token !== randomToken || !randomImage || !randomCover) return;
      randomImage.onload = () => {
        if (token === randomToken) randomCover.classList.add("is-loaded");
      };
      randomImage.onerror = () => {
        if (token === randomToken) {
          randomImage.hidden = true;
          randomCover.classList.remove("is-loaded");
        }
      };
      randomImage.hidden = false;
      randomImage.src = url;
    };

    const cached = randomCoverCache.get(candidate.id);
    if (cached) {
      applyCover(cached);
      return;
    }
    fetch(`/games/${candidate.id}/cover`, {
      headers: { "X-Requested-With": "XMLHttpRequest" },
    })
      .then(async (response) => {
        const data = await response.json().catch(() => null);
        if (!response.ok || !data || !data.url) throw new Error("No cover");
        randomCoverCache.set(candidate.id, data.url);
        applyCover(data.url);
      })
      .catch(() => {
        if (token === randomToken && randomImage) randomImage.hidden = true;
      });
  }

  function spinRandomPicker() {
    if (!randomModal) return;
    const candidates = randomCandidates();
    if (!candidates.length) {
      showToast("No games to pick from.");
      return;
    }
    cancelRandomSpin();
    const token = randomToken;
    const finalPick = pickRandomCandidate(candidates);
    randomLastId = finalPick.id;

    randomModal.classList.remove("is-revealed");
    randomModal.classList.add("is-spinning");
    if (randomFallback) randomFallback.textContent = "?";
    if (randomImage) {
      randomImage.hidden = true;
      randomImage.removeAttribute("src");
    }
    if (randomCover) randomCover.classList.remove("is-loaded");
    if (randomHltb) randomHltb.textContent = "\u2014";
    if (randomTitle) randomTitle.textContent = "Spinning...";

    const started = performance.now();
    const duration = 1250;
    let lastUpdate = 0;
    const step = (now) => {
      const elapsed = now - started;
      const progress = Math.min(1, elapsed / duration);
      const delay = 45 + 250 * Math.pow(progress, 3);
      if (now - lastUpdate >= delay) {
        lastUpdate = now;
        const flick = candidates[Math.floor(Math.random() * candidates.length)];
        if (randomTitle) randomTitle.textContent = flick.title;
      }
      if (progress < 1) {
        randomRaf = requestAnimationFrame(step);
      } else {
        randomRaf = null;
        settleRandom(finalPick, token);
      }
    };
    randomRaf = requestAnimationFrame(step);
  }

  function closeRandomPicker() {
    if (!randomModal) return;
    cancelRandomSpin();
    randomModal.classList.remove("is-spinning", "is-revealed");
    randomModal.close();
  }

  if (randomModal) {
    document.addEventListener("click", (event) => {
      if (event.target.closest("[data-random-picker]")) {
        event.preventDefault();
        const candidates = randomCandidates();
        if (!candidates.length) {
          showToast("No games to pick from.");
          return;
        }
        if (!randomModal.open) randomModal.showModal();
        spinRandomPicker();
        return;
      }
      if (event.target.closest("[data-random-again]")) {
        event.preventDefault();
        spinRandomPicker();
        return;
      }
      if (event.target.closest("[data-close-random]")) {
        event.preventDefault();
        closeRandomPicker();
      }
    });
    randomModal.addEventListener("cancel", cancelRandomSpin);
    randomModal.addEventListener("close", () => {
      cancelRandomSpin();
      randomModal.classList.remove("is-spinning", "is-revealed");
    });
    randomModal.addEventListener("click", (event) => {
      if (event.target === randomModal) closeRandomPicker();
    });
  }

  document.addEventListener("click", (event) => {
    const activeMenu = event.target.closest("details.action-menu");
    document.querySelectorAll("details.action-menu[open]").forEach((menu) => {
      if (menu !== activeMenu) menu.open = false;
    });
    if (
      activeMenu &&
      !event.target.closest("summary") &&
      event.target.closest(".action-menu-item")
    ) {
      activeMenu.open = false;
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("details.action-menu[open]").forEach((menu) => {
      menu.open = false;
    });
  });

  document.querySelectorAll("details.action-menu").forEach((menu) => {
    menu.addEventListener("toggle", () => {
      const panel = menu.querySelector(".action-menu-panel");
      if (!panel) return;
      if (!menu.open) {
        panel.style.left = "";
        panel.style.right = "";
        return;
      }
      panel.style.left = "0px";
      panel.style.right = "auto";
      const menuRect = menu.getBoundingClientRect();
      const panelRect = panel.getBoundingClientRect();
      let offset = 0;
      if (menuRect.left + panelRect.width > window.innerWidth - 8) {
        offset = window.innerWidth - 8 - panelRect.width - menuRect.left;
      }
      if (menuRect.left + offset < 8) {
        offset = 8 - menuRect.left;
      }
      panel.style.left = `${offset}px`;
    });
  });

  window.addEventListener("resize", () => {
    document.querySelectorAll("details.action-menu[open]").forEach((menu) => {
      menu.open = false;
    });
  });

  setupDismissableAlerts();
})();
