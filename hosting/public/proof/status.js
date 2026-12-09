// Fills the "Right now" table from this site's own /status endpoint. No third-party requests.
fetch("/status").then(function (r) { return r.json(); }).then(function (s) {
  function text(id, value) { var node = document.getElementById(id); if (node && value) node.textContent = value; }
  function pairs(o) { return Object.keys(o).sort().map(function (k) { return k + " " + o[k]; }).join(", "); }
  text("release", "v" + s.release);
  text("kubernetes", s.tested_versions.kubernetes);
  text("providers", pairs(s.tested_versions.terraform_providers));
  text("charts", pairs(s.tested_versions.add_on_charts));
  var run = s.latest_passing_run;
  if (run && run.available) {
    var cell = document.getElementById("run"), link = document.createElement("a");
    link.href = run.url; link.textContent = new Date(run.finished).toISOString().slice(0, 10) + ", commit " + run.commit;
    cell.textContent = ""; cell.appendChild(link);
  }
}).catch(function () {});
