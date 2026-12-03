(() => {
  "use strict";

  const BUTTON_KEYS = [
    "a", "b", "x", "y",
    "lb", "rb", "ls", "rs",
    "back", "start", "guide",
    "du", "dd", "dl", "dr",
  ];
  const AXIS_KEYS = ["lx", "ly", "rx", "ry", "lt", "rt"];
  const SEND_INTERVAL_MS = 15; // ~66 updates per second
  const STICK_DEADZONE = 0.08;

  const $ = (id) => document.getElementById(id);
  const connectScreen = $("connect-screen");
  const gameScreen = $("game-screen");
  const hostInput = $("host");
  const tokenInput = $("token-input");
  const connectBtn = $("connect-btn");
  const connectError = $("connect-error");
  const disconnectBtn = $("disconnect-btn");
  const statusDot = $("status-dot");
  const statusText = $("status-text");
  const pingLabel = $("ping");

  const params = new URLSearchParams(location.search);
  let token = params.get("token") || localStorage.getItem("xpad.token") || "";
  if (params.get("token")) {
    localStorage.setItem("xpad.token", token);
  }
  tokenInput.value = token;

  const defaultHost =
    params.get("host") ||
    localStorage.getItem("xpad.host") ||
    location.host ||
    "";
  hostInput.value = defaultHost;

  const state = {
    b: Object.fromEntries(BUTTON_KEYS.map((key) => [key, false])),
    a: Object.fromEntries(AXIS_KEYS.map((key) => [key, 0])),
  };

  let socket = null;
  let socketGen = 0;
  let running = false;
  let rafId = 0;
  let seq = 0;
  let lastSend = 0;
  let pingTimer = 0;
  let wakeLock = null;
  let lastVibration = 0;

  /* ------------------------------------------------------------ ui helpers */

  function setStatus(mode, text) {
    statusDot.className = "status-dot " + mode;
    statusText.textContent = text;
  }

  function showConnect(message) {
    connectScreen.classList.remove("hidden");
    gameScreen.classList.add("hidden");
    connectBtn.disabled = false;
    connectBtn.textContent = "Подключиться";
    if (message) connectError.textContent = message;
  }

  function showGame() {
    connectScreen.classList.add("hidden");
    gameScreen.classList.remove("hidden");
    connectError.textContent = "";
    pingLabel.textContent = "— мс";
  }

  function deviceName() {
    const ua = navigator.userAgent;
    if (/iPhone/.test(ua)) return "iPhone";
    if (/iPad/.test(ua)) return "iPad";
    if (/Android/.test(ua)) return "Android";
    return "Browser";
  }

  /* --------------------------------------------------------------- network */

  function parseHost(rawHost) {
    let value = rawHost.trim();
    if (!value) throw new Error("empty host");
    if (/^wss:\/\//i.test(value)) {
      value = "https://" + value.slice(6);
    } else if (/^ws:\/\//i.test(value)) {
      value = "http://" + value.slice(5);
    } else if (!/^https?:\/\//i.test(value)) {
      value = "http://" + value;
    }

    let parsed;
    try {
      parsed = new URL(value);
    } catch (_) {
      throw new Error("bad host");
    }
    if (!parsed.host) throw new Error("bad host");
    return { host: parsed.host, token: parsed.searchParams.get("token") || "" };
  }

  function send(message) {
    if (socket && socket.readyState === WebSocket.OPEN) {
      try {
        socket.send(JSON.stringify(message));
      } catch (_) {
        /* ignore transient send errors */
      }
    }
  }

  function connect() {
    const rawHost = hostInput.value.trim();
    if (!rawHost) {
      connectError.textContent = "Введите адрес компьютера.";
      return;
    }

    let target;
    try {
      target = parseHost(rawHost);
    } catch (_) {
      connectError.textContent = "Неверный адрес компьютера.";
      return;
    }

    // Allow pasting the whole printed URL (with ?token=…) into the host field.
    if (target.token) {
      token = target.token;
      tokenInput.value = target.token;
    } else {
      token = tokenInput.value.trim();
    }

    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    let url = `${scheme}//${target.host}/ws`;
    if (token) url += `?token=${encodeURIComponent(token)}`;

    hostInput.value = target.host;
    localStorage.setItem("xpad.host", target.host);
    if (token) {
      localStorage.setItem("xpad.token", token);
    } else {
      localStorage.removeItem("xpad.token");
    }

    connectError.textContent = "";
    connectBtn.disabled = true;
    connectBtn.textContent = "Подключение…";

    if (socket) {
      try {
        socket.onclose = null;
        socket.close();
      } catch (_) {
        /* noop */
      }
      socket = null;
    }

    const generation = ++socketGen;
    let sock;
    try {
      sock = new WebSocket(url);
    } catch (_) {
      showConnect("Не удалось создать соединение. Проверьте адрес.");
      return;
    }
    socket = sock;

    sock.onopen = () => {
      if (generation !== socketGen) return;
      localStorage.setItem("xpad.autoconnect", "1");
      showGame();
      setStatus("waiting", "Подключено");
      startLoop();
      startPing();
      requestWakeLock();
      send({ t: "hello", v: 1, name: deviceName() });
    };

    sock.onmessage = (event) => {
      if (generation !== socketGen) return;
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (_) {
        return;
      }
      handleMessage(message);
    };

    sock.onclose = (event) => {
      if (generation !== socketGen) return;
      stopLoop();
      stopPing();
      releaseWakeLock();
      socket = null;
      setStatus("offline", "Нет связи");
      const reason =
        event.code === 4003
          ? "Неверный код доступа (token)."
          : "Соединение потеряно. Проверьте Wi-Fi и адрес компьютера.";
      showConnect(reason);
    };

    sock.onerror = () => {
      /* onclose carries the actionable information */
    };
  }

  function handleMessage(message) {
    switch (message.t) {
      case "hello":
        setStatus("online", "Готово");
        break;

      case "status":
        if (message.you_active) {
          setStatus("online", "Управление активно");
        } else if (message.clients > 1) {
          setStatus("waiting", "Ожидание (занято)");
        } else {
          setStatus("waiting", "Ожидание");
        }
        break;

      case "pong": {
        const sentAt = Number(message.ts);
        if (Number.isFinite(sentAt) && sentAt > 0) {
          const latency = Math.max(0, Math.round(Date.now() - sentAt));
          pingLabel.textContent = `${latency} мс`;
        }
        break;
      }

      case "rumble":
        vibrate(message.l, message.s);
        break;

      case "error":
        connectError.textContent = message.message || "Ошибка сервера.";
        setStatus("offline", "Ошибка");
        break;

      default:
        break;
    }
  }

  function startPing() {
    stopPing();
    const ping = () => send({ t: "ping", ts: Date.now() });
    ping();
    pingTimer = window.setInterval(ping, 2000);
  }

  function stopPing() {
    if (pingTimer) {
      window.clearInterval(pingTimer);
      pingTimer = 0;
    }
  }

  /* ----------------------------------------------------------- input loop */

  function startLoop() {
    if (running) return;
    running = true;
    lastSend = 0;

    const tick = () => {
      if (!running) return;
      const now = performance.now();
      if (now - lastSend >= SEND_INTERVAL_MS) {
        lastSend = now;
        send({ t: "input", seq: ++seq, b: state.b, a: state.a });
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
  }

  function stopLoop() {
    running = false;
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    sendNeutral();
  }

  function sendNeutral() {
    for (const key of BUTTON_KEYS) state.b[key] = false;
    for (const key of AXIS_KEYS) state.a[key] = 0;

    document.querySelectorAll(".pressed").forEach((node) => {
      node.classList.remove("pressed");
    });
    document.querySelectorAll(".stick-knob").forEach((node) => {
      node.style.transform = "";
    });
    document.querySelectorAll(".stick-base").forEach((node) => {
      node.classList.remove("active");
    });
    document.querySelectorAll(".trigger-fill").forEach((node) => {
      node.style.height = "0%";
    });

    send({ t: "input", seq: ++seq, b: state.b, a: state.a });
  }

  /* -------------------------------------------------------------- controls */

  function bindButtons() {
    document.querySelectorAll("[data-button]").forEach((node) => {
      const key = node.dataset.button;
      if (!(key in state.b)) return;

      const press = (event) => {
        event.preventDefault();
        try {
          node.setPointerCapture(event.pointerId);
        } catch (_) {
          /* not all browsers support capture on every element */
        }
        state.b[key] = true;
        node.classList.add("pressed");
      };

      const release = (event) => {
        if (event) event.preventDefault();
        state.b[key] = false;
        node.classList.remove("pressed");
      };

      node.addEventListener("pointerdown", press);
      node.addEventListener("pointerup", release);
      node.addEventListener("pointercancel", release);
      node.addEventListener("lostpointercapture", () => release(null));
      node.addEventListener("contextmenu", (event) => event.preventDefault());
      node.addEventListener("dragstart", (event) => event.preventDefault());
    });
  }

  function bindStick(root, prefix) {
    const base = root.querySelector(".stick-base");
    const knob = root.querySelector(".stick-knob");
    let pointerId = null;

    const update = (event) => {
      const rect = base.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const travel = rect.width * 0.30;

      let dx = event.clientX - cx;
      let dy = event.clientY - cy;
      const distance = Math.hypot(dx, dy);
      if (distance > travel) {
        dx = (dx / distance) * travel;
        dy = (dy / distance) * travel;
      }

      knob.style.transform =
        `translate(-50%, -50%) translate(${dx.toFixed(1)}px, ${dy.toFixed(1)}px)`;

      let nx = dx / travel;
      let ny = -dy / travel; // screen down -> XInput negative Y
      if (Math.hypot(nx, ny) < STICK_DEADZONE) {
        nx = 0;
        ny = 0;
      }
      state.a[prefix + "x"] = Math.max(-1, Math.min(1, nx));
      state.a[prefix + "y"] = Math.max(-1, Math.min(1, ny));
    };

    const reset = () => {
      pointerId = null;
      knob.style.transform = "translate(-50%, -50%)";
      state.a[prefix + "x"] = 0;
      state.a[prefix + "y"] = 0;
      base.classList.remove("active");
    };

    base.addEventListener("pointerdown", (event) => {
      if (pointerId !== null) return;
      event.preventDefault();
      pointerId = event.pointerId;
      try {
        base.setPointerCapture(pointerId);
      } catch (_) {
        /* noop */
      }
      base.classList.add("active");
      update(event);
    });

    base.addEventListener("pointermove", (event) => {
      if (event.pointerId !== pointerId) return;
      event.preventDefault();
      update(event);
    });

    const end = (event) => {
      if (event && event.pointerId !== pointerId) return;
      if (event) event.preventDefault();
      reset();
    };

    base.addEventListener("pointerup", end);
    base.addEventListener("pointercancel", end);
    base.addEventListener("lostpointercapture", end);
    base.addEventListener("contextmenu", (event) => event.preventDefault());
    base.addEventListener("dragstart", (event) => event.preventDefault());
  }

  function bindTrigger(node, key) {
    const fill = node.querySelector(".trigger-fill");
    let pointerId = null;
    let startY = 0;

    const setValue = (value) => {
      const clamped = Math.max(0, Math.min(1, value));
      state.a[key] = clamped;
      fill.style.height = `${Math.round(clamped * 100)}%`;
      node.classList.toggle("pressed", clamped > 0.02);
    };

    node.addEventListener("pointerdown", (event) => {
      if (pointerId !== null) return;
      event.preventDefault();
      pointerId = event.pointerId;
      startY = event.clientY;
      try {
        node.setPointerCapture(pointerId);
      } catch (_) {
        /* noop */
      }
      setValue(1);
    });

    node.addEventListener("pointermove", (event) => {
      if (event.pointerId !== pointerId) return;
      event.preventDefault();
      // Press = full pull; drag down to reduce it gradually.
      setValue(1 - (event.clientY - startY) / 90);
    });

    const end = (event) => {
      if (event && event.pointerId !== pointerId) return;
      if (event) event.preventDefault();
      pointerId = null;
      setValue(0);
    };

    node.addEventListener("pointerup", end);
    node.addEventListener("pointercancel", end);
    node.addEventListener("lostpointercapture", end);
    node.addEventListener("contextmenu", (event) => event.preventDefault());
    node.addEventListener("dragstart", (event) => event.preventDefault());
  }

  /* ---------------------------------------------------------------- rumble */

  function vibrate(large, small) {
    if (typeof navigator.vibrate !== "function") return;
    const strength = Math.max(Number(large) || 0, Number(small) || 0);
    if (strength < 0.05) return;
    const now = Date.now();
    if (now - lastVibration < 90) return;
    lastVibration = now;
    try {
      navigator.vibrate(Math.round(20 + 100 * strength));
    } catch (_) {
      /* vibration is best-effort */
    }
  }

  /* ------------------------------------------------------------ wake lock */

  async function requestWakeLock() {
    if (!("wakeLock" in navigator) || document.hidden) return;
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => {
        wakeLock = null;
      });
    } catch (_) {
      wakeLock = null;
    }
  }

  function releaseWakeLock() {
    if (wakeLock) {
      try {
        wakeLock.release();
      } catch (_) {
        /* noop */
      }
      wakeLock = null;
    }
  }

  /* ------------------------------------------------------------------ init */

  bindButtons();
  bindStick(document.querySelector('[data-stick="left"]'), "l");
  bindStick(document.querySelector('[data-stick="right"]'), "r");
  document.querySelectorAll("[data-trigger]").forEach((node) => {
    bindTrigger(node, node.dataset.trigger);
  });

  connectBtn.addEventListener("click", connect);
  hostInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      connect();
    }
  });

  disconnectBtn.addEventListener("click", () => {
    socketGen += 1;
    if (socket) {
      try {
        socket.close(1000, "bye");
      } catch (_) {
        /* noop */
      }
      socket = null;
    }
    stopLoop();
    stopPing();
    releaseWakeLock();
    setStatus("offline", "Отключено");
    showConnect("");
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopLoop();
      return;
    }
    if (socket && socket.readyState === WebSocket.OPEN) {
      startLoop();
      requestWakeLock();
    }
  });

  // The Android wrapper dispatches these events when the app goes to the
  // background or comes back, so controls are released even if the WebView
  // does not forward visibilitychange.
  window.addEventListener("xboxpad-release", () => {
    stopLoop();
  });

  window.addEventListener("xboxpad-resume", () => {
    if (socket && socket.readyState === WebSocket.OPEN) {
      startLoop();
      requestWakeLock();
    }
  });

  window.addEventListener("pagehide", () => {
    sendNeutral();
  });

  // Auto-connect when the page was opened from the server's QR/token link,
  // after a first successful manual connection, or when this page is served
  // by our own server (probe /health so static hosts don't trigger it).
  async function maybeAutoConnect() {
    if (!hostInput.value) return;
    if (tokenInput.value.trim() || localStorage.getItem("xpad.autoconnect") === "1") {
      connect();
      return;
    }
    if (location.protocol !== "http:" && location.protocol !== "https:") return;
    try {
      const response = await fetch("/health", { cache: "no-store" });
      if (!response.ok) return;
      const info = await response.json();
      if (!info || !info.ok) return;
      if (info.token_required && !tokenInput.value.trim()) return;
      connect();
    } catch (_) {
      /* not served by the gamepad server */
    }
  }

  window.setTimeout(maybeAutoConnect, 150);
})();
