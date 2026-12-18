// Motion engine for the Lodgr site. Decoration only: without it (no JavaScript, or the reader asks
// for reduced motion) every section shows its finished state, because the CSS reads var(--p, 1).
//
// What it does:
// - [data-scroll] elements get --p, a 0..1 progress, updated once per frame while near the screen:
//     "pin"     progress through a tall section whose content is sticky (Apple-style scrollytelling)
//     "view"    0 when the top enters at the bottom, 1 once it is 40% up the screen (reveals)
//     "through" 0 entering at the bottom, 1 leaving at the top (parallax, scrubbed text)
// - [data-track] (inside a pin) gets --shift: how far, in px, the horizontal track must travel.
// - [data-words] gets --n (word count); [data-stagger] children get --i (0, 1, 2, ...).
// - [data-animate] gets .in-view when it comes on screen (one-shot effects; counters; packets).
// Styles are set through the CSSOM only: the CSP allows no inline style attributes.
(function () {
  var root = document.documentElement;
  if (!window.matchMedia || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  if (!("IntersectionObserver" in window) || !window.requestAnimationFrame) return;
  root.classList.add("motion");

  var pinQuery = matchMedia("(min-width: 901px) and (min-height: 600px)");
  function setPin() { root.classList.toggle("pin", pinQuery.matches); }
  setPin();

  function each(sel, fn) { var l = document.querySelectorAll(sel); for (var i = 0; i < l.length; i++) fn(l[i], i); }

  each("[data-stagger]", function (list) {
    for (var i = 0; i < list.children.length; i++) list.children[i].style.setProperty("--i", String(i));
  });
  each("[data-words]", function (el) {
    var words = el.querySelectorAll(".w");
    el.style.setProperty("--n", String(words.length));
    for (var i = 0; i < words.length; i++) words[i].style.setProperty("--i", String(i));
  });

  // Section headings, intros and grids reveal as they scroll in.
  each("section:not(.hero):not(.statement) > .wrap > :is(h2, .lead, .run, .status-meta, .two-col, .trust-grid, .callout, .faq, .cal-wrap)", function (el) {
    if (!el.hasAttribute("data-scroll")) { el.setAttribute("data-scroll", "view"); el.classList.add("rv"); }
  });

  // ---- scroll progress ---------------------------------------------------------------------
  var scrolled = Array.prototype.slice.call(document.querySelectorAll("[data-scroll]"));
  var active = new Set();
  var near = new IntersectionObserver(function (entries) {
    var vh = window.innerHeight;
    for (var k = 0; k < entries.length; k++) {
      var el = entries[k].target;
      // Update at once, so a section reached by a jump (a nav link) never shows stale progress.
      el.style.setProperty("--p", progress(el, vh).toFixed(4));
      if (entries[k].isIntersecting) active.add(el); else active.delete(el);
    }
    request();
  }, { rootMargin: "50% 0px 50% 0px" });
  scrolled.forEach(function (el) { near.observe(el); });

  function clamp(v) { return v < 0 ? 0 : v > 1 ? 1 : v; }
  function progress(el, vh) {
    var r = el.getBoundingClientRect();
    var mode = el.getAttribute("data-scroll");
    if (mode === "pin") return r.height > vh ? clamp(-r.top / (r.height - vh)) : clamp((vh - r.top) / vh);
    if (mode === "page") { var max = document.documentElement.scrollHeight - vh; return max > 0 ? clamp(window.scrollY / max) : 0; }
    if (mode === "through") return clamp((vh - r.top) / (vh + r.height));
    return clamp((vh - r.top) / (vh * 0.4));
  }
  function measureTracks() {
    each("[data-track]", function (track) {
      var shift = Math.max(0, track.scrollWidth - track.parentElement.clientWidth);
      track.style.setProperty("--shift", String(shift));
    });
  }
  var queued = false;
  function frame() {
    queued = false;
    var vh = window.innerHeight;
    active.forEach(function (el) { el.style.setProperty("--p", progress(el, vh).toFixed(4)); });
  }
  function request() { if (!queued) { queued = true; requestAnimationFrame(frame); } }
  window.addEventListener("scroll", request, { passive: true });
  window.addEventListener("resize", function () { setPin(); measureTracks(); request(); }, { passive: true });
  measureTracks();
  // First paint: every [data-scroll] gets a value so nothing waits for the first scroll.
  scrolled.forEach(function (el) { el.style.setProperty("--p", progress(el, window.innerHeight).toFixed(4)); });

  // ---- one-shot and repeatable reveals -------------------------------------------------------
  var seen = new IntersectionObserver(function (entries) {
    for (var k = 0; k < entries.length; k++) {
      var e = entries[k];
      if (e.isIntersecting) {
        if (!e.target.classList.contains("in-view")) {
          e.target.classList.add("in-view");
          e.target.dispatchEvent(new CustomEvent("lodgr:in-view"));
        }
      } else if (e.target.hasAttribute("data-replay") && e.boundingClientRect.top > 0) {
        e.target.classList.remove("in-view");   // scrolled back above it: play again next time
      }
    }
  }, { threshold: 0.3 });
  each("[data-animate]", function (el) { seen.observe(el); });

  // Trust map: send the packets each time the map comes into view (three runs of under two
  // seconds: nothing moves for more than five seconds, WCAG 2.2.2).
  each(".flowmap[data-animate]", function (map) {
    map.addEventListener("lodgr:in-view", function () {
      var anims = map.querySelectorAll("[data-packet] > animate, [data-packet] > animateMotion");
      for (var a = 0; a < anims.length; a++) {
        var delay = parseFloat(anims[a].parentNode.getAttribute("data-packet")) || 0;
        if (anims[a].beginElementAt) anims[a].beginElementAt(delay);
      }
    });
  });

  // Odometer: each digit becomes a column of 0-9 (three turns) that rolls down to its value.
  // Screen readers get the figure as text; the columns are aria-hidden.
  each("[data-odometer]", function (box) {
    var nums = box.querySelectorAll("[data-count]");
    for (var n = 0; n < nums.length; n++) buildOdometer(nums[n], n);
    box.addEventListener("lodgr:in-view", function () {
      var all = box.querySelectorAll(".odo-on");
      for (var k = 0; k < all.length; k++) all[k].classList.add("rolled");
    });
  });
  function buildOdometer(el, card) {
    var text = String(el.getAttribute("data-count"));
    if (!/^[0-9]+$/.test(text)) return;
    var said = document.createElement("span");
    said.className = "visually-hidden";
    said.textContent = text;
    var odo = document.createElement("span");
    odo.className = "odo";
    odo.setAttribute("aria-hidden", "true");
    for (var j = 0; j < text.length; j++) {
      var col = document.createElement("span");
      col.className = "odo-d";
      var strip = document.createElement("span");
      strip.className = "odo-s";
      for (var c = 0; c < 30; c++) {
        var g = document.createElement("span");
        g.textContent = String(c % 10);
        strip.appendChild(g);
      }
      var spins = j === text.length - 1 ? 2 : 1;
      strip.style.setProperty("--to", String(Number(text[j]) + 10 * spins));
      strip.style.setProperty("--delay", (card * 150 + j * 90) + "ms");
      col.appendChild(strip);
      odo.appendChild(col);
    }
    el.textContent = "";
    el.appendChild(said);
    el.appendChild(odo);
    var stat = el.closest(".stat-n");
    if (stat) stat.classList.add("odo-on");
  }

  // Counters: count the real figure up from zero; the HTML already holds the final value.
  each("[data-count-up][data-animate]", function (box) {
    box.addEventListener("lodgr:in-view", function () {
      var nums = box.querySelectorAll("[data-count]");
      for (var n = 0; n < nums.length; n++) countUp(nums[n], n * 120);
    });
  });
  function countUp(el, delay) {
    var to = Number(el.getAttribute("data-count"));
    if (!isFinite(to) || to <= 0) return;
    var d = 1400, t0 = 0;
    el.textContent = "0";
    function tick(t) {
      if (!t0) t0 = t + delay;
      var p = Math.min(1, Math.max(0, (t - t0) / d));
      el.textContent = String(Math.round(to * (1 - Math.pow(1 - p, 4))));
      if (p < 1) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }

  // ---- pointer effects (mouse and trackpad only) ---------------------------------------------
  if (matchMedia("(hover: hover) and (pointer: fine)").matches) {
    document.addEventListener("pointermove", function (ev) {
      var t = ev.target && ev.target.closest ? ev.target : null;
      if (!t) return;
      var card = t.closest(".card, .screen, .stat");
      if (card) {
        var r = card.getBoundingClientRect();
        card.style.setProperty("--mx", (ev.clientX - r.left) + "px");
        card.style.setProperty("--my", (ev.clientY - r.top) + "px");
      }
      var mag = t.closest(".btn-primary");
      if (mag) {
        var b = mag.getBoundingClientRect();
        mag.style.setProperty("--tx", ((ev.clientX - b.left - b.width / 2) * 0.18).toFixed(1) + "px");
        mag.style.setProperty("--ty", ((ev.clientY - b.top - b.height / 2) * 0.25).toFixed(1) + "px");
      }
    }, { passive: true });
    document.addEventListener("pointerout", function (ev) {
      var mag = ev.target && ev.target.closest ? ev.target.closest(".btn-primary") : null;
      if (mag && !mag.contains(ev.relatedTarget)) { mag.style.setProperty("--tx", "0px"); mag.style.setProperty("--ty", "0px"); }
    }, { passive: true });
  }
})();
