import { http } from '@kit.NetworkKit';
import { util } from '@kit.ArkTS';
import { ApplicationStateChangeCallback, common } from '@kit.AbilityKit';
import { preferences } from '@kit.ArkData';
import { ApiClient, ApiError } from '../services/ApiClient';
import { CompanionManager } from '../components/CompanionManager';
import { CharacterInfo, CharacterStateInfo, ChatMessage, ContextEntry, ContextManifest, ConversationInfo, DeletionJob, MemoryDetail, MemoryEvidence,
  MemoryItem, MemoryList, MemoryVersion, ModelSettingsResult, SettingsResult, StreamPayload, UserInfo } from '../models/Types';

@Entry
@Component
struct Index {
  @State private tab: number = 2;
  @State private endpoint: string = '';
  @State private connectionToken: string = '';
  @State private connected: boolean = false;
  @State private busy: boolean = false;
  @State private working: boolean = false;
  @State private memoryEnabled: boolean = true;
  @State private modeLabel: string = '';
  @State private notice: string = '';
  @State private input: string = '';
  @State private messages: ChatMessage[] = [];
  @State private memories: MemoryItem[] = [];
  @State private conversations: ConversationInfo[] = [];
  @State private showHistory: boolean = false;
  @State private detailId: string = '';
  @State private detailContent: string = '';
  @State private detailRevision: number = 0;
  @State private detailStatus: string = '';
  @State private versions: MemoryVersion[] = [];
  @State private evidence: MemoryEvidence[] = [];
  @State private newMemory: string = '';
  @State private retryAvailable: boolean = false;
  @State private modelApiKey: string = '';
  @State private modelConfigured: boolean = false;
  @State private modelCanConfigure: boolean = false;
  @State private modelRequiresHttps: boolean = true;
  @State private modelSettingsLoaded: boolean = false;
  @State private modelName: string = '';
  @State private modelProvider: string = 'demo';
  @State private modelSaving: boolean = false;
  @State private characters: CharacterInfo[] = [];
  @State private characterId: string = 'companion';
  @State private characterName: string = '心伴';
  @State private characterMode: string = 'companion';
  @State private characterArchived: boolean = false;
  @State private contextVisible: boolean = false;
  @State private contextEntries: ContextEntry[] = [];
  @State private contextMemoryCount: number = 0;
  @State private contextCharacterRevision: number = 0;
  @State private sceneVisible: boolean = false;
  @State private sceneDraft: string = '';
  @State private sceneRevision: number = 0;
  @State private stateLabel: string = '';
  private api: ApiClient = new ApiClient();
  private conversationId: string = '';
  private generation: number = 0;
  private connectionRevision: number = 0;
  private memoryLoad: number = 0;
  private detailLoad: number = 0;
  private pendingText: string = '';
  private pendingClientId: string = '';
  private pendingConversationId: string = '';
  private appContext: common.ApplicationContext | undefined = undefined;
  private foreground: boolean = true;
  private appState: ApplicationStateChangeCallback = {
    onApplicationForeground: (): void => {
      this.foreground = true;
      if (this.connected) { this.recoverConversation(); }
    },
    onApplicationBackground: (): void => {
      this.foreground = false;
      this.modelApiKey = '';
      if (this.busy) { this.stopReply('已暂停回复，返回后会同步聊天记录', false); }
    }
  };

  aboutToAppear(): void {
    this.loadEndpoint().catch((error: Error) => { this.error(error); });
    try {
      const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
      this.appContext = context.getApplicationContext();
      this.appContext.on('applicationStateChange', this.appState);
    } catch (error) { this.error(error as Error); }
  }

  aboutToDisappear(): void {
    this.modelApiKey = '';
    this.generation++;
    this.connectionRevision++;
    this.api.cancel();
    this.busy = false;
    if (this.appContext) {
      try { this.appContext.off('applicationStateChange', this.appState); }
      catch (error) { this.error(error as Error); }
      this.appContext = undefined;
    }
  }

  private async loadEndpoint(): Promise<void> {
    try {
      const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
      const store = await preferences.getPreferences(context, { name: 'connection' });
      const saved = await store.get('endpoint', '') as string;
      if (!this.endpoint) { this.endpoint = saved; }
    } catch (error) { this.error(error as Error); }
  }

  private error(error: Error): void {
    this.notice = error.message || '操作失败，请稍后重试';
  }

  private clearModelSettings(): void {
    this.modelApiKey = '';
    this.modelConfigured = false;
    this.modelCanConfigure = false;
    this.modelRequiresHttps = true;
    this.modelSettingsLoaded = false;
    this.modelName = '';
    this.modelProvider = 'demo';
  }

  private clearRoleContext(): void {
    this.memoryLoad++;
    this.clearMemoryDetail();
    this.memories = [];
    this.newMemory = '';
    this.contextVisible = false;
    this.contextEntries = [];
    this.contextMemoryCount = 0;
    this.contextCharacterRevision = 0;
    this.sceneVisible = false;
    this.sceneDraft = '';
    this.sceneRevision = 0;
    this.stateLabel = '';
    this.pendingClientId = '';
    this.pendingConversationId = '';
    this.pendingText = '';
    this.retryAvailable = false;
  }

