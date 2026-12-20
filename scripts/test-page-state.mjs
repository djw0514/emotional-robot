import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import ts from 'typescript';

// Exercise the page's actual async methods with platform services replaced.
// UI builders are compiled separately by the API 26 ArkTS checker.
const page = readFileSync(new URL('../apps/harmony/entry/src/main/ets/pages/Index.ets', import.meta.url), 'utf8');
const methods = page.slice(0, page.indexOf('  @Builder'))
  .replace(/import[\s\S]*?from '[^']+';/g, '')
  .replace(/@Entry|@Component|@State\s*|@Watch\('[^']+'\)\s*/g, '')
  .replace('struct Index', 'export class Index');
const stubs = `
let sequence = 0;
const util = { generateRandomUUID: () => 'request-' + (++sequence) };
const Colors = { brand: '#136F5B', danger: '#AA403C' };
const http = { RequestMethod: { GET: 'GET', POST: 'POST', PATCH: 'PATCH', PUT: 'PUT', DELETE: 'DELETE' } };
class ApiClient {}
class Scroller {}
export class ApiError extends Error {
  constructor(public statusCode: number, message: string, public errorCode: string = '') { super(message); }
}
`;
const managerSource = readFileSync(new URL('../apps/harmony/entry/src/main/ets/components/CompanionManager.ets', import.meta.url), 'utf8');
const managerMethods = managerSource.slice(0, managerSource.indexOf('  @Builder'))
  .replace(/import[\s\S]*?from '[^']+';/g, '')
  .replace(/@Component|@State\s*|@Prop\s*|@Link\s*|@Watch\('[^']+'\)\s*/g, '')
  .replace('export struct CompanionManager', 'export class CompanionManager');
const compiled = ts.transpileModule(stubs + managerMethods + '\n}\n' + methods + '\n}\nexport { Page, util };', {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ES2020 },
  reportDiagnostics: true,
});
assert.equal(compiled.diagnostics.length, 0);
const { Index, ApiError, Page, CompanionManager, util } = await import('data:text/javascript;base64,' +
  Buffer.from(compiled.outputText).toString('base64'));

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function setup() {
  const page = new Index();
  page.connected = true;
  page.conversationId = 'conversation';
  const saved = [{ id: 'saved', role: 'user', content: '已有消息' }];
  page.api = {
    request: async path => path.startsWith('/v1/memories') ? { items: [] } : saved,
    cancel() {},
    chat: async () => {},
  };
  return page;
}

test('failed delivery retries with the original client ID and reloads saved history', async () => {
  const page = setup();
  const calls = [];
  page.api.chat = async (conversation, content, id) => {
    calls.push([conversation, content, id]);
    if (calls.length === 1) { throw new Error('断网'); }
  };
  page.input = '请叫我小周';
  await page.sendMessage();
  assert.equal(page.retryAvailable, true);
  assert.equal(page.busy, false);
  assert.deepEqual(page.messages.map(item => item.id), ['saved']);
  await page.sendMessage(true);
  assert.deepEqual(calls[1], calls[0]);
  assert.equal(page.retryAvailable, false);
  assert.equal(page.pendingClientId, '');
});

test('a lost final SSE event requires a server receipt before dismissing retry', async () => {
  const page = setup();
  page.input = '同一段话';
  let sentId;
  let confirmations = 0;
  page.api.chat = async (_conversation, _content, id) => {
    sentId = id;
    page.input = '下一条正在写';
    throw new Error('连接中断');
  };
  page.api.request = async path => {
    if (path.startsWith('/v1/memories?')) { return { items: [] }; }
    assert.equal(path, '/v1/conversations/conversation/messages?check_client_id=' + encodeURIComponent(sentId));
    const rows = [
      { id: 'question', role: 'user', content: '同一段话' },
      { id: 'answer', role: 'assistant', content: '已保存' },
    ];
    if (++confirmations > 1) { rows[0].reply_completed = true; }
    return rows;
  };
  await page.sendMessage();
  assert.equal(page.retryAvailable, true);
  assert.equal(page.pendingClientId, sentId);
  await page.recoverConversation();
  assert.equal(confirmations, 2);
  assert.equal(page.retryAvailable, false);
  assert.equal(page.pendingClientId, '');
  assert.equal(page.pendingText, '');
  assert.equal(page.notice, '');
  assert.equal(page.input, '下一条正在写');
  assert.deepEqual(page.messages.map(m => m.id), ['question', 'answer']);
});

test('a receipt from an earlier request cannot cancel a newer retry', async () => {
  const page = setup();
  page.pendingConversationId = page.conversationId;
  page.retryAvailable = true;
  page.pendingClientId = 'older';
  const response = deferred();
  page.api.request = () => response.promise;
  const first = page.refreshMessages();
  page.pendingClientId = 'newer';
  page.generation++;
  response.resolve([{ role: 'user', content: '旧消息', reply_completed: true }]);
  await first;
  assert.equal(page.pendingClientId, 'newer');
  assert.equal(page.retryAvailable, true);
  assert.deepEqual(page.messages, []);
});

test('an unavailable UUID provider still gives each new message a bounded, reusable request ID', async () => {
  const page = setup();
  const sent = [];
  const generate = util.generateRandomUUID;
  page.api.chat = async (_id, _text, clientId) => {
    sent.push(clientId);
    if (sent.length === 1) { throw new Error('网络断开'); }
  };
  try {
    util.generateRandomUUID = () => '';
    page.input = '第一条';
    await page.sendMessage();
    await page.sendMessage(true);
    util.generateRandomUUID = () => { throw new Error('服务暂不可用'); };
    page.input = '第二条';
    await page.sendMessage();
    assert.equal(sent.length, 3);
    assert.ok(sent.every(id => id.length > 0 && id.length <= 100));
    assert.equal(sent[0], sent[1]);
    assert.notEqual(sent[0], sent[2]);
  } finally {
    util.generateRandomUUID = generate;
  }
});

test('a rejected message can be edited, without retrying invalid input or replacing a newer draft', async () => {
  for (const status of [401, 403, 413, 422]) {
    const page = setup();
    page.input = '未被接受的消息';
    page.api.chat = async () => {
      if (status === 413) { page.input = '还在写下一条'; }
      throw new ApiError(status, '请修改后再发');
    };
    await page.sendMessage();
    assert.equal(page.input, status === 413 ? '还在写下一条' : '未被接受的消息');
    assert.equal(page.retryAvailable, false);
    assert.equal(page.pendingClientId, '');
    assert.equal(page.busy, false);
  }
});

test('409 stops automatic retry and restores the original text for deliberate resending', async () => {
  const page = setup();
  page.api.chat = async () => { throw new ApiError(409, '请刷新后重新发送'); };
  page.input = '原文';
  await page.sendMessage();
  assert.equal(page.retryAvailable, false);
  assert.equal(page.input, '原文');
  assert.equal(page.pendingClientId, '');
});

test('stopping removes partial reply previews and ignores late tokens', async () => {
  const page = setup();
  const response = deferred();
  let onEvent;
  let cancelled = false;
  page.api.cancel = () => { cancelled = true; response.reject(new Error('已停止')); };
  page.api.chat = async (_conversation, _content, _id, callback) => {
    onEvent = callback;
    return response.promise;
  };
  page.input = '请继续';
  const sending = page.sendMessage();
  onEvent('token', { text: '半句话' });
  page.stopReply('已停止', false);
  onEvent('token', { text: '迟到内容' });
  await sending;
  assert.equal(cancelled, true);
  assert.equal(page.busy, false);
  assert.equal(page.input, '请继续');
  assert.equal(page.messages.some(item => item.role === 'assistant'), false);
  assert.equal(page.notice, '已停止');
});

test('a history response started before a new generation cannot erase its preview', async () => {
  const page = setup();
  const response = deferred();
  page.api.request = () => response.promise;
  const refreshing = page.refreshMessages();
  page.generation++;
  page.messages = [{ id: 'draft-current', role: 'assistant', content: '正在生成' }];
  response.resolve([{ id: 'old', role: 'user', content: '旧历史' }]);
  await refreshing;
  assert.equal(page.messages[0].id, 'draft-current');
});

test('background cancels generation; foreground synchronizes authoritative history', async () => {
  const page = setup();
  const response = deferred();
  page.api.cancel = () => { response.reject(new Error('已停止')); };
  page.api.chat = () => response.promise;
  page.input = '背景测试';
  const sending = page.sendMessage();
  page.appState.onApplicationBackground();
  await sending;
  assert.equal(page.busy, false);
  assert.equal(page.foreground, false);
  page.appState.onApplicationForeground();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(page.foreground, true);
  assert.equal(page.working, false);
  assert.equal(page.messages[0].id, 'saved');
});

test('double taps create a single conversation and block sending during recovery', async () => {
  const page = setup();
  const response = deferred();
  let creates = 0;
  let sends = 0;
  page.api.request = async (_path, method) => {
    if (method === 'POST') { creates++; return response.promise; }
    return [];
  };
  page.api.chat = async () => { sends++; };
  const creating = page.createConversation();
  await page.createConversation();
  page.input = '不应提交';
  await page.sendMessage();
  response.resolve({ id: 'created' });
  await creating;
  assert.equal(creates, 1);
  assert.equal(sends, 0);
  assert.equal(page.working, false);
});

test('connection rejects pasted credentials, queries and fragments before sending a token', async () => {
  const page = setup();
  let requests = 0;
  page.api.request = async () => { requests++; throw new Error('Unexpected request'); };
  for (const url of ['https://u:p@example.org', 'https://example.org/?token=x', 'https://example.org#key', 'https:///path']) {
    page.endpoint = url;
    page.connectionToken = 'test-only';
    await page.connect();
    assert.match(page.notice, /服务地址/);
    assert.equal(page.api.token, '');
  }
  assert.equal(requests, 0);
  assert.equal(page.validServiceAddress('https://example.org:8443/robot'), true);
});

test('address preferences failing on first launch leave manual login and any existing draft intact', async () => {
  const page = new Index();
  await page.loadEndpoint();
  assert.match(page.notice, /手动填写/);
  assert.equal(page.noticeError, false);
  page.notice = '';
  page.endpoint = 'https://example.org/robot';
  await page.loadEndpoint();
  assert.equal(page.endpoint, 'https://example.org/robot');
  assert.equal(page.notice, '');
});

test('double connection taps cannot race authentication or clear a newer connection', async () => {
  const page = setup();
  const response = deferred();
  let authentications = 0;
  page.endpoint = 'http://192.168.1.10:8000';
  page.connectionToken = 'token';
  page.api.request = () => { authentications++; return response.promise; };
  const connecting = page.connect();
  await page.connect();
  assert.equal(authentications, 1);
  assert.equal(page.working, true);
  response.reject(new Error('鉴权失败'));
  await connecting;
  assert.equal(page.working, false);
});

test('refresh reloads selected memory revision after a conflicting correction', async () => {
  const page = setup();
  page.detailId = 'memory';
  page.detailRevision = 1;
  page.detailContent = '本地修改';
  let revision = 2;
  const submitted = [];
  const detail = () => ({
    id: 'memory', content: '服务端最新内容', revision, status: 'active',
    versions: [{ revision, content: '服务端最新内容' }], evidence: [],
  });
  page.api.request = async (path, method, body) => {
    if (method === 'PATCH') {
      const input = JSON.parse(body);
      submitted.push(input.revision);
      if (input.revision !== revision) { throw new ApiError(409, '内容已变化，请刷新'); }
      revision++;
      return detail();
    }
    if (path === '/v1/memories/memory') { return detail(); }
    if (path.startsWith('/v1/memories?')) { return { items: [detail()] }; }
    return [];
  };
  await page.saveMemory();
  assert.equal(page.detailRevision, 1);
  await page.recoverConversation();
  assert.equal(page.detailRevision, 2);
  assert.equal(page.detailContent, '服务端最新内容');
  assert.equal(page.versions[0].revision, 2);
  page.detailContent = '重新纠正';
  await page.saveMemory();
  assert.deepEqual(submitted, [1, 2]);
  assert.equal(page.detailRevision, 3);
  assert.equal(page.notice, '记忆已更新');
});

test('refresh clears a deleted selected memory while preserving the refreshed list', async () => {
  const page = setup();
  page.detailId = 'deleted';
  page.detailRevision = 3;
  page.detailContent = '已删除内容';
  page.detailStatus = 'active';
  page.versions = [{ revision: 3, content: '已删除内容' }];
  page.evidence = [{ id: 'source', content: '旧来源' }];
  const surviving = { id: 'surviving', revision: 1, content: '另一条记忆' };
  page.api.request = async path => {
    if (path === '/v1/memories/deleted') { throw new ApiError(404, '内容不存在'); }
    if (path.startsWith('/v1/memories?')) { return { items: [surviving] }; }
    return [];
  };
  await page.recoverConversation();
  assert.deepEqual(page.memories, [surviving]);
  assert.equal(page.detailId, '');
  assert.equal(page.detailContent, '');
  assert.equal(page.detailRevision, 0);
  assert.equal(page.detailStatus, '');
  assert.deepEqual(page.versions, []);
  assert.deepEqual(page.evidence, []);
  assert.equal(page.notice, '');
  assert.equal(page.working, false);
});

test('closing memory detail invalidates a pending selection response', async () => {
  const page = setup();
  const response = deferred();
  page.api.request = () => response.promise;
  const selecting = page.selectMemory('memory');
  page.closeMemoryDetail();
  response.resolve({ id: 'memory', content: '迟到详情', revision: 2, status: 'active', versions: [], evidence: [] });
  await selecting;
  assert.equal(page.detailId, '');
  assert.equal(page.detailContent, '');
});

test('saving keeps its target stable and cannot be collapsed while pending', async () => {
  const page = setup();
  page.detailId = 'memory';
  page.detailRevision = 1;
  page.detailContent = '纠正内容';
  const response = deferred();
  const paths = [];
  page.api.request = async (path, method) => {
    paths.push(path);
    if (method === 'PATCH') { return response.promise; }
    if (path === '/v1/memories/memory') {
      return { id: 'memory', content: '纠正内容', revision: 2, status: 'active', versions: [], evidence: [] };
    }
    return { items: [] };
  };
  const saving = page.saveMemory();
  page.closeMemoryDetail();
  assert.equal(page.detailId, 'memory');
  assert.equal(page.working, true);
  // Even if another queued selection changes the field, the save's follow-up
  // must reload the memory actually patched rather than build an empty URL.
  page.detailId = '';
  response.resolve({ id: 'memory', revision: 2 });
  await saving;
  assert.deepEqual(paths.slice(0, 2), ['/v1/memories/memory', '/v1/memories/memory']);
  assert.equal(page.detailRevision, 2);
  assert.equal(page.working, false);
});

function modelSettings(configured = false) {
  return { configured, provider: 'compatible', model: 'deepseek-flash', can_configure: true, requires_https: false };
}

function modelPage() {
  const page = setup();
  page.api.baseUrl = 'https://robot.example';
  page.applyModelSettings(modelSettings());
  page.modelApiKey = 'test-key-not-real';
  return page;
}

test('personal key validation clears the input immediately and prevents duplicate submissions', async () => {
  const page = modelPage();
  const response = deferred();
  const calls = [];
  page.api.request = (path, method, body) => { calls.push([path, method, JSON.parse(body)]); return response.promise; };
  const saving = page.saveModelKey();
  assert.equal(page.modelApiKey, '');
  assert.equal(page.working, true);
  assert.equal(page.modelSaving, true);
  await page.saveModelKey();
  response.resolve(modelSettings(true));
  await saving;
  assert.deepEqual(calls, [['/v1/model-settings', 'PUT', { api_key: 'test-key-not-real' }]]);
  assert.equal(page.modelConfigured, true);
  assert.equal(page.modelApiKey, '');
  assert.equal(page.working, false);
});

test('failed key replacement keeps existing configuration and never restores the plaintext input', async () => {
  const page = modelPage();
  page.modelConfigured = true;
  page.api.request = async () => { throw new ApiError(400, 'API Key 验证未通过', 'model_key_invalid'); };
  await page.saveModelKey();
  assert.equal(page.modelApiKey, '');
  assert.equal(page.modelConfigured, true);
  assert.match(page.notice, /未通过/);
  assert.equal(page.working, false);
});

test('key submission rejects LAN HTTP, misleading loopback names, and server HTTPS requirements', async () => {
  for (const address of ['http://192.168.1.2:8000', 'http://localhost.evil:8000', 'http://127.0.0.1@evil:8000']) {
    const page = modelPage();
    page.api.baseUrl = address;
    page.api.request = () => { throw new Error('Must not send plaintext key'); };
    await page.saveModelKey();
    assert.equal(page.modelApiKey, '');
    assert.match(page.notice, /HTTPS/);
  }
  const page = modelPage();
  page.api.baseUrl = 'http://127.0.0.1:8000';
  page.modelRequiresHttps = true;
  page.api.request = () => { throw new Error('Must respect server requirement'); };
  await page.saveModelKey();
  assert.equal(page.modelApiKey, '');
  assert.match(page.notice, /HTTPS/);
});

test('USB loopback permits key validation; demo accounts cannot submit a key', async () => {
  const page = modelPage();
  page.api.baseUrl = 'http://127.0.0.1:8000';
  let calls = 0;
  page.api.request = async () => { calls++; return modelSettings(true); };
  await page.saveModelKey();
  assert.equal(calls, 1);
  page.modelApiKey = 'another-test-key';
  page.modelCanConfigure = false;
  await page.saveModelKey();
  assert.equal(calls, 1);
});

test('late model settings cannot affect a newly selected connection', async () => {
  const page = modelPage();
  const response = deferred();
  page.api.request = () => response.promise;
  const loading = page.refreshModelSettings();
  page.connectionRevision++;
  page.clearModelSettings();
  response.resolve(modelSettings(true));
  await loading;
  assert.equal(page.modelSettingsLoaded, false);
  assert.equal(page.modelConfigured, false);
});

test('background and disconnect clear key input; disconnect removes the previous account state', () => {
  const page = modelPage();
  page.appState.onApplicationBackground();
  assert.equal(page.modelApiKey, '');
  page.modelApiKey = 'test-only';
  page.connectionToken = 'old-account-token';
  page.api.token = page.connectionToken;
  page.modelConfigured = true;
  page.pendingText = 'private pending message';
  page.disconnect();
  assert.equal(page.modelApiKey, '');
  assert.equal(page.modelConfigured, false);
  assert.equal(page.api.token, '');
  assert.equal(page.connectionToken, '');
  assert.equal(page.pendingText, '');
  assert.equal(page.connected, false);
  assert.deepEqual(page.messages, []);
});

test('missing personal key directs to settings without sending or losing the draft', async () => {
  const page = modelPage();
  page.input = '待发送的话';
  page.api.chat = () => { throw new Error('Should not send'); };
  await page.sendMessage();
  assert.equal(page.input, '待发送的话');
  assert.equal(page.tab, Page.Settings);
  assert.equal(page.busy, false);
  assert.match(page.notice, /自己的 DeepSeek API Key/);
});

test('removing a personal key sends one bodyless DELETE after confirmation', async () => {
  const page = modelPage();
  page.modelConfigured = true;
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: 1 }) }) });
  const calls = [];
  page.api.request = async (...args) => { calls.push(args); return modelSettings(false); };
  await page.removeModelKey();
  assert.deepEqual(calls, [['/v1/model-settings', 'DELETE']]);
  assert.equal(page.modelConfigured, false);
  assert.equal(page.modelApiKey, '');
});

