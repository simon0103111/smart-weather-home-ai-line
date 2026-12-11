const DEVICE_ICONS = {
  living_light: "💡",
  air_conditioner: "❄️",
  air_purifier: "🌬️",
  dehumidifier: "💧",
};

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

function showDemoBox(text) {
  const box = document.getElementById("demoResultBox");
  if (!box) return;
  box.hidden = false;
  box.textContent = text;
}

async function loadHealth() {
  const pills = document.getElementById("statusPills");
  const nowStr =
    typeof window.formatTaiwanDateTime === "function"
      ? window.formatTaiwanDateTime()
      : new Date().toISOString().slice(0, 16).replace("T", " ").replace(/-/g, "/");
  try {
    const h = await apiJson("/health");
    const serverTime = h.time_taipei ? h.time_taipei.slice(0, 16).replace(/-/g, "/") : nowStr;
    const vmBadge =
      h.runtime_env && h.runtime_env.includes("VM")
        ? `<span class="pill pill-ok">🐧 ${escapeHtml(h.runtime_env)}</span>`
        : "";
    pills.innerHTML = `
      <span class="pill pill-ok">🟢 連線正常</span>
      <span class="pill" data-live-clock>🕒 ${escapeHtml(serverTime)}</span>
      ${vmBadge}
      <span class="pill pill-ok">排程：${escapeHtml(h.scheduler)}</span>
      <span class="pill ${h.has_ai_key ? "pill-ok" : "pill-warn"}">AI：${escapeHtml(h.ai_model)}</span>
    `;
  } catch (e) {
    pills.innerHTML = `
      <span class="pill pill-warn">🔴 連線異常</span>
      <span class="pill" data-live-clock>🕒 ${escapeHtml(nowStr)}</span>
    `;
  }
}

async function loadSettings() {
  const s = await apiJson("/api/settings");
  const citySel = document.getElementById("citySelect");
  if (citySel && s.city) citySel.value = s.city;
  const qMode = document.getElementById("quickPushMode");
  if (qMode && s.push_mode) qMode.value = s.push_mode;
  return s;
}

async function loadWeather({ refresh = false, withAi = false } = {}) {
  const city = document.getElementById("citySelect").value || "高雄市";
  const adviceEl = document.getElementById("wAdvice");
  if (withAi) {
    adviceEl.textContent = "正在呼叫高科大 IAI 模型 (Furen-std) 生成出門建議...";
  }
  const url = `/api/weather?city=${encodeURIComponent(city)}&refresh=${refresh ? 1 : 0}&ai=${withAi ? 1 : 0}`;
  const w = await apiJson(url);

  document.getElementById("wCity").textContent = `${w.city}（${w.day_label}）`;
  document.getElementById("wTemp").textContent = `${Math.round(w.min_temp)}° ~ ${Math.round(w.max_temp)}°C`;
  document.getElementById("wDesc").textContent = `${w.wx} ｜ ${w.ci || ""}`;
  document.getElementById("wPop").textContent = `${Math.round(w.pop)}%`;
  document.getElementById("wStation").textContent = w.station || w.city;
  document.getElementById("wPm25").textContent =
    w.pm25 !== null && w.pm25 !== undefined ? `${Math.round(w.pm25)} μg/m³` : "無資料";

  const aqiEl = document.getElementById("wAqi");
  aqiEl.textContent =
    w.aqi !== null && w.aqi !== undefined ? `${Math.round(w.aqi)} (${w.air_status})` : w.air_status;
  aqiEl.style.color = w.air_color || "#135d7f";

  adviceEl.textContent = w.ai_advice || w.rule_advice;
  document.getElementById("wAdviceSource").textContent = w.advice_source || "即時規則";
  const tlEl = document.getElementById("wTimeline");
  if (tlEl) {
    const slots = w.timeline || [];
    tlEl.innerHTML = slots.map((s) => `
      <div class="timeline-slot">
        <span class="tl-label">${escapeHtml(s.label)}</span>
        <strong class="tl-temp">${Math.round(s.min_temp)}~${Math.round(s.max_temp)}°C</strong>
        <span class="tl-pop">☔ ${Math.round(s.pop)}% ｜ ${escapeHtml(s.wx.slice(0, 6))}</span>
      </div>
    `).join("");
  }
  document.getElementById("wMeta").textContent =
    `氣象來源：${w.weather_source} ｜ 空品來源：${w.air_source} ｜ ${w.rain_gear || ""} ｜ 更新：${w.updated_at}`;
}

