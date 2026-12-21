import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import ts from 'typescript';

// Use the real component's actions. Native controls and prompts are represented by small stubs.
const source = readFileSync(new URL('../apps/harmony/entry/src/main/ets/components/StoryManager.ets', import.meta.url), 'utf8');
const actions = source.slice(0, source.indexOf('  @Builder'))
  .replace(/import[\s\S]*?from '[^']+';/g, '')
  .replace(/@Component|@State\s*|@Prop\s*|@Watch\('[^']+'\)\s*/g, '')
  .replace('export struct StoryManager', 'export class StoryManager');
const compiled = ts.transpileModule(`
const http = { RequestMethod: { PATCH: 'PATCH', POST: 'POST', DELETE: 'DELETE' } };
const Colors = { brand: '#136F5B', danger: '#AA403C' };
const Edge = { Top: 0 };
class Scroller { scrollEdge() {} }
class ApiClient {}
export class ApiError extends Error {
  constructor(public statusCode: number, message: string) { super(message); }
}
${actions}
}
`, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ES2020 }, reportDiagnostics: true });
assert.equal(compiled.diagnostics.length, 0);
const { StoryManager, ApiError } = await import('data:text/javascript;base64,' +
  Buffer.from(compiled.outputText).toString('base64'));

const root = '/v1/characters/role%2Fa/story';
const query = '?conversation_id=chat%3Fa';
const note = {
  id: 'note/1', content: '每年一起看海', revision: 2, source_message_id: 'message-1',
  conversation_id: 'chat?a', expires_at: null, expired: false,
};
const original = { id: 'message-2', content: '下次一起散步吧' };

function snapshot(fields = {}) {
  return {
    enabled: true, revision: 9, turn_count: 12, stage: '熟悉', notes: [note],
    sources: [{ id: note.source_message_id, content: '已存的原文' }, original], ...fields,
  };
}

function setup() {
  const page = new StoryManager();
  const errors = [], changes = [], busy = [];
  page.mounted = true;
  page.characterId = 'role/a';
  page.conversationId = 'chat?a';
  page.characterName = '测试角色';
  page.api = { token: 'account-1', baseUrl: 'https://example.invalid', request: async () => snapshot() };
  page.onWorking = value => busy.push(value);
  page.onNotice = value => changes.push(value);
  page.onError = error => errors.push(error.message);
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: 1 }) }) });
  return { page, errors, changes, busy };
}

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

test('story continuity starts off and cannot reuse already saved sources', async () => {
  const { page } = setup();
  assert.equal(page.active, false);
  const calls = [];
  page.api.request = async (path, method = 'GET', body = '') => {
    calls.push([path, method, body ? JSON.parse(body) : null]);
    return method === 'GET' ? snapshot({ revision: 0, enabled: false, sources: [] }) : snapshot({ revision: 1 });
  };
  await page.reloadForScope();
  assert.equal(page.canCreate(), false);
  assert.equal(page.turns, 12);
  await page.setActive();
  assert.deepEqual(calls, [
    [root + query, 'GET', null],
    [root + query, 'PATCH', { revision: 0, enabled: true }],
  ]);
  assert.equal(page.active, true);
  assert.deepEqual(page.sources, [original]);
  page.chooseSource({ id: note.source_message_id, content: '重复' });
  assert.equal(page.panel, '');
  page.adopt(snapshot({ notes: Array.from({ length: 30 }, () => note) }));
  assert.equal(page.canCreate(), false);
});

test('story switch immediately shows pending intent and duplicate taps cannot dispatch another change', async () => {
  const { page, changes, busy } = setup();
  page.api.request = async () => snapshot({ enabled: false, revision: 0 });
  await page.reloadForScope();
  const response = deferred(), calls = [];
  page.api.request = (path, method, body) => {
    calls.push([path, method, JSON.parse(body)]);
    return response.promise;
  };
  const first = page.setActive();
  assert.equal(page.activeAction, '开启中');
  assert.equal(page.active, false);
  assert.equal(page.working, true);
  await page.setActive();
  assert.equal(calls.length, 1);
  response.resolve(snapshot({ enabled: true, revision: 1 }));
  await first;
  assert.equal(page.activeAction, '');
  assert.equal(page.active, true);
  assert.equal(changes.length, 1);
  assert.deepEqual(busy, [true, false]);
});