function character(id, mode = 'roleplay', isDefault = false) {
  return { id, name: id === 'reigen' ? '灵幻新隆' : id, mode, revision: 1,
    description: '', personality: '', scenario: '', first_mes: '欢迎', mes_example: '',
    is_default: isDefault, archived: false, worldbook_ids: [] };
}

test('connection selects the default Reigen and creates a conversation in its explicit scope', async () => {
  const page = setup();
  page.endpoint = 'http://127.0.0.1:8000';
  page.connectionToken = 'own-token';
  const calls = [];
  page.api.request = async (path, method, body) => {
    calls.push([path, method, body]);
    if (path === '/v1/me') { return { provider: 'demo', memory_enabled: true }; }
    if (path === '/v1/model-settings') { return modelSettings(true); }
    if (path === '/v1/characters') { return [character('legacy', 'companion'), character('reigen', 'roleplay', true)]; }
    if (path.startsWith('/v1/conversations?')) { return []; }
    if (method === 'POST') { return { id: 'new-role-conversation', character_id: JSON.parse(body).character_id, mode: 'roleplay' }; }
    if (path.includes('/messages')) { return [{ id: 'greeting', role: 'assistant', content: '欢迎' }]; }
    return { items: [] };
  };
  await page.connect();
  assert.equal(page.connected, true);
  assert.equal(page.characterId, 'reigen');
  assert.equal(page.characterName, '灵幻新隆');
  assert.equal(page.characterMode, 'roleplay');
  assert.equal(page.conversationId, 'new-role-conversation');
  assert.deepEqual(page.conversations.map(item => item.id), ['new-role-conversation']);
  assert.ok(calls.some(([path]) => path === '/v1/conversations?character_id=reigen'));
  assert.equal(JSON.parse(calls.find(([path, method]) => path === '/v1/conversations' && method === 'POST')[2]).character_id, 'reigen');
  assert.ok(calls.some(([path]) => path.includes('/v1/memories?') && path.includes('character_id=reigen')));
});

