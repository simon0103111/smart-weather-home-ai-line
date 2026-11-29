/* Automatic Mobile vs Desktop detector + Live Taiwan YYYY/MM/DD HH:MM clock */
(function () {
  const MOBILE_UA_RE = /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini|Mobile|Line\//i;

  function formatTaiwanDateTime(dateObj) {
    const d = dateObj || new Date();
    try {
      const parts = new Intl.DateTimeFormat("zh-TW", {
        timeZone: "Asia/Taipei",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).formatToParts(d);
      const map = {};
      for (const p of parts) map[p.type] = p.value;
      const hh = map.hour === "24" ? "00" : map.hour;
      return `${map.year}/${map.month}/${map.day} ${hh}:${map.minute}`;
    } catch (e) {
      const pad = (n) => String(n).padStart(2, "0");
      return `${d.getFullYear()}/${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
  }

  window.formatTaiwanDateTime = formatTaiwanDateTime;

  function updateAllLiveClocks() {
    const label = `🕒 ${formatTaiwanDateTime()}`;
    document.querySelectorAll("[data-live-clock]").forEach((el) => {
      el.textContent = label;
    });
  }

  window.updateAllLiveClocks = updateAllLiveClocks;

  function detectDevice() {
    const w = window.innerWidth || document.documentElement.clientWidth || 1024;
    const coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
    const uaMobile = MOBILE_UA_RE.test(navigator.userAgent || "");
    const isMobile = w <= 768 || (coarse && w <= 900) || (uaMobile && w <= 960);

    document.documentElement.dataset.device = isMobile ? "mobile" : "desktop";
    if (document.body) {
      document.body.classList.toggle("is-mobile", isMobile);
      document.body.classList.toggle("is-desktop", !isMobile);
    }
    const badge = document.getElementById("deviceModeBadge");
    if (badge) {
      badge.textContent = isMobile ? "📱 手機適配模式" : "💻 電腦寬螢幕模式";
    }
  }

  function init() {
    detectDevice();
    updateAllLiveClocks();
    setInterval(updateAllLiveClocks, 15000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
  window.addEventListener("resize", detectDevice, { passive: true });
  window.addEventListener("orientationchange", detectDevice, { passive: true });
})();
