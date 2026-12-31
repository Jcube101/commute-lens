/* commute-lens demo site — SYNTHETIC data only. No build step, no framework.
   The sentences live in copy.js; this file draws them, the dots and the map. */
(function () {
  "use strict";

  var C = window.Copy;
  var DATA = "data/";
  var STYLE = "https://tiles.openfreemap.org/styles/positron";
  var SPEED = ["#661a36", "#b23a55", "#d4ad45", "#8da39d"];     // --s1..--s4 in style.css
  var NO_DATA = "#b9b3a6";
  // Basemap colours, so the map reads as part of the page.
  var PAPER = { land: "#efebe1", water: "#cfd9dc", park: "#e3e4d3", building: "#e8e3d7",
                casing: "#e4dfd3", major: "#d6d0c1", minor: "#e2ddd0", label: "#77736a", halo: "#f6f3ec" };
  var SHORT = { "ecity-jayanagar": "E-City" };
  var WINDOW_WORDS = { before8: "leaving before 8", "8to9": "leaving 8 to 9", after9: "leaving after 9" };
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var phone = window.matchMedia("(max-width: 899px)");

  var state = { index: null, data: {}, profile: null, win: "before8", weather: "rain", route: null };
  var map = null, mapReady = false, fallbackUsed = false, fitted = null, markers = [], markerKey = "";
  var rows = [];

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function svg(tag, attrs, parent) {
    var e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function getJSON(url) {
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error(url + " returned " + r.status);
      return r.json();
    }).then(function (d) {
      if (!d.synthetic) throw new Error("refusing to show data that is not marked synthetic");
      return d;
    });
  }

  function current() { return state.data[state.profile]; }
  function cellKey() { return state.win + "|" + state.weather; }

  // The route the junction panel and map pins describe: the picked one, else the one with most junctions.
  function focusRoute(d) {
    var best = d.routes[0];
    d.routes.forEach(function (r) {
      if (r.id === state.route) best = r;
      else if (!state.route && r.junctions.length > best.junctions.length) best = r;
    });
    return best;
  }

  /* ---------- controls (built once, then only updated, so keyboard focus stays put) ---------- */

  function toggles(container, items, key, after) {
    items.forEach(function (it) {
      var b = el("button");
      b.type = "button";
      b.dataset.id = it.id;
      if (it.node) b.appendChild(it.node); else b.textContent = it.label;
      if (it.aria) b.setAttribute("aria-label", it.aria);
      b.addEventListener("click", function () {
        state[key] = it.id;
        if (after) after();
        render();
      });
      container.appendChild(b);
    });
  }

  function press(container, id) {
    Array.prototype.forEach.call(container.querySelectorAll("button[data-id]"), function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.id === id));
    });
  }

  function buildControls() {
    var idx = state.index;
    toggles($("commuters"), idx.profiles.map(function (p) {
      var both = document.createDocumentFragment();
      both.appendChild(el("span", "long", p.from + " → " + (p.to === "HSR Layout" ? "HSR" : p.to)));
      both.appendChild(el("span", "short", SHORT[p.id] || p.from));
      return { id: p.id, node: both, aria: p.name };
    }), "profile", function () { state.route = null; });
    toggles($("windows"), idx.windows.map(function (w) {
      return { id: w.id, label: w.id === "8to9" ? "8–9" : w.label };
    }), "win");
    toggles($("weather"), idx.weather, "weather");
    idx.windows.forEach(buildRow);
  }

  /* ---------- the dots ---------- */

  function buildRow(w) {
    var button = el("button", "row");
    button.type = "button";
    button.dataset.id = w.id;
    var label = el("span", "rowlabel");
    label.appendChild(el("strong", null, w.id === "8to9" ? "8–9" : w.label));
    var n = el("span");
    label.appendChild(n);
    button.appendChild(label);
    var s = svg("svg", { "aria-hidden": "true" }, button);
    var row = { id: w.id, label: w.label, button: button, n: n, svg: s, dots: [], ticks: [] };
    row.base = svg("line", { "class": "base", x1: 0 }, s);
    row.tickLayer = svg("g", {}, s);
    row.dotLayer = svg("g", {}, s);
    ["typ", "p90"].forEach(function (kind) {
      var g = svg("g", { "class": "mark " + kind }, s);
      row[kind] = { g: g, line: svg("line", { y1: 2 }, g), text: svg("text", { y: 11, x: kind === "typ" ? -4 : 4 }, g) };
    });
    button.addEventListener("click", function () { state.win = w.id; render(); });
    $("rows").appendChild(button);
    rows.push(row);
  }

  // One axis per commuter across every condition, so dots move when a toggle changes, not the scale.
  function domain(d) {
    var lo = Infinity, hi = -Infinity;
    d.cells["all|all"].mornings.forEach(function (m) { lo = Math.min(lo, m[0]); hi = Math.max(hi, m[0]); });
    return [Math.floor(lo / 5) * 5, Math.ceil(hi / 5) * 5];
  }

  function place(element, x, y) { element.style.transform = "translate(" + x + "px," + y + "px)"; }

  function renderDots(d) {
    var width = rows[0].svg.clientWidth, height = rows[0].svg.clientHeight;
    if (!width) return;
    var range = domain(d), pad = 6;
    function x(v) { return pad + (v - range[0]) / (range[1] - range[0]) * (width - 2 * pad); }
    var size = width < 420 ? 6 : 8, pitch = size + 0.5, base = height - 9;
    var other = state.weather === "rain" ? "clear" : "rain";

    rows.forEach(function (row) {
      var cell = d.cells[row.id + "|" + state.weather], rest = d.cells[row.id + "|" + other];
      var f = C.figures(cell);
      row.button.setAttribute("aria-pressed", String(row.id === state.win));
      row.button.setAttribute("aria-label", "Leave " + row.label.toLowerCase() + ": typical " + f.p50 +
        " minutes, bad day " + f.p90 + " minutes, " + f.n + " " + state.weather + " mornings");
      row.n.textContent = "n = " + f.n;
      row.base.setAttribute("x2", width);
      row.base.setAttribute("y1", base);
      row.base.setAttribute("y2", base);

      var stacks = {}, spots = cell.mornings.map(function (m) {
        var bin = Math.round(x(m[0]) / pitch);
        stacks[bin] = (stacks[bin] || 0) + 1;
        return { x: bin * pitch, level: stacks[bin] - 1, bad: m[0] > cell.p90, heavy: m[2] === 1 };
      });
      var tallest = Math.max.apply(null, Object.keys(stacks).map(function (k) { return stacks[k]; }));
      var step = Math.min(pitch, (base - 3) / tallest);      // squeeze tall stacks to fit the row

      while (row.dots.length < spots.length) row.dots.push(svg("circle", { "class": "dot gone" }, row.dotLayer));
      row.dots.forEach(function (dot, i) {
        var s = spots[i];
        if (!s) { dot.classList.add("gone"); return; }
        dot.setAttribute("r", size / 2 - (s.heavy ? 0.8 : 0.3));
        place(dot, s.x, base - size / 2 - 0.5 - s.level * step);
        dot.classList.toggle("bad", s.bad);
        dot.classList.toggle("heavy", s.heavy);
        dot.classList.remove("gone");
      });

      while (row.ticks.length < rest.mornings.length) {
        row.ticks.push(svg("line", { "class": "tick gone", y1: 2, y2: 8 }, row.tickLayer));
      }
      row.ticks.forEach(function (tick, i) {
        var m = rest.mornings[i];
        if (!m) { tick.classList.add("gone"); return; }
        place(tick, x(m[0]), base);
        tick.classList.remove("gone");
      });

      [["typ", cell.p50, f.p50], ["p90", cell.p90, f.p90]].forEach(function (mark) {
        var part = row[mark[0]];
        place(part.g, x(mark[1]), 0);
        part.line.setAttribute("y2", base + 8);
        part.text.textContent = mark[2];
      });
    });

    var axis = $("axis");
    axis.textContent = "";
    var every = (range[1] - range[0]) > 60 || width < 420 ? 20 : 10;
    for (var v = Math.ceil(range[0] / every) * every; v <= range[1]; v += every) {
      var t = svg("text", { x: x(v), y: 13, "text-anchor": "middle" }, axis);
      t.textContent = v + " min";
    }
  }

  /* ---------- the panel ---------- */

  function count(node, to, prefix) {
    var from = node.dataset.v === undefined ? to : Number(node.dataset.v);
    node.dataset.v = to;
    cancelAnimationFrame(node.raf || 0);
    if (reduced || from === to) { node.textContent = prefix + to; return; }
    var start = null;
    node.raf = requestAnimationFrame(function step(now) {
      if (start === null) start = now;
      var k = Math.min(1, (now - start) / 300);
      node.textContent = prefix + Math.round(from + (to - from) * k);
      if (k < 1) node.raf = requestAnimationFrame(step);
    });
  }

  function renderPanel(d) {
    var cell = d.cells[cellKey()], f = C.figures(cell);
    $("headline").innerHTML = C.headline(d);          // built from numbers only
    $("evidence").textContent = C.evidence(d);
    var note = C.heavyNote(d);
    $("heavynote").textContent = note || "";
    $("heavynote").hidden = !note;
    $("caption").textContent = d.name + " · " + WINDOW_WORDS[state.win] + " · " + state.weather;
    count($("p50"), f.p50, "");
    count($("p90"), f.p90, "");
    count($("buffer"), f.buffer, "+");
    ["n50", "n90", "nbuf"].forEach(function (id) { $(id).textContent = "n = " + f.n; });
    $("allow").innerHTML = C.allow(cell, state.weather);
    $("tickkey").textContent = (state.weather === "rain" ? "clear" : "rainy") + " mornings, same hours";
    renderRoutes(d, cell);
    renderJunctions(d, cell);
    $("legendn").textContent = d.routes.map(function (r) {
      var rc = cell.routes[r.id];
      return C.routeName(d, r) + " n = " + (rc ? rc.n : 0);
    }).join(" · ");
  }

  function renderRoutes(d, cell) {
    var body = $("routerows");
    if (body.dataset.profile !== d.id) {
      body.dataset.profile = d.id;
      body.textContent = "";
      d.routes.forEach(function (r) {
        var tr = el("tr"), th = el("th");
        th.scope = "row";
        var name = C.routeName(d, r);
        if (d.routes.length > 1) {
          var b = el("button", null, name);
          b.type = "button";
          b.title = "Highlight on the map";
          b.addEventListener("click", function () {
            state.route = state.route === r.id ? null : r.id;
            render();
          });
          th.appendChild(b);
        } else {
          th.appendChild(document.createTextNode(name));
        }
        th.appendChild(el("small", null, r.km + " km · " + Math.round(r.share * 100) + "% of all " + d.trips + " mornings"));
        tr.appendChild(th);
        tr.appendChild(el("td"));
        tr.appendChild(el("td", "bad"));
        tr.appendChild(el("td", "n"));
        body.appendChild(tr);
      });
    }
    d.routes.forEach(function (r, i) {
      var tr = body.rows[i], rc = cell.routes[r.id], f = rc && C.figures(rc);
      tr.classList.toggle("picked", state.route === r.id);
      var b = tr.querySelector("button");
      if (b) b.setAttribute("aria-pressed", String(state.route === r.id));
      tr.cells[1].textContent = f ? f.p50 + " min" : "–";
      tr.cells[2].textContent = f ? f.p90 + " min" : "–";
      tr.cells[3].textContent = rc ? rc.n : 0;
    });
    $("verdict").textContent = C.routeVerdict(d, cell);
  }

  function renderJunctions(d, cell) {
    var route = focusRoute(d), rc = cell.routes[route.id];
    $("jtitle").textContent = "At the junctions · " + C.routeName(d, route);
    $("queue").textContent = C.queueSentence(d, route);
    $("queuebasis").textContent = route.queue
      ? "Queues are the slow stretches at the junctions themselves, over all " + route.queue.n +
        " mornings on this route. The rows below time the longer run-up, for the departure and weather you picked."
      : "";
    $("jtable").hidden = !route.junctions.length || !rc;
    var body = $("jrows");
    body.textContent = "";
    if (!rc) return;
    route.junctions.forEach(function (j, i) {
      var tr = el("tr"), th = el("th");
      th.scope = "row";
      th.appendChild(document.createTextNode(j.name));
      th.appendChild(el("small", null, "last " + j.km + " km"));
      tr.appendChild(th);
      tr.appendChild(el("td", null, Math.round(rc.junctions[i].p50) + " min"));
      tr.appendChild(el("td", "bad", Math.round(rc.junctions[i].p90) + " min"));
      tr.appendChild(el("td", "n", String(rc.n)));
      body.appendChild(tr);
    });
  }

  /* ---------- the map ---------- */

  function recolour() {
    map.getStyle().layers.forEach(function (layer) {
      var id = layer.id;
      function paint(k, v) { try { map.setPaintProperty(id, k, v); } catch (e) { /* layer lacks it */ } }
      if (/shield|poi|path|railway|boundary|aeroway|shaded|natural/.test(id)) {
        map.setLayoutProperty(id, "visibility", "none");
      } else if (layer.type === "background") {
        paint("background-color", PAPER.land);
      } else if (layer.type === "fill") {
        paint("fill-color", /water/.test(id) ? PAPER.water : /park|wood/.test(id) ? PAPER.park :
          /building/.test(id) ? PAPER.building : PAPER.land);
      } else if (layer.type === "line") {
        paint("line-color", /water/.test(id) ? PAPER.water : /casing/.test(id) ? PAPER.casing :
          /motorway|major/.test(id) ? PAPER.major : PAPER.minor);
      } else if (layer.type === "symbol") {
        paint("text-color", PAPER.label);
        paint("text-halo-color", PAPER.halo);
        paint("text-halo-width", 1.2);
      }
    });
  }

  function marker(lngLat, node, anchor, offset) {
    markers.push(new maplibregl.Marker({ element: node, anchor: anchor, offset: offset || [0, 0] })
      .setLngLat(lngLat).addTo(map));
  }

  function renderMarkers(d, cell) {
    var route = focusRoute(d), rc = cell.routes[route.id];
    var key = d.id + "|" + route.id;
    if (key !== markerKey) {
      markerKey = key;
      markers.forEach(function (m) { m.remove(); });
      markers = [];
      var homeNorth = d.home[1] >= d.office[1];
      marker(d.home, el("div", "end", d.from), homeNorth ? "bottom" : "top", [0, homeNorth ? -5 : 5]);
      marker(d.office, el("div", "end", d.to), homeNorth ? "top" : "bottom", [0, homeNorth ? 5 : -5]);
      route.junctions.forEach(function (j) {
        var node = el("div", "pin");
        node.appendChild(el("span", null, j.name));
        node.appendChild(el("small"));
        // A junction right next to an end label goes beside its point instead of above it.
        var near = [d.home, d.office].some(function (p) {
          return Math.abs(p[0] - j.lon) < 0.015 && Math.abs(p[1] - j.lat) < 0.015;
        });
        marker([j.lon, j.lat], node, near ? "right" : "bottom", near ? [-10, 0] : [0, -9]);
        markers[markers.length - 1].junction = true;
      });
    }
    markers.filter(function (m) { return m.junction; }).forEach(function (m, i) {
      var small = m.getElement().querySelector("small");
      small.textContent = "";
      if (!rc) return;
      small.appendChild(document.createTextNode(Math.round(rc.junctions[i].p50) + " → "));
      small.appendChild(el("b", null, String(Math.round(rc.junctions[i].p90))));
      small.appendChild(document.createTextNode(" min · n = " + rc.n));
    });
  }

  function renderMap(d) {
    if (!mapReady) return;
    var cell = d.cells[cellKey()], features = [];
    d.routes.forEach(function (r) {
      var rc = cell.routes[r.id];
      r.segments.forEach(function (coords, k) {
        features.push({ type: "Feature", geometry: { type: "LineString", coordinates: coords },
                        properties: { v: rc ? rc.speed[k] : -1, r: r.id } });
      });
    });
    var data = { type: "FeatureCollection", features: features };
    if (map.getSource("segments")) {
      map.getSource("segments").setData(data);
    } else {
      map.addSource("segments", { type: "geojson", data: data });
      var round = { "line-cap": "round", "line-join": "round" };
      var narrow = phone.matches ? 0.7 : 1;
      map.addLayer({ id: "casing", type: "line", source: "segments", layout: round,
        paint: { "line-color": "#f6f3ec",
                 "line-width": ["interpolate", ["linear"], ["zoom"], 10, 7 * narrow, 14, 12 * narrow] } });
      map.addLayer({ id: "speed", type: "line", source: "segments", layout: round,
        paint: {
          "line-color": ["case", ["<", ["get", "v"], 0], NO_DATA,
            ["step", ["get", "v"], SPEED[0], 10, SPEED[1], 15, SPEED[2], 25, SPEED[3]]],
          "line-width": ["interpolate", ["linear"], ["zoom"], 10, 4 * narrow, 14, 7.5 * narrow] } });
    }
    var picked = state.route;
    ["casing", "speed"].forEach(function (id) {
      map.setPaintProperty(id, "line-opacity", picked ? ["case", ["==", ["get", "r"], picked], 1, 0.28] : 1);
      map.setLayoutProperty(id, "line-sort-key", picked ? ["case", ["==", ["get", "r"], picked], 1, 0] : 0);
    });
    renderMarkers(d, cell);
    if (fitted !== d.id) fit(d);
  }

  function fit(d, instant) {
    var first = instant || fitted === null;
    fitted = d.id;
    var padding = phone.matches ? { top: 34, bottom: 46, left: 52, right: 52 }
                                : { top: 56, bottom: 48, left: 80, right: 90 };
    map.fitBounds([[d.bbox[0], d.bbox[1]], [d.bbox[2], d.bbox[3]]],
      { padding: padding, duration: first || reduced ? 0 : 600 });
  }

  function initMap() {
    try {
      map = new maplibregl.Map({ container: "map", style: STYLE, center: [77.64, 12.95], zoom: 10.5,
                                 attributionControl: false });
      // Wide screens only; narrow ones hide it and show the credit line under the map (style.css).
      map.addControl(new maplibregl.AttributionControl({ compact: false }), "bottom-right");
      if (!phone.matches) map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      // Draw the routes as soon as the style is in, without waiting for every tile.
      map.on("style.load", function () {
        if (!fallbackUsed) recolour();
        mapReady = true;
        renderMap(current());
      });
      map.on("error", function () {
        // Basemap unreachable: fall back to a plain background so the routes still show.
        if (!mapReady && !fallbackUsed) {
          fallbackUsed = true;
          map.setStyle({ version: 8, sources: {}, layers: [
            { id: "bg", type: "background", paint: { "background-color": PAPER.land } }] });
        }
      });
      map.on("resize", function () { if (mapReady) fit(current(), true); });
    } catch (e) {
      $("map").textContent = "The map could not start in this browser. The figures still work.";
    }
  }

  function render() {
    var d = current();
    document.body.dataset.weather = state.weather;
    press($("commuters"), state.profile);
    press($("windows"), state.win);
    press($("weather"), state.weather);
    renderPanel(d);
    renderDots(d);
    renderMap(d);
  }

  function fail(err) {
    $("headline").textContent = "The demo data could not be loaded (" + err.message + ").";
  }

  getJSON(DATA + "index.json").then(function (idx) {
    state.index = idx;
    return Promise.all(idx.profiles.map(function (p) { return getJSON(DATA + p.id + ".json"); }));
  }).then(function (all) {
    all.forEach(function (d) { state.data[d.id] = d; });
    state.profile = state.index.profiles[0].id;
    buildControls();
    render();
    initMap();
    if (window.ResizeObserver) new ResizeObserver(function () { renderDots(current()); }).observe($("rows"));
  }).catch(fail);
})();
