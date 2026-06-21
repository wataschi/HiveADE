(function () {
  function init() {
    var app = document.getElementById("app");
    var btn = document.getElementById("actionBtn");
    if (!app || !btn) return;
    app.textContent = "Додаток готовий. Натисніть «Старт».";
    btn.addEventListener("click", function () {
      app.textContent = "Працює! " + new Date().toLocaleTimeString();
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
