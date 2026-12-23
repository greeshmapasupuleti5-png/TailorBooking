/* ==========================================================================
   TailorBooking — Frontend Utilities & Interactive API Client
   ========================================================================== */

const TB = (() => {
  const ORDER_STAGES = [
    "Order Placed",
    "Fabric Cut",
    "Stitching",
    "First Fitting",
    "Finishing",
    "Ready",
    "Out for Delivery",
    "Delivered",
  ];

  function escapeHtml(val) {
    if (val === null || val === undefined) return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatINR(num) {
    const n = Number(num || 0);
    return "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  }

  function formatDate(isoStr) {
    if (!isoStr) return "—";
    const part = String(isoStr).slice(0, 10);
    const d = new Date(part + "T00:00:00");
    if (isNaN(d.getTime())) return isoStr;
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  }

  function formatDateTime(isoStr) {
    if (!isoStr) return "—";
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return isoStr;
    return d.toLocaleString("en-IN", {
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function todayISO(offsetDays = 0) {
    const d = new Date();
    d.setDate(d.getDate() + offsetDays);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}`;
  }

  function statusBadgeClass(status) {
    const s = String(status || "").toLowerCase();
    if (["confirmed", "completed", "delivered", "ready", "aws_sns_published"].includes(s)) return "badge-ok";
    if (["pending", "scheduled", "first fitting", "local_simulated"].includes(s)) return "badge-warn";
    if (["in transit", "picked up", "out for delivery", "stitching", "fabric cut", "finishing", "order placed"].includes(s)) return "badge-info";
    if (["cancelled", "sns_error_fallback"].includes(s)) return "badge-bad";
    return "badge-neutral";
  }

  function badge(text) {
    return `<span class="badge ${statusBadgeClass(text)}">${escapeHtml(text)}</span>`;
  }

  function renderPipeline(currentStatus) {
    if (currentStatus === "Cancelled") {
      return `<div style="margin:0.65rem 0">${badge("Cancelled")}</div>`;
    }
    const idx = ORDER_STAGES.indexOf(currentStatus);
    return `
      <div class="pipeline" aria-label="Order progress">
        ${ORDER_STAGES.map((stage, i) => {
          let cls = "";
          if (i < idx) cls = "done";
          else if (i === idx) cls = "current";
          return `
            <div class="pipeline-step ${cls}">
              <div class="pipeline-bar"></div>
              <span class="pipeline-label">${escapeHtml(stage)}</span>
            </div>
          `;
        }).join("")}
      </div>
    `;
  }

  async function api(url, options = {}) {
    const cfg = {
      method: options.method || "GET",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      credentials: "same-origin",
    };
    if (options.body !== undefined) {
      cfg.body = JSON.stringify(options.body);
    }
    const res = await fetch(url, cfg);
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = {};
    }
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function toast(message, type = "info") {
    let stack = document.getElementById("toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.id = "toast-stack";
      stack.className = "toast-container";
      document.body.appendChild(stack);
    }
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.setAttribute("role", "status");
    el.innerHTML = `<span>${escapeHtml(message)}</span>`;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.25s ease";
      setTimeout(() => el.remove(), 260);
    }, 3600);
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) {
      el.classList.add("open");
      document.body.style.overflow = "hidden";
    }
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) {
      el.classList.remove("open");
      document.body.style.overflow = "";
    }
  }

  function initShell() {
    const header = document.getElementById("site-header");
    if (header) {
      window.addEventListener("scroll", () => {
        header.classList.toggle("scrolled", window.scrollY > 12);
      });
    }

    const navToggle = document.getElementById("nav-toggle");
    const navLinks = document.getElementById("nav-links");
    if (navToggle && navLinks) {
      navToggle.addEventListener("click", () => {
        navLinks.classList.toggle("mobile-open");
      });
    }

    const logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        try {
          await api("/api/auth/logout", { method: "POST" });
          toast("Signed out successfully.", "success");
          setTimeout(() => (window.location.href = "/"), 350);
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    // Close modals when clicking backdrop or pressing Escape
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closeModal(backdrop.id);
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal-backdrop.open").forEach((m) => closeModal(m.id));
      }
    });

    // Global tab switcher
    document.querySelectorAll("[data-tab-target]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const group = btn.closest("[data-tab-group]") || document;
        const target = btn.getAttribute("data-tab-target");
        group.querySelectorAll("[data-tab-target]").forEach((b) => b.classList.remove("active"));
        group.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        const panel = document.getElementById(target);
        if (panel) panel.classList.add("active");
      });
    });
  }

  document.addEventListener("DOMContentLoaded", initShell);

  return {
    ORDER_STAGES,
    escapeHtml,
    formatINR,
    formatDate,
    formatDateTime,
    todayISO,
    statusBadgeClass,
    badge,
    renderPipeline,
    api,
    toast,
    openModal,
    closeModal,
  };
})();