async function loadHomeStatus() {
  const data = await apiJson("/api/home/status");
  const grid = document.getElementById("deviceGrid");

  grid.innerHTML = (data.devices || [])
    .map((d) => {
      const icon = DEVICE_ICONS[d.device_id] || "🔌";
      const onClass = d.is_on ? "is-on" : "";
      const btnText = d.is_on ? "運作中 (點此關閉)" : "已關閉 (點此開啟)";
      const btnClass = d.is_on ? "btn-green" : "btn-outline";
      return `
        <div class="device-card ${onClass}">
          <div class="device-info">
            <strong>${icon} ${escapeHtml(d.name)}</strong>
            <small>模式：${escapeHtml(d.mode)}</small>
          </div>
          <button class="btn ${btnClass}" onclick="toggleDevice('${d.device_id}', ${!d.is_on})">
            ${btnText}
          </button>
        </div>
      `;
    })
    .join("");

  document.getElementById("ledLight").classList.toggle("on", !!data.light);
  document.getElementById("ledAc").classList.toggle("on", !!data.ac);
  document.getElementById("ledPurifier").classList.toggle("on", !!data.purifier);
  document.getElementById("ledDehum").classList.toggle("on", !!data.dehumidifier);

  const fan = document.getElementById("servoFan");
  fan.classList.toggle("spinning", !!data.ac);
  document.getElementById("servoStatus").textContent = data.ac ? "葉片擺動中" : "風扇待機";

  const oled = document.getElementById("oledScreen");
  oled.innerHTML = `
    <div>SMART HOME [${escapeHtml(data.city)}]</div>
    <div>T:${Math.round(data.temp_min)}-${Math.round(data.temp_max)}C POP:${Math.round(data.pop)}%</div>
    <div>PM2.5:${Math.round(data.pm25 || 0)} AQI:${Math.round(data.aqi || 0)}</div>
    <div>L:${data.light ? "ON" : "OF"} AC:${data.ac ? "ON" : "OF"} P:${data.purifier ? "ON" : "OF"} D:${data.dehumidifier ? "ON" : "OF"}</div>
  `;
}

async function toggleDevice(deviceId, isOn) {
  await apiJson("/api/home/control", {
    method: "POST",
    body: JSON.stringify({ device_id: deviceId, is_on: isOn }),
  });
  await loadHomeStatus();
}

async function loadEvents() {
  const list = document.getElementById("eventList");
  if (!list) return;
  const data = await apiJson("/api/events");
  const events = data.events || [];
  if (!events.length) {
    list.innerHTML = `<p class="muted">目前尚無公共行事曆提醒。可點右上角「+1 分鐘後測試提醒」或直接輸入新增！</p>`;
    return;
  }
  list.innerHTML = events
    .map((e) => {
      const done = Boolean(e.is_notified);
      return `
        <div class="event-item ${done ? "done" : ""}">
          <div>
            <strong>${escapeHtml(e.title)}</strong>
            <span class="event-tag ${done ? "tag-done" : "tag-pending"}">
              ${done ? "已推播" : "待推播"}
            </span>
            <div class="muted">🕒 ${escapeHtml(e.remind_at)} ｜ 來源：${escapeHtml(e.source)}</div>
          </div>
          <button class="btn btn-danger" onclick="deleteEvent(${e.id})">刪除</button>
        </div>
      `;
    })
    .join("");
}

async function deleteEvent(id) {
  await apiJson(`/api/events/${id}`, { method: "DELETE" });
  await loadEvents();
}

