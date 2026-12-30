#!/usr/bin/env node
'use strict';

/**
 * Solve the duck.ai JavaScript challenge (x-vqd-hash-1 header) with jsdom.
 *
 * Usage:
 *   node challenge_solver.js "<user-agent>" < challenge.js
 *
 * The result is written to stdout after the @@DUCKAI_RESULT@@ marker:
 *   {"server_hashes":[...],"client_hashes":[...],"signals":{},"meta":{...}}
 * client_hashes are still raw strings; the Python client hashes them with SHA-256.
 */

const fs = require('fs');
const { JSDOM } = require('jsdom');

const DEFAULT_UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
  '(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36';

const UA = process.argv[2] || process.env.DUCKAI_USER_AGENT || DEFAULT_UA;
const MARKER = '@@DUCKAI_RESULT@@';

function emit(obj) {
  process.stdout.write('\n' + MARKER + JSON.stringify(obj) + '\n');
}

async function main() {
  const source = fs.readFileSync(0, 'utf8');
  if (!source.trim()) {
    throw new Error('Empty challenge on stdin');
  }

  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'https://duck.ai/',
    userAgent: UA,
    runScripts: 'outside-only',
    pretendToBeVisual: true,
  });
  const w = dom.window;

  try {
    // jsdom keeps its own User-Agent/webdriver values; override them to match a regular Chrome.
    Object.defineProperty(w.navigator, 'userAgent', {
      get: () => UA,
      configurable: true,
    });
    Object.defineProperty(w.navigator, 'appVersion', {
      get: () => UA.replace(/^Mozilla\//, ''),
      configurable: true,
    });
    Object.defineProperty(w.navigator, 'webdriver', {
      get: () => false,
      configurable: true,
    });
  } catch (_) {
    // Ignore if a property cannot be redefined.
  }

  // jsdom has no layout engine: provide plausible metrics for the probe element.
  // Note: jsdom 30 defines offsetWidth/offsetHeight on HTMLElement.prototype
  // (not Element.prototype), so both prototypes must be patched; otherwise the
  // offsetWidth/offsetHeight probes return 0 and the proof is rejected.
  const metrics = [
    ['offsetWidth', 17],
    ['offsetHeight', 35],
    ['scrollHeight', 19],
    ['clientWidth', 17],
    ['clientHeight', 35],
  ];
  for (const proto of [w.Element.prototype, w.HTMLElement.prototype]) {
    for (const [prop, value] of metrics) {
      Object.defineProperty(proto, prop, {
        get() {
          return this.__fake || value;
        },
        configurable: true,
      });
    }
    proto.getBoundingClientRect = function () {
      return {
        width: 17,
        height: 35,
        top: 0,
        left: 0,
        right: 17,
        bottom: 35,
        x: 0,
        y: 0,
      };
    };
  }

  try {
    const result = await w.eval(source);
    emit(result);
  } finally {
    w.close();
  }
}

main().catch((err) => {
  emit({ __error: String((err && err.stack) || err) });
  process.exitCode = 1;
});
