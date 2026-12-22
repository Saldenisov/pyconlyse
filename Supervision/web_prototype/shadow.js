(() => {
  "use strict";
  // Enabled only by the loopback service's HTML response. Static mode makes no requests.
  if (document.documentElement.dataset.offlineApi !== "true") return;

  const status = document.querySelector("#offline-status");
  const equipment = document.querySelector("#shadow-equipment");
  const current = document.querySelector("#shadow-current");
  const preview = document.querySelector("#shadow-preview");
  const group = document.querySelector("#shadow-group");
  const reconnect = document.querySelector("#shadow-reconnect");
  const result = document.querySelector("#shadow-result");
  const controls = [equipment, current, preview, group];
  let snapshot = null;
  let pending = false;
  let retry = null;

  const reasons = {
    OWNER_UNKNOWN: "propriétaire inconnu",
    ROUTE_UNVERIFIED: "route non vérifiée",
    CURRENT_LIMITS_UNVERIFIED: "limites de courant non vérifiées",
    TRANSPORT_UNAVAILABLE: "aucun adaptateur matériel connecté",
    REGISTRY_REVISION_MISMATCH: "révision du registre différente",
    CURRENT_OUT_OF_RANGE: "courant hors limites"
  };

  function setEnabled(enabled) {
    controls.forEach((control) => { control.disabled = !enabled || pending; });
    reconnect.disabled = pending;
  }

  async function jsonRequest(path, options = {}) {
    const response = await fetch(path, {credentials: "omit", cache: "no-store",
      signal: AbortSignal.timeout(5000), ...options});
    const data = await response.json();
    if (!response.ok) throw new Error(`${data.error || response.status} : ${data.message || "service indisponible"}`);
    if (data.execution_allowed !== false) throw new Error("Réponse non conforme : analyse verrouillée.");
    return data;
  }

  function renderHistory(records, journal) {
    const list = document.querySelector("#shadow-history");
    list.replaceChildren();
    for (const record of records) {
      const row = document.createElement("li");
      row.textContent = `#${record.seq} · ${record.result.state} · ${record.result.plans.length} intention(s) · NOT_EXECUTED · ${record.recorded_at} · ${record.command_id}`;
      list.append(row);
    }
    document.querySelector("#journal-state").textContent = `${journal.count} entrée(s) persistée(s) · chaîne ${journal.valid ? "vérifiée" : "non vérifiée"} · non signée · aucune file matérielle. Les 20 dernières entrées sont affichées.`;
  }

  function renderCoverage(data) {
    const coverage = data.coverage;
    document.querySelector("#coverage-summary").textContent = `${coverage.application_vi_count} VI applicatifs, ${coverage.catalog_vi_count} VI au catalogue · ${coverage.verified_replacement_count} remplacement(s) vérifié(s). ${coverage.top_level_events} événements et ${coverage.timed_frames} frames inventoriés, pas intégralement reconstruits. Remplacement complet : NON.`;
    const integrity = document.querySelector("#source-integrity");
    integrity.classList.toggle("source-warning", !data.source_integrity.matches);
    integrity.textContent = data.source_integrity.matches
      ? "VI principal : identité conforme à la référence archivée."
      : `VI principal : identité différente ou source absente. SHA observé : ${data.source_integrity.observed_main_sha256 || "absent"}. Ne pas considérer les exports comme preuve de cette copie modifiée.`;
    const list = document.querySelector("#coverage-blockers");
    list.replaceChildren();
    for (const text of coverage.blockers) {
      const item = document.createElement("li");
      item.textContent = text;
      list.append(item);
    }
    const events = document.querySelector("#coverage-events");
    events.replaceChildren();
    for (const event of coverage.events) {
      const item = document.createElement("li");
      item.value = event.index;
      item.textContent = `${event.label} · ${event.boundary}`;
      events.append(item);
    }
  }

  async function loadSnapshot() {
    const data = await jsonRequest("/api/supervision/snapshot");
    if (data.mode !== "OFFLINE_SHADOW" || data.schema_version !== 1 ||
        data.registry.display_only !== true || data.registry.external_effects_blocked !== true ||
        data.journal.valid !== true || data.journal.hardware_queue !== false ||
        data.coverage.complete_vi_replacement !== false) throw new Error("Mode hors ligne non conforme.");
    // Reject stale static metadata rather than silently using it as a command route.
    if (JSON.stringify(data.registry) !== JSON.stringify(window.SUPERVISION_MAGNET_REGISTRY)) {
      // Object key order is not a contract; compare canonicalized data instead.
      const ordered = (value) => Array.isArray(value) ? value.map(ordered)
        : value && typeof value === "object"
          ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, ordered(value[key])])) : value;
      if (JSON.stringify(ordered(data.registry)) !== JSON.stringify(ordered(window.SUPERVISION_MAGNET_REGISTRY))) {
        throw new Error("Registre serveur et affichage statique différents.");
      }
    }
    snapshot = data;
    if (!equipment.options.length) {
      for (const entry of data.registry.entries) {
        const option = document.createElement("option");
        option.value = entry.equipment_id;
        option.textContent = entry.label;
        equipment.append(option);
      }
    }
    renderCoverage(data);
    renderHistory(data.history, data.journal);
    status.textContent = "Serveur local connecté · analyse uniquement · matériel hors ligne.";
    setEnabled(true);
  }

  function showPreview(data) {
    const record = data.record;
    const plan = record.result;
    if (plan.execution_allowed !== false || plan.physical_status !== "NOT_EXECUTED" ||
        plan.establishes_command_success !== false) throw new Error("Résultat physique interdit dans ce prototype.");
    result.replaceChildren();
    const title = document.createElement("strong");
    title.textContent = `${plan.state} · ${plan.blocked_count} bloqué(s), ${plan.resolved_count} résolu(s) · NOT_EXECUTED${data.replayed ? " · répétition, même entrée" : ""}`;
    const identifier = document.createElement("p");
    identifier.textContent = `Journal #${record.seq} · ${record.command_id}`;
    const list = document.createElement("ul");
    for (const row of plan.plans) {
      const item = document.createElement("li");
      const entry = snapshot.registry.entries.find((candidate) => candidate.equipment_id === row.equipment_id);
      item.textContent = `${entry?.label || row.equipment_id} · ${row.current_a} A · ${row.blocked_reasons.map((reason) => reasons[reason] || reason).join(" ; ") || "plan seulement, aucune exécution"}`;
      list.append(item);
    }
    result.append(title, identifier, list);
  }

  async function submit(requests) {
    if (pending || !snapshot) return;
    const fingerprint = JSON.stringify({expected_revision: snapshot.registry.registry_revision, requests});
    if (!retry || retry.fingerprint !== fingerprint) retry = {fingerprint, key: crypto.randomUUID()};
    pending = true;
    setEnabled(false);
    status.textContent = "Analyse locale en cours · aucune exécution…";
    try {
      const data = await jsonRequest("/api/shadow/current-preview", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({idempotency_key: retry.key,
          expected_revision: snapshot.registry.registry_revision, requests})
      });
      showPreview(data);
      await loadSnapshot();
    } catch (error) {
      status.textContent = `${error.message} · aucune exécution. Revérifier le service puis réessayer : même clé pour la même intention.`;
      // Never re-enable after an unknown service state; reload must validate its snapshot.
      snapshot = null;
    } finally {
      pending = false;
      setEnabled(snapshot !== null);
    }
  }

  document.querySelector("#shadow-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!current.value.trim() || !Number.isFinite(Number(current.value))) {
      result.textContent = "Courant fini explicite requis.";
      return;
    }
    submit([{equipment_id: equipment.value, current_a: Number(current.value)}]);
  });
  group.addEventListener("click", () => {
    if (snapshot) submit(snapshot.registry.entries.map((entry) => ({equipment_id: entry.equipment_id, current_a: 0})));
  });
  reconnect.addEventListener("click", async () => {
    if (pending) return;
    pending = true;
    setEnabled(false);
    try {
      await loadSnapshot();
    } catch (error) {
      snapshot = null;
      status.textContent = `Analyse indisponible : ${error.message} · commandes bloquées.`;
    } finally {
      pending = false;
      setEnabled(snapshot !== null);
    }
  });
  loadSnapshot().catch((error) => {
    snapshot = null;
    setEnabled(false);
    status.textContent = `Analyse indisponible : ${error.message} · commandes bloquées. Recharger pour réessayer.`;
  });
})();
