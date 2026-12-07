/* Guarda estado y nota desde "Mi lista" en cuanto cambias el desplegable. */
document.documentElement.classList.add("js");

document.querySelectorAll(".quick-form[data-quick-url]").forEach(function (form) {
  const status = form.querySelector('select[name="status"]');
  const rating = form.querySelector('select[name="rating"]');
  const feedback = form.querySelector(".quick-saved");
  const button = form.querySelector('button[type="submit"]');

  /* Con JavaScript el botón "Guardar" ya no hace falta. */
  if (button) {
    button.hidden = true;
    button.style.display = "none";
  }

  let saving = false;
  let pending = false;

  function show(message, ok) {
    if (!feedback) return;
    feedback.textContent = message;
    feedback.classList.toggle("error", !ok);
    feedback.classList.add("visible");
    clearTimeout(form._feedbackTimer);
    form._feedbackTimer = setTimeout(function () {
      feedback.classList.remove("visible");
    }, 1800);
  }

  async function save() {
    if (saving) {
      pending = true;
      return;
    }
    saving = true;
    const body = new FormData();
    body.append("status", status.value);
    body.append("rating", rating.value);

    try {
      const response = await fetch(form.dataset.quickUrl, {
        method: "POST",
        body: body,
        headers: {"X-Requested-With": "XMLHttpRequest"},
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (!data.ok) throw new Error(data.error || "No se pudo guardar");

      const card = form.closest(".entry-card");
      if (card) {
        const badge = card.querySelector(".tags .chip");
        if (badge && data.status) {
          const option = status.querySelector('option[value="' + data.status + '"]');
          badge.textContent = option ? option.dataset.label : data.status;
          badge.className = "chip chip-" + data.status;
        }
        const chip = card.querySelector(".tags .rating");
        if (chip) {
          chip.textContent = data.rating ? "★ " + data.rating + "/10" : "Sin nota";
          chip.classList.toggle("muted", !data.rating);
        }
      }
      show("✓", true);
    } catch (error) {
      show("✗", false);
    } finally {
      saving = false;
      if (pending) {
        pending = false;
        save();
      }
    }
  }

  [status, rating].forEach(function (select) {
    if (select) select.addEventListener("change", save);
  });
});
