import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setImmediate } from 'node:timers/promises';
import { test } from 'node:test';
import ts from 'typescript';

// Run the production client against a small NetworkKit substitute. The SDK
// exposes status and dataEnd separately, so test both valid delivery orders.
function compile(path, dependencies) {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
    reportDiagnostics: true,
  });
  assert.equal(compiled.diagnostics.length, 0);
  const module = { exports: {} };
  new Function('require', 'module', 'exports', compiled.outputText)(name => {
    assert.ok(name in dependencies, `Unexpected dependency: ${name}`);
    return dependencies[name];
  }, module, module.exports);
  return module.exports;
}

const parser = compile('../apps/harmony/entry/src/main/ets/services/SseParser.ets', {});

class MockRequest {
  handlers = new Map();
  destroyCount = 0;
  stream = new Promise((resolve, reject) => {
    this.resolveStatus = resolve;
    this.rejectStatus = reject;
  });
  response = Promise.resolve({ responseCode: 200, result: '{}' });

  on(event, callback) { this.handlers.set(event, callback); }
  off(event) { this.handlers.delete(event); }
  destroy() { this.destroyCount++; }
  requestInStream(url, options) {
    this.url = url;
    this.options = options;
    return this.stream;
  }
  request(url, options) {
    this.url = url;
    this.options = options;
    return this.response;
  }
  emit(event, data) { this.handlers.get(event)?.(data); }
  text(text) { this.emit('dataReceive', new TextEncoder().encode(text).buffer); }
}

function setup(response = { responseCode: 200, result: '{}' }) {
  const requests = [];
  const { ApiClient, ApiError } = compile('../apps/harmony/entry/src/main/ets/services/ApiClient.ets', {
    '@kit.NetworkKit': {
      http: {
        createHttp: () => {
          const request = new MockRequest();
          request.response = Promise.resolve(response);
          requests.push(request);
          return request;
        },
        RequestMethod: { GET: 'GET', POST: 'POST', PUT: 'PUT', DELETE: 'DELETE' },
        HttpDataType: { STRING: 'STRING' },
      },
    },
    '@kit.ArkTS': {
      util: {
        TextDecoder: {
          create: (...args) => {
            const decoder = new TextDecoder(...args);
            return { decodeToString: (bytes, options) => decoder.decode(bytes, options) };
          },
        },
      },
    },
    './SseParser': parser,
  });
  const client = new ApiClient();
  client.baseUrl = 'https://robot.example.org';
  client.token = 'test-connection-token';
  return { client, requests, ApiError };
}

const completed = 'event: completed\ndata: {}\n\n';
const token = text => `event: token\ndata: ${JSON.stringify({ text })}\n\n`;

test('ordinary chat keeps the legacy body, and special modes require explicit consent', async () => {
  const { client, requests } = setup();
  const common = { content: '关键词', client_id: 'key' };
  for (const [mode, expected] of [
    ['off', { ...common, remember: true }],
    ['auto', { ...common, remember: false, web_mode: 'auto' }],
    ['search', { ...common, remember: false, web_mode: 'search' }],
    ['private', { ...common, remember: false, private_turn: true }],
  ]) {
    const chat = client.chat('chat', common.content, common.client_id, () => {}, mode);
    const request = requests.at(-1);
    assert.deepEqual(JSON.parse(request.options.extraData), expected);
    request.resolveStatus(200);
    request.text(completed);
    request.emit('dataEnd');
    await chat;
  }
  await assert.rejects(client.chat('chat', common.content, common.client_id, () => {}, 'bad-mode'), /发送模式/);
  assert.equal(requests.length, 4);
});

test('ordinary chat makes opt-out explicit on servers that infer web intent', async () => {
  const { client, requests } = setup();
  const chat = client.chat('chat', '帮我搜索天气', 'chat-only', () => {}, 'off', true);
  const request = requests[0];
  assert.deepEqual(JSON.parse(request.options.extraData), {
    content: '帮我搜索天气', client_id: 'chat-only', remember: true, web_mode: 'off',
  });
  request.resolveStatus(200);
  request.text(completed);
  request.emit('dataEnd');
  await chat;
});

test('status and completed citations survive fragmented web events', async () => {
  const { client, requests } = setup();
  const sources = [{ title: '公共预报', url: 'https://example.org/weather' }];
  const events = [];
  const chat = client.chat('chat', '天气', 'web-1', (event, payload) => events.push([event, payload]), 'search');
  const request = requests[0];
  request.resolveStatus(200);
  const stream = 'event: web\ndata: {"status":"searching"}\n\n' + token('晴天') +
    'event: completed\ndata: ' + JSON.stringify({ sources }) + '\n\n';
  for (const byte of new TextEncoder().encode(stream)) {
    request.emit('dataReceive', Uint8Array.of(byte).buffer);
  }
  request.emit('dataEnd');
  await chat;
  assert.deepEqual(events, [['web', { status: 'searching' }], ['token', { text: '晴天' }], ['completed', { sources }]]);
});

