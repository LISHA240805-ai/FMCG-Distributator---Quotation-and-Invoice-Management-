// Live-preview line-item controller for Quotations & Invoices.
// Uses identical Decimal/rounding rules as core/utils.py calc_totals().
(function () {
  var form = document.getElementById("doc-form");
  if (!form) return;

  var kind = form.dataset.kind;
  var docId = form.dataset.docId || "new";
  var products = JSON.parse(document.getElementById("products-data").textContent || "{}");
  var customers = JSON.parse(document.getElementById("customers-data").textContent || "{}");
  var customPrices = JSON.parse(document.getElementById("custom-prices-data").textContent || "{}");
  var bizMeta = JSON.parse(document.getElementById("biz-meta-data").textContent || "{}");

  var itemsEl = document.getElementById("items");
  var tpl = document.getElementById("item-template");
  var totalForms = form.querySelector('input[name$="-TOTAL_FORMS"]');
  var initialForms = form.querySelector('input[name$="-INITIAL_FORMS"]');
  var prefix = totalForms.name.replace("-TOTAL_FORMS", "");

  var customerSelect = form.querySelector('select[name="customer"]');
  var dateInput = form.querySelector('input[name="date"]');
  var dueInput = form.querySelector('input[name="valid_until"], input[name="due_date"]');
  var posInput = form.querySelector('input[name="place_of_supply"]');
  var payTermsInput = form.querySelector('input[name="payment_terms"]');
  var delivInput = form.querySelector('input[name="delivery_conditions"]');
  var notesInput = form.querySelector('textarea[name="notes"]');
  var discountInput = form.querySelector('input[name="discount_pct"]');
  var filterInput = document.getElementById("product-filter-input");

  function round2(x) { return Math.round((x + Number.EPSILON) * 100) / 100; }
  function num(v) { var n = parseFloat(v); return isNaN(n) ? 0 : n; }
  function money(x) { return x.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
  function rows() { return itemsEl.querySelectorAll("[data-row]"); }
  function esc(s) {
    var d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  function populateSelect(selectEl, selectedId, filterText) {
    var q = (filterText || "").trim().toLowerCase();
    var currentVal = selectedId || selectEl.value;
    selectEl.innerHTML = '<option value="">Choose a product...</option>';
    Object.keys(products).forEach(function (id) {
      var p = products[id];
      var hay = (p.sku + " " + p.name + " " + (p.barcode || "") + " " + (p.category || "")).toLowerCase();
      if (q && id !== currentVal && hay.indexOf(q) === -1) return;
      var opt = document.createElement("option");
      opt.value = id;
      opt.textContent = p.sku + " - " + p.name + " (₹" + p.price + "/" + p.unit + ", Stock: " + p.stock + ")";
      if (id === currentVal) opt.selected = true;
      selectEl.appendChild(opt);
    });
  }

  function applyCustomerPrice(row, pid) {
    var cid = customerSelect ? customerSelect.value : "";
    var qty = num(row.querySelector(".item-qty").value) || 1;
    var p = products[pid];
    if (!p) return;
    var rate = p.price;
    var disc = 0;
    if (cid && customPrices[cid] && customPrices[cid][pid]) {
      var cp = customPrices[cid][pid];
      if (qty >= num(cp.min_qty)) {
        rate = cp.price;
        disc = num(cp.discount_pct);
      }
    }
    row.querySelector(".item-price").value = rate;
    var discEl = row.querySelector(".item-disc");
    if (discEl && !discEl.dataset.manual) discEl.value = disc;
    row.querySelector(".item-tax").value = p.tax;
  }

  function isInterstate() {
    var cid = customerSelect ? customerSelect.value : "";
    var cust = cid ? customers[cid] : null;
    var bg = (bizMeta.gstin || "").trim();
    var cg = cust ? (cust.gstin || "").trim() : "";
    if (bg.length >= 2 && cg.length >= 2 && /^\d{2}/.test(bg) && /^\d{2}/.test(cg)) {
      return bg.slice(0, 2) !== cg.slice(0, 2);
    }
    var bs = (bizMeta.state || "").trim().toLowerCase();
    var pos = ((posInput && posInput.value) || (cust && cust.state) || "").trim().toLowerCase();
    if (bs && pos) return bs !== pos;
    return false;
  }

  function recalc() {
    var disc = Math.min(Math.max(num(discountInput && discountInput.value), 0), 100) / 100;
    var subtotal = 0;
    var taxRaw = 0;
    var previewRowsHtml = "";

    rows().forEach(function (row) {
      var pid = row.querySelector('input[type="hidden"]').value;
      var qty = num(row.querySelector(".item-qty").value);
      var freeQty = num((row.querySelector(".item-free") || {}).value);
      var price = num(row.querySelector(".item-price").value);
      var lineDisc = Math.min(Math.max(num((row.querySelector(".item-disc") || {}).value), 0), 100) / 100;
      var rate = num(row.querySelector(".item-tax").value);
      var line = round2(qty * price * (1 - lineDisc));
      row.querySelector(".line-amount").textContent = money(line);
      subtotal += line;
      taxRaw += line * (1 - disc) * rate / 100;

      var hint = row.querySelector(".stock-hint");
      if (pid && products[pid]) {
        var p = products[pid];
        var stock = num(p.stock);
        var need = qty + freeQty;
        hint.textContent = "In stock: " + stock + " " + p.unit + (p.hsn ? " · HSN " + p.hsn : "");
        hint.className = "stock-hint " + (kind === "invoice" && need > stock ? "text-danger fw-semibold" : "text-muted");
        previewRowsHtml +=
          "<tr>" +
          "<td><div class='fw-semibold'>" + esc(p.name) + "</div><div class='text-muted' style='font-size:.75rem'>" + esc(p.sku) + (freeQty > 0 ? " · +" + freeQty + " free" : "") + "</div></td>" +
          "<td class='text-end num'>" + qty + " " + esc(p.unit) + "</td>" +
          "<td class='text-end num'>₹" + money(price) + (lineDisc > 0 ? "<div class='text-muted' style='font-size:.7rem'>-" + round2(lineDisc * 100) + "%</div>" : "") + "</td>" +
          "<td class='text-end num'>" + rate + "%</td>" +
          "<td class='text-end num fw-semibold'>₹" + money(line) + "</td>" +
          "</tr>";
      } else {
        hint.textContent = "Pick a product";
        hint.className = "stock-hint text-muted";
      }
    });

    var sub2 = round2(subtotal);
    var discount = round2(sub2 * disc);
    var taxable = round2(sub2 - discount);
    var tax = round2(taxRaw);
    var total = round2(taxable + tax);
    var interstate = isInterstate();
    var cgst = interstate ? 0 : round2(tax / 2);
    var sgst = interstate ? 0 : round2(tax - cgst);
    var igst = interstate ? tax : 0;

    document.getElementById("t-sub").textContent = "₹" + money(sub2);
    document.getElementById("t-disc").textContent = "- ₹" + money(discount);
    document.getElementById("t-taxable").textContent = "₹" + money(taxable);
    document.getElementById("t-tax-label").textContent = interstate ? "GST (IGST)" : "GST (CGST + SGST)";
    document.getElementById("t-tax").textContent = "₹" + money(tax);
    document.getElementById("t-total").textContent = "₹" + money(total);

    // Update right-hand live preview
    document.getElementById("pv-date").textContent = (dateInput && dateInput.value) || "—";
    document.getElementById("pv-due").textContent = (dueInput && dueInput.value) || "—";

    var cid = customerSelect ? customerSelect.value : "";
    var cust = cid ? customers[cid] : null;
    document.getElementById("pv-cust-name").textContent = cust ? cust.name : "Select a customer";
    document.getElementById("pv-cust-meta").textContent = cust
      ? [cust.phone, cust.address, cust.gstin ? "GSTIN: " + cust.gstin : ""].filter(Boolean).join(" · ") || "No contact details"
      : "Customer phone, address, and GSTIN will appear here.";

    document.getElementById("pv-items").innerHTML =
      previewRowsHtml || '<tr><td colspan="5" class="text-muted text-center py-3">Add products on the left to preview.</td></tr>';
    document.getElementById("pv-sub").textContent = "₹" + money(sub2);
    document.getElementById("pv-disc").textContent = "- ₹" + money(discount);
    document.getElementById("pv-taxable").textContent = "₹" + money(taxable);
    document.getElementById("pv-cgst").textContent = "₹" + money(cgst);
    document.getElementById("pv-sgst").textContent = "₹" + money(sgst);
    document.getElementById("pv-igst").textContent = "₹" + money(igst);
    document.getElementById("pv-cgst-row").classList.toggle("d-none", interstate);
    document.getElementById("pv-sgst-row").classList.toggle("d-none", interstate);
    document.getElementById("pv-igst-row").classList.toggle("d-none", !interstate);
    document.getElementById("pv-total").textContent = "₹" + money(total);

    var terms = [];
    if (payTermsInput && payTermsInput.value) terms.push("Payment: " + payTermsInput.value);
    if (delivInput && delivInput.value) terms.push("Delivery: " + delivInput.value);
    document.getElementById("pv-terms").textContent = terms.join(" · ");
    document.getElementById("pv-notes").textContent = (notesInput && notesInput.value) ? "Notes: " + notesInput.value : "";

    saveDraftLocal();
  }

  function reindex() {
    rows().forEach(function (row, i) {
      row.querySelectorAll("[name],[id],[for]").forEach(function (el) {
        ["name", "id", "for"].forEach(function (attr) {
          var v = el.getAttribute(attr);
          if (v) el.setAttribute(attr, v.replace(new RegExp(prefix + "-(\\d+|__prefix__)-"), prefix + "-" + i + "-"));
        });
      });
    });
    totalForms.value = rows().length;
    initialForms.value = 0;
  }

  function bind(row) {
    var hidden = row.querySelector('input[type="hidden"]');
    var selectEl = row.querySelector(".product-select");
    populateSelect(selectEl, hidden.value, filterInput ? filterInput.value : "");
    if (hidden.value) selectEl.value = hidden.value;

    selectEl.addEventListener("change", function () {
      var id = selectEl.value;
      var changed = hidden.value !== id;
      hidden.value = id;
      if (id && changed) {
        var q = row.querySelector(".item-qty");
        if (!q.value) q.value = "1";
        applyCustomerPrice(row, id);
      }
      recalc();
    });

    var discEl = row.querySelector(".item-disc");
    if (discEl) {
      discEl.addEventListener("input", function () { discEl.dataset.manual = "1"; });
    }

    row.querySelector(".remove-item").addEventListener("click", function () {
      row.remove();
      reindex();
      recalc();
    });
    row.querySelectorAll("input").forEach(function (i) { i.addEventListener("input", recalc); });
  }

  function addRow(pid) {
    var html = tpl.innerHTML.replace(/__prefix__/g, rows().length);
    var wrap = document.createElement("div");
    wrap.innerHTML = html.trim();
    var row = wrap.firstElementChild;
    itemsEl.appendChild(row);
    bind(row);
    if (pid && products[pid]) {
      row.querySelector('input[type="hidden"]').value = pid;
      row.querySelector(".product-select").value = pid;
      row.querySelector(".item-qty").value = "1";
      applyCustomerPrice(row, pid);
    }
    reindex();
    recalc();
    return row;
  }

  document.getElementById("add-item").addEventListener("click", function () {
    var row = addRow();
    var sel = row.querySelector(".product-select");
    if (sel) sel.focus();
  });

  // Filter product dropdowns & support barcode enter-to-add
  if (filterInput) {
    filterInput.addEventListener("input", function () {
      var q = filterInput.value;
      rows().forEach(function (row) {
        var hidden = row.querySelector('input[type="hidden"]');
        var sel = row.querySelector(".product-select");
        populateSelect(sel, hidden.value, q);
      });
    });
    filterInput.addEventListener("keydown", function (e) {
      if (e.key !== "Enter") return;
      e.preventDefault();
      var q = filterInput.value.trim().toLowerCase();
      if (!q) return;
      var exact = Object.keys(products).find(function (id) {
        var p = products[id];
        return (p.barcode && p.barcode.toLowerCase() === q) || p.sku.toLowerCase() === q;
      });
      if (exact) {
        addRow(exact);
        filterInput.value = "";
        filterInput.dispatchEvent(new Event("input"));
      }
    });
  }

  if (customerSelect) {
    customerSelect.addEventListener("change", function () {
      var c = customers[customerSelect.value];
      if (c) {
        if (posInput && c.state) posInput.value = c.state;
        if (payTermsInput && c.payment_terms) payTermsInput.value = c.payment_terms;
      }
      recalc();
    });
  }

  [dateInput, dueInput, posInput, payTermsInput, delivInput, notesInput, discountInput].forEach(function (el) {
    if (el) el.addEventListener("input", recalc);
  });

  // Local offline draft persistence for new documents
  var draftKey = "fmcg_draft_" + kind + "_" + docId;
  function saveDraftLocal() {
    if (docId !== "new") return;
    try {
      var lineData = [];
      rows().forEach(function (r) {
        lineData.push({
          product: r.querySelector('input[type="hidden"]').value,
          qty: r.querySelector(".item-qty").value,
          free: (r.querySelector(".item-free") || {}).value || "0",
          price: r.querySelector(".item-price").value,
          disc: (r.querySelector(".item-disc") || {}).value || "0",
          tax: r.querySelector(".item-tax").value,
        });
      });
      localStorage.setItem(draftKey, JSON.stringify({
        customer: customerSelect ? customerSelect.value : "",
        discount: discountInput ? discountInput.value : "0",
        notes: notesInput ? notesInput.value : "",
        lines: lineData,
      }));
    } catch (e) {}
  }

  function restoreDraftLocal() {
    if (docId !== "new" || rows().length > 0) return;
    try {
      var raw = localStorage.getItem(draftKey);
      if (!raw) { addRow(); return; }
      var d = JSON.parse(raw);
      if (d.customer && customerSelect && !customerSelect.value) customerSelect.value = d.customer;
      if (d.discount && discountInput) discountInput.value = d.discount;
      if (d.notes && notesInput) notesInput.value = d.notes;
      if (Array.isArray(d.lines) && d.lines.length) {
        d.lines.forEach(function (l) {
          var row = addRow(l.product);
          row.querySelector(".item-qty").value = l.qty || "1";
          if (row.querySelector(".item-free")) row.querySelector(".item-free").value = l.free || "0";
          row.querySelector(".item-price").value = l.price || "0";
          if (row.querySelector(".item-disc")) row.querySelector(".item-disc").value = l.disc || "0";
          row.querySelector(".item-tax").value = l.tax || "18";
        });
      } else {
        addRow();
      }
    } catch (e) {
      addRow();
    }
  }

  var clearBtn = document.getElementById("clear-draft-btn");
  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      try { localStorage.removeItem(draftKey); } catch (e) {}
      itemsEl.innerHTML = "";
      addRow();
      recalc();
    });
  }

  rows().forEach(bind);
  if (rows().length === 0) restoreDraftLocal();
  reindex();
  recalc();

  form.addEventListener("submit", function () {
    reindex();
    try { localStorage.removeItem(draftKey); } catch (e) {}
  });
})();