test('pausing a story waits for consent and a failed write restores the previously confirmed state', async () => {
  const { page, errors, changes, busy } = setup();
  await page.reloadForScope();
  const dialog = deferred(), response = deferred();
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: () => dialog.promise }) });
  let requests = 0;
  page.api.request = async () => {
    requests++;
    await response.promise;
    throw new Error('无法保存');
  };
  const first = page.setActive();
  assert.equal(page.activeAction, '');
  assert.equal(requests, 0);
  dialog.resolve({ index: 1 });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(page.activeAction, '暂停中');
  assert.equal(page.active, true);
  await page.setActive();
  assert.equal(requests, 1);
  response.resolve();
  await first;
  assert.equal(page.activeAction, '');
  assert.equal(page.active, true);
  assert.equal(page.revision, 9);
  assert.deepEqual(changes, []);
  assert.deepEqual(errors, ['无法保存']);
  assert.deepEqual(busy, [true, false]);
});

test('save keeps the original source, validates time limits, and cannot duplicate a successful write', async () => {
  const { page, errors, changes, busy } = setup();
  const long = { id: 'message-3', content: '长'.repeat(301) };
  page.api.request = async () => snapshot({ sources: [long] });
  await page.reloadForScope();
  page.chooseSource(long);
  assert.equal(page.sourceLabel, long.content);
  assert.equal(page.draft, ''); // no automatic mid-sentence cut
  const response = deferred(), written = [];
  page.api.request = (path, method, body) => {
    written.push([path, method, JSON.parse(body)]);
    return response.promise;
  };
  await page.save();
  page.draft = '  约好去看日落  ';
  for (const days of ['-1', '0.5', '366']) {
    page.days = days;
    await page.save();
  }
  assert.equal(written.length, 0);
  assert.equal(errors.length, 4);
  page.days = '365';
  page.onChanged = async () => { throw new Error('刷新失败'); };
  const first = page.save();
  await page.save();
  response.resolve(snapshot({ revision: 10, sources: [] }));
  await first;
  await page.save();
  assert.deepEqual(written, [[root + '/notes' + query, 'POST',
    { revision: 9, source_message_id: long.id, content: '约好去看日落', ttl_days: 365 }]]);
  assert.equal(page.panel, '');
  assert.equal(page.revision, 10);
  assert.equal(changes.length, 1);
  assert.match(errors.at(-1), /已保存/);
  assert.deepEqual(busy, [true, false]);
});

test('paused story notes remain editable, using the story revision and preserving the previous expiry by default', async () => {
  const { page } = setup();
  const writes = [];
  const expiring = { ...note, expires_at: 1980000000 };
  page.api.request = async (_path, method, body) => {
    if (method) { writes.push([_path, method, JSON.parse(body)]); }
    return snapshot({ enabled: false, sources: [], notes: [expiring], revision: 12 + writes.length });
  };
  await page.reloadForScope();
  assert.equal(page.canCreate(), false);
  page.editNote(expiring);
  page.draft = '明年再见';
  await page.save();
  page.editNote(expiring);
  page.days = '0';
  await page.save();
  assert.deepEqual(writes, [
    [root + '/notes/note%2F1' + query, 'PATCH', { revision: 12, content: '明年再见' }],
    [root + '/notes/note%2F1' + query, 'PATCH', { revision: 13, content: note.content, ttl_days: 0 }],
  ]);
  assert.equal(page.expiry({ ...note, expired: true }), '已过期');
});

test('saving an unchanged note does not invalidate prior chat context', async () => {
  const { page, busy, changes } = setup();
  await page.reloadForScope();
  for (const days of ['', '0']) {
    page.editNote(note);
    page.draft += ' ';
    page.days = days;
    await page.save();
    assert.equal(page.panel, '');
  }
  assert.deepEqual(busy, []);
  assert.deepEqual(changes, ['约定没有变化', '约定没有变化']);
});