document.addEventListener("DOMContentLoaded", async () => {
  await loadHealth();
  setInterval(loadHealth, 30000);
  await loadSettings();
  const initTasks = [loadWeather(), loadHomeStatus()];
  if (document.getElementById("eventList")) {
    initTasks.push(loadEvents());
  }
  await Promise.all(initTasks);

  const eventTimeInput = document.getElementById("eventTime");
  if (eventTimeInput) {
    const d = new Date(Date.now() + 5 * 60000);
    d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    eventTimeInput.value = d.toISOString().slice(0, 16);
  }

  document.getElementById("citySelect").addEventListener("change", () => loadWeather());
  document.getElementById("btnRefreshWeather").addEventListener("click", () => loadWeather({ refresh: true }));
  document.getElementById("btnAskAIAdvice").addEventListener("click", () => loadWeather({ withAi: true }));

  // Owner-only quick push bar (only rendered when admin)
  const quickModeEl = document.getElementById("quickPushMode");
  const quickPushBtn = document.getElementById("btnPushWeatherLine");
  if (quickModeEl) {
    quickModeEl.addEventListener("change", async (e) => {
      await apiJson("/api/settings", { method: "POST", body: JSON.stringify({ push_mode: e.target.value }) });
    });
  }
  if (quickPushBtn) {
    quickPushBtn.addEventListener("click", async () => {
      const city = document.getElementById("citySelect").value || "高雄市";
      const pushMode = quickModeEl ? quickModeEl.value : "single";
      const modeLabel = pushMode === "broadcast" ? "全部已加好友的人" : "你本人";
      const toast = document.getElementById("weatherPushToast");
      toast.hidden = false;
      toast.textContent = `⏳ 正在傳送「${city}」最新天氣＋PM2.5 給【${modeLabel}】...`;
      try {
        const res = await apiJson("/api/weather/push-line", {
          method: "POST",
          body: JSON.stringify({ city, push_mode: pushMode }),
        });
        toast.textContent = res.ok
          ? `✅ 已成功傳送「${res.city}」天氣與 PM2.5 卡片給【${modeLabel}】！（${res.detail}）`
          : `⚠️ 傳送失敗：${res.detail}`;
      } catch (err) {
        toast.textContent = `❌ 錯誤：${err.message}`;
      }
    });
  }

  document.getElementById("btnHomeArrive").addEventListener("click", async () => {
    const res = await apiJson("/api/home/control", {
      method: "POST",
      body: JSON.stringify({ mode: "home_arrive", notify_line: false }),
    });
    showDemoBox(res.summary);
    await loadHomeStatus();
  });

  document.getElementById("btnHomeLeave").addEventListener("click", async () => {
    const res = await apiJson("/api/home/control", {
      method: "POST",
      body: JSON.stringify({ mode: "home_leave", notify_line: false }),
    });
    showDemoBox(res.summary);
    await loadHomeStatus();
  });

  const eventForm = document.getElementById("eventForm");
  if (eventForm) {
    eventForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = document.getElementById("eventTitle").value.trim();
      const remindAt = document.getElementById("eventTime").value;
      await apiJson("/api/events", {
        method: "POST",
        body: JSON.stringify({ title, remind_at: remindAt }),
      });
      document.getElementById("eventTitle").value = "";
      await loadEvents();
    });
  }

  const btnQuick1Min = document.getElementById("btnQuick1Min");
  if (btnQuick1Min) {
    btnQuick1Min.addEventListener("click", async () => {
      const res = await apiJson("/api/events/quick-demo", {
        method: "POST",
        body: JSON.stringify({ title: "現場 Demo：1 分鐘行事曆自動推播" }),
      });
      showDemoBox(`⚡ 已建立 1 分鐘後測試提醒（${res.event.remind_at}），時間到將自動發送 LINE 推播！`);
      await loadEvents();
    });
  }

  document.getElementById("btnRunAiTest").addEventListener("click", async () => {
    const input = document.getElementById("aiTestInput").value.trim();
    if (!input) return;
    const forceWeb = Boolean(document.getElementById("aiTestForceWeb")?.checked);
    const out = document.getElementById("aiTestOutput");
    out.hidden = false;
    out.textContent = forceWeb ? "🌐 正在即時連網查詢並整理回覆..." : "⏳ AI 思考與處理中...";
    try {
      const res = await apiJson("/api/ai/parse", {
        method: "POST",
        body: JSON.stringify({ text: input, force_web: forceWeb }),
      });
      out.textContent = `[意圖：${res.intent}｜解析器：${res.parsed?.parser || "-"}]\n\n${res.reply_text}`;
      await Promise.all([loadEvents(), loadHomeStatus()]);
    } catch (err) {
      out.textContent = `❌ 錯誤：${err.message}`;
    }
  });

  setInterval(() => {
    loadHealth().catch(() => {});
    loadHomeStatus().catch(() => {});
    loadEvents().catch(() => {});
  }, 5000);

  setInterval(() => {
    loadWeather({ refresh: false }).catch(() => {});
  }, 3600 * 1000);
});
