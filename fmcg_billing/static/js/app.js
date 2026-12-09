// PWA registration, install prompt, mobile sidebar drawer, offline protection, and PDF share.
(function () {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {});
    });
  }

  // Offline / online status
  var banner = document.getElementById("offline-banner");
  function updateOnline() {
    if (banner) banner.classList.toggle("d-none", navigator.onLine);
  }
  window.addEventListener("online", updateOnline);
  window.addEventListener("offline", updateOnline);
  updateOnline();

  // Final server submissions require internet
  document.addEventListener("submit", function (e) {
    if (!navigator.onLine && e.target.method && e.target.method.toLowerCase() === "post") {
      e.preventDefault();
      alert("You are offline. Your draft stays in this browser; reconnect to save or finalize.");
      return;
    }
    // Prevent accidental double submissions on POST forms
    var form = e.target;
    if (form.method && form.method.toLowerCase() === "post" && !form.dataset.allowMultiSubmit) {
      if (form.dataset.submitting === "1") {
        e.preventDefault();
        return;
      }
      form.dataset.submitting = "1";
      var buttons = form.querySelectorAll('button[type="submit"], button:not([type])');
      buttons.forEach(function (b) {
        if (!b.name) {
          b.disabled = true;
        }
      });
    }
  });

  // Mobile / tablet sidebar drawer
  var sidebar = document.getElementById("app-sidebar");
  var backdrop = document.getElementById("sidebar-backdrop");
  function setSidebarOpen(open) {
    if (!sidebar || !backdrop) return;
    sidebar.classList.toggle("open", open);
    backdrop.classList.toggle("open", open);
    document.body.style.overflow = open ? "hidden" : "";
  }
  document.querySelectorAll("[data-sidebar-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var isOpen = sidebar && sidebar.classList.contains("open");
      setSidebarOpen(!isOpen);
    });
  });
  if (backdrop) {
    backdrop.addEventListener("click", function () { setSidebarOpen(false); });
  }
  if (sidebar) {
    sidebar.querySelectorAll("a, button[data-sidebar-close]").forEach(function (link) {
      link.addEventListener("click", function () {
        if (window.innerWidth < 1024) setSidebarOpen(false);
      });
    });
  }
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") setSidebarOpen(false);
  });

  // PWA Install App prompt
  var deferredPrompt = null;
  var installBtns = document.querySelectorAll("[data-install-app]");
  var isStandalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
  installBtns.forEach(function (b) { b.classList.toggle("d-none", isStandalone); });
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferredPrompt = e;
    installBtns.forEach(function (b) { b.classList.toggle("d-none", isStandalone); });
  });
  window.addEventListener("appinstalled", function () {
    deferredPrompt = null;
    installBtns.forEach(function (b) { b.classList.add("d-none"); });
  });
  installBtns.forEach(function (btn) {
    btn.addEventListener("click", async function () {
      if (deferredPrompt) {
        var promptEvent = deferredPrompt;
        deferredPrompt = null;
        try {
          await promptEvent.prompt();
          await promptEvent.userChoice;
        } catch (err) {}
        return;
      }
      var modalEl = document.getElementById("installHelpModal");
      if (modalEl && window.bootstrap) {
        new bootstrap.Modal(modalEl).show();
      } else {
        alert("To install: open your browser menu and choose 'Install app' or 'Add to Home screen'.");
      }
    });
  });

  // Share a PDF through the browser/phone share sheet when supported
  document.addEventListener("click", async function (e) {
    var btn = e.target.closest("[data-share-url]");
    if (!btn) return;
    var url = btn.getAttribute("data-share-url");
    var name = btn.getAttribute("data-share-name") || "document.pdf";
    try {
      var res = await fetch(url, { credentials: "same-origin" });
      var blob = await res.blob();
      var file = new File([blob], name, { type: "application/pdf" });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title: name });
        return;
      }
      if (navigator.share) {
        await navigator.share({ title: name, url: new URL(url, location.href).href });
        return;
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
    }
    window.open(url, "_blank");
  });
})();
