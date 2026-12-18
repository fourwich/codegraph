/* CodeGraph web visualizer client */
(function () {
  "use strict";

  // Always call the origin that served this page (works for any port/host).
  const API_BASE = window.location.origin || "";

  const state = {
    nodes: [],
    edges: [],
    decisions: [],
    ticks: [],
    stats: null,
    links: [],
    selected: "",
  };

  let cy = null;
  let graphTimer = null;
  let scopeTimer = null;
  let graphRequest = 0;
  let detailRequest = 0;
  let timelineRequest = 0;

  function $(id) {
    return document.getElementById(id);
  }

  function apiUrl(path, params) {
    const qs = new URLSearchParams(params || {}).toString();
    return API_BASE + path + (qs ? "?" + qs : "");
  }

  async function fetchJson(path, params) {
    const url = apiUrl(path, params);
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    if (!res.ok) {
      throw new Error("HTTP " + res.status + " for " + path);
    }
    return res.json();
  }

  function selectedKinds() {
    return Array.from(document.querySelectorAll(".kind:checked")).map((el) => el.value);
  }

  function selectedStatus() {
    return Array.from(document.querySelectorAll(".status:checked")).map((el) => el.value);
  }

  function currentDate() {
    const ticks = state.ticks;
    if (!ticks.length) return "";
    const raw = Number($("time").value);
    const idx = Number.isFinite(raw)
      ? Math.min(ticks.length - 1, Math.max(0, Math.round(raw)))
      : ticks.length - 1;
    return ticks[idx];
  }

  async function loadTimeline() {
    const request = ++timelineRequest;
    const scope = $("scope").value || ".";
    const data = await fetchJson("/api/timeline", { scope: scope });
    if (request !== timelineRequest || scope !== ($("scope").value || ".")) return false;
    const ticks = [...(data.ticks || []), ""];
    state.ticks = ticks;
    const slider = $("time");
    const max = Math.max(0, ticks.length - 1);
    slider.min = "0";
    slider.max = String(max);
    slider.value = String(max);
    $("time-label").textContent = currentDate() || "now";
    return true;
  }

  function filteredNodes() {
    const kinds = new Set(selectedKinds());
    return state.nodes.filter((n) => kinds.has(n.kind));
  }

  function filteredDecisions() {
    const st = new Set(selectedStatus());
    return state.decisions.filter((d) => st.has(d.status));
  }

  const LAYOUT_OPTS = {
    name: "cose",
    animate: false,
    nodeRepulsion: 8000,
    idealEdgeLength: 80,
    edgeElasticity: 100,
    gravity: 0.3,
    numIter: 500,
    padding: 30,
    randomize: false,
  };

  function buildElements() {
    const needle = $("search").value.trim().toLowerCase();
    const adjacent = new Set([state.selected]);
    if ($("focus").checked && state.selected) {
      [...state.edges, ...state.links.map(l => ({
        from_uid: l.decision_uid, to_uid: l.node_uid,
      }))].forEach(e => {
        if (e.from_uid === state.selected) adjacent.add(e.to_uid);
        if (e.to_uid === state.selected) adjacent.add(e.from_uid);
      });
    }
    const focused = id => !$("focus").checked || !state.selected || adjacent.has(id);
    const nodes = filteredNodes().filter(n => focused(n.uid) && (
      !needle || n.name.toLowerCase().includes(needle) || n.file_path.toLowerCase().includes(needle)
    )).slice(0, 250);
    const decisions = filteredDecisions().filter(d => focused(d.uid)).slice(0, 40);
    const elements = [];
    const live = new Set(nodes.map((n) => n.uid));
    nodes.forEach((n) => {
      const size = 28 + Math.min(28, (n.line_end - n.line_start) * 2);
      elements.push({
        data: {
          id: n.uid,
          label: n.name,
          kind: n.kind,
          type: "code",
          size,
          file_path: n.file_path,
          line_start: n.line_start,
          line_end: n.line_end,
          commit_sha: n.commit_sha,
        },
        classes: "code " + n.kind,
      });
    });
    decisions.forEach((d) => {
      elements.push({
        data: {
          id: d.uid,
          label: d.content.slice(0, 28),
          type: "decision",
          status: d.status,
          content: d.content,
          reason: d.reason,
          source_ref: d.source_ref,
          file_path: d.file_path,
          line: d.line,
          confidence: d.confidence,
        },
        classes: "decision " + d.status,
      });
    });
    // Draw live edges only (both endpoints present in the node set).
    (state.edges || []).forEach((e, i) => {
      const src = e.from_uid;
      const dst = e.to_uid;
      if (!live.has(src) || !live.has(dst)) return;
      elements.push({
        data: {
          id: "e" + i + ":" + src + "->" + dst,
          source: src,
          target: dst,
          kind: e.kind || "uses",
        },
        classes: "edge " + (e.kind || "uses") +
          (e.resolution === "heuristic" ? " heuristic" : ""),
      });
    });
    const visibleDecisions = new Set(decisions.map(d => d.uid));
    state.links.forEach(link => {
      if (!live.has(link.node_uid) || !visibleDecisions.has(link.decision_uid)) return;
      elements.push({
        data: {
          id: "decision:" + link.decision_uid + "->" + link.node_uid,
          source: link.decision_uid,
          target: link.node_uid,
        },
        classes: "edge governs",
      });
    });
    return elements;
  }

  function ensureCy() {
    if (cy) return cy;
    cy = cytoscape({
      container: $("cy"),
      elements: buildElements(),
      style: [
        {
          selector: "node.code",
          style: {
            label: "data(label)",
            "background-color": "#3dffc5",
            color: "#0a0e12",
            "font-size": 10,
            width: "data(size)",
            height: "data(size)",
            "text-valign": "bottom",
            "text-margin-y": 6,
          },
        },
        {
          selector: "node.class",
          style: { "background-color": "#6ba3ff" },
        },
        {
          selector: "node.variable",
          style: { "background-color": "#8b98a8" },
        },
        {
          selector: "node.decision",
          style: {
            shape: "diamond",
            "background-color": "#ffb454",
            label: "data(label)",
            color: "#0a0e12",
            "font-size": 9,
            width: 36,
            height: 36,
            "text-valign": "bottom",
          },
        },
        {
          selector: "edge",
          style: {
            width: 1.4,
            "line-color": "#2a3644",
            "curve-style": "bezier",
            opacity: 0.85,
            "target-arrow-shape": "triangle",
            "arrow-scale": 0.7,
          },
        },
        {
          selector: "edge.uses",
          style: {
            "line-color": "#3dffc5",
            "target-arrow-color": "#3dffc5",
            opacity: 0.7,
          },
        },
        {
          selector: "edge.heuristic",
          style: { "line-style": "dashed", opacity: 0.45 },
        },
        {
          selector: "edge.defined_by",
          style: {
            "line-color": "#6ba3ff",
            "line-style": "dashed",
            "target-arrow-color": "#6ba3ff",
          },
        },
        {
          selector: "edge.governs",
          style: { "line-color": "#ffb454", "target-arrow-color": "#ffb454" },
        },
        {
          selector: "edge.contains",
          style: {
            "line-color": "#7f8fa3",
            "line-style": "dotted",
            "target-arrow-color": "#7f8fa3",
          },
        },
      ],
      layout: LAYOUT_OPTS,
    });
    cy.on("tap", "node", (evt) => {
      state.selected = evt.target.id();
      showDetail(evt.target.data());
      if ($("focus").checked) refreshGraph();
    });
    cy.on("tap", (evt) => {
      if (evt.target === cy) {
        clearDetail();
        if ($("focus").checked) refreshGraph();
      }
    });
    return cy;
  }

  function refreshGraph() {
    ensureCy();
    cy.elements().remove();
    cy.add(buildElements());
    cy.layout(LAYOUT_OPTS).run();
    const stats = state.stats || {};
    const scope = $("scope").value || ".";
    const decisions = cy.nodes(".decision").length;
    $("stats").textContent =
      "Scope " + scope + " · visible / in scope · symbols " +
      cy.nodes(".code").length + "/" + (stats.nodes || 0) +
      " · code edges " + cy.edges().not(".governs").length + "/" + (stats.edges || 0) +
      " · decisions " + decisions + "/" + (stats.decisions || 0);
  }

  async function loadGraph() {
    const request = ++graphRequest;
    const at = currentDate();
    const scope = $("scope").value || ".";
    const data = await fetchJson("/api/graph", { at, scope });
    if (request !== graphRequest || at !== currentDate() || scope !== ($("scope").value || ".")) return;
    state.nodes = data.nodes || [];
    state.edges = data.edges || [];
    state.decisions = data.decisions || [];
    state.links = data.links || [];
    state.stats = data.stats || {};
    clearDetail();
    refreshGraph();
  }

  function showDetail(data) {
    const body = $("detail-body");
    const request = ++detailRequest;
    if (data.type === "code") {
      body.innerHTML =
        "<div class='card'><strong>CodeNode</strong><br/>" +
        escapeHtml(data.label) + " (" + escapeHtml(data.kind) + ")<br/>" +
        escapeHtml(data.file_path) + ":" + data.line_start + "-" + data.line_end + "<br/>" +
        "commit " + escapeHtml((data.commit_sha || "").slice(0, 12)) +
        "</div>";
      loadWhy(data.file_path, data.line_start, request).catch(() => {
        if (request === detailRequest) body.append("Could not load decision details.");
      });
      return;
    }
    body.innerHTML =
      "<div class='card'><strong>Decision</strong><br/>" +
      escapeHtml(data.content || data.label) + "<br/>" +
      escapeHtml(data.reason || "") + "<br/>" +
      escapeHtml(data.source_ref || "") + " · " + escapeHtml(data.status || "") +
      "</div>";
  }

  async function loadWhy(file, line, request) {
    const at = currentDate();
    const data = await fetchJson("/api/why", { file, line, at });
    if (request !== detailRequest || at !== currentDate()) return;
    const body = $("detail-body");
    const direct = data.decisions || [];
    const records = direct.length ? direct : data.related || [];
    const label = direct.length ? "Direct evidence" : "Related " + data.binding + " context";
    if (records.length) {
      body.insertAdjacentHTML("beforeend", "<p class='muted'>" + escapeHtml(label) + "</p>");
    }
    records.slice(0, 5).forEach(d => {
      body.insertAdjacentHTML("beforeend",
        "<div class='card'><strong>" + escapeHtml(d.content) + "</strong><br/>" +
        escapeHtml(d.reason || "") + "<br/>" +
        escapeHtml(d.source_ref || "") + " · " + escapeHtml(d.status) + "</div>");
    });
    if (!records.length) {
      body.insertAdjacentHTML("beforeend", "<p class='muted'>" +
        escapeHtml(data.error || "No decision record found") + "</p>");
    }
  }

  function clearDetail() {
    state.selected = "";
    detailRequest++;
    $("detail-body").innerHTML = "<div class='muted'>Select a node to view decisions.</div>";
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function scheduleGraph() {
    clearTimeout(graphTimer);
    graphTimer = setTimeout(() => loadGraph().catch(showError), 300);
  }

  function scheduleScope() {
    clearTimeout(scopeTimer);
    scopeTimer = setTimeout(() => {
      loadTimeline().then(ready => ready ? loadGraph() : undefined).catch(showError);
    }, 500);
  }

  async function init() {
    await loadTimeline();
    await loadGraph();

    $("time").addEventListener("input", () => {
      $("time-label").textContent = currentDate() || "now";
      scheduleGraph();
    });
    $("scope").addEventListener("input", scheduleScope);
    $("search").addEventListener("input", refreshGraph);
    $("focus").addEventListener("change", refreshGraph);
    document.querySelectorAll(".kind, .status").forEach((el) => {
      el.addEventListener("change", refreshGraph);
    });
    document.addEventListener("keydown", (e) => {
      if (e.target instanceof HTMLInputElement) return;
      if (e.key === "r" || e.key === "R") {
        if (cy) cy.layout(LAYOUT_OPTS).run();
      }
      if (e.key === "f" || e.key === "F") {
        document.documentElement.requestFullscreen?.();
      }
      if (e.key === "Escape") clearDetail();
    });
  }

  function showError(error) {
    $("detail-body").textContent = "Failed to load graph: " + error;
  }

  init().catch(showError);
})();