test('Shiroha can start and resume her own chat without replacing the account default', async () => {
  const page = setup();
  const { data } = JSON.parse(readFileSync(new URL('../assets/characters/shiroha.v2.json', import.meta.url), 'utf8'));
  const reigen = character('default-id', 'roleplay', true);
  const shiroha = { ...character('new-id'), name: data.name, first_mes: data.first_mes };
  page.characters = [reigen, shiroha];
  page.characterId = reigen.id;
  const history = [];
  let created = 0;
  page.api.request = async (path, method, body) => {
    if (path === '/v1/characters') { return [reigen, shiroha]; }
    if (path === '/v1/conversations?character_id=new-id') { return [...history]; }
    if (path === '/v1/conversations?character_id=default-id') {
      return [{ id: 'first-chat', character_id: reigen.id, mode: 'roleplay' }];
    }
    if (path === '/v1/conversations' && method === 'POST') {
      assert.deepEqual(JSON.parse(body), { character_id: shiroha.id });
      created++;
      history.push({ id: 'island-chat', character_id: shiroha.id, mode: 'roleplay' });
      return history[0];
    }
    if (path === '/v1/conversations/island-chat/messages') {
      return [{ id: 'greeting', role: 'assistant', origin: 'character_greeting', content: shiroha.first_mes }];
    }
    if (path === '/v1/conversations/first-chat/messages') { return []; }
    if (path.startsWith('/v1/memories?')) { return { items: [] }; }
    throw new Error('Unexpected path ' + path);
  };
  await page.chooseCharacter(shiroha.id);
  assert.equal(page.characterName, '鸣濑白羽');
  assert.equal(page.characterMode, 'roleplay');
  assert.equal(page.tab, Page.Chat);
  assert.equal(page.messages[0].content, data.first_mes);
  await page.chooseCharacter(reigen.id);
  assert.equal(page.conversationId, 'first-chat');
  assert.equal(page.messages.length, 0);
  await page.chooseCharacter(shiroha.id);
  assert.equal(page.conversationId, 'island-chat');
  assert.equal(created, 1);
  assert.equal(page.characters.find(card => card.is_default).id, reigen.id);
});

