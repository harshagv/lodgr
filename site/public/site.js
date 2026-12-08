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
  document.addEventListener("click", function (ev) {
    var t = ev.target.closest ? ev.target.closest("[data-set-country]") : null;
    if (t) set(t.getAttribute("data-set-country"));
  });
})();
