(() => {
  const paths = ["/backlog", "/completed", "/libraries", "/purchases"];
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
      sessionStorage.setItem("gamesSkipWipeAt", String(Date.now()));
    } catch (error) {
    }
    window.location.replace(url.toString());
  }
})();
