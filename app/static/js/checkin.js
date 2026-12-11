// Keeps the "18 / 25 checked in" counter current, including check-ins made at other scanners.
(function () {
  var box = document.getElementById("checkin-counter");
  if (!box) return;
  var done = document.getElementById("checkin-done");
  var total = document.getElementById("checkin-total");

  function refresh() {
    if (document.hidden) return;
    fetch(box.dataset.url, { headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d) { done.textContent = d.checked_in; total.textContent = d.confirmed; }
      })
      .catch(function () {});
  }
  setInterval(refresh, 5000);
})();