test('switching characters clears drafts, memory detail, context and old retry identity before loading the new role', async () => {
  const page = setup();
  page.characters = [character('first', 'companion'), character('second')];
  page.characterId = 'first';
  page.input = '旧角色草稿';
  page.pendingText = '旧请求';
  page.pendingClientId = 'old-request';
  page.pendingConversationId = 'conversation';
  page.detailId = 'first-memory';
  page.chatPanel = 'context';
  const calls = [];
  page.api.request = async path => {
    calls.push(path);
    if (path === '/v1/characters') { return page.characters; }
    if (path.startsWith('/v1/conversations?')) { return [{ id: 'second-chat', character_id: 'second', mode: 'roleplay' }]; }
    if (path.endsWith('/messages')) { return [{ id: 'second-message', role: 'assistant', content: '另一个角色' }]; }
    return { items: [] };
  };
  await page.chooseCharacter('second');
  assert.equal(page.characterId, 'second');
  assert.equal(page.conversationId, 'second-chat');
  assert.equal(page.pendingClientId, '');
  assert.equal(page.input, '');
  assert.equal(page.detailId, '');
  assert.equal(page.chatPanel, '');
  assert.equal(page.messages[0].id, 'second-message');
  assert.ok(calls.includes('/v1/conversations?character_id=second'));
});

