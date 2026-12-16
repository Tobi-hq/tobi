#!/usr/bin/env node
/**
 * Deterministic Node + React 18 frontend benchmark harness for Tobi Desktop.
 *
 * Bundles real TypeScript/TSX modules from `apps/desktop/src/` via `esbuild`,
 * mounts React components in a lightweight DOM shim with `react-dom/client`,
 * and measures 6 real frontend hot paths apples-to-apples (Before vs After):
 *   1. Stream Event Reduction & Grouping (1,000 item.delta on 500-row thread)
 *   2. Streaming Markdown Incremental Parse (60KB doc across 500 deltas)
 *   3. Long Thread Timeline Render / DOM Node Cost (1,000-row StreamView)
 *   4. Large Diff & ANSI Parsing (8,000-line unified diff + 100KB ANSI log)
 *   5. Startup Initial Bundle & Eager Font/CSS Payload (`npm run build`)
 *   6. Per-Token Re-render Scope / Cost (200 token updates on 400-row App)
 */

import { execSync } from 'node:child_process';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const DESKTOP_ROOT = path.resolve(__dirname, '..');
const SRC_ROOT = path.join(DESKTOP_ROOT, 'src');
const DEFAULT_SCRATCH = path.join(os.tmpdir(), 'tobi-desktop-perf-bench');

const require = createRequire(path.join(DESKTOP_ROOT, 'package.json'));
const esbuild = require('esbuild');
const YAML = require('yaml');
const React = require('react');
const ReactDOM = require('react-dom');
const ReactDOMClient = require('react-dom/client');
const JsxRuntime = require('react/jsx-runtime');

// ---------------------------------------------------------------------------
// CLI parsing
// ---------------------------------------------------------------------------

function parseArgs(argv) {
  const opts = {
    phase: 'baseline',
    out: null,
    skipBuild: false,
    only: null,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--phase' && argv[i + 1]) {
      opts.phase = argv[++i];
    } else if (a === '--out' && argv[i + 1]) {
      opts.out = argv[++i];
    } else if (a === '--skip-build') {
      opts.skipBuild = true;
    } else if (a === '--only' && argv[i + 1]) {
      opts.only = new Set(argv[++i].split(',').map((s) => s.trim()));
    }
  }
  if (!opts.out) {
    const file = opts.only
      ? `perf-partial-${opts.phase}.json`
      : opts.phase === 'after'
        ? 'perf-after.json'
        : 'perf-baseline.json';
    opts.out = path.join(DEFAULT_SCRATCH, file);
  }
  return opts;
}

// ---------------------------------------------------------------------------
// Deterministic pseudo-random / synthetic workload builders
// ---------------------------------------------------------------------------

function buildStreamRowsEvents(rowCount, threadId = 'th-bench') {
  const events = [];
  let seq = 1;
  let currentRows = 0;
  let turnIdx = 0;
  const baseTs = Date.parse('2026-12-15T10:00:00Z');

  while (currentRows < rowCount - 2) {
    turnIdx += 1;
    const turnId = `turn-${turnIdx}`;
    const ts = new Date(baseTs + turnIdx * 60_000).toISOString();
    events.push({
      thread_id: threadId,
      seq_id: seq++,
      event: 'turn.started',
      timestamp: ts,
      payload: {
        turn_id: turnId,
        prompt: `Inspect module ${turnIdx} and update implementation details for step ${turnIdx}.`,
        step: turnIdx,
      },
    });
    currentRows += 1;
    if (currentRows >= rowCount - 2) break;

    if (turnIdx % 2 === 1 && currentRows < rowCount - 3) {
      const toolId = `tool-${turnIdx}`;
      events.push({
        thread_id: threadId,
        seq_id: seq++,
        event: 'item.completed',
        payload: {
          turn_id: turnId,
          item_id: toolId,
          kind: 'tool_call',
          tool_name: 'read_file',
          arguments: { path: `src/module_${turnIdx}.ts` },
          stdout: `Read 120 lines from src/module_${turnIdx}.ts`,
          exit_code: 0,
          ok: true,
        },
      });
      currentRows += 1;
    }

    const msgId = `msg-${turnIdx}`;
    events.push({
      thread_id: threadId,
      seq_id: seq++,
      event: 'item.completed',
      payload: {
        turn_id: turnId,
        item_id: msgId,
        kind: 'assistant_message',
        text: `Completed step **${turnIdx}**: verified \`src/module_${turnIdx}.ts\` with [spec](docs/spec_${turnIdx}.md) and ran unit checks cleanly.`,
      },
    });
    currentRows += 1;
  }

  // Final active turn with an active streaming assistant item
  const activeTurnId = 'turn-active';
  events.push({
    thread_id: threadId,
    seq_id: seq++,
    event: 'turn.started',
    timestamp: new Date(baseTs + (turnIdx + 1) * 60_000).toISOString(),
    payload: {
      turn_id: activeTurnId,
      prompt: 'Stream the detailed architecture summary and verification plan.',
      step: turnIdx + 1,
    },
  });
  events.push({
    thread_id: threadId,
    seq_id: seq++,
    event: 'item.started',
    payload: {
      turn_id: activeTurnId,
      item_id: 'item-stream-active',
      kind: 'assistant_message',
      text: 'Starting summary: ',
    },
  });

  return { events, nextSeq: seq, activeTurnId, activeItemId: 'item-stream-active' };
}

function buildDeltaEvents(count, startSeq, threadId = 'th-bench', turnId = 'turn-active', itemId = 'item-stream-active') {
  const tokens = [
    'analyzing ',
    '**core** ',
    'pipeline ',
    '`stream.ts` ',
    'latency, ',
    'checking ',
    'render ',
    'boundaries ',
    'and ',
    'cache ',
    'hits.\n',
  ];
  const out = [];
  for (let i = 0; i < count; i += 1) {
    out.push({
      thread_id: threadId,
      seq_id: startSeq + i,
      event: 'item.delta',
      payload: {
        turn_id: turnId,
        item_id: itemId,
        kind: 'assistant_message',
        delta: { text: tokens[i % tokens.length] },
      },
    });
  }
  return out;
}

function buildLargeMarkdownDoc(targetBytes = 60 * 1024) {
  const chunks = [];
  let len = 0;
  let section = 1;
  while (len < targetBytes) {
    const block = [
      `## Section ${section}: Context Engine & Renderer Throughput`,
      '',
      `This paragraph explains **incremental parsing** with *nested emphasis*, \`inline_code_${section}()\`, ~~legacy~~ markers, and [reference ${section}](https://example.com/docs/item_(${section})).`,
      '',
      `- First bullet for section ${section} with **bold key** and \`token_${section}\``,
      `- Second bullet checking [local link](src/renderer/state/stream.ts) and https://example.com/path/${section}`,
      `  - Nested sub-item for **depth check** in section ${section}`,
      '',
      `| Metric | Baseline ${section} | Target |`,
      `| :--- | ---: | :---: |`,
      `| Parse time | ${section * 12} ms | < 1 ms |`,
      `| DOM nodes | ${section * 40} | <= 80 |`,
      '',
      '```ts',
      `export function step_${section}(input: string): number {`,
      `  // deterministic sample code block #${section}`,
      `  return input.length + ${section};`,
      `}`,
      '```',
      '',
    ].join('\n');
    chunks.push(block);
    len += block.length;
    section += 1;
  }
  return chunks.join('\n').slice(0, targetBytes);
}

