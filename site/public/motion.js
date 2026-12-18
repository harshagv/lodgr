// Motion: one-shot reveals, stagger indexes, the trust-map packets, the status count-up and the card
// spotlight. Everything here is decoration: the page is complete without it, and nothing runs when
// the reader asks for reduced motion. Styles are set through the CSSOM only (the CSP allows no
// inline style attributes), and the hidden "before" states in site.css apply only under html.motion.
(function () {
  var root = document.documentElement;
  if (!window.matchMedia || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  if (!("IntersectionObserver" in window)) return;
  root.classList.add("motion");

  // Stagger: each child of [data-stagger] gets --i (0, 1, 2, ...) for its animation delay.
  var lists = document.querySelectorAll("[data-stagger]");
  for (var l = 0; l < lists.length; l++) {
    for (var i = 0; i < lists[l].children.length; i++) lists[l].children[i].style.setProperty("--i", String(i));
  }

  // One-shot reveal: [data-animate] gets .in-view the first time it is mostly on screen.
  var io = new IntersectionObserver(function (entries) {
    for (var k = 0; k < entries.length; k++) {
      var e = entries[k];
      if (!e.isIntersecting) continue;
      e.target.classList.add("in-view");
      e.target.dispatchEvent(new CustomEvent("lodgr:in-view"));
      io.unobserve(e.target);
    }
  }, { threshold: 0.35 });
  var watched = document.querySelectorAll("[data-animate]");
  for (var w = 0; w < watched.length; w++) io.observe(watched[w]);

  // Trust map: send the packets once (three runs of under two seconds, so nothing moves for more
  // than five seconds: WCAG 2.2.2). Refused packets start a little after the allowed one.
  var maps = document.querySelectorAll(".flowmap[data-animate]");
  for (var m = 0; m < maps.length; m++) {
    maps[m].addEventListener("lodgr:in-view", function () {
      var anims = this.querySelectorAll("[data-packet] > animate, [data-packet] > animateMotion");
      for (var a = 0; a < anims.length; a++) {
        var delay = parseFloat(anims[a].parentNode.getAttribute("data-packet")) || 0;
        if (anims[a].beginElementAt) anims[a].beginElementAt(delay);
      }
    });
  }

  // Status: count the real figures up from zero once. The HTML already holds the final value.
  var counters = document.querySelectorAll("[data-count-up][data-animate]");
  for (var c = 0; c < counters.length; c++) {
    counters[c].addEventListener("lodgr:in-view", function () {
      var nums = this.querySelectorAll("[data-count]");
      for (var n = 0; n < nums.length; n++) countUp(nums[n]);
    });
  }
  function countUp(el) {
    var to = Number(el.getAttribute("data-count"));
    if (!isFinite(to) || to <= 0) return;
    var t0 = performance.now(), d = 1100;
    el.textContent = "0";
    function tick(t) {
      var p = Math.min(1, (t - t0) / d);
      el.textContent = String(Math.round(to * (1 - Math.pow(1 - p, 4))));
      if (p < 1) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }

  // Cards: a soft light that follows the pointer (mouse and trackpad only).
  if (matchMedia("(hover: hover) and (pointer: fine)").matches) {
    document.addEventListener("pointermove", function (ev) {
      var card = ev.target && ev.target.closest ? ev.target.closest(".card") : null;
      if (!card) return;
      var r = card.getBoundingClientRect();
      card.style.setProperty("--mx", (ev.clientX - r.left) + "px");
      card.style.setProperty("--my", (ev.clientY - r.top) + "px");
    }, { passive: true });
  }
})();
