import { http } from '@kit.NetworkKit';
import { Colors, IconButton, PersonMark, SectionTitle, FieldLabel, primaryAction, secondaryAction, dangerAction,
  inputStyle, areaStyle } from './Appearance';
import { ApiClient } from '../services/ApiClient';
import { CharacterInfo, CharacterCardV2, CharacterImportResult, CharacterWrite, PersonaInfo, PersonaWrite,
  WorldbookEntry, WorldbookEntryWrite, WorldbookInfo, WorldbookWrite } from '../models/Types';

export function previousRolePanel(panel: string): string {
  if (panel === 'entry' || panel === 'bookOptions') { return 'book'; }
  if (panel === 'export') { return 'character'; }
  return '';
}

@Component
export struct CompanionManager {
  api: ApiClient = new ApiClient();
  @Prop @Watch('reloadForScope') characterId: string = '';
  @Prop disabled: boolean = false;
  @Link @Watch('showStart') panel: string;
  onSelect: (id: string) => void = (_id: string): void => {};
  onChanged: () => Promise<void> = async (): Promise<void> => {};
  onNotice: (text: string) => void = (_text: string): void => {};
  onWorking: (value: boolean) => void = (_value: boolean): void => {};
  onError: (error: Error) => void = (_error: Error): void => {};
  onState: (reset: boolean) => void = (_reset: boolean): void => {};
  @Prop stateLabel: string = '';
  @Prop archived: boolean = false;
  @Prop characterName: string = '';
  @State private characters: CharacterInfo[] = [];
  @State private books: WorldbookInfo[] = [];
  @State private working: boolean = false;
  @State private loading: boolean = false;
  @State private cardsReady: boolean = false;
  @State private booksReady: boolean = false;
  @State private personaReady: boolean = false;
  @State @Watch('showStart') private section: number = 0;
  private editorScroller: Scroller = new Scroller();
  @State private editId: string = '';
  @State private editRevision: number = 0;
  @State private editName: string = '';
  @State private editDescription: string = '';
  @State private editPersonality: string = '';
  @State private editScenario: string = '';
  @State private editGreeting: string = '';
  @State private editExamples: string = '';
  @State private editRoleplay: boolean = true;
  @State private editDefault: boolean = false;
  @State private editArchived: boolean = false;
  @State private defaultLocked: boolean = false;
  @State private boundBookIds: string[] = [];
  @State private cardJson: string = '';
  @State private bookId: string = '';
  @State private bookRevision: number = 0;
  @State private bookName: string = '';
  @State private scanDepth: string = '8';
  @State private tokenBudget: string = '1200';
  @State private bookEnabled: boolean = true;
  @State private entries: WorldbookEntry[] = [];
  @State private entryId: string = '';
  @State private entryRevision: number = 0;
  @State private entryTitle: string = '';
  @State private entryKeywords: string = '';
  @State private entryContent: string = '';
  @State private entryEnabled: boolean = true;
  @State private entryConstant: boolean = false;
  @State private entryPriority: string = '100';
  @State private personaName: string = '';
  @State private personaDescription: string = '';
  @State private personaRevision: number = 0;
  private personaNameEdited: boolean = false;
  private personaDescriptionEdited: boolean = false;
  private requestRevision: number = 0;
  private mounted: boolean = false;
  private scopeToken: string = '';
  private scopeAddress: string = '';

  aboutToAppear(): void { this.mounted = true; this.reloadForScope(); }
  aboutToDisappear(): void {
    this.mounted = false;
    this.requestRevision++;
    this.clearAccountData();
  }

  private clearAccountData(): void {
    this.scopeToken = '';
    this.scopeAddress = '';
    this.characters = [];
    this.books = [];
    this.cardJson = '';
    this.newCharacter();
    this.newBook();
    this.personaName = '';
    this.personaDescription = '';
    this.personaRevision = 0;
    this.personaNameEdited = false;
    this.personaDescriptionEdited = false;
  }

  private async reloadForScope(): Promise<void> {
    this.panel = '';
    this.cardJson = '';
    this.newCharacter();
    this.newBook();
    // All three lists are account-wide. Keep the same account's cards
    // selectable while the active character and its bindings refresh.
    await this.refresh();
  }

  private async refresh(): Promise<void> {
    try { await this.reload(true); }
    catch (error) { if (this.mounted) { this.onError(error as Error); } }
  }

  private async refreshFromHeader(): Promise<void> {
    if (this.section !== 2 || (!this.personaNameEdited && !this.personaDescriptionEdited)) {
      await this.refresh();
      return;
    }
    await this.run(async (): Promise<void> => {
      const answer = await this.getUIContext().getPromptAction().showDialog({
        title: '重新读取聊天资料？',
        message: '刷新将用服务端的最新资料替换尚未保存的称呼和互动偏好。',
        buttons: [{ text: '保留修改', color: Colors.brand }, { text: '刷新', color: Colors.danger }]
      });
      if (answer.index === 1 && this.mounted) { await this.reload(); }
    });
  }

  private showSection(section: number): void {
    this.section = section;
    this.panel = '';
    if (section === 1) {
      const current = this.characters.find((card: CharacterInfo) => card.id === this.characterId);
      if (current) { this.fillCharacter(current); }
    }
  }

  private back(): void {
    this.panel = previousRolePanel(this.panel);
  }