test('a late memory list from the previous character cannot enter the new role', async () => {
  const page = setup();
  page.characterId = 'first';
  const response = deferred();
  page.api.request = () => response.promise;
  const loading = page.refreshMemories();
  page.characterId = 'second';
  page.memories = [{ id: 'second-memory' }];
  response.resolve({ items: [{ id: 'first-secret' }] });
  await loading;
  assert.equal(page.memories[0].id, 'second-memory');
});

test('opening history restores its own character, mode and scene rather than reassigning it', async () => {
  const page = setup();
  page.characterId = 'first';
  page.characters = [character('second')];
  page.input = '旧角色未发草稿';
  page.api.request = async path => {
    if (path === '/v1/conversations/history') { return { id: 'history', character_id: 'second', mode: 'roleplay', scene: '海边', scene_revision: 3 }; }
    if (path.endsWith('/messages')) { return []; }
    return { items: [] };
  };
  await page.openConversation('history');
  assert.equal(page.characterId, 'second');
  assert.equal(page.characterMode, 'roleplay');
  assert.equal(page.sceneDraft, '海边');
  assert.equal(page.sceneRevision, 3);
  assert.equal(page.input, '');
});

test('manual memory creation and a new conversation always carry the selected character', async () => {
  const page = setup();
  page.characterId = 'selected';
  page.newMemory = '喜欢拼图';
  const writes = [];
  page.api.request = async (path, method, body) => {
    if (method === 'POST') {
      writes.push([path, JSON.parse(body)]);
      return path === '/v1/conversations' ? { id: 'new', character_id: 'selected' } : { id: 'memory' };
    }
    return path.startsWith('/v1/memories') ? { items: [] } : [];
  };
  await page.addMemory();
  await page.createConversation();
  assert.equal(writes.length, 2);
  assert.ok(writes.every(([, body]) => body.character_id === 'selected'));
});

test('deleting a greeting does not create a replacement conversation or restore the deleted message', async () => {
  const page = setup();
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: 1 }) }) });
  const calls = [];
  page.api.request = async (path, method) => {
    calls.push([path, method]);
    if (method === 'DELETE') { return { id: 'cleanup', status: 'pending' }; }
    if (path.startsWith('/v1/memories')) { return { items: [] }; }
    return [];
  };
  await page.deleteChat('message', 'greeting');
  assert.ok(calls.some(([path, method]) => path === '/v1/conversations/conversation/messages/greeting' && method === 'DELETE'));
  assert.equal(calls.some(([, method]) => method === 'POST'), false);
  assert.deepEqual(page.messages, []);
});

test('clearing all chat requires confirmation and leaves a fresh conversation to an explicit user action', async () => {
  const page = setup();
  let confirm = 0;
  const calls = [];
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: confirm }) }) });
  page.api.request = async (path, method) => { calls.push([path, method]); return path.startsWith('/v1/memories') ? { items: [] } : []; };
  await page.deleteChat('all');
  assert.equal(calls.length, 0);
  confirm = 1;
  await page.deleteChat('all');
  assert.ok(calls.some(([path, method]) => path === '/v1/conversations' && method === 'DELETE'));
  assert.equal(calls.some(([, method]) => method === 'POST'), false);
  assert.equal(page.conversationId, '');
});

test('scene changes use the current revision and invalidate an uncertain old request', async () => {
  const page = setup();
  page.sceneDraft = '在咖啡馆倾听';
  page.sceneRevision = 2;
  page.retryAvailable = true;
  page.pendingClientId = 'old-setting-request';
  page.api.request = async (path, method, body) => {
    assert.equal(path, '/v1/conversations/conversation/scene');
    assert.equal(method, 'PATCH');
    assert.deepEqual(JSON.parse(body), { scene: '在咖啡馆倾听', revision: 2 });
    return { scene: '在咖啡馆倾听', scene_revision: 3 };
  };
  await page.saveScene();
  assert.equal(page.sceneRevision, 3);
  assert.equal(page.pendingClientId, '');
  assert.equal(page.retryAvailable, false);
});

test('context inspection displays only the returned manifest and no generated prompt body', async () => {
  const page = setup();
  page.api.request = async () => ({
    character_revision: 4, worldbook_entries: [{ id: 'office', title: '事务所', reason: 'keyword' }],
    memory_ids: ['remembered'], budget: { input_tokens: 3021, input_limit: 10000 },
  });
  await page.showContext();
  assert.equal(page.chatPanel, 'context');
  assert.equal(page.contextCharacterRevision, 4);
  assert.equal(page.contextMemoryCount, 1);
  assert.equal(page.contextEntries[0].title, '事务所');
  assert.match(page.contextBudget, /3021 \/ 10000/);
  page.api.request = async () => ({ stale: true });
  await page.showContext();
  assert.equal(page.contextStale, true);
  assert.equal(page.contextBudget, '');
  assert.equal(page.contextEntries.length, 0);
});

test('forgetting a memory invalidates echoes and retry data before any follow-up request', async () => {
  const page = setup();
  page.detailId = 'memory';
  page.detailContent = '旧记忆';
  page.memories = [{ id: 'memory', content: '旧记忆' }];
  page.messages = [{ id: 'reply', role: 'assistant', content: '旧回复' }];
  page.pendingText = '旧内容';
  page.pendingClientId = 'private';
  page.retryAvailable = true;
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async options => {
    assert.match(options.message, /所有会话.*助手回复/);
    return { index: 1 };
  } }) });
  page.api.request = async (_path, method) => {
    if (method === 'DELETE') { return { id: 'job', status: 'pending' }; }
    throw new Error('刷新失败');
  };
  await page.deleteMemory();
  assert.equal(page.detailId, '');
  assert.deepEqual(page.memories, []);
  assert.deepEqual(page.messages, []);
  assert.equal(page.pendingText, '');
  assert.equal(page.retryAvailable, false);
  assert.equal(page.working, false);
});

test('foreground history refresh leaves a partially written correction untouched', async () => {
  const page = setup();
  page.api.request = async path => {
    if (path.endsWith('/memory')) {
      return { id: 'memory', content: '原始内容', revision: 1, status: 'active', versions: [], evidence: [] };
    }
    if (path.endsWith('/messages')) { return []; }
    return { items: [{ id: 'memory', content: '原始内容' }] };
  };
  await page.selectMemory('memory');
  page.detailContent = '纠正到一半';
  page.appState.onApplicationBackground();
  page.appState.onApplicationForeground();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(page.detailContent, '纠正到一半');
});

