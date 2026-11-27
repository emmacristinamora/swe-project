// app/static/app.js: map, night-safety layer, clicks for A and B, routes from /api/route

(async function () {
  const $ = id => document.getElementById(id);
  const meta = await (await fetch("/data/meta.json")).json();

  // === 1. STATE ===
  const state = { start: null, end: null, result: null, selected: "safest" };
  const MOON = '<svg viewBox="0 0 24 24"><path d="M12.3 2a9.9 9.9 0 1 0 9.7 12.2A7.8 7.8 0 0 1 12.3 2z"/></svg>';
  const WALK = '<svg viewBox="0 0 24 24"><path d="M13.5 5.5c1.1 0 2-.9 2-2s-.9-2-2-2-2 .9-2 2 .9 2 2 2zM9.8 8.9L7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3C14.8 12 16.8 13 19 13v-2c-1.9 0-3.5-1-4.3-2.4l-1-1.6c-.4-.6-1-1-1.7-1-.3 0-.5.1-.8.1L6 8.3V13h2V9.6l1.8-.7"/></svg>';
  const RAMP = [[0, "#d93025"], [35, "#f28b30"], [65, "#fdd663"], [100, "#a8dab5"]];  // red = less safe, light green = safer
  const scoreColour = s => { // same ramp as the map, for the little score pills
    for (let i = 1; i < RAMP.length; i++) if (s <= RAMP[i][0]) {
      const [a, ca] = RAMP[i - 1], [b, cb] = RAMP[i], t = (s - a) / (b - a);
      const mix = k => Math.round(parseInt(ca.substr(k, 2), 16) * (1 - t) + parseInt(cb.substr(k, 2), 16) * t);
      return `rgb(${mix(1)},${mix(3)},${mix(5)})`;
    }
    return RAMP[RAMP.length - 1][1];
  };
  // street names come from OpenStreetMap: always shown as text, never as HTML
  const escapeHtml = t => String(t).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const pill = s => `<span class="score-pill" style="background:${scoreColour(s)};color:${s > 30 ? "#202124" : "#fff"}">${s}</span>`;

  // === 2. MAP ===
  const map = new maplibregl.Map({
    container: "map",
    style: "https://tiles.openfreemap.org/styles/liberty",
    center: [meta.centre.lon, meta.centre.lat],
    zoom: 13,
    attributionControl: { compact: true, customAttribution: "Night safety: Safe Night Walks · data © OpenStreetMap contributors" }
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");

  const startEl = document.createElement("div"); startEl.className = "marker-start";
  const endEl = document.createElement("div"); endEl.className = "marker-end";
  endEl.innerHTML = '<svg viewBox="0 0 24 32"><path d="M12 0C5.4 0 0 5.4 0 12c0 9 12 20 12 20s12-11 12-20C24 5.4 18.6 0 12 0z" fill="#ea4335"/><circle cx="12" cy="12" r="4.5" fill="#a50e0e"/></svg>';
  const startMarker = new maplibregl.Marker({ element: startEl });
  const endMarker = new maplibregl.Marker({ element: endEl, anchor: "bottom" });

  map.on("load", () => {
    // put the night-safety layer under the street names, so the map stays readable
    const firstLabel = map.getStyle().layers.find(l => l.type === "symbol");
    map.addSource("hex", { type: "geojson", data: "/data/hexagons.geojson" });
    map.addLayer({
      id: "hex-fill", type: "fill", source: "hex",
      paint: {
        "fill-color": ["interpolate", ["linear"], ["get", "score"], ...RAMP.flat()],
        "fill-opacity": ["interpolate", ["linear"], ["zoom"], 11, ["interpolate", ["linear"], ["get", "score"], 0, 0.55, 100, 0.35],
                                                         16, ["interpolate", ["linear"], ["get", "score"], 0, 0.4, 100, 0.22]]
      }
    }, firstLabel && firstLabel.id);
    map.addSource("city", { type: "geojson", data: "/data/city.geojson" });
    map.addLayer({ id: "city-line", type: "line", source: "city", paint: { "line-color": "#6d28d9", "line-width": 1.5, "line-dasharray": [3, 2], "line-opacity": 0.7 } }, firstLabel && firstLabel.id);

    // routes: grey alternative under the blue selected one, worst stretch on top
    for (const id of ["route-alt", "route-main", "worst"]) map.addSource(id, { type: "geojson", data: emptyLine() });
    map.addLayer({ id: "route-alt-casing", type: "line", source: "route-alt", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#7b7f83", "line-width": 9 } });
    map.addLayer({ id: "route-alt", type: "line", source: "route-alt", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#bcc0c4", "line-width": 6 } });
    map.addLayer({ id: "route-main-casing", type: "line", source: "route-main", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#1967d2", "line-width": 10 } });
    map.addLayer({ id: "route-main", type: "line", source: "route-main", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#4285f4", "line-width": 7 } });
    map.addLayer({ id: "worst", type: "line", source: "worst", layout: { "line-cap": "round" }, paint: { "line-color": "#6d28d9", "line-width": 4, "line-dasharray": [1, 1.5] } });

    map.on("mousemove", "hex-fill", showTooltip);
    map.on("mouseleave", "hex-fill", () => { $("tooltip").hidden = true; });
    // first click sets the start, every later click moves the destination
    map.on("click", e => setPoint(state.start ? "end" : "start", e.lngLat.lat, e.lngLat.lng, "Dropped pin"));
  });

  const emptyLine = () => ({ type: "FeatureCollection", features: [] });
  const line = coords => ({ type: "FeatureCollection", features: coords ? [{ type: "Feature", geometry: { type: "LineString", coordinates: coords }, properties: {} }] : [] });

  // === 3. HOVER CARD ===
  function showTooltip(e) {
    const f = e.features[0].properties, tip = $("tooltip");
    const list = (text, cls) => text ? text.split(", ").map(t => `<li class="${cls}">${escapeHtml(t)}</li>`).join("") : "";
    tip.innerHTML = `<div class="t-score">${pill(f.score)} Safer than ${f.score}% of the city's walkable areas</div>
      <ul>${list(f.up, "up")}${list(f.down, "down")}</ul>`;
    tip.hidden = false;
    const r = map.getContainer().getBoundingClientRect();
    tip.style.left = Math.min(e.point.x + 14, r.width - 270) + "px";
    tip.style.top = Math.min(e.point.y + 14, r.height - 120) + "px";
  }

  // === 4. POINTS AND SEARCH ===
  function setPoint(which, lat, lon, label, route = true) {
    state[which] = { lat, lon, label };
    $(which === "start" ? "from" : "to").value = label === "Dropped pin" ? `Dropped pin (${lat.toFixed(5)}, ${lon.toFixed(5)})` : label;
    (which === "start" ? startMarker : endMarker).setLngLat([lon, lat]).addTo(map);
    $("empty").hidden = true;
    if (route && state.start && state.end) fetchRoutes(true);
  }

  function clearRoutes() {
    latest++;  // a route request still on its way must not draw any more
    state.result = null;
    drawRoutes();
    $("routes").innerHTML = "";
  }

  function clearPoint(which) {
    // the text no longer describes the old point: forget it, so no route is drawn from a place the field no longer shows
    if (!state[which]) return;
    state[which] = null;
    (which === "start" ? startMarker : endMarker).remove();
    clearRoutes();
    status("");
  }

  const geoTicket = { start: 0, end: 0 };
  async function geocode(which) {
    const field = $(which === "start" ? "from" : "to");
    const q = field.value.trim();
    if (!q || q.startsWith("Dropped pin")) return;
    const ticket = ++geoTicket[which];
    status("Searching…");
    let res, data;
    try {
      res = await fetch(`/api/geocode?q=${encodeURIComponent(q)}`);
      data = await res.json();
    } catch (err) {
      if (ticket === geoTicket[which]) status("Could not reach the server to search. Check that it is running and try again.", true);
      return;
    }
    // only the newest search of this field counts, and only if the field still shows what was searched
    if (ticket !== geoTicket[which] || field.value.trim() !== q) return;
    if (!res.ok) return status(data.error, true);
    status("");
    setPoint(which, data.lat, data.lon, data.label);
    if (!(state.start && state.end)) map.flyTo({ center: [data.lon, data.lat], zoom: 15 });
  }
  // like Google Maps: Enter in either field searches every field that has new text, and leaving a field searches it
  const FIELDS = [["from", "start"], ["to", "end"]];
  const isNew = which => {
    const text = $(which === "start" ? "from" : "to").value.trim();
    return text && !text.startsWith("Dropped pin") && (!state[which] || state[which].label !== text);
  };
  async function geocodeAll() {
    for (const [, which] of FIELDS) if (isNew(which)) await geocode(which);
  }
  for (const [id, which] of FIELDS) {
    $(id).addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); geocodeAll(); } });
    $(id).addEventListener("change", () => { if (isNew(which)) geocode(which); });
    // typing or clearing the field drops the old point at once (it is set again when the new text is found)
    $(id).addEventListener("input", () => {
      geoTicket[which]++;
      if ($("status").textContent === "Searching…") status("");
      if (state[which] && $(id).value.trim() !== state[which].label) clearPoint(which);
    });
  }
  $("swap").addEventListener("click", () => {
    [state.start, state.end] = [state.end, state.start];
    [$("from").value, $("to").value] = [$("to").value, $("from").value];
    if (state.start) startMarker.setLngLat([state.start.lon, state.start.lat]).addTo(map); else startMarker.remove();
    if (state.end) endMarker.setLngLat([state.end.lon, state.end.lat]).addTo(map); else endMarker.remove();
    if (state.start && state.end) fetchRoutes(false);
  });
  // the example route is in Milan: hide the button when the map shows another city
  if (!/milan/i.test(meta.city_name)) $("example").hidden = true;
  $("example").addEventListener("click", () => {
    // set both points first, then ask for one route (otherwise the start would be routed to the old destination)
    setPoint("start", 45.4642, 9.1900, "Duomo di Milano", false);
    setPoint("end", 45.4760, 9.1700, "Arco della Pace side of Parco Sempione");
  });

  // === 5. ROUTES ===
  let timer = null;
  $("lambda").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => fetchRoutes(false), 250); });
  $("prefer-safe").addEventListener("change", () => {
    $("prefer-safe").closest(".addon").classList.toggle("off", !$("prefer-safe").checked);
    fetchRoutes(false);
  });

  function status(text, isError) { $("status").textContent = text || ""; $("status").className = "status" + (isError ? " error" : ""); }

  let latest = 0;
  async function fetchRoutes(fit) {
    if (!(state.start && state.end)) return;
    const lam = $("prefer-safe").checked ? parseFloat($("lambda").value) : 0;
    status("Finding routes…");
    const url = `/api/route?from=${state.start.lat},${state.start.lon}&to=${state.end.lat},${state.end.lon}&lambda=${lam}`;
    const ticket = ++latest;
    let res, data;
    try {
      res = await fetch(url);
      data = await res.json();
    } catch (err) {
      // server stopped or answer unreadable: drop the old routes, which no longer match the settings
      if (ticket !== latest) return;
      clearRoutes();
      return status("Could not reach the server to find routes. Check that it is running and try again.", true);
    }
    // only the newest request may draw: an older answer arriving late must not overwrite it
    if (ticket !== latest) return;
    if (!res.ok) { clearRoutes(); return status(data.error, true); }
    status("");
    state.result = data;
    state.selected = data.same_route || lam === 0 ? "shortest" : "safest";
    drawRoutes();
    renderCards();
    if (fit) {
      const all = data.shortest.coords.concat(data.safest.coords);
      const b = all.reduce((bb, c) => bb.extend(c), new maplibregl.LngLatBounds(all[0], all[0]));
      map.fitBounds(b, { padding: { top: 80, bottom: 80, left: window.innerWidth > 760 ? 440 : 40, right: 60 }, duration: 700 });
    }
  }

  function drawRoutes() {
    const r = state.result;
    if (!map.getSource("route-main")) return;
    if (!r) { for (const id of ["route-alt", "route-main", "worst"]) map.getSource(id).setData(emptyLine()); return; }
    const main = r[state.selected], other = r[state.selected === "safest" ? "shortest" : "safest"];
    map.getSource("route-main").setData(line(main.coords));
    map.getSource("route-alt").setData(line(r.same_route ? null : other.coords));
    map.getSource("worst").setData(line(main.worst ? main.worst.coords : null));
  }

  function card(kind, route, r) {
    const isSafe = kind === "safest";
    const km = route.metres >= 1000 ? (route.metres / 1000).toFixed(1) + " km" : route.metres + " m";
    // with the add-on off (lambda 0) only distance counts, so the route is just the shortest; with it on and no
    // better trade-off found, the shortest route is also the best balance of minutes and night safety
    const name = r.lambda === 0 ? "Shortest"
      : r.same_route ? `Shortest, no safer detour <span class="tag-night">${MOON}Night safety</span>`
      : isSafe ? `Safer at night <span class="tag-night">${MOON}+${r.extra_minutes} min</span>` : "Shortest";
    const worst = route.worst ? `Lowest stretch ${pill(route.worst.score)} ${escapeHtml(route.worst.name || "an unnamed path")}` : "";
    return `<button class="route ${state.selected === kind ? "selected" : ""}" data-kind="${kind}">
      <span class="ico">${WALK}</span>
      <span class="main"><span class="name">${name}</span>
        <span class="sub">Night safety along the way ${pill(route.avg_score)}</span>
        <span class="worst">${worst}</span></span>
      <span class="time">${Math.round(route.minutes)} min<small>${km}</small></span>
    </button>`;
  }

  function renderCards() {
    const r = state.result;
    $("routes").innerHTML = r.same_route || r.lambda === 0 ? card("shortest", r.shortest, r) : card("safest", r.safest, r) + card("shortest", r.shortest, r);
    $("routes").querySelectorAll(".route").forEach(b => b.addEventListener("click", () => { state.selected = b.dataset.kind; drawRoutes(); renderCards(); }));
  }

  // === 6. LAYER CHIP ===
  $("chip-safety").addEventListener("click", () => {
    const on = !$("chip-safety").classList.contains("active");
    $("chip-safety").classList.toggle("active", on);
    $("chip-safety").setAttribute("aria-pressed", String(on));
    for (const id of ["hex-fill", "city-line"]) map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
    $("legend").hidden = !on;
    if (!on) $("tooltip").hidden = true;
  });
})();
