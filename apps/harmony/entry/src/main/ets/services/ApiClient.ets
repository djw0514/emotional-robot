import { http } from '@kit.NetworkKit';
import { util } from '@kit.ArkTS';
import { BusinessError } from '@kit.BasicServicesKit';
import { ApiErrorResult, StreamPayload } from '../models/Types';
import { SseEvent, SseParser } from './SseParser';

// Validate both before login and at dispatch. Only a device-local USB tunnel
// can carry an unencrypted request. Reject URLs with userinfo, query or fragment.
export function trustedServiceAddress(address: string): boolean {
  return /^https:\/\/[^\/\s?#@\\]+(\/[^\s?#\\]*)?$/.test(address) ||
    /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(address);
}

export class ApiError extends Error {
  statusCode: number;
  errorCode: string;

  constructor(statusCode: number, message: string, errorCode: string = '') {
    super(message);
    this.statusCode = statusCode;
    this.errorCode = errorCode;
  }
}

export class ApiClient {
  baseUrl: string = '';
  token: string = '';
  private active: http.HttpRequest | undefined = undefined;
  private cancelActive: (() => void) | undefined = undefined;

  private responseError(code: number, body: string = ''): ApiError {
    let detail: string = '';
    try {
      const parsed: ApiErrorResult = JSON.parse(body) as ApiErrorResult;
      if (typeof parsed.detail === 'string') { detail = parsed.detail; }
    } catch (_) {}
    if (detail === 'model_key_required') { return new ApiError(code, '请到设置页配置你自己的 DeepSeek API Key 后再聊天', detail); }
    if (detail === 'model_key_invalid') { return new ApiError(code, 'API Key 验证未通过，请检查密钥是否正确、有效', detail); }
    if (detail === 'model_key_insufficient_balance') { return new ApiError(code, '模型账户余额不足，请核对余额或更换 API Key', detail); }
    if (detail === 'model_key_verification_failed') { return new ApiError(code, '暂时无法验证 API Key，请稍后重试；原有配置未更改', detail); }
    if (detail === 'model_settings_https_required') { return new ApiError(code, '请通过 HTTPS 或 USB 本地连接配置 API Key', detail); }
    if (detail === 'model_settings_demo_user') { return new ApiError(code, '请使用自己的独立连接口令，演示账号不能配置 API Key', detail); }
    if (detail === 'model_settings_unavailable') { return new ApiError(code, '服务暂未开放个人 API Key 配置，请联系服务管理员', detail); }
    if (detail === 'model_key_storage_unavailable') { return new ApiError(code, '服务暂时无法保存密钥，请联系服务管理员；原有配置未更改', detail); }
    if (detail === 'model_key_changed') { return new ApiError(code, '密钥配置已在其他操作中更改，请重新连接确认后再试', detail); }
    if (detail === 'web_disabled') { return new ApiError(code, '当前服务未开启联网功能，请改用普通消息', detail); }
    if (detail === 'web_empty') { return new ApiError(code, '没有找到相关资料，请换个关键词', detail); }
    if (detail === 'web_unavailable') { return new ApiError(code, '联网服务暂不可用，请稍后再试', detail); }
    if (code === 422 && detail.startsWith('请检查搜索内容')) {
      return new ApiError(code, '请去掉密钥、私有链接等敏感信息，单次搜索限 512 字');
    }
    if (code === 401 || code === 403) { return new ApiError(code, '连接口令无效，请核对后重新连接'); }
    if (code === 409) { return new ApiError(code, '内容已变化或消息已提交，请刷新后重试'); }
    if (code === 413 || (code === 422 && detail === '上下文超出预算，请缩短本条消息或角色设定')) {
      return new ApiError(code, '内容过长，请缩短消息或角色设定后再发送');
    }
    if (code === 422) { return new ApiError(code, '提交内容不符合要求，请检查后重试'); }
    return new ApiError(code, '服务暂时不可用，请稍后重试');
  }

  private networkError(error: Error): Error {
    const code: number = (error as BusinessError).code;
    if (code === 2300997) { return new Error('系统阻止了 HTTP 连接，请检查调试网络配置或使用 HTTPS'); }
    if (code === 2300028) { return new Error('连接超时，请检查网络和服务地址后重试'); }
    return new Error('连接中断，请检查网络和服务地址后重试');
  }

  async request<T>(path: string, method: http.RequestMethod = http.RequestMethod.GET,
    body: string = ''): Promise<T> {
    if (!trustedServiceAddress(this.baseUrl)) { throw new Error('请使用 HTTPS 或 USB 本地连接'); }
    const request: http.HttpRequest = http.createHttp();
    try {
      const response: http.HttpResponse = await request.request(this.baseUrl + path, {
        method: method,
        header: { 'Authorization': 'Bearer ' + this.token, 'Content-Type': 'application/json' },
        // API 26 rejects empty extraData for bodyless requests such as DELETE.
        extraData: body.length > 0 ? body : undefined,
        expectDataType: http.HttpDataType.STRING,
        usingCache: false,
        connectTimeout: 10000,
        readTimeout: path === '/v1/model-settings' && method === http.RequestMethod.PUT ? 120000 : 30000
      }).catch((error: Error): Promise<http.HttpResponse> => {
        return Promise.reject(this.networkError(error));
      });
      if (response.responseCode < 200 || response.responseCode >= 300) {
        throw this.responseError(response.responseCode, response.result as string);
      }
      try {
        return JSON.parse(response.result as string) as T;
      } catch (_) {
        throw new Error('服务响应格式不正确，请检查服务地址是否完整');
      }
    } finally {
      request.destroy();
    }
  }

  cancel(): void {
    if (this.cancelActive) { this.cancelActive(); }
  }

  async chat(conversationId: string, content: string, clientId: string,
    onEvent: (event: string, payload: StreamPayload) => void, mode: string = 'off',
    webEnabled: boolean = false): Promise<void> {
    if (!trustedServiceAddress(this.baseUrl)) { throw new Error('请使用 HTTPS 或 USB 本地连接'); }
    // Keep ordinary messages compatible with older, strict request schemas.
    let body: string = '';
    if (mode === 'off') {
      // New servers infer intent only for clients that omit this field.
      body = webEnabled ? JSON.stringify({ content: content, client_id: clientId, remember: true, web_mode: 'off' }) :
        JSON.stringify({ content: content, client_id: clientId, remember: true });
    } else if (mode === 'private') {
      body = JSON.stringify({ content: content, client_id: clientId, remember: false, private_turn: true });
    } else if (mode === 'auto' || mode === 'search') {
      body = JSON.stringify({ content: content, client_id: clientId, remember: false, web_mode: mode });
    } else {
      throw new Error('发送模式已变化，请重新选择');
    }
    this.cancel();
    const request: http.HttpRequest = http.createHttp();
    this.active = request;
    // Status and body completion are separate platform callbacks. Neither callback
    // alone proves that the final SSE event has reached the page.
    await new Promise<void>((resolve, reject) => {
      const decoder: util.TextDecoder = util.TextDecoder.create('utf-8', { fatal: false });
      let settled: boolean = false;
      let ended: boolean = false;
      let completed: boolean = false;
      let responseCode: number = 0;
      let responsePreview: string = '';
      let errorTimer: number = 0;
      const timer: number = setTimeout((): void => {
        fail(new Error('回复等待超时，请检查网络后重试'));
      }, 135000);
      const cleanup = (): void => {
        clearTimeout(timer);
        if (errorTimer) { clearTimeout(errorTimer); }
        if (this.active === request) {
          this.active = undefined;
          this.cancelActive = undefined;
        }
        // A destroy racing with a native network failure must not prevent the
        // promise from settling. Late callbacks are also guarded by settled.
        try {
          request.off('dataReceive');
          request.off('dataEnd');
        } catch (_) {}
        try { request.destroy(); } catch (_) {}
      };
      const fail = (error: Error | ApiError): void => {
        if (settled) { return; }
        settled = true;
        cleanup();
        reject(error);
      };
      const finish = (): void => {
        if (settled || !ended || responseCode === 0) { return; }
        if (responseCode !== 200) {
          fail(this.responseError(responseCode, responsePreview));
          return;
        }
        if (!completed) {
          fail(new Error('连接已断开，回复尚未完成，请刷新会话后重试'));
          return;
        }
        settled = true;
        cleanup();
        resolve();
      };
      this.cancelActive = (): void => { fail(new Error('已停止回复')); };
      const parser: SseParser = new SseParser((event: SseEvent): void => {
        if (settled || this.active !== request) { return; }
        const payload: StreamPayload = JSON.parse(event.data) as StreamPayload;
        if (event.event === 'completed') { completed = true; }
        onEvent(event.event, payload);
        if (event.event === 'error') {
          fail(new Error(payload.message ? payload.message : '回复中断，请重试'));
        }
      });
      try {
        request.on('dataReceive', (chunk: ArrayBuffer): void => {
          if (settled || ended || this.active !== request) { return; }
          try {
            const text: string = decoder.decodeToString(new Uint8Array(chunk), { stream: true });
            responsePreview = (responsePreview + text).slice(0, 4096);
            if (responseCode === 0 || responseCode === 200) { parser.feed(text); }
          } catch (_) {
            fail(new Error('回复解析失败，请刷新会话后重试'));
          }
        });
        request.on('dataEnd', (): void => {
          if (settled || ended || this.active !== request) { return; }
          ended = true;
          try {
            parser.feed(decoder.decodeToString(new Uint8Array(0), { stream: false }));
            finish();
          } catch (_) {
            fail(new Error('回复解析失败，请刷新会话后重试'));
          }
        });
        request.requestInStream(this.baseUrl + '/v1/conversations/' + conversationId + '/messages', {
          method: http.RequestMethod.POST,
          header: { 'Authorization': 'Bearer ' + this.token, 'Content-Type': 'application/json',
            'Accept': 'text/event-stream' },
          extraData: body,
          usingCache: false,
          connectTimeout: 10000,
          readTimeout: 120000
        }).then((code: number): void => {
          if (settled) { return; }
          responseCode = code;
          if ((code === 409 || code === 422) && !ended) {
            // Some SDKs deliver HTTP status before the JSON error body. Keep a
            // bounded window for its code, even if dataEnd never arrives.
            errorTimer = setTimeout((): void => { fail(this.responseError(code, responsePreview)); }, 500);
          } else if (code !== 200) { fail(this.responseError(code, responsePreview)); } else { finish(); }
        }).catch((error: Error): void => { fail(this.networkError(error)); });
      } catch (error) {
        fail(this.networkError(error as Error));
      }
    });
  }
}
