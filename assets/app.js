/* Black Sea Way: news filters, language memory, map */
(function () {
  "use strict";

  // remember language choice
  document.querySelectorAll(".lang-switch a").forEach(function (a) {
    a.addEventListener("click", function () {
      try { localStorage.setItem("bsw-lang", a.getAttribute("hreflang")); } catch (e) {}
    });
  });

  // phones: social links open under the top bar
  var social = document.querySelector(".social-toggle");
  if (social) social.addEventListener("click", function () {
    var open = social.getAttribute("aria-expanded") !== "true";
    social.setAttribute("aria-expanded", String(open));
  });

  // news filters
  var list = document.getElementById("news-list");
  if (list) {
    var items = Array.prototype.slice.call(list.children);
    var chips = document.querySelectorAll(".filters .chip");
    var q = document.getElementById("q");
    var more = document.getElementById("more");
    var empty = document.getElementById("empty");
    var PAGE = 40, limit = PAGE, topic = "";
    var params = new URLSearchParams(location.search);
    // links to a topic that has no news now (its chip is hidden) show all news
    chips.forEach(function (c) { if (c.dataset.topic === params.get("topic")) topic = c.dataset.topic; });

    function apply() {
      var term = (q && q.value || "").trim().toLowerCase();
      var shown = 0, matched = 0;
      items.forEach(function (li) {
        var ok = (!topic || (" " + li.dataset.topics + " ").indexOf(" " + topic + " ") >= 0) &&
                 (!term || li.textContent.toLowerCase().indexOf(term) >= 0);
        if (ok) matched++;
        var vis = ok && shown < limit;
        if (vis) shown++;
        li.hidden = !vis;
      });
      chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c.dataset.topic === topic)); });
      if (more) more.hidden = matched <= shown;
      if (empty) empty.hidden = matched > 0;
    }
    chips.forEach(function (c) {
      c.addEventListener("click", function () {
        topic = c.dataset.topic; limit = PAGE;
        var u = new URL(location.href);
        if (topic) u.searchParams.set("topic", topic); else u.searchParams.delete("topic");
        history.replaceState(null, "", u);
        apply();
      });
    });
    if (q) q.addEventListener("input", function () { limit = PAGE; apply(); });
    if (more) more.addEventListener("click", function () { limit += PAGE; apply(); });
    apply();
  }

  // map
  var mapEl = document.getElementById("map");
  if (mapEl && window.L) {
    var map = L.map(mapEl, { scrollWheelZoom: false }).setView([44.2, 33.5], 6);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 10, minZoom: 4,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(map);
    var pts = window.BSW_POINTS || [];
    var max = pts.reduce(function (m, p) { return Math.max(m, p.count); }, 1);
    pts.forEach(function (p) {
      L.circleMarker([p.lat, p.lon], {
        radius: 6 + 22 * Math.sqrt(p.count / max),
        color: "#ffffff", weight: 2, fillColor: "#d7263d", fillOpacity: 0.75
      }).addTo(map).bindTooltip("<b>" + p.name + "</b><br>" + p.count + " " + (window.BSW_MENTIONS || ""));
    });
  } else if (mapEl) {
    mapEl.hidden = true;
  }
})();

/* contact form: send in the background; if the form service is unreachable, open the email app */
(function () {
  var form = document.getElementById("contact-form");
  if (!form || !window.fetch) return;
  var status = document.getElementById("form-status");
  var btn = form.querySelector("button[type=submit]");
  function mailtoFallback(data) {
    var body = data.message + "\n\n— " + data.name + " <" + data.email + ">";
    status.textContent = form.dataset.fallback;
    setTimeout(function () {
      location.href = "mailto:" + form.dataset.email + "?subject=" + encodeURIComponent("Black Sea Way: " + data.topic) +
        "&body=" + encodeURIComponent(body);
    }, 1200);
  }
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    if (form.botcheck && form.botcheck.checked) return;
    var data = { access_key: form.access_key.value, subject: form.subject.value, from_name: form.from_name.value,
                 name: form.name.value, email: form.email.value, topic: form.topic.value,
                 message: form.message.value };
    btn.disabled = true; status.textContent = form.dataset.sending;
    var ctrl = window.AbortController ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, 15000);
    fetch(form.dataset.ajax, { method: "POST", headers: { "Content-Type": "application/json", "Accept": "application/json" },
                               body: JSON.stringify(data), signal: ctrl ? ctrl.signal : undefined })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        clearTimeout(timer);
        if (res.success === true || String(res.success) === "true") { location.href = form.dataset.thanks; }
        else { btn.disabled = false; mailtoFallback(data); }
      })
      .catch(function () { clearTimeout(timer); btn.disabled = false; mailtoFallback(data); });
  });
})();

