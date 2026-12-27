import { http } from '@kit.NetworkKit';
import { util } from '@kit.ArkTS';
import { ApplicationStateChangeCallback, common } from '@kit.AbilityKit';
import { preferences } from '@kit.ArkData';
import { ApiClient, ApiError, trustedServiceAddress } from '../services/ApiClient';
import { ConversationTurns, TurnHistory } from '../services/ConversationTurns';
import { detectSearch } from '../services/SearchIntent';
import { Colors, IconButton, PersonMark, SectionTitle, FieldLabel, primaryAction, secondaryAction, dangerAction,
  inputStyle, areaStyle } from '../components/Appearance';
import { CompanionManager, previousRolePanel } from '../components/CompanionManager';
import { StoryManager } from '../components/StoryManager';
import { replyChoices } from '../services/NovelDialogue';
import { NovelStage } from '../components/NovelStage';
import { CharacterInfo, CharacterStateInfo, ChatMessage, ContextEntry, ContextManifest, ContextOmission, ContextSection,
  ConversationInfo, DeletionJob, DeletionPreview, InputLimits, MemoryDetail, MemoryEvidence,
  MemoryItem, MemoryList, MemoryVersion, ModelSettingsResult, SettingsResult, StreamPayload, UserInfo, WebSource } from '../models/Types';

enum Page { Chat, Memories, Characters, Settings }

@Entry
@Component
struct Index {
  @State private tab: number = Page.Settings;
  @State private sideNavigation: boolean = false;
  @State private compactHeight: boolean = false;
  @State private endpoint: string = '';
  @State private connectionToken: string = '';
  @State private connected: boolean = false;
  @State private busy: boolean = false;
  @State private working: boolean = false;
  @State private memoryEnabled: boolean = true;
  @State private memorySaving: boolean = false;
  @State private modeLabel: string = '';
  @State @Watch('noticeChanged') private notice: string = '';
  @State private noticeError: boolean = false;
  @State private accountName: string = '';
  @State private replyPreview: string = '';
  @State private followReplies: boolean = true;
  @State private conversationId: string = '';
  @State private chatPanel: string = '';
  @State private novelWriting: boolean = false;
  @State private rolePanel: string = '';
  @State private memoryFilter: string = 'all';
  @State private memoryLoading: boolean = false;
  @State private memoryError: string = '';
  @State private hasMoreMemories: boolean = false;
  @State private hasMoreConversations: boolean = false;
  @State private historyLoading: boolean = false;
  @State private openingChat: string = '';
  private historyLoad: number = 0;
  private messageLoad: number = 0;
  private openingRevision: number = 0;
  private previousTab: number = Page.Chat;
  private firstChats: Map<string, Promise<ConversationInfo>> = new Map<string, Promise<ConversationInfo>>();
  @State private hasOlderMessages: boolean = false;
  @State private earlierLoading: boolean = false;
  @State private addingMemory: boolean = false;
  @State private detailLoading: boolean = false;
  @State private input: string = '';
  @State private messages: ChatMessage[] = [];
  @State private memories: MemoryItem[] = [];
  @State private conversations: ConversationInfo[] = [];
  @State private detailId: string = '';
  @State private detailContent: string = '';
  @State private detailRevision: number = 0;
  @State private detailStatus: string = '';
  @State private versions: MemoryVersion[] = [];
  @State private evidence: MemoryEvidence[] = [];
  @State private newMemory: string = '';
  @State private retryAvailable: boolean = false;
  @State private retryStatus: string = '';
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
  @State private contextStale: boolean = false;
  @State private contextBudget: string = '';
  @State private chatToolsVersion: number = 0;
  @State private webEnabled: boolean = false;
  @State private privateEnabled: boolean = false;
  @State private sendMode: string = 'off';
  @State private chatOnly: boolean = false;
  @State private pendingMode: string = 'off';
  @State private webStatus: string = '';
  @State private expandedSources: string = '';
  @State private messageLimit: number = -1;
  @State private sceneLimit: number = -1;
  @State private contextOmissions: string = '';
  @State private contextStoryCount: number = 0;
  @State private contextWeb: string = '';
  private limitsLoad: number = 0;
  @State private contextEntries: ContextEntry[] = [];
  @State private contextMemoryCount: number = 0;
  @State private contextCharacterRevision: number = 0;
  @State private sceneDraft: string = '';
  @State private sceneRevision: number = 0;
  @State private stateLabel: string = '';
  private api: ApiClient = new ApiClient();
  private chatScroller: Scroller = new Scroller();
  private scrollTimer: number = 0;
  private noticeTimer: number = 0;
  private originalMemory: string = '';
  private generation: number = 0;
  private chatVisit: number = 0;
  private connectionRevision: number = 0;
  private memoryLoad: number = 0;
  private memoryOffset: number = 0;
  private earlierLoad: number = 0;
  private detailLoad: number = 0;
  private turns: ConversationTurns = new ConversationTurns();
  @State private pendingText: string = '';
  private pendingClientId: string = '';
  private pendingConversationId: string = '';
  private appContext: common.ApplicationContext | undefined = undefined;
  @State private foreground: boolean = true;
  private appState: ApplicationStateChangeCallback = {
    onApplicationForeground: (): void => {
      this.foreground = true;
      if (this.connected) { this.recoverConversation(true); }
    },
    onApplicationBackground: (): void => {
      this.foreground = false;
      this.chatVisit++;
      this.connectionToken = '';
      this.modelApiKey = '';
      if (this.busy) { this.suspendReply(); }
      this.forgetPrivate();
    }
  };

  aboutToAppear(): void {
    this.loadEndpoint();
    try {
      const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
      this.appContext = context.getApplicationContext();
      this.appContext.on('applicationStateChange', this.appState);
    } catch (error) { this.error(error as Error); }
  }

