(() => {
  const root = document.documentElement;
  if (root.hasAttribute("data-tl-navigation-ready")) return;
  root.setAttribute("data-tl-navigation-ready", "");

  let pendingLink, observer, timeout, delayed;
  const status = () => document.querySelector(".tl-nav-status");
  const revision = () => document.querySelector(".tl-page-ready")?.dataset.revision;

  function notify() {
    document.dispatchEvent(new Event("truthlens:navigation"));
  }

  function finish() {
    observer?.disconnect();
    clearTimeout(timeout);
    clearTimeout(delayed);
    pendingLink?.removeAttribute("data-tl-pending");
    if (status()) status().textContent = "";
    root.removeAttribute("data-tl-navigating");
    notify();
  }

  document.addEventListener("click", event => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element
      ? event.target.closest('a[data-testid="stPageLink-NavLink"]') : null;
    if (!link || (link.target && link.target !== "_self") || link.origin !== location.origin
        || link.getAttribute("aria-disabled") === "true") return;
    const homeLink = link.closest(".st-key-brand_link") || !link.getAttribute("href");
    if (link.href === location.href && (!homeLink || location.pathname === "/")) return;
    if (!status()) return;

    const previous = revision();
    observer?.disconnect();
    clearTimeout(timeout);
    clearTimeout(delayed);
    pendingLink?.removeAttribute("data-tl-pending");
    pendingLink = link;
    link.setAttribute("data-tl-pending", "");
    root.setAttribute("data-tl-navigating", "");
    status().textContent = "";
    const title = link.textContent.trim().replace(/[←→]/g, "").trim();
    delayed = setTimeout(() => {
      if (status()) status().textContent = title.length<=12 ? "正在打开"+title+"…" : "正在打开页面…";
    }, 220);
    notify();

    observer = new MutationObserver(() => {
      const current = revision();
      if (current && current !== previous) finish();
    });
    observer.observe(document.querySelector("main") || document.body, {
      childList: true, subtree: true, attributes: true, attributeFilter: ["data-revision"],
    });
    timeout = setTimeout(finish, 8000);
  }, true);
})();
