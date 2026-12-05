/* Shares MMP's animation preference, timing, easing and scroll-reveal threshold. */
export function createMotion(doc = document, browser = window) {
  const header = doc.querySelector(".app-header");
  const reduced = browser.matchMedia?.("(prefers-reduced-motion: reduce)");
  let observer;
  function enabled() {
    let preference = true;
    try {preference = browser.localStorage.getItem("mmp_animations") !== "off";} catch { /* Storage can be unavailable in a private session. */ }
    doc.documentElement.toggleAttribute("data-no-animations", !preference);
    return preference && !reduced?.matches;
  }
  function update() {
    observer?.disconnect(); observer = null;
    if (!enabled()) {
      header?.classList.add("is-materialized");
      for (const item of doc.querySelectorAll(".scroll-reveal")) item.classList.add("scroll-visible");
      return;
    }
    if (typeof browser.IntersectionObserver === "function") {
      observer = new browser.IntersectionObserver(entries => {
        for (const entry of entries) entry.target.classList.toggle("scroll-visible", entry.isIntersecting);
      }, {threshold: .05, rootMargin: "0px 0px -44px 0px"});
    }
  }
  function view(root) {
    const reveal = enabled() && observer;
    // Keep graph controls and movable nodes immediately visible. Reveal only document panels.
    for (const item of root.querySelectorAll(".definition-panel, .generated-panel, .job")) {
      // Polling replaces job cards. An expanded result is an active control,
      // so it must never restart the hidden entrance state on a new DOM node.
      if (item.matches(".job") && item.open) {
        observer?.unobserve(item);
        item.classList.remove("scroll-reveal", "scroll-visible");
        continue;
      }
      if (!reveal) continue;
      item.classList.add("scroll-reveal");
      const rect = item.getBoundingClientRect();
      item.classList.toggle("scroll-visible", rect.top < browser.innerHeight && rect.bottom > 0);
      observer.observe(item);
    }
  }
  update();
  if (enabled() && header) {
    header.classList.add("hero-reveal-ready");
    browser.requestAnimationFrame(() => browser.requestAnimationFrame(() => header.classList.add("is-materialized")));
  }
  browser.addEventListener("mmp:animations-change", update);
  browser.addEventListener("storage", event => {if (event.key === "mmp_animations") update();});
  reduced?.addEventListener?.("change", update);
  for (const link of doc.querySelectorAll(".gateway-navigation a")) link.addEventListener("click", event => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || !enabled() || link.target === "_blank") return;
    const destination = new URL(link.href, browser.location.href);
    if (destination.origin !== browser.location.origin) return;
    event.preventDefault(); header?.classList.add("is-leaving");
    browser.setTimeout(() => browser.location.assign(destination.href), 620);
  });
  return {view};
}
