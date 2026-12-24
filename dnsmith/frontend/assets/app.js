/* DNSmith Ingress UI.
 *
 * Four views, one state object, no framework. The whole interface is small
 * enough that a router and a re-render function do the job, and staying
 * build-free means the add-on image has no node toolchain in it and the page
 * works on a Home Assistant with no internet access.
 */

import { api, ApiError } from './api.js';
import { buildForm, el, monogram } from './forms.js';

const view = document.getElementById('view');
const toastBox = document.getElementById('toast');

const state = {
  view: 'dashboard',
  // Counts every change of view. An answer that arrives after the user has
  // moved on belongs to a page that is no longer there; see enter().
  visit: 0,
  saving: false,
  status: null,
  providers: null,
  query: '',
  category: null,
  provider: null,
  form: null,
  record: null,
  busy: false,
  // Records with an update in flight that the last fetched status does not
  // know about yet — either a manual trigger still awaiting its response, or
  // a freshly created record whose background update (api.py::_update_soon)
  // has not reported back. Cleared once a fetched status shows a real
  // attempt (last_attempt set, and different from the one it had when the
  // update started), never by a timeout — a slow provider should read as
  // "still updating", not silently drop back to "noch kein Update". Maps the
  // record id to that earlier last_attempt: an edited record already has
  // one, and "has an attempt at all" would clear it before its update ran.
  pendingUpdates: new Map(),
};

// Every view starts here, before its first request. Returns whether the user
// is still on it, to be asked after each await: without that, a slow answer
// drew its page over whatever had been opened meanwhile, a half-filled form
// included.
function enter(name) {
  state.view = name;
  state.visit += 1;
  return stillHere();
}

function stillHere() {
  const visit = state.visit;
  return () => state.visit === visit;
}

let toastTimer = null;

function toast(message, bad = false) {
  toastBox.textContent = message;
  toastBox.classList.toggle('is-bad', bad);
  toastBox.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastBox.hidden = true; }, bad ? 7000 : 3500);
}

function show(node) {
  view.replaceChildren(node);
}

function loading(text = 'Wird geladen…') {
  show(el('div', { class: 'loading' }, [
    el('span', { class: 'spinner', 'aria-hidden': 'true' }),
    document.createTextNode(text),
  ]));
}

function describeError(error) {
  if (error instanceof ApiError) return error.message;
  return String(error && error.message ? error.message : error);
}

/* --- dashboard --------------------------------------------------------- */

function addressCard(status) {
  const ip = status.public_ip || {};

  const box = (label, value, missing) => el('div', { class: 'ip-box' }, [
    el('div', { class: 'ip-label', text: label }),
    value
      ? el('div', { class: 'ip-value mono', text: value })
      : el('div', { class: 'ip-value is-missing', text: missing }),
  ]);

  const card = el('div', { class: 'card' }, [
    el('div', { class: 'ip-grid' }, [
      box('Öffentliche IPv4', ip.ipv4, 'nicht gefunden'),
      box('Öffentliche IPv6', ip.ipv6, 'nicht gefunden'),
    ]),
  ]);

  for (const notice of ip.notices || []) {
    card.append(el('div', { class: 'notice', text: notice.message }));
  }
  if (ip.error) {
    card.append(el('div', { class: 'notice is-error', text: ip.error.message }));
  }

  return card;
}

function dotClass(state_) {
  if (state_ === 'success' || state_ === 'up_to_date') return 'dot is-ok';
  if (state_ === 'fail') return 'dot is-bad';
  if (state_ === 'updating' || state_ === 'waiting') return 'dot is-busy';
  return 'dot';
}

const STATE_TEXT = {
  success: 'aktualisiert',
  up_to_date: 'aktuell',
  updating: 'wird aktualisiert',
  waiting: 'wartet auf Abklingzeit',
  fail: 'fehlgeschlagen',
  unset: 'noch kein Update',
  disabled: 'deaktiviert',
};

function relativeTime(iso) {
  if (!iso) return null;
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return null;

  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 60) return 'gerade eben';
  if (seconds < 3600) return `vor ${Math.floor(seconds / 60)} min`;
  if (seconds < 86400) return `vor ${Math.floor(seconds / 3600)} h`;
  return `vor ${Math.floor(seconds / 86400)} Tagen`;
}

function nextAttemptText(iso) {
  if (!iso) return null;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  // Due, or overdue by the length of one pass: it runs any moment.
  if (at.getTime() - Date.now() < 60000) return 'nächster Versuch gleich';
  const time = at.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
  const sameDay = at.toDateString() === new Date().toDateString();
  const day = sameDay ? '' : `${at.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' })} `;
  return `nächster Versuch ${day}${time}`;
}