test('a connection never dispatches a token over plaintext LAN or an ambiguous address', async () => {
  const { client, requests } = setup();
  for (const url of ['http://192.168.1.10:8000', 'http://10.0.0.5', 'http://localhost.other',
    'http://127.0.0.1@evil', 'https://x@example.org', 'https://example.org/?token=x']) {
    client.baseUrl = url;
    await assert.rejects(client.request('/v1/me'), /HTTPS/);
    await assert.rejects(client.chat('chat', 'body', 'id', () => {}), /HTTPS/);
  }
  assert.equal(requests.length, 0);
  for (const url of ['http://127.0.0.1:8000', 'http://localhost:8000', 'https://example.org/robot']) {
    client.baseUrl = url;
    await client.request('/v1/me');
  }
  assert.equal(requests.length, 3);
});

test('HTTP status arriving first keeps receiving split Chinese tokens until dataEnd', async () => {
  const { client, requests } = setup();
  const events = [];
  let finished = false;
  const chat = client.chat('conversation', '你好', 'message-1', (event, payload) => {
    events.push({ event, payload });
  }).then(() => { finished = true; });
  const request = requests[0];
  request.resolveStatus(200);
  await setImmediate();
  assert.equal(finished, false);
  assert.equal(request.destroyCount, 0);
  const bytes = new TextEncoder().encode(token('你好🌱') + completed);
  for (const byte of bytes) { request.emit('dataReceive', Uint8Array.of(byte).buffer); }
  await setImmediate();
  assert.equal(finished, false);
  request.emit('dataEnd');
  await chat;
  assert.deepEqual(events.map(item => item.event), ['token', 'completed']);
  assert.equal(events[0].payload.text, '你好🌱');
  assert.equal(request.destroyCount, 1);
  assert.equal(request.handlers.size, 0);
  assert.equal(JSON.parse(request.options.extraData).client_id, 'message-1');
});

test('dataEnd arriving before HTTP status waits for both signals', async () => {
  const { client, requests } = setup();
  let finished = false;
  const chat = client.chat('conversation', 'hello', 'message-2', () => {})
    .then(() => { finished = true; });
  const request = requests[0];
  request.text(completed);
  request.emit('dataEnd');
  await setImmediate();
  assert.equal(finished, false);
  request.resolveStatus(200);
  await chat;
  assert.equal(request.destroyCount, 1);
});

test('a disconnected stream never reports partial text as a completed reply', async () => {
  const { client, requests } = setup();
  const chat = client.chat('conversation', 'hello', 'message-3', () => {});
  const rejected = assert.rejects(chat, /回复尚未完成/);
  requests[0].resolveStatus(200);
  requests[0].text(token('部分回复'));
  requests[0].emit('dataEnd');
  await rejected;
  assert.equal(requests[0].destroyCount, 1);
});

test('cancel settles without waiting for native request and ignores late callbacks', async () => {
  const { client, requests } = setup();
  const events = [];
  const chat = client.chat('conversation', 'hello', 'message-4', event => { events.push(event); });
  const rejected = assert.rejects(chat, /已停止回复/);
  const request = requests[0];
  const lateData = request.handlers.get('dataReceive');
  const lateEnd = request.handlers.get('dataEnd');
  client.cancel();
  client.cancel();
  await rejected;
  lateData(new TextEncoder().encode(token('旧回复') + completed).buffer);
  lateEnd();
  request.resolveStatus(200);
  await setImmediate();
  assert.deepEqual(events, []);
  assert.equal(request.destroyCount, 1);
});

test('replacing a cancelled stream cannot release or contaminate its successor', async () => {
  const { client, requests } = setup();
  const oldEvents = [];
  const oldChat = client.chat('old', 'hello', 'old-message', event => { oldEvents.push(event); });
  const oldRejected = assert.rejects(oldChat, /已停止回复/);
  const oldData = requests[0].handlers.get('dataReceive');
  const nextEvents = [];
  const nextChat = client.chat('new', 'hello', 'new-message', event => { nextEvents.push(event); });
  await oldRejected;
  oldData(new TextEncoder().encode(token('迟到') + completed).buffer);
  requests[0].rejectStatus(new Error('native request cancelled'));
  await setImmediate();
  assert.equal(requests[1].destroyCount, 0);
  requests[1].resolveStatus(200);
  requests[1].text(token('新回复') + completed);
  requests[1].emit('dataEnd');
  await nextChat;
  assert.deepEqual(oldEvents, []);
  assert.deepEqual(nextEvents, ['token', 'completed']);
  assert.equal(requests[1].destroyCount, 1);
});

test('stream HTTP errors expose their status even without a body-end callback', async () => {
  for (const status of [401, 409, 503]) {
    const { client, requests, ApiError } = setup();
    const chat = client.chat('conversation', 'hello', 'message-5', () => {});
    const rejected = assert.rejects(chat, error => error instanceof ApiError && error.statusCode === status);
    requests[0].resolveStatus(status);
    await rejected;
    assert.equal(requests[0].destroyCount, 1);
  }
});