function buildUnifiedDiff(targetLines = 8000) {
  const lines = [];
  let fileIdx = 1;
  while (lines.length < targetLines) {
    const filePath = `src/renderer/components/module_${fileIdx}.tsx`;
    lines.push(`diff --git a/${filePath} b/${filePath}`);
    lines.push(`index 1234567..89abcdef 100644`);
    lines.push(`--- a/${filePath}`);
    lines.push(`+++ b/${filePath}`);
    let oldLine = 10;
    let newLine = 10;
    for (let h = 0; h < 4 && lines.length < targetLines; h += 1) {
      lines.push(`@@ -${oldLine},20 +${newLine},22 @@ export function renderBlock_${h}(props: BlockProps) {`);
      for (let k = 0; k < 5 && lines.length < targetLines; k += 1) {
        lines.push(`   const item_${k} = props.items[${k}] ?? null;`);
        oldLine += 1;
        newLine += 1;
      }
      for (let k = 0; k < 4 && lines.length < targetLines; k += 1) {
        lines.push(`-  const legacyValue_${k} = computeSlowScore(item_${k}, props.mode, ${k});`);
        oldLine += 1;
      }
      for (let k = 0; k < 5 && lines.length < targetLines; k += 1) {
        lines.push(`+  const fastValue_${k} = computeCachedScore(item_${k}, props.mode, ${k + 1});`);
        newLine += 1;
      }
      for (let k = 0; k < 4 && lines.length < targetLines; k += 1) {
        lines.push(`   return finalizeRender(item_${k}, ${k});`);
        oldLine += 1;
        newLine += 1;
      }
    }
    fileIdx += 1;
  }
  return lines.slice(0, targetLines).join('\n');
}

function buildAnsiLog(targetBytes = 100 * 1024) {
  const chunks = [];
  let len = 0;
  let line = 1;
  while (len < targetBytes) {
    const entry =
      line % 4 === 0
        ? `\x1b[32mPASS\x1b[0m \x1b[1msuite_${line}\x1b[0m (${(line % 50) + 1}ms) - \x1b[36mverified\x1b[0m\n`
        : line % 15 === 0
          ? `\x1b[33mWARN\x1b[0m line ${line}: slow path detected in \x1b[38;5;141mworker_${line % 8}\x1b[0m\n`
          : `[12:00:${String(line % 60).padStart(2, '0')}] INFO processing step=${line} status=ok cache=warm bytes=4096\n`;
    chunks.push(entry);
    len += entry.length;
    line += 1;
  }
  return chunks.join('').slice(0, targetBytes);
}

// ---------------------------------------------------------------------------
// Lightweight DOM Shim for React 18 createRoot + virtualization in Node
// ---------------------------------------------------------------------------

