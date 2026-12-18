(() => {
  const SESSION_STORAGE_KEY = "ragdoctor_session_key";
  let sessionKey = localStorage.getItem(SESSION_STORAGE_KEY);
  if (!sessionKey) {
    sessionKey = "studio_" + Math.random().toString(36).slice(2, 10);
    localStorage.setItem(SESSION_STORAGE_KEY, sessionKey);
  }

  const state = {
    audit: null,
    selectedChunkId: null,
    selectedConflictId: null,
    patchesByConflict: {},
    documents: [],
    queries: [],
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderQuoteWithHighlight(el, quote, highlight) {
    const safeQuote = escapeHtml(quote);
    if (!highlight) {
      el.innerHTML = safeQuote;
      return;
    }
    const safeHl = escapeHtml(highlight);
    const idx = safeQuote.toLowerCase().indexOf(safeHl.toLowerCase());
    if (idx === -1) {
      el.innerHTML = safeQuote;
      return;
    }
    const before = safeQuote.slice(0, idx);
    const match = safeQuote.slice(idx, idx + safeHl.length);
    const after = safeQuote.slice(idx + safeHl.length);
    el.innerHTML = `${before}<mark class="diff-highlight">${match}</mark>${after}`;
  }

  function apiHeaders(extra = {}) {
    return {
      "X-Session-Key": sessionKey,
      ...extra,
    };
  }

  function showToast(message, isError = false) {
    const region = document.getElementById("toast-region");
    if (!region) return;
    region.innerHTML = "";
    const el = document.createElement("div");
    el.className = isError ? "toast-msg error" : "toast-msg";
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => {
      if (region.contains(el)) region.removeChild(el);
    }, 5000);
  }

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      const active = panel.id === `panel-${tabName}`;
      panel.hidden = !active;
      panel.classList.toggle("active", active);
    });
  }

  function renderHeaderAndSummary() {
    const audit = state.audit;
    if (!audit) return;

    document.getElementById("header-corpus-pill").textContent = `${audit.corpus_name} (${audit.doc_count} docs)`;
    document.getElementById("metric-health-score").textContent = audit.health_score.toFixed(1);

    const statusBadge = document.getElementById("metric-health-status");
    statusBadge.className = "status-tag";
    if (audit.health_score >= 80) {
      statusBadge.textContent = "Healthy";
      statusBadge.classList.add("status-good");
    } else if (audit.health_score >= 55) {
      statusBadge.textContent = "Degraded";
      statusBadge.classList.add("status-warn");
    } else {
      statusBadge.textContent = "Critical Rot";
      statusBadge.classList.add("status-bad");
    }

    document.getElementById("metric-docs").textContent = `${audit.doc_count} / ${audit.chunk_count} chunks`;
    document.getElementById("metric-dead").textContent = `${audit.dead_chunk_count} (${audit.dead_chunk_ratio.toFixed(1)}%)`;
    document.getElementById("metric-conflicts").textContent = `${audit.contradiction_count}`;
    document.getElementById("metric-gaps").textContent = `${audit.coverage_gap_count} / ${audit.query_count}`;
    document.getElementById("metric-recall").textContent = `${audit.recall_at_5.toFixed(1)}% / ${audit.mrr.toFixed(3)}`;
    document.getElementById("gaps-threshold-label").textContent = `Threshold < ${audit.min_coverage_score.toFixed(2)}`;
    document.getElementById("conflict-counter").textContent = `${audit.contradiction_count} conflicts`;
  }

  function selectChunk(chunkId) {
    state.selectedChunkId = chunkId;
    const chunk = (state.audit?.chunks || []).find((c) => c.chunk_id === chunkId);
    document.querySelectorAll(".chunk-cell").forEach((el) => {
      const isSelected = el.dataset.chunkId === chunkId;
      el.classList.toggle("selected", isSelected);
      el.setAttribute("aria-pressed", isSelected ? "true" : "false");
    });

    if (!chunk) return;
    document.getElementById("inspector-chunk-id").textContent = `${chunk.doc_id} | ${chunk.section_heading}`;
    const st = document.getElementById("inspector-chunk-status");
    st.textContent = chunk.status;
    st.className = `status-tag status-${chunk.status.toLowerCase()}`;
    document.getElementById("inspector-chunk-stats").textContent =
      `Lines ${chunk.start_line}-${chunk.end_line} | ${chunk.token_count} tokens | ${chunk.hit_count} hits | avg score ${chunk.avg_score.toFixed(3)}`;
    document.getElementById("inspector-chunk-text").textContent = chunk.text;
  }

  function renderHeatmap() {
    const grid = document.getElementById("heatmap-grid");
    grid.innerHTML = "";
    const chunks = state.audit?.chunks || [];
    if (!chunks.length) {
      grid.textContent = "No chunks indexed.";
      return;
    }
    chunks.forEach((chunk, index) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chunk-cell status-${chunk.status}`;
      btn.dataset.chunkId = chunk.chunk_id;
      btn.setAttribute("aria-pressed", "false");
      btn.setAttribute("aria-label", `${chunk.chunk_id} ${chunk.status} ${chunk.hit_count} hits`);
      btn.title = `${chunk.doc_id} (L${chunk.start_line}-${chunk.end_line}): ${chunk.hit_count} hits`;
      btn.innerHTML = `<span>#${index + 1}</span><span>${chunk.hit_count}h</span>`;
      btn.addEventListener("click", () => selectChunk(chunk.chunk_id));
      grid.appendChild(btn);
    });

    const firstHotOrDead = chunks.find((c) => c.chunk_id === state.selectedChunkId) || chunks[0];
    if (firstHotOrDead) selectChunk(firstHotOrDead.chunk_id);
  }

  function selectConflict(conflictId) {
    state.selectedConflictId = conflictId;
    const conflict = (state.audit?.contradictions || []).find((c) => c.conflict_id === conflictId);
    document.querySelectorAll(".conflict-item").forEach((el) => {
      const isSelected = el.dataset.conflictId === conflictId;
      el.classList.toggle("active", isSelected);
      el.setAttribute("aria-selected", isSelected ? "true" : "false");
    });

    if (!conflict) {
      document.getElementById("diff-conflict-id").textContent = "None";
      document.getElementById("diff-evidence-summary").textContent = "No cross-document contradictions found.";
      return;
    }

    document.getElementById("diff-conflict-id").textContent = `${conflict.conflict_id} (${conflict.conflict_type})`;
    const sevEl = document.getElementById("diff-conflict-severity");
    sevEl.textContent = conflict.severity;
    sevEl.className = `status-tag status-${conflict.severity === "HIGH" ? "bad" : conflict.severity === "MEDIUM" ? "warn" : "pending"}`;
    document.getElementById("diff-evidence-summary").textContent = conflict.evidence_summary;

    document.getElementById("diff-doc-a-name").textContent = conflict.doc_a;
    document.getElementById("diff-doc-a-meta").textContent = `L${conflict.doc_a_line}${conflict.doc_a_year ? ` | ${conflict.doc_a_year}` : ""}`;
    renderQuoteWithHighlight(
      document.getElementById("diff-doc-a-quote"),
      conflict.doc_a_quote,
      conflict.doc_a_highlight
    );

    document.getElementById("diff-doc-b-name").textContent = conflict.doc_b;
    document.getElementById("diff-doc-b-meta").textContent = `L${conflict.doc_b_line}${conflict.doc_b_year ? ` | ${conflict.doc_b_year}` : ""}`;
    renderQuoteWithHighlight(
      document.getElementById("diff-doc-b-quote"),
      conflict.doc_b_quote,
      conflict.doc_b_highlight
    );

    const patch = state.patchesByConflict[conflict.conflict_id];
    document.getElementById("patch-reconciled-text").value = patch ? patch.reconciled_text : conflict.reconciled_proposal;
    document.getElementById("patch-operator-note").value = patch?.operator_note || "";
    const statusText = patch ? patch.status : "PENDING";
    const hookPart = patch?.webhook_status ? ` | Webhook: ${patch.webhook_status}` : "";
    document.getElementById("patch-gate-status").textContent = `Status: ${statusText}${hookPart}`;
  }

  function renderConflicts() {
    const list = document.getElementById("conflict-list");
    list.innerHTML = "";
    const conflicts = state.audit?.contradictions || [];
    if (!conflicts.length) {
      const empty = document.createElement("div");
      empty.className = "diff-evidence";
      empty.textContent = "Zero cross-document contradictions detected.";
      list.appendChild(empty);
      selectConflict(null);
      return;
    }

    conflicts.forEach((c) => {
      const patch = state.patchesByConflict[c.conflict_id];
      const gateStatus = patch ? patch.status : "PENDING";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "conflict-item";
      btn.dataset.conflictId = c.conflict_id;
      btn.setAttribute("role", "option");
      btn.innerHTML = `
        <span class="conflict-item-main">
          <span class="conflict-item-title">${escapeHtml(c.doc_a)} vs ${escapeHtml(c.doc_b)}</span>
          <span class="conflict-item-sub">${escapeHtml(c.evidence_summary)}</span>
        </span>
        <span class="status-tag status-${escapeHtml(gateStatus.toLowerCase())}">${escapeHtml(gateStatus)}</span>
      `;
      btn.addEventListener("click", () => selectConflict(c.conflict_id));
      list.appendChild(btn);
    });

    const target = conflicts.find((c) => c.conflict_id === state.selectedConflictId) || conflicts[0];
    selectConflict(target.conflict_id);
  }

  function renderCoverageGaps() {
    const tbody = document.getElementById("gaps-table-body");
    tbody.innerHTML = "";
    const gaps = state.audit?.coverage_gaps || [];
    if (!gaps.length) {
      tbody.innerHTML = `<tr><td colspan="5">All production queries exceeded the coverage threshold.</td></tr>`;
      return;
    }
    gaps.forEach((g) => {
      const tr = document.createElement("tr");
      const tdCluster = document.createElement("td");
      tdCluster.innerHTML = `<span class="mono-tag">${escapeHtml(g.intent_cluster)}</span>`;
      const tdScore = document.createElement("td");
      tdScore.className = "num text-coral";
      tdScore.textContent = g.best_score.toFixed(3);
      const tdFreq = document.createElement("td");
      tdFreq.className = "num";
      tdFreq.textContent = String(g.frequency);
      const tdQuery = document.createElement("td");
      tdQuery.textContent = g.query;
      const tdAction = document.createElement("td");
      const testBtn = document.createElement("button");
      testBtn.type = "button";
      testBtn.className = "btn btn-secondary btn-xs";
      testBtn.innerHTML = `Test<span class="visually-hidden"> ${escapeHtml(g.query_id)}</span>`;
      testBtn.addEventListener("click", () => {
        const input = document.getElementById("live-query-input");
        input.value = g.query;
        runInteractiveQuery(new Event("submit"));
      });
      tdAction.appendChild(testBtn);
      tr.append(tdCluster, tdScore, tdFreq, tdQuery, tdAction);
      tbody.appendChild(tr);
    });
  }

  function renderABComparison(ab) {
    const pill = document.getElementById("ab-recommendation-pill");
    const grid = document.getElementById("ab-metrics-grid");
    grid.innerHTML = "";
    if (!ab) {
      pill.textContent = "No query logs";
      return;
    }
    pill.textContent = `Recommended: Strategy ${ab.recommended}`;
    const rows = [
      { label: "Recall@5 (%)", a: ab.strategy_a.recall_at_5, b: ab.strategy_b.recall_at_5, max: 100, suffix: "%" },
      { label: "Recall@3 (%)", a: ab.strategy_a.recall_at_3, b: ab.strategy_b.recall_at_3, max: 100, suffix: "%" },
      { label: "MRR", a: ab.strategy_a.mrr, b: ab.strategy_b.mrr, max: 1.0, suffix: "" },
      { label: "Dead Chunks (%)", a: ab.strategy_a.dead_chunk_ratio, b: ab.strategy_b.dead_chunk_ratio, max: 100, suffix: "%" },
    ];

    rows.forEach((m) => {
      const card = document.createElement("div");
      card.className = "ab-card";
      const pctA = Math.min(100, Math.max(2, (m.a / m.max) * 100));
      const pctB = Math.min(100, Math.max(2, (m.b / m.max) * 100));
      const delta = m.b - m.a;
      card.innerHTML = `
        <div class="ab-card-head">
          <strong>${escapeHtml(m.label)}</strong>
          <span class="mono-tag tabular">${delta >= 0 ? "+" : ""}${delta.toFixed(m.max === 1 ? 3 : 1)}${m.suffix}</span>
        </div>
        <div class="ab-bar-row">
          <div class="ab-bar-label"><span>${escapeHtml(ab.strategy_a.config.name)}</span><span class="tabular">${m.a.toFixed(m.max === 1 ? 4 : 1)}${m.suffix}</span></div>
          <div class="ab-bar-track"><div class="ab-bar-fill-a" style="width:${pctA}%"></div></div>
        </div>
        <div class="ab-bar-row">
          <div class="ab-bar-label"><span>${escapeHtml(ab.strategy_b.config.name)}</span><span class="tabular">${m.b.toFixed(m.max === 1 ? 4 : 1)}${m.suffix}</span></div>
          <div class="ab-bar-track"><div class="ab-bar-fill-b" style="width:${pctB}%"></div></div>
        </div>
      `;
      grid.appendChild(card);
    });
  }

  function renderHistory(history) {
    const tbody = document.getElementById("history-table-body");
    tbody.innerHTML = "";
    if (!history || !history.length) {
      tbody.innerHTML = `<tr><td colspan="5">No audits recorded yet.</td></tr>`;
      return;
    }
    history.forEach((row) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><span class="mono-tag">${escapeHtml(row.audit_id)}</span></td>
        <td>${escapeHtml(row.corpus_name)}</td>
        <td class="num">${Number(row.health_score).toFixed(1)}</td>
        <td class="num">${Number(row.contradiction_count)}</td>
        <td class="num">${Number(row.dead_chunk_ratio).toFixed(1)}%</td>
      `;
      tbody.appendChild(tr);
    });
  }

  function renderAll(audit, patches = [], history = []) {
    state.audit = audit;
    state.patchesByConflict = {};
    (audit.patches || []).forEach((p) => {
      state.patchesByConflict[p.conflict_id] = p;
    });
    patches.forEach((p) => {
      state.patchesByConflict[p.conflict_id] = p;
    });

    renderHeaderAndSummary();
    renderHeatmap();
    renderConflicts();
    renderCoverageGaps();
    renderABComparison(audit.ab_preview);
    if (history.length) renderHistory(history);
  }

  async function loadInitialState() {
    try {
      const [healthResp, latestResp] = await Promise.all([
        fetch("/api/health", { headers: apiHeaders() }),
        fetch("/api/audit/latest", { headers: apiHeaders() }),
      ]);
      if (healthResp.ok) {
        const h = await healthResp.json();
        document.getElementById("storage-mode-pill").textContent = `Mode: ${h.storage_mode}`;
      }
      if (latestResp.ok) {
        const data = await latestResp.json();
        if (data.corpus) {
          state.documents = data.corpus.documents || [];
          state.queries = data.corpus.queries || [];
        }
        renderAll(data.audit, data.patches || [], data.history || []);
      }
    } catch (err) {
      showToast(`Failed to load diagnostic state: ${err.message}`, true);
    }
  }

  async function runSampleAudit() {
    const btn = document.getElementById("btn-load-sample");
    btn.disabled = true;
    try {
      const sampleResp = await fetch("/api/sample", { headers: apiHeaders() });
      const sample = await sampleResp.json();
      state.documents = sample.documents;
      state.queries = sample.queries;

      const auditResp = await fetch("/api/audit", {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          corpus_name: "sample-saas-kb",
          documents: sample.documents,
          queries: sample.queries,
        }),
      });
      if (!auditResp.ok) {
        const errBody = await auditResp.json().catch(() => ({}));
        throw new Error(errBody.detail || "Audit request failed.");
      }
      const audit = await auditResp.json();
      const latestResp = await fetch("/api/audit/latest", { headers: apiHeaders() });
      const latestData = latestResp.ok ? await latestResp.json() : { history: [], patches: [] };
      renderAll(audit, latestData.patches || [], latestData.history || []);
      showToast("Sample 14-doc corpus audited cleanly.");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  async function submitPatchDecision(decision) {
    const conflict = (state.audit?.contradictions || []).find((c) => c.conflict_id === state.selectedConflictId);
    if (!conflict) {
      showToast("Select a contradiction before signing off.", true);
      return;
    }
    const reconciledText = document.getElementById("patch-reconciled-text").value.trim();
    const operatorNote = document.getElementById("patch-operator-note").value.trim();
    const webhookUrl = document.getElementById("patch-webhook-url").value.trim();

    if (reconciledText.length < 10) {
      showToast("Reconciled proposal must be at least 10 characters.", true);
      return;
    }

    const btnApprove = document.getElementById("btn-approve-patch");
    const btnReject = document.getElementById("btn-reject-patch");
    btnApprove.disabled = true;
    btnReject.disabled = true;

    try {
      const resp = await fetch("/api/patch/approve", {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          audit_id: state.audit.audit_id,
          conflict_id: conflict.conflict_id,
          doc_a: conflict.doc_a,
          doc_b: conflict.doc_b,
          reconciled_text: reconciledText,
          decision,
          operator_note: operatorNote || null,
          webhook_url: webhookUrl || null,
        }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Patch decision failed.");
      }
      const saved = await resp.json();
      state.patchesByConflict[saved.conflict_id] = saved;
      renderConflicts();
      showToast(`Patch ${saved.conflict_id} marked ${saved.status}.`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btnApprove.disabled = false;
      btnReject.disabled = false;
    }
  }

  async function runInteractiveQuery(evt) {
    evt.preventDefault();
    const input = document.getElementById("live-query-input");
    const qText = input.value.trim();
    if (!qText) return;
    const btn = document.getElementById("btn-run-query");
    btn.disabled = true;
    try {
      const resp = await fetch("/api/query", {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          query: qText,
          top_k: 5,
          chunk_config: state.audit?.chunk_config || undefined,
          documents: state.documents.length ? state.documents : undefined,
        }),
      });
      if (!resp.ok) throw new Error("Query execution failed.");
      const data = await resp.json();
      const wrap = document.getElementById("query-results");
      wrap.innerHTML = "";
      if (!data.hits.length) {
        wrap.textContent = "No matching chunks found.";
        return;
      }
      const threshold = state.audit?.min_coverage_score ?? 0.38;
      data.hits.forEach((h, idx) => {
        const card = document.createElement("div");
        card.className = "hit-card";
        card.innerHTML = `
          <div class="hit-head">
            <span class="mono-tag">#${idx + 1} ${escapeHtml(h.doc_id)} | ${escapeHtml(h.section_heading)} (L${Number(h.start_line)}-${Number(h.end_line)})</span>
            <span class="status-tag ${h.score >= threshold ? "status-good" : "status-bad"} tabular">score ${h.score.toFixed(3)} (BM25 ${h.bm25_norm.toFixed(2)} / Cos ${h.cosine_score.toFixed(2)})</span>
          </div>
          <p class="hit-snippet"></p>
        `;
        card.querySelector(".hit-snippet").textContent = h.snippet;
        wrap.appendChild(card);
      });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  async function runABSim(evt) {
    evt.preventDefault();
    const btn = document.getElementById("btn-run-ab");
    btn.disabled = true;
    try {
      const aTokens = Number(document.getElementById("ab-a-tokens").value);
      const aOverlap = Number(document.getElementById("ab-a-overlap").value);
      const aHeaders = document.getElementById("ab-a-headers").checked;
      const bTokens = Number(document.getElementById("ab-b-tokens").value);
      const bOverlap = Number(document.getElementById("ab-b-overlap").value);
      const bHeaders = document.getElementById("ab-b-headers").checked;

      const resp = await fetch("/api/ab-simulate", {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          documents: state.documents,
          queries: state.queries,
          config_a: {
            name: `A (${aTokens}/${aOverlap}${aHeaders ? "+H" : ""})`,
            chunk_tokens: aTokens,
            overlap_tokens: aOverlap,
            header_prefixed: aHeaders,
          },
          config_b: {
            name: `B (${bTokens}/${bOverlap}${bHeaders ? "+H" : ""})`,
            chunk_tokens: bTokens,
            overlap_tokens: bOverlap,
            header_prefixed: bHeaders,
          },
          min_coverage_score: state.audit?.min_coverage_score ?? 0.38,
        }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "A/B simulation failed.");
      }
      const ab = await resp.json();
      renderABComparison(ab);
      showToast(ab.rationale);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  async function runCustomUpload(evt) {
    evt.preventDefault();
    const docInput = document.getElementById("upload-doc-files");
    if (!docInput.files || !docInput.files.length) {
      showToast("Select at least one corpus file.", true);
      return;
    }
    const btn = document.getElementById("btn-run-upload");
    btn.disabled = true;
    try {
      const form = new FormData();
      Array.from(docInput.files).forEach((f) => form.append("files", f));
      const qInput = document.getElementById("upload-query-file");
      if (qInput.files && qInput.files[0]) {
        form.append("queries_file", qInput.files[0]);
      }
      form.append("corpus_name", document.getElementById("upload-corpus-name").value.trim() || "uploaded-corpus");
      form.append("chunk_tokens", document.getElementById("upload-chunk-tokens").value);
      form.append("overlap_tokens", document.getElementById("upload-overlap-tokens").value);
      form.append("header_prefixed", document.getElementById("upload-header-prefixed").checked ? "true" : "false");
      form.append("min_coverage_score", document.getElementById("upload-min-score").value);

      const geminiKey = document.getElementById("upload-gemini-key").value.trim();
      if (geminiKey) form.append("use_ai_judge", "true");

      const resp = await fetch("/api/audit/upload", {
        method: "POST",
        headers: apiHeaders(geminiKey ? { "X-Gemini-Key": geminiKey } : {}),
        body: form,
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Upload audit failed.");
      }
      const audit = await resp.json();
      const latestResp = await fetch("/api/audit/latest", { headers: apiHeaders() });
      const latestData = latestResp.ok ? await latestResp.json() : { history: [], patches: [], corpus: null };
      if (latestData.corpus) {
        state.documents = latestData.corpus.documents || [];
        state.queries = latestData.corpus.queries || [];
      }
      renderAll(audit, latestData.patches || [], latestData.history || []);
      switchTab("overview");
      showToast(`Audited ${audit.doc_count} uploaded documents.`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  async function downloadExport(format) {
    if (!state.audit) return;
    try {
      const resp = await fetch(
        `/api/export/${encodeURIComponent(state.audit.audit_id)}?format=${encodeURIComponent(format)}`,
        { headers: apiHeaders() }
      );
      if (!resp.ok) throw new Error("Export download failed.");
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = format === "json"
        ? `ragdoctor_${state.audit.audit_id}.json`
        : `ragdoctor_${state.audit.audit_id}_patches.md`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.getElementById("btn-load-sample").addEventListener("click", runSampleAudit);
    document.getElementById("btn-export-md").addEventListener("click", () => downloadExport("md"));
    document.getElementById("btn-export-json").addEventListener("click", () => downloadExport("json"));
    document.getElementById("patch-gate-form").addEventListener("submit", (e) => {
      e.preventDefault();
      submitPatchDecision("APPROVED");
    });
    document.getElementById("btn-reject-patch").addEventListener("click", () => submitPatchDecision("REJECTED"));
    document.getElementById("query-test-form").addEventListener("submit", runInteractiveQuery);
    document.getElementById("ab-sim-form").addEventListener("submit", runABSim);
    document.getElementById("upload-audit-form").addEventListener("submit", runCustomUpload);

    loadInitialState();
  });
})();