  aboutToDisappear(): void {
    this.cancelOpening();
    if (this.noticeTimer) { clearTimeout(this.noticeTimer); }
    if (this.scrollTimer) { clearTimeout(this.scrollTimer); }
    this.connectionToken = '';
    this.modelApiKey = '';
    this.forgetPrivate();
    this.turns = new ConversationTurns();
    this.clearPending();
    this.changeDraft('');
    this.generation++;
    this.connectionRevision++;
    this.api.cancel();
    this.busy = false;
    this.memorySaving = false;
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
      if (!this.endpoint && !this.connectionToken && !this.working && this.validServiceAddress(saved)) {
        this.endpoint = saved;
      }
    } catch (_) {
      // Preferences are optional. Keep manual sign-in available on first run.
      if (!this.endpoint && !this.working && !this.notice) { this.notice = '未能读取上次的服务地址，请手动填写'; }
    }
  }

  private resizePage(width: number, height: number): void {
    this.sideNavigation = width >= 840 || (width >= 560 && width > height);
    this.compactHeight = height < 640;
  }

  private noticeChanged(): void {
    if (this.noticeTimer) { clearTimeout(this.noticeTimer); }
    this.noticeError = false;
    if (this.notice) {
      this.noticeTimer = setTimeout((): void => { this.notice = ''; }, 4000);
    }
  }

  private error(error: Error): void {
    this.notice = error.message || '操作失败，请稍后重试';
    if (this.noticeTimer) { clearTimeout(this.noticeTimer); }
    this.noticeError = true;
  }

  // Defer until the new ListItem has a measured height. Never pull someone
  // away from an earlier message while a long answer is streaming.
  private scrollToLatest(force: boolean = false): void {
    if (force) { this.followReplies = true; }
    if (!this.appContext || !this.followReplies || this.scrollTimer) { return; }
    this.scrollTimer = setTimeout((): void => {
      this.scrollTimer = 0;
      if (!this.followReplies || this.tab !== Page.Chat || this.chatPanel || !this.connected) { return; }
      this.chatScroller.scrollEdge(Edge.Bottom);
    }, 16);
  }

  private openChatPanel(panel: string): void {
    if (panel !== 'history') { this.stopHistoryLoad(); }
    if (panel) { this.removeTransientMessages(); }
    // Keep the stage mounted while the user checks the send/privacy options.
    if (panel === 'mode' && this.chatPanel === 'novel') {
      this.chatPanel = 'novelMode';
      return;
    }
    if (!panel && this.chatPanel === 'novelMode') {
      this.chatPanel = 'novel';
      return;
    }
    this.novelWriting = false;
    this.chatPanel = panel;
    this.notice = '';
    if (!panel) { this.scrollToLatest(); }
  }

  private novelText(): string {
    if (this.busy) { return this.replyPreview || this.webProgress(this.webStatus); }
    const last = this.messages[this.messages.length - 1];
    return last && last.role === 'assistant' ? last.content : '';
  }

  private novelLastInput(): string {
    const last = this.messages[this.messages.length - 2];
    return last && last.role === 'user' ? last.content : '';
  }

  private novelReady(): boolean {
    const last = this.messages[this.messages.length - 1];
    return !this.busy && !this.working && !this.memorySaving && !this.retryAvailable && !this.characterArchived &&
      (!last || (last.role === 'assistant' && last.content !== '[内容已清除]'));
  }

  private async writeNovelLine(line: string): Promise<void> {
    if (this.chatPanel !== 'novel' || this.tab !== Page.Chat || this.characterMode !== 'roleplay' ||
      !this.connected || !this.foreground || !this.conversationId || this.novelWriting || this.input ||
      !this.novelReady()) { return; }
    if (!line) {
      this.novelWriting = true;
      return;
    }
    // Reject stale buttons. Presets use the same receipt and retry flow as typed messages.
    if (!replyChoices(this.novelText(), this.novelLastInput()).includes(line)) { return; }
    if (this.sendMode === 'search') { this.sendMode = 'off'; }
    this.changeDraft(line);
    this.chatOnly = this.webEnabled && this.sendMode !== 'private';
    await this.sendMessage();
  }

  private cancelNovelLine(): void {
    if (this.chatPanel !== 'novel' || this.busy || this.input) { return; }
    this.novelWriting = false;
  }

  onBackPress(): boolean {
    if (this.openingChat) {
      this.cancelOpening(true);
      return true;
    }
    if (this.tab === Page.Chat && this.chatPanel) {
      if (this.chatPanel === 'novel' && this.novelWriting && !this.input) {
        this.cancelNovelLine();
        return true;
      }
      if (!this.working) { this.openChatPanel(this.chatPanel === 'story' ? 'tools' : ''); }
      return true;
    }
    if (this.tab === Page.Memories && (this.addingMemory || this.detailId || this.detailLoading)) {
      if (!this.working) {
        this.addingMemory = false;
        this.closeMemoryDetail();
      }
      return true;
    }
    if (this.tab === Page.Characters && this.rolePanel) {
      if (!this.working) { this.rolePanel = previousRolePanel(this.rolePanel); }
      return true;
    }
    return false;
  }

  private visibleMemories(): MemoryItem[] {
    if (this.memoryFilter === 'all') { return this.memories; }
    return this.memories.filter((item: MemoryItem) => item.status === this.memoryFilter);
  }

  private memoryStatus(status: string): string {
    return status === 'candidate' ? '待确认' : status === 'superseded' ? '已替代' : '已记住';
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

  private clearPending(): void {
    this.pendingMode = 'off';
    this.webStatus = '';
    this.pendingClientId = '';
    this.pendingConversationId = '';
    this.pendingText = '';
    this.retryAvailable = false;
    this.retryStatus = '';
  }

  private clearPendingTurns(): void {
    this.turns.clearPending();
    this.clearPending();
  }

  private pendingId(): string {
    return this.retryAvailable && this.pendingConversationId === this.conversationId ? this.pendingClientId : '';
  }

  private parkDraft(): void {
    const pending: string = this.pendingId();
    this.turns.park(this.conversationId, {
      characterId: this.characterId, draft: this.privateDraft() ? '' : this.input, clientId: pending,
      text: pending ? this.pendingText : '', status: pending ? this.retryStatus : '',
      pendingMode: pending ? this.pendingMode : 'off', chatOnly: this.chatOnly && !this.privateDraft()
    });
  }

  private readTurn(id: string): Promise<TurnHistory> {
    const revision: number = this.connectionRevision;
    const generation: number = this.generation;
    return this.turns.read(this.api, id, this.conversationId, this.pendingId(),
      (): boolean => revision === this.connectionRevision && generation === this.generation);
  }

  private acceptHistory(history: TurnHistory): void {
    if (history.clientId && history.clientId === this.pendingId()) {
      if (history.status === 'completed' || history.status === 'invalidated') {
        this.clearPending();
        this.notice = history.status === 'completed' ? '' : '原请求已失效，已清除重试记录';
      } else if (history.status === 'running') {
        this.retryStatus = 'running';
      } else if (['cancelled', 'failed', 'interrupted'].includes(history.status)) {
        // A terminal run cannot be replayed. Only a deliberate tap may start
        // another turn with a fresh ID. Never overwrite a newer input draft.
        this.retryStatus = 'ended';
      } else {
        // Unknown or unsupported receipts never justify replacing the key.
        this.retryStatus = 'unknown';
      }
    }
    this.messages = history.rows;
    this.hasOlderMessages = history.rows.length >= 200;
  }

  private clearTurn(): void {
    this.stopHistoryLoad();
    this.messageLoad++;
    this.forgetPrivate();
    this.sendMode = 'off';
    this.expandedSources = '';
    this.novelWriting = false;
    this.chatPanel = '';
    this.contextEntries = [];
    this.contextStale = false;
    this.contextBudget = '';
    this.contextOmissions = '';
    this.contextStoryCount = 0;
    this.contextWeb = '';
    this.contextMemoryCount = 0;
    this.contextCharacterRevision = 0;
    this.replyPreview = '';
    this.clearPending();
  }

  private clearRoleContext(): void {
    this.clearMemoryList();
    this.hasMoreConversations = false;
    this.hasOlderMessages = false;
    this.earlierLoad++;
    this.earlierLoading = false;
    this.clearMemoryDetail();
    this.newMemory = '';
    this.memoryFilter = 'all';
    this.addingMemory = false;
    this.rolePanel = '';
    this.clearTurn();
    this.sceneDraft = '';
    this.sceneRevision = 0;
    this.stateLabel = '';
  }

  private applyConversation(info: ConversationInfo): void {
    this.earlierLoad++;
    this.earlierLoading = false;
    this.conversationId = info.id;
    this.refreshLimits();
    this.characterId = info.character_id || this.characterId;
    const card = this.characters.find((item: CharacterInfo) => item.id === this.characterId);
    this.characterName = card ? card.name : '心伴';
    this.characterArchived = card ? card.archived : false;
    this.characterMode = info.mode || (card ? card.mode : 'companion');
    this.sceneDraft = info.scene || '';
    this.sceneRevision = info.scene_revision || 0;
    const draft = this.turns.take(info.id);
    if (draft && draft.characterId === this.characterId) {
      this.input = draft.draft;
      this.chatOnly = draft.chatOnly;
      if (draft.clientId) {
        this.pendingMode = draft.pendingMode;
        this.pendingConversationId = info.id;
        this.pendingClientId = draft.clientId;
        this.pendingText = draft.text;
        this.retryStatus = draft.status;
        this.retryAvailable = true;
      }
    }
  }

  private conversationPath(id: string = this.characterId): string {
    return '/v1/conversations?character_id=' + encodeURIComponent(id);
  }

  // Keep the active conversation intact until all reads have succeeded.
  // The loading view covers it immediately, and back/navigation invalidates the reads.
  private beginOpening(label: string): number {
    this.stopHistoryLoad();
    this.messageLoad++;
    this.previousTab = this.tab;
    this.notice = '';
    this.working = true;
    this.openingChat = label;
    this.tab = Page.Chat;
    return ++this.openingRevision;
  }

  private cancelOpening(back: boolean = false): void {
    if (!this.openingChat) { return; }
    this.openingRevision++;
    this.openingChat = '';
    this.working = false;
    if (back) { this.tab = this.previousTab; }
  }

  // Back cancels the UI transition, but a POST may already be in flight.
  // Reuse it if the same character is opened again before it completes.
  private async firstConversation(id: string): Promise<ConversationInfo> {
    const existing = this.firstChats.get(id);
    if (existing) { return existing; }
    const creating = this.api.request<ConversationInfo>('/v1/conversations', http.RequestMethod.POST,
      JSON.stringify({ character_id: id }));
    this.firstChats.set(id, creating);
    try { return await creating; }
    finally { if (this.firstChats.get(id) === creating) { this.firstChats.delete(id); } }
  }

  private async loadCharacter(cards: CharacterInfo[], id: string, revision: number,
    initialHistory?: ConversationInfo[]): Promise<void> {
    const card = cards.find((item: CharacterInfo) => item.id === id);
    if (!card) { throw new Error('角色已不存在，请刷新角色列表'); }
    const opening: number = this.openingRevision;
    const current = (): boolean => revision === this.connectionRevision && opening === this.openingRevision;
    let history = initialHistory || await this.api.request<ConversationInfo[]>(this.conversationPath(id));
    if (!current()) { return; }
    if (!history.length && !card.archived) {
      const created = await this.firstConversation(id);
      if (!current()) { return; }
      history = [created];
    }
    if (history.length && history[0].character_id && history[0].character_id !== id) {
      throw new Error('角色与会话不匹配，请刷新后重试');
    }
    const messages: TurnHistory = history.length ? await this.readTurn(history[0].id) :
      { rows: [], clientId: '', status: 'unknown' };
    if (!current()) { return; }
    // Switch role and chat together. The memory panel can load independently.
    this.generation++;
    this.parkDraft();
    this.clearRoleContext();
    this.changeDraft('');
    this.conversationId = '';
    this.characters = cards;
    this.characterId = card.id;
    this.characterName = card.name;
    this.characterMode = card.mode;
    this.characterArchived = card.archived;
    this.conversations = history;
    this.hasMoreConversations = history.length >= 100;
    if (history.length) { this.applyConversation(history[0]); }
    this.acceptHistory(messages);
    this.refreshMemories();
    this.scrollToLatest(true);
  }

  private async chooseCharacter(id: string): Promise<void> {
    if (!this.connected || this.busy || this.working) { return; }
    if (id === this.characterId && this.conversationId) {
      this.openChatPanel('');
      this.tab = Page.Chat;
      return;
    }
    const card = this.characters.find((item: CharacterInfo) => item.id === id);
    const opening: number = this.beginOpening(card ? '正在切换到' + card.name : '正在切换角色');
    const revision: number = this.connectionRevision;
    try {
      const data: [CharacterInfo[], ConversationInfo[]] = await Promise.all([
        this.api.request<CharacterInfo[]>('/v1/characters'),
        this.api.request<ConversationInfo[]>(this.conversationPath(id))
      ]);
      if (opening !== this.openingRevision || revision !== this.connectionRevision) { return; }
      await this.loadCharacter(data[0], id, revision, data[1]);
      if (opening !== this.openingRevision || revision !== this.connectionRevision) { return; }
      this.notice = this.characterArchived ? '该角色已归档，可以查看和清理历史' : '';
    } catch (error) {
      if (opening === this.openingRevision) {
        this.cancelOpening(true);
        this.error(error as Error);
      }
    } finally { if (opening === this.openingRevision) { this.cancelOpening(); } }
  }

  private async characterSettingsChanged(): Promise<void> {
    const revision: number = this.connectionRevision;
    const cards = await this.api.request<CharacterInfo[]>('/v1/characters');
    if (revision !== this.connectionRevision) { return; }
    const current = cards.find((item: CharacterInfo) => item.id === this.characterId);
    this.turns.removeMissingCharacters(cards.map((item: CharacterInfo) => item.id));
    if (!current) {
      this.clearPending();
      this.changeDraft('');
      const replacement = cards.find((item: CharacterInfo) => item.is_default && !item.archived) ||
        cards.find((item: CharacterInfo) => !item.archived);
      if (replacement) { await this.loadCharacter(cards, replacement.id, revision); }
      return;
    }
    this.characters = cards;
    this.characterName = current.name;
    this.characterArchived = current.archived;
    // Only new conversations inherit a subsequent change of roleplay mode.
    if (!this.conversationId) { this.characterMode = current.mode; }
    this.refreshLimits();
    this.clearTurn();
  }

  private resetAccount(): void {
    this.cancelOpening();
    this.firstChats.clear();
    this.working = false;
    this.busy = false;
    this.webEnabled = false;
    this.privateEnabled = false;
    this.chatToolsVersion = 0;
    this.limitsLoad++;
    this.messageLimit = -1;
    this.sceneLimit = -1;
    this.connectionRevision++;
    this.generation++;
    this.turns = new ConversationTurns();
    this.api.cancel();
    this.api.token = '';
    this.connected = false;
    this.accountName = '';
    this.memoryEnabled = true;
    this.memorySaving = false;
    this.messages = [];
    this.conversations = [];
    this.conversationId = '';
    this.changeDraft('');
    this.clearModelSettings();
    this.clearRoleContext();
    this.characters = [];
    this.characterId = 'companion';
    this.characterName = '心伴';
    this.characterMode = 'companion';
    this.characterArchived = false;
    this.modeLabel = '';
    this.tab = Page.Settings;
  }

  private disconnect(): void {
    if (this.working || this.busy) { return; }
    this.resetAccount();
    this.connectionToken = '';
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

  private validServiceAddress(address: string): boolean {
    return trustedServiceAddress(address);
  }

  private changeEndpoint(address: string): void {
    if (address !== this.endpoint) {
      this.connectionToken = '';
      this.endpoint = address;
    }
  }

  private secureModelConnection(): boolean {
    return this.validServiceAddress(this.api.baseUrl);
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
        message: '移除后需要重新配置才能进行真实对话，已有对话和记忆会保留。若密钥可能已泄露，请同时在模型服务商处撤销。',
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
    this.resetAccount();
    this.working = true;
    this.notice = '';
    const revision: number = this.connectionRevision;
    try {
      const endpoint: string = this.endpoint.trim().replace(/\/+$/, '');
      if (!this.validServiceAddress(endpoint)) {
        throw new Error('服务地址请使用 HTTPS，去掉账号、密码和查询参数。仅 USB 本地连接可使用 HTTP');
      }
      if (!this.connectionToken.trim()) { throw new Error('请填写连接口令'); }
      this.api.baseUrl = endpoint;
      this.api.token = this.connectionToken.trim();
      this.connectionToken = '';
      const info = await this.api.request<UserInfo>('/v1/me');
      if (revision !== this.connectionRevision) { return; }
      this.accountName = info.name;
      this.memoryEnabled = info.memory_enabled;
      this.chatToolsVersion = info.chat_tools_version || 0;
      this.webEnabled = info.web_search_enabled === true;
      this.privateEnabled = info.private_turn_enabled === true;
      this.modeLabel = info.provider === 'demo' ? '演示模式' : 'DeepSeek 对话';
      await this.refreshModelSettings();
      if (revision !== this.connectionRevision) { return; }
      const cards = await this.api.request<CharacterInfo[]>('/v1/characters');
      if (revision !== this.connectionRevision) { return; }
      const defaultCard = cards.find((item: CharacterInfo) => item.is_default && !item.archived) ||
        cards.find((item: CharacterInfo) => !item.archived);
      if (!defaultCard) { throw new Error('请先创建一个可用角色'); }
      await this.loadCharacter(cards, defaultCard.id, revision);
      if (revision !== this.connectionRevision) { return; }
      this.endpoint = endpoint;
      const needsKey: boolean = this.modelProvider === 'compatible' && !this.modelConfigured;
      this.notice = needsKey ? '已连接，请在下方配置你自己的 DeepSeek API Key' : '';
      this.tab = needsKey ? Page.Settings : Page.Chat;
      this.connected = true;
      try {
        const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
        const store = await preferences.getPreferences(context, { name: 'connection' });
        await store.put('endpoint', endpoint);
        await store.flush();
      } catch (_) {
        if (revision === this.connectionRevision) { this.notice = '已连接。地址未能保存，下次需要重新填写'; }
      }
    } catch (error) {
      if (revision === this.connectionRevision) {
        this.resetAccount();
        this.error(error as Error);
      }
    } finally {
      if (revision === this.connectionRevision) { this.working = false; }
    }
  }

  private async refreshMessages(): Promise<void> {
    if (this.conversationId) {
      this.removeTransientMessages();
      const load: number = ++this.messageLoad;
      const revision: number = this.connectionRevision;
      const generation: number = this.generation;
      const id: string = this.conversationId;
      const history = await this.readTurn(id);
      if (load === this.messageLoad && revision === this.connectionRevision &&
        generation === this.generation && id === this.conversationId) {
        this.acceptHistory(history);
        this.scrollToLatest();
      }
    }
  }

  private clearMemoryList(): void {
    this.memoryLoad++;
    this.memoryOffset = 0;
    this.memoryError = '';
    this.memoryLoading = false;
    this.hasMoreMemories = false;
    this.memories = [];
  }

  private async changeMemoryFilter(status: string): Promise<void> {
    if (this.memoryFilter === status) { return; }
    this.memoryFilter = status;
    this.clearMemoryList();
    await this.refreshMemories();
  }

  private async refreshMemories(append: boolean = false): Promise<void> {
    if (append && (!this.hasMoreMemories || this.memoryLoading)) { return; }
    const revision: number = this.connectionRevision;
    const load: number = ++this.memoryLoad;
    const character: string = this.characterId;
    const status: string = this.memoryFilter;
    const limit: number = 50;
    const offset: number = append ? this.memoryOffset : 0;
    const current = (): boolean => revision === this.connectionRevision && load === this.memoryLoad &&
      character === this.characterId && status === this.memoryFilter;
    this.memoryLoading = true;
    this.memoryError = '';
    if (!append) { this.hasMoreMemories = false; }
    try {
      const result = await this.api.request<MemoryList>('/v1/memories?status=' + encodeURIComponent(status) +
        '&limit=' + limit + '&offset=' + offset + '&character_id=' + encodeURIComponent(character));
      if (!current()) { return; }
      // Offsets count rows returned by the server, including any duplicates
      // caused by newer memories moving to the front between requests.
      const seen = new Set<string>(this.memories.map((item: MemoryItem) => item.id));
      const added = append ? result.items.filter((item: MemoryItem) => !seen.has(item.id)) : result.items;
      this.memories = append ? this.memories.concat(added) : added;
      this.memoryOffset = offset + result.items.length;
      this.hasMoreMemories = result.items.length >= limit && added.length > 0;
    } catch (error) {
      if (current()) { this.memoryError = (error as Error).message || '记忆暂时无法加载'; }
    } finally {
      if (current()) { this.memoryLoading = false; }
    }
  }

  private stopHistoryLoad(): void {
    this.historyLoad++;
    this.historyLoading = false;
  }

  private async showHistory(append: boolean = false): Promise<void> {
    if (!this.connected || this.busy || this.working ||
      (append && (this.historyLoading || !this.hasMoreConversations || !this.conversations.length))) { return; }
    if (!append) { this.openChatPanel('history'); }
    this.historyLoading = true;
    const load: number = ++this.historyLoad;
    const revision: number = this.connectionRevision;
    const generation: number = this.generation;
    const character: string = this.characterId;
    const current = (): boolean => load === this.historyLoad && this.chatPanel === 'history' &&
      revision === this.connectionRevision && generation === this.generation && character === this.characterId;
    const cursor: string = append ? '&before_id=' + encodeURIComponent(this.conversations[this.conversations.length - 1].id) : '';
    try {
      const rows = await this.api.request<ConversationInfo[]>(this.conversationPath(character) + cursor);
      if (!current()) { return; }
      const seen = new Set<string>(this.conversations.map((row: ConversationInfo) => row.id));
      // Older servers can ignore the cursor and return the newest page again.
      if (append && rows.some((row: ConversationInfo) => seen.has(row.id))) {
        this.hasMoreConversations = false;
        this.notice = '无法继续翻页，请确认服务端已更新';
        return;
      }
      this.conversations = append ? this.conversations.concat(rows) : rows;
      this.hasMoreConversations = rows.length >= 100;
    } catch (error) {
      if (current()) { this.error(error as Error); }
    } finally { if (load === this.historyLoad) { this.historyLoading = false; } }
  }

  private async loadEarlierMessages(): Promise<void> {
    if (!this.connected || !this.conversationId || this.busy || this.working ||
      this.earlierLoading || !this.hasOlderMessages || !this.messages.length) { return; }
    const revision: number = this.connectionRevision;
    const generation: number = this.generation;
    const load: number = ++this.earlierLoad;
    const id: string = this.conversationId;
    const cursor: string = this.messages[0].id;
    const current = (): boolean => revision === this.connectionRevision && load === this.earlierLoad &&
      generation === this.generation && id === this.conversationId;
    this.earlierLoading = true;
    try {
      const rows = await this.api.request<ChatMessage[]>('/v1/conversations/' + id +
        '/messages?before_id=' + encodeURIComponent(cursor));
      if (!current() || !this.messages.length || this.messages[0].id !== cursor) { return; }
      const seen = new Set<string>(this.messages.map((row: ChatMessage) => row.id));
      if (rows.some((row: ChatMessage) => seen.has(row.id))) {
        this.hasOlderMessages = false;
        this.notice = '无法继续翻页，请确认服务端已更新';
        return;
      }
      this.hasOlderMessages = rows.length >= 200;
      if (!rows.length) { return; }
      this.followReplies = false;
      this.messages = rows.concat(this.messages);
      // Anchor the boundary after layout, so the user can read upwards.
      const index: number = rows.length - 1 + (this.hasOlderMessages ? 1 : 0);
      if (this.appContext) {
        setTimeout((): void => {
          if (current() && this.tab === Page.Chat && !this.followReplies &&
            (!this.chatPanel || this.chatPanel === 'manage')) {
            this.chatScroller.scrollToIndex(index, false, ScrollAlign.CENTER);
          }
        }, 16);
      }
    } catch (error) {
      if (current()) { this.error(error as Error); }
    } finally { if (load === this.earlierLoad) { this.earlierLoading = false; } }
  }

  private async openConversation(id: string): Promise<void> {
    if (!this.connected || this.busy || this.working) { return; }
    const opening: number = this.beginOpening('正在打开会话');
    const revision: number = this.connectionRevision;
    try {
      const data: [ConversationInfo, TurnHistory] = await Promise.all([
        this.api.request<ConversationInfo>('/v1/conversations/' + encodeURIComponent(id)), this.readTurn(id)
      ]);
      if (opening !== this.openingRevision || revision !== this.connectionRevision) { return; }
      const info = data[0];
      if (info.id !== id) { throw new Error('会话已变化，请刷新后重试'); }
      this.generation++;
      this.parkDraft();
      if (info.character_id && info.character_id !== this.characterId) {
        this.clearRoleContext();
        this.conversations = [info];
      } else {
        this.memoryLoad++;
        this.clearTurn();
      }
      this.changeDraft('');
      this.applyConversation(info);
      this.notice = '';
      this.acceptHistory(data[1]);
      this.refreshMemories();
      this.scrollToLatest(true);
    } catch (error) {
      if (opening === this.openingRevision) {
        this.cancelOpening(true);
        this.error(error as Error);
      }
    } finally { if (opening === this.openingRevision) { this.cancelOpening(); } }
  }

  private async createConversation(): Promise<void> {
    if (!this.connected || this.busy || this.working || this.characterArchived) { return; }
    this.working = true;
    const revision: number = this.connectionRevision;
    try {
      const created = await this.api.request<ConversationInfo>('/v1/conversations', http.RequestMethod.POST,
        JSON.stringify({ title: new Date().toLocaleString(), character_id: this.characterId }));
      if (revision !== this.connectionRevision) { return; }
      this.generation++;
      if (this.conversationId) {
        this.parkDraft();
        this.changeDraft('');
      }
      this.clearTurn();
      this.applyConversation(created);
      this.messages = [];
      this.hasOlderMessages = false;
      this.conversations = [created, ...this.conversations].slice(0, 100);
      this.hasMoreConversations = this.conversations.length >= 100;
      this.followReplies = true;
      await this.refreshMessages();
      this.notice = this.characterMode === 'roleplay' ? '新对话已开启，角色扮演不使用现实记忆' : '已开始新对话，长期记忆仍然保留';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async recoverConversation(preserveEdits: boolean = false): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.foreground) { return; }
    // Passive refreshes must not disable the controls after a reply or resume.
    const revision: number = this.connectionRevision;
    const generation: number = this.generation;
    const refresh = this.refreshMessages();
    const load: number = this.messageLoad;
    const current = (): boolean => revision === this.connectionRevision && generation === this.generation &&
      load === this.messageLoad && !this.busy && !this.working && this.foreground;
    try {
      this.refreshMemories();
      await refresh;
      if (current() && this.detailId && !this.detailLoading &&
        (!preserveEdits || this.detailContent === this.originalMemory)) {
        const selection = this.selectMemory(this.detailId);
        // A background refresh of an open detail must not block the next chat turn.
        if (!preserveEdits) { await selection; }
      }
    } catch (error) { if (current()) { this.error(error as Error); } }
  }

  private cancelPreview(): void {
    this.generation++;
    this.api.cancel();
    this.busy = false;
    this.replyPreview = '';
    this.webStatus = '';
    // Partial tokens are previews, not saved replies.
    this.messages = this.messages.filter((item: ChatMessage) => !item.id.startsWith('draft-'));
  }

  private suspendReply(): void {
    if (this.pendingMode === 'private') {
      this.stopReply('无痕对话已中断，本机预览已清除', false);
      return;
    }
    this.cancelPreview();
    // The server may have committed even if the last SSE event was lost.
    // Keep the exact request separate from any text being edited.
    this.retryStatus = 'unknown';
    this.retryAvailable = true;
    this.notice = '已暂停接收，返回后会核对这条消息';
  }

  private stopReply(message: string = '已停止回复', synchronize: boolean = true): void {
    if (!this.busy) { return; }
    this.cancelPreview();
    this.restorePendingDraft();
    this.clearPending();
    this.notice = message;
    if (synchronize) { this.recoverConversation(true); }
  }

  private newRequestId(): string {
    // This is an idempotency key scoped to one conversation, never a credential.
    // Some runtimes expose the UUID API but return an empty string.
    try {
      const id = util.generateRandomUUID();
      if (id) { return id; }
    } catch (_) {}
    return 'message-' + Date.now() + '-' + this.generation + '-' + Math.random().toString(36).slice(2);
  }

  private commandMode(text: string): string {
    // A mistyped command must not fall through to a persisted message.
    if (/^[\/／]无痕/.test(text)) { return 'private'; }
    if (/^[\/／]搜/.test(text)) { return 'search'; }
    return '';
  }

  private privateDraft(): boolean {
    const text = this.input.trim();
    return this.sendMode === 'private' || this.commandMode(text) === 'private' ||
      (this.commandMode(text) === 'search' && /[\/／]无痕/.test(text));
  }

  private draftMode(): string {
    const text = this.input.trim();
    if (this.privateDraft()) { return 'private'; }
    if (this.commandMode(text) === 'search') { return 'search'; }
    if (this.chatOnly) { return 'off'; }
    if (!this.webEnabled || this.sendMode === 'search') { return this.sendMode; }
    const intent = detectSearch(text);
    if (intent.query) { return 'search'; }
    return intent.blockAuto ? 'off' : this.sendMode;
  }

  private searchWords(text: string): string {
    if (this.commandMode(text) === 'search') { return text.replace(/^[\/／]搜\s*/, ''); }
    return detectSearch(text).query || text;
  }

  private showSearchPreview(): boolean {
    const text = this.input.trim();
    return this.webEnabled && this.draftMode() === 'search' && text.length > 0 &&
      (!this.commandMode(text) || /^[\/／]搜\s+\S/.test(text));
  }

  private changeDraft(value: string): void {
    this.input = value;
    if (!value.trim()) { this.chatOnly = false; }
  }

  private toggleChatOnly(): void {
    if (this.working || this.busy || this.retryAvailable || this.privateDraft() || !this.webEnabled) { return; }
    if (this.commandMode(this.input.trim()) === 'search') {
      this.input = this.input.trim().replace(/^[\/／]搜\s*/, '');
      this.chatOnly = false;
    }
    if (this.sendMode === 'search') { this.sendMode = 'off'; }
    this.chatOnly = !this.chatOnly && !!this.input.trim();
  }

  private removeTransientMessages(): void {
    if (this.messages.some((item: ChatMessage) => item.private_turn === true)) {
      this.messages = this.messages.filter((item: ChatMessage) => !item.private_turn);
    }
  }

  private forgetPrivate(): void {
    this.removeTransientMessages();
    if (this.privateDraft()) { this.changeDraft(''); }
    if (this.sendMode === 'private') { this.sendMode = 'off'; }
  }

  private leaveChat(): void {
    this.cancelOpening();
    this.chatVisit++;
    if (this.pendingMode === 'private' && this.busy) { this.stopReply('无痕对话已中断', false); }
    this.forgetPrivate();
  }

  private restorePendingDraft(): void {
    if (this.pendingMode === 'private' || this.input.trim()) { return; }
    this.input = this.pendingText;
    this.chatOnly = this.webEnabled && this.pendingMode === 'off' &&
      (!!detectSearch(this.pendingText).query || this.sendMode === 'auto');
    if (this.pendingMode === 'search' && !this.commandMode(this.pendingText) && !detectSearch(this.pendingText).query) {
      this.sendMode = 'search';
    }
  }

  private modeLabelFor(mode: string): string {
    if (mode === 'private') { return '本次无痕'; }
    if (mode === 'search') { return '本次搜索'; }
    if (mode === 'auto') { return '自动联网'; }
    return '普通';
  }

  private modeHint(mode: string): string {
    if (mode === 'private') { return '本次仍由模型处理，不保存问答正文。离开聊天即清除。'; }
    if (mode === 'search') { return '请只输入公开关键词，搜索成功另计费。'; }
    if (mode === 'auto') { return '仅用本条消息和角色卡，模型可搜索或阅读链接。按用量计费。'; }
    return '';
  }

  private chooseMode(mode: string): void {
    if (this.working || this.busy || this.retryAvailable) { return; }
    if ((mode === 'search' || mode === 'auto') && !this.webEnabled) { return; }
    if (mode === 'private' && !this.privateEnabled) { return; }
    const discard = mode !== 'private' && this.privateDraft() && this.input.length > 0;
    if (discard) { this.input = ''; }
    else if (mode !== 'search' && this.commandMode(this.input.trim()) === 'search') {
      // Switching to normal chat explicitly cancels a pasted search directive.
      this.input = this.input.trim().replace(/^[\/／]搜\s+/, '');
    }
    this.sendMode = mode;
    this.chatOnly = mode === 'off' && this.webEnabled && !!detectSearch(this.input).query;
    this.openChatPanel('');
    if (discard) { this.notice = '已清除无痕草稿'; }
  }

  private modeError(mode: string, text: string): string {
    const command = this.commandMode(text);
    if (command && !/^[\/／](搜|无痕)\s+\S/.test(text)) { return '请在指令和空格后输入内容'; }
    if ((command && /[\/／](搜|无痕)/.test(text.slice(1))) ||
      (mode === 'private' && command === 'search') ||
      (command === 'private' && this.sendMode === 'search')) {
      return '无痕和联网不能同时使用，每次只能选择一种指令';
    }
    if (mode === 'private' && !this.privateEnabled) { return '当前服务不支持无痕对话，未发送'; }
    if ((mode === 'search' || mode === 'auto') && !this.webEnabled) { return '当前服务不支持联网，未发送'; }
    if (mode === 'search' && Array.from(this.searchWords(text)).length > 512) { return '请把搜索词缩短到 512 字以内'; }
    return '';
  }

  private webProgress(status: string): string {
    if (status === 'searching') { return '正在搜索网页…'; }
    if (status === 'reading') { return '正在阅读链接…'; }
    if (status === 'ready') { return '已获取资料，正在整理…'; }
    if (status === 'unused') { return '这次未联网'; }
    if (status === 'failed') { return '联网未成功'; }
    return '';
  }

  private safeSources(sources?: WebSource[]): WebSource[] {
    const valid: WebSource[] = [];
    if (!sources || !Array.isArray(sources)) { return valid; }
    const seen = new Set<string>();
    for (let i = 0; i < sources.length && valid.length < 5; i++) {
      const item = sources[i];
      if (!item || typeof item.url !== 'string' || item.url.length > 1024 || seen.has(item.url) ||
        !/^https:\/\/([a-z0-9-]+\.)+([a-z]{2,63}|xn--[a-z0-9-]+)(:443)?([/?#][^\s\\<>"']*)?$/i.test(item.url) ||
        /^https:\/\/[^/?#]*\.(local|localhost|internal|corp|lan|home|arpa|onion)(:443)?([/?#]|$)/i.test(item.url) ||
        /[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(item.url)) { continue; }
      seen.add(item.url);
      const title = typeof item.title === 'string' ?
        item.title.replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, ' ').trim().slice(0, 140) : '';
      valid.push({ title: title || '查看原文', url: item.url });
    }
    return valid;
  }

  private async openSource(url: string): Promise<void> {
    if (!this.connected || !this.foreground || this.working || this.busy ||
      !this.safeSources([{ title: '', url: url }]).length) { return; }
    const revision: number = this.connectionRevision;
    const chat: string = this.conversationId;
    const visit: number = this.chatVisit;
    this.working = true;
    try {
      const answer = await this.getUIContext().getPromptAction().showDialog({
        title: '打开外部网页？',
        message: '将在浏览器中访问以下网址，网站会收到访问请求。\n' + url,
        buttons: [{ text: '取消', color: Colors.secondary }, { text: '打开', color: Colors.brand }]
      });
      if (answer.index !== 1 || !this.foreground || visit !== this.chatVisit ||
        revision !== this.connectionRevision || chat !== this.conversationId) { return; }
      const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
      await context.startAbility({ action: 'ohos.want.action.viewData', entities: ['entity.system.browsable'], uri: url });
    } catch (_) {
      if (revision === this.connectionRevision) { this.notice = '未能打开网页，可长按复制链接'; }
    } finally {
      if (revision === this.connectionRevision) { this.working = false; }
    }
  }

  private async sendMessage(retry: boolean = false): Promise<void> {
    if (this.memorySaving) { return; }
    if (this.busy || this.working || !this.connected || !this.foreground) { return; }
    if (this.characterArchived) { this.notice = '角色已归档，请先选择可用角色'; return; }
    if (this.modelProvider === 'compatible' && !this.modelConfigured) {
      this.notice = '请到设置页配置你自己的 DeepSeek API Key 后再聊天';
      this.tab = Page.Settings;
      return;
    }
    if (retry && !this.pendingId()) { return; }
    if (retry && this.retryStatus === 'running') {
      await this.recoverConversation(true);
      return;
    }
    if (!retry && this.retryAvailable) {
      this.notice = '上一条还未确认，请先核对、重试或忽略';
      return;
    }
    const original: string = retry ? this.pendingText : this.input.trim();
    if (!original) { return; }
    const text: string = this.commandMode(original) ? original.replace(/^／/, '/') : original;
    const mode: string = retry ? this.pendingMode : this.draftMode();
    const failure: string = this.modeError(mode, text);
    if (failure) { this.notice = failure; return; }
    const transient: boolean = mode === 'private';
    this.removeTransientMessages();
    if (!this.conversationId) {
      const account: number = this.connectionRevision;
      const visit: number = this.chatVisit;
      const auto: boolean = this.sendMode === 'auto';
      await this.createConversation();
      if (!this.conversationId || !this.foreground || !this.connected || account !== this.connectionRevision ||
        visit !== this.chatVisit) { return; }
      if (auto) { this.sendMode = 'auto'; }
    }
    if (!retry && (this.sendMode !== 'auto' || transient)) { this.sendMode = 'off'; }
    const requestId: string = retry && this.retryStatus !== 'ended' ? this.pendingClientId : this.newRequestId();
    this.pendingMode = mode;
    this.pendingText = transient ? '' : text;
    this.pendingClientId = requestId;
    this.pendingConversationId = this.conversationId;
    this.retryAvailable = false;
    this.retryStatus = '';
    const current: number = ++this.generation;
    this.notice = '';
    this.replyPreview = '';
    this.webStatus = '';
    let sources: WebSource[] = [];
    if (!retry) {
      // The user may have started a new draft while the conversation was created.
      if (this.input.trim() === original) { this.changeDraft(''); }
      const question: ChatMessage = { id: 'draft-' + requestId, role: 'user', content: text };
      if (transient) { question.private_turn = true; }
      this.messages = [...this.messages, question];
    }
    this.busy = true;
    this.novelWriting = false;
    this.scrollToLatest(true);
    try {
      await this.api.chat(this.conversationId, text, requestId, (event: string, payload: StreamPayload): void => {
        if (current !== this.generation) { return; }
        if (event === 'token' && payload.text) {
          this.replyPreview += payload.text;
          this.scrollToLatest();
        } else if ((mode === 'auto' || mode === 'search') && (event === 'web' || event === 'completed')) {
          if (event === 'web') { this.webStatus = payload.status || ''; }
          if (payload.sources) { sources = this.safeSources(payload.sources); }
        }
      }, mode, this.webEnabled);
      if (current === this.generation) {
        if (mode === 'auto' && this.webStatus === 'unused') { this.notice = '本轮未使用联网搜索或网页阅读'; }
        this.clearPending();
        if (this.replyPreview) {
          const answer: ChatMessage = { id: 'draft-answer-' + requestId, role: 'assistant', content: this.replyPreview };
          if (transient) { answer.private_turn = true; }
          if (sources.length) { answer.sources = sources; }
          this.messages = [...this.messages, answer];
          this.scrollToLatest();
        }
      }
    } catch (error) {
      if (current === this.generation) {
        if (transient) {
          this.forgetPrivate();
          this.clearPending();
          this.error(new Error('无痕消息未完成，已清除本次内容'));
          return;
        }
        this.retryAvailable = true;
        this.retryStatus = 'unknown';
        this.messages = this.messages.filter((item: ChatMessage) => item.id !== 'draft-' + requestId);
        if (error instanceof ApiError && [400, 401, 403, 404, 409, 413, 422].includes(error.statusCode) &&
          !(retry && error.statusCode === 409 && !error.errorCode)) {
          this.restorePendingDraft();
          this.clearPending();
          if (error.errorCode === 'model_key_required') {
            this.modelConfigured = false;
            this.tab = Page.Settings;
          }
        }
        this.error(error as Error);
      }
    } finally {
      if (current === this.generation) {
        this.busy = false;
        this.replyPreview = '';
        this.webStatus = '';
        if (!transient) { await this.recoverConversation(true); }
      }
    }
  }

  private async setMemoryEnabled(value: boolean): Promise<void> {
    if (!this.connected || this.busy || this.working || value === this.memoryEnabled) { return; }
    let confirmed = this.memoryEnabled;
    this.memoryEnabled = value;
    // The switch reflects the latest tap. Serialize account-wide writes so an
    // older PATCH never overtakes a new one, without locking unrelated pages.
    if (this.memorySaving) { return; }
    const revision = this.connectionRevision;
    this.memorySaving = true;
    try {
      while (revision === this.connectionRevision) {
        const requested = this.memoryEnabled;
        try {
          const result = await this.api.request<SettingsResult>('/v1/memory-settings', http.RequestMethod.PATCH,
            JSON.stringify({ memory_enabled: requested }));
          if (revision !== this.connectionRevision) { return; }
          if (typeof result.memory_enabled !== 'boolean') { throw new Error('未能确认记忆设置，请重试'); }
          confirmed = result.memory_enabled;
        } catch (error) {
          if (revision !== this.connectionRevision) { return; }
          // A lost response may still have committed. Send a newer choice
          // explicitly, even if it matches the last confirmed setting.
          if (requested !== this.memoryEnabled) { continue; }
          this.memoryEnabled = confirmed;
          this.error(error as Error);
          return;
        }
        if (requested !== this.memoryEnabled && confirmed !== this.memoryEnabled) { continue; }
        this.memoryEnabled = confirmed;
        if (this.tab === Page.Memories && !this.working) {
          this.notice = confirmed ? '已开启新记忆整理' : '已暂停产生新记忆，聊天历史仍会保存';
        }
        return;
      }
    } finally {
      if (revision === this.connectionRevision) { this.memorySaving = false; }
    }
  }

  private clearMemoryDetail(): void {
    this.detailLoad++;
    this.detailLoading = false;
    this.originalMemory = '';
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
    this.detailLoading = true;
    try {
      const detail = await this.api.request<MemoryDetail>('/v1/memories/' + id);
      if (revision !== this.connectionRevision || load !== this.detailLoad) { return; }
      this.detailId = detail.id;
      this.originalMemory = detail.content;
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
    } finally {
      if (load === this.detailLoad) { this.detailLoading = false; }
    }
  }

  private async saveMemory(confirm: boolean = false): Promise<void> {
    if (!this.connected || this.busy || this.working || this.detailLoading || !this.detailId ||
      !this.detailContent.trim() || this.detailStatus === 'superseded' || (confirm && this.detailStatus !== 'candidate')) { return; }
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
      this.clearMemoryList();
      this.refreshMemories();
      this.notice = '记忆已更新';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async addMemory(): Promise<void> {
    if (!this.connected || this.busy || this.working || this.characterArchived || !this.newMemory.trim()) { return; }
    this.working = true;
    try {
      await this.api.request<MemoryItem>('/v1/memories', http.RequestMethod.POST,
        JSON.stringify({ content: this.newMemory.trim(), character_id: this.characterId }));
      this.newMemory = '';
      this.addingMemory = false;
      this.memoryFilter = 'all';
      this.clearMemoryList();
      this.refreshMemories();
      this.notice = '已记住';
    } catch (error) { this.error(error as Error); } finally { this.working = false; }
  }

  private async deletionImpact(): Promise<string> {
    if (this.chatToolsVersion < 1) { return ''; }
    try {
      const preview = await this.api.request<DeletionPreview>('/v1/deletion-preview');
      return '预计清空 ' + preview.conversation_count + ' 个会话中的 ' +
        preview.reply_count + ' 条助手回复（含开场白）。\n';
    } catch (_) {
      return '暂时无法统计受影响的回复数量。\n';
    }
  }

  private async deleteMemory(): Promise<void> {
    if (!this.connected || this.busy || this.working || !this.detailId) { return; }
    const targetId: string = this.detailId;
    this.working = true;
    const account: number = this.connectionRevision;
    try {
      const impact = await this.deletionImpact();
      if (account !== this.connectionRevision || this.detailId !== targetId) { return; }
      const result = await this.getUIContext().getPromptAction().showDialog({
        title: '忘记这条记忆？',
        message: impact + '将清除这条记忆、关联来源及同源记忆。为避免旧内容再次出现，还会清空该账号所有角色、所有会话中已有的助手回复。此操作无法撤销。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '忘记', color: '#AE534D' }]
      });
      if (result.index !== 1 || account !== this.connectionRevision || this.detailId !== targetId) { return; }
      let job = await this.api.request<DeletionJob>('/v1/memories/' + targetId, http.RequestMethod.DELETE);
      if (account !== this.connectionRevision) { return; }
      // Invalidate local copies immediately, even when the next read fails.
      this.turns.clearPending();
      this.clearTurn();
      this.clearMemoryDetail();
      this.clearMemoryList();
      this.messages = [];
      this.hasOlderMessages = false;
      this.earlierLoad++;
      this.earlierLoading = false;
      this.refreshMemories();
      await this.refreshMessages();
      for (let attempt: number = 0; attempt < 10 && (job.status === 'pending' || job.status === 'running'); attempt++) {
        await new Promise<void>((resolve) => { setTimeout(resolve, 500); });
        if (account !== this.connectionRevision) { return; }
        job = await this.api.request<DeletionJob>('/v1/deletion-jobs/' + job.id);
      }
      if (account !== this.connectionRevision) { return; }
      if (job.status === 'failed') {
        this.error(new Error('记忆已停止使用，后台清理失败，请联系服务管理员'));
      } else {
        this.notice = job.status === 'completed' ? '已停止使用，并清理在线存储中的关联内容' : '已停止使用，后台仍在清理';
      }
    } catch (error) {
      if (account === this.connectionRevision) { this.error(error as Error); }
    } finally { if (account === this.connectionRevision) { this.working = false; } }
  }

  private async refreshLimits(): Promise<void> {
    const load: number = ++this.limitsLoad;
    const id: string = this.conversationId;
    this.messageLimit = -1;
    this.sceneLimit = -1;
    if (this.chatToolsVersion < 1 || !id) { return; }
    try {
      const limits = await this.api.request<InputLimits>('/v1/conversations/' + id + '/limits');
      if (load !== this.limitsLoad || id !== this.conversationId) { return; }
      this.messageLimit = limits.message_bytes;
      this.sceneLimit = limits.scene_bytes;
    } catch (_) {
      // Estimates are optional. The server remains authoritative on send.
    }
  }

  private byteLength(text: string): number {
    let size: number = 0;
    for (let i: number = 0; i < text.length; i++) {
      const code: number = text.charCodeAt(i);
      if (code < 128) { size++; }
      else if (code < 2048) { size += 2; }
      else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length &&
        text.charCodeAt(i + 1) >= 0xdc00 && text.charCodeAt(i + 1) <= 0xdfff) {
        size += 4;
        i++;
      } else { size += 3; }
    }
    return size;
  }

  private budgetHint(scene: boolean): string {
    const size: number = scene ? this.byteLength(JSON.stringify(this.sceneDraft.trim())) - 2 :
      this.byteLength(this.input.trim());
    const limit: number = scene ? this.sceneLimit : this.messageLimit;
    if (limit < 0 || !this.conversationId) { return ''; }
    const usage: string = size + ' / ' + limit + ' 字节';
    if (size > limit) {
      return usage + (scene ? ' · 场景过长，本轮可能不采用' : ' · 超出预估上限，请缩短消息或角色设定');
    }
    return scene ? usage + ' · 历史和消息会占用部分空间' : '本条消息 ' + usage;
  }

  private omissionHint(manifest: ContextManifest): string {
    const names: string[] = ['scene', 'summary', 'history', 'worldbook', 'memories', 'story',
      'relationship', 'persona', 'state', 'examples', 'role_scenario'];
    const labels: string[] = ['场景', '历史摘录', '近期消息', '世界书', '现实记忆', '剧情约定',
      '关系阶段', '个人资料', '语气', '对话示例', '角色背景'];
    const skipped: string[] = [];
    const reasons: string[] = [];
    let unmatched: number = 0;
    let disabled: number = 0;
    (manifest.omitted || []).forEach((entry: ContextOmission) => {
      const index: number = names.indexOf(entry.section);
      if (index === -1) { return; }
      if (entry.reason === 'budget_exceeded' || entry.reason === 'book_budget_exceeded') {
        if (!skipped.includes(labels[index])) { skipped.push(labels[index]); }
      } else if (entry.section === 'worldbook' && entry.reason === 'not_matched') {
        unmatched++;
      } else if (entry.section === 'worldbook' && entry.reason === 'disabled') {
        disabled++;
      } else {
        let reason: string = '';
        if (entry.reason === 'stale_source') { reason = '摘录来源已失效'; }
        if (entry.reason === 'persona_name_override') { reason = '当前称呼优先于旧记忆'; }
        if (entry.reason === 'unconfirmed_or_inactive') { reason = '部分记忆未确认或已停用'; }
        if (entry.reason === 'roleplay_memory_isolation') { reason = '角色扮演不使用现实记忆'; }
        if (reason && !reasons.includes(reason)) { reasons.push(reason); }
      }
    });
    if (unmatched) { reasons.push('世界书有 ' + unmatched + ' 条未命中关键词'); }
    if (disabled) { reasons.push('世界书有 ' + disabled + ' 条已停用'); }
    (manifest.sections || []).forEach((section: ContextSection) => {
      if (section.name === 'summary' && section.omitted_message_count) {
        reasons.push('摘录另有 ' + section.omitted_message_count + ' 条消息未放入');
      }
    });
    if (skipped.length > 0) { reasons.unshift('受上下文容量限制，部分内容未采用（' + skipped.join('、') + '）'); }
    return reasons.join('。');
  }

  private async storyChanged(): Promise<void> {
    this.contextEntries = [];
    this.contextStoryCount = 0;
    this.contextWeb = '';
    this.contextOmissions = '';
    this.contextStale = true;
    this.contextCharacterRevision = 0;
    this.contextBudget = '';
  }

  private async showContext(): Promise<void> {
    if (!this.connected || this.working || this.busy || !this.conversationId) { return; }
    this.working = true;
    const id: string = this.conversationId;
    const revision: number = this.connectionRevision;
    try {
      const manifest = await this.api.request<ContextManifest>('/v1/conversations/' + id + '/context');
      if (id !== this.conversationId || revision !== this.connectionRevision) { return; }
      this.contextStale = manifest.stale === true;
      this.contextOmissions = this.omissionHint(manifest);
      this.contextStoryCount = (manifest.sections || []).filter((item: ContextSection) => item.name === 'story').length;
      const web = (manifest.sections || []).find((item: ContextSection) => item.name === 'web');
      this.contextWeb = web && manifest.web_status === 'ready' ?
        this.modeLabelFor(manifest.web_mode || 'search') + ' · ' + (web.source_count || 0) + ' 条参考来源' :
        manifest.web_status === 'unused' ? '自动联网 · 本轮未使用网络资料' : '';
      this.contextBudget = manifest.budget ?
        '预计输入 ' + manifest.budget.input_tokens + ' / ' + manifest.budget.input_limit + '（按字节估算）' : '';
      this.contextEntries = manifest.worldbook_entries || [];
      this.contextMemoryCount = manifest.memory_ids ? manifest.memory_ids.length : 0;
      this.contextCharacterRevision = manifest.character_revision || 0;
      this.openChatPanel('context');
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
      this.clearTurn();
      this.notice = '本次会话说明已保存，可在本轮使用中查看是否采用';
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
    const account: number = this.connectionRevision;
    try {
      const impact = await this.deletionImpact();
      if (account !== this.connectionRevision || id !== this.conversationId) { return; }
      const title: string = scope === 'all' ? '清空全部聊天？' : scope === 'conversation' ? '删除当前会话？' : '删除这条消息？';
      const answer = await this.getUIContext().getPromptAction().showDialog({ title: title,
        message: impact + (scope === 'all' ? '将删除该账号所有角色的聊天。' :
          '为避免旧内容再次出现，还会清空该账号所有角色、所有会话中已有的助手回复。') +
          '关联记忆、剧情约定、互动进度和摘要会一并清理，角色卡、世界书和独立资料保留。此操作无法撤销。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '删除', color: '#AE534D' }] });
      if (answer.index !== 1 || account !== this.connectionRevision || id !== this.conversationId) { return; }
      const path: string = scope === 'all' ? '/v1/conversations' : '/v1/conversations/' + id +
        (scope === 'message' ? '/messages/' + messageId : '');
      const deleted = await this.api.request<DeletionJob>(path, http.RequestMethod.DELETE);
      if (account !== this.connectionRevision) { return; }
      this.generation++;
      if (scope === 'all') { this.turns = new ConversationTurns(); }
      else { this.turns.clearPending(); }
      this.clearTurn();
      this.clearMemoryDetail();
      this.clearMemoryList();
      this.messages = [];
      this.hasOlderMessages = false;
      if (scope !== 'message') {
        this.changeDraft('');
        this.sceneDraft = '';
        this.sceneRevision = 0;
        this.conversationId = '';
        this.conversations = [];
        this.hasMoreConversations = false;
        const remaining = await this.api.request<ConversationInfo[]>(this.conversationPath());
        if (account !== this.connectionRevision) { return; }
        this.conversations = remaining;
        this.hasMoreConversations = this.conversations.length >= 100;
        if (this.conversations.length) { this.applyConversation(this.conversations[0]); }
      }
      this.refreshMemories();
      await this.refreshMessages();
      if (account !== this.connectionRevision) { return; }
      this.notice = deleted.status === 'completed' ? '已删除并清理关联内容，人物设定已保留' :
        '已停止使用删除内容，关联清理将在后台完成';
    } catch (error) {
      if (account === this.connectionRevision) { this.error(error as Error); }
    } finally { if (account === this.connectionRevision) { this.working = false; } }
  }

  @Builder
  private chatHeader() {
    Row({ space: 5 }) {
      Row({ space: 10 }) {
        PersonMark({ name: this.characterName, roleplay: this.characterMode === 'roleplay' })
        Column({ space: 4 }) {
          Row({ space: 3 }) {
            Text(this.characterName).fontSize(18).fontColor(Colors.ink).fontWeight(FontWeight.Bold)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).flexShrink(1)
            Image($r('app.media.ic_down')).width(15).height(15)
          }.width('100%')
          Text(this.characterArchived ? '已归档 · 只读' : this.busy ? '正在回复…' :
            this.characterMode === 'roleplay' ? '角色扮演' : '现实陪伴')
            .fontSize(12).fontColor(Colors.secondary).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      }.layoutWeight(1).id('switchCharacter').accessibilityText('切换角色，当前为' + this.characterName)
      .onClick(() => { this.tab = Page.Characters; })
      IconButton({ icon: $r('app.media.ic_history'), label: '历史会话', action: (): void => { this.showHistory(); } })
        .id('showHistory').enabled(!this.busy && !this.working)
      IconButton({ icon: $r('app.media.ic_add'), label: '新对话', filled: true, action: (): void => { this.createConversation(); } })
        .id('newConversation').enabled(!this.busy && !this.working && !this.characterArchived)
      IconButton({ icon: $r('app.media.ic_more'), label: '会话选项', action: (): void => { this.openChatPanel('tools'); } })
        .id('chatTools').enabled(!this.busy && !this.working)
    }.width('100%').padding({ left: 16, right: 12, top: 12, bottom: 12 })
  }

  @Builder
  private panelHeader(title: string) {
    Row({ space: 12 }) {
      IconButton({ icon: $r('app.media.ic_back'), label: '返回聊天', action: (): void => { this.openChatPanel(''); } })
        .enabled(!this.working)
      Text(title).fontSize(21).fontWeight(FontWeight.Bold).fontColor(Colors.ink).layoutWeight(1)
      if (this.chatPanel === 'history') {
        IconButton({ icon: $r('app.media.ic_add'), label: '新对话', filled: true, action: (): void => { this.createConversation(); } })
          .enabled(!this.working && !this.characterArchived)
      }
    }.width('100%').padding({ left: 16, right: 16, top: 12, bottom: 12 })
  }

  @Builder
  private historyPage() {
    this.panelHeader('历史会话')
    List({ space: 10 }) {
      ListItem() {
        Text(this.characterName + ' · ' + (this.historyLoading ? '正在加载会话…' :
          '最近 ' + this.conversations.length + ' 个会话'))
          .fontSize(14).fontColor(Colors.secondary).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      ForEach(this.conversations, (item: ConversationInfo) => {
        ListItem() {
          Row({ space: 12 }) {
            Image($r('app.media.ic_chat')).width(22).height(22)
            Column({ space: 5 }) {
              Text(item.title).fontColor(Colors.ink).fontSize(16).fontWeight(FontWeight.Medium)
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text((item.mode === 'roleplay' ? '角色扮演' : '现实陪伴') + (item.id === this.conversationId ? ' · 当前会话' : ''))
                .fontSize(13).fontColor(item.id === this.conversationId ? Colors.brand : Colors.secondary)
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
            Image(item.id === this.conversationId ? $r('app.media.ic_check') : $r('app.media.ic_next')).width(19).height(19)
          }.padding(16).width('100%').borderRadius(17)
          .backgroundColor(item.id === this.conversationId ? Colors.mint : Colors.surface)
          .id('conversation-' + item.id).enabled(!this.working).onClick(() => { this.openConversation(item.id); })
        }
      }, (item: ConversationInfo) => item.id + ':' + item.scene_revision)
      if (this.hasMoreConversations) {
        ListItem() {
          Button('查看更早的会话').attributeModifier(secondaryAction).id('moreConversations')
            .enabled(!this.working && !this.historyLoading).onClick(() => { this.showHistory(true); })
        }
      }
      ListItem() {
        Column({ space: 10 }) {
          if (this.conversationId) {
            Button('删除当前会话').id('deleteConversation').attributeModifier(dangerAction)
              .onClick(() => { this.deleteChat('conversation'); }).enabled(!this.working)
          }
          Button('清空所有角色的聊天').id('clearAllConversations').attributeModifier(dangerAction)
            .onClick(() => { this.deleteChat('all'); }).enabled(!this.working)
        }.padding({ top: 16, bottom: 20 }).width('100%')
      }
    }.width('100%').layoutWeight(1).padding({ left: 16, right: 16 })
  }

  @Builder
  private toolRow(icon: Resource, title: string, hint: string, action: () => void, available: boolean, key: string) {
    Row({ space: 13 }) {
      Image(icon).width(23).height(23)
      Column({ space: 4 }) {
        Text(title).fontSize(16).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
        Text(hint).fontSize(13).fontColor(Colors.secondary).lineHeight(20)
      }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      Image($r('app.media.ic_next')).width(18).height(18)
    }.width('100%').padding(16).backgroundColor(Colors.surface).borderRadius(18)
      .id(key).enabled(available && !this.working).opacity(available ? 1 : 0.5).onClick(action)
  }

  @Builder
  private chatTools() {
    this.panelHeader('会话选项')
    Scroll() {
      Column({ space: 10 }) {
        Text(this.characterMode === 'roleplay' ? '角色扮演不会读取或整理现实长期记忆。' :
          this.memoryEnabled ? '现实陪伴可使用已确认的记忆。' : '已暂停整理新记忆。')
          .fontSize(14).lineHeight(22).fontColor(Colors.secondary).margin({ bottom: 4 })
        this.toolRow($r('app.media.ic_scene'), '会话场景', '为这次对话补充背景和互动方式',
          (): void => { this.openChatPanel('scene'); }, !!this.conversationId && !this.characterArchived, 'editScene')
        if (this.characterMode === 'roleplay') {
          this.toolRow($r('app.media.ic_book'), '视觉小说', '逐句阅读，选择回应或自己回答',
            (): void => { this.openChatPanel('novel'); }, !!this.conversationId && !this.characterArchived, 'openNovel')
          this.toolRow($r('app.media.ic_state'), '剧情与关系',
            this.chatToolsVersion >= 1 ? '管理这个角色的跨会话约定与互动进度' : '更新后端后可用',
            (): void => { this.openChatPanel('story'); }, this.chatToolsVersion >= 1 && !!this.conversationId, 'openStory')
        }
        this.toolRow($r('app.media.ic_book'), '本轮使用', '查看本次回复用到的世界书和记忆',
          (): void => { this.showContext(); }, !!this.conversationId, 'showContext')
        this.toolRow($r('app.media.ic_refresh'), '刷新聊天', '从服务端同步消息和记忆',
          (): void => { this.openChatPanel(''); this.recoverConversation(true); }, true, 'refreshChat')
        this.toolRow($r('app.media.ic_delete'), '管理消息', '选择要删除的单条消息',
          (): void => { this.openChatPanel('manage'); }, this.messages.length > 0, 'manageMessages')
      }.width('100%').padding(16).alignItems(HorizontalAlign.Start)
    }.width('100%').layoutWeight(1).align(Alignment.Top)
  }

  @Builder
  private scenePage() {
    this.panelHeader('会话场景')
    Scroll() {
      Column({ space: 14 }) {
        Text('仅在当前会话中生效。清空并保存后，将继续使用角色卡的默认场景。')
          .fontSize(14).lineHeight(22).fontColor(Colors.secondary)
        TextArea({ placeholder: '例如，傍晚在公园散步，慢慢聊聊今天的事…', text: this.sceneDraft })
          .id('conversationScene').attributeModifier(areaStyle).backgroundColor(Colors.surface)
          .height(180).maxLength(4000).enabled(!this.working)
          .onChange((value: string) => { this.sceneDraft = value; })
        if (this.sceneLimit >= 0) {
          Text(this.budgetHint(true)).fontSize(13).lineHeight(20).fontColor(Colors.secondary).width('100%')
        }
        Button('保存会话说明').attributeModifier(primaryAction).enabled(!this.working && !this.characterArchived)
          .onClick(() => { this.saveScene(); })
      }.padding(16).width('100%').alignItems(HorizontalAlign.Start)
    }.layoutWeight(1).width('100%').align(Alignment.Top)
  }

  @Builder
  private contextPage() {
    this.panelHeader('本轮使用')
    Scroll() {
      Column({ space: 14 }) {
        if (this.contextCharacterRevision) {
          Column({ space: 10 }) {
            SectionTitle('最近一次回复')
            Text('角色卡第 ' + this.contextCharacterRevision + ' 版').fontSize(14).fontColor(Colors.secondary)
            Text(this.contextEntries.length + ' 条世界书设定 · ' + this.contextMemoryCount + ' 条已确认记忆')
              .fontSize(15).fontColor(Colors.brand)
            if (this.contextBudget) { Text(this.contextBudget).fontSize(13).fontColor(Colors.secondary) }
            if (this.contextStoryCount > 0) {
              Text('采用了 ' + this.contextStoryCount + ' 条剧情约定').fontSize(14).fontColor(Colors.brand)
            }
            if (this.contextWeb) {
              Text(this.contextWeb).fontSize(14).fontColor(Colors.brand)
            }
            if (this.contextOmissions) {
              Text(this.contextOmissions).fontSize(13).lineHeight(20).fontColor(Colors.secondary)
            }
          }.width('100%').padding(18).backgroundColor(Colors.mint).borderRadius(18).alignItems(HorizontalAlign.Start)
          ForEach(this.contextEntries, (entry: ContextEntry) => {
            Row({ space: 10 }) {
              Image($r('app.media.ic_book')).width(22).height(22)
              Text(entry.title).fontSize(16).fontColor(Colors.ink).layoutWeight(1)
              Text(entry.reason === 'constant' ? '常驻' : '关键词命中').fontSize(13).fontColor(Colors.secondary)
            }.width('100%').padding(16).backgroundColor(Colors.surface).borderRadius(16)
          }, (entry: ContextEntry) => entry.id + ':' + entry.revision)
        } else {
          Text(this.contextStale ? '最近一轮未完成或设定已变化，下一次回复后可查看。' : '还没有完整的回复，聊一轮后再来看看吧。')
            .fontSize(15).lineHeight(23).fontColor(Colors.secondary)
        }
      }.padding(16).width('100%').alignItems(HorizontalAlign.Start)
    }.layoutWeight(1).width('100%').align(Alignment.Top)
  }

  @Builder
  private modeOption(mode: string, title: string, detail: string) {
    Row({ space: 10 }) {
      Column({ space: 6 }) {
        Text(title).fontSize(16).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
        Text(detail).fontSize(14).lineHeight(21).fontColor(Colors.secondary)
      }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      if (this.draftMode() === mode) {
        Image($r('app.media.ic_check')).width(22).height(22).accessibilityText('已选')
      }
    }.padding(16).width('100%').borderRadius(18)
      .backgroundColor(this.draftMode() === mode ? Colors.mint : Colors.surface)
      .id('sendMode-' + mode).onClick(() => { this.chooseMode(mode); })
  }

  @Builder
  private modePage() {
    this.panelHeader('发送方式')
    Scroll() {
      Column({ space: 12 }) {
        this.modeOption('off', '普通聊天', this.webEnabled ?
          '明确说“帮我搜一下天气”等会自动提取搜索词。发送前可点「仅聊天」，本条就不会联网。' :
          '按当前角色和记忆设置聊天。')
        if (this.webEnabled) {
          this.modeOption('auto', '自动联网', '在当前会话中持续开启。每次只用本条消息和角色卡，DeepSeek 自行决定是否搜索或阅读链接。按模型用量计费。')
          this.modeOption('search', '本次搜索', '仅下一条，也可发送 /搜 加空格和关键词。搜索服务会收到预览中的关键词，请只填写公开信息。搜索成功另计费。')
          Text('联网模式的问答会保存在聊天记录中，消息不参与自动记忆整理。')
            .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
        }
        if (this.privateEnabled) {
          this.modeOption('private', '本次无痕', '仅下一条，也可发送 /无痕 加空格和问题。仍由模型处理，关闭联网，服务端仅留回执，不存问答正文。')
          Text('离开聊天、退到后台、刷新或继续发送时，无痕问答将从本机消失。')
            .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
        }
      }.padding(16).width('100%').alignItems(HorizontalAlign.Start)
    }.layoutWeight(1).width('100%').align(Alignment.Top)
  }

  @Builder
  private sourceCards(id: string, sources: WebSource[]) {
    if (sources.length > 0) {
      Button((this.expandedSources === id ? '收起来源' : '参考来源') + ' · ' + sources.length)
        .id('sources-' + id).fontSize(13).height(40).fontColor(Colors.brand).backgroundColor(Colors.mint)
        .onClick(() => { this.expandedSources = this.expandedSources === id ? '' : id; })
      if (this.expandedSources === id) {
        ForEach(sources, (item: WebSource, index: number) => {
          Column({ space: 5 }) {
            Row({ space: 6 }) {
              Text((index + 1) + '. ' + item.title).fontSize(14).lineHeight(21)
                .fontColor(Colors.ink).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
              Image($r('app.media.ic_next')).width(16).height(16)
            }.width('100%').constraintSize({ minHeight: 40 }).onClick(() => { this.openSource(item.url); })
            Text(item.url).fontColor(Colors.brand).fontSize(13).lineHeight(19)
              .textSelectable(TextSelectableMode.SELECTABLE_UNFOCUSABLE)
              .maxLines(3).textOverflow({ overflow: TextOverflow.Ellipsis })
          }.alignItems(HorizontalAlign.Start).width('100%').padding(12).backgroundColor(Colors.surface).borderRadius(14)
        }, (item: WebSource) => id + '-' + item.url)
      }
    }
  }

  @Builder
  private messageBubble(message: ChatMessage) {
    Row({ space: 8 }) {
      if (message.role === 'user') { Blank() }
      Column({ space: 5 }) {
        if (message.private_turn) {
          Text('无痕 · 仅本次可见').fontSize(12).fontColor(Colors.secondary)
        }
        Text(message.content).fontSize(16).lineHeight(25)
          .fontColor(message.role === 'user' ? Colors.surface : Colors.ink)
          .textSelectable(TextSelectableMode.SELECTABLE_UNFOCUSABLE)
          .padding({ left: 15, right: 15, top: 11, bottom: 11 })
          .backgroundColor(message.role === 'user' ? Colors.brand : Colors.surface)
          .borderRadius({ topLeft: message.role === 'user' ? 19 : 5, topRight: message.role === 'user' ? 5 : 19,
            bottomLeft: 19, bottomRight: 19 })
        if (message.role === 'assistant' && !message.private_turn && message.sources) {
          this.sourceCards(message.id, this.safeSources(message.sources))
        }
        if (this.chatPanel === 'manage' && !message.id.startsWith('draft-')) {
          Button('删除').id('deleteMessage-' + message.id).height(40).fontSize(14)
            .backgroundColor(Colors.rose).fontColor(Colors.danger).enabled(!this.working)
            .onClick(() => { this.deleteChat('message', message.id); })
        }
      }.constraintSize({ maxWidth: '85%' })
        .alignItems(message.role === 'user' ? HorizontalAlign.End : HorizontalAlign.Start)
      if (message.role !== 'user') { Blank() }
    }.width('100%')
  }

  @Builder
  private messageList() {
    List({ space: 14, scroller: this.chatScroller }) {
      if (this.hasOlderMessages && this.messages.length) {
        ListItem() {
          Button(this.earlierLoading ? '加载中…' : '查看更早的消息').attributeModifier(secondaryAction)
            .id('earlierMessages').enabled(!this.working && !this.busy && !this.earlierLoading)
            .onClick(() => { this.loadEarlierMessages(); })
        }
      }
      if (!this.messages.length && !this.busy) {
        ListItem() {
          Column({ space: 10 }) {
            Image($r('app.media.companion')).width(220).height(125).accessibilityLevel('no')
            Text(this.characterArchived ? '这个角色还没有聊天记录' : '想从哪件小事聊起？')
              .fontSize(18).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
            if (!this.characterArchived) {
              Text('和' + this.characterName + '说说今天的心情吧').fontSize(14)
                .fontColor(Colors.secondary).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
            }
          }.width('100%').padding({ top: 44, bottom: 24 })
        }
      }
      ForEach(this.messages, (message: ChatMessage) => {
        ListItem() { this.messageBubble(message) }
      }, (message: ChatMessage) => message.id + (message.content === '[内容已清除]' ? '-cleared' : ''))
      if (this.busy) {
        ListItem() {
          Row() {
            Text(this.replyPreview || this.webProgress(this.webStatus) || '正在想…').fontSize(16).lineHeight(25)
              .fontColor(this.replyPreview ? Colors.ink : Colors.secondary)
              .padding({ left: 15, right: 15, top: 11, bottom: 11 })
              .constraintSize({ maxWidth: '85%' }).backgroundColor(Colors.surface)
              .borderRadius({ topLeft: 5, topRight: 19, bottomLeft: 19, bottomRight: 19 })
          }.width('100%').onAreaChange(() => { this.scrollToLatest(); })
        }
      }
    }.width('100%').layoutWeight(1).padding({ left: 16, right: 16, top: 8, bottom: 12 })
      .onReachEnd(() => { this.followReplies = true; })
      .onDidScroll((offset: number, state: ScrollState) => {
        if (offset < -1 && state === ScrollState.Scroll) { this.followReplies = false; }
      })
      .onAreaChange(() => { this.scrollToLatest(); })
  }

  @Builder
  private searchPreview() {
    Row({ space: 8 }) {
      Column({ space: 3 }) {
        Text('将搜索「' + this.searchWords(this.input.trim()) + '」')
          .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).fontSize(13)
          .lineHeight(18).fontColor(Colors.brand).id('searchPreview')
        Text('仅限公开信息 · 搜索成功另计费 · ' + Array.from(this.searchWords(this.input.trim())).length + '/512 字')
          .fontSize(12).lineHeight(17)
          .fontColor(Array.from(this.searchWords(this.input.trim())).length > 512 ? Colors.danger : Colors.secondary)
      }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      Button('仅聊天').id('chatOnly').height(36).fontSize(13).backgroundColor(Colors.mint).fontColor(Colors.brand)
        .enabled(!this.working).onClick(() => { this.toggleChatOnly(); })
    }.width('100%')
  }

  @Builder
  private composer() {
    Column({ space: 8 }) {
      if (this.memorySaving) {
        Text('正在保存记忆设置，完成后可发送').width('100%').fontSize(12).lineHeight(17).fontColor(Colors.secondary)
      }
      if (!this.busy && !this.retryAvailable) {
        if (this.showSearchPreview()) {
          this.searchPreview()
        } else if (this.draftMode() !== 'off') {
          Text(this.modeHint(this.draftMode())).width('100%').fontSize(12).lineHeight(17).fontColor(Colors.secondary)
        } else if (this.chatOnly) {
          Row({ space: 8 }) {
            Text('本条仅聊天，不联网').fontSize(13).fontColor(Colors.secondary).layoutWeight(1)
            if (this.sendMode === 'auto' || detectSearch(this.input).query.length > 0) {
              Button('撤销').id('undoChatOnly').height(36).fontSize(13).backgroundColor(Colors.soft).fontColor(Colors.brand)
                .enabled(!this.working).onClick(() => { this.toggleChatOnly(); })
            }
          }.width('100%')
        } else if (this.webEnabled && detectSearch(this.input).needsQuery) {
          Text('请在后面输入想搜索的关键词').width('100%').fontSize(12).lineHeight(17).fontColor(Colors.secondary)
        } else if (this.sendMode === 'auto') {
          Text('本条不联网').width('100%').fontSize(12).lineHeight(17).fontColor(Colors.secondary)
        }
      }
      if (this.draftMode() !== 'search' && this.messageLimit >= 0 && this.input.trim().length > 0 && this.conversationId) {
        Text(this.budgetHint(false)).id('messageBudget').fontSize(12).width('100%')
          .fontColor(this.byteLength(this.input.trim()) > this.messageLimit ? Colors.danger : Colors.secondary)
      }
      if (this.retryAvailable && !this.busy) {
        if (this.pendingMode !== 'off') {
          Text(this.modeLabelFor(this.pendingMode) + (this.retryStatus === 'ended' ?
            ' · 重新发送会发起新请求，可能再次计费' : ' · 先核对回复，重试沿用原请求编号'))
            .fontSize(12).lineHeight(17).fontColor(Colors.secondary).width('100%')
        }
        Row({ space: 8 }) {
          Text(this.pendingText).layoutWeight(1).fontSize(14).fontColor(Colors.secondary)
            .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Button(this.retryStatus === 'running' ? '核对回复' : this.retryStatus === 'ended' ? '重新发送' : '重试上一条')
            .id('retryMessage').fontSize(14).height(40)
            .fontColor(Colors.brand).backgroundColor(Colors.mint).enabled(!this.working && !this.memorySaving)
            .onClick(() => { this.sendMessage(true); })
          Button('忽略').id('dismissRetry').height(40).fontSize(14)
            .fontColor(Colors.secondary).backgroundColor(Colors.surface).enabled(!this.working)
            .onClick(() => { this.clearPending(); this.notice = ''; })
        }.width('100%')
      }
      if (this.characterArchived) {
        Button('选择其他角色').attributeModifier(secondaryAction).onClick(() => { this.tab = Page.Characters; })
      } else {
        Row({ space: 8 }) {
          if (this.webEnabled || this.privateEnabled) {
            Button({ type: ButtonType.Capsule }) {
              Row({ space: 4 }) {
                Text(this.modeLabelFor(this.draftMode())).fontSize(13).fontColor(Colors.brand)
                Image($r('app.media.ic_down')).width(13).height(13)
              }
            }.height(44).padding({ left: 10, right: 8 }).id('chooseSendMode')
              .backgroundColor(this.draftMode() === 'off' ? Colors.soft : Colors.mint)
              .accessibilityText('发送方式，当前' + this.modeLabelFor(this.draftMode()))
              .enabled(!this.working && !this.busy && !this.retryAvailable)
              .onClick(() => { this.openChatPanel('mode'); })
          }
          TextArea({ placeholder: this.sendMode === 'search' ? '公开关键词…' : this.sendMode === 'private' ?
            '本次无痕…' : '说点什么…', text: this.input }).id('chatInput')
            .layoutWeight(1).fontSize(16).fontColor(Colors.ink).placeholderColor(Colors.secondary)
            .backgroundColor(Color.Transparent).caretColor(Colors.brand).maxLength(8000).maxLines(4)
            .constraintSize({ minHeight: 44, maxHeight: 116 }).padding({ left: 10, top: 11, bottom: 10, right: 4 })
            .enterKeyType(EnterKeyType.Send).onSubmit(() => { this.sendMessage(); })
            .onChange((value: string) => { this.changeDraft(value); })
          if (this.busy) {
            Button({ type: ButtonType.Circle }) {
              Row().width(15).height(15).borderRadius(4).backgroundColor(Colors.surface)
            }.width(44).height(44).id('stopReply').accessibilityText('停止回复')
              .backgroundColor(Colors.brand).onClick(() => { this.stopReply(); })
          } else {
            Button({ type: ButtonType.Circle }) {
              Image($r('app.media.ic_send')).width(24).height(24)
            }.width(44).height(44).id('sendMessage').accessibilityText('发送')
              .backgroundColor(Colors.brand)
              .enabled(!this.working && !this.memorySaving && !this.retryAvailable && this.input.trim().length > 0)
              .onClick(() => { this.sendMessage(); })
          }
        }.alignItems(VerticalAlign.Bottom).width('100%').padding(6)
          .border({ width: 1, color: Colors.line }).backgroundColor(Colors.surface).borderRadius(25)
      }
    }.width('100%').padding({ left: 14, right: 14, top: 6, bottom: 12 })
  }

  @Builder
  private chatPage() {
    Column() {
      if (this.openingChat) {
        Column({ space: 14 }) {
          LoadingProgress().width(34).height(34).color(Colors.brand)
          Text(this.openingChat).fontSize(16).fontColor(Colors.ink).maxLines(2)
            .textAlign(TextAlign.Center).textOverflow({ overflow: TextOverflow.Ellipsis })
          Button('返回').id('cancelOpening').height(40).fontSize(15)
            .fontColor(Colors.brand).backgroundColor(Colors.mint).onClick(() => { this.cancelOpening(true); })
        }.layoutWeight(1).width('100%').padding(24).justifyContent(FlexAlign.Center)
      } else if (this.chatPanel === 'history') {
        this.historyPage()
      } else if (this.chatPanel === 'tools') {
        this.chatTools()
      } else if (this.chatPanel === 'novel' || this.chatPanel === 'novelMode') {
        NovelStage({
          name: this.characterName, text: this.novelText(), streaming: this.busy,
          active: this.foreground && this.tab === Page.Chat && this.chatPanel === 'novel',
          privateTurn: this.busy ? this.pendingMode === 'private' :
            !!this.messages[this.messages.length - 1]?.private_turn,
          hasSources: !this.busy && !!this.messages[this.messages.length - 1]?.sources?.length,
          lastInput: this.novelLastInput(), editable: this.novelReady(),
          writing: this.novelWriting || !!this.input,
          canCancel: !this.input,
          onClose: (): void => { this.openChatPanel(''); this.scrollToLatest(true); },
          onWrite: (line: string): void => { this.writeNovelLine(line); },
          onCancel: (): void => { this.cancelNovelLine(); }
        }).width('100%').layoutWeight(1)
          .visibility(this.chatPanel === 'novelMode' ? Visibility.None : Visibility.Visible)
        if (this.chatPanel === 'novelMode') {
          this.modePage()
        } else if (this.busy && !this.input) {
          Button('停止回复').id('stopNovelReply').height(40).margin(5)
            .fontColor(Colors.brand).backgroundColor(Colors.mint).onClick(() => { this.stopReply(); })
        } else if (this.novelWriting || this.input || !this.novelReady()) {
          this.composer()
        }
      } else if (this.chatPanel === 'mode') {
        this.modePage()
      } else if (this.chatPanel === 'story') {
        StoryManager({
          api: this.api, characterId: this.characterId, characterName: this.characterName,
          conversationId: this.conversationId, archived: this.characterArchived,
          onBack: (): void => { this.openChatPanel('tools'); },
          onChanged: (): Promise<void> => this.storyChanged(),
          onWorking: (working: boolean): void => { this.working = working; },
          onNotice: (text: string): void => { this.notice = text; },
          onError: (error: Error): void => { this.error(error); }
        }).layoutWeight(1).width('100%')
      } else if (this.chatPanel === 'scene') {
        this.scenePage()
      } else if (this.chatPanel === 'context') {
        this.contextPage()
      } else {
        if (this.chatPanel === 'manage') { this.panelHeader('管理消息') }
        else { this.chatHeader() }
        Divider().color(Colors.line)
        this.messageList()
        if (!this.followReplies && !this.chatPanel) {
          Button('回到最新消息').id('jumpToLatest').fontSize(13).fontColor(Colors.brand)
            .height(40).backgroundColor(Colors.mint).onClick(() => { this.scrollToLatest(true); })
        }
        if (!this.chatPanel) { this.composer() }
      }
    }.width('100%').height('100%').constraintSize({ maxWidth: this.chatPanel === 'novel' ? '100%' : 760 })
  }

  @Builder
  private memoryHeader() {
    Row({ space: 8 }) {
      if (this.addingMemory || this.detailId || this.detailLoading) {
        IconButton({ icon: $r('app.media.ic_back'), label: '返回记忆列表', action: (): void => {
          this.addingMemory = false;
          this.closeMemoryDetail();
        } }).id('closeMemoryDetail').enabled(!this.working && !this.busy)
        Text(this.addingMemory ? '添加记忆' : '记忆详情').fontSize(21).fontWeight(FontWeight.Bold)
          .fontColor(Colors.ink).layoutWeight(1)
      } else {
        Text('记忆').fontSize(26).fontWeight(FontWeight.Bold).fontColor(Colors.ink).layoutWeight(1)
      }
      if (!this.addingMemory) {
        IconButton({ icon: $r('app.media.ic_refresh'), label: '刷新记忆',
          action: (): void => {
            this.refreshMemories();
            if (this.detailId) { this.selectMemory(this.detailId); }
          } })
          .id('refreshMemories').enabled(!this.working && !this.busy && !this.detailLoading && !this.memoryLoading)
      }
      if (!this.addingMemory && !this.detailId && !this.detailLoading && !this.characterArchived) {
        IconButton({ icon: $r('app.media.ic_add'), label: '添加记忆', filled: true,
          action: (): void => { this.addingMemory = true; } }).id('openNewMemory').enabled(!this.working && !this.busy)
      }
    }.width('100%').padding({ top: 12, bottom: 12, left: 18, right: 16 })
  }

  @Builder
  private memoryEditor() {
    Scroll() {
      Column({ space: 12 }) {
        Column({ space: 12 }) {
          if (this.addingMemory) {
            Text('让' + this.characterName + '记住').fontSize(16).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
            TextArea({ placeholder: '写下一件希望对方记住的事…', text: this.newMemory })
              .id('newMemory').attributeModifier(areaStyle).height(150).maxLength(2000)
              .enabled(!this.working && !this.busy).onChange((value: string) => { this.newMemory = value; })
            Text('手动添加的记忆只供这个角色在现实陪伴时使用。')
              .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
            Button('添加记忆').id('addMemory').attributeModifier(primaryAction)
              .enabled(!this.working && !this.busy && this.newMemory.trim().length > 0)
              .onClick(() => { this.addMemory(); })
          } else {
            Text(this.memoryStatus(this.detailStatus) + ' · 第 ' + this.detailRevision + ' 版')
              .fontSize(15).fontWeight(FontWeight.Medium).fontColor(Colors.brand)
            if (this.detailStatus === 'superseded') {
              Text(this.detailContent).fontSize(16).lineHeight(24).fontColor(Colors.secondary)
                .textSelectable(TextSelectableMode.SELECTABLE_UNFOCUSABLE)
            } else {
              TextArea({ text: this.detailContent }).id('memoryContent').attributeModifier(areaStyle)
                .height(130).maxLength(2000).enabled(!this.working && !this.busy && !this.detailLoading)
                .onChange((value: string) => { this.detailContent = value; })
              if (this.detailStatus === 'candidate') {
                Text('确认后，这条记忆才会用于后续的现实陪伴。').fontSize(13).lineHeight(20).fontColor(Colors.secondary)
                Button('确认记住').id('confirmMemory').attributeModifier(primaryAction)
                  .enabled(!this.working && !this.busy && !this.detailLoading && this.detailContent.trim().length > 0)
                  .onClick(() => { this.saveMemory(true); })
              }
              Button(this.detailStatus === 'candidate' ? '仅保存修改' : '保存纠正').id('saveMemory')
                .attributeModifier(this.detailStatus === 'candidate' ? secondaryAction : primaryAction)
                .enabled(!this.working && !this.busy && !this.detailLoading && this.detailContent.trim().length > 0 &&
                  this.detailContent.trim() !== this.originalMemory)
                .onClick(() => { this.saveMemory(); })
            }
          }
        }.width('100%').padding(18).backgroundColor(Colors.surface).borderRadius(20).alignItems(HorizontalAlign.Start)
        if (!this.addingMemory) {
          Column({ space: 12 }) {
            SectionTitle('来源')
            if (!this.evidence.length) {
              Text('由你手动添加').fontSize(14).fontColor(Colors.secondary)
            }
            ForEach(this.evidence, (item: MemoryEvidence) => {
              Text(item.content).fontSize(14).lineHeight(22).fontColor(Colors.secondary)
            }, (item: MemoryEvidence) => item.id)
            Divider().color(Colors.line)
            SectionTitle('修改记录')
            ForEach(this.versions, (item: MemoryVersion) => {
              Row({ space: 12 }) {
                Text('第 ' + item.revision + ' 版').fontSize(13).fontColor(Colors.brand)
                Text(item.content).fontSize(14).lineHeight(22).fontColor(Colors.secondary).layoutWeight(1)
              }.width('100%').alignItems(VerticalAlign.Top)
            }, (item: MemoryVersion) => this.detailId + ':' + item.revision)
          }.width('100%').padding(18).backgroundColor(Colors.surface).borderRadius(20).alignItems(HorizontalAlign.Start)
          Button('忘记这条记忆').id('deleteMemory').attributeModifier(dangerAction)
            .enabled(!this.working && !this.busy && !this.detailLoading).onClick(() => { this.deleteMemory(); })
        }
      }.width('100%').padding(16).alignItems(HorizontalAlign.Start)
    }.layoutWeight(1).width('100%').align(Alignment.Top)
  }

  @Builder
  private memoryFilterButton(status: string, title: string) {
    Button(title, { type: ButtonType.Normal }).layoutWeight(1).height(40).fontSize(13).padding(2)
      .fontWeight(this.memoryFilter === status ? FontWeight.Bold : FontWeight.Normal)
      .backgroundColor(this.memoryFilter === status ? Colors.surface : Color.Transparent)
      .fontColor(this.memoryFilter === status ? Colors.brand : Colors.secondary)
      .borderRadius(12).id('filter-' + status).onClick(() => { this.changeMemoryFilter(status); })
  }

  @Builder
  private memoryList() {
    List({ space: 12 }) {
      ListItem() {
        Column({ space: 12 }) {
          Row({ space: 10 }) {
            PersonMark({ name: this.characterName, roleplay: this.characterMode === 'roleplay' })
            Column({ space: 4 }) {
              Text(this.characterName).fontSize(17).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
                .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(this.characterMode === 'roleplay' ? '扮演会话不使用现实记忆' : '现实陪伴 · 当前角色的记忆')
                .fontSize(13).lineHeight(19).fontColor(Colors.secondary)
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
          }.width('100%')
          Divider().color(Colors.line)
          Row({ space: 12 }) {
            Column({ space: 4 }) {
              Text('自动整理新记忆').fontSize(16).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
              Text(this.memorySaving ? '正在保存设置…' : '对账号下所有现实陪伴会话生效')
                .fontSize(12).lineHeight(18).fontColor(Colors.secondary)
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
            Toggle({ type: ToggleType.Switch, isOn: this.memoryEnabled }).selectedColor(Colors.brand)
              .enabled(!this.busy && !this.working).accessibilityText('自动整理新记忆')
              .onChange((value: boolean) => { this.setMemoryEnabled(value); })
          }.width('100%')
        }.width('100%').padding(16).backgroundColor(Colors.surface).borderRadius(20)
      }
      ListItem() {
        Row({ space: 2 }) {
          this.memoryFilterButton('all', '全部')
          this.memoryFilterButton('candidate', '待确认')
          this.memoryFilterButton('active', '已记住')
          this.memoryFilterButton('superseded', '已替代')
        }.width('100%').padding(4).backgroundColor(Colors.mint).borderRadius(16)
      }
      if (!this.memoryLoading && !this.memoryError && this.visibleMemories().length === 0) {
        ListItem() {
          Column({ space: 10 }) {
            Image($r('app.media.ic_memory')).width(36).height(36)
            Text(this.memoryFilter === 'all' ? '还没有记忆' : '暂无' + this.memoryStatus(this.memoryFilter) + '的记忆')
              .fontSize(17).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
            if (this.memoryFilter === 'all' && !this.characterArchived) {
              Text('点右上角的加号，记下一个称呼或偏好。').fontSize(14).fontColor(Colors.secondary)
            }
          }.padding({ top: 40, bottom: 24 }).width('100%')
        }
      }
      ForEach(this.visibleMemories(), (item: MemoryItem) => {
        ListItem() {
          Row({ space: 12 }) {
            Column({ space: 8 }) {
              Text(this.memoryStatus(item.status)).fontSize(12).fontWeight(FontWeight.Medium)
                .fontColor(item.status === 'candidate' ? Colors.amber : item.status === 'active' ? Colors.brand : Colors.secondary)
                .backgroundColor(item.status === 'candidate' ? Colors.peach : item.status === 'active' ? Colors.mint : Colors.soft)
                .padding({ left: 9, right: 9, top: 4, bottom: 4 }).borderRadius(9)
              Text(item.content).fontSize(16).lineHeight(24).fontColor(Colors.ink)
                .maxLines(4).textOverflow({ overflow: TextOverflow.Ellipsis })
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
            Image($r('app.media.ic_next')).width(18).height(18)
          }.width('100%').id('memory-' + item.id).padding(16).backgroundColor(Colors.surface).borderRadius(18)
            .enabled(!this.busy && !this.working).onClick(() => { this.selectMemory(item.id); })
        }
      }, (item: MemoryItem) => item.id + ':' + item.revision + ':' + item.status)
      if (this.memoryLoading) {
        ListItem() {
          Text('正在读取记忆…').fontSize(14).fontColor(Colors.secondary).textAlign(TextAlign.Center)
            .width('100%').padding(16)
        }
      } else if (this.memoryError) {
        ListItem() {
          Column({ space: 10 }) {
            Text(this.memoryError).fontSize(14).lineHeight(20).fontColor(Colors.secondary)
            Button('重新加载记忆').id('retryMemories').attributeModifier(secondaryAction)
              .onClick(() => { this.refreshMemories(this.hasMoreMemories); })
          }.width('100%').padding({ top: 12, bottom: 20 })
        }
      } else if (this.hasMoreMemories) {
        ListItem() {
          Button('查看更多记忆').id('moreMemories').attributeModifier(secondaryAction)
            .onClick(() => { this.refreshMemories(true); })
        }
      }
    }.layoutWeight(1).width('100%').padding({ left: 16, right: 16, bottom: 16 })
  }

  @Builder
  private memoryPage() {
    Column() {
      this.memoryHeader()
      if (this.detailLoading && !this.detailId) {
        LoadingProgress().width(36).height(36).color(Colors.brand).margin({ top: 32 })
      } else if (this.addingMemory || this.detailId) {
        this.memoryEditor()
      } else {
        this.memoryList()
      }
    }.width('100%').height('100%').constraintSize({ maxWidth: 680 })
  }

  @Builder
  private noticeBar() {
    Row({ space: 8 }) {
      Text(this.notice).id('notice').fontSize(14).lineHeight(21).layoutWeight(1)
        .fontColor(this.noticeError ? Colors.danger : Colors.brand)
      Button({ type: ButtonType.Circle }) {
        Image($r('app.media.ic_close')).width(18).height(18)
      }.accessibilityText('关闭提示').width(40).height(40).backgroundColor(Color.Transparent)
      .onClick(() => { this.notice = ''; })
    }.width('100%').padding({ left: 16, right: 4, top: 4, bottom: 4 })
      .backgroundColor(this.noticeError ? Colors.rose : Colors.mint).borderRadius(14)
  }

  @Builder
  private loginForm() {
    Column({ space: this.compactHeight ? 6 : 10 }) {
      FieldLabel('服务地址')
      TextInput({ placeholder: 'https://你的域名', text: this.endpoint }).id('endpointInput')
        .attributeModifier(inputStyle).accessibilityText('服务地址')
        .enabled(!this.working).onChange((value: string) => { this.changeEndpoint(value); })
      FieldLabel('连接口令')
      TextInput({ placeholder: '输入账号的独立连接口令', text: this.connectionToken }).id('tokenInput')
        .attributeModifier(inputStyle).type(InputType.Password).enableAutoFill(false)
        .accessibilityText('连接口令').enabled(!this.working)
        .onChange((value: string) => { this.connectionToken = value; })
        .onSubmit(() => { this.connect(); })
      Text('这里填写心伴的口令。DeepSeek API Key 可在连接后单独设置。')
        .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
      if (this.notice) { this.noticeBar() }
      Button(this.working ? '正在连接…' : '连接').id('connectButton').attributeModifier(primaryAction)
        .margin({ top: this.compactHeight ? 4 : 8 }).enabled(!this.working && this.endpoint.trim().length > 0 && this.connectionToken.trim().length > 0)
        .onClick(() => { this.connect(); })
    }.padding(this.compactHeight ? 16 : 20).width('100%').alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(24)
  }

  @Builder
  private loginPage() {
    Scroll() {
      Flex({ direction: this.sideNavigation ? FlexDirection.Row : FlexDirection.Column,
        justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
        Column({ space: 6 }) {
          Image($r('app.media.companion')).width('100%').aspectRatio(360 / 204)
            .constraintSize({ maxWidth: this.compactHeight && !this.sideNavigation ? 184 : 360 })
            .objectFit(ImageFit.Contain).accessibilityLevel('no')
          Text('连接你的心伴').fontSize(this.compactHeight ? 24 : 28).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
          Text('用你的账号同步聊天、角色和记忆').fontSize(14).fontColor(Colors.secondary).textAlign(TextAlign.Center)
        }.width(this.sideNavigation ? '42%' : '100%').flexShrink(0)
        Column({ space: this.compactHeight ? 10 : 18 }) {
          this.loginForm()
          Row({ space: 6 }) {
            Image($r('app.media.ic_lock')).width(16).height(16).accessibilityLevel('no')
            Text('本机只记住服务地址，重启后需重新输入口令').fontSize(12).fontColor(Colors.secondary).flexShrink(1)
          }
        }.width(this.sideNavigation ? '54%' : '100%').flexShrink(0)
          .margin({ top: this.sideNavigation ? 0 : this.compactHeight ? 12 : 18 })
      }.width('100%').constraintSize({ maxWidth: this.sideNavigation ? 880 : 480 })
        .padding({ left: 22, right: 22, top: this.compactHeight ? 8 : 16, bottom: this.compactHeight ? 8 : 28 })
    }.width('100%').height('100%').align(Alignment.Center)
  }

  @Builder
  private modelSettings() {
    Column({ space: 12 }) {
      SectionTitle('我的 DeepSeek API Key')
      if (this.modelSettingsLoaded) {
        Text(this.modelProvider === 'demo' ? '演示模式无需密钥' : this.modelConfigured ?
          '已配置 · ' + this.modelName : '尚未配置').id('modelKeyStatus')
          .fontSize(14).fontWeight(FontWeight.Medium).fontColor(Colors.brand)
        if (!this.modelCanConfigure) {
          Text(this.modelProvider === 'demo' ? '当前使用演示回复，不会调用真实模型。' :
            '演示账号不能保存个人密钥，请断开后换用自己的独立连接口令。')
            .fontSize(14).lineHeight(21).fontColor(Colors.secondary)
        } else if (this.modelRequiresHttps || !this.secureModelConnection()) {
          Text('请使用 HTTPS 服务地址连接后再填写密钥。电脑联调也可使用 USB 本地连接。')
            .fontSize(14).lineHeight(21).fontColor(Colors.secondary)
        } else {
          Text('密钥经验证后加密保存在服务端，仅供你的账号使用。手机不会保存已提交的密钥。')
            .fontSize(14).lineHeight(21).fontColor(Colors.secondary)
          TextInput({ placeholder: this.modelConfigured ? '输入新密钥以更换' : '填写你的 DeepSeek API Key', text: this.modelApiKey })
            .id('modelKeyInput').attributeModifier(inputStyle).type(InputType.Password).enableAutoFill(false)
            .accessibilityText('DeepSeek API Key').maxLength(2048).enabled(!this.working && !this.busy)
            .onChange((value: string) => { this.modelApiKey = value; })
          Button(this.modelSaving ? '正在验证…' : '验证并保存').id('saveModelKey').attributeModifier(primaryAction)
            .enabled(!this.working && !this.busy && this.modelApiKey.trim().length > 0).onClick(() => { this.saveModelKey(); })
          if (this.modelConfigured) {
            Button('移除我的 API Key').id('removeModelKey').attributeModifier(dangerAction)
              .enabled(!this.working && !this.busy).onClick(() => { this.removeModelKey(); })
          }
        }
      }
    }.padding(18).width('100%').backgroundColor(Colors.surface).borderRadius(20).alignItems(HorizontalAlign.Start)
  }

  @Builder
  private settingsPage() {
    Scroll() {
      Column({ space: 16 }) {
        Text('设置').fontSize(26).fontWeight(FontWeight.Bold).fontColor(Colors.ink).margin({ top: 4, bottom: 4 })
        Column({ space: 14 }) {
          Row({ space: 12 }) {
            Image($r('app.media.icon_foreground')).width(48).height(48)
              .backgroundImage($r('app.media.icon_background')).backgroundImageSize(ImageSize.Cover)
              .borderRadius(12).clip(true).accessibilityLevel('no')
            Column({ space: 4 }) {
              Text(this.accountName || '心伴').fontSize(19).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text('已连接 · ' + this.modeLabel).fontSize(13).fontColor(Colors.brand)
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
          }.width('100%')
          Divider().color(Colors.line)
          Row({ space: 10 }) {
            Image($r('app.media.ic_server')).width(20).height(20)
            Text(this.endpoint).layoutWeight(1).fontSize(14).fontColor(Colors.secondary).wordBreak(WordBreak.BREAK_ALL)
          }.width('100%')
        }.alignItems(HorizontalAlign.Start).padding(18).width('100%').backgroundColor(Colors.surface).borderRadius(20)
        this.modelSettings()
        Button('断开连接').id('disconnectButton').attributeModifier(secondaryAction)
          .enabled(!this.working && !this.busy).onClick(() => { this.disconnect(); })
        Text('如需切换账号或服务地址，请先断开连接。').fontSize(13).lineHeight(20).fontColor(Colors.secondary)
      }.padding(18).width('100%').constraintSize({ maxWidth: 600 }).alignItems(HorizontalAlign.Start)
    }.width('100%').height('100%').align(Alignment.Top)
  }

  @Builder
  private rolesPage() {
    CompanionManager({ api: this.api, characterId: this.characterId, characterName: this.characterName,
      archived: this.characterArchived, stateLabel: this.stateLabel, panel: $rolePanel, disabled: this.working || this.busy,
      onSelect: (id: string): void => { this.chooseCharacter(id); },
      onChanged: (): Promise<void> => this.characterSettingsChanged(),
      onNotice: (text: string): void => { this.notice = text; },
      onError: (error: Error): void => { this.error(error); },
      onState: (reset: boolean): void => { this.refreshState(reset); },
      onWorking: (value: boolean): void => { this.working = value; } })
      .width('100%').height('100%').constraintSize({ maxWidth: 680 })
  }

  @Builder
  private navItem(index: number, label: string, icon: Resource) {
    Column({ space: 3 }) {
      Image(icon).width(23).height(23).opacity(this.tab === index ? 1 : 0.78)
        .accessibilityLevel('no')
      Text(label).fontSize(12).fontWeight(this.tab === index ? FontWeight.Bold : FontWeight.Normal)
        .fontColor(this.tab === index ? Colors.brand : Colors.secondary)
    }.width(66).height(54).justifyContent(FlexAlign.Center).borderRadius(18)
      .backgroundColor(this.tab === index ? Colors.mint : Color.Transparent)
  }

  @Builder
  private content() {
    Column() {
      if (this.connected) {
        if (this.notice) { this.noticeBar() }
        Tabs({ index: this.tab, barPosition: this.sideNavigation ? BarPosition.Start : BarPosition.End }) {
          TabContent() { this.chatPage() }.tabBar(this.navItem(Page.Chat, '聊天', $r('app.media.ic_chat')))
          TabContent() { this.memoryPage() }.tabBar(this.navItem(Page.Memories, '记忆', $r('app.media.ic_memory')))
          TabContent() { this.rolesPage() }.tabBar(this.navItem(Page.Characters, '角色', $r('app.media.ic_roles')))
          TabContent() { this.settingsPage() }.tabBar(this.navItem(Page.Settings, '设置', $r('app.media.ic_settings')))
        }.layoutWeight(1).width('100%').vertical(this.sideNavigation).scrollable(!this.sideNavigation)
          .animationDuration(0)
          .barWidth(this.sideNavigation ? 80 : '100%').barHeight(this.sideNavigation ? '100%' : 68)
          .barBackgroundColor(Colors.surface)
          .divider({ strokeWidth: 1, color: Colors.line })
          .onChange((index: number) => {
            if (index !== Page.Chat) { this.leaveChat(); }
            this.tab = index;
            if (index === Page.Chat) { this.scrollToLatest(); }
            if (index !== Page.Settings) { this.modelApiKey = ''; }
          })
      } else {
        this.loginPage()
      }
    }.width('100%').height('100%').backgroundColor(Colors.page)
      .onAreaChange((_previous: Area, current: Area) => {
        this.resizePage(Number(current.width), Number(current.height));
      })
  }

  build() {
    Stack() {
      this.content()
      if (!this.foreground) {
        Column({ space: 12 }) {
          Image($r('app.media.ic_lock')).width(32).height(32)
          Text('心伴').fontSize(18).fontColor(Colors.secondary)
        }.width('100%').height('100%').justifyContent(FlexAlign.Center).backgroundColor(Colors.page)
      }
    }.width('100%').height('100%')
  }
}