  private applyConversation(info: ConversationInfo): void {
    this.conversationId = info.id;
    this.characterId = info.character_id || this.characterId;
    const card = this.characters.find((item: CharacterInfo) => item.id === this.characterId);
    this.characterName = card ? card.name : '心伴';
    this.characterArchived = card ? card.archived : false;
    this.characterMode = info.mode || (card ? card.mode : 'companion');
    this.sceneDraft = info.scene || '';
    this.sceneRevision = info.scene_revision || 0;
  }

  private conversationPath(): string {
    return '/v1/conversations?character_id=' + encodeURIComponent(this.characterId);
  }

  private async refreshCharacters(): Promise<void> {
    const revision: number = this.connectionRevision;
    const rows = await this.api.request<CharacterInfo[]>('/v1/characters');
    if (revision !== this.connectionRevision) { return; }
    this.characters = rows;
    const current = rows.find((item: CharacterInfo) => item.id === this.characterId);
    if (current) { this.characterName = current.name; this.characterArchived = current.archived; }
  }

  private async chooseCharacter(id: string): Promise<void> {
    if (!this.connected || this.busy || this.working) { return; }
    this.working = true;
    this.generation++;
    this.clearRoleContext();
    this.input = '';
    this.messages = [];
    this.conversationId = '';
    this.characterId = id;
    try {
      await this.refreshCharacters();
      const card = this.characters.find((item: CharacterInfo) => item.id === id);
      if (!card) { throw new Error('角色已不存在，请刷新角色列表'); }
      this.characterName = card.name;
      this.characterMode = card.mode;
      this.characterArchived = card.archived;
      this.conversations = await this.api.request<ConversationInfo[]>(this.conversationPath());
      if (this.conversations.length) { this.applyConversation(this.conversations[0]); }
      else if (!card.archived) {
        const created = await this.api.request<ConversationInfo>('/v1/conversations', http.RequestMethod.POST,
          JSON.stringify({ character_id: id, title: '与' + card.name + '的新对话' }));
        this.applyConversation(created);
        this.conversations = await this.api.request<ConversationInfo[]>(this.conversationPath());
      }
      await this.refreshMessages();
      await this.refreshMemories();
      this.tab = 0;
      this.notice = card.archived ? '该角色已归档，可以查看和清理历史' : '已切换到' + card.name;
    } catch (error) { this.error(error as Error); }
    finally { this.working = false; }
  }

  private async characterSettingsChanged(): Promise<void> {
    this.generation++;
    this.clearRoleContext();
    await this.refreshCharacters();
    const current = this.characters.find((item: CharacterInfo) => item.id === this.characterId);
    if (!current) {
      const replacement = this.characters.find((item: CharacterInfo) => item.is_default && !item.archived) ||
        this.characters.find((item: CharacterInfo) => !item.archived);
      this.conversationId = '';
      this.messages = [];
      this.conversations = [];
      if (replacement) {
        this.characterId = replacement.id;
        this.characterName = replacement.name;
        this.characterMode = replacement.mode;
        this.characterArchived = false;
      }
    }
    if (this.conversationId) {
      this.applyConversation(await this.api.request<ConversationInfo>('/v1/conversations/' + this.conversationId));
    }
    await this.refreshMessages();
    await this.refreshMemories();
  }

  private disconnect(): void {
    if (this.working || this.busy) { return; }
    this.connectionRevision++;
    this.generation++;
    this.api.cancel();
    this.api.token = '';
    this.connectionToken = '';
    this.connected = false;
    this.messages = [];
    this.memories = [];
    this.conversations = [];
    this.conversationId = '';
    this.input = '';
    this.newMemory = '';
    this.pendingText = '';
    this.pendingClientId = '';
    this.pendingConversationId = '';
    this.retryAvailable = false;
    this.clearMemoryDetail();
    this.clearModelSettings();
    this.clearRoleContext();
    this.characters = [];
    this.characterId = 'companion';
    this.characterName = '心伴';
    this.characterMode = 'companion';
    this.characterArchived = false;
    this.modeLabel = '';
    this.notice = '已断开连接，可以填写另一个账号的连接口令';
  }

  private applyModelSettings(result: ModelSettingsResult): void {
    this.modelConfigured = result.configured;
    this.modelCanConfigure = result.can_configure;
    this.modelRequiresHttps = result.requires_https;
    this.modelName = result.model;
    this.modelProvider = result.provider;
    this.modelSettingsLoaded = true;
  }

  private async refreshModelSettings(): Promise<void> {
    const revision: number = this.connectionRevision;
    const result = await this.api.request<ModelSettingsResult>('/v1/model-settings');
    if (revision === this.connectionRevision) { this.applyModelSettings(result); }
  }

  private secureModelConnection(): boolean {
    return /^https:\/\/[^\s]+$/.test(this.api.baseUrl) ||
      /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(this.api.baseUrl);
  }

