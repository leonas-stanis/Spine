(() => {
  const labelKey = "games:capsule-text-hidden";
  try {
    if (localStorage.getItem(labelKey) === "1") {
      document.documentElement.classList.add("capsule-text-hidden");
    }
  } catch (error) {
  }

  try {
    const mobile = window.matchMedia("(max-width: 760px)").matches;
    const minCols = mobile ? 2 : 4;
    const maxCols = mobile ? 6 : 12;
    const fallback = mobile ? 2 : 6;
    const parsed = Number.parseInt(
      localStorage.getItem("games:capsule-columns") || "",
      10
    );
    const columns = Number.isFinite(parsed)
      ? Math.min(maxCols, Math.max(minCols, parsed))
      : fallback;
    document.documentElement.style.setProperty(
      "--capsule-columns",
      String(columns)
    );
    document.documentElement.style.setProperty(
      "--capsule-fill",
      `${((columns - minCols) / (maxCols - minCols)) * 100}%`
    );
  } catch (error) {
  }

  const paths = ["/backlog", "/completed", "/libraries", "/purchases"];

  const readPagePrefs = (targetPath) => {
    try {
      const stored = JSON.parse(
        localStorage.getItem(`games:list-prefs:${targetPath}`) || "{}"
      );
      return stored && typeof stored === "object" ? stored : {};
    } catch (error) {
      return {};
    }
  };

  const decorateLinks = () => {
    document.querySelectorAll("a[href]").forEach((link) => {
      const url = new URL(link.getAttribute("href"), window.location.href);
      if (url.origin !== window.location.origin) return;
      if (!paths.includes(url.pathname)) return;
      const targetPrefs = readPagePrefs(url.pathname);
      let changed = false;
      for (const name of ["view", "sort", "dir"]) {
        if (!url.searchParams.has(name) && targetPrefs[name]) {
          url.searchParams.set(name, targetPrefs[name]);
          changed = true;
        }
      }
      if (changed) link.href = url.toString();
    });
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", decorateLinks);
  } else {
    decorateLinks();
  }

  const path = window.location.pathname;
  if (!paths.includes(path)) return;

  const key = `games:list-prefs:${path}`;
  let prefs = {};
  try {
    const stored = JSON.parse(localStorage.getItem(key) || "{}");
    if (stored && typeof stored === "object") prefs = stored;
  } catch (error) {
    prefs = {};
  }

  const url = new URL(window.location.href);
  const params = url.searchParams;
  let changed = false;

  for (const name of ["view", "sort", "dir"]) {
    const value = params.get(name);
    if (value) prefs[name] = value;
  }
  try {
    localStorage.setItem(key, JSON.stringify(prefs));
  } catch (error) {
  }

  for (const name of ["view", "sort", "dir"]) {
    if (!params.has(name) && prefs[name]) {
      params.set(name, prefs[name]);
      changed = true;
    }
  }

  if (changed) {
    url.search = params.toString();
    try {
      const previous = sessionStorage.getItem("gamesPrevPath") || "";
      if (previous) {
        sessionStorage.setItem("gamesPrefsRedirectFrom", previous);
      }
    } catch (error) {
    }
    window.location.replace(url.toString());
  }
})();
