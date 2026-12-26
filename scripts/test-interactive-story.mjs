import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

// Run the offline story's actual decision logic without a browser or provider.
const html = readFileSync(new URL('../docs/interactive-story/index.html', import.meta.url), 'utf8');
const source = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const { books, restoreRow, sceneFor, broadcast } = runInNewContext(
  source + '\n({books,restoreRow,sceneFor,broadcast})', {}, { timeout: 1500 });
const defaults = { role: 'self', place: 'studio', length: 3, which: 'keep', joke: false, work: 0, posted: false };
function reel(path, data = {}) {
  return restoreRow({ src: { ...defaults, ...data }, path }, 1);
}

test('the last passenger never hears a private or local-only performance', () => {
  for (const role of ['self', 'ye']) {
    for (const place of ['studio', 'shop', 'roof']) {
      for (const which of ['keep', 'share', 'secret']) {
        const s = { role, place, which };
        const audible = role === 'self' && place !== 'shop' && which === 'share';
        assert.equal(broadcast(s), audible);
        const scene = sceneFor(reel(['clock', 'seal', 'box'], s));
        assert.equal(scene.who, '许禾');
        if (!audible) assert.match(scene.text, /没听见那份录音|仍在念末班车时刻/);
      }
    }
  }
});

test('every playable branch restores and the seven letters have distinct payoffs', () => {
  const all = new Set();
  const letters = new Set();
  const walk = (s, path) => {
    const row = reel(path, s);
    assert.ok(row);
    const scene = sceneFor(row);
    assert.equal(scene.who, path.length >= 3 ? '许禾' : '沈遥');
    assert.ok(scene.text && scene.title && scene.quote);
    if (scene.watch) {
      assert.ok([0, 3].includes(path.length));
      assert.ok(scene.items.some(([id]) => id === scene.watch));
    }
    if (path.length === 1) assert.ok(scene.title.includes(books[s.work].title));
    if (path.length === 4) {
      const eligible = (s.posted || path[0] === 'listen') && path[1] === 'use' && path[3] === 'check';
      assert.equal(scene.items.some(([id]) => id === 'third'), eligible);
      assert.ok(scene.text.includes(books[s.work].item));
    }
    if (path.length === 5) {
      assert.equal(scene.items.length, 0);
      assert.equal(scene.text.split('\n').length, 2);
      if (path[4] === 'answer') letters.add(scene.title);
      all.add(scene.title);
      return;
    }
    assert.ok(scene.items.length >= 2);
    for (const [key] of scene.items) walk(s, [...path, key]);
  };
  for (const work of books.keys()) {
    for (const posted of [false, true]) walk({ work, posted }, []);
  }
  assert.equal(letters.size, 7);
  assert.equal(all.size, 9);
});

test('a parallel route copies only approved facts and keeps its source intact', () => {
  const root = reel(['listen', 'use', 'box', 'check', 'third'], { name: 'private', echo: 'private' });
  root.draft = 'private';
  const fork = restoreRow({src: root.src, path: root.path.slice(0, 3)}, 2);
  fork.path.push('wait', 'leave');
  assert.equal(sceneFor(fork).title, '留给下一班');
  assert.equal(sceneFor(root).title, '第十一秒');
  assert.ok(!JSON.stringify(fork).includes('private'));
  assert.ok(Object.isFrozen(fork.src));
});

test('malformed archives and unearned hidden endings are refused', () => {
  for (const path of [['box'], ['listen', 'use', 'box', 'wait', 'third'],
    ['clock', 'use', 'lamp', 'check', 'third'], ['listen', 'seal', 'box', 'check', 'third']]) {
    assert.equal(reel(path), null);
  }
  for (const data of [{work: 15}, {work: '0'}, {role: 'other'}, {posted: 1}, {place: 'moon'}]) {
    assert.equal(reel([], data), null);
  }
});
