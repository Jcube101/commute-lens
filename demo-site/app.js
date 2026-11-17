/* commute-lens demo site — SYNTHETIC data only. No build step, no framework. */
(function () {
  "use strict";

  var DATA = "data/";
  var STYLE = "https://tiles.openfreemap.org/styles/dark";
  var COLORS = { s1: "#ff4d5e", s2: "#ff9f1c", s3: "#ffd60a", s4: "#2ec4b6", none: "#5b5b7a" };
  var LOW_N = 8;

  var state = { index: null, cache: {}, profile: null, win: "8to9", weather: "clear" };
  var map = null, mapReady = false, fallbackUsed = false, markers = [];

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function getJSON(url) {
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error(url + " returned " + r.status);
      return r.json();
    });
  }
  function label(list, id) {
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i].label;
    return id;
  }

  function choiceButtons(container, items, current, onPick, sub) {
    container.textContent = "";
    items.forEach(function (it) {
      var b = el("button", "choice");
      b.type = "button";
      b.appendChild(document.createTextNode(it.label));
      if (sub) b.appendChild(el("small", null, sub(it)));
      b.setAttribute("aria-pressed", String(it.id === current));
      b.addEventListener("click", function () { onPick(it.id); });
      container.appendChild(b);
    });
  }

  function renderControls() {
    var idx = state.index;
    choiceButtons($("profiles"), idx.profiles.map(function (p) {
      return { id: p.id, label: p.from + " → " + p.to, routes: p.routes };
    }), state.profile, function (id) { selectProfile(id); },
      function (it) { return it.routes === 1 ? "1 route" : it.routes + " routes"; });
    choiceButtons($("windows"), idx.windows, state.win, function (id) { state.win = id; render(); });
    choiceButtons($("weather"), idx.weather, state.weather, function (id) { state.weather = id; render(); });
  }

  function cellFor(d, win, weather) { return d.cells[win + "|" + weather]; }

  function renderPanel(d) {
    var idx = state.index;
    var cell = cellFor(d, state.win, state.weather);
    $("t-p50").textContent = Math.round(cell.p50);
    $("t-p90").textContent = Math.round(cell.p90);
    $("t-score").textContent = cell.score;

    var insight = $("insight");
    insight.textContent = "";
    insight.appendChild(document.createTextNode("Allow "));
    insight.appendChild(el("b", null, Math.round(cell.buffer_min) + " extra minutes"));
    insight.appendChild(document.createTextNode(" on top of the typical trip to arrive on time 9 days in 10."));
    $("basis").textContent = "Based on " + cell.n + " synthetic morning trips: leaving " +
      label(idx.windows, state.win).toLowerCase() + ", " + label(idx.weather, state.weather).toLowerCase() + ".";

    var body = $("compare").querySelector("tbody");
    body.textContent = "";
    var best = null;
    idx.windows.forEach(function (w) {
      var c = cellFor(d, w.id, state.weather);
      if (best === null || c.p90 < best.p90) best = { id: w.id, p90: c.p90 };
    });
    idx.windows.forEach(function (w) {
      var c = cellFor(d, w.id, state.weather);
      var tr = el("tr");
      if (w.id === state.win) tr.classList.add("current");
      if (w.id === best.id) tr.classList.add("best");
      tr.appendChild(el("td", null, w.label));
      tr.appendChild(el("td", null, Math.round(c.p50) + " min"));
      tr.appendChild(el("td", null, Math.round(c.p90) + " min"));
      tr.appendChild(el("td", null, String(c.score)));
      body.appendChild(tr);
    });

    var routes = $("routes");
    routes.textContent = "";
    d.routes.forEach(function (r) {
      var rc = cell.routes[r.id];
      var li = el("li");
      li.appendChild(el("span", "name", r.label));
      li.appendChild(el("span", "num", rc ? Math.round(rc.p50) + " / " + Math.round(rc.p90) + " min" : "not driven"));
      var sub = r.km + " km · taken on " + Math.round(r.share * 100) + "% of mornings";
      if (rc) sub += " · " + rc.n + " trips here" + (rc.n < LOW_N ? " (few, treat with care)" : "");
      li.appendChild(el("span", "sub", sub + (rc ? " · typical / bad day" : "")));
      routes.appendChild(li);
    });

    var hs = $("hotspots");
    hs.textContent = "";
    var all = collectHotspots(d, cell);
    if (!all.length) hs.appendChild(el("li", "unnamed", "No stretch stands out in these conditions."));
    all.forEach(function (h) {
      var li = el("li", h.named ? "" : "unnamed");
      li.appendChild(el("span", "name", h.name));
      li.appendChild(el("span", "num", "+" + h.delay_min.toFixed(1) + " min"));
      li.appendChild(el("span", "sub", h.routeLabel + " · " + h.length_m + " m at " + Math.round(h.speed_kmh) + " km/h"));
      hs.appendChild(li);
    });
  }

  function collectHotspots(d, cell) {
    var out = [];
    d.routes.forEach(function (r) {
      var rc = cell.routes[r.id];
      if (!rc) return;
      rc.hotspots.forEach(function (h) {
        out.push({ name: h.name, named: h.named, lon: h.lon, lat: h.lat, delay_min: h.delay_min,
                   length_m: h.length_m, speed_kmh: h.speed_kmh, routeLabel: r.label });
      });
    });
    out.sort(function (a, b) { return b.delay_min - a.delay_min; });
    return out;
  }

  function featureCollection(d, cell) {
    var feats = [];
    d.routes.forEach(function (r) {
      var rc = cell.routes[r.id];
      r.segments.forEach(function (coords, k) {
        feats.push({ type: "Feature", geometry: { type: "LineString", coordinates: coords },
                     properties: { speed: rc ? rc.speed[k] : -1 } });
      });
    });
    return { type: "FeatureCollection", features: feats };
  }

  function pin(lngLat, text, cls) {
    var m = new maplibregl.Marker({ element: el("div", "pin " + (cls || ""), text), anchor: "bottom", offset: [0, -6] })
      .setLngLat(lngLat).addTo(map);
    markers.push(m);
  }

  function renderMap(d, refit) {
    if (!mapReady) return;
    var cell = cellFor(d, state.win, state.weather);
    var fc = featureCollection(d, cell);
    if (map.getSource("segments")) {
      map.getSource("segments").setData(fc);
    } else {
      map.addSource("segments", { type: "geojson", data: fc });
      map.addLayer({ id: "seg-casing", type: "line", source: "segments",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#0b0b14", "line-width": ["interpolate", ["linear"], ["zoom"], 10, 6, 14, 11] } });
      map.addLayer({ id: "seg-speed", type: "line", source: "segments",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["case", ["<", ["get", "speed"], 0], COLORS.none,
            ["step", ["get", "speed"], COLORS.s1, 10, COLORS.s2, 15, COLORS.s3, 25, COLORS.s4]],
          "line-width": ["interpolate", ["linear"], ["zoom"], 10, 3.5, 14, 7] } });
    }
    markers.forEach(function (m) { m.remove(); });
    markers = [];
    pin(d.home, "Start · " + d.from);
    pin(d.office, "End · " + d.to);
    var seen = {};
    collectHotspots(d, cell).forEach(function (h) {
      var key = h.lon.toFixed(3) + "," + h.lat.toFixed(3);
      if (seen[key] || !h.named) return;
      seen[key] = true;
      pin([h.lon, h.lat], h.name + " +" + h.delay_min.toFixed(1) + " min", "hot");
    });
    if (refit) {
      map.fitBounds([[d.bbox[0], d.bbox[1]], [d.bbox[2], d.bbox[3]]],
        { padding: { top: 80, bottom: 60, left: 90, right: 110 }, duration: 600 });
    }
  }

  function render(refit) {
    var d = state.cache[state.profile];
    if (!d) return;
    renderControls();
    renderPanel(d);
    renderMap(d, refit);
  }

  function selectProfile(id) {
    state.profile = id;
    if (state.cache[id]) { render(true); return; }
    getJSON(DATA + id + ".json").then(function (d) {
      if (!d.synthetic) throw new Error("refusing to show data that is not marked synthetic");
      state.cache[id] = d;
      if (state.profile === id) render(true);
    }).catch(fail);
  }

  function fail(err) {
    $("notice").textContent = "The demo data could not be loaded (" + err.message + ").";
  }

  function initMap() {
    try {
      map = new maplibregl.Map({ container: "map", style: STYLE, center: [77.64, 12.95], zoom: 10.5,
                                 attributionControl: { compact: false } });
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
      // Draw the routes as soon as the style is in, without waiting for every tile.
      map.on("style.load", function () { mapReady = true; render(true); });
      map.on("error", function () {
        // Basemap unreachable: fall back to a plain background so the routes still show.
        if (!mapReady && !fallbackUsed) {
          fallbackUsed = true;
          map.setStyle({ version: 8, sources: {}, layers: [
            { id: "bg", type: "background", paint: { "background-color": "#14141f" } }] });
        }
      });
    } catch (e) {
      $("map").textContent = "The map could not start in this browser. The figures on the left still work.";
    }
  }

  getJSON(DATA + "index.json").then(function (idx) {
    if (!idx.synthetic) throw new Error("refusing to show data that is not marked synthetic");
    state.index = idx;
    initMap();
    selectProfile(idx.profiles[0].id);
  }).catch(fail);
})();
