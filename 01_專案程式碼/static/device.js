/* Automatic Mobile vs Desktop detector & responsive body class helper */
(function () {
  const MOBILE_UA_RE = /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini|Mobile|Line\//i;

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

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", detectDevice);
  } else {
    detectDevice();
  }
  window.addEventListener("resize", detectDevice, { passive: true });
  window.addEventListener("orientationchange", detectDevice, { passive: true });
})();