function installDomShim() {
  const domStats = {
    createdElements: 0,
    mutations: 0,
  };
  const rafQueue = new Map();
  let nextRafId = 1;
  let rafMode = 'auto'; // 'auto' | 'manual'
  const resizeObservers = new Set();

  class FakeEvent {
    constructor(type, init = {}) {
      this.type = type;
      this.bubbles = Boolean(init.bubbles);
      this.cancelable = Boolean(init.cancelable);
      this.defaultPrevented = false;
      this.target = null;
      this.currentTarget = null;
      this.clientX = init.clientX ?? 0;
      this.clientY = init.clientY ?? 0;
      this.button = init.button ?? 0;
      this.key = init.key ?? '';
      this.ctrlKey = Boolean(init.ctrlKey);
      this.metaKey = Boolean(init.metaKey);
      this.altKey = Boolean(init.altKey);
      this.shiftKey = Boolean(init.shiftKey);
    }
    preventDefault() {
      this.defaultPrevented = true;
    }
    stopPropagation() {}
  }

  class FakeClassList {
    constructor(el) {
      this.el = el;
    }
    _tokens() {
      return String(this.el.className || '')
        .split(/\s+/)
        .filter(Boolean);
    }
    add(...cls) {
      const set = new Set(this._tokens());
      for (const c of cls) set.add(c);
      this.el.className = Array.from(set).join(' ');
    }
    remove(...cls) {
      const drop = new Set(cls);
      this.el.className = this._tokens()
        .filter((t) => !drop.has(t))
        .join(' ');
    }
    contains(c) {
      return this._tokens().includes(c);
    }
    toggle(c, force) {
      const has = this.contains(c);
      const next = force !== undefined ? Boolean(force) : !has;
      if (next) this.add(c);
      else this.remove(c);
      return next;
    }
  }

  class FakeNode {
    constructor(nodeType, nodeName) {
      this.nodeType = nodeType;
      this.nodeName = nodeName;
      this.parentNode = null;
      this.childNodes = [];
      this.ownerDocument = null;
      this._listeners = new Map();
    }
    get parentElement() {
      return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null;
    }
    get firstChild() {
      return this.childNodes[0] ?? null;
    }
    get lastChild() {
      return this.childNodes[this.childNodes.length - 1] ?? null;
    }
    get nextSibling() {
      if (!this.parentNode) return null;
      const arr = this.parentNode.childNodes;
      const idx = arr.indexOf(this);
      return idx >= 0 && idx + 1 < arr.length ? arr[idx + 1] : null;
    }
    get previousSibling() {
      if (!this.parentNode) return null;
      const arr = this.parentNode.childNodes;
      const idx = arr.indexOf(this);
      return idx > 0 ? arr[idx - 1] : null;
    }
    appendChild(child) {
      return this.insertBefore(child, null);
    }
    insertBefore(newNode, refNode) {
      domStats.mutations += 1;
      if (newNode.nodeType === 11) {
        const fragChildren = newNode.childNodes.slice();
        for (const c of fragChildren) {
          this.insertBefore(c, refNode);
        }
        return newNode;
      }
      if (newNode.parentNode) {
        newNode.parentNode.removeChild(newNode);
      }
      newNode.parentNode = this;
      newNode.ownerDocument = this.ownerDocument ?? fakeDoc;
      if (!refNode) {
        this.childNodes.push(newNode);
      } else {
        const idx = this.childNodes.indexOf(refNode);
        if (idx >= 0) this.childNodes.splice(idx, 0, newNode);
        else this.childNodes.push(newNode);
      }
      return newNode;
    }
    removeChild(child) {
      domStats.mutations += 1;
      const idx = this.childNodes.indexOf(child);
      if (idx >= 0) {
        this.childNodes.splice(idx, 1);
        child.parentNode = null;
      }
      return child;
    }
    replaceChild(newChild, oldChild) {
      this.insertBefore(newChild, oldChild);
      return this.removeChild(oldChild);
    }
    remove() {
      if (this.parentNode) this.parentNode.removeChild(this);
    }
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    dispatchEvent(evt) {
      evt.target = evt.target ?? this;
      let cur = this;
      while (cur) {
        evt.currentTarget = cur;
        const set = cur._listeners.get(evt.type);
        if (set) {
          for (const fn of Array.from(set)) {
            fn.call(cur, evt);
          }
        }
        if (!evt.bubbles) break;
        cur = cur.parentNode;
      }
      return !evt.defaultPrevented;
    }
    get textContent() {
      if (this.nodeType === 3 || this.nodeType === 8) return this._text ?? '';
      let out = '';
      for (const c of this.childNodes) {
        if (c.nodeType !== 8) out += c.textContent;
      }
      return out;
    }
    set textContent(v) {
      domStats.mutations += 1;
      if (this.nodeType === 3 || this.nodeType === 8) {
        this._text = String(v ?? '');
        return;
      }
      this.childNodes = [];
      const s = String(v ?? '');
      if (s) {
        this.appendChild(new FakeText(s));
      }
    }
  }

  class FakeText extends FakeNode {
    constructor(text) {
      super(3, '#text');
      this._text = String(text ?? '');
    }
    get nodeValue() {
      return this._text;
    }
    set nodeValue(v) {
      domStats.mutations += 1;
      this._text = String(v ?? '');
    }
    get data() {
      return this._text;
    }
    set data(v) {
      this.nodeValue = v;
    }
  }

  class FakeComment extends FakeNode {
    constructor(text) {
      super(8, '#comment');
      this._text = String(text ?? '');
    }
    get nodeValue() {
      return this._text;
    }
    set nodeValue(v) {
      this._text = String(v ?? '');
    }
  }

  class FakeDocumentFragment extends FakeNode {
    constructor() {
      super(11, '#document-fragment');
    }
  }

  function makeStyleObj() {
    const props = Object.create(null);
    return new Proxy(props, {
      get(target, prop) {
        if (prop === 'setProperty') return (k, v) => { target[k] = String(v); };
        if (prop === 'removeProperty') return (k) => { delete target[k]; };
        if (prop === 'getPropertyValue') return (k) => target[k] ?? '';
        return target[prop] ?? '';
      },
      set(target, prop, val) {
        domStats.mutations += 1;
        target[prop] = val;
        return true;
      },
    });
  }

  function matchesSelector(el, selector) {
    if (!el || el.nodeType !== 1) return false;
    const parts = selector.split(',').map((s) => s.trim()).filter(Boolean);
    for (const part of parts) {
      if (part.startsWith('.')) {
        if (el.classList.contains(part.slice(1))) return true;
      } else if (part.startsWith('#')) {
        if (el.id === part.slice(1)) return true;
      } else if (part.startsWith('[') && part.endsWith(']')) {
        const inner = part.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq >= 0) {
          const k = inner.slice(0, eq).trim();
          const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
          if (el.getAttribute(k) === v) return true;
        } else if (el.hasAttribute(inner)) {
          return true;
        }
      } else if (el.tagName.toLowerCase() === part.toLowerCase()) {
        return true;
      }
    }
    return false;
  }

  class FakeElement extends FakeNode {
    constructor(tagName) {
      const upper = String(tagName).toUpperCase();
      super(1, upper);
      this.tagName = upper;
      this.attributes = new Map();
      this.style = makeStyleObj();
      this.classList = new FakeClassList(this);
      this.dataset = {};
      this.scrollTop = 0;
      this.scrollLeft = 0;
      this.value = '';
      this.checked = false;
      this.disabled = false;
      this.tabIndex = -1;
      this.hidden = false;
      this.selectionStart = 0;
      this.selectionEnd = 0;
      domStats.createdElements += 1;
    }
    get id() {
      return this.attributes.get('id') ?? '';
    }
    set id(v) {
      this.setAttribute('id', v);
    }
    get className() {
      return this.attributes.get('class') ?? '';
    }
    set className(v) {
      this.setAttribute('class', v);
    }
    get children() {
      return this.childNodes.filter((c) => c.nodeType === 1);
    }
    get innerHTML() {
      return '';
    }
    set innerHTML(v) {
      domStats.mutations += 1;
      this.childNodes = [];
      if (v) this.appendChild(new FakeText(v));
    }
    setAttribute(k, v) {
      domStats.mutations += 1;
      this.attributes.set(String(k), String(v));
      if (String(k).startsWith('data-')) {
        const camel = String(k).slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        this.dataset[camel] = String(v);
      }
    }
    getAttribute(k) {
      return this.attributes.get(String(k)) ?? null;
    }
    removeAttribute(k) {
      domStats.mutations += 1;
      this.attributes.delete(String(k));
    }
    hasAttribute(k) {
      return this.attributes.has(String(k));
    }
    _isScrollViewport() {
      const cls = this.className;
      return (
        cls.includes('overflow-y-auto') ||
        cls.includes('overflow-auto') ||
        this.style.overflowY === 'auto' ||
        this.style.overflow === 'auto' ||
        this.hasAttribute('data-bench-viewport')
      );
    }
    get clientWidth() {
      return 1000;
    }
    get offsetWidth() {
      return 1000;
    }
    get clientHeight() {
      if (this._isScrollViewport()) return 800;
      const h = parseFloat(this.style.height);
      return Number.isFinite(h) ? h : 48;
    }
    get offsetHeight() {
      return this.clientHeight;
    }
    get scrollHeight() {
      const h = parseFloat(this.style.height);
      if (Number.isFinite(h)) return Math.max(h, 800);
      return Math.max(800, this.childNodes.length * 64);
    }
    get scrollWidth() {
      return 1000;
    }
    getBoundingClientRect() {
      const h = this._isScrollViewport() ? 800 : this.clientHeight;
      return { top: 0, left: 0, right: 1000, bottom: h, width: 1000, height: h, x: 0, y: 0 };
    }
    scrollTo(optsOrX, y) {
      if (typeof optsOrX === 'object' && optsOrX !== null) {
        if (typeof optsOrX.top === 'number') this.scrollTop = optsOrX.top;
        if (typeof optsOrX.left === 'number') this.scrollLeft = optsOrX.left;
      } else if (typeof y === 'number') {
        this.scrollTop = y;
      }
    }
    scrollIntoView() {}
    getContext() {
      return {
        clearRect() {},
        fillRect() {},
        save() {},
        restore() {},
        scale() {},
        translate() {},
        rotate() {},
        beginPath() {},
        closePath() {},
        moveTo() {},
        lineTo() {},
        arc() {},
        arcTo() {},
        stroke() {},
        fill() {},
        setTransform() {},
        measureText: (t) => ({ width: String(t ?? '').length * 8 }),
      };
    }
    focus() {
      fakeDoc.activeElement = this;
    }
    blur() {
      if (fakeDoc.activeElement === this) fakeDoc.activeElement = fakeDoc.body;
    }
    click() {
      this.dispatchEvent(new FakeEvent('click', { bubbles: true, cancelable: true }));
    }
    setSelectionRange(start, end) {
      this.selectionStart = start;
      this.selectionEnd = end;
    }
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelector(cur, selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
    matches(selector) {
      return matchesSelector(this, selector);
    }
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] ?? null;
    }
    querySelectorAll(selector) {
      const res = [];
      const visit = (node) => {
        for (const c of node.childNodes) {
          if (c.nodeType === 1) {
            if (matchesSelector(c, selector)) res.push(c);
            visit(c);
          }
        }
      };
      visit(this);
      return res;
    }
  }

  const fakeDocListeners = new Map();
  const fakeDoc = {
    nodeType: 9,
    nodeName: '#document',
    documentElement: new FakeElement('html'),
    head: new FakeElement('head'),
    body: new FakeElement('body'),
    activeElement: null,
    visibilityState: 'visible',
    hidden: false,
    hasFocus() {
      return true;
    },
    createElement(tag) {
      const el = new FakeElement(tag);
      el.ownerDocument = fakeDoc;
      return el;
    },
    createElementNS(_ns, tag) {
      const el = new FakeElement(tag);
      el.ownerDocument = fakeDoc;
      return el;
    },
    createTextNode(txt) {
      const n = new FakeText(txt);
      n.ownerDocument = fakeDoc;
      return n;
    },
    createComment(txt) {
      const n = new FakeComment(txt);
      n.ownerDocument = fakeDoc;
      return n;
    },
    createDocumentFragment() {
      const f = new FakeDocumentFragment();
      f.ownerDocument = fakeDoc;
      return f;
    },
    getElementById(id) {
      return fakeDoc.body.querySelector(`#${id}`);
    },
    querySelector(sel) {
      return fakeDoc.body.querySelector(sel);
    },
    querySelectorAll(sel) {
      return fakeDoc.body.querySelectorAll(sel);
    },
    addEventListener(type, fn) {
      if (!fakeDocListeners.has(type)) fakeDocListeners.set(type, new Set());
      fakeDocListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      fakeDocListeners.get(type)?.delete(fn);
    },
    dispatchEvent(evt) {
      const set = fakeDocListeners.get(evt.type);
      if (set) for (const fn of Array.from(set)) fn(evt);
      return true;
    },
    createRange() {
      return {
        commonAncestorContainer: fakeDoc.body,
        getBoundingClientRect: () => ({ top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }),
      };
    },
  };
  fakeDoc.documentElement.appendChild(fakeDoc.head);
  fakeDoc.documentElement.appendChild(fakeDoc.body);
  fakeDoc.activeElement = fakeDoc.body;

  const store = new Map();
  const localStorage = {
    getItem: (k) => (store.has(String(k)) ? store.get(String(k)) : null),
    setItem: (k, v) => { store.set(String(k), String(v)); },
    removeItem: (k) => { store.delete(String(k)); },
    clear: () => { store.clear(); },
  };

  class FakeResizeObserver {
    constructor(cb) {
      this.cb = cb;
      this.targets = [];
      resizeObservers.add(this);
    }
    observe(target) {
      this.targets.push(target);
    }
    unobserve() {}
    disconnect() {
      this.targets = [];
      resizeObservers.delete(this);
    }
    trigger() {
      if (this.targets.length > 0) {
        this.cb(
          this.targets.map((target) => ({
            target,
            contentRect: target.getBoundingClientRect(),
          })),
          this,
        );
      }
    }
  }

  class FakeIntersectionObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  class FakeMutationObserver {
    observe() {}
    disconnect() {}
    takeRecords() {
      return [];
    }
  }

  const winListeners = new Map();
  let simNow = performance.now();
  const requestAnimationFrame = (cb) => {
    const id = nextRafId++;
    if (rafMode === 'manual') {
      rafQueue.set(id, cb);
    } else {
      const t = setTimeout(() => {
        rafQueue.delete(id);
        simNow += 16.67;
        cb(simNow);
      }, 0);
      rafQueue.set(id, { cb, timer: t });
    }
    return id;
  };
  const cancelAnimationFrame = (id) => {
    const entry = rafQueue.get(id);
    if (entry && typeof entry === 'object' && entry.timer) {
      clearTimeout(entry.timer);
    }
    rafQueue.delete(id);
  };

  const fakeWin = globalThis;
  fakeWin.window = fakeWin;
  fakeWin.document = fakeDoc;
  fakeWin.Node = FakeNode;
  fakeWin.Element = FakeElement;
  fakeWin.HTMLElement = FakeElement;
  fakeWin.HTMLInputElement = FakeElement;
  fakeWin.HTMLTextAreaElement = FakeElement;
  fakeWin.HTMLButtonElement = FakeElement;
  fakeWin.HTMLDivElement = FakeElement;
  fakeWin.SVGElement = FakeElement;
  class FakeIFrameElement extends FakeElement {}
  fakeWin.HTMLIFrameElement = FakeIFrameElement;
  fakeWin.HTMLAnchorElement = FakeElement;
  fakeWin.HTMLSelectElement = FakeElement;
  fakeWin.HTMLImageElement = FakeElement;
  fakeWin.HTMLPreElement = FakeElement;
  fakeWin.HTMLSpanElement = FakeElement;
  fakeWin.HTMLParagraphElement = FakeElement;
  fakeWin.HTMLHeadingElement = FakeElement;
  fakeWin.HTMLUListElement = FakeElement;
  fakeWin.HTMLOListElement = FakeElement;
  fakeWin.HTMLLIElement = FakeElement;
  fakeWin.HTMLTableElement = FakeElement;
  fakeWin.HTMLCanvasElement = FakeElement;
  fakeWin.Text = FakeText;
  fakeWin.Comment = FakeComment;
  fakeWin.DocumentFragment = FakeDocumentFragment;
  fakeWin.Event = FakeEvent;
  fakeWin.CustomEvent = FakeEvent;
  fakeWin.MouseEvent = FakeEvent;
  fakeWin.KeyboardEvent = FakeEvent;
  fakeWin.ResizeObserver = FakeResizeObserver;
  fakeWin.IntersectionObserver = FakeIntersectionObserver;
  fakeWin.MutationObserver = FakeMutationObserver;
  fakeWin.localStorage = localStorage;
  fakeWin.innerWidth = 1280;
  fakeWin.innerHeight = 800;
  fakeWin.devicePixelRatio = 1;
  fakeWin.IS_REACT_ACT_ENVIRONMENT = true;
  fakeWin.requestAnimationFrame = requestAnimationFrame;
  fakeWin.cancelAnimationFrame = cancelAnimationFrame;
  fakeWin.getSelection = () => ({ isCollapsed: true, rangeCount: 0, toString: () => '', removeAllRanges() {} });
  fakeWin.getComputedStyle = (el) => ({
    overflowY: el?._isScrollViewport?.() ? 'auto' : 'visible',
    overflowX: 'visible',
    getPropertyValue: () => '',
  });
  fakeWin.matchMedia = (media) => ({
    matches: false,
    media,
    addEventListener() {},
    removeEventListener() {},
    addListener() {},
    removeListener() {},
  });
  fakeWin.addEventListener = (type, fn) => {
    if (!winListeners.has(type)) winListeners.set(type, new Set());
    winListeners.get(type).add(fn);
  };
  fakeWin.removeEventListener = (type, fn) => {
    winListeners.get(type)?.delete(fn);
  };
  fakeWin.dispatchEvent = (evt) => {
    const set = winListeners.get(evt.type);
    if (set) for (const fn of Array.from(set)) fn(evt);
    return true;
  };
  if (typeof globalThis.navigator !== 'object' || globalThis.navigator === null) {
    Object.defineProperty(globalThis, 'navigator', {
      value: { language: 'en-US', clipboard: { writeText: async () => {} } },
      configurable: true,
    });
  } else if (!globalThis.navigator.clipboard) {
    try {
      Object.defineProperty(globalThis.navigator, 'clipboard', {
        value: { writeText: async () => {} },
        configurable: true,
      });
    } catch {
      /* ignore */
    }
  }

  return {
    document: fakeDoc,
    localStorage,
    domStats,
    resetDomStats() {
      domStats.createdElements = 0;
      domStats.mutations = 0;
    },
    setRafMode(mode) {
      rafMode = mode;
    },
    flushRaf() {
      const pending = Array.from(rafQueue.entries());
      rafQueue.clear();
      simNow += 16.67;
      for (const [, entry] of pending) {
        const fn = typeof entry === 'function' ? entry : entry.cb;
        fn(simNow);
      }
      return pending.length;
    },
    triggerResizeObservers() {
      for (const ro of resizeObservers) ro.trigger();
    },
    countElements(root) {
      let count = 0;
      const visit = (node) => {
        for (const c of node.childNodes) {
          if (c.nodeType === 1) {
            count += 1;
            visit(c);
          }
        }
      };
      visit(root);
      return count;
    },
  };
}