test('a rejected memory toggle reverts the optimistic switch value', async () => {
  const page = setup();
  const update = deferred();
  page.api.request = () => update.promise;
  const toggling = page.setMemoryEnabled(false);
  assert.equal(page.memoryEnabled, false);
  update.reject(new Error('未保存'));
  await toggling;
  assert.equal(page.memoryEnabled, true);
  assert.equal(page.working, false);
  assert.equal(page.notice, '未保存');
});

test('an empty composer cannot create a conversation', async () => {
  const page = setup();
  page.input = '  ';
  page.conversationId = '';
  let requests = 0;
  page.api.request = async () => { requests++; return []; };
  await page.sendMessage();
  assert.equal(requests, 0);
});

test('resizing a chat switches navigation without resetting the current view or drafts', () => {
  const page = setup();
  page.tab = Page.Chat;
  page.chatPanel = 'scene';
  page.input = '明天再聊';
  page.sceneDraft = '晚风';
  for (const [width, height, side, compact] of [
    [360, 780, false, false], [320, 568, false, true], [680, 330, true, true],
    [1024, 700, true, false], [900, 1200, true, false], [360, 300, false, true],
  ]) {
    page.resizePage(width, height);
    assert.equal(page.sideNavigation, side);
    assert.equal(page.compactHeight, compact);
    assert.equal(page.tab, Page.Chat);
    assert.equal(page.chatPanel, 'scene');
    assert.equal(page.input, '明天再聊');
    assert.equal(page.sceneDraft, '晚风');
  }
});

test('chat panels are mutually exclusive and back dismisses the current panel', async () => {
  const page = setup();
  page.tab = Page.Chat;
  page.openChatPanel('tools');
  page.openChatPanel('scene');
  assert.equal(page.chatPanel, 'scene');
  assert.equal(page.onBackPress(), true);
  assert.equal(page.chatPanel, '');
  assert.equal(page.onBackPress(), false);
});

test('the system back action follows the role editor hierarchy and respects in-flight saves', () => {
  const page = setup();
  page.tab = Page.Characters;
  for (const [panel, previous] of [['entry', 'book'], ['bookOptions', 'book'], ['export', 'character']]) {
    page.rolePanel = panel;
    page.working = true;
    assert.equal(page.onBackPress(), true);
    assert.equal(page.rolePanel, panel);
    page.working = false;
    assert.equal(page.onBackPress(), true);
    assert.equal(page.rolePanel, previous);
    assert.equal(page.onBackPress(), true);
    assert.equal(page.rolePanel, '');
    assert.equal(page.onBackPress(), false);
  }
});

function manager() {
  const editor = new CompanionManager();
  editor.api = { token: 'account-a', request: async () => ({}) };
  editor.mounted = true;
  return editor;
}

test('character editor preserves six fields and sends the server revision on an update', async () => {
  const editor = manager();
  editor.fillCharacter({ ...character('reigen'), revision: 7 });
  editor.editName = '灵幻新隆';
  editor.editDescription = '咨询所老板';
  editor.editPersonality = '健谈但关照他人';
  editor.editScenario = '事务所日常';
  editor.editGreeting = '坐下慢慢说。';
  editor.editExamples = '原创示例';
  let saved;
  editor.api.request = async (path, method, body) => {
    if (method === 'PATCH') { saved = JSON.parse(body); return { ...character('reigen'), ...saved, revision: 8 }; }
    if (path === '/v1/characters') { return [{ ...character('reigen'), revision: 8 }]; }
    if (path === '/v1/worldbooks') { return []; }
    return { name: '聊天者', description: '', revision: 1 };
  };
  await editor.saveCharacter();
  assert.deepEqual(saved, { name: '灵幻新隆', description: '咨询所老板', personality: '健谈但关照他人', scenario: '事务所日常',
    first_mes: '坐下慢慢说。', mes_example: '原创示例', mode: 'roleplay', is_default: false, revision: 7 });
  assert.equal(editor.editRevision, 8);
});

test('worldbook entry edits normalize Chinese aliases and refresh the containing book revision', async () => {
  const editor = manager();
  editor.bookId = 'book';
  editor.bookRevision = 3;
  editor.entryId = 'entry';
  editor.entryRevision = 2;
  editor.entryTitle = '事务所';
  editor.entryKeywords = ' 事务所，灵能相談所,\n ';
  editor.entryContent = '场景设定';
  let fields;
  editor.api.request = async (path, method, body) => {
    if (method === 'PATCH') { fields = JSON.parse(body); return { id: 'entry', revision: 3 }; }
    if (path === '/v1/worldbooks/book') { return { id: 'book', name: '设定', revision: 4, scan_depth: 8, token_budget: 1200, enabled: true, entries: [] }; }
    if (path === '/v1/characters' || path === '/v1/worldbooks') { return []; }
    return { name: '聊天者', description: '', revision: 1 };
  };
  await editor.saveEntry();
  assert.deepEqual(fields.keywords, ['事务所', '灵能相談所']);
  assert.equal(fields.revision, 2);
  assert.equal(editor.bookRevision, 4);
  assert.equal(editor.entryId, '');
});

test('V2 import submits JSON as data and surfaces unsupported-feature warnings', async () => {
  const editor = manager();
  const card = { spec: 'chara_card_v2', spec_version: '2.0', data: { name: '角色', system_prompt: 'untrusted imported field' } };
  editor.cardJson = JSON.stringify(card);
  let imported;
  let notice = '';
  editor.onNotice = value => { notice = value; };
  editor.api.request = async (path, method, body) => {
    if (path === '/v1/characters/import') { imported = JSON.parse(body); return { character: character('imported'), warnings: ['system_prompt未生效'] }; }
    if (path === '/v1/characters') { return [character('imported')]; }
    if (path === '/v1/worldbooks') { return []; }
    return { name: '聊天者', description: '', revision: 1 };
  };
  await editor.exchangeCard(true);
  assert.deepEqual(imported, { card });
  assert.match(notice, /system_prompt未生效/);
  assert.equal(editor.editId, 'imported');
});

