(function () {
  function generatePassword(length) {
    length = Math.max(16, length || 16);
    var groups = [
      "ABCDEFGHJKLMNPQRSTUVWXYZ",
      "abcdefghijkmnopqrstuvwxyz",
      "23456789",
      "!@#$%^&*_-+=?"
    ];
    var all = groups.join("");
    var bytes = new Uint32Array(length);
    crypto.getRandomValues(bytes);
    var chars = groups.map(function (group, i) {
      return group[bytes[i] % group.length];
    });
    for (var i = chars.length; i < length; i++) {
      chars.push(all[bytes[i] % all.length]);
    }
    for (var j = chars.length - 1; j > 0; j--) {
      var k = bytes[j] % (j + 1);
      var tmp = chars[j];
      chars[j] = chars[k];
      chars[k] = tmp;
    }
    return chars.join("");
  }

  function strength(password) {
    var score = 0;
    if (password.length >= 12) score++;
    if (password.length >= 16) score++;
    if (/[A-Z]/.test(password) && /[a-z]/.test(password)) score++;
    if (/\d/.test(password)) score++;
    if (/[^A-Za-z0-9]/.test(password)) score++;
    return Math.min(5, score);
  }

  function initPair(container) {
    var password = container.querySelector('[data-password-primary]');
    var confirm = container.querySelector('[data-password-confirm]');
    if (!password) return;
    var bar = container.querySelector("[data-password-strength]");
    var text = container.querySelector("[data-password-strength-text]");
    var match = container.querySelector("[data-password-match]");

    function update() {
      var value = password.value || "";
      var score = strength(value);
      if (bar) {
        bar.style.width = (value ? score * 20 : 0) + "%";
        bar.className = "progress-bar " + (score <= 2 ? "bg-danger" : score <= 3 ? "bg-warning" : "bg-success");
      }
      if (text) {
        if (!value) {
          text.textContent = "Minimum 12 characters with uppercase, lowercase, numbers, and symbols.";
          text.className = "small text-muted mt-1";
        } else if (value.length < 12) {
          text.textContent = "Too short (" + value.length + "/12 characters minimum).";
          text.className = "small text-danger mt-1";
        } else if (score < 4) {
          text.textContent = "Moderate password.";
          text.className = "small text-warning mt-1";
        } else {
          text.textContent = "Strong password.";
          text.className = "small text-success mt-1";
        }
      }
      if (match && confirm) {
        if (!confirm.value) {
          match.textContent = "";
        } else if (password.value === confirm.value) {
          match.textContent = "Passwords match.";
          match.className = "small text-success mt-1";
        } else {
          match.textContent = "Passwords do not match.";
          match.className = "small text-danger mt-1";
        }
      }
    }

    password.addEventListener("input", update);
    if (confirm) confirm.addEventListener("input", update);
    container.querySelectorAll("[data-password-toggle]").forEach(function (button) {
      button.addEventListener("click", function () {
        var target = container.querySelector(button.dataset.passwordToggle);
        if (!target) return;
        target.type = target.type === "password" ? "text" : "password";
        button.querySelector("i").className = target.type === "password" ? "bi bi-eye" : "bi bi-eye-slash";
      });
    });

    function populate() {
      var generated = generatePassword(16);
      password.value = generated;
      if (confirm) confirm.value = generated;
      update();
    }
    container.querySelectorAll("[data-password-generate]").forEach(function (button) {
      button.addEventListener("click", populate);
    });
    container.querySelectorAll("[data-password-copy]").forEach(function (button) {
      button.addEventListener("click", function () {
        if (password.value) navigator.clipboard.writeText(password.value).catch(function () {});
      });
    });
    update();
  }

  document.querySelectorAll("[data-password-tools]").forEach(initPair);
})();