// The message on its own line, what to check and the raw text folded away
// underneath: the common case is a provider outage nobody can act on, and a
// box with a bulleted list for that buries the one line that matters.
function errorLine(error) {
  const line = el('div', { class: 'error-line' }, [
    el('div', { text: error.message }),
  ]);

  const folds = [];
  if (error.checks && error.checks.length) {
    folds.push(el('details', {}, [
      el('summary', { text: 'Was prüfen?' }),
      el('ul', {}, error.checks.map((check) => el('li', { text: check }))),
    ]));
  }
  if (error.technical || error.detail) {
    folds.push(el('details', {}, [
      el('summary', { text: 'Technische Details' }),
      el('pre', { text: [error.technical, error.detail].filter(Boolean).join('\n') }),
    ]));
  }
  if (folds.length) line.append(el('div', { class: 'error-folds' }, folds));

  return line;
}

const BADGE_CLASS = {
  success: 'is-ok',
  up_to_date: 'is-ok',
  fail: 'is-bad',
  updating: 'is-busy',
  waiting: 'is-busy',
};

function statusBadge(displayState) {
  return el('span', {
    class: `state-badge ${BADGE_CLASS[displayState] || ''}`.trim(),
    text: STATE_TEXT[displayState] || displayState,
  });
}

// "Provider · IPv4 · vor 3 min · nächster Versuch 19:01": everything but the
// status, which stands as a badge beside the name.
function recordMeta(record, status, displayState) {
  const lead = [record.provider_name, ipVersionLabel(record.ip_version)];
  if (record.label && record.label !== record.fqdn) lead.unshift(record.fqdn);

  const tail = [relativeTime(status.last_success || status.last_attempt)];
  // A failed or waiting record is sent by itself; saying when spares the user
  // the guess whether anything is going to happen at all.
  if (displayState === 'fail' || displayState === 'waiting') tail.push(nextAttemptText(status.next_attempt));
  // What the record points at is the first thing anyone checks when a
  // name does not resolve the way they expect.
  const addresses = [status.current_ipv4, status.current_ipv6].filter(Boolean);
  if (addresses.length) tail.push(addresses.join(' · '));

  return el('div', {
    class: 'record-meta',
    text: [...lead, ...tail].filter(Boolean).join(' · '),
  });
}

function recordCount(status) {
  if (!status.records_total) return null;
  if (status.records_failed) {
    return el('span', {
      class: 'count is-bad',
      text: `${status.records_failed} von ${status.records_total} fehlerhaft`,
    });
  }
  return el('span', { class: 'count', text: String(status.records_total) });
}

function recordRow(record) {
  const status = record.status || { state: 'unset' };
  // An update just triggered for this record (manual click, or the
  // background update a fresh creation kicks off) outruns the next fetched
  // status. Show "wird aktualisiert" for that gap instead of whatever the
  // last known state was — "unset"/"noch kein Update" reads as if nothing is
  // happening at all.
  const displayState = state.pendingUpdates.has(record.id) ? 'updating' : status.state;

  // The name is the one real button of the row; its ::after stretches over
  // the whole row (styles.css), so the row opens the record while the other
  // buttons and the folds stay clickable above it, and keyboard and screen
  // reader users get an ordinary button instead of a click handler.
  const main = el('div', { class: 'record-main' }, [
    el('div', { class: 'record-name' }, [
      el('button', {
        class: 'record-open',
        text: record.display_name,
        onclick: () => openRecord(record.id),
      }),
      statusBadge(displayState),
    ]),
    recordMeta(record, status, displayState),
  ]);

  if (status.error) main.append(errorLine(status.error));

  return el('div', { class: 'record' }, [
    el('span', { class: dotClass(displayState), title: STATE_TEXT[displayState] || '' }),
    main,
    el('div', { class: 'record-actions' }, [
      el('button', {
        class: 'btn is-small',
        text: 'Aktualisieren',
        disabled: state.busy || !record.enabled,
        onclick: () => forceUpdate(record.id),
      }),
      el('span', { class: 'chev', 'aria-hidden': 'true', text: '›' }),
    ]),
  ]);
}

function ipVersionLabel(value) {
  return {
    ipv4: 'IPv4',
    ipv6: 'IPv6',
    dual_stack: 'IPv4 + IPv6',
    ipv4_or_ipv6: 'IPv4 oder IPv6',
  }[value] || value;
}