  private showStart(): void {
    if (this.panel === 'book') {
      // Discard unsaved option changes when returning to the entry list.
      const saved = this.books.find((book: WorldbookInfo) => book.id === this.bookId);
      if (saved) {
        this.bookName = saved.name;
        this.bookEnabled = saved.enabled;
        this.scanDepth = saved.scan_depth.toString();
        this.tokenBudget = saved.token_budget.toString();
      }
    }
    if (this.mounted && !this.loading) { this.editorScroller.scrollEdge(Edge.Top); }
  }

  private panelTitle(): string {
    switch (this.panel) {
      case 'character': return this.editId ? '编辑角色' : '新建角色';
      case 'import': return '导入角色卡';
      case 'export': return '导出角色卡';
      case 'target': return '选择绑定角色';
      case 'newBook': return '新建世界书';
      case 'bookOptions': return '编辑世界书';
      case 'entry': return this.entryId ? '编辑条目' : '新增条目';
      default: return '世界书条目';
    }
  }

  private async openBook(id: string): Promise<void> {
    await this.run(async (): Promise<void> => {
      await this.selectBook(id);
      this.panel = 'book';
    });
  }

  private validNumber(value: string, minimum: number, maximum: number, label: string): number {
    const parsed: number = Number(value);
    if (!/^-?\d+$/.test(value.trim()) || parsed < minimum || parsed > maximum) {
      throw new Error(label + '应为 ' + minimum + ' 到 ' + maximum + ' 之间的整数');
    }
    return parsed;
  }

  private fillCharacter(card: CharacterInfo): void {
    this.editId = card.id;
    this.editRevision = card.revision;
    this.editName = card.name;
    this.editDescription = card.description;
    this.editPersonality = card.personality;
    this.editScenario = card.scenario;
    this.editGreeting = card.first_mes;
    this.editExamples = card.mes_example;
    this.editRoleplay = card.mode === 'roleplay';
    this.editDefault = card.is_default;
    this.defaultLocked = card.is_default;
    this.editArchived = card.archived;
    this.boundBookIds = card.worldbook_ids;
  }

  private async reload(preservePersona: boolean = false): Promise<void> {
    const request: number = ++this.requestRevision;
    const token: string = this.api.token;
    const address: string = this.api.baseUrl;
    if (this.scopeToken && (this.scopeToken !== token || this.scopeAddress !== address)) {
      this.clearAccountData();
      this.panel = '';
    }
    this.scopeToken = token;
    this.scopeAddress = address;
    const current = (): boolean => this.mounted && request === this.requestRevision &&
      token === this.api.token && address === this.api.baseUrl;
    // A failed auxiliary read must neither cancel the role list nor release
    // editor controls before the remaining requests finish.
    const failures: Error[] = [];
    const failed = (error: Error): void => { failures.push(error); };
    this.loading = true;
    this.cardsReady = false;
    this.booksReady = false;
    this.personaReady = false;
    try {
      const roles = this.api.request<CharacterInfo[]>('/v1/characters').then((cards: CharacterInfo[]): void => {
        if (!current()) { return; }
        this.characters = cards;
        const card = cards.find((item: CharacterInfo) => item.id === this.editId) ||
          cards.find((item: CharacterInfo) => item.id === this.characterId);
        if (card) { this.fillCharacter(card); } else { this.newCharacter(); }
        this.cardsReady = true;
      }).catch(failed);
      const worldbooks = this.api.request<WorldbookInfo[]>('/v1/worldbooks').then((books: WorldbookInfo[]): void => {
        if (!current()) { return; }
        this.books = books;
        this.booksReady = true;
      }).catch(failed);
      const profile = this.api.request<PersonaInfo>('/v1/persona').then((persona: PersonaInfo): void => {
        if (!current()) { return; }
        if (!preservePersona || (!this.personaNameEdited && !this.personaDescriptionEdited)) {
          this.personaNameEdited = false;
          this.personaDescriptionEdited = false;
          this.personaName = persona.name;
          this.personaDescription = persona.description;
          this.personaRevision = persona.revision;
        }
        this.personaReady = true;
      }).catch(failed);
      await Promise.all([roles, worldbooks, profile]);
      if (current() && failures.length) { throw failures[0]; }
    } finally { if (request === this.requestRevision) { this.loading = false; } }
  }

  private canEditSection(): boolean {
    if (this.loading) { return false; }
    if (this.section === 2) { return this.personaReady; }
    return this.cardsReady && (this.section === 0 || this.booksReady);
  }

  private canSelectCard(): boolean {
    return this.mounted && !this.disabled && !this.working && !this.panel && this.section === 0 &&
      this.characters.length > 0 && !!this.scopeToken && this.scopeToken === this.api.token &&
      this.scopeAddress === this.api.baseUrl;
  }

  private selectCard(id: string): void {
    if (this.canSelectCard() && this.characters.some((card: CharacterInfo) => card.id === id)) {
      this.onSelect(id);
    }
  }

  private async run(action: () => Promise<void>): Promise<void> {
    if (this.disabled || this.working || this.loading || !this.api.token) { return; }
    const token: string = this.api.token;
    this.working = true;
    this.onWorking(true);
    try { await action(); }
    catch (error) { if (this.mounted && token === this.api.token) { this.onError(error as Error); } }
    finally {
      this.working = false;
      // Leaving this tab must not leave the connected page permanently busy.
      if (token === this.api.token) { this.onWorking(false); }
    }
  }

  private newCharacter(): void {
    this.editId = '';
    this.editRevision = 0;
    this.editName = '';
    this.editDescription = '';
    this.editPersonality = '';
    this.editScenario = '';
    this.editGreeting = '';
    this.editExamples = '';
    this.editRoleplay = true;
    this.editDefault = false;
    this.defaultLocked = false;
    this.editArchived = false;
    this.boundBookIds = [];
  }

