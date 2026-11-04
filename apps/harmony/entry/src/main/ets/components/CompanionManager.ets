import { http } from '@kit.NetworkKit';
import { ApiClient } from '../services/ApiClient';
import { CharacterInfo, CharacterCardV2, CharacterImportResult, CharacterWrite, PersonaInfo, PersonaWrite,
  WorldbookEntry, WorldbookEntryWrite, WorldbookInfo, WorldbookWrite } from '../models/Types';

@Component
export struct CompanionManager {
  api: ApiClient = new ApiClient();
  @Prop @Watch('reloadForScope') characterId: string = '';
  @Prop disabled: boolean = false;
  onSelect: (id: string) => void = (_id: string): void => {};
  onChanged: () => Promise<void> = async (): Promise<void> => {};
  onNotice: (text: string) => void = (_text: string): void => {};
  onWorking: (value: boolean) => void = (_value: boolean): void => {};
  @State private characters: CharacterInfo[] = [];
  @State private books: WorldbookInfo[] = [];
  @State private working: boolean = false;
  @State private loading: boolean = false;
  @State private section: number = 0;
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
  private requestRevision: number = 0;
  private mounted: boolean = false;

  aboutToAppear(): void { this.mounted = true; this.reloadForScope(); }
  aboutToDisappear(): void { this.mounted = false; this.requestRevision++; }

  private reloadForScope(): void {
    this.reload().catch((error: Error) => { if (this.mounted) { this.onNotice(error.message); } });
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
    this.boundBookIds = card.worldbook_ids;
  }

  private async reload(): Promise<void> {
    const request: number = ++this.requestRevision;
    const token: string = this.api.token;
    this.loading = true;
    try {
      const cards = await this.api.request<CharacterInfo[]>('/v1/characters');
      const books = await this.api.request<WorldbookInfo[]>('/v1/worldbooks');
      const persona = await this.api.request<PersonaInfo>('/v1/persona');
      if (!this.mounted || request !== this.requestRevision || token !== this.api.token) { return; }
      this.characters = cards;
      this.books = books;
      this.personaName = persona.name;
      this.personaDescription = persona.description;
      this.personaRevision = persona.revision;
      this.personaNameEdited = false;
      const card = cards.find((item: CharacterInfo) => item.id === (this.editId || this.characterId));
      if (card) { this.fillCharacter(card); }
    } finally { if (request === this.requestRevision) { this.loading = false; } }
  }