// ---------------------------------------------------------------------------
// On-the-fly esbuild bundler for real apps/desktop/src TypeScript/TSX modules
// ---------------------------------------------------------------------------

function expandImportMetaGlob(source, fileDir) {
  return source.replace(
    /import\.meta\.glob(?:<[\s\S]*?>)?\(\s*(['"])([^'"]+)\1\s*,\s*\{[\s\S]*?\}\s*\)/g,
    (_full, _q, pattern) => {
      // Wait: if generic had nested `<...>`, clean any stray leading `>` before `(`
      const normalized = pattern.replace(/\\/g, '/');
      const dirPart = path.dirname(normalized);
      const ext = path.extname(normalized);
      const absDir = path.resolve(fileDir, dirPart);
      let entries = [];
      try {
        entries = fs
          .readdirSync(absDir)
          .filter((name) => name.endsWith(ext))
          .sort();
      } catch {
        entries = [];
      }
      const pairs = entries.map((name) => {
        const key = `${dirPart}/${name}`;
        return `${JSON.stringify(key)}: require(${JSON.stringify(key)})`;
      });
      return `{ ${pairs.join(', ')} }`;
    },
  );
}

async function buildDesktopHarness(jsxStats) {
  const virtualEntry = `
    export * as streamMod from './renderer/state/stream';
    export * as shareImageMod from './renderer/components/stream/shareImage';
    export * as streamingMdMod from './renderer/components/stream/streamingMarkdown';
    export * as mdCoreMod from './renderer/components/stream/markdownCore';
    export * as mdViewMod from './renderer/components/stream/MarkdownView';
    export * as streamViewMod from './renderer/components/StreamView';
    export * as diffParserMod from './renderer/components/inspector/diffParser';
    export * as reviewDiffPaneMod from './renderer/components/inspector/ReviewDiffPane';
    export * as ansiMod from './renderer/components/ansi';
    export * as appMod from './renderer/components/App';
    export * as i18nMod from './renderer/i18n/index';
    export * as uiMod from './renderer/components/ui';
    export * as rpcClientMod from './rpc/client';
  `;

  const desktopPlugin = {
    name: 'tobi-bench-loader',
    setup(build) {
      build.onResolve({ filter: /^@xterm\// }, (args) => ({
        path: args.path,
        namespace: 'bench-xterm-stub',
      }));
      build.onLoad({ filter: /.*/, namespace: 'bench-xterm-stub' }, () => ({
        contents: `
          export class Terminal { open() {} write() {} dispose() {} loadAddon() {} onData() { return { dispose() {} }; } }
          export class FitAddon { fit() {} }
        `,
        loader: 'js',
      }));

      build.onLoad({ filter: /\.ya?ml$/i }, (args) => {
        const raw = fs.readFileSync(args.path, 'utf8');
        const data = YAML.parse(raw);
        return {
          contents: `export default ${JSON.stringify(data)};`,
          loader: 'js',
        };
      });

      build.onLoad({ filter: /[/\\]src[/\\]renderer[/\\]i18n[/\\].*\.tsx?$/ }, (args) => {
        const raw = fs.readFileSync(args.path, 'utf8');
        if (!raw.includes('import.meta.glob')) return null;
        // Handle balanced `<...>` generics like `import.meta.glob<Record<string, string>>(...)`
        const expanded = raw.replace(
          /import\.meta\.glob(?:\s*<[^()]*(?:<[^()]*>[^()]*)*>)?\s*\(\s*(['"])([^'"]+)\1\s*,\s*\{[\s\S]*?\}\s*\)/g,
          (_full, _q, pattern) => {
            const normalized = pattern.replace(/\\/g, '/');
            const dirPart = path.dirname(normalized);
            const ext = path.extname(normalized);
            const absDir = path.resolve(path.dirname(args.path), dirPart);
            let entries = [];
            try {
              entries = fs.readdirSync(absDir).filter((name) => name.endsWith(ext)).sort();
            } catch {
              entries = [];
            }
            const pairs = entries.map((name) => {
              const key = `${dirPart}/${name}`;
              return `${JSON.stringify(key)}: require(${JSON.stringify(key)})`;
            });
            return `{ ${pairs.join(', ')} }`;
          },
        );
        return {
          contents: expanded,
          loader: args.path.endsWith('.tsx') ? 'tsx' : 'ts',
        };
      });
    },
  };

  const result = await esbuild.build({
    stdin: {
      contents: virtualEntry,
      resolveDir: SRC_ROOT,
      loader: 'ts',
    },
    bundle: true,
    write: false,
    format: 'cjs',
    platform: 'node',
    target: 'node20',
    jsx: 'automatic',
    define: {
      'import.meta.env.DEV': 'false',
      'import.meta.env.PROD': 'true',
      'import.meta.env.MODE': '"production"',
    },
    external: ['react', 'react-dom', 'react-dom/*', 'react/jsx-runtime', 'react/jsx-dev-runtime'],
    loader: {
      '.css': 'empty',
      '.svg': 'dataurl',
      '.png': 'dataurl',
      '.woff': 'empty',
      '.woff2': 'empty',
      '.ttf': 'empty',
    },
    plugins: [desktopPlugin],
  });

  const code = result.outputFiles[0].text;

  const instrumentedJsxRuntime = {
    ...JsxRuntime,
    jsx(type, props, key) {
      jsxStats.totalJsxCalls += 1;
      if (typeof type === 'function' || (typeof type === 'object' && type !== null)) {
        const name = type.displayName || type.name || type.type?.displayName || type.type?.name || '';
        if (name) jsxStats.byType[name] = (jsxStats.byType[name] ?? 0) + 1;
      }
      return JsxRuntime.jsx(type, props, key);
    },
    jsxs(type, props, key) {
      jsxStats.totalJsxCalls += 1;
      if (typeof type === 'function' || (typeof type === 'object' && type !== null)) {
        const name = type.displayName || type.name || type.type?.displayName || type.type?.name || '';
        if (name) jsxStats.byType[name] = (jsxStats.byType[name] ?? 0) + 1;
      }
      return JsxRuntime.jsxs(type, props, key);
    },
  };

  const customRequire = (id) => {
    if (id === 'react') return React;
    if (id === 'react-dom') return ReactDOM;
    if (id === 'react-dom/client') return ReactDOMClient;
    if (id === 'react/jsx-runtime' || id === 'react/jsx-dev-runtime') return instrumentedJsxRuntime;
    return require(id);
  };

  const mod = { exports: {} };
  const fn = vm.runInThisContext(
    `(function(exports, require, module, __filename, __dirname) {\n${code}\n})`,
    { filename: 'tobi-desktop-bench-bundle.cjs' },
  );
  fn(mod.exports, customRequire, mod, __filename, __dirname);
  return mod.exports;
}

// ---------------------------------------------------------------------------
// Benchmarks 1..6
// ---------------------------------------------------------------------------

function bench1StreamReduction(mods) {
  const { initialState, applyEvent, applyEvents } = mods.streamMod;
  const { groupRows, groupDisplayBlocks } = mods.shareImageMod;

  const { events, nextSeq, activeTurnId, activeItemId } = buildStreamRowsEvents(500);
  let seed = initialState();
  for (const e of events) {
    seed = applyEvent(seed, e);
  }
  const deltas = buildDeltaEvents(1000, nextSeq, 'th-bench', activeTurnId, activeItemId);
  const hasApplyEvents = typeof applyEvents === 'function';

  // Warmup
  if (hasApplyEvents) {
    const w = applyEvents(seed, deltas.slice(0, 20));
    const b = groupRows(w.rows);
    groupDisplayBlocks(b, true);
  } else {
    let w = seed;
    for (const d of deltas.slice(0, 20)) w = applyEvent(w, d);
    const b = groupRows(w.rows);
    groupDisplayBlocks(b, true);
  }

  // Measure reduction + grouping across 1,000 deltas (coalesced into 16ms-like batches if applyEvents exists, or 1-by-1 with applyEvent)
  // On baseline: each delta triggers applyEvent + groupRows + groupDisplayBlocks (or frame batches).
  // To be strictly apples-to-apples on the exact function surface:
  // - If `applyEvents` is exported (After): simulate 60 frames (~16-17 events/frame) of `applyEvents` + `groupRows` + `groupDisplayBlocks`
  // - If only `applyEvent` is exported (Baseline): simulate 1,000 event arrivals of `applyEvent` + `groupRows` + `groupDisplayBlocks`
  const BATCH_SIZE = hasApplyEvents ? 17 : 1;

  const t0 = performance.now();
  let cur = seed;
  let reduceMs = 0;
  let groupMs = 0;
  let commits = 0;
  let lastBlocks = [];
  let lastDisplay = [];

  for (let i = 0; i < deltas.length; i += BATCH_SIZE) {
    const slice = deltas.slice(i, i + BATCH_SIZE);
    const r0 = performance.now();
    if (hasApplyEvents) {
      cur = applyEvents(cur, slice);
    } else {
      cur = applyEvent(cur, slice[0]);
    }
    const r1 = performance.now();
    reduceMs += r1 - r0;

    const g0 = performance.now();
    lastBlocks = groupRows(cur.rows);
    lastDisplay = groupDisplayBlocks(lastBlocks, true);
    const g1 = performance.now();
    groupMs += g1 - g0;
    commits += 1;
  }
  const totalMs = performance.now() - t0;

  return {
    name: 'Stream Event Reduction & Grouping',
    mode: hasApplyEvents ? 'batched_applyEvents' : 'per_event_applyEvent',
    initial_rows: seed.rows.length,
    delta_count: deltas.length,
    commits,
    final_rows: cur.rows.length,
    final_display_blocks: lastDisplay.length,
    reduce_ms: Number(reduceMs.toFixed(3)),
    group_ms: Number(groupMs.toFixed(3)),
    total_ms: Number(totalMs.toFixed(3)),
    events_per_sec: Math.round((deltas.length / Math.max(totalMs, 0.001)) * 1000),
  };
}

function bench2StreamingMarkdown(mods) {
  const { stabilizeStreamingMarkdown } = mods.streamingMdMod;
  const { parseBlocks, parseInline } = mods.mdCoreMod;
  const incrementalParse = mods.mdCoreMod.parseBlocksIncremental ?? mods.streamingMdMod.parseStreamingMarkdown;

  const doc = buildLargeMarkdownDoc(60 * 1024);
  const steps = 500;
  const prefixes = [];
  for (let i = 1; i <= steps; i += 1) {
    prefixes.push(doc.slice(0, Math.floor((i * doc.length) / steps)));
  }

  // Warmup
  for (let i = 0; i < 5; i += 1) {
    const s = stabilizeStreamingMarkdown(prefixes[i]);
    const blocks = parseBlocks(s);
    for (const b of blocks) {
      if ('text' in b && b.type !== 'code') parseInline(b.text);
    }
  }

  const walkBlockInline = (b) => {
    if (b.type === 'p' || b.type === 'heading' || b.type === 'quote') {
      parseInline(b.text);
    } else if (b.type === 'list') {
      const visitList = (node) => {
        for (const it of node.items) {
          parseInline(it.text);
          for (const child of it.children) visitList(child);
        }
      };
      visitList(b.node);
    } else if (b.type === 'table') {
      for (const h of b.headers) parseInline(h);
      for (const row of b.rows) for (const cell of row) parseInline(cell);
    }
  };

  let totalBlocksParsed = 0;
  const t0 = performance.now();
  for (let i = 0; i < prefixes.length; i += 1) {
    const stable = stabilizeStreamingMarkdown(prefixes[i]);
    const blocks =
      typeof incrementalParse === 'function' ? incrementalParse(stable) : parseBlocks(stable);
    totalBlocksParsed += blocks.length;
    for (const b of blocks) {
      walkBlockInline(b);
    }
  }
  const totalMs = performance.now() - t0;

  return {
    name: 'Streaming Markdown Incremental Parse',
    doc_bytes: doc.length,
    delta_steps: steps,
    total_blocks_visited: totalBlocksParsed,
    total_ms: Number(totalMs.toFixed(3)),
    deltas_per_sec: Math.round((steps / Math.max(totalMs, 0.001)) * 1000),
  };
}

async function bench3LongTimelineRender(mods, dom, jsxStats) {
  const { initialState, applyEvent } = mods.streamMod;
  const { StreamView } = mods.streamViewMod;
  const { I18nProvider } = mods.i18nMod;
  const { FeedbackProvider } = mods.uiMod;
  const { TobiRpcClient } = mods.rpcClientMod;

  const { events } = buildStreamRowsEvents(1000, 'th-1000');
  let state = initialState();
  for (const e of events) state = applyEvent(state, e);

  const mockBridge = {
    call: async () => ({ jsonrpc: '2.0', id: 1, result: {} }),
    onNotification: () => () => {},
    getStatus: async () => ({ connected: true, mode: 'spawn' }),
    connect: async () => ({ connected: true, mode: 'spawn' }),
    disconnect: async () => {},
  };
  const client = new TobiRpcClient(mockBridge);

  const host = dom.document.createElement('div');
  dom.document.body.appendChild(host);
  const root = ReactDOMClient.createRoot(host);

  let profilerDuration = 0;
  const onRender = (_id, _phase, actualDuration) => {
    profilerDuration += actualDuration;
  };

  jsxStats.totalJsxCalls = 0;
  jsxStats.byType = {};
  dom.resetDomStats();
  dom.setRafMode('auto');

  const t0 = performance.now();
  await React.act(async () => {
    root.render(
      React.createElement(
        React.Profiler,
        { id: 'stream-1000', onRender },
        React.createElement(
          I18nProvider,
          null,
          React.createElement(
            FeedbackProvider,
            null,
            React.createElement(
              'div',
              {
                className: 'tobi-scroll-stable min-h-0 flex-1 overflow-y-auto',
                'data-bench-viewport': '1',
                style: { height: '800px', overflowY: 'auto' },
              },
              React.createElement(StreamView, {
                rows: state.rows,
                client,
                threadId: 'th-1000',
                running: false,
                onPin: () => {},
              }),
            ),
          ),
        ),
      ),
    );
  });
  // Allow ResizeObserver / measurement effects to settle
  dom.triggerResizeObservers();
  await React.act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
  const totalMs = performance.now() - t0;
  const mountedDomElements = dom.countElements(host);
  const jsxCalls = jsxStats.totalJsxCalls;

  await React.act(async () => {
    root.unmount();
  });
  host.remove();

  return {
    name: 'Long Thread Timeline Render / DOM Cost',
    rows: state.rows.length,
    render_ms: Number(totalMs.toFixed(3)),
    profiler_actual_ms: Number(profilerDuration.toFixed(3)),
    mounted_dom_elements: mountedDomElements,
    jsx_element_calls: jsxCalls,
  };
}

async function bench4DiffAndAnsi(mods, dom) {
  const { parseUnifiedDiff } = mods.diffParserMod;
  const { ReviewDiffPane } = mods.reviewDiffPaneMod;
  const { parseAnsiSegments } = mods.ansiMod;
  const { I18nProvider } = mods.i18nMod;
  const { FeedbackProvider } = mods.uiMod;

  const diffText = buildUnifiedDiff(8000);
  const ansiText = buildAnsiLog(100 * 1024);

  // Warmup
  parseUnifiedDiff(diffText.slice(0, 2000));
  parseAnsiSegments(ansiText.slice(0, 2000));

  const d0 = performance.now();
  const parsedFiles = parseUnifiedDiff(diffText);
  const diffParseMs = performance.now() - d0;

  const a0 = performance.now();
  const ansiSegs = parseAnsiSegments(ansiText);
  const ansiParseMs = performance.now() - a0;

  // Also measure ReviewDiffPane mount DOM node cost for the largest parsed file
  const biggestFile = parsedFiles.reduce((best, f) => (f.rows.length > best.rows.length ? f : best), parsedFiles[0]);
  const allRowsCombined = {
    path: biggestFile?.path ?? 'combined.tsx',
    additions: parsedFiles.reduce((s, f) => s + f.additions, 0),
    deletions: parsedFiles.reduce((s, f) => s + f.deletions, 0),
    rows: parsedFiles.flatMap((f) => f.rows),
  };

  const host = dom.document.createElement('div');
  dom.document.body.appendChild(host);
  const root = ReactDOMClient.createRoot(host);

  const r0 = performance.now();
  await React.act(async () => {
    root.render(
      React.createElement(
        I18nProvider,
        null,
        React.createElement(
          FeedbackProvider,
          null,
          React.createElement(
            'div',
            {
              className: 'tobi-scroll-stable min-h-0 flex-1 overflow-auto',
              'data-bench-viewport': '1',
              style: { height: '800px', overflowY: 'auto' },
            },
            React.createElement(ReviewDiffPane, {
              files: parsedFiles,
              current: allRowsCombined,
              diff: null,
              diffError: null,
              loading: false,
              setSelectedDiffFile: () => {},
            }),
          ),
        ),
      ),
    );
  });
  dom.triggerResizeObservers();
  await React.act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
  const diffPaneRenderMs = performance.now() - r0;
  const diffPaneDomElements = dom.countElements(host);

  await React.act(async () => {
    root.unmount();
  });
  host.remove();

  const totalParseMs = diffParseMs + ansiParseMs;
  const totalCombinedMs = totalParseMs + diffPaneRenderMs;

  return {
    name: 'Large Diff & ANSI Parsing + Diff Pane Render',
    diff_lines: 8000,
    diff_files: parsedFiles.length,
    diff_rows_total: allRowsCombined.rows.length,
    ansi_bytes: ansiText.length,
    ansi_segments: ansiSegs.length,
    diff_parse_ms: Number(diffParseMs.toFixed(3)),
    ansi_parse_ms: Number(ansiParseMs.toFixed(3)),
    parse_total_ms: Number(totalParseMs.toFixed(3)),
    diff_pane_render_ms: Number(diffPaneRenderMs.toFixed(3)),
    diff_pane_dom_elements: diffPaneDomElements,
    total_ms: Number(totalCombinedMs.toFixed(3)),
  };
}

function bench5StartupPayload(skipBuild) {
  let buildMs = 0;
  if (!skipBuild) {
    const tmpDir = path.join(DESKTOP_ROOT, 'node_modules', '.tmp-bench-build');
    fs.mkdirSync(tmpDir, { recursive: true });
    try {
      const t0 = performance.now();
      execSync('npm run build', {
        cwd: DESKTOP_ROOT,
        stdio: 'pipe',
        env: { ...process.env, TEMP: tmpDir, TMP: tmpDir },
      });
      buildMs = performance.now() - t0;
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  }

  const distDir = path.join(DESKTOP_ROOT, 'dist');
  const html = fs.readFileSync(path.join(distDir, 'index.html'), 'utf8');

  const scriptMatches = [...html.matchAll(/<script[^>]+src="([^"]+)"/g)].map((m) => m[1]);
  const preloadMatches = [...html.matchAll(/<link[^>]+rel="modulepreload"[^>]+href="([^"]+)"/g)].map((m) => m[1]);
  const cssMatches = [...html.matchAll(/<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"/g)].map((m) => m[1]);

  const fileSize = (rel) => {
    const clean = rel.replace(/^\.\//, '');
    const abs = path.join(distDir, clean);
    return fs.existsSync(abs) ? fs.statSync(abs).size : 0;
  };

  // Entry script(s) excluding theme-bootstrap.js vs full initial module graph in index.html
  const entryScripts = scriptMatches.filter((s) => !s.includes('theme-bootstrap'));
  const entryMainJsBytes = entryScripts.reduce((sum, s) => sum + fileSize(s), 0);
  const preloadedJsBytes = preloadMatches.reduce((sum, s) => sum + fileSize(s), 0);
  const initialBootJsBytes = entryMainJsBytes + preloadedJsBytes;

  const entryCssBytes = cssMatches.reduce((sum, s) => sum + fileSize(s), 0);

  // Inspect eager @font-face declarations and referenced font files inside entry CSS
  let eagerFontFaceCount = 0;
  const eagerFontFiles = new Set();
  for (const cssRel of cssMatches) {
    const cssPath = path.join(distDir, cssRel.replace(/^\.\//, ''));
    if (!fs.existsSync(cssPath)) continue;
    const cssText = fs.readFileSync(cssPath, 'utf8');
    const faceBlocks = cssText.match(/@font-face\s*\{[^}]*\}/g) ?? [];
    eagerFontFaceCount += faceBlocks.length;
    for (const block of faceBlocks) {
      const urlMatches = block.matchAll(/url\(\s*['"]?([^)'"]+\.(?:woff2?|ttf|otf))['"]?\s*\)/gi);
      for (const um of urlMatches) {
        const resolved = path.resolve(path.dirname(cssPath), um[1]);
        if (fs.existsSync(resolved)) eagerFontFiles.add(resolved);
      }
    }
  }
  let eagerFontBytes = 0;
  for (const fp of eagerFontFiles) {
    eagerFontBytes += fs.statSync(fp).size;
  }

  // Also count total dist JS/CSS/font assets for reference
  const assetsDir = path.join(distDir, 'assets');
  const assetFiles = fs.existsSync(assetsDir) ? fs.readdirSync(assetsDir) : [];
  let totalDistJsBytes = 0;
  let totalDistCssBytes = 0;
  for (const name of assetFiles) {
    const st = fs.statSync(path.join(assetsDir, name));
    if (name.endsWith('.js')) totalDistJsBytes += st.size;
    else if (name.endsWith('.css')) totalDistCssBytes += st.size;
  }

  return {
    name: 'Startup Initial Bundle & Eager Font/CSS Payload',
    build_ms: Number(buildMs.toFixed(1)),
    entry_main_js_bytes: entryMainJsBytes,
    preloaded_js_bytes: preloadedJsBytes,
    initial_boot_js_bytes: initialBootJsBytes,
    entry_css_bytes: entryCssBytes,
    eager_font_face_count: eagerFontFaceCount,
    eager_font_file_count: eagerFontFiles.size,
    eager_font_bytes: eagerFontBytes,
    total_dist_js_bytes: totalDistJsBytes,
    total_dist_css_bytes: totalDistCssBytes,
    initial_modulepreload_count: preloadMatches.length,
  };
}

async function bench6PerTokenRerender(mods, dom, jsxStats) {
  const { App } = mods.appMod;
  const { I18nProvider } = mods.i18nMod;
  const { FeedbackProvider } = mods.uiMod;

  dom.localStorage.clear();
  dom.localStorage.setItem('tobi.desktop.onboarded', '1');
  dom.localStorage.setItem('tobi.desktop.recent_workspaces', JSON.stringify(['/bench/ws']));

  const { events: replayEvents, nextSeq, activeTurnId, activeItemId } = buildStreamRowsEvents(400, 'th-bench');
  const deltas = buildDeltaEvents(200, nextSeq, 'th-bench', activeTurnId, activeItemId);

  const notifListeners = new Set();
  const mockBridge = {
    call: async (method) => {
      if (method === 'thread.list') {
        return {
          jsonrpc: '2.0',
          id: 1,
          result: {
            threads: [
              {
                thread_id: 'th-bench',
                title: 'Bench Thread 400',
                workspace_root: '/bench/ws',
                updated_at: '2026-12-15T12:00:00Z',
                head_seq: nextSeq - 1,
                active_turn_id: activeTurnId,
              },
            ],
          },
        };
      }
      if (method === 'thread.attach') {
        return {
          jsonrpc: '2.0',
          id: 1,
          result: {
            thread: {
              thread_id: 'th-bench',
              title: 'Bench Thread 400',
              workspace_root: '/bench/ws',
              sandbox_policy: 'workspace-write',
              approval_policy: 'on-request',
              head_seq: nextSeq - 1,
              active_turn_id: activeTurnId,
            },
            head_seq: nextSeq - 1,
            replay_events: replayEvents,
          },
        };
      }
      if (method === 'project.list') return { jsonrpc: '2.0', id: 1, result: { projects: [] } };
      if (method === 'provider.list') return { jsonrpc: '2.0', id: 1, result: { providers: [] } };
      if (method === 'plugin.list') return { jsonrpc: '2.0', id: 1, result: { plugins: [] } };
      if (method === 'mcp.list') return { jsonrpc: '2.0', id: 1, result: { servers: [] } };
      if (method === 'command.list') return { jsonrpc: '2.0', id: 1, result: { commands: [] } };
      if (method === 'sandbox.list_backends') return { jsonrpc: '2.0', id: 1, result: { backends: [] } };
      if (method === 'settings.get') return { jsonrpc: '2.0', id: 1, result: { values: {} } };
      if (method === 'task.list') return { jsonrpc: '2.0', id: 1, result: { tasks: [] } };
      if (method === 'subagent.list') return { jsonrpc: '2.0', id: 1, result: { runs: [] } };
      return { jsonrpc: '2.0', id: 1, result: {} };
    },
    onNotification: (fn) => {
      notifListeners.add(fn);
      return () => notifListeners.delete(fn);
    },
    getStatus: async () => ({ connected: true, mode: 'spawn' }),
    connect: async () => ({ connected: true, mode: 'spawn' }),
    disconnect: async () => {},
    emitNotification(msg) {
      for (const fn of Array.from(notifListeners)) fn(msg);
    },
  };
  globalThis.window.tobi = mockBridge;

  const host = dom.document.createElement('div');
  dom.document.body.appendChild(host);
  const root = ReactDOMClient.createRoot(host);

  let profilerCommits = 0;
  let profilerActualMs = 0;
  const onRender = (_id, _phase, actualDuration) => {
    profilerCommits += 1;
    profilerActualMs += actualDuration;
  };

  dom.setRafMode('auto');
  await React.act(async () => {
    root.render(
      React.createElement(
        React.Profiler,
        { id: 'app-root', onRender },
        React.createElement(
          I18nProvider,
          null,
          React.createElement(
            FeedbackProvider,
            null,
            React.createElement(App, null),
          ),
        ),
      ),
    );
  });
  await React.act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });

  // Open the 400-row thread from LeftRail
  const buttons = host.querySelectorAll('button');
  const threadBtn = buttons.find((b) => b.textContent.includes('Bench Thread 400'));
  if (!threadBtn) {
    throw new Error('Could not locate Bench Thread 400 button in LeftRail during App mount');
  }
  await React.act(async () => {
    threadBtn.click();
    await new Promise((r) => setTimeout(r, 30));
  });
  dom.triggerResizeObservers();
  await React.act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });

  // Verify the active thread rendered its stream
  if (
    !host.textContent.includes('Stream the detailed architecture summary') &&
    !host.textContent.includes('Inspect module 1')
  ) {
    throw new Error('Active thread stream did not render after clicking Bench Thread 400');
  }

  // Let any async effects (e.g. Inspector) settle before resetting counters
  await React.act(async () => {
    await new Promise((r) => setTimeout(r, 60));
  });

  // Reset counters right before streaming 200 token deltas
  profilerCommits = 0;
  profilerActualMs = 0;
  jsxStats.totalJsxCalls = 0;
  jsxStats.byType = {};
  dom.resetDomStats();

  // Switch rAF to manual so every 10 tokens (1 simulated 16ms frame) flushes
  // deterministically while each token still arrives as its own notification.
  dom.setRafMode('manual');
  const t0 = performance.now();
  for (let i = 0; i < deltas.length; i += 1) {
    await React.act(async () => {
      mockBridge.emitNotification({
        jsonrpc: '2.0',
        method: 'thread.event',
        params: deltas[i],
      });
      if ((i + 1) % 10 === 0) {
        dom.flushRaf();
      }
    });
  }
  await React.act(async () => {
    dom.flushRaf();
    await Promise.resolve();
  });
  const wallMs = performance.now() - t0;
  dom.setRafMode('auto');

  const result = {
    name: 'Per-Token Re-render Scope / Cost',
    initial_rows: 400,
    token_updates: deltas.length,
    wall_ms: Number(wallMs.toFixed(3)),
    profiler_commits: profilerCommits,
    profiler_actual_ms: Number(profilerActualMs.toFixed(3)),
    jsx_element_calls: jsxStats.totalJsxCalls,
    dom_mutations: dom.domStats.mutations,
    app_renders: jsxStats.byType.App ?? 0,
    left_rail_renders: jsxStats.byType.LeftRail ?? 0,
    composer_renders: jsxStats.byType.Composer ?? 0,
    thread_view_renders: jsxStats.byType.ThreadView ?? 0,
    stream_view_renders: jsxStats.byType.StreamView ?? 0,
    assistant_msg_renders: jsxStats.byType.AssistantMessage ?? 0,
  };

  await React.act(async () => {
    root.unmount();
  });
  host.remove();
  return result;
}

// ---------------------------------------------------------------------------
// Main entry
// ---------------------------------------------------------------------------

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const shouldRun = (id) => !opts.only || opts.only.has(String(id));

  const benchmarks = {};
  if (shouldRun(5)) benchmarks.startup_bundle_payload = bench5StartupPayload(opts.skipBuild);

  const dom = installDomShim();
  const jsxStats = { totalJsxCalls: 0, byType: {} };
  const mods = await buildDesktopHarness(jsxStats);

  if (shouldRun(1)) benchmarks.stream_reduction_grouping = bench1StreamReduction(mods);
  if (shouldRun(2)) benchmarks.streaming_markdown_parse = bench2StreamingMarkdown(mods);
  if (shouldRun(3)) benchmarks.long_timeline_render = await bench3LongTimelineRender(mods, dom, jsxStats);
  if (shouldRun(4)) benchmarks.diff_and_ansi_parse = await bench4DiffAndAnsi(mods, dom);
  if (shouldRun(6)) benchmarks.per_token_rerender_scope = await bench6PerTokenRerender(mods, dom, jsxStats);

  const report = {
    phase: opts.phase,
    timestamp: new Date().toISOString(),
    node_version: process.version,
    benchmarks,
  };

  fs.mkdirSync(path.dirname(opts.out), { recursive: true });
  fs.writeFileSync(opts.out, JSON.stringify(report, null, 2) + '\n', 'utf8');

  console.log(`\n=== Tobi Desktop Perf Benchmark (${opts.phase}) ===`);
  console.log(`Output: ${opts.out}\n`);
  console.log(JSON.stringify(report.benchmarks, null, 2));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