  private async saveCharacter(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.editName.trim()) { throw new Error('请填写角色名字'); }
      const fields: CharacterWrite = { name: this.editName.trim(), description: this.editDescription,
        personality: this.editPersonality, scenario: this.editScenario, first_mes: this.editGreeting,
        mes_example: this.editExamples, mode: this.editRoleplay ? 'roleplay' : 'companion',
        is_default: this.editDefault };
      if (this.editId) { fields.revision = this.editRevision; }
      const body: string = JSON.stringify(fields);
      const result = await this.api.request<CharacterInfo>(this.editId ? '/v1/characters/' + this.editId : '/v1/characters',
        this.editId ? http.RequestMethod.PATCH : http.RequestMethod.POST, body);
      this.fillCharacter(result);
      await this.reload(true);
      await this.onChanged();
      this.panel = '';
      this.onNotice('角色已保存，切换模式将在新会话生效');
    });
  }

  private async restoreCharacter(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.editId || !this.editArchived) { return; }
      await this.api.request<CharacterInfo>('/v1/characters/' + this.editId, http.RequestMethod.PATCH,
        JSON.stringify({ revision: this.editRevision, archived: false }));
      await this.reload(true);
      await this.onChanged();
      this.panel = '';
      this.onNotice('已恢复角色，可以继续聊天');
    });
  }

  private async archiveCharacter(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.editId || this.defaultLocked || this.editDefault) { throw new Error('请先将另一个角色设为默认，再归档此角色'); }
      const answer = await this.getUIContext().getPromptAction().showDialog({ title: '归档或删除这个角色？',
        message: '有关联会话或记忆时会归档，历史仍可查看；无引用的角色将删除。聊天和记忆有独立清理入口。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '继续', color: '#AE534D' }] });
      if (answer.index !== 1) { return; }
      await this.api.request<CharacterInfo>('/v1/characters/' + this.editId + '?revision=' + this.editRevision,
        http.RequestMethod.DELETE);
      this.editId = '';
      await this.reload(true);
      await this.onChanged();
      this.panel = '';
      this.onNotice('已处理角色，已有聊天和记忆保留');
    });
  }

  private async exchangeCard(importing: boolean): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (importing) {
        if (!this.cardJson.trim()) { return; }
        const token: string = this.api.token;
        let card: CharacterCardV2;
        try { card = JSON.parse(this.cardJson) as CharacterCardV2; }
        catch (_) { throw new Error('无法读取 JSON，请检查括号、引号和逗号'); }
        if (!card || card.spec !== 'chara_card_v2' || !card.data) { throw new Error('请选择 V2 格式的角色卡'); }
        const result = await this.api.request<CharacterImportResult>('/v1/characters/import', http.RequestMethod.POST,
          JSON.stringify({ card: card }));
        if (!this.mounted || token !== this.api.token) { return; }
        // The server already created the card and any embedded book. Finish the
        // import now, so a failed follow-up GET can only be retried as a read.
        this.cardJson = '';
        this.panel = '';
        this.fillCharacter(result.character);
        this.characters = [result.character, ...this.characters.filter((row: CharacterInfo) => row.id !== result.character.id)];
        try {
          await this.reload(true);
          if (!this.mounted || token !== this.api.token) { return; }
          await this.onChanged();
        } catch (_) {
          if (this.mounted && token === this.api.token) {
            this.onNotice('角色卡已导入。列表刷新失败，请点击刷新，无需再次导入。');
          }
          return;
        }
        if (!this.mounted || token !== this.api.token) { return; }
        if (result.warnings.length) {
          this.onNotice('已导入，' + result.warnings.length + ' 项提示：' + result.warnings[0]);
        } else { this.onNotice('角色卡已导入，可选择开始聊天'); }
      } else {
        if (!this.editId) { throw new Error('请先保存或选择一个角色'); }
        const card = await this.api.request<CharacterCardV2>('/v1/characters/' + this.editId + '/export');
        this.cardJson = JSON.stringify(card, null, 2);
        this.panel = 'export';
      }
    });
  }

  private async selectBook(id: string): Promise<void> {
    const result = await this.api.request<WorldbookInfo>('/v1/worldbooks/' + id);
    this.bookId = result.id;
    this.bookRevision = result.revision;
    this.bookName = result.name;
    this.scanDepth = result.scan_depth.toString();
    this.tokenBudget = result.token_budget.toString();
    this.bookEnabled = result.enabled;
    this.entries = result.entries || [];
    this.clearEntry();
  }

  private newBook(): void {
    this.bookId = '';
    this.bookRevision = 0;
    this.bookName = '';
    this.scanDepth = '8';
    this.tokenBudget = '1200';
    this.bookEnabled = true;
    this.entries = [];
    this.clearEntry();
  }

  private async saveBook(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.bookName.trim()) { throw new Error('请填写世界书名称'); }
      const fields: WorldbookWrite = { name: this.bookName.trim(),
        scan_depth: this.validNumber(this.scanDepth, 1, 50, '扫描消息数'),
        token_budget: this.validNumber(this.tokenBudget, 1, 8000, '条目预算'), enabled: this.bookEnabled };
      if (this.bookId) { fields.revision = this.bookRevision; }
      const payload: string = JSON.stringify(fields);
      const result = await this.api.request<WorldbookInfo>(this.bookId ? '/v1/worldbooks/' + this.bookId : '/v1/worldbooks',
        this.bookId ? http.RequestMethod.PATCH : http.RequestMethod.POST, payload);
      await this.selectBook(result.id);
      await this.reload(true);
      await this.onChanged();
      this.panel = 'book';
      this.onNotice('世界书已保存');
    });
  }

  private async bindBook(id: string): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.editId || this.editArchived) { throw new Error('请先选择可用角色'); }
      const ids: string[] = this.boundBookIds.includes(id) ? this.boundBookIds.filter((item: string) => item !== id) : [...this.boundBookIds, id];
      const card = await this.api.request<CharacterInfo>('/v1/characters/' + this.editId + '/worldbooks',
        http.RequestMethod.PUT, JSON.stringify({ revision: this.editRevision, worldbook_ids: ids }));
      this.fillCharacter(card);
      this.characters = this.characters.map((item: CharacterInfo) => item.id === card.id ? card : item);
      await this.onChanged();
      this.onNotice('世界书绑定已更新');
    });
  }

  private async deleteBook(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.bookId) { return; }
      const answer = await this.getUIContext().getPromptAction().showDialog({ title: '删除这本世界书？',
        message: '书内条目及角色绑定将移除。已有聊天中的设定不会自动撤回，可使用聊天删除入口清理。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '删除', color: '#AE534D' }] });
      if (answer.index !== 1) { return; }
      await this.api.request<WorldbookInfo>('/v1/worldbooks/' + this.bookId + '?revision=' + this.bookRevision, http.RequestMethod.DELETE);
      this.newBook();
      await this.reload(true);
      await this.onChanged();
      this.panel = '';
      this.onNotice('世界书及绑定已删除');
    });
  }

  private clearEntry(): void {
    this.entryId = '';
    this.entryRevision = 0;
    this.entryTitle = '';
    this.entryKeywords = '';
    this.entryContent = '';
    this.entryEnabled = true;
    this.entryConstant = false;
    this.entryPriority = '100';
  }

  private fillEntry(entry: WorldbookEntry): void {
    this.entryId = entry.id;
    this.entryRevision = entry.revision;
    this.entryTitle = entry.title;
    this.entryKeywords = entry.keywords.join('，');
    this.entryContent = entry.content;
    this.entryEnabled = entry.enabled;
    this.entryConstant = entry.constant;
    this.entryPriority = entry.priority.toString();
  }

  private async saveEntry(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.bookId) { throw new Error('请先保存世界书'); }
      const keywords: string[] = this.entryKeywords.split(/[，,\n]/).map((item: string) => item.trim()).filter((item: string) => item.length > 0);
      if (!this.entryTitle.trim() || !this.entryContent.trim()) { throw new Error('请填写条目标题和背景设定'); }
      if (!this.entryConstant && !keywords.length) { throw new Error('普通条目至少需要一个关键词'); }
      if (keywords.length > 30 || keywords.some((key: string) => key.length > 120)) {
        throw new Error('最多填写 30 个关键词，每个不超过 120 个字');
      }
      const fields: WorldbookEntryWrite = { title: this.entryTitle.trim(), keywords: keywords, content: this.entryContent,
        enabled: this.entryEnabled, constant: this.entryConstant,
        priority: this.validNumber(this.entryPriority, -10000, 10000, '优先级'),
      };
      if (this.entryId) { fields.revision = this.entryRevision; }
      const body: string = JSON.stringify(fields);
      await this.api.request<WorldbookEntry>('/v1/worldbooks/' + this.bookId + '/entries' + (this.entryId ? '/' + this.entryId : ''),
        this.entryId ? http.RequestMethod.PATCH : http.RequestMethod.POST, body);
      await this.selectBook(this.bookId);
      await this.reload(true);
      await this.onChanged();
      this.panel = 'book';
      this.onNotice('条目已保存，新的回复将重新匹配');
    });
  }

  private async deleteEntry(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.entryId) { return; }
      const answer = await this.getUIContext().getPromptAction().showDialog({ title: '删除世界书条目？',
        message: '删除后不会再注入本条设定，已有聊天中的内容仍由聊天删除入口管理。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '删除', color: '#AE534D' }] });
      if (answer.index !== 1) { return; }
      await this.api.request<WorldbookEntry>('/v1/worldbooks/' + this.bookId + '/entries/' + this.entryId + '?revision=' + this.entryRevision,
        http.RequestMethod.DELETE);
      await this.selectBook(this.bookId);
      await this.reload(true);
      await this.onChanged();
      this.panel = 'book';
      this.onNotice('条目已删除');
    });
  }

  private editPersonaName(value: string): void {
    this.personaName = value;
    this.personaNameEdited = true;
  }

  private async savePersona(): Promise<void> {
    await this.run(async (): Promise<void> => {
      const fields: PersonaWrite = { description: this.personaDescription, revision: this.personaRevision };
      if (this.personaNameEdited) { fields.name = this.personaName.trim(); }
      const result = await this.api.request<PersonaInfo>('/v1/persona', http.RequestMethod.PATCH,
        JSON.stringify(fields));
      this.personaName = result.name;
      this.personaDescription = result.description;
      this.personaRevision = result.revision;
      this.personaNameEdited = false;
      this.personaDescriptionEdited = false;
      await this.onChanged();
      this.onNotice('聊天者资料已保存');
    });
  }

  @Builder
  private sectionButton(index: number, label: string) {
    Button(label, { type: ButtonType.Normal }).layoutWeight(1).height(40).fontSize(14).padding(3)
      .fontWeight(this.section === index ? FontWeight.Bold : FontWeight.Normal)
      .backgroundColor(this.section === index ? Colors.surface : Color.Transparent)
      .fontColor(this.section === index ? Colors.brand : Colors.secondary).borderRadius(12)
      .onClick(() => { this.showSection(index); })
  }

  @Builder
  private managerHeader() {
    Row({ space: 8 }) {
      if (this.panel) {
        IconButton({ icon: $r('app.media.ic_back'), label: '返回', action: (): void => { this.back(); } })
          .enabled(!this.working && !this.disabled)
        Text(this.panelTitle()).fontSize(21).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
        if (this.panel === 'book') {
          IconButton({ label: '新增条目', filled: true, action: (): void => {
            this.clearEntry();
            this.panel = 'entry';
          } }).id('newWorldbookEntry').enabled(!this.disabled && !this.working)
        }
      } else {
        Text('角色').fontSize(26).fontWeight(FontWeight.Bold).fontColor(Colors.ink).layoutWeight(1)
        IconButton({ icon: $r('app.media.ic_refresh'), label: '刷新角色和资料',
          action: (): void => { this.refreshFromHeader(); } }).id('refreshRoles').enabled(!this.disabled && !this.working && !this.loading)
        if (this.section === 0) {
          IconButton({ label: '新建角色', filled: true, action: (): void => {
            this.newCharacter();
            this.panel = 'character';
          } }).id('newCharacter').enabled(!this.disabled && !this.working && this.canEditSection())
        } else if (this.section === 1) {
          IconButton({ label: '新建世界书', filled: true, action: (): void => {
            this.newBook();
            this.panel = 'newBook';
          } }).id('newWorldbook').enabled(!this.disabled && !this.working && this.canEditSection())
        }
      }
    }.width('100%').padding({ top: 12, bottom: 12, left: 18, right: 16 })
    if (!this.panel) {
      Row({ space: 3 }) {
        this.sectionButton(0, '角色卡')
        this.sectionButton(1, '世界书')
        this.sectionButton(2, '我的资料')
      }.padding(4).backgroundColor(Colors.mint).borderRadius(16).margin({ left: 16, right: 16, bottom: 8 })
        .enabled(!this.disabled && !this.working)
    }
  }

  @Builder
  private characterList() {
    Column({ space: 12 }) {
      ForEach(this.characters, (card: CharacterInfo) => {
        Column({ space: 12 }) {
          Row({ space: 12 }) {
            PersonMark({ name: card.name, roleplay: card.mode === 'roleplay' })
            Column({ space: 5 }) {
              Text(card.name).fontSize(17).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text((card.mode === 'roleplay' ? '角色扮演' : '现实陪伴') +
                (card.is_default ? ' · 默认' : '') + (card.archived ? ' · 已归档' : ''))
                .fontSize(13).fontColor(Colors.secondary)
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
            IconButton({ icon: $r('app.media.ic_edit'), label: '编辑' + card.name, action: (): void => {
              this.fillCharacter(card);
              this.panel = 'character';
            } }).id('editCharacter-' + card.id).enabled(this.canEditSection())
          }.width('100%')
          if (card.description) {
            Text(card.description).fontSize(14).lineHeight(22).fontColor(Colors.secondary)
              .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          }
          Button(card.archived ? '查看历史' : card.id === this.characterId ? '继续聊天' : '开始聊天')
            .id('selectCharacter-' + card.id).height(43).width('100%').fontSize(15).borderRadius(14)
            .backgroundColor(card.id === this.characterId ? Colors.brand : Colors.soft)
            .fontColor(card.id === this.characterId ? Colors.surface : Colors.brand)
            .onClick(() => { this.selectCard(card.id); })
        }.width('100%').padding(16).alignItems(HorizontalAlign.Start).borderRadius(20)
          .backgroundColor(Colors.surface)
          .border({ width: 1, color: card.id === this.characterId ? '#96CEBD' : Colors.surface })
      }, (card: CharacterInfo) => card.id + ':' + card.revision + ':' + card.is_default + ':' + card.archived)
      Button('导入 V2 角色卡').attributeModifier(secondaryAction).id('importCharacter')
        .enabled(this.canEditSection())
        .onClick(() => { this.cardJson = ''; this.panel = 'import'; })
      Column({ space: 12 }) {
        Row({ space: 8 }) {
          Image($r('app.media.ic_state')).width(22).height(22).accessibilityLevel('no')
          SectionTitle('当前角色的语气')
        }
        Text(this.characterName + (this.stateLabel ? ' · ' + this.stateLabel : ''))
          .fontSize(15).fontColor(Colors.secondary).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
        Row({ space: 8 }) {
          Button('查看状态').layoutWeight(1).height(42).fontSize(14).fontColor(Colors.brand)
            .backgroundColor(Colors.soft).onClick(() => { this.onState(false); })
          Button('重置状态').layoutWeight(1).height(42).fontSize(14).fontColor(Colors.brand)
            .backgroundColor(Colors.soft).enabled(!this.archived).onClick(() => { this.onState(true); })
        }.width('100%').enabled(this.canEditSection())
      }.padding(16).width('100%').alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(20)
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  private characterEditor() {
    Column({ space: 14 }) {
      if (this.editArchived) {
        Text('角色已归档，可以查看设定或恢复聊天。').fontSize(14).fontColor(Colors.secondary)
        Button('恢复角色').attributeModifier(primaryAction).onClick(() => { this.restoreCharacter(); })
      }
      Column({ space: 9 }) {
        FieldLabel('角色名字')
        TextInput({ placeholder: '输入名字', text: this.editName }).id('characterName').attributeModifier(inputStyle)
          .maxLength(100).onChange((value: string) => { this.editName = value; })
        FieldLabel('角色描述')
        TextArea({ placeholder: '身份、经历和背景', text: this.editDescription }).id('characterDescription')
          .attributeModifier(areaStyle).height(116).maxLength(6000).onChange((value: string) => { this.editDescription = value; })
        FieldLabel('性格与说话方式')
        TextArea({ placeholder: '例如，语气轻快，习惯先倾听', text: this.editPersonality }).id('characterPersonality')
          .attributeModifier(areaStyle).height(112).maxLength(4000).onChange((value: string) => { this.editPersonality = value; })
      }.width('100%').padding(16).backgroundColor(Colors.surface).borderRadius(20)
        .alignItems(HorizontalAlign.Start).enabled(!this.editArchived)
      Column({ space: 9 }) {
        FieldLabel('默认场景')
        TextArea({ placeholder: '故事发生的时间和地点', text: this.editScenario }).id('characterScenario')
          .attributeModifier(areaStyle).height(96).maxLength(4000).onChange((value: string) => { this.editScenario = value; })
        FieldLabel('新会话开场白')
        TextArea({ placeholder: '角色主动说的第一句话', text: this.editGreeting }).id('characterGreeting')
          .attributeModifier(areaStyle).height(105).maxLength(4000).onChange((value: string) => { this.editGreeting = value; })
        FieldLabel('示例对话')
        TextArea({ placeholder: '用于语气示范', text: this.editExamples }).id('characterExamples')
          .attributeModifier(areaStyle).height(144).maxLength(6000).onChange((value: string) => { this.editExamples = value; })
      }.width('100%').padding(16).backgroundColor(Colors.surface).borderRadius(20)
        .alignItems(HorizontalAlign.Start).enabled(!this.editArchived)
      if (!this.editArchived) {
        Column({ space: 14 }) {
          Row({ space: 10 }) {
            Column({ space: 4 }) {
              Text('角色扮演模式').fontSize(16).fontColor(Colors.ink)
              Text('开启后不读写现实长期记忆。模式变更仅对新会话生效。')
                .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
            }.layoutWeight(1).alignItems(HorizontalAlign.Start)
            Toggle({ type: ToggleType.Switch, isOn: this.editRoleplay }).selectedColor(Colors.brand)
              .accessibilityText('角色扮演模式').onChange((value: boolean) => { this.editRoleplay = value; })
          }.width('100%')
          Divider().color(Colors.line)
          Row({ space: 10 }) {
            Column({ space: 4 }) {
              Text('默认角色').fontSize(16).fontColor(Colors.ink)
              Text(this.defaultLocked ? '如需更换，请把另一位设为默认。' : '下次连接时优先打开此角色。')
                .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
            }.layoutWeight(1).alignItems(HorizontalAlign.Start)
            Toggle({ type: ToggleType.Switch, isOn: this.editDefault }).selectedColor(Colors.brand)
              .accessibilityText('默认角色').enabled(!this.defaultLocked)
              .onChange((value: boolean) => { this.editDefault = value; })
          }.width('100%')
        }.padding(16).width('100%').backgroundColor(Colors.surface).borderRadius(20)
        Button('保存角色卡').id('saveCharacter').attributeModifier(primaryAction)
          .enabled(this.editName.trim().length > 0).onClick(() => { this.saveCharacter(); })
      }
      if (this.editId) {
        Button('导出已保存的角色卡').attributeModifier(secondaryAction)
          .onClick(() => { this.exchangeCard(false); })
        if (!this.editDefault && !this.defaultLocked && !this.editArchived) {
          Button('归档或删除角色').attributeModifier(dangerAction).onClick(() => { this.archiveCharacter(); })
        }
      }
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  private exchangePage() {
    Column({ space: 12 }) {
      SectionTitle('Character Card V2')
      Text(this.panel === 'import' ? '粘贴完整的 JSON。支持角色核心字段和内嵌世界书，导入后会新增一张角色卡。' :
        '长按下方内容，全选并复制完整的 JSON。')
        .fontSize(14).lineHeight(22).fontColor(Colors.secondary)
      if (this.panel === 'import') {
        TextArea({ placeholder: '粘贴角色卡 JSON', text: this.cardJson }).id('characterJson')
          .attributeModifier(areaStyle).height(260).maxLength(262144).onChange((value: string) => { this.cardJson = value; })
        Button('导入角色卡').attributeModifier(primaryAction).enabled(this.cardJson.trim().length > 0)
          .onClick(() => { this.exchangeCard(true); })
      } else {
        Text(this.cardJson).id('exportedJson').fontFamily('monospace').fontSize(13).fontColor(Colors.ink)
          .wordBreak(WordBreak.BREAK_ALL).textSelectable(TextSelectableMode.SELECTABLE_UNFOCUSABLE)
          .width('100%').padding(12).backgroundColor(Colors.soft).borderRadius(12)
      }
    }.width('100%').padding(16).alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(20)
  }

  @Builder
  private bindingTargets() {
    Column({ space: 10 }) {
      Text('选择要管理世界书的角色，不会切换当前聊天。').fontSize(14).lineHeight(21).fontColor(Colors.secondary)
      ForEach(this.characters, (card: CharacterInfo) => {
        if (!card.archived) {
          Row({ space: 12 }) {
            PersonMark({ name: card.name, roleplay: card.mode === 'roleplay' })
            Text(card.name).fontSize(16).fontColor(Colors.ink).layoutWeight(1)
            if (card.id === this.editId) { Image($r('app.media.ic_check')).width(22).height(22) }
          }.padding(14).width('100%').backgroundColor(Colors.surface).borderRadius(16)
            .onClick(() => { this.fillCharacter(card); this.panel = ''; })
        }
      }, (card: CharacterInfo) => card.id + ':' + card.revision)
    }.alignItems(HorizontalAlign.Start).width('100%')
  }

  @Builder
  private bookList() {
    Column({ space: 12 }) {
      Row({ space: 12 }) {
        Column({ space: 5 }) {
          Text('绑定给').fontSize(13).fontColor(Colors.secondary)
          Text(this.editArchived || !this.editId ? '请选择可用角色' : this.editName).fontSize(17)
            .fontColor(Colors.ink).fontWeight(FontWeight.Bold).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Button('切换角色').fontSize(14).height(42).fontColor(Colors.brand).backgroundColor(Colors.surface)
          .onClick(() => { this.panel = 'target'; })
      }.padding(16).width('100%').borderRadius(18).backgroundColor(Colors.mint)
      Text('绑定后，角色会根据聊天中的关键词使用相应设定。')
        .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
      if (!this.books.length) {
        Text('还没有世界书，点右上角的加号新建。').fontSize(14).fontColor(Colors.secondary).padding(12)
      }
      ForEach(this.books, (book: WorldbookInfo) => {
        Row({ space: 8 }) {
          Row({ space: 10 }) {
            Image($r('app.media.ic_book')).width(24).height(24)
            Column({ space: 6 }) {
              Text(book.name).fontSize(16).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text((book.enabled ? '已启用' : '已停用') + ' · 管理条目').fontSize(13).fontColor(Colors.secondary)
            }.layoutWeight(1).alignItems(HorizontalAlign.Start)
            Image($r('app.media.ic_next')).width(16).height(16)
          }.layoutWeight(1).id('editWorldbook-' + book.id).onClick(() => { this.openBook(book.id); })
          Button(this.boundBookIds.includes(book.id) ? '解绑' : '绑定').height(42).fontSize(14).width(68)
            .backgroundColor(this.boundBookIds.includes(book.id) ? Colors.soft : Colors.brand)
            .fontColor(this.boundBookIds.includes(book.id) ? Colors.brand : Colors.surface)
            .enabled(this.editId.length > 0 && !this.editArchived).onClick(() => { this.bindBook(book.id); })
        }.width('100%').padding(14).backgroundColor(Colors.surface).borderRadius(18)
      }, (book: WorldbookInfo) => book.id + ':' + book.revision)
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  private bookDetails() {
    Column({ space: 12 }) {
      Row({ space: 8 }) {
        Column({ space: 6 }) {
          Text(this.bookName).fontSize(17).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
          Text((this.bookEnabled ? '已启用' : '已停用') + ' · 扫描 ' + this.scanDepth + ' 条 · 预算 ' + this.tokenBudget)
            .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
        }.alignItems(HorizontalAlign.Start).layoutWeight(1)
        IconButton({ icon: $r('app.media.ic_edit'), label: '编辑世界书', action: (): void => {
          this.panel = 'bookOptions';
        } }).id('worldbookOptions')
      }.width('100%').padding(16).backgroundColor(Colors.mint).borderRadius(18)
      Text('条目 · ' + this.entries.length).fontSize(16).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
      if (!this.entries.length) {
        Text('点击右上角的加号，添加第一条背景设定。').fontSize(14).fontColor(Colors.secondary)
      }
      ForEach(this.entries, (entry: WorldbookEntry) => {
        Row({ space: 10 }) {
          Column({ space: 6 }) {
            Text(entry.title).fontSize(16).fontWeight(FontWeight.Medium).fontColor(Colors.ink)
              .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
            Text((entry.enabled ? '' : '已停用 · ') + (entry.constant ? '常驻' : entry.keywords.join('、')))
              .fontSize(13).fontColor(Colors.secondary).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          }.layoutWeight(1).alignItems(HorizontalAlign.Start)
          Image($r('app.media.ic_next')).width(18).height(18)
        }.width('100%').padding(16).backgroundColor(Colors.surface).borderRadius(16)
          .id('entry-' + entry.id).onClick(() => { this.fillEntry(entry); this.panel = 'entry'; })
      }, (entry: WorldbookEntry) => entry.id + ':' + entry.revision)
    }.alignItems(HorizontalAlign.Start).width('100%')
  }

  @Builder
  private bookEditor() {
    Column({ space: 10 }) {
      FieldLabel('世界书名称')
      TextInput({ placeholder: '输入名称', text: this.bookName }).id('worldbookName').attributeModifier(inputStyle)
        .maxLength(100).onChange((value: string) => { this.bookName = value; })
      FieldLabel('扫描最近的消息数（1 到 50 条）')
      TextInput({ text: this.scanDepth }).type(InputType.Number).attributeModifier(inputStyle)
        .maxLength(2).onChange((value: string) => { this.scanDepth = value; })
      FieldLabel('条目预算（1 到 8000 tokens）')
      TextInput({ text: this.tokenBudget }).type(InputType.Number).attributeModifier(inputStyle)
        .maxLength(4).onChange((value: string) => { this.tokenBudget = value; })
      Row() {
        Text('启用世界书').fontSize(16).fontColor(Colors.ink).layoutWeight(1)
        Toggle({ type: ToggleType.Switch, isOn: this.bookEnabled }).selectedColor(Colors.brand)
          .accessibilityText('启用世界书').onChange((value: boolean) => { this.bookEnabled = value; })
      }.width('100%').padding({ top: 8, bottom: 8 })
      Button('保存世界书').id('saveWorldbook').attributeModifier(primaryAction)
        .enabled(this.bookName.trim().length > 0).onClick(() => { this.saveBook(); })
      if (this.bookId) {
        Button('删除世界书').attributeModifier(dangerAction).onClick(() => { this.deleteBook(); })
      }
    }.width('100%').padding(16).alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(20)
  }

  @Builder
  private entryEditor() {
    Column({ space: 10 }) {
      FieldLabel('条目标题')
      TextInput({ placeholder: '给这条设定起个名字', text: this.entryTitle }).id('entryTitle')
        .attributeModifier(inputStyle).maxLength(120).onChange((value: string) => { this.entryTitle = value; })
      FieldLabel('关键词或别名')
      TextInput({ placeholder: '多个词用逗号分隔', text: this.entryKeywords }).id('entryKeywords')
        .attributeModifier(inputStyle).maxLength(3630).onChange((value: string) => { this.entryKeywords = value; })
      FieldLabel('背景设定')
      TextArea({ placeholder: '写下与关键词相关的人物、地点或事件…', text: this.entryContent })
        .id('entryContent').attributeModifier(areaStyle).height(155).maxLength(6000)
        .onChange((value: string) => { this.entryContent = value; })
      FieldLabel('优先级（-10000 到 10000）')
      TextInput({ placeholder: '数值越大越优先', text: this.entryPriority }).attributeModifier(inputStyle)
        .maxLength(6).onChange((value: string) => { this.entryPriority = value; })
      Row() {
        Text('启用条目').layoutWeight(1).fontSize(16).fontColor(Colors.ink)
        Toggle({ type: ToggleType.Switch, isOn: this.entryEnabled }).selectedColor(Colors.brand)
          .accessibilityText('启用条目').onChange((value: boolean) => { this.entryEnabled = value; })
      }.width('100%')
      Row({ space: 8 }) {
        Column({ space: 4 }) {
          Text('常驻').fontSize(16).fontColor(Colors.ink)
          Text('无需匹配关键词，仍受预算限制。').fontSize(13).lineHeight(19).fontColor(Colors.secondary)
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Toggle({ type: ToggleType.Switch, isOn: this.entryConstant }).selectedColor(Colors.brand)
          .accessibilityText('常驻').onChange((value: boolean) => { this.entryConstant = value; })
      }.width('100%')
      Button('保存条目').id('saveWorldbookEntry').attributeModifier(primaryAction)
        .enabled(this.entryTitle.trim().length > 0 && this.entryContent.trim().length > 0)
        .onClick(() => { this.saveEntry(); })
      if (this.entryId) {
        Button('删除条目').attributeModifier(dangerAction).onClick(() => { this.deleteEntry(); })
      }
    }.width('100%').padding(16).alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(20)
  }

  @Builder
  private personaEditor() {
    Column({ space: 10 }) {
      SectionTitle('我的聊天资料')
      Text('这些资料会提供给你的角色。清空聊天时，称呼和互动偏好会保留。')
        .fontSize(14).lineHeight(22).fontColor(Colors.secondary)
      FieldLabel('希望对方怎么称呼你')
      TextInput({ placeholder: '输入称呼', text: this.personaName }).id('personaName').attributeModifier(inputStyle)
        .maxLength(100).onChange((value: string) => { this.editPersonaName(value); })
      FieldLabel('互动偏好或扮演身份')
      TextArea({ placeholder: '例如，遇到烦恼时先听我说完…', text: this.personaDescription })
        .id('personaDescription').attributeModifier(areaStyle).height(168).maxLength(4000)
        .onChange((value: string) => { this.personaDescription = value; this.personaDescriptionEdited = true; })
      Button('保存聊天资料').id('savePersona').attributeModifier(primaryAction)
        .margin({ top: 6 }).onClick(() => { this.savePersona(); })
    }.width('100%').padding(16).alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(20)
  }

  build() {
    Column() {
      this.managerHeader()
      if (this.loading && !this.panel && (this.section !== 0 || !this.characters.length)) {
        LoadingProgress().width(36).height(36).color(Colors.brand).margin({ top: 32 })
      } else if (!this.loading && !this.panel && !this.canEditSection() &&
        (this.section !== 0 || !this.characters.length)) {
        Text('加载失败，请点右上角刷新').fontSize(14).fontColor(Colors.secondary).margin({ top: 32 })
      } else {
        Scroll(this.editorScroller) {
          Column() {
            if (this.panel === 'character') {
              this.characterEditor()
            } else if (this.panel === 'import' || this.panel === 'export') {
              this.exchangePage()
            } else if (this.panel === 'target') {
              this.bindingTargets()
            } else if (this.panel === 'book') {
              this.bookDetails()
            } else if (this.panel === 'newBook' || this.panel === 'bookOptions') {
              this.bookEditor()
            } else if (this.panel === 'entry') {
              this.entryEditor()
            } else if (this.section === 0) {
              this.characterList()
            } else if (this.section === 1) {
              this.bookList()
            } else {
              this.personaEditor()
            }
          }.width('100%').padding({ left: 16, right: 16, top: 8, bottom: 20 })
            .enabled(!this.disabled && !this.working && (this.canEditSection() || this.canSelectCard()))
        }.width('100%').layoutWeight(1).align(Alignment.Top)
      }
    }.width('100%').height('100%')
  }
}