  private async saveModelKey(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.modelCanConfigure || !this.modelApiKey.trim()) { return; }
    if (this.modelRequiresHttps || !this.secureModelConnection()) {
      this.modelApiKey = '';
      this.notice = '请通过 HTTPS 或 USB 本地连接配置 API Key';
      return;
    }
    const revision: number = this.connectionRevision;
    const key: string = this.modelApiKey.trim();
    this.modelApiKey = '';
    this.working = true;
    this.modelSaving = true;
    this.notice = '正在验证你的 API Key，请稍候…';
    try {
      const result = await this.api.request<ModelSettingsResult>('/v1/model-settings', http.RequestMethod.PUT,
        JSON.stringify({ api_key: key }));
      if (revision !== this.connectionRevision || !this.connected) { return; }
      this.applyModelSettings(result);
      this.notice = '你的 API Key 已验证并保存，可以开始聊天了';
    } catch (error) {
      if (revision === this.connectionRevision) { this.error(error as Error); }
    } finally {
      this.modelApiKey = '';
      this.modelSaving = false;
      this.working = false;
    }
  }

  private async removeModelKey(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.modelCanConfigure || !this.modelConfigured) { return; }
    if (this.modelRequiresHttps || !this.secureModelConnection()) {
      this.modelApiKey = '';
      this.notice = '请通过 HTTPS 或 USB 本地连接管理 API Key';
      return;
    }
    const revision: number = this.connectionRevision;
    this.modelApiKey = '';
    this.working = true;
    try {
      const result = await this.getUIContext().getPromptAction().showDialog({
        title: '移除你的 API Key？',
        message: '移除后需要重新配置才能进行真实对话，已有对话和记忆会保留。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '移除', color: '#AE534D' }]
      });
      if (result.index !== 1 || revision !== this.connectionRevision) { return; }
      const settings = await this.api.request<ModelSettingsResult>('/v1/model-settings', http.RequestMethod.DELETE);
      if (revision !== this.connectionRevision || !this.connected) { return; }
      this.applyModelSettings(settings);
      this.notice = '已移除你的 API Key，对话和记忆仍然保留';
    } catch (error) {
      if (revision === this.connectionRevision) { this.error(error as Error); }
    } finally { this.working = false; }
  }

  private async connect(): Promise<void> {
    if (this.working || this.busy) { return; }
    this.working = true;
    this.retryAvailable = false;
    this.pendingClientId = '';
    this.connectionRevision++;
    this.generation++;
    this.api.cancel();
    this.busy = false;
    this.connected = false;
    this.clearModelSettings();
    this.messages = [];
    this.memories = [];
    this.conversations = [];
    this.detailId = '';
    this.detailContent = '';
    this.versions = [];
    this.evidence = [];
    this.conversationId = '';
    try {
      const endpoint: string = this.endpoint.trim().replace(/\/+$/, '');
      if (!/^https?:\/\/[^\s]+$/.test(endpoint) || !this.connectionToken.trim()) {
        throw new Error('请填写完整服务地址和连接口令');
      }
      if (endpoint.startsWith('http://') &&
        !/^http:\/\/(127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?$/.test(endpoint)) {
        throw new Error('公网服务请使用 HTTPS 地址');
      }
      this.api.baseUrl = endpoint;
      this.api.token = this.connectionToken.trim();
      const info = await this.api.request<UserInfo>('/v1/me');
      this.memoryEnabled = info.memory_enabled;
      this.modeLabel = info.provider === 'demo' ? '演示模式' : 'DeepSeek 对话';
      await this.refreshModelSettings();
      await this.refreshCharacters();
      const defaultCard = this.characters.find((item: CharacterInfo) => item.is_default && !item.archived) ||
        this.characters.find((item: CharacterInfo) => !item.archived);
      if (!defaultCard) { throw new Error('请先创建一个可用角色'); }
      this.characterId = defaultCard.id;
      this.characterName = defaultCard.name;
      this.characterMode = defaultCard.mode;
      this.characterArchived = false;
      this.clearRoleContext();
      this.conversations = await this.api.request<ConversationInfo[]>(this.conversationPath());
      if (this.conversations.length > 0) {
        this.applyConversation(this.conversations[0]);
      } else {
        const created = await this.api.request<ConversationInfo>('/v1/conversations', http.RequestMethod.POST,
          JSON.stringify({ character_id: this.characterId }));
        this.applyConversation(created);
      }
      this.connected = true;
      await this.refreshMessages();
      await this.refreshMemories();
      const needsKey: boolean = this.modelProvider === 'compatible' && !this.modelConfigured;
      this.notice = needsKey ? '已连接，请在下方配置你自己的 DeepSeek API Key' : '已连接。可以开始聊天了';
      this.tab = needsKey ? 2 : 0;
      try {
        const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
        const store = await preferences.getPreferences(context, { name: 'connection' });
        await store.put('endpoint', endpoint);
        await store.flush();
      } catch (_) { this.notice = '已连接。地址未能保存，下次需要重新填写'; }
    } catch (error) {
      this.connected = false;
      this.api.token = '';
      this.clearModelSettings();
      this.messages = [];
      this.memories = [];
      this.error(error as Error);
    } finally {
      this.working = false;
    }
  }

  private async refreshMessages(): Promise<void> {
    if (this.conversationId) {
      const revision: number = this.connectionRevision;
      const generation: number = this.generation;
      const id: string = this.conversationId;
      const rows = await this.api.request<ChatMessage[]>('/v1/conversations/' + id + '/messages');
      if (revision === this.connectionRevision && generation === this.generation && id === this.conversationId) {
        this.messages = rows;
      }
    }
  }

  private async refreshMemories(): Promise<void> {
    const revision: number = this.connectionRevision;
    const load: number = ++this.memoryLoad;
    const character: string = this.characterId;
    const result = await this.api.request<MemoryList>('/v1/memories?status=all&limit=200&character_id=' + encodeURIComponent(character));
    if (revision === this.connectionRevision && load === this.memoryLoad && character === this.characterId) { this.memories = result.items; }
  }

  private async openConversation(id: string): Promise<void> {
    if (!this.connected || this.busy || this.working) { return; }
    this.working = true;
    this.generation++;
    this.retryAvailable = false;
    this.clearRoleContext();
    this.input = '';
    this.showHistory = false;
    try {
      const info = await this.api.request<ConversationInfo>('/v1/conversations/' + id);
      this.applyConversation(info);
      await this.refreshMessages();
      await this.refreshMemories();
    } catch (error) { this.error(error as Error); }
    finally { this.working = false; }
  }

  private async createConversation(): Promise<void> {
    if (!this.connected || this.busy || this.working || this.characterArchived) { return; }
    this.working = true;
    this.generation++;
    this.retryAvailable = false;
    try {
      const created = await this.api.request<ConversationInfo>('/v1/conversations', http.RequestMethod.POST,
        JSON.stringify({ title: new Date().toLocaleString(), character_id: this.characterId }));
      this.clearRoleContext();
      this.applyConversation(created);
      this.messages = [];
      this.conversations = await this.api.request<ConversationInfo[]>(this.conversationPath());
      await this.refreshMessages();
      this.notice = this.characterMode === 'roleplay' ? '已开始角色扮演新对话，不使用现实长期记忆' : '已开始新对话，长期记忆仍然保留';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async recoverConversation(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.foreground) { return; }
    this.working = true;
    try {
      await this.refreshMessages();
      await this.refreshMemories();
      if (this.detailId) { await this.selectMemory(this.detailId); }
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private stopReply(message: string = '已停止回复', synchronize: boolean = true): void {
    if (!this.busy) { return; }
    this.generation++;
    this.api.cancel();
    this.busy = false;
    this.retryAvailable = false;
    if (!this.input.trim()) { this.input = this.pendingText; }
    this.pendingClientId = '';
    // Partial tokens are previews, not saved replies.
    this.messages = this.messages.filter((item: ChatMessage) => !item.id.startsWith('draft-'));
    this.notice = message;
    if (synchronize) { this.recoverConversation(); }
  }

  private async sendMessage(retry: boolean = false): Promise<void> {
    if (this.busy || this.working || !this.connected || !this.foreground) { return; }
    if (this.characterArchived) { this.notice = '角色已归档，请先选择可用角色'; return; }
    if (this.modelProvider === 'compatible' && !this.modelConfigured) {
      this.notice = '请到设置页配置你自己的 DeepSeek API Key 后再聊天';
      this.tab = 2;
      return;
    }
    if (retry && (!this.retryAvailable || this.pendingConversationId !== this.conversationId)) { return; }
    if (!this.conversationId) { await this.createConversation(); if (!this.conversationId) { return; } }
    const text: string = retry ? this.pendingText : this.input.trim();
    if (!text) { return; }
    const requestId: string = retry ? this.pendingClientId : util.generateRandomUUID();
    this.pendingText = text;
    this.pendingClientId = requestId;
    this.pendingConversationId = this.conversationId;
    this.retryAvailable = false;
    const assistantId: string = 'draft-' + util.generateRandomUUID();
    const current: number = ++this.generation;
    if (!retry) { this.input = ''; }
    this.busy = true;
    if (!retry) {
      this.messages = [...this.messages, { id: 'draft-' + requestId, role: 'user', content: text }];
    }
    this.messages = [...this.messages, { id: assistantId, role: 'assistant', content: '' }];
    let reply: string = '';
    try {
      await this.api.chat(this.conversationId, text, requestId, (event: string, payload: StreamPayload): void => {
        if (current !== this.generation) { return; }
        if (event === 'token' && payload.text) {
          reply += payload.text;
          this.messages = this.messages.map((message: ChatMessage): ChatMessage =>
            message.id === assistantId ? { id: assistantId, role: 'assistant', content: reply } : message);
        }
      });
      if (current === this.generation) {
        this.pendingClientId = '';
        this.notice = this.characterMode === 'roleplay' ? '回复完成；角色扮演不会写入现实长期记忆' : '记忆会在后台整理，可稍后到记忆页刷新查看';
      }
    } catch (error) {
      if (current === this.generation) {
        this.retryAvailable = true;
        this.messages = this.messages.filter((item: ChatMessage) => item.id !== assistantId);
        if (error instanceof ApiError && error.statusCode === 409) {
          this.retryAvailable = false;
          this.pendingClientId = '';
          if (!this.input.trim()) { this.input = text; }
          if (error.errorCode === 'model_key_required') {
            this.modelConfigured = false;
            this.tab = 2;
          }
        }
        this.error(error as Error);
      }
    } finally {
      if (current === this.generation) {
        this.busy = false;
        await this.recoverConversation();
      }
    }
  }

  private async setMemoryEnabled(value: boolean): Promise<void> {
    if (!this.connected || this.busy || this.working) { return; }
    this.working = true;
    try {
      const result = await this.api.request<SettingsResult>('/v1/memory-settings', http.RequestMethod.PATCH,
        JSON.stringify({ memory_enabled: value }));
      this.memoryEnabled = result.memory_enabled;
      this.notice = value ? '已开启新记忆整理' : '已暂停产生新记忆，聊天历史仍会保存';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private clearMemoryDetail(): void {
    this.detailLoad++;
    this.detailId = '';
    this.detailContent = '';
    this.detailRevision = 0;
    this.detailStatus = '';
    this.versions = [];
    this.evidence = [];
  }

  private closeMemoryDetail(): void {
    if (this.working || this.busy) { return; }
    this.clearMemoryDetail();
  }

  private async selectMemory(id: string): Promise<void> {
    if (!id) { return; }
    const revision: number = this.connectionRevision;
    const load: number = ++this.detailLoad;
    try {
      const detail = await this.api.request<MemoryDetail>('/v1/memories/' + id);
      if (revision !== this.connectionRevision || load !== this.detailLoad) { return; }
      this.detailId = detail.id;
      this.detailContent = detail.content;
      this.detailRevision = detail.revision;
      this.detailStatus = detail.status;
      this.versions = detail.versions;
      this.evidence = detail.evidence;
    } catch (error) {
      if (revision !== this.connectionRevision || load !== this.detailLoad) { return; }
      if (error instanceof ApiError && error.statusCode === 404) {
        this.clearMemoryDetail();
      } else { this.error(error as Error); }
    }
  }

  private async saveMemory(confirm: boolean = false): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.detailId) { return; }
    const targetId: string = this.detailId;
    this.working = true;
    try {
      if (confirm) {
        await this.api.request<MemoryItem>('/v1/memories/' + targetId, http.RequestMethod.PATCH,
          JSON.stringify({ revision: this.detailRevision, content: this.detailContent, status: 'active', reason: 'confirmation' }));
      } else {
        await this.api.request<MemoryItem>('/v1/memories/' + targetId, http.RequestMethod.PATCH,
          JSON.stringify({ revision: this.detailRevision, content: this.detailContent, reason: 'correction' }));
      }
      await this.selectMemory(targetId);
      await this.refreshMemories();
      this.notice = '记忆已更新';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async addMemory(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.newMemory.trim()) { return; }
    this.working = true;
    try {
      await this.api.request<MemoryItem>('/v1/memories', http.RequestMethod.POST,
        JSON.stringify({ content: this.newMemory.trim(), character_id: this.characterId }));
      this.newMemory = '';
      await this.refreshMemories();
      this.notice = '已记住';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async deleteMemory(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.detailId) { return; }
    const targetId: string = this.detailId;
    this.working = true;
    try {
      const result = await this.getUIContext().getPromptAction().showDialog({
        title: '忘记这条记忆？',
        message: '会清除关联来源、同一来源产生的记忆及已有助手回复，防止再次记起。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '忘记', color: '#AE534D' }]
      });
      if (result.index !== 1) { return; }
      let job = await this.api.request<DeletionJob>('/v1/memories/' + targetId, http.RequestMethod.DELETE);
      this.clearMemoryDetail();
      await this.refreshMemories();
      await this.refreshMessages();
      for (let attempt: number = 0; attempt < 10 && (job.status === 'pending' || job.status === 'running'); attempt++) {
        await new Promise<void>((resolve) => { setTimeout(resolve, 500); });
        job = await this.api.request<DeletionJob>('/v1/deletion-jobs/' + job.id);
      }
      this.notice = job.status === 'completed' ? '已停止使用，并清理在线存储中的关联内容' : '已停止使用，后台仍在清理';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async showContext(): Promise<void> {
    if (!this.connected || this.working || this.busy || !this.conversationId) { return; }
    this.working = true;
    const id: string = this.conversationId;
    const revision: number = this.connectionRevision;
    try {
      const manifest = await this.api.request<ContextManifest>('/v1/conversations/' + id + '/context');
      if (id !== this.conversationId || revision !== this.connectionRevision) { return; }
      this.contextEntries = manifest.worldbook_entries || [];
      this.contextMemoryCount = manifest.memory_ids ? manifest.memory_ids.length : 0;
      this.contextCharacterRevision = manifest.character_revision || 0;
      this.contextVisible = true;
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async saveScene(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.conversationId) { return; }
    this.working = true;
    try {
      const result = await this.api.request<ConversationInfo>('/v1/conversations/' + this.conversationId + '/scene',
        http.RequestMethod.PATCH, JSON.stringify({ scene: this.sceneDraft, revision: this.sceneRevision }));
      this.sceneRevision = result.scene_revision || 0;
      this.sceneDraft = result.scene || '';
      this.sceneVisible = false;
      this.pendingClientId = '';
      this.retryAvailable = false;
      this.contextVisible = false;
      this.notice = '本次会话说明已保存，新回复会使用新场景';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async refreshState(reset: boolean = false): Promise<void> {
    if (!this.connected || this.working || this.busy) { return; }
    this.working = true;
    try {
      const result = await this.api.request<CharacterStateInfo>('/v1/characters/' + this.characterId + '/state' + (reset ? '/reset' : ''),
        reset ? http.RequestMethod.POST : http.RequestMethod.GET);
      this.stateLabel = result.label;
      if (reset) { this.notice = '角色短期状态已重置'; }
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async deleteChat(scope: string, messageId: string = ''): Promise<void> {
    if (!this.connected || this.working || this.busy || (scope !== 'all' && !this.conversationId)) { return; }
    this.working = true;
    const id: string = this.conversationId;
    try {
      const title: string = scope === 'all' ? '清空全部聊天？' : scope === 'conversation' ? '删除当前会话？' : '删除这条消息？';
      const answer = await this.getUIContext().getPromptAction().showDialog({ title: title,
        message: '会清理来源派生记忆、摘要和可能含回声的助手回复，其他会话的助手内容也可能受影响。角色卡、世界书和独立资料保留。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '删除', color: '#AE534D' }] });
      if (answer.index !== 1) { return; }
      const path: string = scope === 'all' ? '/v1/conversations' : '/v1/conversations/' + id +
        (scope === 'message' ? '/messages/' + messageId : '');
      await this.api.request<DeletionJob>(path, http.RequestMethod.DELETE);
      this.generation++;
      this.clearRoleContext();
      this.messages = [];
      this.conversations = await this.api.request<ConversationInfo[]>(this.conversationPath());
      if (scope !== 'message') {
        this.conversationId = '';
        if (this.conversations.length) { this.applyConversation(this.conversations[0]); }
      }
      await this.refreshMessages();
      await this.refreshMemories();
      this.notice = '已停止使用删除内容，关联清理在后台完成；人物设定已保留';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  @Builder
  private chatPage() {
    Column({ space: 12 }) {
      Row({ space: 8 }) {
        Text(this.characterName).fontSize(18).layoutWeight(1)
        Button('刷新').id('refreshChat').onClick(() => { this.recoverConversation(); })
          .enabled(this.connected && !this.busy && !this.working)
        Button('会话').onClick(() => { this.showHistory = !this.showHistory; }).enabled(this.connected && !this.busy && !this.working)
        Button('新对话').id('newConversation').onClick(() => { this.createConversation(); }).enabled(this.connected && !this.busy && !this.working)
      }.width('100%')
      Row({ space: 8 }) {
        Text(this.characterMode === 'roleplay' ? '角色扮演 · 与现实记忆隔离' : '现实陪伴').fontSize(12).fontColor('#768078').layoutWeight(1)
        Button('角色').onClick(() => { this.tab = 3; }).enabled(this.connected && !this.working && !this.busy)
        Button('本轮使用').id('showContext').onClick(() => { this.showContext(); }).enabled(this.connected && !this.working && !this.busy)
        Button('场景').onClick(() => { this.sceneVisible = !this.sceneVisible; }).enabled(this.connected && !this.working && !this.busy)
      }.width('100%')
      if (this.sceneVisible) {
        TextArea({ placeholder: '本次会话的临时场景或互动说明', text: this.sceneDraft }).id('conversationScene').height(100).maxLength(4000)
          .onChange((value: string) => { this.sceneDraft = value; })
        Button('保存会话说明').onClick(() => { this.saveScene(); }).enabled(!this.working && !this.busy && this.conversationId.length > 0)
      }
      if (this.contextVisible) {
        Column({ space: 6 }) {
          Text(this.contextCharacterRevision ? '本轮角色卡：第 ' + this.contextCharacterRevision + ' 版' : '此会话尚无可查看的完整回复').fontSize(14)
          Text('使用 ' + this.contextEntries.length + ' 条世界书设定、' + this.contextMemoryCount + ' 条已确认记忆').fontSize(13).fontColor('#768078')
          ForEach(this.contextEntries, (entry: ContextEntry) => {
            Text(entry.title + ' · ' + (entry.reason === 'constant' ? '常驻' : '关键词命中')).fontSize(13)
          }, (entry: ContextEntry) => entry.id)
          Button('收起').onClick(() => { this.contextVisible = false; })
        }.padding(12).width('100%').backgroundColor('#EAF0E8').borderRadius(12)
      }
      if (this.showHistory) {
        List({ space: 4 }) {
          ForEach(this.conversations, (item: ConversationInfo) => {
            ListItem() { Text(item.title).padding(12).onClick(() => { this.openConversation(item.id); }) }
          }, (item: ConversationInfo) => item.id)
        }.height(150)
        Row({ space: 8 }) {
          Button('删除当前会话').id('deleteConversation').onClick(() => { this.deleteChat('conversation'); })
            .enabled(this.connected && !this.working && !this.busy && this.conversationId.length > 0)
          Button('清空全部聊天').id('clearAllConversations').onClick(() => { this.deleteChat('all'); })
            .enabled(this.connected && !this.working && !this.busy)
        }
      }
      List({ space: 12 }) {
        if (this.messages.length === 0) {
          ListItem() {
            Text(this.connected ? '从今天的一件小事开始吧。' : '先到设置页连接你的服务。').fontColor('#768078').padding(24)
          }
        }
        ForEach(this.messages, (message: ChatMessage) => {
          ListItem() {
            Column({ space: 6 }) {
              Row() {
                Text(message.role === 'user' ? '你' : this.characterName).fontSize(12).fontColor('#768078').layoutWeight(1)
                if (!message.id.startsWith('draft-')) {
                  Button('删除').id('deleteMessage-' + message.id).fontSize(12).onClick(() => { this.deleteChat('message', message.id); })
                    .enabled(this.connected && !this.working && !this.busy)
                }
              }.width('100%')
              Text(message.content || '正在想…').fontSize(17).lineHeight(26)
                .textSelectable(TextSelectableMode.SELECTABLE_UNFOCUSABLE)
            }.alignItems(HorizontalAlign.Start).padding(16).width('100%')
            .backgroundColor(message.role === 'user' ? '#E5EEE7' : '#FFFFFF').borderRadius(18)
          }
        }, (message: ChatMessage) => message.id)
      }.layoutWeight(1).width('100%')
      Row({ space: 8 }) {
        TextInput({ placeholder: '说点什么…', text: this.input }).id('chatInput').layoutWeight(1).maxLength(8000)
          .onChange((value: string) => { this.input = value; })
        if (this.busy) {
          Button('停止').id('stopReply').onClick(() => { this.stopReply(); })
        } else {
          Button('发送').id('sendMessage').backgroundColor('#50685E').onClick(() => { this.sendMessage(); })
            .enabled(this.connected && !this.working && !this.characterArchived && this.input.trim().length > 0)
        }
      }
      if (this.retryAvailable && !this.busy) {
        Button('重试上一条').id('retryMessage').enabled(this.connected && !this.working)
          .onClick(() => { this.sendMessage(true); })
      }
    }.height('100%').padding(16)
  }

  @Builder
  private memoryPage() {
    Scroll() {
      Column({ space: 12 }) {
        Row() {
          Column({ space: 4 }) {
            Text('值得记住的事').fontSize(22).fontWeight(FontWeight.Medium)
            Text('你可以查看、纠正，也可以让它忘记').fontSize(12).fontColor('#768078')
          }.alignItems(HorizontalAlign.Start).layoutWeight(1)
          Button('刷新').id('refreshMemories').onClick(() => { this.recoverConversation(); }).enabled(this.connected && !this.busy && !this.working)
        }.width('100%')
        Text('当前角色：' + this.characterName + (this.characterMode === 'roleplay' ? '。扮演会话不会自动写入现实记忆。' : ''))
          .fontSize(13).fontColor('#768078')
        Row() {
          Text('整理新记忆').layoutWeight(1)
          Toggle({ type: ToggleType.Switch, isOn: this.memoryEnabled }).enabled(this.connected && !this.busy && !this.working)
            .onChange((value: boolean) => { this.setMemoryEnabled(value); })
        }.padding(12).backgroundColor('#FFFFFF').borderRadius(12)
        TextArea({ placeholder: '手动记下一件事', text: this.newMemory }).id('newMemory').height(80).maxLength(2000)
          .onChange((value: string) => { this.newMemory = value; })
        Button('添加记忆').id('addMemory').enabled(this.connected && !this.working && !this.busy).onClick(() => { this.addMemory(); })
        if (this.detailId) {
          Column({ space: 10 }) {
            Text('记忆详情 · 第 ' + this.detailRevision + ' 版').fontSize(18)
            TextArea({ text: this.detailContent }).id('memoryContent').height(100).maxLength(2000)
              .enabled(!this.working && !this.busy).onChange((value: string) => { this.detailContent = value; })
            Row({ space: 8 }) {
              Button('保存纠正').id('saveMemory').onClick(() => { this.saveMemory(); }).enabled(!this.working && !this.busy && this.detailStatus !== 'superseded')
              if (this.detailStatus === 'candidate') {
                Button('确认记住').id('confirmMemory').onClick(() => { this.saveMemory(true); }).enabled(!this.working && !this.busy)
              }
              Button('忘记').id('deleteMemory').fontColor('#AE534D').backgroundColor('#F9EAE7').onClick(() => { this.deleteMemory(); }).enabled(!this.working && !this.busy)
            }
            Text('来源').fontWeight(FontWeight.Medium)
            if (this.evidence.length === 0) { Text('由你手动添加').fontColor('#768078') }
            ForEach(this.evidence, (item: MemoryEvidence) => { Text(item.content).fontSize(14) }, (item: MemoryEvidence) => item.id)
            Text('修改记录').fontWeight(FontWeight.Medium)
            ForEach(this.versions, (item: MemoryVersion) => {
              Text('第 ' + item.revision + ' 版：' + item.content).fontSize(14).fontColor('#768078')
            }, (item: MemoryVersion) => item.revision.toString())
            Button('收起').id('closeMemoryDetail').enabled(!this.working && !this.busy)
              .onClick(() => { this.closeMemoryDetail(); })
          }.padding(16).width('100%').backgroundColor('#FFFFFF').borderRadius(16).alignItems(HorizontalAlign.Start)
        }
        if (this.memories.length === 0) { Text('还没有记忆。聊聊你的称呼和偏好，或手动添加。').fontColor('#768078').padding(20) }
        ForEach(this.memories, (item: MemoryItem) => {
          Column({ space: 8 }) {
            Text(item.status === 'candidate' ? '待你确认' : item.status === 'superseded' ? '已被新记忆替代' : '已记住').fontSize(12).fontColor('#768078')
            Text(item.content).fontSize(16)
          }.id('memory-' + item.id).alignItems(HorizontalAlign.Start).padding(16).width('100%').backgroundColor('#FFFFFF').borderRadius(16)
          .onClick(() => { this.selectMemory(item.id); })
          .enabled(this.connected && !this.busy && !this.working)
        }, (item: MemoryItem) => item.id)
      }.padding(16).width('100%').alignItems(HorizontalAlign.Start)
    }.height('100%')
  }

  @Builder
  private settingsPage() {
    Scroll() {
      Column({ space: 18 }) {
        Text('连接你的心伴').fontSize(26).fontWeight(FontWeight.Medium)
        Text('每个人使用自己的连接口令，对话、记忆和 API Key 按账号分别保存。').fontColor('#768078')
        TextInput({ placeholder: '服务地址，例如 https://你的域名', text: this.endpoint }).id('endpointInput')
          .enabled(!this.connected && !this.working && !this.busy)
          .onChange((value: string) => { this.endpoint = value; })
        TextInput({ placeholder: '你的独立连接口令', text: this.connectionToken }).id('tokenInput').type(InputType.Password)
          .enabled(!this.connected && !this.working && !this.busy)
          .onChange((value: string) => { this.connectionToken = value; })
        Text('连接口令用于登录本应用，不是 DeepSeek API Key。口令仅在本次使用期间保留。').fontSize(13).fontColor('#768078')
        if (this.connected) {
          Row() {
            Text('已连接 · ' + this.modeLabel).fontColor('#50685E').layoutWeight(1)
            Button('断开').id('disconnectButton').enabled(!this.working && !this.busy).onClick(() => { this.disconnect(); })
          }.width('100%')
          Column({ space: 12 }) {
            Text('我的 DeepSeek API Key').fontSize(20).fontWeight(FontWeight.Medium)
            if (this.modelSettingsLoaded) {
              Text(this.modelConfigured ? '已配置 · ' + this.modelName : '尚未配置').id('modelKeyStatus').fontColor('#50685E')
              if (!this.modelCanConfigure) {
                Text(this.modelProvider === 'demo' ? '当前服务为演示模式。服务开放真实模型后，可用独立连接口令配置。' :
                  '演示账号不能保存个人密钥，请断开后换用自己的独立连接口令。').fontSize(14).fontColor('#768078')
              } else if (this.modelRequiresHttps || !this.secureModelConnection()) {
                Text('请先使用 HTTPS 服务地址连接，再填写 API Key。电脑联调也可通过 USB 本地连接。').fontSize(14).fontColor('#768078')
              } else {
                Text('密钥经验证后加密保存在服务端，仅供你的账号使用。手机不会保存或显示已存密钥。').fontSize(13).fontColor('#768078')
                TextInput({ placeholder: this.modelConfigured ? '输入新的 API Key 以更换' : '填写你自己的 DeepSeek API Key', text: this.modelApiKey })
                  .id('modelKeyInput').type(InputType.Password).maxLength(512).enabled(!this.working && !this.busy)
                  .onChange((value: string) => { this.modelApiKey = value; })
                Button(this.modelSaving ? '正在验证…' : '验证并保存').id('saveModelKey').width('100%').backgroundColor('#50685E')
                  .enabled(!this.working && !this.busy && this.modelApiKey.trim().length > 0).onClick(() => { this.saveModelKey(); })
                if (this.modelConfigured) {
                  Button('移除我的 API Key').id('removeModelKey').fontColor('#AE534D').backgroundColor('#F9EAE7')
                    .enabled(!this.working && !this.busy).onClick(() => { this.removeModelKey(); })
                }
              }
            }
          }.padding(16).width('100%').backgroundColor('#FFFFFF').borderRadius(16).alignItems(HorizontalAlign.Start)
        } else {
          Button(this.working ? '正在连接…' : '连接').id('connectButton').width('100%').backgroundColor('#50685E')
            .enabled(!this.working && !this.busy).onClick(() => { this.connect(); })
        }
      }.padding(24).alignItems(HorizontalAlign.Start).width('100%')
    }.height('100%')
  }

  @Builder
  private rolesPage() {
    if (this.connected) {
      Column({ space: 8 }) {
        Row({ space: 8 }) {
          Text(this.stateLabel || '角色短期状态').fontSize(13).fontColor('#768078').layoutWeight(1)
          Button('查看状态').onClick(() => { this.refreshState(); }).enabled(!this.working && !this.busy)
          Button('重置状态').onClick(() => { this.refreshState(true); }).enabled(!this.working && !this.busy)
        }.padding(12)
        CompanionManager({ api: this.api, characterId: this.characterId, disabled: this.working || this.busy,
          onSelect: (id: string): void => { this.chooseCharacter(id); },
          onChanged: (): Promise<void> => this.characterSettingsChanged(),
          onNotice: (text: string): void => { this.notice = text; },
          onWorking: (value: boolean): void => { this.working = value; } }).layoutWeight(1)
      }.height('100%')
    } else { Text('先到设置页连接，再管理角色卡和世界书。').padding(24).fontColor('#768078') }
  }

  build() {
    Column() {
      Row() {
        Text('心伴').fontSize(28).fontWeight(FontWeight.Bold).fontColor('#344D42').layoutWeight(1)
        Text(this.connected ? this.modeLabel : '尚未连接').fontSize(12).fontColor('#768078')
      }.padding({ left: 20, right: 20, top: 16, bottom: 12 }).width('100%')
      if (this.notice) { Text(this.notice).id('notice').fontSize(12).fontColor('#50685E').padding(10).width('100%').backgroundColor('#EAF0E8') }
      Tabs({ index: this.tab }) {
        TabContent() { this.chatPage() }.tabBar('聊天')
        TabContent() { this.memoryPage() }.tabBar('记忆')
        TabContent() { this.settingsPage() }.tabBar('设置')
        TabContent() { this.rolesPage() }.tabBar('角色')
      }.barPosition(BarPosition.End).onChange((index: number) => { this.tab = index; }).layoutWeight(1)
    }.width('100%').height('100%').backgroundColor('#F7F5F0')
  }
}
