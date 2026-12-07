// eksplane.xyz analytics: PostHog in cookieless mode. Page views plus a few named clicks; no cookies, no storage,
// no autocapture, no session recording. See /privacy/.
(function () {
  var TOKEN = "phc_vKKjLJBzuUNZrPVFMBDQQrJpzar9qcZPExy9DCNY6Gk3";
  if (TOKEN.indexOf("phc_") !== 0) return;
  !function(t,e){var o,n,p,r;e.__SV||(window.posthog=e,e._i=[],e.init=function(i,s,a){function g(t,e){var o=e.split(".");2==o.length&&(t=t[o[0]],e=o[1]),t[e]=function(){t.push([e].concat(Array.prototype.slice.call(arguments,0)))}}(p=t.createElement("script")).type="text/javascript",p.crossOrigin="anonymous",p.async=!0,p.src=s.api_host.replace(".i.posthog.com","-assets.i.posthog.com")+"/static/array.js",(r=t.getElementsByTagName("script")[0]).parentNode.insertBefore(p,r);var u=e;for(void 0!==a?u=e[a]=[]:a="posthog",u.people=u.people||[],u.toString=function(t){var e="posthog";return"posthog"!==a&&(e+="."+a),t||(e+=" (stub)"),e},u.people.toString=function(){return u.toString(1)+".people (stub)"},o="init capture register register_once unregister opt_out_capturing has_opted_out_capturing opt_in_capturing reset".split(" "),n=0;n<o.length;n++)g(u,o[n]);e._i.push([i,s,a])},e.__SV=1)}(document,window.posthog||[]);
  posthog.init(TOKEN, {
    api_host: "https://us.i.posthog.com",
    cookieless_mode: "always",
    persistence: "memory",
    autocapture: false,
    capture_pageview: true,
    capture_pageleave: false,
    disable_session_recording: true,
    disable_surveys: true,
    advanced_disable_feature_flags: true
  });
  function name(text) {
    if (/\/plugin install/.test(text)) return "copy_config_claude_plugin";
    if (/claude mcp add/.test(text)) return "copy_config_claude";
    if (/codex/i.test(text)) return "copy_config_codex";
    if (/chatgpt/i.test(text)) return "copy_config_chatgpt";
    return "copy_snippet";
  }
  document.addEventListener("copy", function (e) {
    var node = (window.getSelection() || {}).anchorNode || e.target;
    var el = node && node.nodeType === 3 ? node.parentElement : node;
    var pre = el && el.closest ? el.closest("pre") : null;
    if (pre) posthog.capture(name(pre.textContent || ""));
  });
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a) return;
    var h = a.getAttribute("href");
    if (/^https:\/\/github\.com\/khalidsaidi\/eksplane\/?$/.test(h)) posthog.capture("open_repo");
    else if (/github\.com\/khalidsaidi\/eksplane\/(blob|tree)\/[^/]+\/docs/.test(h)) posthog.capture("open_docs");
    else if (/github\.com\/khalidsaidi\/eksplane\/releases/.test(h)) posthog.capture("open_releases");
  });
})();