test('archived roles allow only confirmed cleanup, distinguishing relationship reset and full reset', async () => {
  const { page } = setup();
  page.archived = true;
  page.conversationId = '';
  page.api.request = async () => snapshot({ enabled: false });
  await page.reloadForScope();
  const changes = [];
  page.api.request = async (path, method, body) => {
    changes.push([path, method, body ? JSON.parse(body) : body]);
    return snapshot({ revision: 9 + changes.length });
  };
  await page.setActive();
  page.chooseSource(original);
  page.editNote(note);
  assert.equal(page.panel, '');
  let answer = 0;
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: answer }) }) });
  await page.removeNote(note);
  await page.reset(true);
  assert.deepEqual(changes, []);
  answer = 1;
  await page.removeNote(note);
  await page.reset(false);
  await page.reset(true);
  assert.deepEqual(changes, [
    [root + '/notes/note%2F1?revision=9', 'DELETE', ''],
    [root + '/reset', 'POST', { revision: 10, target: 'relationship' }],
    [root + '/reset', 'POST', { revision: 11, target: 'all' }],
  ]);
});

test('an archived active story can be paused with consent, retaining its saved notes', async () => {
  const { page } = setup();
  page.archived = true;
  await page.reloadForScope();
  const writes = [];
  page.api.request = async (path, method, body) => {
    writes.push([path, method, JSON.parse(body)]);
    return snapshot({ revision: 10, enabled: false, sources: [] });
  };
  let answer = 0;
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: answer }) }) });
  await page.setActive();
  assert.equal(page.active, true);
  answer = 1;
  await page.setActive();
  await page.setActive();
  assert.deepEqual(writes, [[root + query, 'PATCH', { revision: 9, enabled: false }]]);
  assert.deepEqual(page.notes, [note]);
  assert.equal(page.active, false);
});

test('stale reads, a late confirmation, and a completed write cannot leak data into a new scope', async () => {
  const { page, busy, changes, errors } = setup();
  const read = deferred();
  page.api.request = () => read.promise;
  const oldRead = page.reloadForScope();
  page.conversationId = 'another';
  page.api.request = async () => snapshot({ revision: 20, notes: [] });
  await page.reloadForScope();
  read.resolve(snapshot());
  await oldRead;
  assert.equal(page.revision, 20);
  assert.deepEqual(page.notes, []);
  const prompt = deferred();
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: () => prompt.promise }) });
  const pending = page.reset(true);
  page.characterId = 'role-b';
  const calls = [];
  page.api.request = async (path, method = 'GET') => {
    calls.push(method);
    return snapshot({ revision: 7, enabled: false });
  };
  await page.reloadForScope();
  prompt.resolve({ index: 1 });
  await pending;
  assert.deepEqual(calls, ['GET']);
  assert.deepEqual(busy, [true, false]);
  const response = deferred();
  page.api.request = () => response.promise;
  const delayed = page.setActive();
  assert.equal(page.activeAction, '开启中');
  page.aboutToDisappear();
  assert.equal(page.activeAction, '');
  page.api.token = 'account-2';
  response.resolve(snapshot());
  await delayed;
  assert.deepEqual(page.notes, []);
  assert.equal(page.revision, -1);
  assert.deepEqual(changes, []);
  assert.deepEqual(errors, []);
  assert.deepEqual(busy, [true, false, true, false]);
});

test('a story revision conflict keeps the unsaved text until the user refreshes', async () => {
  const { page, errors } = setup();
  await page.reloadForScope();
  page.chooseSource(original);
  page.draft = '改过的原文';
  let saves = 0;
  page.api.request = async () => { saves++; throw new ApiError(409, '版本冲突'); };
  await page.save();
  await page.save();
  assert.equal(saves, 1);
  assert.equal(page.draft, '改过的原文');
  assert.match(errors[0], /刷新/);
  page.back();
  page.api.request = async () => snapshot({ revision: 10 });
  await page.reloadForScope();
  assert.equal(page.failure, '');
  assert.equal(page.revision, 10);
});
