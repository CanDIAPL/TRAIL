/* Minimal DOM/event fixture for controller contracts. It does not assert browser layout. */
const kebab = name => name.replace(/[A-Z]/g, char => '-' + char.toLowerCase());
const camel = name => name.replace(/-([a-z])/g, (_, char) => char.toUpperCase());
const decode = value => value.replaceAll('&quot;', '"').replaceAll('&#39;', "'").replaceAll('&amp;', '&').replaceAll('&lt;', '<').replaceAll('&gt;', '>');

export class FixtureElement {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase(); this.ownerDocument = doc; this.children = []; this.parentElement = null; this.attributes = new Map(); this.listeners = new Map(); this.dataset = {};
    this.style = {setProperty(name, value) {this[name] = value;}};
    this.className = ''; this._text = ''; this._value = undefined; this.hidden = false; this.disabled = false; this.open = false; this.checked = false; this.clientWidth = 850; this.clientHeight = 520;
    this.classList = {
      contains: value => this.className.split(/\s+/).includes(value),
      add: (...values) => {this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...values])].join(' ');},
      remove: (...values) => {this.className = this.className.split(/\s+/).filter(value => !values.includes(value)).join(' ');},
      toggle: (value, force) => {const enabled = force ?? !this.classList.contains(value); enabled ? this.classList.add(value) : this.classList.remove(value); return enabled;},
    };
  }
  get id() {return this.attributes.get('id') || '';}
  set id(value) {this.attributes.set('id', value);}
  get value() {return this._value ?? (this.tagName === 'SELECT' ? this.children.find(child => child.tagName === 'OPTION')?.value || '' : '');}
  set value(value) {this._value = String(value);}
  get textContent() {return this._text + this.children.map(child => child.textContent).join('');}
  set textContent(value) {this._text = String(value); this.children = [];}
  get firstChild() {return this.children[0] || null;}
  setAttribute(name, value) {
    value = String(value); this.attributes.set(name, value);
    if (name === 'class') this.className = value;
    if (name.startsWith('data-')) this.dataset[camel(name.slice(5))] = value;
    if (name === 'value') this.value = value;
    if (['hidden','disabled','open','required'].includes(name)) this[name] = true;
    if (['href','target','type','title'].includes(name)) this[name] = value;
  }
  getAttribute(name) {
    if (name === 'class') return this.className;
    if (name.startsWith('data-')) return this.dataset[camel(name.slice(5))] ?? null;
    return this.attributes.get(name) ?? null;
  }
  hasAttribute(name) {return this.getAttribute(name) !== null;}
  removeAttribute(name) {this.attributes.delete(name); if (['hidden','disabled','open','required'].includes(name)) this[name] = false;}
  toggleAttribute(name, force) {const enabled = force ?? !this.hasAttribute(name); enabled ? this.setAttribute(name, '') : this.removeAttribute(name); return enabled;}
  append(...nodes) {for (const node of nodes) {if (typeof node === 'string') {const text = new FixtureElement('#text', this.ownerDocument); text.textContent = node; this.append(text); continue;} node.remove(); node.parentElement = this; this.children.push(node);}}
  appendChild(node) {this.append(node); return node;}
  insertBefore(node, before) {
    if (node === before) return node;
    if (before !== null && before.parentElement !== this) throw new Error('Reference node is not a child');
    node.remove(); const index = before === null ? this.children.length : this.children.indexOf(before);
    node.parentElement = this; this.children.splice(index, 0, node); return node;
  }
  replaceChildren(...nodes) {for (const child of this.children) child.parentElement = null; this.children = []; this._text = ''; this.append(...nodes);}
  replaceWith(node) {if (!this.parentElement) return; const parent = this.parentElement, index = parent.children.indexOf(this); this.parentElement = null; node.parentElement = parent; parent.children[index] = node;}
  remove() {if (this.parentElement) {const parent = this.parentElement; parent.children = parent.children.filter(node => node !== this); this.parentElement = null;}}
  contains(node) {return node === this || this.children.some(child => child.contains(node));}
  addEventListener(name, callback) {if (!this.listeners.has(name)) this.listeners.set(name, new Set()); this.listeners.get(name).add(callback);}
  removeEventListener(name, callback) {this.listeners.get(name)?.delete(callback);}
  dispatch(name, values = {}) {
    const event = {type: name, target: this, currentTarget: this, button: 0, detail: 1, defaultPrevented: false, preventDefault() {this.defaultPrevented = true;}, stopPropagation() {}, ...values};
    for (const callback of [...(this.listeners.get(name) || [])]) callback(event);
    return event;
  }
  click() {if (!this.disabled) this.dispatch('click');}
  focus() {const previous = this.ownerDocument.activeElement; this.ownerDocument.activeElement = this; previous?.dispatch('focusout', {relatedTarget: this});}
  showModal() {this.open = true;}
  close() {this.open = false;}
  setPointerCapture() {}
  matches(selector) {
    selector = selector.trim();
    const attrs = [...selector.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)];
    let base = selector.replace(/\[[^\]]+\]/g, '');
    const id = /#([\w-]+)/.exec(base)?.[1], classes = [...base.matchAll(/\.([\w-]+)/g)].map(match => match[1]);
    base = base.replace(/[#.][\w-]+/g, '');
    if (base && base !== '*' && this.tagName !== base.toUpperCase()) return false;
    if (id && this.id !== id || classes.some(name => !this.classList.contains(name))) return false;
    return attrs.every(([, name, value]) => value === undefined ? this.hasAttribute(name) : this.getAttribute(name) === value);
  }
  closest(selector) {for (let node = this; node; node = node.parentElement) if (node.matches(selector)) return node; return null;}
  querySelectorAll(selectors) {
    const parts = selectors.split(',').map(value => value.trim().split(/\s+/));
    const result = [];
    const matches = node => parts.some(path => {
      if (!node.matches(path.at(-1))) return false;
      let ancestor = node.parentElement;
      for (let index = path.length - 2; index >= 0; index--) {
        while (ancestor && !ancestor.matches(path[index])) ancestor = ancestor.parentElement;
        if (!ancestor) return false;
        ancestor = ancestor.parentElement;
      }
      return true;
    });
    function visit(node) {for (const child of node.children) {if (matches(child)) result.push(child); visit(child);}}
    visit(this); return result;
  }
  querySelector(selector) {return this.querySelectorAll(selector)[0] || null;}
  getBoundingClientRect() {
    let x = 0, y = 0, width = this.clientWidth, height = this.clientHeight;
    const node = this.closest('.graph-node');
    if (node) {
      const match = /translate\(([\d.]+)px, ([\d.]+)px\)/.exec(node.style.transform || '');
      if (match) {x = Number(match[1]); y = Number(match[2]);}
      width = 238; height = 130;
      const groups = column => column?.children.filter(group => group.classList.contains('port-group')) || [];
      const panel = group => group.querySelector('.node-field-tree');
      const metric = group => 44 + (panel(group) ? 30 + panel(group).querySelectorAll('.output-tree-row').length * 32 + panel(group).querySelectorAll('.field-add,.field-more').length * 27 : 0);
      const columns = node.querySelectorAll('.port-column');
      height += Math.max(0, ...columns.map(column => groups(column).reduce((sum, group) => sum + metric(group), 0)));
      if (this.classList.contains('port-dot')) {
        x += this.dataset.direction === 'output' ? 238 : 0;
        const group = this.closest('.port-group'), row = this.closest('.output-tree-row');
        y += 78 + groups(group?.parentElement).slice(0, groups(group?.parentElement).indexOf(group)).reduce((sum, before) => sum + metric(before), 0);
        if (row) y += 35 + panel(group).querySelectorAll('.output-tree-row').indexOf(row) * 32;
        width = height = 13;
      }
    }
    return {x, y, left: x, top: y, right: x + width, bottom: y + height, width, height};
  }
}

