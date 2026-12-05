(() => {
  "use strict";

  const state = {
    user: null,
    page: "overview",
    detailContainer: null,
    activeDashboard: "docker-container-overview",
    charts: [],
    refreshTimer: null,
    demoLogs: [],
    historyFilters: { search: "", action: "", result: "" },
    containerFilter: "",
  };

  const DASHBOARDS = [
    {
      uid: "docker-container-overview",
      title: "Docker Container Overview",
      src: "/grafana/d/docker-container-overview/docker-container-overview?orgId=1&theme=dark&kiosk",
    },
    {
      uid: "auto-remediation",
      title: "Auto-Remediation",
      src: "/grafana/d/auto-remediation/auto-remediation?orgId=1&theme=dark&kiosk",
    },
  ];

  const CHAOS_SCENARIOS = [
    {
      id: "kill",
      title: "Kill Container",
      target: "demo-nginx",
      desc: "Stops demo-nginx to trigger ContainerDown and automatic Docker restart.",
      variant: "btn-danger",
    },
    {
      id: "cpu",
      title: "CPU Stress",
      target: "demo-cpu-burner",
      desc: "Runs bounded Python CPU workload (1.0 CPU, 64 MiB limit).",
      variant: "btn-secondary",
    },
    {
      id: "memory",
      title: "Memory Leak",
      target: "demo-mem-leaker",
      desc: "Allocates 4 MiB chunks up to 112 MiB inside a 128 MiB limit.",
      variant: "btn-secondary",
    },
    {
      id: "crashloop",
      title: "CrashLoop Drill",
      target: "demo-crashloop",
      desc: "Starts always-crashing container until CrashLoopGuard quarantines it.",
      variant: "btn-danger",
    },
    {
      id: "logs",
      title: "Log Spammer",
      target: "demo-log-spammer",
      desc: "Generates high-volume logs bounded by json-file max-size=2m.",
      variant: "btn-secondary",
    },
  ];

  function el(tag, props = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === null || v === undefined) continue;
      if (k === "className") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k.startsWith("on") && typeof v === "function") {
        node.addEventListener(k.slice(2).toLowerCase(), v);
      } else {
        node.setAttribute(k, String(v));
      }
    }
    const items = Array.isArray(children) ? children : [children];
    for (const child of items) {
      if (child === null || child === undefined) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function destroyCharts() {
    for (const chart of state.charts) {
      try {
        chart.destroy();
      } catch (_) {}
    }
    state.charts = [];
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
    const s = Math.max(0, Math.floor(seconds));
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    if (d > 0) return `${d}d ${h}h`;
    if (h > 0) return `${h}h ${m}m`;
    if (m > 0) return `${m}m ${rem}s`;
    return `${rem}s`;
  }

  function formatTime(iso) {
    if (!iso) return "—";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return String(iso);
    return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function pill(text, tone = "neutral") {
    return el("span", { className: `pill pill-${tone}`, text });
  }

  function statePill(val) {
    const v = String(val || "unknown").toLowerCase();
    if (v === "running" || v === "success" || v === "healthy" || v === "resolved" || v === "up") {
      return pill(val, "green");
    }
    if (v === "warning" || v === "backoff_active" || v === "dry_run" || v === "restarting") {
      return pill(val, "yellow");
    }
    if (
      v === "critical" ||
      v === "firing" ||
      v === "quarantined" ||
      v === "failed" ||
      v === "exited" ||
      v === "unhealthy"
    ) {
      return pill(val, "red");
    }
    return pill(val, "neutral");
  }

  async function apiFetch(path, options = {}) {
    const resp = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (resp.status === 401 && path !== "/api/login") {
      showLogin();
      throw new Error("Session expired. Please sign in again.");
    }
    const text = await resp.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (_) {
      data = text;
    }
    if (!resp.ok) {
      const msg = (data && data.detail) || `HTTP ${resp.status}`;
      throw new Error(msg);
    }
    return data;
  }

  function setGlobalError(message) {
    const banner = document.getElementById("global-error");
    if (!message) {
      banner.classList.add("hidden");
      banner.textContent = "";
    } else {
      banner.textContent = message;
      banner.classList.remove("hidden");
    }
  }

  function appendDemoLog(line) {
    const stamp = new Date().toLocaleTimeString();
    state.demoLogs.unshift(`[${stamp}] ${line}`);
    if (state.demoLogs.length > 50) state.demoLogs.length = 50;
  }

  function parseHash() {
    const raw = (window.location.hash || "#overview").replace(/^#/, "");
    if (raw.startsWith("container/")) {
      return { page: "container-detail", detail: decodeURIComponent(raw.slice("container/".length)) };
    }
    const valid = [
      "overview",
      "containers",
      "alerts",
      "history",
      "quarantine",
      "dashboards",
      "demo-lab",
      "settings",
    ];
    return { page: valid.includes(raw) ? raw : "overview", detail: null };
  }

  function navigate(hash) {
    window.location.hash = hash;
  }

  function updateNavHighlight() {
    const links = document.querySelectorAll(".nav-link");
    links.forEach((link) => {
      const target = link.getAttribute("data-page");
      const active =
        target === state.page || (state.page === "container-detail" && target === "containers");
      link.classList.toggle("active", active);
    });
  }

  function renderLineChart(canvas, seriesList, yLabel) {
    if (typeof window.Chart !== "function") return;
    const palette = ["#38bdf8", "#22c55e", "#f59e0b", "#a855f7", "#f43f5e", "#14b8a6"];
    const first = seriesList.find((s) => s.points && s.points.length > 0);
    const labels = first
      ? first.points.map((p) =>
          new Date(p.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
        )
      : [];

    const datasets = seriesList.map((s, idx) => ({
      label: s.name,
      data: (s.points || []).map((p) => p.v),
      borderColor: palette[idx % palette.length],
      backgroundColor: "transparent",
      borderWidth: 2,
      pointRadius: 0,
      tension: 0.25,
    }));

    const chart = new window.Chart(canvas.getContext("2d"), {
      type: "line",
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {
          legend: { labels: { color: "#cbd5e1", boxWidth: 12 } },
        },
        scales: {
          x: { ticks: { color: "#94a3b8", maxTicksLimit: 7 }, grid: { color: "#1e293b" } },
          y: {
            beginAtZero: true,
            title: { display: true, text: yLabel, color: "#94a3b8" },
            ticks: { color: "#94a3b8" },
            grid: { color: "#1e293b" },
          },
        },
      },
    });
    state.charts.push(chart);
  }

  async function refreshBadges() {
    try {
      const [alerts, quarantine] = await Promise.all([
        apiFetch("/api/alerts"),
        apiFetch("/api/quarantine"),
      ]);
      const firing = alerts.filter((a) => a.status === "firing").length;
      const alertBadge = document.getElementById("nav-alert-badge");
      alertBadge.textContent = String(firing);
      alertBadge.className = `pill ${firing > 0 ? "pill-red" : "pill-green"}`;

      const qCount = quarantine.quarantined_count || 0;
      const qBadge = document.getElementById("nav-quarantine-badge");
      qBadge.textContent = String(qCount);
      qBadge.className = `pill ${qCount > 0 ? "pill-red" : "pill-neutral"}`;
    } catch (_) {}
  }

  async function renderOverview(root) {
    document.getElementById("page-title").textContent = "Overview";
    const data = await apiFetch("/api/overview");
    document.getElementById("dry-run-badge").classList.toggle("hidden", !data.dry_run);

    const cards = data.cards;
    const kpiGrid = el("div", { className: "kpi-grid" }, [
      el(
        "div",
        { className: "kpi-card", onClick: () => navigate("#containers") },
        [
          el("div", { className: "kpi-label", text: "Running Containers" }),
          el("div", { className: "kpi-value", text: `${cards.running_containers} / ${cards.total_containers}` }),
          el("div", { className: "kpi-sub", text: "Click to inspect fleet" }),
        ]
      ),
      el(
        "div",
        { className: "kpi-card", onClick: () => navigate("#alerts") },
        [
          el("div", { className: "kpi-label", text: "Alerts Firing" }),
          el("div", {
            className: "kpi-value",
            style: cards.alerts_firing > 0 ? "color:#f87171" : "color:#4ade80",
            text: String(cards.alerts_firing),
          }),
          el("div", { className: "kpi-sub", text: "Active in Alertmanager" }),
        ]
      ),
      el(
        "div",
        { className: "kpi-card", onClick: () => navigate("#history") },
        [
          el("div", { className: "kpi-label", text: "Remediations (24h)" }),
          el("div", { className: "kpi-value", text: String(cards.remediations_24h) }),
          el("div", { className: "kpi-sub", text: "View full audit trail" }),
        ]
      ),
      el(
        "div",
        { className: "kpi-card", onClick: () => navigate("#quarantine") },
        [
          el("div", { className: "kpi-label", text: "Quarantined Containers" }),
          el("div", {
            className: "kpi-value",
            style: cards.quarantined_containers > 0 ? "color:#f87171" : "",
            text: String(cards.quarantined_containers),
          }),
          el("div", { className: "kpi-sub", text: "CrashLoopBackOff guard" }),
        ]
      ),
    ]);

    const cpuCanvas = el("canvas");
    const memCanvas = el("canvas");
    const chartsGrid = el("div", { className: "charts-grid" }, [
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "CPU Usage % (30m)" })]),
        el("div", { className: "chart-box" }, [cpuCanvas]),
      ]),
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "Memory Working Set MiB (30m)" })]),
        el("div", { className: "chart-box" }, [memCanvas]),
      ]),
    ]);

    const actions = data.recent_actions || [];
    const tbody = el("tbody");
    if (actions.length === 0) {
      tbody.appendChild(
        el("tr", {}, [el("td", { colspan: "6", className: "muted", text: "No remediation events recorded yet." })])
      );
    } else {
      for (const act of actions) {
        const row = el(
          "tr",
          {
            className: act.container ? "clickable" : "",
            onClick: () => {
              if (act.container) navigate(`#container/${encodeURIComponent(act.container)}`);
            },
          },
          [
            el("td", { text: formatTime(act.timestamp) }),
            el("td", { text: act.container || "—" }),
            el("td", { text: act.alertname }),
            el("td", { text: act.action }),
            el("td", {}, [statePill(act.result)]),
            el("td", { className: "wrap", text: act.detail || "—" }),
          ]
        );
        tbody.appendChild(row);
      }
    }

    const recentCard = el("div", { className: "card" }, [
      el("div", { className: "card-header" }, [
        el("h3", { className: "card-title", text: "Recent Remediation Actions" }),
        el("button", { className: "btn btn-secondary btn-sm", text: "View History", onClick: () => navigate("#history") }),
      ]),
      el("div", { className: "table-wrap" }, [
        el("table", {}, [
          el("thead", {}, [
            el("tr", {}, [
              el("th", { text: "Time" }),
              el("th", { text: "Container" }),
              el("th", { text: "Alert" }),
              el("th", { text: "Action" }),
              el("th", { text: "Result" }),
              el("th", { text: "Detail" }),
            ]),
          ]),
          tbody,
        ]),
      ]),
    ]);

    clearNode(root);
    root.appendChild(kpiGrid);
    root.appendChild(chartsGrid);
    root.appendChild(recentCard);

    renderLineChart(cpuCanvas, data.cpu_trend || [], "CPU %");
    renderLineChart(memCanvas, data.memory_trend || [], "MiB");
  }

  async function renderContainers(root) {
    document.getElementById("page-title").textContent = "Containers";
    const items = await apiFetch("/api/containers");
    const tbody = el("tbody");
    const renderRows = () => {
      clearNode(tbody);
      const q = state.containerFilter.trim().toLowerCase();
      const filtered = q
        ? items.filter((c) => c.name.toLowerCase().includes(q) || c.image.toLowerCase().includes(q))
        : items;
      for (const c of filtered) {
        const tags = [];
        if (c.autoheal) tags.push(pill("autoheal=true", "green"));
        else tags.push(pill("autoheal=off", "neutral"));
        if (c.demo) tags.push(pill("demo", "blue"));
        if (c.protected) tags.push(pill("protected", "yellow"));
        if (c.quarantined) tags.push(pill("quarantined", "red"));

        const memText =
          c.memory_percent !== null && c.memory_percent !== undefined
            ? `${c.memory_percent}% (${c.memory_mb} MiB)`
            : `${c.memory_mb} MiB`;

        const row = el(
          "tr",
          {
            className: "clickable",
            onClick: () => navigate(`#container/${encodeURIComponent(c.name)}`),
          },
          [
            el("td", {}, [el("strong", { text: c.name })]),
            el("td", {}, [statePill(c.state)]),
            el("td", { text: `${c.cpu_percent}%` }),
            el("td", { text: memText }),
            el("td", { text: formatDuration(c.uptime_seconds) }),
            el("td", {}, tags),
          ]
        );
        tbody.appendChild(row);
      }
      titleNode.textContent = `Docker Containers (${filtered.length})`;
    };

    const titleNode = el("h3", { className: "card-title", text: `Docker Containers (${items.length})` });
    const filterInput = el("input", {
      className: "input",
      type: "search",
      placeholder: "Filter containers...",
      value: state.containerFilter,
      onInput: (e) => {
        state.containerFilter = e.target.value;
        renderRows();
      },
    });
    renderRows();

    const card = el("div", { className: "card" }, [
      el("div", { className: "card-header" }, [
        titleNode,
        el("div", { className: "filter-bar" }, [filterInput]),
      ]),
      el("div", { className: "table-wrap" }, [
        el("table", {}, [
          el("thead", {}, [
            el("tr", {}, [
              el("th", { text: "Name" }),
              el("th", { text: "State" }),
              el("th", { text: "CPU %" }),
              el("th", { text: "Memory" }),
              el("th", { text: "Uptime" }),
              el("th", { text: "Labels & Flags" }),
            ]),
          ]),
          tbody,
        ]),
      ]),
    ]);

    clearNode(root);
    root.appendChild(card);
  }

  async function renderContainerDetail(root, name) {
    document.getElementById("page-title").textContent = `Container: ${name}`;
    const data = await apiFetch(`/api/containers/${encodeURIComponent(name)}`);

    const headerActions = [
      el("button", { className: "btn btn-secondary btn-sm", text: "← Back to Containers", onClick: () => navigate("#containers") }),
    ];
    if (data.guard && data.guard.quarantined) {
      headerActions.push(
        el("button", {
          className: "btn btn-primary btn-sm",
          text: "Release Quarantine",
          onClick: async () => {
            await apiFetch(`/api/quarantine/${encodeURIComponent(name)}/release`, { method: "POST" });
            renderCurrentPage(true);
          },
        })
      );
    }

    const topBar = el("div", { className: "filter-bar" }, headerActions);

    const kpis = el("div", { className: "kpi-grid" }, [
      el("div", { className: "kpi-card" }, [
        el("div", { className: "kpi-label", text: "State" }),
        el("div", { className: "kpi-value" }, [statePill(data.state)]),
        el("div", { className: "kpi-sub", text: `ID: ${data.id}` }),
      ]),
      el("div", { className: "kpi-card" }, [
        el("div", { className: "kpi-label", text: "Uptime" }),
        el("div", { className: "kpi-value", text: formatDuration(data.uptime_seconds) }),
        el("div", { className: "kpi-sub", text: `Docker restarts: ${data.restart_count}` }),
      ]),
      el("div", { className: "kpi-card" }, [
        el("div", { className: "kpi-label", text: "Auto-Heal Policy" }),
        el("div", { className: "kpi-value" }, [
          data.protected ? pill("protected", "yellow") : data.autoheal ? pill("enabled", "green") : pill("disabled", "neutral"),
        ]),
        el("div", { className: "kpi-sub", text: data.demo ? "demo=true target" : "Standard workload" }),
      ]),
      el("div", { className: "kpi-card" }, [
        el("div", { className: "kpi-label", text: "CrashLoop Guard" }),
        el("div", { className: "kpi-value", text: `${(data.guard && data.guard.restarts_in_window) || 0} / ${(data.guard && data.guard.max_restarts) || 3}` }),
        el("div", { className: "kpi-sub", text: data.guard && data.guard.quarantined ? "QUARANTINED" : "Healthy guard state" }),
      ]),
    ]);

    const cpuCanvas = el("canvas");
    const memCanvas = el("canvas");
    const charts = el("div", { className: "charts-grid" }, [
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "CPU Usage % (30m)" })]),
        el("div", { className: "chart-box" }, [cpuCanvas]),
      ]),
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "Memory Working Set MiB (30m)" })]),
        el("div", { className: "chart-box" }, [memCanvas]),
      ]),
    ]);

    const alertsBody = el("tbody");
    if (!data.alerts || data.alerts.length === 0) {
      alertsBody.appendChild(el("tr", {}, [el("td", { colspan: "5", className: "muted", text: "No recent alerts for this container." })]));
    } else {
      for (const a of data.alerts) {
        alertsBody.appendChild(
          el("tr", {}, [
            el("td", { text: a.alertname }),
            el("td", {}, [statePill(a.status)]),
            el("td", {}, [statePill(a.severity)]),
            el("td", { text: a.remediation }),
            el("td", { className: "wrap", text: a.summary || a.description || "—" }),
          ])
        );
      }
    }

    const actionsBody = el("tbody");
    if (!data.actions || data.actions.length === 0) {
      actionsBody.appendChild(el("tr", {}, [el("td", { colspan: "5", className: "muted", text: "No remediation actions recorded for this container." })]));
    } else {
      for (const act of data.actions) {
        actionsBody.appendChild(
          el("tr", {}, [
            el("td", { text: formatTime(act.timestamp) }),
            el("td", { text: act.alertname }),
            el("td", { text: act.action }),
            el("td", {}, [statePill(act.result)]),
            el("td", { className: "wrap", text: act.detail }),
          ])
        );
      }
    }

    clearNode(root);
    root.appendChild(topBar);
    root.appendChild(kpis);
    root.appendChild(charts);
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "Container Alerts" })]),
        el("div", { className: "table-wrap" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Alert" }),
                el("th", { text: "Status" }),
                el("th", { text: "Severity" }),
                el("th", { text: "Remediation" }),
                el("th", { text: "Summary" }),
              ]),
            ]),
            alertsBody,
          ]),
        ]),
      ])
    );
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "Container Remediation History" })]),
        el("div", { className: "table-wrap" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Time" }),
                el("th", { text: "Alert" }),
                el("th", { text: "Action" }),
                el("th", { text: "Result" }),
                el("th", { text: "Detail" }),
              ]),
            ]),
            actionsBody,
          ]),
        ]),
      ])
    );

    renderLineChart(cpuCanvas, data.cpu_series || [], "CPU %");
    renderLineChart(memCanvas, data.memory_series || [], "MiB");
  }

  async function renderAlerts(root) {
    document.getElementById("page-title").textContent = "Alerts";
    const alerts = await apiFetch("/api/alerts");

    const tbody = el("tbody");
    if (alerts.length === 0) {
      tbody.appendChild(
        el("tr", {}, [el("td", { colspan: "7", className: "muted", text: "No active or recent alerts." })])
      );
    } else {
      for (const a of alerts) {
        const hasTarget = a.container && a.container !== "unknown";
        tbody.appendChild(
          el(
            "tr",
            {
              className: hasTarget ? "clickable" : "",
              onClick: () => {
                if (hasTarget) navigate(`#container/${encodeURIComponent(a.container)}`);
              },
            },
            [
              el("td", {}, [statePill(a.status)]),
              el("td", { text: a.alertname }),
              el("td", {}, [statePill(a.severity)]),
              el("td", {}, [pill(a.remediation || "none", "blue")]),
              el("td", { text: a.container || "—" }),
              el("td", { text: formatTime(a.startsAt || a.updated_at) }),
              el("td", { className: "wrap", text: a.summary || a.description || "—" }),
            ]
          )
        );
      }
    }

    clearNode(root);
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: `Firing & Resolved Alerts (${alerts.length})` }),
          el("a", { href: "/alertmanager/", target: "_blank", rel: "noopener", text: "Open Alertmanager UI ↗" }),
        ]),
        el("div", { className: "table-wrap" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Status" }),
                el("th", { text: "Alert" }),
                el("th", { text: "Severity" }),
                el("th", { text: "Remediation" }),
                el("th", { text: "Container" }),
                el("th", { text: "Time" }),
                el("th", { text: "Summary" }),
              ]),
            ]),
            tbody,
          ]),
        ]),
      ])
    );
  }

  async function renderHistory(root) {
    document.getElementById("page-title").textContent = "Remediation History";
    const items = await apiFetch("/api/history?limit=200");

    const tbody = el("tbody");
    const titleNode = el("h3", { className: "card-title", text: `Audit Log (${items.length})` });

    const renderRows = () => {
      clearNode(tbody);
      const q = state.historyFilters.search.trim().toLowerCase();
      const actionF = state.historyFilters.action;
      const resultF = state.historyFilters.result;

      const filtered = items.filter((item) => {
        if (actionF && item.action !== actionF) return false;
        if (resultF && item.result !== resultF) return false;
        if (q) {
          const hay = `${item.container || ""} ${item.alertname} ${item.detail} ${item.correlation_id}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (filtered.length === 0) {
        tbody.appendChild(
          el("tr", {}, [el("td", { colspan: "7", className: "muted", text: "No matching remediation events." })])
        );
      } else {
        for (const item of filtered) {
          tbody.appendChild(
            el(
              "tr",
              {
                className: item.container ? "clickable" : "",
                onClick: () => {
                  if (item.container) navigate(`#container/${encodeURIComponent(item.container)}`);
                },
              },
              [
                el("td", { text: formatTime(item.timestamp) }),
                el("td", { text: item.container || "—" }),
                el("td", { text: item.alertname }),
                el("td", { text: item.action }),
                el("td", {}, [statePill(item.result)]),
                el("td", { className: "wrap", text: item.detail }),
                el("td", {}, [el("code", { text: String(item.correlation_id).slice(0, 8) })]),
              ]
            )
          );
        }
      }
      titleNode.textContent = `Audit Log (${filtered.length})`;
    };

    const searchInput = el("input", {
      className: "input",
      type: "search",
      placeholder: "Search container, alert, detail...",
      value: state.historyFilters.search,
      onInput: (e) => {
        state.historyFilters.search = e.target.value;
        renderRows();
      },
    });

    const actionSelect = el(
      "select",
      {
        className: "input",
        onChange: (e) => {
          state.historyFilters.action = e.target.value;
          renderRows();
        },
      },
      [
        el("option", { value: "", text: "All Actions" }),
        ...["restart", "prune_logs", "none"].map((a) =>
          el("option", { value: a, text: a, selected: state.historyFilters.action === a ? "selected" : null })
        ),
      ]
    );

    const resultSelect = el(
      "select",
      {
        className: "input",
        onChange: (e) => {
          state.historyFilters.result = e.target.value;
          renderRows();
        },
      },
      [
        el("option", { value: "", text: "All Results" }),
        ...[
          "success",
          "resolved",
          "backoff_active",
          "quarantined",
          "blocked_protected",
          "skipped_not_opted_in",
          "container_not_found",
          "dry_run",
          "failed",
        ].map((r) =>
          el("option", { value: r, text: r, selected: state.historyFilters.result === r ? "selected" : null })
        ),
      ]
    );
    renderRows();

    clearNode(root);
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [
          titleNode,
          el("div", { className: "filter-bar" }, [searchInput, actionSelect, resultSelect]),
        ]),
        el("div", { className: "table-wrap" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Time" }),
                el("th", { text: "Container" }),
                el("th", { text: "Alert" }),
                el("th", { text: "Action" }),
                el("th", { text: "Result" }),
                el("th", { text: "Detail" }),
                el("th", { text: "Corr ID" }),
              ]),
            ]),
            tbody,
          ]),
        ]),
      ])
    );
  }

  async function renderQuarantine(root) {
    document.getElementById("page-title").textContent = "Quarantine";
    const data = await apiFetch("/api/quarantine");
    const items = data.items || [];

    const tbody = el("tbody");
    if (items.length === 0) {
      tbody.appendChild(
        el("tr", {}, [el("td", { colspan: "5", className: "muted", text: "No containers currently tracked or quarantined by CrashLoopGuard." })])
      );
    } else {
      for (const item of items) {
        const releaseBtn = el("button", {
          className: "btn btn-primary btn-sm",
          text: "Release",
          onClick: async (e) => {
            e.stopPropagation();
            await apiFetch(`/api/quarantine/${encodeURIComponent(item.container)}/release`, {
              method: "POST",
            });
            renderCurrentPage(true);
          },
        });
        tbody.appendChild(
          el(
            "tr",
            {
              className: "clickable",
              onClick: () => navigate(`#container/${encodeURIComponent(item.container)}`),
            },
            [
              el("td", {}, [el("strong", { text: item.container })]),
              el("td", {}, [item.quarantined ? pill("quarantined", "red") : pill("tracking", "yellow")]),
              el("td", { text: `${item.restarts_in_window} / ${item.max_restarts}` }),
              el("td", { text: formatDuration(item.backoff_remaining_seconds) }),
              el("td", {}, [releaseBtn]),
            ]
          )
        );
      }
    }

    clearNode(root);
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", {
            className: "card-title",
            text: `Quarantined Containers (${data.quarantined_count || 0})`,
          }),
        ]),
        el("div", { className: "table-wrap" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Container" }),
                el("th", { text: "Status" }),
                el("th", { text: "Restarts in Window" }),
                el("th", { text: "Backoff Remaining" }),
                el("th", { text: "Action" }),
              ]),
            ]),
            tbody,
          ]),
        ]),
      ])
    );
  }

  function renderDashboards(root) {
    document.getElementById("page-title").textContent = "Dashboards";
    const current = DASHBOARDS.find((d) => d.uid === state.activeDashboard) || DASHBOARDS[0];

    const tabs = el("div", { className: "tab-bar" }, [
      ...DASHBOARDS.map((d) =>
        el("button", {
          className: `tab-btn ${d.uid === current.uid ? "active" : ""}`,
          text: d.title,
          onClick: () => {
            state.activeDashboard = d.uid;
            renderDashboards(root);
          },
        })
      ),
      el("a", {
        href: "/grafana/",
        target: "_blank",
        rel: "noopener",
        className: "btn btn-secondary btn-sm",
        text: "Open Full Grafana ↗",
      }),
    ]);

    const iframe = el("iframe", {
      className: "grafana-frame",
      src: current.src,
      title: current.title,
    });

    clearNode(root);
    root.appendChild(tabs);
    root.appendChild(iframe);
  }

  async function renderDemoLab(root) {
    document.getElementById("page-title").textContent = "Demo Lab";
    const [statusData, hist] = await Promise.all([
      apiFetch("/api/chaos/status"),
      apiFetch("/api/history?limit=8"),
    ]);

    const statusByName = {};
    for (const t of statusData.targets || []) {
      statusByName[t.container] = t;
    }

    const runScenario = async (scenarioId, btn) => {
      btn.disabled = true;
      appendDemoLog(`Triggering scenario '${scenarioId}'...`);
      renderCurrentPage(true);
      try {
        const res = await apiFetch(`/api/chaos/${encodeURIComponent(scenarioId)}`, { method: "POST" });
        appendDemoLog(`[${res.status}] ${res.message}`);
      } catch (err) {
        appendDemoLog(`[ERROR] ${err.message}`);
        setGlobalError(err.message);
      } finally {
        btn.disabled = false;
        renderCurrentPage(true);
      }
    };

    const cards = CHAOS_SCENARIOS.map((sc) => {
      const targetInfo = statusByName[sc.target] || { state: "not_created" };
      const btn = el("button", {
        className: `btn ${sc.variant} btn-sm`,
        text: `Run ${sc.title}`,
        onClick: (e) => runScenario(sc.id, e.currentTarget),
      });
      return el("div", { className: "chaos-card" }, [
        el("div", {}, [
          el("div", { className: "card-header" }, [
            el("strong", { text: sc.title }),
            statePill(targetInfo.quarantined ? "quarantined" : targetInfo.state),
          ]),
          el("p", { className: "muted", style: "margin:4px 0 0;font-size:12px", text: sc.desc }),
        ]),
        el("div", { className: "filter-bar", style: "justify-content:space-between" }, [
          el("code", { text: sc.target }),
          btn,
        ]),
      ]);
    });

    const cleanBtn = el("button", {
      className: "btn btn-ghost btn-sm",
      text: "Clean Demo Containers",
      onClick: (e) => runScenario("clean", e.currentTarget),
    });

    const combinedLogs = [
      ...state.demoLogs,
      "--- Recent Engine Remediation Events ---",
      ...(hist.length
        ? hist.map((h) => `${formatTime(h.timestamp)} [${h.result}] ${h.container || "-"} ${h.alertname}: ${h.detail}`)
        : ["No remediation events yet."]),
    ].join("\n");

    clearNode(root);
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Chaos Scenarios (demo=true only, strictly bounded)" }),
          cleanBtn,
        ]),
        el("div", { className: "chaos-grid" }, cards),
      ])
    );
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Live Execution & Remediation Feed" }),
        ]),
        el("pre", { className: "log-console", text: combinedLogs }),
      ])
    );
  }

  async function renderSettings(root) {
    document.getElementById("page-title").textContent = "Settings & About";
    const data = await apiFetch("/api/health/all");

    const serviceTiles = (data.services || []).map((svc) =>
      el("div", { className: "service-tile" }, [
        el("div", {}, [
          el("strong", { text: svc.service }),
          el("div", { className: "muted", style: "font-size:11px", text: svc.detail || "" }),
        ]),
        svc.healthy ? pill("HEALTHY", "green") : pill("UNHEALTHY", "red"),
      ])
    );

    const targetsBody = el("tbody");
    for (const t of data.prometheus_targets || []) {
      targetsBody.appendChild(
        el("tr", {}, [
          el("td", { text: t.job }),
          el("td", { text: t.instance }),
          el("td", {}, [statePill(t.health)]),
          el("td", { className: "wrap", text: t.lastError || "—" }),
        ])
      );
    }

    clearNode(root);
    root.appendChild(
      el("div", { className: "kpi-grid" }, [
        el("div", { className: "kpi-card" }, [
          el("div", { className: "kpi-label", text: "Portal Version" }),
          el("div", { className: "kpi-value", text: `v${data.version}` }),
          el("div", { className: "kpi-sub", text: `Opt-in label: ${data.autoheal_label}=true` }),
        ]),
        el("div", { className: "kpi-card" }, [
          el("div", { className: "kpi-label", text: "DRY_RUN Mode" }),
          el("div", { className: "kpi-value" }, [data.dry_run ? pill("ENABLED", "yellow") : pill("DISABLED", "green")]),
          el("div", { className: "kpi-sub", text: "Configured via .env" }),
        ]),
        el("div", { className: "kpi-card" }, [
          el("div", { className: "kpi-label", text: "CrashLoop Guard Policy" }),
          el("div", { className: "kpi-value", text: `${data.guard.max_restarts} / ${data.guard.restart_window_seconds}s` }),
          el("div", { className: "kpi-sub", text: `Backoff ${data.guard.backoff_base_seconds}s–${data.guard.backoff_max_seconds}s` }),
        ]),
      ])
    );
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [el("h3", { className: "card-title", text: "Service Health" })]),
        el("div", { className: "service-grid" }, serviceTiles),
      ])
    );
    root.appendChild(
      el("div", { className: "card" }, [
        el("div", { className: "card-header" }, [
          el("h3", { className: "card-title", text: "Prometheus Scrape Targets" }),
          el("a", { href: "/prometheus/targets", target: "_blank", rel: "noopener", text: "Open Prometheus ↗" }),
        ]),
        el("div", { className: "table-wrap" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Job" }),
                el("th", { text: "Instance" }),
                el("th", { text: "Health" }),
                el("th", { text: "Last Error" }),
              ]),
            ]),
            targetsBody,
          ]),
        ]),
      ])
    );
  }

  async function renderCurrentPage(skipScrollReset = false) {
    if (!state.user) return;
    const { page, detail } = parseHash();
    state.page = page;
    state.detailContainer = detail;
    updateNavHighlight();
    setGlobalError("");

    const root = document.getElementById("view-container");
    if (
      skipScrollReset &&
      document.activeElement &&
      root.contains(document.activeElement) &&
      ["INPUT", "SELECT"].includes(document.activeElement.tagName)
    ) {
      return;
    }
    destroyCharts();

    try {
      await refreshBadges();
      if (page === "overview") await renderOverview(root);
      else if (page === "containers") await renderContainers(root);
      else if (page === "container-detail") await renderContainerDetail(root, detail);
      else if (page === "alerts") await renderAlerts(root);
      else if (page === "history") await renderHistory(root);
      else if (page === "quarantine") await renderQuarantine(root);
      else if (page === "dashboards") renderDashboards(root);
      else if (page === "demo-lab") await renderDemoLab(root);
      else if (page === "settings") await renderSettings(root);

      if (!skipScrollReset) window.scrollTo(0, 0);
    } catch (err) {
      setGlobalError(err.message || "Failed to load view data.");
    }
  }

  function startAutoRefresh() {
    stopAutoRefresh();
    state.refreshTimer = window.setInterval(() => {
      if (!state.user) return;
      if (state.page === "dashboards") {
        refreshBadges();
        return;
      }
      renderCurrentPage(true);
    }, 5000);
  }

  function stopAutoRefresh() {
    if (state.refreshTimer !== null) {
      window.clearInterval(state.refreshTimer);
      state.refreshTimer = null;
    }
  }

  function showLogin() {
    state.user = null;
    stopAutoRefresh();
    destroyCharts();
    document.getElementById("app-shell").classList.add("hidden");
    document.getElementById("login-view").classList.remove("hidden");
  }

  function showApp(username) {
    state.user = username;
    document.getElementById("user-badge").textContent = username;
    document.getElementById("login-view").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");
    renderCurrentPage();
    startAutoRefresh();
  }

  async function bootstrap() {
    const loginForm = document.getElementById("login-form");
    const loginErr = document.getElementById("login-error");
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      loginErr.classList.add("hidden");
      const username = document.getElementById("login-username").value.trim();
      const password = document.getElementById("login-password").value;
      const submitBtn = document.getElementById("login-submit");
      submitBtn.disabled = true;
      try {
        const res = await apiFetch("/api/login", {
          method: "POST",
          body: JSON.stringify({ username, password }),
        });
        document.getElementById("login-password").value = "";
        showApp(res.user);
      } catch (err) {
        loginErr.textContent = err.message || "Login failed";
        loginErr.classList.remove("hidden");
      } finally {
        submitBtn.disabled = false;
      }
    });

    document.getElementById("logout-btn").addEventListener("click", async () => {
      try {
        await apiFetch("/api/logout", { method: "POST" });
      } catch (_) {}
      showLogin();
    });

    document.getElementById("refresh-now-btn").addEventListener("click", () => renderCurrentPage(true));

    const sidebar = document.getElementById("sidebar");
    document.getElementById("sidebar-toggle").addEventListener("click", () => sidebar.classList.toggle("open"));
    document.getElementById("sidebar-close").addEventListener("click", () => sidebar.classList.remove("open"));
    sidebar.querySelectorAll(".nav-link").forEach((link) => {
      link.addEventListener("click", () => sidebar.classList.remove("open"));
    });

    window.addEventListener("hashchange", () => {
      if (state.user) renderCurrentPage();
    });

    try {
      const me = await apiFetch("/api/me");
      showApp(me.user);
    } catch (_) {
      showLogin();
    }
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
