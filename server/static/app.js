// Android Agent Server Control Console Client
(function () {
  let ws = null;
  let currentLocale = "en-IN";
  let activeScreen = "home";
  let localesData = {};
  let lastActionId = null;

  const FSM_STATES = [
    "IDLE", "LISTENING", "TRANSCRIBING", "PLANNING",
    "EXECUTING", "CONFIRMING", "VERIFYING", "DONE", "ERROR"
  ];

  // Screen mock nodes
  const SCREENS = {
    home: {
      packageName: "com.android.launcher",
      screenName: "Home",
      secureScreen: false,
      nodes: [
        { id: 1, label: "WhatsApp", type: "button", clickable: true, editable: false, state: null },
        { id: 2, label: "Settings", type: "button", clickable: true, editable: false, state: null },
        { id: 3, label: "YouTube", type: "button", clickable: true, editable: false, state: null },
        { id: 4, label: "Google Chrome", type: "button", clickable: true, editable: false, state: null }
      ]
    },
    settings: {
      packageName: "com.android.settings",
      screenName: "Settings",
      secureScreen: false,
      nodes: [
        { id: 1, label: "Network & internet", type: "button", clickable: true, editable: false, state: null },
        { id: 2, label: "Wi-Fi", type: "toggle", clickable: true, editable: false, state: "on" },
        { id: 3, label: "Bluetooth", type: "toggle", clickable: true, editable: false, state: "off" },
        { id: 4, label: "Display & brightness", type: "button", clickable: true, editable: false, state: null }
      ]
    },
    whatsapp: {
      packageName: "com.whatsapp",
      screenName: "WhatsApp",
      secureScreen: false,
      nodes: [
        { id: 1, label: "Rahul Sharma", type: "button", clickable: true, editable: false, state: null },
        { id: 2, label: "Rahul Verma", type: "button", clickable: true, editable: false, state: null },
        { id: 3, label: "Gallery", type: "button", clickable: true, editable: false, state: null },
        { id: 4, label: "Mandir photo", type: "button", clickable: true, editable: false, state: null },
        { id: 5, label: "Message input", type: "input", clickable: true, editable: true, state: null },
        { id: 6, label: "Send", type: "button", clickable: true, editable: false, state: null }
      ]
    },
    upi: {
      packageName: "com.google.android.apps.nbu.paisa.user",
      screenName: "UPI Payment (FLAG_SECURE)",
      secureScreen: true,
      nodes: [] // 0 interactive nodes to simulate FLAG_SECURE
    }
  };

  function init() {
    setupLocaleSelector();
    setupScreenSwitcher();
    setupVoiceAndHero();
    setupAmberModal();
    setupClipboard();
    connectWebSocket();
    pollHealth();
    renderDeviceScreen(activeScreen);
  }

  function connectWebSocket() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host;
    const wsUrl = `${protocol}//${host}/ws/agent`;

    logPlanner(`Connecting to WebSocket: ${wsUrl}`);
    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
      logPlanner("WebSocket connected. Registering console client...");
      ws.send(JSON.stringify({
        type: "register_client",
        client_type: "console",
        locale: currentLocale
      }));
      sendCurrentUiSnapshot();
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        handleServerMessage(msg);
      } catch (err) {
        console.error("Failed to parse WS message:", err);
      }
    };

    ws.onclose = () => {
      logPlanner("WebSocket disconnected. Reconnecting in 2s...");
      setFsmState("IDLE");
      setTimeout(connectWebSocket, 2000);
    };

    ws.onerror = (err) => {
      console.error("WS error:", err);
    };
  }

  function handleServerMessage(msg) {
    logPlanner(`[Server -> Client] ${msg.type}:\n${JSON.stringify(msg, null, 2)}`);

    switch (msg.type) {
      case "state_update":
        setFsmState(msg.state);
        break;

      case "request_confirmation":
        showAmberModal(msg.prompt || `Confirm action: ${msg.label || msg.action}`);
        break;

      case "execute_action":
        executeAction(msg);
        break;

      case "clarify_prompt":
        alert(`Clarification requested: ${msg.message}`);
        break;

      case "speak_and_show":
        logPlanner(`Speech Output: "${msg.message}"`);
        break;

      case "done":
        logPlanner(`Task Done: "${msg.message}"`);
        setTimeout(sendCurrentUiSnapshot, 500);
        break;

      case "error":
        logPlanner(`Server Error [${msg.code}]: ${msg.message}`);
        break;
    }
  }

  function setFsmState(state) {
    FSM_STATES.forEach((s) => {
      const el = document.getElementById(`fsm-${s}`);
      if (el) {
        if (s === state) {
          el.classList.add("active");
        } else {
          el.classList.remove("active");
        }
      }
    });
  }

  function executeAction(msg) {
    logPlanner(`Executing action: ${msg.action} on ID ${msg.id}`);
    const screenData = SCREENS[activeScreen];

    if (msg.action === "tap" && msg.id != null) {
      highlightNode(msg.id);
      // Contextual navigation in mock screen
      if (activeScreen === "home") {
        const node = screenData.nodes.find(n => n.id === msg.id);
        if (node && node.label.toLowerCase().includes("whatsapp")) {
          switchScreen("whatsapp");
        } else if (node && node.label.toLowerCase().includes("settings")) {
          switchScreen("settings");
        }
      }
    } else if (msg.action === "launch_package" && msg.package_name) {
      if (msg.package_name.includes("whatsapp")) {
        switchScreen("whatsapp");
      } else if (msg.package_name.includes("settings")) {
        switchScreen("settings");
      }
    }

    // Acknowledge action with settled fresh UI snapshot
    setTimeout(() => {
      sendCurrentUiSnapshot();
    }, 500);
  }

  function highlightNode(id) {
    document.querySelectorAll(".device-node").forEach(el => {
      if (parseInt(el.dataset.id) === id) {
        el.classList.add("highlighted");
        setTimeout(() => el.classList.remove("highlighted"), 1000);
      }
    });
  }

  function sendCurrentUiSnapshot() {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const screenData = SCREENS[activeScreen];
    const payload = {
      type: "ui_snapshot",
      package_name: screenData.packageName,
      screen_name: screenData.screenName,
      secure_screen: screenData.secureScreen,
      nodes: screenData.nodes,
      installed_apps: [
        { package: "com.whatsapp", label: "WhatsApp" },
        { package: "com.android.settings", label: "Settings" },
        { package: "com.google.android.youtube", label: "YouTube" }
      ]
    };

    document.getElementById("ui-node-count").innerText = `${screenData.nodes.length} nodes`;
    document.getElementById("ui-tree-log").innerText = JSON.stringify(payload, null, 2);

    ws.send(JSON.stringify(payload));
  }

  function renderDeviceScreen(screenKey) {
    const container = document.getElementById("device-screen");
    const data = SCREENS[screenKey];
    container.innerHTML = "";

    const titleEl = document.createElement("div");
    titleEl.style.fontSize = "0.8rem";
    titleEl.style.color = "var(--text-secondary)";
    titleEl.style.marginBottom = "6px";
    titleEl.innerText = `${data.screenName} (${data.packageName})`;
    container.appendChild(titleEl);

    if (data.secureScreen) {
      const secureNotice = document.createElement("div");
      secureNotice.style.padding = "20px";
      secureNotice.style.textAlign = "center";
      secureNotice.style.color = "var(--accent-red)";
      secureNotice.style.fontWeight = "bold";
      secureNotice.innerHTML = "FLAG_SECURE Banking / UPI Screen<br><span style='font-size:0.75rem; color:#9ca3af;'>0 interactive nodes exposed</span>";
      container.appendChild(secureNotice);
      return;
    }

    data.nodes.forEach(node => {
      const nodeEl = document.createElement("div");
      nodeEl.className = "device-node";
      nodeEl.dataset.id = node.id;
      nodeEl.innerHTML = `
        <span><strong>#${node.id}</strong> ${node.label}</span>
        <span class="node-badge">${node.type}${node.state ? `: ${node.state}` : ''}</span>
      `;
      container.appendChild(nodeEl);
    });
  }

  function switchScreen(screenKey) {
    activeScreen = screenKey;
    document.querySelectorAll(".screen-btn").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.screen === screenKey);
    });
    renderDeviceScreen(screenKey);
    sendCurrentUiSnapshot();
  }

  function setupScreenSwitcher() {
    document.querySelectorAll(".screen-btn").forEach(btn => {
      btn.addEventListener("click", () => switchScreen(btn.dataset.screen));
    });
  }

  function setupLocaleSelector() {
    const sel = document.getElementById("locale-selector");
    fetch("/api/locales")
      .then(res => res.json())
      .then(data => {
        localesData = data.locales || {};
        sel.innerHTML = "";
        Object.keys(localesData).forEach(code => {
          const loc = localesData[code];
          const opt = document.createElement("option");
          opt.value = code;
          opt.innerText = `${loc.native_name || loc.english_name} (${loc.code})${loc.rtl ? ' [RTL]' : ''}`;
          sel.appendChild(opt);
        });
        sel.value = currentLocale;
      })
      .catch(err => console.error("Failed to load /api/locales:", err));

    sel.addEventListener("change", (e) => {
      currentLocale = e.target.value;
      const loc = localesData[currentLocale];
      const isRtl = loc && loc.rtl;
      document.documentElement.setAttribute("dir", isRtl ? "rtl" : "ltr");

      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "set_locale", locale: currentLocale }));
      }
    });
  }

  function setupVoiceAndHero() {
    const micBtn = document.getElementById("mic-btn");
    const textInput = document.getElementById("voice-text-input");
    const sendBtn = document.getElementById("voice-send-btn");

    function sendVoice(text, duration = 1200, conf = 0.95) {
      if (!text.trim()) return;
      if (ws && ws.readyState === WebSocket.OPEN) {
        logPlanner(`Voice Command: "${text}" (${currentLocale})`);
        ws.send(JSON.stringify({
          type: "voice_command",
          text: text.trim(),
          confidence: conf,
          duration_ms: duration,
          locale: currentLocale
        }));
      }
    }

    sendBtn.addEventListener("click", () => {
      sendVoice(textInput.value);
      textInput.value = "";
    });

    textInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        sendVoice(textInput.value);
        textInput.value = "";
      }
    });

    // Browser SpeechRecognition
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRecognition) {
      const recognition = new SpeechRecognition();
      recognition.continuous = false;
      recognition.interimResults = false;

      recognition.onstart = () => micBtn.classList.add("listening");
      recognition.onend = () => micBtn.classList.remove("listening");
      recognition.onerror = () => micBtn.classList.remove("listening");

      recognition.onresult = (evt) => {
        const transcript = evt.results[0][0].transcript;
        const confidence = evt.results[0][0].confidence || 0.9;
        sendVoice(transcript, 1500, confidence);
      };

      micBtn.addEventListener("click", () => {
        try {
          recognition.lang = currentLocale;
          recognition.start();
        } catch (e) {
          recognition.stop();
        }
      });
    } else {
      micBtn.addEventListener("click", () => {
        const sample = prompt("Web Speech API not supported in this browser. Enter simulated speech:", "WhatsApp pe Rahul ko mandir wala photo bhej do");
        if (sample) sendVoice(sample);
      });
    }

    // Hero test utterances
    document.querySelectorAll(".hero-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const utt = btn.dataset.utt;
        if (utt === "Noisy input") {
          sendVoice(utt, 200, 0.30); // Triggers noise rejection
        } else {
          sendVoice(utt, 1200, 0.95);
        }
      });
    });
  }

  function setupAmberModal() {
    const overlay = document.getElementById("amber-modal-overlay");
    const confirmBtn = document.getElementById("amber-confirm-btn");
    const cancelBtn = document.getElementById("amber-cancel-btn");

    confirmBtn.addEventListener("click", () => {
      overlay.classList.remove("active");
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "confirm_response", approved: true }));
      }
    });

    cancelBtn.addEventListener("click", () => {
      overlay.classList.remove("active");
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "confirm_response", approved: false }));
      }
    });
  }

  function showAmberModal(promptText) {
    document.getElementById("amber-modal-body").innerText = promptText;
    document.getElementById("amber-modal-overlay").classList.add("active");
  }

  function setupClipboard() {
    document.getElementById("adb-cmd-badge").addEventListener("click", () => {
      navigator.clipboard.writeText("adb reverse tcp:8000 tcp:8000");
      alert("Copied: adb reverse tcp:8000 tcp:8000");
    });
  }

  function pollHealth() {
    fetch("/health")
      .then(res => res.json())
      .then(data => {
        const devBadge = document.getElementById("device-status-badge");
        if (data.connected_android) {
          devBadge.className = "badge badge-connected";
          devBadge.innerText = "Android: Connected";
        } else {
          devBadge.className = "badge badge-disconnected";
          devBadge.innerText = "Android: Disconnected";
        }

        const gwBadge = document.getElementById("gateway-mode-badge");
        gwBadge.innerText = `Gateway: ${data.llm_provider || 'builtin'}`;
      })
      .catch(() => {})
      .finally(() => setTimeout(pollHealth, 4000));
  }

  function logPlanner(text) {
    const logBox = document.getElementById("planner-executor-log");
    logBox.innerText += `\n[${new Date().toLocaleTimeString()}] ${text}\n`;
    logBox.scrollTop = logBox.scrollHeight;
  }

  window.addEventListener("DOMContentLoaded", init);
})();