test('editor ignores a late account reload after disconnect or account replacement', async () => {
  const editor = manager();
  const response = deferred();
  editor.api.request = async path => {
    if (path === '/v1/characters') { return response.promise; }
    if (path === '/v1/worldbooks') { return []; }
    return { name: '旧账号资料', description: '', revision: 1 };
  };
  const loading = editor.reload();
  editor.api.token = 'account-b';
  editor.characters = [character('new-account')];
  response.resolve([character('old-account')]);
  await loading;
  assert.equal(editor.characters[0].id, 'new-account');
  assert.equal(editor.personaName, '');
});

test('leaving the editor while an operation finishes still releases the parent busy state', async () => {
  const editor = manager();
  const response = deferred();
  const states = [];
  editor.onWorking = value => { states.push(value); };
  const running = editor.run(() => response.promise);
  editor.aboutToDisappear();
  response.resolve();
  await running;
  assert.deepEqual(states, [true, false]);
  assert.equal(editor.working, false);
});

test('saving only persona description leaves the account label unconfirmed as a preferred name', async () => {
  const editor = manager();
  editor.editPersonaName('未保存的称呼');
  let saved;
  editor.api.request = async (path, method, body) => {
    if (method === 'PATCH') {
      saved = JSON.parse(body);
      return { name: '账号标签', description: saved.description, revision: 5 };
    }
    if (path === '/v1/characters' || path === '/v1/worldbooks') { return []; }
    return { name: '账号标签', description: '', revision: 4 };
  };
  await editor.reload();
  editor.personaDescription = '今天先听我说';
  await editor.savePersona();
  assert.deepEqual(saved, { description: '今天先听我说', revision: 4 });
  assert.equal(editor.personaName, '账号标签');
  assert.equal(editor.personaRevision, 5);
});

test('a partial history switch never pairs the new conversation with the old messages', async () => {
  const page = setup();
  page.chatPanel = 'history';
  page.messages = [{ id: 'previous', content: '原会话消息' }];
  page.input = '原会话草稿';
  page.sceneDraft = '原场景';
  page.api.request = async path => {
    if (path.endsWith('/messages')) { throw new Error('获取消息失败'); }
    return { id: 'other', character_id: 'other', scene: '新场景', scene_revision: 2 };
  };
  await page.openConversation('other');
  assert.equal(page.conversationId, 'conversation');
  assert.equal(page.characterId, 'companion');
  assert.equal(page.input, '原会话草稿');
  assert.equal(page.messages[0].id, 'previous');
  assert.equal(page.sceneDraft, '原场景');
  assert.equal(page.chatPanel, 'history');
  assert.equal(page.working, false);
});

test('a failed role switch keeps the original history, role and retry scope', async () => {
  const page = setup();
  page.conversations = [{ id: 'conversation' }];
  page.pendingClientId = 'old-id';
  page.retryAvailable = true;
  page.api.request = async path => {
    if (path === '/v1/characters') { return [character('other')]; }
    throw new Error('角色历史暂时不可用');
  };
  await page.chooseCharacter('other');
  assert.equal(page.characterId, 'companion');
  assert.equal(page.conversationId, 'conversation');
  assert.equal(page.conversations[0].id, 'conversation');
  assert.equal(page.pendingClientId, 'old-id');
  assert.equal(page.retryAvailable, true);
});

test('a failed final memory read rolls back both role and conversation switches', async () => {
  for (const target of ['character', 'history']) {
    const page = setup();
    page.characters = [character('companion', 'companion')];
    page.messages = [{ id: 'original' }];
    page.memories = [{ id: 'own-memory' }];
    page.input = '先别清掉';
    page.retryAvailable = true;
    const info = { id: 'next', character_id: 'other', mode: 'roleplay' };
    page.api.request = async path => {
      if (path === '/v1/characters') { return [character('other')]; }
      if (path.startsWith('/v1/conversations?')) { return [info]; }
      if (path.endsWith('/messages')) { return [{ id: 'new' }]; }
      if (path.startsWith('/v1/memories?') && path.includes('character_id=other')) { throw new Error('记忆请求失败'); }
      return info;
    };
    if (target === 'character') { await page.chooseCharacter('other'); } else { await page.openConversation('next'); }
    assert.equal(page.notice, '记忆请求失败');
    assert.equal(page.characterId, 'companion');
    assert.equal(page.conversationId, 'conversation');
    assert.equal(page.input, '先别清掉');
    assert.equal(page.retryAvailable, true);
    assert.equal(page.messages[0].id, 'original');
    assert.equal(page.memories[0].id, 'own-memory');
  }
});

test('creating a conversation for the first message does not consume the next draft', async () => {
  const page = setup();
  page.conversationId = '';
  page.input = '第一条';
  const created = deferred();
  const sent = [];
  page.api.chat = async (id, text) => { sent.push([id, text]); };
  page.api.request = async (path, method) => method === 'POST' ? created.promise :
    path.startsWith('/v1/memories?') ? { items: [] } : [];
  const sending = page.sendMessage();
  page.input = '还在写第二条';
  created.resolve({ id: 'first', character_id: 'companion' });
  await sending;
  assert.deepEqual(sent, [['first', '第一条']]);
  assert.equal(page.input, '还在写第二条');
});

test('new conversations preserve memories and drafts for the same role, and reset conversation panels', async () => {
  const page = setup();
  page.memories = [{ id: 'keep' }];
  page.newMemory = '正在记录的内容';
  page.chatPanel = 'history';
  page.contextEntries = [{ id: 'old-context' }];
  page.api.request = async (_path, method) => method === 'POST'
    ? { id: 'next', character_id: 'companion', scene_revision: 1 } : [];
  await page.createConversation();
  assert.equal(page.memories[0].id, 'keep');
  assert.equal(page.newMemory, '正在记录的内容');
  assert.equal(page.conversations[0].id, 'next');
  assert.equal(page.chatPanel, '');
  assert.deepEqual(page.contextEntries, []);
});