/* Black Sea Way: site search (index built per language by scripts/build.py) */
(function () {
  "use strict";
  var list = document.getElementById("search-results");
  if (!list) return;
  var input = document.getElementById("site-q");
  var countEl = document.getElementById("search-count");
  var emptyEl = document.getElementById("search-empty");
  var chips = document.querySelectorAll(".search-kinds .chip");
  var ds = list.dataset, base = ds.base || "/", index = null, kind = "";
  var params = new URLSearchParams(location.search);
  input.value = params.get("q") || "";
  if (params.get("k")) kind = params.get("k");

  function norm(s) {
    return (s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
      .replace(/[şș]/g, "s").replace(/[ţț]/g, "t");
  }
  function esc(s) {
    return (s || "").replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; });
  }
  function highlight(text, terms) {
    var out = esc(text);
    terms.forEach(function (t) {
      if (t.length < 2) return;
      var re = new RegExp("(" + t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi");
      out = out.replace(re, "<mark>$1</mark>");
    });
    return out;
  }
  function snippet(e, terms) {
    var s = e.s || "";
    if (s && terms.some(function (t) { return norm(s).indexOf(t) >= 0; })) return s;
    var x = e.x || "", nx = norm(x), pos = -1;
    terms.forEach(function (t) { var p = nx.indexOf(t); if (p >= 0 && (pos < 0 || p < pos)) pos = p; });
    if (pos < 0) return s;
    var start = Math.max(0, pos - 80);
    return (start ? "…" : "") + x.substr(start, 220) + (start + 220 < x.length ? "…" : "");
  }
  function run() {
    var q = input.value.trim();
    var terms = norm(q).split(/\s+/).filter(Boolean);
    chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c.dataset.kind === kind)); });
    var url = new URL(location.href);
    if (q) url.searchParams.set("q", q); else url.searchParams.delete("q");
    if (kind) url.searchParams.set("k", kind); else url.searchParams.delete("k");
    history.replaceState(null, "", url);
    list.innerHTML = ""; emptyEl.hidden = true; countEl.textContent = "";
    if (!terms.length || !index) return;
    var hits = [];
    index.forEach(function (e) {
      if (kind && kind.indexOf(e.k) < 0) return;
      var nt = norm(e.t), ns = norm(e.s), nx = norm(e.x), score = 0;
      for (var i = 0; i < terms.length; i++) {
        var t = terms[i];
        if (nt.indexOf(t) >= 0) score += 5;
        else if (ns.indexOf(t) >= 0) score += 3;
        else if (nx.indexOf(t) >= 0) score += 1;
        else return;
      }
      if (e.k !== "m") score += 2;   // newsroom content first
      hits.push({ e: e, score: score });
    });
    hits.sort(function (a, b) { return b.score - a.score || (b.e.d || "").localeCompare(a.e.d || ""); });
    countEl.textContent = hits.length + " " + ds.lCount;
    emptyEl.hidden = hits.length > 0;
    hits.slice(0, 60).forEach(function (h) {
      var e = h.e, ext = e.k === "m", li = document.createElement("li");
      var href = ext ? e.u : base + e.u;
      var label = ds["l" + e.k.toUpperCase()] || "";
      li.innerHTML = '<span class="kicker">' + esc(label) + "</span>" +
        '<h2><a href="' + esc(href) + '"' + (ext ? ' target="_blank" rel="noopener nofollow"' : "") + ">" + highlight(e.t, terms) + "</a></h2>" +
        (snippet(e, terms) ? "<p>" + highlight(snippet(e, terms), terms) + "</p>" : "") +
        '<div class="meta">' + (e.src ? '<span class="src">' + esc(e.src) + "</span>" + (e.d ? " · " : "") : "") + esc(e.d || "") + "</div>";
      list.appendChild(li);
    });
  }
  var timer;
  input.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(run, 150); });
  input.form.addEventListener("submit", function (ev) { ev.preventDefault(); run(); });
  chips.forEach(function (c) { c.addEventListener("click", function () { kind = c.dataset.kind; run(); }); });
  fetch(ds.index).then(function (r) { return r.json(); }).then(function (data) { index = data; run(); })
    .catch(function () { countEl.textContent = ""; });
  if (!input.value) input.focus();
})();
