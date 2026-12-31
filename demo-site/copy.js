/* commute-lens demo: every sentence the page states about the data.
   Pure functions with no DOM, so the tests can run them under node. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Copy = factory();
})(this, function () {
  "use strict";

  // Route names for the site only. The data keeps the labels the clustering produced.
  var ROUTE_NAMES = {
    "whitefield-jpnagar": { A: "Outer Ring Road", B: "Varthur – Sarjapur Road" },
    "marathahalli-hsr": { A: "Outer Ring Road" },
    "hebbal-rajajinagar": { A: "Outer Ring Road", B: "Bellary Road" },
    "ecity-jayanagar": { A: "Hosur Road", B: "Bannerghatta Road" }
  };
  var LOW_N = 8;                 // below this many mornings, say so
  var HEAVY_MATTERS_MIN = 5;     // mention heavy rain when it moves the finding this much
  var COUNT = ["No", "One", "Two", "Three", "Four", "Five"];

  function routeName(d, route) {
    return (ROUTE_NAMES[d.id] || {})[route.id] || route.label;
  }

  function percentile(values, q) {
    var v = values.slice().sort(function (a, b) { return a - b; });
    var pos = (v.length - 1) * q, lo = Math.floor(pos), hi = Math.min(lo + 1, v.length - 1);
    return v[lo] + (v[hi] - v[lo]) * (pos - lo);
  }

  function duration(min) {
    var m = Math.round(min);
    if (m < 60) return m + " min";
    return Math.floor(m / 60) + " h " + (m % 60 < 10 ? "0" : "") + (m % 60);
  }

  // Rounded first and subtracted second, so the numbers on screen always add up.
  function figures(cell) {
    var p50 = Math.round(cell.p50), p90 = Math.round(cell.p90);
    return { p50: p50, p90: p90, buffer: p90 - p50, n: cell.n };
  }

  /* Leaving before 8 against leaving 8 to 9, in one kind of weather.
     Positive numbers are minutes saved by going early. */
  function saving(d, weather, withoutHeavy) {
    function side(win) {
      var cell = d.cells[win + "|" + weather];
      if (!withoutHeavy) return figures(cell);
      var mins = cell.mornings.filter(function (m) { return !m[2]; }).map(function (m) { return m[0]; });
      return figures({ p50: percentile(mins, 0.5), p90: percentile(mins, 0.9), n: mins.length });
    }
    var early = side("before8"), late = side("8to9");
    return { early: early, late: late, typical: late.p50 - early.p50, bad: late.p90 - early.p90 };
  }

  function minutes(n) { return n + (n === 1 ? " minute" : " minutes"); }

  // "saves 17 minutes", "is 4 minutes worse", "makes no difference"
  function effect(x) {
    return x > 0 ? "saves " + minutes(x) : x < 0 ? "is " + minutes(-x) + " worse" : "makes no difference";
  }

  /* The same question for every commuter: rain, before 8 against 8 to 9. Both figures are stated
     whichever way they point, with the number of mornings behind them. */
  function headline(d) {
    var s = saving(d, "rain");
    var lead = "In rain, leaving before 8 instead of 8–9 <em>" + effect(s.typical) + "</em> on a typical morning";
    var bad;
    if (s.typical === 0 && s.bad === 0) {
      bad = " <em class=\"bad\">or a bad day</em>";
    } else if (Math.sign(s.typical) === Math.sign(s.bad)) {
      bad = " and <em class=\"bad\">" + Math.abs(s.bad) + " on a bad day</em>";
    } else {
      bad = " but <em class=\"bad\">" + effect(s.bad) + " on a bad day</em>";
    }
    var n = s.early.n === s.late.n ? s.early.n + " mornings each" : s.early.n + " and " + s.late.n + " mornings";
    return lead + bad + " <span class=\"n\">(" + n + ").</span>";
  }

  function change(x, save, lose) {
    if (x > 0) return save + " " + x;
    if (x < 0) return lose + " " + (-x);
    return (save === "saves" ? "makes" : "would make") + " no difference";
  }

  // "saves 13 on a typical morning and 14 on a bad one", repeating the verb only when it differs.
  function onBoth(s, save, lose) {
    var second = s.typical > 0 && s.bad > 0 ? String(s.bad) : change(s.bad, save, lose);
    return change(s.typical, save, lose) + " on a typical morning and " + second + " on a bad one";
  }

  function evidence(d) {
    var rain = saving(d, "rain"), clear = saving(d, "clear");
    return "Typical " + rain.early.p50 + " against " + rain.late.p50 + " min, bad day " +
      rain.early.p90 + " against " + rain.late.p90 + " (n = " + rain.early.n + " and " + rain.late.n +
      " rainy mornings). In clear weather the same switch " + onBoth(clear, "saves", "loses") +
      " (n = " + clear.early.n + " and " + clear.late.n + ").";
  }

  // Null unless leaving heavy rain out would change the bad-day figure noticeably.
  function heavyNote(d) {
    var all = saving(d, "rain"), dry = saving(d, "rain", true);
    if (Math.abs(all.bad - dry.bad) < HEAVY_MATTERS_MIN) return null;
    return "Heavy rain makes the difference. Leave those mornings out and going early " +
      onBoth(dry, "would save", "would lose") + " (n = " + dry.early.n + " and " + dry.late.n + ").";
  }

  function allow(cell, weather) {
    var f = figures(cell);
    return "Allow <b>" + duration(f.p90) + "</b> to be on time 9 " + (weather === "rain" ? "rainy" : "clear") +
      " mornings in 10. That is " + f.buffer + " min more than a typical one.";
  }

  function queueSentence(d, route) {
    var q = route.queue;
    var slows = route.rain_slower_share >= 0.95 ? "everything" : "almost everything";
    if (!q) return routeName(d, route) + " passes no named junction. Rain still slows " + slows + " on it.";
    var trip = q.trip_share * 100;
    var share = trip > 25.5 ? "over a quarter" : trip >= 24.5 ? "a quarter" : Math.round(trip) + "%";
    var one = q.junctions === 1;
    return COUNT[q.junctions] + (one ? " queue covers " : " queues cover ") + Math.round(q.road_share * 100) +
      "% of the road and " + (one ? "takes " : "take ") + share + " of the trip; rain slows " + slows + ".";
  }

  function routeVerdict(d, cell) {
    if (d.routes.length < 2) return "One route on this commute, so there is nothing to compare.";
    var a = d.routes[0], b = d.routes[1], ra = cell.routes[a.id], rb = cell.routes[b.id];
    if (!ra || !rb) return "Only one of the two routes was driven in these conditions.";
    function part(x) { return x > 0 ? x + " min more" : x < 0 ? (-x) + " min less" : "the same"; }
    var text = "Against " + routeName(d, a) + ", " + routeName(d, b) + " takes " +
      part(figures(rb).p50 - figures(ra).p50) + " on a typical morning and " +
      part(figures(rb).p90 - figures(ra).p90) + " on a bad one.";
    var fewest = ra.n < rb.n ? { n: ra.n, route: a } : { n: rb.n, route: b };
    if (fewest.n < LOW_N) {
      text += " Only " + fewest.n + " mornings on " + routeName(d, fewest.route) + " here, so read it loosely.";
    }
    return text;
  }

  return {
    ROUTE_NAMES: ROUTE_NAMES, LOW_N: LOW_N, routeName: routeName, percentile: percentile,
    duration: duration, figures: figures, saving: saving, headline: headline, evidence: evidence,
    heavyNote: heavyNote, allow: allow, queueSentence: queueSentence, routeVerdict: routeVerdict
  };
});
