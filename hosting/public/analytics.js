// Only fixed categories leave the page. No browser identifier, cookies or storage.
(function () {
  if (navigator.globalPrivacyControl || navigator.doNotTrack === "1") return;
  const pages = {"/": "home", "/try/": "try", "/proof/": "proof", "/support/": "support",
    "/privacy/": "privacy", "/terms/": "terms"};
  const page = pages[location.pathname] || "other";
  const purpose = new URLSearchParams(location.search).get("purpose");
  const marked = ["test", "owner", "review", "development", "ci"].includes(purpose);
  let referrer = "unknown", previous = "other";
  if (document.referrer) {
    const from = new URL(document.referrer);
    if (from.origin === location.origin) {
      referrer = "site";
      previous = pages[from.pathname] || "other";
    } else if (from.hostname === "github.com") referrer = "github";
    else if (["claude.ai", "claude.com"].includes(from.hostname)) referrer = "claude";
    else if (["chatgpt.com", "openai.com", "developers.openai.com"].includes(from.hostname)) referrer = "openai";
    else if (/^(www\.)?(google|bing|duckduckgo)\.com$/.test(from.hostname)) referrer = "search";
    else referrer = "other";
  }
  if (marked) {
    for (const link of document.links) {
      const url = new URL(link.href);
      if (url.origin === location.origin && pages[url.pathname]) {
        url.searchParams.set("purpose", purpose);
        link.href = url.href;
      }
    }
  }
  function emit(action) {
    fetch("/metrics", {method: "POST", credentials: "omit", referrerPolicy: "origin", keepalive: true,
      headers: {"Content-Type": "application/json", ...(marked ? {"X-Eksplane-Purpose": purpose} : {})},
      body: JSON.stringify({page, referrer, previous, action})}).catch(() => {});
  }
  emit("view");
  document.addEventListener("copy", () => {
    const selection = window.getSelection();
    const node = selection && selection.anchorNode;
    const el = node && node.nodeType === 3 ? node.parentElement : node;
    if (!el || !el.closest || !el.closest("pre")) return;
    const text = selection.toString();
    if (/plugin install eksplane-local|plugin add eksplane-local/.test(text)) emit("copy_local_plugin");
    else if (/plugin install eksplane/.test(text)) emit("copy_claude_plugin");
    else if (/codex plugin/.test(text)) emit("copy_codex_plugin");
    else if (/mcp add|eksplane\.xyz\/mcp/.test(text)) emit("copy_direct");
    else if (/eksplane-lab onboard/.test(text)) emit("copy_onboarding");
    else if (/run\.sh practice/.test(text)) emit("copy_practice");
    else emit("copy_example");
  });
  document.addEventListener("click", e => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    const url = new URL(a.href);
    if (url.origin === location.origin) {
      const action = {"/try/":"open_trial", "/proof/":"open_proof", "/support/":"open_support"}[url.pathname];
      if (action) emit(action);
    } else if (url.hostname === "github.com" && url.pathname.startsWith("/khalidsaidi/eksplane")) {
      if (url.pathname.endsWith("/getting-started.md")) emit("open_setup");
      else if (url.pathname.includes("/docs/")) emit("open_docs");
      else if (url.pathname.includes("/releases")) emit("open_releases");
      else if (/^\/khalidsaidi\/eksplane\/?$/.test(url.pathname)) emit("open_repo");
    }
  });
})();
