(() => {
  "use strict";

  function activateTab(button) {
    const group = button.dataset.tabGroup;
    const tab = button.dataset.tab;
    document.querySelectorAll(`[data-tab-group="${group}"]`).forEach((candidate) => {
      const active = candidate === button;
      candidate.classList.toggle("active", active);
      candidate.setAttribute("aria-selected", String(active));
      candidate.tabIndex = active ? 0 : -1;
    });
    document.querySelectorAll(`[data-panel-group="${group}"]`).forEach((panel) => {
      const active = panel.dataset.panel === tab;
      panel.classList.toggle("active", active);
      panel.hidden = !active;
    });
  }

  const tabs = [...document.querySelectorAll("[data-tab-group]")];
  tabs.forEach((button) => {
    const group = button.dataset.tabGroup;
    const tab = button.dataset.tab;
    const panel = document.querySelector(`[data-panel-group="${group}"][data-panel="${tab}"]`);
    const selected = button.getAttribute("aria-selected") === "true";
    button.id = `${group}-tab-${tab}`;
    button.setAttribute("aria-controls", `${group}-panel-${tab}`);
    button.tabIndex = selected ? 0 : -1;
    panel.id = `${group}-panel-${tab}`;
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", button.id);
    panel.hidden = !selected;
    button.addEventListener("click", () => activateTab(button));
    button.addEventListener("keydown", (event) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      const tabs = [...document.querySelectorAll(`[data-tab-group="${button.dataset.tabGroup}"]`)];
      const offset = event.key === 'ArrowRight' ? 1 : -1;
      const next = tabs[(tabs.indexOf(button) + offset + tabs.length) % tabs.length];
      activateTab(next);
      next.focus();
      event.preventDefault();
    });
  });

  const railToggle = document.querySelector('.rail-toggle');
  const railClose = document.querySelector('.rail-close');
  const rail = document.querySelector('.settings-rail');
  const drawerQuery = window.matchMedia('(max-width: 1279px)');

  function syncRailAccessibility() {
    const hiddenDrawer = drawerQuery.matches && !document.body.classList.contains('rail-open');
    if (hiddenDrawer) {
      rail.setAttribute('inert', '');
      rail.setAttribute('aria-hidden', 'true');
    } else {
      rail.removeAttribute('inert');
      rail.removeAttribute('aria-hidden');
    }
  }

  function setRail(open) {
    const wasInsideRail = rail.contains(document.activeElement);
    document.body.classList.toggle('rail-open', open);
    railToggle.setAttribute('aria-expanded', String(open));
    syncRailAccessibility();
    if (open) railClose.focus();
    else if (wasInsideRail) railToggle.focus();
  }
  railToggle.addEventListener('click', () => setRail(!document.body.classList.contains('rail-open')));
  railClose.addEventListener('click', () => setRail(false));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && document.body.classList.contains('rail-open')) {
      setRail(false);
    }
  });
  drawerQuery.addEventListener('change', () => {
    document.body.classList.remove('rail-open');
    railToggle.setAttribute('aria-expanded', 'false');
    syncRailAccessibility();
  });
  syncRailAccessibility();

  // This static snapshot is display-only. Python registry owns future routing;
  // no hardware handler is installed. shadow.js owns the optional loopback preview.
  function renderMagnetRegistry() {
    const registry = window.SUPERVISION_MAGNET_REGISTRY;
    const summary = document.querySelector('#magnet-summary');
    if (!registry || registry.display_only !== true || registry.external_effects_blocked !== true) {
      summary.textContent = 'Registre indisponible · commandes bloquées.';
      return;
    }
    const entries = registry.entries;
    const candidates = entries.filter((entry) => entry.owner === 'DEVICE_SERVER').length;
    const unknown = entries.filter((entry) => entry.owner === 'UNKNOWN').length;
    summary.textContent = `${entries.length} équipements inventoriés · ${candidates} candidats iTest · ${unknown} propriétaires à préciser · aucune donnée matérielle`;
    document.querySelector('#magnet-revision').textContent = `Révision hors ligne : ${registry.registry_revision}`;
    const groups = document.querySelector('#magnet-groups');
    const routes = document.querySelector('#magnet-routes');
    for (const [key, title] of [['direct', 'Voie directe'], ['deviated', 'Voie déviée'], ['unresolved', 'Association de voie à confirmer']]) {
      const section = document.createElement('section');
      section.className = 'magnet-group';
      const table = document.createElement('table');
      table.className = 'magnet-table';
      const caption = table.createCaption();
      caption.textContent = title;
      const header = table.createTHead().insertRow();
      for (const label of ['Équipement', 'Source prévue', 'Cons. (A)', 'Lu (A)', 'Qualité']) {
        const cell = document.createElement('th');
        cell.scope = 'col';
        cell.textContent = label;
        header.append(cell);
      }
      const body = table.createTBody();
      entries.filter((entry) => entry.beam_line === key).forEach((entry) => {
        const row = body.insertRow();
        row.dataset.equipmentId = entry.equipment_id;
        const name = document.createElement('th');
        name.scope = 'row';
        name.textContent = entry.label;
        row.append(name);
        const source = document.createElement('span');
        source.className = `magnet-owner${entry.owner === 'DEVICE_SERVER' ? ' itest' : ''}`;
        source.textContent = entry.owner === 'DEVICE_SERVER' ? 'iTest*' : 'À préciser';
        row.insertCell().append(source);
        for (const label of ['Consigne indisponible', 'Courant mesuré indisponible']) {
          const cell = row.insertCell();
          cell.className = 'current-value';
          cell.textContent = '—';
          cell.setAttribute('aria-label', label);
        }
        const quality = document.createElement('span');
        quality.className = 'magnet-quality';
        quality.dataset.quality = 'UNKNOWN';
        quality.textContent = 'Indisponible';
        quality.title = 'Aucun échantillon physique horodaté et validé. Ce statut ne signifie ni défaut matériel ni sortie arrêtée.';
        row.insertCell().append(quality);
        const term = document.createElement('dt');
        term.textContent = entry.label;
        const detail = document.createElement('dd');
        const binding = entry.route;
        const current = entry.owner === 'DEVICE_SERVER'
          ? `Candidat ${binding.device} · slot ID ${binding.slot_id}`
          : 'Propriétaire actuel inconnu';
        const historical = entry.legacy_candidate
          ? ` · historique ${entry.legacy_candidate.variable} / ${entry.legacy_candidate.field}` : '';
        const retired = entry.retired_legacy.length ? ' · ancien DAQmx exclu' : '';
        const readback = registry.readback_candidates?.[entry.equipment_id]?.source;
        const reading = readback
          ? ` · mesure candidate ${readback.attribute} via ${readback.ids_attribute}, slot ID ${readback.slot_id}`
          : ' · source de courant mesuré non identifiée';
        detail.textContent = `${current}${historical}${retired}${reading} · ${entry.crosswalk_status} · acquisition horodatée non validée`;
        routes.append(term, detail);
      });
      section.append(table);
      groups.append(section);
    }
  }
  renderMagnetRegistry();

  const clock = document.querySelector('#clock');
  function updateClock() {
    clock.textContent = new Intl.DateTimeFormat('fr-FR', {
      hour: '2-digit', minute: '2-digit', second: '2-digit'
    }).format(new Date());
  }
  updateClock();
  window.setInterval(updateClock, 1000);
})();