test('a delayed context budget error explains how to shorten the request', async () => {
  const { client, requests, ApiError } = setup();
  const chat = client.chat('conversation', 'hello', 'too-long', () => {});
  const rejected = assert.rejects(chat, error =>
    error instanceof ApiError && error.statusCode === 422 && /缩短消息或角色设定/.test(error.message));
  requests[0].resolveStatus(422);
  await setImmediate();
  requests[0].text(JSON.stringify({ detail: '上下文超出预算，请缩短本条消息或角色设定' }));
  requests[0].emit('dataEnd');
  await rejected;
  assert.equal(requests[0].destroyCount, 1);
});

test('server error and malformed JSON terminate a stream and release the request', async () => {
  for (const data of ['event: error\ndata: {"message":"模型暂不可用"}\n\n',
    'event: token\ndata: not-json\n\n']) {
    const { client, requests } = setup();
    const chat = client.chat('conversation', 'hello', 'message-6', () => {});
    const rejected = assert.rejects(chat, /模型暂不可用|回复解析失败/);
    requests[0].text(data);
    await rejected;
    assert.equal(requests[0].destroyCount, 1);
  }
});

test('native transport failure releases the request without waiting for dataEnd', async () => {
  const { client, requests } = setup();
  const chat = client.chat('conversation', 'hello', 'message-7', () => {});
  const rejected = assert.rejects(chat, /连接超时/);
  requests[0].rejectStatus(Object.assign(new Error('timeout'), { code: 2300028 }));
  await rejected;
  assert.equal(requests[0].destroyCount, 1);
});

test('ordinary requests preserve HTTP status for callers and always release resources', async () => {
  for (const status of [401, 409, 503]) {
    const { client, requests, ApiError } = setup({ responseCode: status, result: '{}' });
    const request = client.request('/v1/me');
    await assert.rejects(request, error => error instanceof ApiError && error.statusCode === status);
    assert.equal(requests[0].destroyCount, 1);
  }
});

test('a webpage at the supplied API address shows a useful error without echoing its contents', async () => {
  const { client, requests } = setup({ responseCode: 200, result: '<html>private-proxy-message</html>' });
  await assert.rejects(client.request('/v1/me'), error =>
    /服务地址/.test(error.message) && !error.message.includes('private-proxy-message'));
  assert.equal(requests[0].destroyCount, 1);
});

test('bodyless GET and DELETE omit empty extraData while JSON mutations preserve it', async () => {
  const { client, requests } = setup();
  await client.request('/v1/memories', 'GET');
  await client.request('/v1/memories/memory', 'DELETE');
  const body = JSON.stringify({ content: '称呼小周', revision: 1 });
  await client.request('/v1/memories/memory', 'PATCH', body);
  assert.equal(requests[0].options.extraData, undefined);
  assert.equal(requests[1].options.extraData, undefined);
  assert.equal(requests[2].options.extraData, body);
  assert.ok(requests.every(request => request.destroyCount === 1));
});

test('model-key errors use known codes without displaying arbitrary upstream details', async () => {
  for (const [detail, expected] of [
    ['model_key_required', /配置你自己的/],
    ['model_key_invalid', /验证未通过/],
    ['model_key_insufficient_balance', /模型账户余额不足/],
    ['model_key_verification_failed', /原有配置未更改/],
    ['model_settings_https_required', /HTTPS/],
    ['model_settings_demo_user', /独立连接口令/],
    ['model_key_storage_unavailable', /无法保存密钥/],
    ['model_key_changed', /重新连接确认后再试/],
  ]) {
    const status = detail === 'model_key_changed' ? 409 : detail === 'model_key_insufficient_balance' ? 402 : 400;
    const { client } = setup({ responseCode: status, result: JSON.stringify({ detail }) });
    await assert.rejects(client.request('/v1/model-settings', 'PUT', '{"api_key":"test-only"}'),
      error => error.statusCode === status && error.errorCode === detail && expected.test(error.message));
  }
  const { client } = setup({ responseCode: 502, result: '{"detail":"secret-do-not-display"}' });
  await assert.rejects(client.request('/v1/model-settings'), error => !error.message.includes('secret'));
});

test('key validation has its own longer timeout and clearing never sends an empty body', async () => {
  const { client, requests } = setup();
  await client.request('/v1/model-settings', 'PUT', '{"api_key":"test-only"}');
  await client.request('/v1/model-settings', 'DELETE');
  assert.equal(requests[0].options.readTimeout, 120000);
  assert.equal(requests[1].options.readTimeout, 30000);
  assert.equal(requests[1].options.extraData, undefined);
});

test('missing personal key is recognizable when its JSON body arrives before or after status', async () => {
  for (const statusFirst of [true, false]) {
    const { client, requests } = setup();
    const chat = client.chat('conversation', 'hello', 'message-key', () => {});
    const rejected = assert.rejects(chat, error =>
      error.statusCode === 409 && error.errorCode === 'model_key_required' && /设置页/.test(error.message));
    const request = requests[0];
    if (statusFirst) { request.resolveStatus(409); await setImmediate(); }
    request.text('{"detail":"model_key_required"}');
    request.emit('dataEnd');
    if (!statusFirst) { request.resolveStatus(409); }
    await rejected;
    assert.equal(request.destroyCount, 1);
  }
});