function renderDashboard() {
  const status = state.status;
  const node = el('div', {});

  // First, above everything, and not dismissible: an empty list looks exactly
  // like a fresh installation, so without this the worst case reads as the
  // most ordinary one.
  if (status.config_error) {
    node.append(el('div', { class: 'card is-alarm' }, [
      el('h3', { text: 'Die gespeicherte Konfiguration konnte nicht gelesen werden' }),
      el('p', { text: status.config_error }),
      el('p', { class: 'small muted', text:
        'Es wird nichts gespeichert und nichts aktualisiert, solange das so ist — '
        + 'die Datei bleibt unangetastet. Nach dem Reparieren die App neu starten.' }),
    ]));
  }

  node.append(addressCard(status));

  node.append(el('div', { class: 'section-head' }, [
    el('div', { class: 'section-title' }, [
      el('h2', { text: 'Einträge' }),
      recordCount(status),
    ]),
    el('div', { class: 'btn-row', style: 'margin:0' }, [
      status.records_total
        ? el('button', {
            class: 'btn is-small',
            text: 'Alle aktualisieren',
            disabled: state.busy,
            onclick: forceUpdateAll,
          })
        : null,
      el('button', {
        class: 'btn is-primary is-small',
        text: '+ Anbieter hinzufügen',
        onclick: openPicker,
      }),
    ]),
  ]));

  if (!status.records.length) {
    node.append(el('div', { class: 'card' }, [
      el('div', { class: 'empty' }, [
        el('h3', { text: 'Noch kein Eintrag' }),
        el('p', {
          text: 'Wähle deinen DDNS-Anbieter aus, trage die Zugangsdaten ein — fertig.',
        }),
        el('button', {
          class: 'btn is-primary',
          text: 'Anbieter auswählen',
          onclick: openPicker,
        }),
      ]),
    ]));
  } else {
    const card = el('div', { class: 'card is-list' });
    for (const record of status.records) card.append(recordRow(record));
    node.append(card);
  }

  show(node);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// Fetches status and drops anything from pendingUpdates that it now has a
// real answer for. The single place that reads a fetched status, so the
// ambient poll, the post-create burst poll and loadDashboard() all clear the
// optimistic flag the same way instead of three copies of the same check.
async function refreshStatus() {
  const status = await api.status();
  for (const record of status.records) {
    const attempt = record.status.last_attempt;
    if (attempt && attempt !== state.pendingUpdates.get(record.id)) {
      state.pendingUpdates.delete(record.id);
    }
  }
  state.status = status;
  return status;
}

async function loadDashboard() {
  const current = enter('dashboard');
  markTab('dashboard');
  loading();
  try {
    await refreshStatus();
    if (current()) renderDashboard();
  } catch (error) {
    if (!current()) return;
    show(el('div', { class: 'card' }, [
      el('div', { class: 'empty' }, [
        el('h3', { text: 'Die Übersicht konnte nicht geladen werden' }),
        el('p', { text: describeError(error) }),
        el('button', { class: 'btn', text: 'Erneut versuchen', onclick: loadDashboard }),
      ]),
    ]));
  }
}

// Polls faster than the ambient 30s refresh right after a record was just
// created, so "wird aktualisiert" turns into the real result within a few
// seconds instead of sitting there for up to half a minute. Gives up after
// ~30s (roughly REQUEST_TIMEOUT) — the ambient poll picks it up whenever it
// does land, pendingUpdates is only ever cleared by a real answer.
async function burstPoll(rounds = 15, everyMs = 2000) {
  for (let i = 0; i < rounds && state.pendingUpdates.size; i += 1) {
    await sleep(everyMs);
    if (state.view !== 'dashboard' || document.hidden) return;
    const current = stillHere();
    try {
      await refreshStatus();
    } catch {
      return;
    }
    if (!current()) return;
    renderDashboard();
  }
}

/* --- provider picker --------------------------------------------------- */

const CATEGORY_LABELS = {
  free_ddns: 'Kostenlos',
  commercial_ddns: 'Kommerziell',
  dns_provider: 'DNS-Anbieter',
  cloud_dns: 'Cloud-DNS',
  registrar: 'Registrar',
  german: 'Deutschsprachig',
  ipv6_focused: 'IPv6',
  dyndns2_compatible: 'DynDNS2',
  generic: 'Generisch',
};

async function openPicker() {
  const current = enter('picker');
  loading();
  try {
    const data = await api.providers(state.query, state.category);
    if (!current()) return;
    state.providers = data;
    renderPicker();
  } catch (error) {
    if (current()) toast(describeError(error), true);
  }
}

function renderPicker() {
  const data = state.providers;

  const search = el('input', {
    class: 'search',
    type: 'search',
    placeholder: `Unter ${data.total} Anbietern suchen…`,
    value: state.query,
    'aria-label': 'Anbieter suchen',
  });

  const current = stillHere();
  let debounce = null;
  search.addEventListener('input', () => {
    state.query = search.value;
    clearTimeout(debounce);
    debounce = setTimeout(async () => {
      // Opened a provider within the pause: the search is over.
      if (!current()) return;
      const asked = state.query;
      let found;
      try {
        found = await api.providers(asked, state.category);
      } catch (error) {
        if (current()) toast(describeError(error), true);
        return;
      }
      // Typed on meanwhile: the answer to that is already on its way.
      if (!current() || asked !== state.query) return;
      state.providers = found;
      renderPicker();
      // Redrawing steals focus; put it back where the user was typing.
      const field = view.querySelector('.search');
      if (field) {
        field.focus();
        field.setSelectionRange(field.value.length, field.value.length);
      }
    }, 180);
  });

  const chips = el('div', { class: 'chips' }, [
    el('button', {
      class: `chip${state.category ? '' : ' is-active'}`,
      text: 'Alle',
      onclick: () => { state.category = null; openPicker(); },
    }),
  ]);

  for (const [name, count] of Object.entries(data.categories)) {
    chips.append(el('button', {
      class: `chip${state.category === name ? ' is-active' : ''}`,
      text: `${CATEGORY_LABELS[name] || name} (${count})`,
      onclick: () => { state.category = name; openPicker(); },
    }));
  }

  const popular = data.providers.filter((provider) => provider.popular);
  const rest = data.providers.filter((provider) => !provider.popular);

  const node = el('div', {}, [
    el('button', { class: 'back', text: '← Zurück zur Übersicht', onclick: loadDashboard }),
    el('div', { class: 'card' }, [search, chips]),
  ]);

  if (popular.length) {
    node.append(el('div', { class: 'section-head' }, [el('h2', { text: 'Häufig genutzt' })]));
    node.append(providerGrid(popular));
  }

  if (rest.length) {
    node.append(el('div', { class: 'section-head' }, [
      el('h2', { text: popular.length ? 'Alle weiteren Anbieter' : 'Anbieter' }),
    ]));
    node.append(providerGrid(rest));
  }

  if (!data.providers.length) {
    node.append(el('div', { class: 'card' }, [
      el('div', { class: 'empty' }, [
        el('h3', { text: 'Kein Treffer' }),
        el('p', {
          text: 'Steht dein Anbieter nicht in der Liste, funktioniert oft '
              + '„Generisches DynDNS2“ — oder der eigene HTTP-Provider.',
        }),
      ]),
    ]));
  }

  show(node);
}

function providerGrid(providers) {
  return el('div', { class: 'provider-grid' },
    providers.map((provider) => el('button', {
      // Providers without an updater stay in the list and stay clickable.
      // Hiding them would answer "is my provider supported?" with silence,
      // and the form explains the situation better than an absence can.
      class: provider.ported === false ? 'provider provider-unported' : 'provider',
      type: 'button',
      onclick: () => openForm(provider.id),
    }, [
      monogram(provider),
      el('div', { class: 'provider-text' }, [
        el('div', { class: 'provider-name' }, [
          document.createTextNode(provider.name),
          provider.ported === false
            ? el('span', { class: 'badge', text: 'noch nicht verfügbar' })
            : null,
          provider.capabilities && !provider.capabilities.ipv6
            ? el('span', { class: 'badge', text: 'nur IPv4' })
            : null,
        ]),
        provider.description
          ? el('div', { class: 'provider-desc', text: provider.description, title: provider.description })
          : null,
      ]),
    ])));
}

/* --- provider form ----------------------------------------------------- */

async function openForm(providerId, record = null) {
  const current = enter('form');
  loading();
  try {
    const form = await api.providerForm(providerId);
    if (!current()) return;
    state.provider = providerId;
    state.form = form;
    state.record = record;
    renderForm();
  } catch (error) {
    if (!current()) return;
    toast(describeError(error), true);
    loadDashboard();
  }
}

async function openRecord(recordId) {
  const current = enter('form');
  loading();
  try {
    const record = await api.record(recordId);
    if (!current()) return;
    if (record.provider_missing) renderOrphan(record);
    else await openForm(record.provider_id, record);
  } catch (error) {
    if (!current()) return;
    toast(describeError(error), true);
    loadDashboard();
  }
}

// A record whose provider this version does not have. There is no form to
// draw, but it has to be possible to look at it and to get rid of it.
function renderOrphan(record) {
  show(el('div', {}, [
    el('button', { class: 'back', text: '← Zurück zur Übersicht', onclick: loadDashboard }),
    el('div', { class: 'section-head' }, [el('h2', { text: record.display_name })]),
    el('div', { class: 'card' }, [
      el('h3', { text: 'Anbieter nicht vorhanden' }),
      el('p', { text:
        `Diese DNSmith-Version kennt keinen Anbieter „${record.provider_id}“. `
        + `Der Eintrag für ${record.fqdn} wird deshalb nicht aktualisiert.` }),
      el('p', { class: 'small muted', text:
        'Stammt die Konfiguration aus einer neueren Version, hilft ein Update von '
        + 'DNSmith. Sonst den Eintrag löschen und mit einem anderen Anbieter neu anlegen.' }),
    ]),
    el('div', { class: 'btn-row' }, [
      el('button', { class: 'btn is-danger', text: 'Löschen', onclick: () => remove(record) }),
    ]),
  ]));
}

function renderForm() {
  const form = state.form;
  const record = state.record;
  const editing = Boolean(record);

  const domain = el('input', {
    type: 'text',
    id: 'f-domain',
    placeholder: 'example.com',
    value: record ? record.domain : '',
    disabled: editing,
    spellcheck: 'false',
  });

  const owner = el('input', {
    type: 'text',
    id: 'f-owner',
    placeholder: '@ für die Domain selbst',
    value: record ? record.owner : '@',
    disabled: editing,
    spellcheck: 'false',
  });

  const ipVersion = el('select', { id: 'f-ipversion', disabled: editing });
  for (const option of form.ip_versions) {
    ipVersion.append(el('option', { value: option.value, text: option.label }));
  }
  ipVersion.value = record ? record.ip_version : (form.ip_versions[0] || {}).value;

  const label = el('input', {
    type: 'text',
    id: 'f-label',
    placeholder: 'optional, z. B. „Zuhause“',
    value: record ? record.label : '',
  });

  const fields = buildForm(form, { existing: record });

  // Pausing a record without deleting it: the API always had "enabled",
  // the interface never offered it.
  const enabled = el('input', { type: 'checkbox', id: 'f-enabled' });
  enabled.checked = record ? record.enabled !== false : true;

  const identity = el('div', { class: 'card is-columns' }, [
    el('h3', { text: 'Adresse' }),
    el('p', { class: 'small muted', text: editing
      ? 'Anbieter, Domain und IP-Version legen die Identität des Eintrags fest und '
        + 'lassen sich nicht ändern. Für eine andere Adresse einen neuen Eintrag anlegen.'
      : 'Der Hostname, den DNSmith aktuell hält.' }),
    el('div', { class: 'field' }, [el('label', { for: 'f-domain', text: 'Domain' }), domain]),
    el('div', { class: 'field' }, [
      el('label', { for: 'f-owner', text: 'Subdomain' }),
      owner,
      el('div', { class: 'help', text:
        '„@“ bedeutet die Domain selbst, ohne Subdomain. „*“ steht für alle '
        + 'Subdomains ohne eigenen Eintrag, sofern der Anbieter das unterstützt.' }),
    ]),
    el('div', { class: 'field' }, [
      el('label', { for: 'f-ipversion', text: 'IP-Version' }),
      ipVersion,
    ]),
    el('div', { class: 'field' }, [el('label', { for: 'f-label', text: 'Bezeichnung' }), label]),
    editing
      ? el('div', { class: 'field field-check' }, [
          enabled,
          el('div', {}, [
            el('label', { for: 'f-enabled', text: 'Eintrag aktiv' }),
            el('div', { class: 'help', text:
              'Ausgeschaltet bleibt der Eintrag gespeichert, wird aber nicht mehr '
              + 'aktualisiert. Der DNS-Eintrag beim Anbieter bleibt, wie er ist.' }),
          ]),
        ])
      : null,
  ]);

  const credentials = el('div', { class: 'card' }, [
    el('h3', { text: 'Zugangsdaten' }),
    form.description ? el('p', { class: 'small muted', text: form.description }) : null,
    fields.element,
  ]);

  if (form.rate_limit && form.rate_limit.note) {
    credentials.append(el('div', { class: 'notice', text: form.rate_limit.note }));
  }
  for (const note of form.notes || []) {
    credentials.append(el('div', { class: 'notice', text: note }));
  }
  // Two different things, so two different labels. For a provider whose
  // update starts with a lookup, the check really asks the provider and
  // proves the credentials. For the rest there is nothing read-only to try,
  // and calling that "Verbindung testen" promises something it cannot do —
  // which is how a test button stops being believed.
  const testButton = el('button', {
    class: 'btn',
    text: form.live_test ? 'Zugangsdaten prüfen' : 'Angaben prüfen',
    title: form.live_test
      ? 'Fragt beim Anbieter nach: stimmen die Zugangsdaten und gibt es die Zone?'
      : 'Prüft die Eingaben. Dieser Anbieter kennt keine Abfrage, die nichts '
        + 'verändert — ob er die Zugangsdaten annimmt, zeigt das erste Update.',
    onclick: () => runTest(fields, collect(), form.live_test),
  });

  const saveButton = el('button', {
    class: 'btn is-primary',
    text: editing ? 'Änderungen speichern' : 'Eintrag anlegen',
    onclick: () => save(fields, collect()),
  });

  function collect() {
    return {
      provider_id: state.provider,
      domain: domain.value.trim(),
      owner: owner.value.trim() || '@',
      ip_version: ipVersion.value,
      label: label.value.trim(),
      auth_variant: fields.authVariant,
      values: fields.values(),
      record_id: record ? record.id : undefined,
      enabled: record ? enabled.checked : undefined,
    };
  }

  const actions = el('div', { class: 'btn-row' }, [saveButton, testButton]);

  if (editing) {
    actions.append(el('button', {
      class: 'btn is-danger',
      text: 'Löschen',
      onclick: () => remove(record),
    }));
  }

  const node = el('div', {}, [
    el('button', {
      class: 'back',
      text: editing ? '← Zurück zur Übersicht' : '← Anderen Anbieter wählen',
      onclick: editing ? loadDashboard : openPicker,
    }),
    el('div', { class: 'section-head' }, [el('h2', { text: form.name })]),
    identity,
    credentials,
    actions,
  ]);

  show(node);
  if (!editing) domain.focus();
}

async function runTest(fields, payload, liveTest) {
  state.busy = true;
  // Matches the button label/tooltip above: only a lookup-capable provider
  // actually talks to the network here, so only for those is "Verbindung"
  // the honest word for what is happening.
  toast(liveTest ? 'Verbindung wird geprüft…' : 'Angaben werden geprüft…');
  try {
    // "live" asks the server to do the most it safely can. For providers
    // whose update needs a lookup first, that is a real read at the provider;
    // for the rest it falls back to checking the form, and says so. The
    // server decides, because only it knows which kind a provider is.
    const result = await api.test({ ...payload, mode: 'live' });
    fields.showProblems(null);

    if (result.ok) {
      toast(result.message || 'Die Angaben sind vollständig.');
    } else {
      toast(result.error ? result.error.message : 'Der Test ist fehlgeschlagen.', true);
    }
  } catch (error) {
    if (error instanceof ApiError && error.fields) {
      fields.showProblems(error.fields);
      toast('Bitte die markierten Felder prüfen.', true);
    } else {
      toast(describeError(error), true);
    }
  } finally {
    state.busy = false;
  }
}

async function save(fields, payload) {
  // A double click would create the record twice, or rather be told on the
  // second try that it already exists.
  if (state.saving) return;
  state.saving = true;
  const current = stillHere();
  state.busy = true;
  try {
    if (payload.record_id) {
      const before = state.record && state.record.status
        ? state.record.status.last_attempt || null
        : null;
      const saved = await api.patchRecord(payload.record_id, {
        values: payload.values,
        label: payload.label,
        auth_variant: payload.auth_variant,
        enabled: payload.enabled,
      });
      // A changed setting is applied at once, on the server, the same way a
      // new record is (api.py::update_record). Shown as in flight until the
      // record reports an attempt newer than the one it had before.
      if (saved && saved.update_started) {
        state.pendingUpdates.set(saved.id, before);
        toast('Änderungen gespeichert — das Update läuft.');
      } else {
        toast('Änderungen gespeichert.');
      }
    } else {
      const created = await api.createRecord(payload);
      // The server already kicked off the first update in the background
      // (api.py::create_record -> _update_soon) before this call returned —
      // no second update call from here, that would just hit the provider
      // twice. This only marks it as in flight so the dashboard says so.
      state.pendingUpdates.set(created.id, null);
      toast('Eintrag angelegt — das erste Update läuft bereits.');
    }
  } catch (error) {
    if (error instanceof ApiError && error.fields) {
      fields.showProblems(error.fields);
      toast('Bitte die markierten Felder prüfen.', true);
    } else {
      toast(describeError(error), true);
    }
    return;
  } finally {
    state.busy = false;
    state.saving = false;
  }

  // Rendered only after busy is cleared. Every button reads state.busy at the
  // moment it is built, so drawing the list while the save is still marked as
  // in flight hands the user a row of dead buttons that only come back on the
  // next poll — which looks like the add-on needing a few seconds to think.
  if (current()) await loadDashboard();
  burstPoll();
}

async function remove(record) {
  const confirmed = window.confirm(
    `„${record.display_name}“ wirklich löschen?\n\n`
    + 'Der DNS-Eintrag beim Anbieter bleibt bestehen — DNSmith hält ihn nur '
    + 'nicht mehr aktuell.',
  );
  if (!confirmed) return;

  const current = stillHere();
  try {
    await api.deleteRecord(record.id);
    toast('Eintrag gelöscht.');
    if (current()) await loadDashboard();
  } catch (error) {
    toast(describeError(error), true);
  }
}

async function forceUpdate(recordId) {
  state.busy = true;
  // Marked and redrawn before the await, not after — this call blocks on the
  // real request to the provider, so without this the row just sits on
  // whatever it said before with no sign that the click did anything.
  state.pendingUpdates.set(recordId, null);
  renderDashboard();
  toast('Update wird ausgelöst…');
  try {
    const result = await api.updateRecord(recordId);
    toast(result.ok ? 'Update erfolgreich.' : 'Das Update ist fehlgeschlagen.', !result.ok);
  } catch (error) {
    toast(describeError(error), true);
  } finally {
    // Cleared BEFORE redrawing, for the reason spelled out in save(): every
    // button reads state.busy as it is built, so a list drawn while this is
    // still true comes back with every button dead until the next poll.
    state.busy = false;
    state.pendingUpdates.delete(recordId);
  }
  // The update can take as long as the provider does. Whoever opened a form
  // meanwhile keeps it; the list is fetched anew when they come back.
  if (state.view === 'dashboard') await loadDashboard();
}

async function forceUpdateAll() {
  state.busy = true;
  toast('Alle Einträge werden aktualisiert…');
  try {
    const result = await api.updateAll();
    toast(result.ok
      ? 'Alle Einträge aktualisiert.'
      : `${result.failed} von ${result.requested} Einträgen fehlgeschlagen.`, !result.ok);
  } catch (error) {
    toast(describeError(error), true);
  } finally {
    state.busy = false;
  }
  if (state.view === 'dashboard') await loadDashboard();
}

/* --- settings ---------------------------------------------------------- */

// One address family's source. Which inputs are relevant depends on the mode,
// so the irrelevant ones are hidden rather than disabled: a field that cannot
// affect anything is noise, and noise in a settings page gets filled in.
function ipSourceFields(family, source) {
  const label = family === 'v4' ? 'IPv4' : 'IPv6';
  const current = source || { mode: 'auto' };

  const mode = el('select', { id: `s-src-${family}` });
  for (const [value, text] of [
    ['auto', 'Automatisch über das Internet ermitteln'],
    ['ha_entity', 'Aus einer Home-Assistant-Entität lesen'],
    ['static', 'Feste Adresse verwenden'],
    ['disabled', `Kein ${label} verwenden`],
  ]) {
    const option = el('option', { value, text });
    if (current.mode === value) option.selected = true;
    mode.append(option);
  }

  const entity = el('input', {
    type: 'text', id: `s-entity-${family}`, value: current.entity_id || '',
    placeholder: family === 'v6' ? 'sensor.fritzbox_externe_ipv6' : 'sensor.fritzbox_externe_ip',
  });
  const value = el('input', {
    type: 'text', id: `s-value-${family}`, value: current.value || '',
    placeholder: family === 'v6' ? '2001:db8::1' : '203.0.113.7',
  });

  const entityField = el('div', { class: 'field' }, [
    el('label', { for: entity.id, text: 'Entität' }),
    entity,
    el('div', { class: 'help', text:
      'Die Entität muss als Zustand die Adresse selbst enthalten. '
      + 'Ist sie „nicht verfügbar“, lässt DNSmith den Eintrag unangetastet, '
      + 'statt ihn auf etwas Falsches zu setzen.' }),
  ]);
  const valueField = el('div', { class: 'field' }, [
    el('label', { for: value.id, text: 'Adresse' }),
    value,
  ]);

  function sync() {
    entityField.hidden = mode.value !== 'ha_entity';
    valueField.hidden = mode.value !== 'static';
  }
  mode.addEventListener('change', sync);
  sync();

  const node = el('div', { class: 'field-group' }, [
    el('div', { class: 'field' }, [
      el('label', { for: mode.id, text: `${label}-Adresse` }),
      mode,
    ]),
    entityField,
    valueField,
  ]);

  return {
    node,
    value: () => ({
      mode: mode.value,
      entity_id: mode.value === 'ha_entity' ? entity.value.trim() : null,
      value: mode.value === 'static' ? value.value.trim() : null,
    }),
  };
}

async function loadSettings() {
  const current = enter('settings');
  markTab('settings');
  loading();

  try {
    const settings = await api.settings();
    if (!current()) return;

    const poll = el('input', { type: 'text', id: 's-poll', value: settings.poll_interval });
    const cooldown = el('input', { type: 'text', id: 's-cooldown', value: settings.update_cooldown });
    const sourceV4 = ipSourceFields('v4', settings.ip_source_v4);
    const sourceV6 = ipSourceFields('v6', settings.ip_source_v6);

    // One save button for both cards below: a value changed in one and left
    // unsaved must not be silently dropped by saving the other.
    const saveSettings = async () => {
      try {
        await api.saveSettings({
          poll_interval: poll.value.trim(),
          update_cooldown: cooldown.value.trim(),
          ip_source_v4: sourceV4.value(),
          ip_source_v6: sourceV6.value(),
        });
        toast('Einstellungen gespeichert.');
      } catch (error) {
        toast(describeError(error), true);
      }
    };

    const node = el('div', {}, [
      el('div', { class: 'card is-columns' }, [
        el('h3', { text: 'Aktualisierung' }),
        el('div', { class: 'field' }, [
          el('label', { for: 's-poll', text: 'Prüfintervall' }),
          poll,
          el('div', { class: 'help', text:
            'Wie oft DNSmith die öffentliche IP prüft. Angabe wie 5m oder 1h. '
            + 'Ein Update beim Anbieter erfolgt nur, wenn sich die Adresse '
            + 'tatsächlich geändert hat.' }),
        ]),
        el('div', { class: 'field' }, [
          el('label', { for: 's-cooldown', text: 'Mindestabstand zwischen Updates' }),
          cooldown,
          el('div', { class: 'help', text:
            'Schützt vor Sperren durch den Anbieter, wenn die IP häufig wechselt.' }),
        ]),
      ]),
      el('div', { class: 'card is-columns' }, [
        el('h3', { text: 'Woher die IP-Adressen kommen' }),
        el('p', { class: 'small muted', text:
          'Normalerweise ermittelt DNSmith die Adressen selbst über das Internet. '
          + 'Hat der Container keine IPv6-Route (bei DS-Lite-Anschlüssen der '
          + 'Normalfall), kennt Home Assistant die externe Adresse trotzdem oft '
          + 'schon, etwa über die Router-Integration.' }),
        sourceV4.node,
        sourceV6.node,
      ]),
      // The card below has no top margin of its own, and a button row only
      // spaces itself from what is above it.
      el('div', { class: 'btn-row', style: 'margin-bottom: var(--gap)' }, [
        el('button', { class: 'btn is-primary is-small', text: 'Einstellungen speichern', onclick: saveSettings }),
      ]),
      el('div', { class: 'card' }, [
        el('h3', { text: 'Sicherung' }),
        el('p', { class: 'small muted', text:
          'Der Export enthält standardmäßig keine Zugangsdaten. Eine Sicherung mit '
          + 'Zugangsdaten ist im Klartext lesbar — behandle sie wie ein Passwort.' }),
        el('div', { class: 'btn-row' }, [
          el('a', { class: 'btn is-small', href: api.exportUrl(false), download: 'dnsmith-backup.json',
                    text: 'Ohne Zugangsdaten exportieren' }),
          el('a', { class: 'btn is-small', href: api.exportUrl(true), download: 'dnsmith-backup-full.json',
                    text: 'Mit Zugangsdaten exportieren' }),
        ]),
      ]),
    ]);

    show(node);
  } catch (error) {
    if (current()) toast(describeError(error), true);
  }
}

/* --- boot -------------------------------------------------------------- */

function markTab(name) {
  for (const tab of document.querySelectorAll('.tab')) {
    tab.classList.toggle('is-active', tab.dataset.view === name);
  }
}

document.getElementById('tabs').addEventListener('click', (event) => {
  const tab = event.target.closest('.tab');
  if (!tab) return;
  if (tab.dataset.view === 'settings') loadSettings();
  else loadDashboard();
});

loadDashboard();

// A slow refresh keeps the dashboard honest without hammering the server.
// Only while the tab is visible and nothing is mid-flight.
setInterval(() => {
  if (state.view === 'dashboard' && !state.busy && !document.hidden) {
    const current = stillHere();
    refreshStatus()
      .then(() => { if (current()) renderDashboard(); })
      .catch(() => { /* a transient failure must not replace the view */ });
  }
}, 30000);
