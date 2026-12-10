/* Gulf of Finland Maritime Risk Monitor — map, dossier, alerts, filters, exports, live AIS (Digitraffic MQTT). */
(function () {
  "use strict";
  const T = JSON.parse(document.getElementById("gof-i18n").textContent);
  const C = JSON.parse(document.getElementById("gof-cfg").textContent);
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const COLORS = { red: "#c4182b", yellow: "#c98a00", green: "#2e7d46" };
  const locale = { en: "en-GB", ro: "ro-RO", bg: "bg-BG", fi: "fi-FI", et: "et-EE", lt: "lt-LT" }[C.lang] || "en-GB";
  const fmt = (iso) => (iso ? new Date(typeof iso === "number" ? iso * 1000 : iso).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–");
  const drawer = $("#gof-drawer");
  document.body.appendChild(drawer); // so the print view can show only the dossier

  let data = { vessels: [], incidents: [], stats: {} };
  let tracks = null;
  let filter = "all", query = "", period = "week", openMmsi = null, trackDays = 30;
  const markers = {};
  const live = { n: 0 };

  // ---------- map ----------
  const map = L.map("gof-map", { zoomSnap: 0.5, worldCopyJump: false }).fitBounds([[59.2, 22.6], [60.75, 30.4]]);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 14, attribution: "© OpenStreetMap" }).addTo(map);
  const sea = L.tileLayer("https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png", { maxZoom: 16, attribution: "© OpenSeaMap" });
  const groups = { gate: L.layerGroup(), ferry: L.layerGroup(), cables: L.layerGroup(), ports: L.layerGroup(), jam: L.layerGroup(), sea: sea };
  const shipLayer = L.layerGroup().addTo(map);
  const trackLayer = L.layerGroup().addTo(map);
  const ll = (p) => [p[1], p[0]];

  function drawLayers(Ly) {
    if (!Ly) return;
    groups.gate.clearLayers(); groups.ferry.clearLayers(); groups.cables.clearLayers(); groups.ports.clearLayers(); groups.jam.clearLayers();
    L.polyline(Ly.gate.line.map(ll), { color: "#00142f", weight: 2, dashArray: "6 4" }).bindTooltip(esc(Ly.gate.name)).addTo(groups.gate);
    L.polyline(Ly.ferry.line.map(ll), { color: "#0b4a8a", weight: 14, opacity: 0.18 }).bindTooltip(esc(Ly.ferry.name)).addTo(groups.ferry);
    Ly.cables.forEach((c) => L.polyline(c.line.map(ll), { color: "#7a3fb7", weight: 3, opacity: 0.85 }).bindTooltip(esc(c.name) + " (≈)").addTo(groups.cables));
    Ly.ports.forEach((p) => L.circle(ll(p.center), { radius: p.radius_km * 1000, color: "#c4182b", weight: 1, fillOpacity: 0.06 }).bindTooltip(esc(p.name)).addTo(groups.ports));
    ((Ly.jamming || {}).cells || []).forEach((c) => L.polygon(c.poly, { stroke: false, fillColor: c.share > 0.1 ? "#c4182b" : "#e2a300", fillOpacity: 0.28 })
      .bindTooltip(`GPSJam ${esc(Ly.jamming.date)}: ${(c.share * 100).toFixed(0)}%`).addTo(groups.jam));
    $$(".gof-layers input").forEach((cb) => toggleLayer(cb));
  }
  function toggleLayer(cb) {
    const g = groups[cb.dataset.layer];
    if (!g) return;
    if (cb.checked) g.addTo(map); else map.removeLayer(g);
  }
  $$(".gof-layers input").forEach((cb) => cb.addEventListener("change", () => toggleLayer(cb)));

  function shipIcon(v) {
    const col = COLORS[v.tier] || COLORS.green;
    const hd = v.heading != null ? v.heading : v.cog;
    const rot = hd == null ? 0 : hd;
    const shape = hd == null || (v.sog || 0) < 0.5
      ? `<circle cx="11" cy="11" r="6" fill="${col}" stroke="#fff" stroke-width="2"/>`
      : `<path d="M11 1 L18 20 L11 15 L4 20 Z" fill="${col}" stroke="#fff" stroke-width="1.6" transform="rotate(${rot} 11 11)"/>`;
    const ring = v.dark ? `<circle cx="11" cy="11" r="10" fill="none" stroke="#111" stroke-width="1.5" stroke-dasharray="3 2"/>` : "";
    return L.divIcon({ className: "ship-ico", iconSize: [22, 22], iconAnchor: [11, 11], html: `<svg width="22" height="22" viewBox="0 0 22 22">${ring}${shape}</svg>` });
  }

  // ---------- filters ----------
  function matches(v) {
    if (query) {
      const hay = [v.name, v.imo, v.mmsi, v.flag, v.callsign, (v.sanction_rec || {}).aliases, (v.facts || {}).note].join(" ").toLowerCase();
      if (!hay.includes(query)) return false;
    }
    switch (filter) {
      case "red": return v.tier === "red";
      case "eu": return (v.sanctions || []).includes("EU");
      case "ru": return !!(v.inferred_destination || {}).russian;
      case "noice": return ((v.facts || {}).ice_class || "").toLowerCase() === "none" && /ust-luga/i.test((v.inferred_destination || {}).name || "");
      case "dark": return !!v.dark;
      default: return true;
    }
  }

  function render() {
    shipLayer.clearLayers();
    Object.keys(markers).forEach((k) => delete markers[k]);
    const shown = sortRows(data.vessels.filter(matches));
    shown.slice().reverse().forEach((v) => {
      if (!v.pos) return;
      const m = L.marker(ll(v.pos), { icon: shipIcon(v), keyboard: true, title: v.name || v.mmsi, zIndexOffset: (v.score || 0) * 10 })
        .bindTooltip(`<b>${esc(v.name || v.mmsi)}</b> · ${esc(T.tiers[v.tier])} ${v.score}`)
        .on("click", () => openDossier(v.mmsi));
      m.addTo(shipLayer);
      markers[v.mmsi] = m;
    });
    $("#gof-rows").innerHTML = shown.length ? shown.map((v) => `<tr data-m="${esc(v.mmsi)}" tabindex="0">
      <td><span class="dot ${esc(v.tier)}"></span>${esc(v.name || v.mmsi)}${v.dark ? " ⚫" : ""}<br>${badges(v)}</td><td>${esc(v.imo || "–")}</td><td>${esc(v.flag || "–")}</td>
      <td><span class="badge tier-${esc(v.tier)}">${v.score}</span></td><td>${esc((v.inferred_destination || {}).name || "–")}</td>
      <td>${v.laden ? esc(T.laden) : "–"}</td><td>${fmt(v.ts)}</td></tr>`).join("")
      : `<tr><td colspan="7">${esc(T.no_vessels)}</td></tr>`;
    $$("#gof-rows tr[data-m]").forEach((tr) => {
      tr.addEventListener("click", () => openDossier(tr.dataset.m, true));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") openDossier(tr.dataset.m, true); });
    });
  }

  let sortKey = "score", sortDir = -1;
  const sortVal = {
    name: (v) => (v.name || "").toLowerCase(), imo: (v) => v.imo || "", flag: (v) => v.flag || "", score: (v) => v.score || 0,
    dest: (v) => ((v.inferred_destination || {}).name || "").toLowerCase(), status: (v) => (v.laden ? 1 : 0), ts: (v) => v.ts || 0,
  };
  function sortRows(list) {
    const f = sortVal[sortKey];
    return list.slice().sort((a, b) => { const x = f(a), y = f(b); return (x > y ? 1 : x < y ? -1 : 0) * sortDir || (b.score || 0) - (a.score || 0); });
  }
  $$(".sortbtn").forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.sort;
    sortDir = k === sortKey ? -sortDir : (k === "score" || k === "ts" ? -1 : 1);
    sortKey = k;
    $$(".sortbtn").forEach((x) => x.classList.remove("asc", "desc"));
    b.classList.add(sortDir > 0 ? "asc" : "desc");
    render();
  }));

  function renderAlerts() {
    const list = data.incidents.slice().reverse().slice(0, 120);
    $("#gof-alerts").innerHTML = list.length ? list.map((i) => `<li tabindex="0" data-m="${esc(i.mmsi)}" data-lat="${i.lat}" data-lon="${i.lon}">
      <time>${fmt(i.t)}</time><span class="ty">${esc(T.types[i.type] || i.type)}</span><br>
      ${esc(i.name || (i.mmsi === "all" ? "" : "MMSI " + i.mmsi))} ${i.mmsi !== "all" ? `<span class="badge tier-${esc(i.tier)}">${i.score}</span>` : ""}
      <br><span class="muted">${esc(i.detail)}</span></li>`).join("") : `<li>${esc(T.no_alerts)}</li>`;
    $$("#gof-alerts li[data-lat]").forEach((li) => {
      const go = () => {
        map.setView([+li.dataset.lat, +li.dataset.lon], 10);
        if (data.vessels.some((v) => v.mmsi === li.dataset.m)) openDossier(li.dataset.m);
      };
      li.addEventListener("click", go);
      li.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
    });
  }

  function renderStats() {
    const s = (data.stats || {})[period] || {};
    const tiles = [["red_ships", T.s_red_ships], ["dark", T.s_dark], ["laden", T.s_laden_all], ["laden_uninsured", T.s_laden], ["cable", T.s_cable], ["entries_risky", T.s_entries_risky]];
    $("#gof-tiles").innerHTML = tiles.map(([k, label]) => `<div class="gof-tile"><b>${s[k] != null ? s[k] : "–"}</b><span>${esc(label)}${k === "laden_uninsured" && s.laden_uninsured_t ? ` (~${Math.round(s.laden_uninsured_t / 1000)}k ${esc(T.s_laden_t)})` : ""}</span></div>`).join("");
  }

  function renderStatus() {
    const f = data.feed || {};
    const parts = [`${esc(T.updated)}: ${fmt(data.updated)}`];
    parts.push(f.ok === false ? `<span class="bad">${esc(T.feed_bad)}</span>` : esc(T.feed_ok));
    if (live.n) parts.push(`<span class="live">● ${esc(T.live)}</span>`);
    const snap = data.updated ? new Date(data.updated).toISOString().slice(11, 16) + " UTC" : "–";
    $("#gof-live").innerHTML = live.n ? `🟢 ${esc(T.live_on)}` : `🟡 ${esc(T.live_off)} (${snap})`;
    if (data.since) parts.push(`${esc(T.since)} ${fmt(data.since)}`);
    $("#gof-status").innerHTML = parts.join(" · ");
  }

  function renderWeights() {
    const w = C.weights || {};
    $("#gof-weights").innerHTML = ["sanctioned", "false_flag", "no_ig_pi", "old_tanker", "no_ice_class_winter", "sanctioned_owner_manager", "sanctioned_captain_link", "ais_gaps"].map((k) => `<tr><td>${esc(T.factors[k])}</td><td>+${w[k] || 0} ${esc(T.points)}</td></tr>`).join("");
  }

  // ---------- dossier ----------
  async function loadTracks() {
    if (tracks) return tracks;
    try { tracks = await (await fetch(C.tracks, { cache: "no-cache" })).json(); } catch (e) { tracks = {}; }
    return tracks;
  }

  function drawTrack(v) {
    trackLayer.clearLayers();
    const pts = ((tracks || {})[v.mmsi] || []).filter((p) => p[0] >= Date.now() / 1000 - trackDays * 86400);
    let seg = [], prev = null;
    const flush = () => { if (seg.length > 1) L.polyline(seg, { color: COLORS[v.tier], weight: 2.5 }).addTo(trackLayer); seg = []; };
    pts.forEach((p) => {
      if (p[3]) { L.circleMarker([p[2], p[1]], { radius: 3, color: "#c4182b", weight: 1 }).bindTooltip("spoofing?").addTo(trackLayer); return; }
      if (prev && p[0] - prev[0] > 2 * 3600) {
        flush();
        L.polyline([[prev[2], prev[1]], [p[2], p[1]]], { color: "#c4182b", weight: 2, dashArray: "4 5" }).bindTooltip(`AIS gap ${((p[0] - prev[0]) / 3600).toFixed(1)} h`).addTo(trackLayer);
      }
      seg.push([p[2], p[1]]);
      prev = p;
    });
    flush();
  }

  const LEGAL = ["EU", "US", "UK"];
  // every list the ship is or ever was on; a list it has left is shown as "former"
  function badges(v) {
    const now = new Set(v.sanctions || []);
    return [...new Set([...(v.sanctions_ever || []), ...now])].sort((a, b) => (now.has(b) - now.has(a)) || (LEGAL.includes(b) - LEGAL.includes(a)))
      .map((p) => `<span class="sbadge ${now.has(p) ? (LEGAL.includes(p) ? "legal" : "listed") : "past"}">${esc((T.badges || {})[p] || p)}${now.has(p) ? "" : " · " + esc(T.sanc_past || "former")}</span>`).join("");
  }
  const day = (d) => (d ? new Date(d + "T00:00:00Z").toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "");
  function sanctionNote(v) {
    const h = v.sanction_history || [];
    if (!h.length) return "";
    return `<div class="gof-sanc"><b>${esc(T.sanc_hist)}</b><ul>${h.map((x) => `<li>${esc((T.badges || {})[x.p] || x.p)}: ${
      x.since ? esc(T.sanc_since) + " " + esc(day(x.since)) : esc(T.sanc_nodate)}${x.until ? ` · ${esc(T.sanc_ended)} ${esc(day(x.until))}` : ""}</li>`).join("")}</ul></div>`;
  }
  function shipUrl(v) {
    return location.origin + location.pathname + (v.imo ? "?imo=" + v.imo : "?mmsi=" + v.mmsi);
  }

  function row(k, v) { return v == null || v === "" ? "" : `<dt>${esc(k)}</dt><dd>${v}</dd>`; }

  async function openDossier(mmsi, pan) {
    const v = data.vessels.find((x) => String(x.mmsi) === String(mmsi));
    if (!v) return;
    openMmsi = v.mmsi;
    history.replaceState(null, "", v.imo ? "?imo=" + v.imo : "?mmsi=" + v.mmsi);
    if (pan && v.pos) map.setView(ll(v.pos), Math.max(map.getZoom(), 9));
    const fx = v.facts || {}, sr = v.sanction_rec || {}, d = v.inferred_destination || {};
    const br = (v.breakdown || []).map((b) => `<li class="${b.status === "yes" ? "hit" : b.status === "unknown" ? "unk" : ""}">
      <span>${esc(T.factors[b.key] || b.key)}${b.detail ? `<small>${esc(b.detail)}</small>` : ""}</span>
      <span>${b.status === "yes" ? "+" + b.points : esc(T.st[b.status] || b.status)}</span></li>`).join("");
    const links = [];
    if (sr.url) links.push(`<li><a href="${esc(sr.url)}" target="_blank" rel="noopener">${esc(T.sanction_rec)}</a> (${esc((v.sanctions || []).join(", ") || sr.risk || "")})</li>`);
    if (sr.gur) links.push(`<li><a href="https://war-sanctions.gur.gov.ua/en/transport/shadow-fleet" target="_blank" rel="noopener">${esc(T.gur)}</a></li>`);
    (fx.captain_links || []).forEach((u) => links.push(`<li><a href="${esc(u)}" target="_blank" rel="noopener">${esc(T.factors.sanctioned_captain_link)}</a></li>`));
    if (fx.source_url) links.push(`<li><a href="${esc(fx.source_url)}" target="_blank" rel="noopener">${esc(T.facts_src)}</a>${fx.note ? " – " + esc(fx.note) : ""}</li>`);
    if (v.imo) links.push(`<li><a href="https://www.marinetraffic.com/en/ais/details/ships/imo:${esc(v.imo)}" target="_blank" rel="noopener">MarineTraffic</a> · <a href="https://www.vesselfinder.com/vessels/details/${esc(v.imo)}" target="_blank" rel="noopener">VesselFinder</a></li>`);
    $("#gof-dossier").innerHTML = `
      <button type="button" class="linkbtn close" id="gof-close">✕ ${esc(T.close)}</button>
      <span class="kicker">${esc(T.dossier_for)}</span>
      <figure class="gof-photo" id="gof-photo" aria-busy="true"></figure>
      <h2 id="gof-d-title">${esc(v.name || "MMSI " + v.mmsi)}</h2>
      <p><span class="gof-score" style="color:${COLORS[v.tier]}">${v.score}</span>/100 · <b>${esc(T.tiers[v.tier])}</b></p>
      ${v.dark ? `<div class="gof-warn">⚫ ${esc(T.dark_now)} – ${fmt(v.ts)}</div>` : ""}
      ${v.false_flag_reason ? `<div class="gof-warn">⚑ ${esc(v.false_flag_reason)}</div>` : ""}
      ${(v.sanctions_ever || v.sanctions || []).length ? `<p>${badges(v)}</p>${sanctionNote(v)}` : ""}
      ${v.flag_warning ? `<div class="gof-warn">⚑ ${esc(T.flag_change)}: ${esc(v.flag_warning)}</div>` : ""}
      ${(v.tags || []).length ? `<p>${v.tags.map((t) => `<span class="badge tier-red">${esc(T.tags[t] || t)}</span>`).join(" ")}</p>` : ""}
      ${v.watch ? `<div class="gof-warn">👁 ${esc(T.watch)}: ${esc(v.watch)}</div>` : ""}
      <h3>${esc(T.identity)}</h3><dl>
        ${row(T.imo, esc(v.imo || T.unknown))}${row(T.mmsi, esc(v.mmsi))}${row(T.flag, esc(v.flag || T.unknown))}${row(T.callsign, esc(v.callsign))}
        ${row(T.type, esc(v.ship_type))}${row(T.draught, v.draught != null ? esc(v.draught) + " m" : "")}
        ${row(T.speed, `${v.sog != null ? esc(v.sog) + " kn" : "–"} / ${v.cog != null ? esc(Math.round(v.cog)) + "°" : "–"}`)}
        ${row(T.dest_ais, esc(v.destination || "–"))}${row(T.dest_real, `<b>${esc(d.name || "–")}</b> <small class="muted">(${esc(d.how || "")})</small>`)}
        ${row(T.cargo, v.laden ? `<b>${esc(T.laden)}</b>` : esc(T.ballast))}
        ${row(T.entered, v.entry ? fmt(v.entry.t) + (v.entry.draught ? `, ${esc(v.entry.draught)} m` : "") : "")}
        ${row(T.gaps30, esc(v.gaps_30d))}${row(T.th_seen, fmt(v.ts))}
      </dl>
      <h3>${esc(T.why)}</h3><ul class="gof-break">${br}</ul>
      ${links.length ? `<h3>${esc(T.links)}</h3><ul>${links.join("")}</ul>` : ""}
      <h3>${esc(T.track)}</h3>
      <div class="gof-period">${[7, 30, 90].map((n) => `<button type="button" class="chip${n === trackDays ? " on" : ""}" data-days="${n}">${n} ${esc(T.days)}</button>`).join("")}</div>
      <p class="note">${esc(T.gaps_note)}</p>
      <div class="gof-actions"><button type="button" class="chip" id="gof-csv-one">${esc(T.csv_one)}</button><button type="button" class="chip" id="gof-pdf">${esc(T.pdf_one)}</button><button type="button" class="chip" id="gof-link">🔗 ${esc(T.copy_link)}</button></div>
      <p class="gof-disclaimer">${esc(T.disclaimer)}<br>${esc(T.generated)}: ${new Date().toISOString().slice(0, 16).replace("T", " ")} UTC · ${esc(shipUrl(v))}</p>`;
    drawer.hidden = false;
    $("#gof-close").addEventListener("click", closeDossier);
    $$("[data-days]", drawer).forEach((b) => b.addEventListener("click", () => {
      trackDays = +b.dataset.days;
      $$("[data-days]", drawer).forEach((x) => x.classList.toggle("on", x === b));
      drawTrack(v);
    }));
    $("#gof-csv-one").addEventListener("click", () => exportOne(v));
    $("#gof-link").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      try { await navigator.clipboard.writeText(shipUrl(v)); } catch (err) { prompt(T.copy_link, shipUrl(v)); return; }
      btn.textContent = "✓ " + T.copied;
    });
    $("#gof-pdf").addEventListener("click", () => { document.body.classList.add("gof-print"); window.print(); setTimeout(() => document.body.classList.remove("gof-print"), 500); });
    $("#gof-close").focus();
    loadPhoto(v);
    await loadTracks();
    drawTrack(v);
  }

  // ---------- ship photo: editor's photo, else Wikimedia Commons (category "IMO nnnnnnn"), else search links ----------
  const photoCache = {};
  const strip = (h) => { const d = document.createElement("div"); d.innerHTML = h || ""; return d.textContent.trim(); };
  async function commonsPhoto(imo) {
    const api = "https://commons.wikimedia.org/w/api.php?format=json&origin=*&action=query";
    const ii = "&prop=imageinfo&iiprop=url|extmetadata&iiurlwidth=640";
    const pick = (r) => Object.values(((r || {}).query || {}).pages || {})
      .filter((p) => p.imageinfo && /\.(jpe?g|png|webp)$/i.test(p.title))
      .sort((a, b) => (a.index || 0) - (b.index || 0));
    const get = async (u) => { try { return await (await fetch(u)).json(); } catch (e) { return null; } };
    const inCat = async (cat) => pick(await get(`${api}&generator=categorymembers&gcmtitle=${encodeURIComponent(cat)}&gcmtype=file&gcmlimit=10${ii}`));
    let list = [];
    // 1) Commons category "IMO nnnnnnn" and its sub-categories (usually named after the ship)
    const cat = `Category:IMO ${imo}`;
    list = await inCat(cat);
    if (!list.length) {
      const r = await get(`${api}&list=categorymembers&cmtitle=${encodeURIComponent(cat)}&cmtype=subcat&cmlimit=5`);
      for (const c of (((r || {}).query || {}).categorymembers || [])) { list = await inCat(c.title); if (list.length) break; }
    }
    // 2) Wikidata item with this IMO number (property P458) and its image (P18) or Commons category (P373)
    if (!list.length) {
      const q = await get(`https://www.wikidata.org/w/api.php?action=query&list=search&srsearch=${encodeURIComponent("haswbstatement:P458=" + imo)}&format=json&origin=*`);
      const qid = ((((q || {}).query || {}).search || [])[0] || {}).title;
      if (qid) {
        const e = await get(`https://www.wikidata.org/w/api.php?action=wbgetclaims&entity=${qid}&format=json&origin=*`);
        const cl = (e || {}).claims || {};
        const val = (p) => ((((cl[p] || [])[0] || {}).mainsnak || {}).datavalue || {}).value;
        if (val("P18")) list = pick(await get(`${api}&titles=${encodeURIComponent("File:" + val("P18"))}${ii}`));
        if (!list.length && val("P373")) list = await inCat("Category:" + val("P373"));
      }
    }
    // 3) full-text search of Commons file pages; keep only files whose title, description or categories
    //    literally say "IMO <number>" (a bare 7-digit number can match unrelated photos)
    if (!list.length) {
      const re = new RegExp("IMO[\\s_:#.-]*" + imo + "(?!\\d)", "i");
      list = pick(await get(`${api}&generator=search&gsrnamespace=6&gsrlimit=10&gsrsearch=${encodeURIComponent('"IMO ' + imo + '"')}${ii}`))
        .filter((p) => {
          const md = p.imageinfo[0].extmetadata || {};
          return re.test([p.title, strip((md.ImageDescription || {}).value), strip((md.ObjectName || {}).value), (md.Categories || {}).value].join(" "));
        });
    }
    if (!list.length) return null;
    const f = list[0].imageinfo[0], md = f.extmetadata || {};
    return { src: f.thumburl || f.url, link: f.descriptionurl,
      credit: [strip((md.Artist || {}).value), (md.LicenseShortName || {}).value, "Wikimedia Commons"].filter(Boolean).join(" · ") };
  }
  async function loadPhoto(v) {
    const box = $("#gof-photo");
    if (!box) return;
    const fx = v.facts || {};
    let ph = null;
    if (fx.photo_url) ph = { src: fx.photo_url, credit: fx.photo_credit || "", link: fx.photo_url };
    else if (v.imo) {
      if (!(v.imo in photoCache)) { try { photoCache[v.imo] = await commonsPhoto(v.imo); } catch (e) { photoCache[v.imo] = null; } }
      ph = photoCache[v.imo];
    }
    if (String(openMmsi) !== String(v.mmsi) || !$("#gof-photo")) return; // another ship was opened meanwhile
    box.removeAttribute("aria-busy");
    if (ph) {
      box.innerHTML = `<a href="${esc(ph.link)}" target="_blank" rel="noopener"><img src="${esc(ph.src)}" alt="${esc(v.name || "")}" loading="lazy" referrerpolicy="no-referrer"></a>` +
        `<figcaption>${esc(T.photo)}: ${esc(ph.credit)}</figcaption>`;
      $("img", box).addEventListener("error", () => noPhoto(box, v));
    } else noPhoto(box, v);
  }
  function noPhoto(box, v) {
    box.classList.add("empty");
    box.innerHTML = v.imo ? `<span>📷 ${esc(T.no_photo)}:</span> <a href="https://www.shipspotting.com/photos/gallery?imo=${esc(v.imo)}" target="_blank" rel="noopener">ShipSpotting</a> · ` +
      `<a href="https://www.balticshipping.com/vessel/imo/${esc(v.imo)}" target="_blank" rel="noopener">BalticShipping</a> · ` +
      `<a href="https://commons.wikimedia.org/wiki/Category:IMO_${esc(v.imo)}" target="_blank" rel="noopener">Wikimedia</a>` : `📷 ${esc(T.no_photo)}`;
  }
  function closeDossier() {
    drawer.hidden = true; openMmsi = null; trackLayer.clearLayers();
    history.replaceState(null, "", location.pathname);
  }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !drawer.hidden) closeDossier(); });

  // ---------- exports ----------
  const csvCell = (x) => { const s = String(x == null ? "" : x); return /[",\n;]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
  function download(name, rows) {
    const text = "﻿" + rows.map((r) => r.map(csvCell).join(",")).join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
    a.download = name; document.body.appendChild(a); a.click(); a.remove();
  }
  const stamp = () => new Date().toISOString().slice(0, 10);
  $("#gof-csv-all").addEventListener("click", () => download(`gulf-of-finland-vessels-${stamp()}.csv`,
    [["name", "imo", "mmsi", "flag", "score", "tier", "sanctions", "inferred_destination", "ais_destination", "laden", "draught_m", "lat", "lon", "last_ais_utc", "dark", "ais_gaps_30d"]]
      .concat(data.vessels.filter(matches).map((v) => [v.name, v.imo, v.mmsi, v.flag, v.score, v.tier, (v.sanctions_ever || v.sanctions || []).join(" "), (v.inferred_destination || {}).name,
        v.destination, v.laden, v.draught, v.pos && v.pos[1], v.pos && v.pos[0], v.ts && new Date(v.ts * 1000).toISOString(), v.dark, v.gaps_30d]))
      .concat([[], [T.disclaimer], [T.sources]])));
  $("#gof-csv-inc").addEventListener("click", () => download(`gulf-of-finland-incidents-${stamp()}.csv`,
    [["time_utc", "type", "name", "imo", "mmsi", "score", "tier", "lat", "lon", "detail"]]
      .concat(data.incidents.map((i) => [i.t, T.types[i.type] || i.type, i.name, i.imo, i.mmsi, i.score, i.tier, i.lat, i.lon, i.detail]))
      .concat([[], [T.disclaimer], [T.sources]])));
  async function exportOne(v) {
    await loadTracks();
    const rows = [[T.dossier_for, v.name], ["IMO", v.imo], ["MMSI", v.mmsi], [T.flag, v.flag], [T.risk, v.score + "/100 " + T.tiers[v.tier]],
      [T.dest_ais, v.destination], [T.dest_real, (v.inferred_destination || {}).name], [T.cargo, v.laden ? T.laden : T.ballast],
      [T.sanction_rec, (v.sanction_rec || {}).url || ""], [], [T.why, "points", "status", "detail"]]
      .concat((v.breakdown || []).map((b) => [T.factors[b.key] || b.key, b.points, b.status, b.detail]))
      .concat([[], ["time_utc", "lat", "lon", "suspected_spoofing"]])
      .concat(((tracks || {})[v.mmsi] || []).map((p) => [new Date(p[0] * 1000).toISOString(), p[2], p[1], p[3] ? "yes" : ""]))
      .concat([[], [T.disclaimer], [T.sources], [shipUrl(v)]]);
    download(`dossier-${(v.name || v.mmsi).replace(/\W+/g, "-")}-${stamp()}.csv`, rows);
  }

  // ---------- controls ----------
  $$("[data-filter]").forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.filter; $$("[data-filter]").forEach((x) => x.classList.toggle("on", x === b)); render();
  }));
  $$("[data-period]").forEach((b) => b.addEventListener("click", () => {
    period = b.dataset.period; $$("[data-period]").forEach((x) => x.classList.toggle("on", x === b)); renderStats();
  }));
  let qt;
  $("#gof-q").addEventListener("input", (e) => { clearTimeout(qt); qt = setTimeout(() => { query = e.target.value.trim().toLowerCase(); render(); }, 150); });

  // ---------- live positions (Digitraffic MQTT over WebSocket) ----------
  function startLive() {
    if (!window.mqtt || !data.vessels.length) return;
    try {
      const client = window.mqtt.connect("wss://meri.digitraffic.fi:443/mqtt", { clientId: "bsw_" + Math.random().toString(16).slice(2, 10), reconnectPeriod: 15000, connectTimeout: 10000 });
      client.on("connect", () => data.vessels.slice(0, 200).forEach((v) => client.subscribe(`vessels-v2/${v.mmsi}/location`)));
      client.on("message", (topic, payload) => {
        let m; try { m = JSON.parse(payload.toString()); } catch (e) { return; }
        const mmsi = topic.split("/")[1];
        const v = data.vessels.find((x) => String(x.mmsi) === mmsi);
        if (!v || m.lat == null || m.lon == null) return;
        // same sanity check as the server: ignore jumps that imply > 35 knots
        if (v.pos && v.ts && m.time > v.ts) {
          const dkm = haversine(v.pos, [m.lon, m.lat]), h = (m.time - v.ts) / 3600;
          if (h > 0 && dkm / 1.852 / h > 35) return;
        }
        Object.assign(v, { pos: [m.lon, m.lat], sog: m.sog, cog: m.cog, heading: m.heading === 511 ? null : m.heading, ts: m.time, dark: false });
        const mk = markers[v.mmsi];
        if (mk) { mk.setLatLng(ll(v.pos)); mk.setIcon(shipIcon(v)); }
        if (!live.n++) renderStatus();
      });
    } catch (e) { /* live layer is optional */ }
  }
  function haversine(a, b) {
    const r = Math.PI / 180, dLat = (b[1] - a[1]) * r, dLon = (b[0] - a[0]) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * r) * Math.cos(b[1] * r) * Math.sin(dLon / 2) ** 2;
    return 12742 * Math.asin(Math.sqrt(h));
  }

  // ---------- load ----------
  async function load() {
    try { data = Object.assign({ vessels: [], incidents: [], stats: {} }, await (await fetch(C.data, { cache: "no-cache" })).json()); } catch (e) { /* keep empty */ }
    drawLayers(data.layers);
    renderStatus(); renderStats(); renderAlerts(); render();
    if (data.telegram) { const tg = $("#gof-tg"); tg.hidden = false; $("a", tg).href = data.telegram; }
    const qs = new URLSearchParams(location.search);
    const imo = qs.get("imo") || (location.hash.match(/imo=(\d+)/) || [])[1];
    const mmsi = qs.get("mmsi") || (location.hash.match(/(?:v|mmsi)=(\d+)/) || [])[1];
    const hit = data.vessels.find((x) => (imo && String(x.imo) === String(imo)) || (mmsi && String(x.mmsi) === String(mmsi)));
    if (hit) openDossier(hit.mmsi, true);
    else if (imo || mmsi) $("#gof-status").insertAdjacentHTML("beforeend", ` · <b>${esc(T.not_here)}</b> (${esc(imo ? "IMO " + imo : "MMSI " + mmsi)})`);
    if (window.mqtt) startLive(); else window.addEventListener("load", startLive);
  }
  const cf = $("#gof-copy-feed");
  if (cf) cf.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(cf.dataset.feed); cf.textContent = "✓ " + cf.dataset.done; }
    catch (e) { prompt("RSS", cf.dataset.feed); }
  });
  renderWeights();
  load();
  setInterval(async () => { // refresh the hourly snapshot without losing state
    try {
      const fresh = await (await fetch(C.data, { cache: "no-cache" })).json();
      if (fresh.updated && fresh.updated !== data.updated) { data = fresh; tracks = null; renderStatus(); renderStats(); renderAlerts(); render(); if (openMmsi) openDossier(openMmsi); }
    } catch (e) { /* offline */ }
  }, 10 * 60 * 1000);
})();