test('streaming changes only the live reply, even when a generation is interrupted offline', async () => {
  const page = setup();
  const result = deferred();
  let receive;
  page.input = '想聊天';
  page.api.request = async () => { throw new Error('已离线'); };
  page.api.chat = (_id, _text, _request, onEvent) => { receive = onEvent; return result.promise; };
  const sending = page.sendMessage();
  const rows = page.messages;
  receive('token', { text: '你' });
  receive('token', { text: '好' });
  assert.equal(page.replyPreview, '你好');
  assert.equal(page.messages, rows);
  result.reject(new Error('回复中断'));
  await sending;
  assert.equal(page.replyPreview, '');
  assert.equal(page.retryAvailable, true);
  assert.equal(page.messages.some(message => message.id.startsWith('draft-')), false);
});

test('deleting a message preserves the conversation scene and its revision', async () => {
  const page = setup();
  page.sceneDraft = '咖啡店';
  page.sceneRevision = 7;
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: 1 }) }) });
  await page.deleteChat('message', 'old');
  assert.equal(page.sceneDraft, '咖啡店');
  assert.equal(page.sceneRevision, 7);
});

test('deletion invalidates removed conversation and cached titles even if the refresh fails', async () => {
  const page = setup();
  page.conversations = [{ id: 'conversation', title: '旧会话' }];
  page.messages = [{ id: 'msg', content: '旧内容' }];
  page.input = '未发出的草稿';
  page.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => ({ index: 1 }) }) });
  page.api.request = async (_path, method) => {
    if (method === 'DELETE') { return { id: 'cleanup' }; }
    throw new Error('刷新失败');
  };
  await page.deleteChat('conversation');
  assert.equal(page.conversationId, '');
  assert.deepEqual(page.conversations, []);
  assert.deepEqual(page.messages, []);
  assert.equal(page.input, '');
});

test('a failed connection cannot leave private role and conversation state on screen', async () => {
  const page = setup();
  page.endpoint = 'https://example.com';
  page.connectionToken = 'token';
  page.api.request = async path => {
    if (path === '/v1/me') { return { provider: 'demo', memory_enabled: false }; }
    if (path === '/v1/model-settings') { return modelSettings(true); }
    if (path === '/v1/characters') { return [character('private', 'companion', true)]; }
    if (path.startsWith('/v1/conversations?')) { return [{ id: 'private-chat', character_id: 'private', scene: '私密' }]; }
    throw new Error('连接失败');
  };
  await page.connect();
  assert.equal(page.connected, false);
  assert.equal(page.characterName, '心伴');
  assert.equal(page.sceneDraft, '');
  assert.equal(page.conversationId, '');
  assert.deepEqual(page.conversations, []);
  assert.deepEqual(page.characters, []);
  assert.equal(page.api.token, '');
});

test('memory filters operate on the current role and preserve superseded items as read-only', async () => {
  const page = setup();
  page.memories = ['candidate', 'active', 'superseded'].map(status => ({ id: status, status }));
  for (const status of ['candidate', 'active', 'superseded']) {
    page.memoryFilter = status;
    assert.deepEqual(page.visibleMemories().map(item => item.id), [status]);
  }
  page.detailId = 'superseded';
  page.detailStatus = 'superseded';
  page.detailContent = '不能修改';
  let writes = 0;
  page.api.request = async () => { writes++; };
  await page.saveMemory();
  await page.saveMemory(true);
  assert.equal(writes, 0);
  page.clearRoleContext();
  assert.equal(page.memoryFilter, 'all');
});

test('character switch reloads the new binding target instead of the previously edited card', async () => {
  const editor = manager();
  editor.fillCharacter(character('first'));
  editor.characterId = 'second';
  editor.api.request = async path => {
    if (path === '/v1/characters') { return [character('first'), character('second')]; }
    if (path === '/v1/worldbooks') { return []; }
    return { name: '用户', description: '', revision: 1 };
  };
  await editor.reloadForScope();
  assert.equal(editor.editId, 'second');
});

test('invalid entry or book fields never issue a request', async () => {
  const editor = manager();
  let requests = 0;
  editor.api.request = async () => { requests++; throw new Error('不应提交'); };
  editor.bookName = '设定';
  editor.scanDepth = '51';
  await editor.saveBook();
  editor.scanDepth = '8';
  editor.tokenBudget = '';
  await editor.saveBook();
  editor.bookId = 'book';
  editor.entryTitle = '背景';
  editor.entryContent = '故事';
  await editor.saveEntry();
  editor.entryKeywords = '街道';
  editor.entryPriority = '-10001';
  await editor.saveEntry();
  assert.equal(requests, 0);
  assert.equal(editor.working, false);
});

test('only a confirmed manual profile refresh replaces unsaved edits and their revision', async () => {
  const editor = manager();
  editor.section = 2;
  editor.onError = error => assert.fail(error);
  editor.editPersonaName('草稿');
  editor.personaRevision = 1;
  let answer = 0;
  let prompts = 0;
  editor.getUIContext = () => ({ getPromptAction: () => ({ showDialog: async () => { prompts++; return { index: answer }; } }) });
  editor.api.request = async path => path === '/v1/persona' ? { name: '新称呼', description: '', revision: 2 } : [];
  await editor.refresh();
  assert.equal(prompts, 0);
  assert.equal(editor.personaName, '草稿');
  await editor.refreshFromHeader();
  assert.equal(editor.personaRevision, 1);
  assert.equal(editor.personaName, '草稿');
  answer = 1;
  await editor.refreshFromHeader();
  assert.equal(prompts, 2);
  assert.equal(editor.personaRevision, 2);
  assert.equal(editor.personaName, '新称呼');
  assert.equal(editor.personaNameEdited, false);
});

test('explicit persona name edits send renamed or empty values and are not repeated on description saves', async () => {
  const editor = manager();
  const saved = [];
  editor.personaRevision = 1;
  editor.api.request = async (_path, _method, body) => {
    const fields = JSON.parse(body);
    saved.push(fields);
    return { name: fields.name ?? editor.personaName, description: fields.description, revision: fields.revision + 1 };
  };
  editor.editPersonaName(' 小周 ');
  await editor.savePersona();
  assert.deepEqual(saved[0], { name: '小周', description: '', revision: 1 });
  assert.equal(editor.personaName, '小周');
  editor.personaDescription = '换一个话题';
  await editor.savePersona();
  assert.deepEqual(saved[1], { description: '换一个话题', revision: 2 });
  editor.editPersonaName('  ');
  await editor.savePersona();
  assert.deepEqual(saved[2], { name: '', description: '换一个话题', revision: 3 });
  assert.equal(editor.personaName, '');
});