  private async run(action: () => Promise<void>): Promise<void> {
    if (this.disabled || this.working || !this.api.token) { return; }
    const token: string = this.api.token;
    this.working = true;
    this.onWorking(true);
    try { await action(); }
    catch (error) { if (this.mounted && token === this.api.token) { this.onNotice((error as Error).message || '操作失败'); } }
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
      await this.reload();
      await this.onChanged();
      this.onNotice('角色卡已保存；新回复将使用最新设定');
    });
  }

  private async archiveCharacter(): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.editId || this.editDefault) { throw new Error('请先将另一个角色设为默认，再归档此角色'); }
      const answer = await this.getUIContext().getPromptAction().showDialog({ title: '归档或删除这个角色？',
        message: '有关联会话或记忆时会归档，历史仍可查看；无引用的角色将删除。聊天和记忆有独立清理入口。',
        buttons: [{ text: '取消', color: '#50685E' }, { text: '继续', color: '#AE534D' }] });
      if (answer.index !== 1) { return; }
      await this.api.request<CharacterInfo>('/v1/characters/' + this.editId + '?revision=' + this.editRevision,
        http.RequestMethod.DELETE);
      this.editId = '';
      await this.reload();
      await this.onChanged();
      this.onNotice('角色已归档或删除，已有独立资料仍按原范围保留');
    });
  }

  private async exchangeCard(importing: boolean): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (importing) {
        const card = JSON.parse(this.cardJson) as CharacterCardV2;
        const result = await this.api.request<CharacterImportResult>('/v1/characters/import', http.RequestMethod.POST,
          JSON.stringify({ card: card }));
        this.fillCharacter(result.character);
        await this.reload();
        await this.onChanged();
        this.onNotice(result.warnings.length ? '已导入。未生效字段：' + result.warnings.join('、') : '角色卡已导入，可选择开始聊天');
      } else {
        if (!this.editId) { throw new Error('请先保存或选择一个角色'); }
        const card = await this.api.request<CharacterCardV2>('/v1/characters/' + this.editId + '/export');
        this.cardJson = JSON.stringify(card, null, 2);
        this.onNotice('已导出到下方文本，可长按选择复制');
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
      const fields: WorldbookWrite = { name: this.bookName.trim(), scan_depth: Number(this.scanDepth),
        token_budget: Number(this.tokenBudget), enabled: this.bookEnabled };
      if (this.bookId) { fields.revision = this.bookRevision; }
      const payload: string = JSON.stringify(fields);
      const result = await this.api.request<WorldbookInfo>(this.bookId ? '/v1/worldbooks/' + this.bookId : '/v1/worldbooks',
        this.bookId ? http.RequestMethod.PATCH : http.RequestMethod.POST, payload);
      await this.selectBook(result.id);
      await this.reload();
      await this.onChanged();
      this.onNotice('世界书已保存，可将它绑定到角色');
    });
  }

  private async bindBook(id: string): Promise<void> {
    await this.run(async (): Promise<void> => {
      if (!this.editId) { throw new Error('请先选择或保存角色'); }
      const ids: string[] = this.boundBookIds.includes(id) ? this.boundBookIds.filter((item: string) => item !== id) : [...this.boundBookIds, id];
      const card = await this.api.request<CharacterInfo>('/v1/characters/' + this.editId + '/worldbooks',
        http.RequestMethod.PUT, JSON.stringify({ revision: this.editRevision, worldbook_ids: ids }));
      this.fillCharacter(card);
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
      await this.reload();
      await this.onChanged();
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
      const fields: WorldbookEntryWrite = { title: this.entryTitle.trim(), keywords: keywords, content: this.entryContent,
        enabled: this.entryEnabled, constant: this.entryConstant, priority: Number(this.entryPriority),
      };
      if (this.entryId) { fields.revision = this.entryRevision; }
      const body: string = JSON.stringify(fields);
      await this.api.request<WorldbookEntry>('/v1/worldbooks/' + this.bookId + '/entries' + (this.entryId ? '/' + this.entryId : ''),
        this.entryId ? http.RequestMethod.PATCH : http.RequestMethod.POST, body);
      await this.selectBook(this.bookId);
      await this.reload();
      await this.onChanged();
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
      await this.reload();
      await this.onChanged();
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
      await this.onChanged();
      this.onNotice('聊天者资料已保存');
    });
  }

  @Builder
  private characterEditor() {
    Column({ space: 10 }) {
      Text('角色卡').fontSize(22).fontWeight(FontWeight.Medium)
      Text('角色扮演与现实陪伴分别管理记忆；切换模式会用于新会话。').fontSize(13).fontColor('#768078')
      ForEach(this.characters, (card: CharacterInfo) => {
        Row({ space: 8 }) {
          Column() {
            Text(card.name + (card.is_default ? ' · 默认' : '') + (card.archived ? ' · 已归档' : '')).fontSize(17)
            Text(card.mode === 'roleplay' ? '角色扮演' : '现实陪伴').fontSize(12).fontColor('#768078')
          }.alignItems(HorizontalAlign.Start).layoutWeight(1)
          Button('编辑').onClick(() => { this.fillCharacter(card); }).enabled(!this.disabled && !this.working)
          Button('聊天').id('selectCharacter-' + card.id).onClick(() => { this.onSelect(card.id); })
            .enabled(!this.disabled && !this.working)
        }.padding(12).backgroundColor('#FFFFFF').borderRadius(12)
      }, (card: CharacterInfo) => card.id)
      Button('新建角色').id('newCharacter').onClick(() => { this.newCharacter(); }).enabled(!this.disabled && !this.working)
      TextInput({ placeholder: '名字', text: this.editName }).id('characterName').maxLength(80)
        .onChange((value: string) => { this.editName = value; })
      TextArea({ placeholder: '角色描述', text: this.editDescription }).id('characterDescription').height(110).maxLength(6000)
        .onChange((value: string) => { this.editDescription = value; })
      TextArea({ placeholder: '性格与说话方式', text: this.editPersonality }).id('characterPersonality').height(110).maxLength(4000)
        .onChange((value: string) => { this.editPersonality = value; })
      TextArea({ placeholder: '默认场景', text: this.editScenario }).id('characterScenario').height(90).maxLength(4000)
        .onChange((value: string) => { this.editScenario = value; })
      TextArea({ placeholder: '新会话开场白，删除后不会自动补回', text: this.editGreeting }).id('characterGreeting').height(110).maxLength(4000)
        .onChange((value: string) => { this.editGreeting = value; })
      TextArea({ placeholder: '示例对话，仅用于语气示范', text: this.editExamples }).id('characterExamples').height(140).maxLength(6000)
        .onChange((value: string) => { this.editExamples = value; })
      Row() {
        Text('角色扮演模式').layoutWeight(1)
        Toggle({ type: ToggleType.Switch, isOn: this.editRoleplay }).onChange((value: boolean) => { this.editRoleplay = value; })
      }
      Row() {
        Text('作为默认角色').layoutWeight(1)
        Toggle({ type: ToggleType.Switch, isOn: this.editDefault }).onChange((value: boolean) => { this.editDefault = value; })
      }
      Button('保存角色卡').id('saveCharacter').onClick(() => { this.saveCharacter(); }).enabled(!this.disabled && !this.working)
      if (this.editId && !this.editDefault) {
        Button('归档或删除角色').onClick(() => { this.archiveCharacter(); }).enabled(!this.disabled && !this.working)
      }
      Text('V2 JSON 核心子集导入与导出').fontSize(19)
      Row({ space: 8 }) {
        Button('导出角色卡').onClick(() => { this.exchangeCard(false); }).enabled(!this.disabled && !this.working && this.editId.length > 0)
        Button('导入下方 JSON').onClick(() => { this.exchangeCard(true); }).enabled(!this.disabled && !this.working && this.cardJson.trim().length > 0)
      }
      TextArea({ placeholder: '粘贴角色卡 JSON，或在导出后长按复制', text: this.cardJson }).id('characterJson').height(220).maxLength(262144)
        .onChange((value: string) => { this.cardJson = value; })
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  private worldbookEditor() {
    Column({ space: 10 }) {
      Text('世界书').fontSize(22).fontWeight(FontWeight.Medium)
      Text('绑定到正在编辑的角色：' + (this.editName || '请先在角色卡中选择')).fontSize(13).fontColor('#768078')
      ForEach(this.books, (book: WorldbookInfo) => {
        Row({ space: 8 }) {
          Text(book.name).layoutWeight(1)
          Button('编辑').onClick(() => { this.run(async (): Promise<void> => { await this.selectBook(book.id); }); }).enabled(!this.disabled && !this.working)
          Button(this.boundBookIds.includes(book.id) ? '解绑' : '绑定').onClick(() => { this.bindBook(book.id); })
            .enabled(!this.disabled && !this.working && this.editId.length > 0)
        }.padding(12).backgroundColor('#FFFFFF').borderRadius(12)
      }, (book: WorldbookInfo) => book.id)
      Button('新建世界书').onClick(() => { this.newBook(); }).enabled(!this.disabled && !this.working)
      TextInput({ placeholder: '世界书名称', text: this.bookName }).id('worldbookName').maxLength(100)
        .onChange((value: string) => { this.bookName = value; })
      TextInput({ placeholder: '扫描最近几条消息（1–50）', text: this.scanDepth }).type(InputType.Number).maxLength(2)
        .onChange((value: string) => { this.scanDepth = value; })
      TextInput({ placeholder: '条目预算', text: this.tokenBudget }).type(InputType.Number).maxLength(6)
        .onChange((value: string) => { this.tokenBudget = value; })
      Row() {
        Text('启用世界书').layoutWeight(1)
        Toggle({ type: ToggleType.Switch, isOn: this.bookEnabled }).onChange((value: boolean) => { this.bookEnabled = value; })
      }
      Button('保存世界书').id('saveWorldbook').onClick(() => { this.saveBook(); }).enabled(!this.disabled && !this.working)
      if (this.bookId) {
        Button('删除世界书').onClick(() => { this.deleteBook(); }).enabled(!this.disabled && !this.working)
        Text('条目').fontSize(20)
        ForEach(this.entries, (entry: WorldbookEntry) => {
          Button(entry.title + (entry.enabled ? '' : ' · 已停用')).onClick(() => { this.fillEntry(entry); }).enabled(!this.disabled && !this.working)
        }, (entry: WorldbookEntry) => entry.id)
        Button('新增条目').onClick(() => { this.clearEntry(); }).enabled(!this.disabled && !this.working)
        TextInput({ placeholder: '条目标题', text: this.entryTitle }).id('entryTitle').maxLength(100)
          .onChange((value: string) => { this.entryTitle = value; })
        TextInput({ placeholder: '关键词或别名，用逗号分开', text: this.entryKeywords }).id('entryKeywords').maxLength(1000)
          .onChange((value: string) => { this.entryKeywords = value; })
        TextArea({ placeholder: '背景设定内容', text: this.entryContent }).id('entryContent').height(160).maxLength(6000)
          .onChange((value: string) => { this.entryContent = value; })
        Row() { Text('启用').layoutWeight(1); Toggle({ type: ToggleType.Switch, isOn: this.entryEnabled }).onChange((value: boolean) => { this.entryEnabled = value; }) }
        Row() { Text('常驻（仍受预算限制）').layoutWeight(1); Toggle({ type: ToggleType.Switch, isOn: this.entryConstant }).onChange((value: boolean) => { this.entryConstant = value; }) }
        TextInput({ placeholder: '优先级，数值越大越优先', text: this.entryPriority }).type(InputType.Number).maxLength(6)
          .onChange((value: string) => { this.entryPriority = value; })
        Button('保存条目').id('saveWorldbookEntry').onClick(() => { this.saveEntry(); }).enabled(!this.disabled && !this.working)
        if (this.entryId) { Button('删除条目').onClick(() => { this.deleteEntry(); }).enabled(!this.disabled && !this.working) }
      }
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  private personaEditor() {
    Column({ space: 12 }) {
      Text('我的聊天资料').fontSize(22)
      Text('这是聊天者的称呼和互动说明，与机器人角色卡分别管理；清空聊天时会保留。').fontSize(13).fontColor('#768078')
      TextInput({ placeholder: '希望如何称呼你', text: this.personaName }).id('personaName').maxLength(80)
        .onChange((value: string) => { this.editPersonaName(value); })
      TextArea({ placeholder: '互动偏好或扮演身份说明', text: this.personaDescription }).id('personaDescription').height(180).maxLength(4000)
        .onChange((value: string) => { this.personaDescription = value; })
      Button('保存聊天资料').id('savePersona').onClick(() => { this.savePersona(); }).enabled(!this.disabled && !this.working)
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  build() {
    Scroll() {
      Column({ space: 18 }) {
        Row({ space: 8 }) {
          Button('角色卡').onClick(() => { this.section = 0; })
          Button('世界书').onClick(() => { this.section = 1; })
          Button('我的资料').onClick(() => { this.section = 2; })
          Button('刷新').onClick(() => { this.reloadForScope(); }).enabled(!this.disabled && !this.working)
        }
        if (this.section === 0) { this.characterEditor() }
        if (this.section === 1) { this.worldbookEditor() }
        if (this.section === 2) { this.personaEditor() }
      }.padding(18).width('100%').alignItems(HorizontalAlign.Start).enabled(!this.disabled && !this.working && !this.loading)
    }.height('100%')
  }
}
