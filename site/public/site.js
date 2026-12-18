// Country toggle: swaps every example between India and Australia. India is the default and the
// only view without JavaScript. The choice is kept in localStorage, nothing else is stored.
(function () {
  var root = document.documentElement;
  root.classList.add("js");
  var saved = null;
  try { saved = localStorage.getItem("lodgr-country"); } catch (e) {}
  function set(country) {
    root.setAttribute("data-country", country);
    var buttons = document.querySelectorAll("[data-set-country]");
    for (var i = 0; i < buttons.length; i++) {
      var on = buttons[i].getAttribute("data-set-country") === country;
      buttons[i].setAttribute("aria-pressed", on ? "true" : "false");
    }
    try { localStorage.setItem("lodgr-country", country); } catch (e) {}
  }
  if (saved === "in" || saved === "au") set(saved);
  // A click cross-fades the swap (View Transitions) where the browser can and motion is welcome.
  var reduce = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : null;
  function switchTo(country) {
    if (country === root.getAttribute("data-country")) return;
    root.classList.add("switched"); // the hero's first-load entrance does not replay on a switch
    if (document.startViewTransition && !(reduce && reduce.matches)) {
      document.startViewTransition(function () { set(country); });
    } else {
      set(country);
    }
  }
  document.addEventListener("click", function (ev) {
    var t = ev.target.closest ? ev.target.closest("[data-set-country]") : null;
    if (t) switchTo(t.getAttribute("data-set-country"));
  });
})();
