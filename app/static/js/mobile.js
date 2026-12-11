// Mobile number field: digits only, maximum 11.
(function () {
  var input = document.getElementById("mobile");
  if (!input) return;
  input.addEventListener("input", function () {
    var digits = input.value.replace(/\D/g, "").slice(0, 11);
    if (input.value !== digits) input.value = digits;
  });
})();