export function fixtureDocument(html) {
  const doc = new FixtureElement('#document', null); doc.ownerDocument = doc; doc.hidden = false; doc.activeElement = null;
  doc.createElement = tag => new FixtureElement(tag, doc); doc.createElementNS = (_, tag) => doc.createElement(tag);
  doc.getElementById = id => doc.querySelector('#' + id); doc.elementFromPoint = () => doc.pointTarget || null;
  const stack = [doc], voids = new Set(['meta','link','input','img','br','hr']);
  for (const token of html.match(/<!--[\s\S]*?-->|<![^>]*>|<[^>]+>|[^<]+/g) || []) {
    if (token.startsWith('<!')) continue;
    if (token.startsWith('</')) {stack.pop(); continue;}
    if (token.startsWith('<')) {
      const tag = /^<([\w-]+)/.exec(token)?.[1]; if (!tag) continue;
      const element = doc.createElement(tag), attrs = token.slice(tag.length + 1, -1);
      for (const match of attrs.matchAll(/([\w:-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) element.setAttribute(match[1], decode(match[2] ?? match[3] ?? match[4] ?? ''));
      stack.at(-1).append(element); if (!voids.has(tag) && !token.endsWith('/>')) stack.push(element);
    } else if (token.trim()) {const text = doc.createElement('#text'); text.textContent = decode(token); stack.at(-1).append(text);}
  }
  doc.documentElement = doc.querySelector('html'); doc.body = doc.querySelector('body'); return doc;
}

export function fixtureRuntime(html, fetcher) {
  const doc = fixtureDocument(html), frames = new Map(), timers = new Map(), intervals = new Map(); let counter = 0;
  const browser = new FixtureElement('#window', doc);
  browser.innerWidth = 1440; browser.innerHeight = 900; browser.document = doc;
  browser.location = {href: 'https://portal.invalid/launch/trail/', origin: 'https://portal.invalid', assign(value) {this.href = value;}};
  browser.localStorage = {getItem: () => 'off'}; browser.matchMedia = () => ({matches: true, addEventListener() {}});
  browser.crypto = {randomUUID: () => '12345678-1234-4234-8234-123456789abc'};
  browser.open = () => ({opener: {}, location: {replace() {}}, close() {}});
  browser.requestAnimationFrame = callback => {const id = ++counter; frames.set(id, callback); return id;};
  browser.setTimeout = (callback, delay) => {const id = ++counter; timers.set(id, {callback, delay}); return id;};
  const values = {document: doc, window: browser, fetch: fetcher, requestAnimationFrame: browser.requestAnimationFrame, cancelAnimationFrame: id => frames.delete(id), setTimeout: browser.setTimeout, clearTimeout: id => timers.delete(id), setInterval: (callback, delay) => {const id = ++counter; intervals.set(id, {callback, delay}); return id;}, clearInterval: id => intervals.delete(id)};
  const previous = new Map(Object.keys(values).map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  for (const [key, value] of Object.entries(values)) Object.defineProperty(globalThis, key, {value, writable: true, configurable: true});
  async function settle() {for (let index = 0; index < 8; index++) await Promise.resolve();}
  function paint() {for (let count = 0; frames.size && count < 8; count++) {const current = [...frames.values()]; frames.clear(); for (const callback of current) callback();}}
  return {
    doc, browser, intervals, settle, paint,
    async timers(maximum = 500) {const current = [...timers.entries()].filter(([, value]) => value.delay <= maximum); for (const [id, value] of current) {timers.delete(id); value.callback();} await settle(); paint();},
    restore() {for (const [key, descriptor] of previous) descriptor ? Object.defineProperty(globalThis, key, descriptor) : delete globalThis[key];},
  };
}
