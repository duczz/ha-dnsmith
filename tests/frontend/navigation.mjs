// Runs the real app.js against a minimal stand-in for the DOM and a hub whose
// answers can be held back, and prints one JSON object with what was on the
// screen. Called by tests/test_frontend.py with a directory that holds a copy
// of the assets.
import { pathToFileURL } from 'node:url';

const assets = process.argv[2];

class Node {
  constructor(tag) {
    Object.assign(this, {
      tag, children: [], dataset: {}, style: {}, listeners: {}, value: '', textContent: '',
      classList: { add() {}, remove() {}, toggle() {} },
    });
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this[key] = value; }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return this; }
  focus() {}
  remove() {}
  setSelectionRange() {}
  all() { return [this, ...this.children.flatMap((child) => (child.all ? child.all() : []))]; }
}

const byId = {};
globalThis.document = {
  baseURI: 'http://hub/',
  hidden: false,
  getElementById: (id) => { byId[id] ??= new Node(id); return byId[id]; },
  createElement: (tag) => new Node(tag),
  createTextNode: (text) => Object.assign(new Node('#text'), { textContent: text }),
  querySelectorAll: () => [],
};
globalThis.window = { confirm: () => true };
let ambientPoll;
globalThis.setInterval = (handler) => { ambientPoll = handler; };

const record = {
  id: 'a', provider_id: 'p', display_name: 'KNOWN', fqdn: 'home.example.com', enabled: true,
  domain: 'example.com', owner: 'home', ip_version: 'ipv4', fields: {}, secrets: {},
  status: { state: 'success', last_attempt: 'x' },
};
const orphan = { ...record, id: 'b', provider_id: 'gone', display_name: 'ORPHAN', provider_missing: true };
const provider = { id: 'p', name: 'PROVIDER', capabilities: { ipv6: true } };
const form = { name: 'FORM', fields: [], ip_versions: [{ value: 'ipv4', label: 'IPv4' }], notes: [] };

const held = {};     // name -> promise the answer waits for
const requests = [];
globalThis.fetch = async (target, { method }) => {
  const path = String(target).replace('http://hub/api/v1/', '');
  requests.push(`${method} ${path}`);
  let name = 'other';
  let body = {};
  if (path === 'status') {
    name = 'status';
    body = { public_ip: {}, records_total: 2, records_failed: 0, records: [record, orphan] };
  } else if (path.endsWith('/update-all')) { name = 'all'; body = { ok: true }; }
  else if (path.endsWith('/update')) { name = 'update'; body = { ok: true }; }
  else if (method === 'POST') { name = 'create'; body = { ...record, id: 'new' }; }
  else if (path === 'records/a') { name = 'record'; body = record; }
  else if (path === 'records/b') body = orphan;
  else if (path.startsWith('providers/')) { name = 'form'; body = form; }
  else if (path.startsWith('providers')) {
    name = 'search';
    body = { providers: [provider], categories: {}, total: 1 };
  } else if (path === 'settings') {
    name = 'settings';
    body = { poll_interval: '5m', update_cooldown: '5m' };
  }
  if (held[name]) await held[name];
  if (method === 'DELETE') return { ok: true, status: 204 };
  return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body };
};

const pause = (ms = 15) => new Promise((resolve) => { setTimeout(resolve, ms); });
function hold(name) {
  let release;
  held[name] = new Promise((resolve) => { release = resolve; });
  return async () => { delete held[name]; release(); await pause(); };
}
const nodes = () => byId.view.all();
const find = (text) => nodes().find((node) => node.textContent === text && node.listeners.click);
const click = async (text) => { find(text)?.listeners.click(); await pause(); };
const tab = async (name) => {
  byId.tabs.listeners.click({ target: Object.assign(new Node('a'), { dataset: { view: name } }) });
  await pause();
};
function screen() {
  const texts = nodes().map((node) => node.textContent);
  for (const [text, name] of [
    ['FORM', 'form'], ['Anbieter nicht vorhanden', 'orphan'], ['Sicherung', 'settings'],
    ['Einträge', 'dashboard'], ['PROVIDER', 'picker'],
  ]) if (texts.includes(text)) return name;
  return 'loading';
}

const seen = {};
await import(pathToFileURL(`${assets}/app.js`));
await pause();
seen.start = screen();

// The 30-second refresh is under way when a record is opened.
let release = hold('status');
ambientPoll();
await click('KNOWN');
await release();
seen.poll_answer_after_opening_a_form = screen();

// A manual update is still running when a record is opened.
await tab('dashboard');
release = hold('update');
await click('Aktualisieren');
await click('KNOWN');
await release();
seen.update_finished_while_a_form_is_open = screen();

// The same for all records at once.
await tab('dashboard');
release = hold('all');
await click('Alle aktualisieren');
await click('KNOWN');
await release();
seen.update_all_finished_while_a_form_is_open = screen();

// A record is still loading when the user goes to the settings.
await tab('dashboard');
release = hold('record');
await click('KNOWN');
await tab('settings');
await release();
seen.record_answer_after_leaving = screen();

// The settings are still loading when the user goes back.
release = hold('settings');
await tab('settings');
await tab('dashboard');
await release();
seen.settings_answer_after_leaving = screen();

// The form is still loading when the user goes to the settings.
await tab('dashboard');
release = hold('form');
await click('KNOWN');
await tab('settings');
await release();
seen.form_answer_after_leaving = screen();

// A search is still running when a provider is chosen.
await tab('dashboard');
await click('+ Anbieter hinzufügen');
release = hold('search');
const search = nodes().find((node) => node.type === 'search');
search.value = 'abc';
search.listeners.input();
await pause(230);
nodes().find((node) => node.tag === 'button' && node.children.length && node.listeners.click)
  .listeners.click();
await pause();
await release();
seen.search_answer_after_choosing = screen();

// Two clicks on "create".
release = hold('create');
find('Eintrag anlegen')?.listeners.click();
find('Eintrag anlegen')?.listeners.click();
await release();
await pause();
seen.create_requests = requests.filter((line) => line === 'POST records').length;
seen.after_create = screen();

// A record whose provider is not in the catalogue.
await click('ORPHAN');
seen.orphan = screen();
await click('Löschen');
seen.orphan_deleted = requests.includes('DELETE records/b');

// A change waits for the cooldown to run out.
record.status = {
  state: 'waiting', last_attempt: 'x', next_attempt: new Date(Date.now() + 6e5).toISOString(),
};
await tab('dashboard');
seen.waiting = nodes().map((node) => node.textContent).join(' ');

// A field where "empty" is an answer, on a record that never stored it.
const { buildForm } = await import(pathToFileURL(`${assets}/forms.js`));
const field = (id, allowEmpty) => ({
  id, type: 'text', label: id, default: 'myip', allow_empty: allowEmpty,
});
const fields = [field('open', true), field('plain', false), field('stored', true)];
seen.form_values = buildForm({ fields }, { existing: { fields: { stored: '' } } }).values();

console.log(JSON.stringify(seen));
process.exit(0);
