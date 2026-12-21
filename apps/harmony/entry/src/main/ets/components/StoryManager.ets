import { http } from '@kit.NetworkKit';
import { ApiClient, ApiError } from '../services/ApiClient';
import { Colors, IconButton, PersonMark, SectionTitle, FieldLabel, primaryAction, secondaryAction, dangerAction,
  inputStyle, areaStyle } from './Appearance';

interface StorySource {
  id: string;
  content: string;
}

interface StoryNote {
  id: string;
  content: string;
  revision: number;
  source_message_id: string;
  conversation_id: string;
  expires_at: number | null;
  expired: boolean;
}

interface StorySnapshot {
  enabled: boolean;
  revision: number;
  turn_count: number;
  stage: string;
  notes: StoryNote[];
  sources: StorySource[];
}

interface StoryScope {
  token: string;
  baseUrl: string;
  character: string;
  conversation: string;
}

@Component
export struct StoryManager {
  api: ApiClient = new ApiClient();
  @Prop @Watch('reloadForScope') characterId: string = '';
  @Prop @Watch('reloadForScope') conversationId: string = '';
  @Prop characterName: string = '';
  @Prop archived: boolean = false;
  onBack: () => void = (): void => {};
  onWorking: (value: boolean) => void = (_value: boolean): void => {};
  onNotice: (text: string) => void = (_text: string): void => {};
  onError: (error: Error) => void = (_error: Error): void => {};
  onChanged: () => Promise<void> = async (): Promise<void> => {};

  @State private loading: boolean = false;
  @State private working: boolean = false;
  @State private failure: string = '';
  @State private revision: number = -1;
  @State private active: boolean = false;
  @State private activeAction: string = '';
  @State private stage: string = '';
  @State private turns: number = 0;
  @State private notes: StoryNote[] = [];
  @State private sources: StorySource[] = [];
  @State private panel: string = '';
  @State private editingId: string = '';
  @State private sourceId: string = '';
  @State private sourceLabel: string = '';
  @State private expanded: boolean = false;
  @State private draft: string = '';
  @State private days: string = '';
  private scroller: Scroller = new Scroller();
  private scope: StoryScope | undefined = undefined;
  private mounted: boolean = false;

  aboutToAppear(): void {
    this.mounted = true;
    this.reloadForScope();
  }

  aboutToDisappear(): void {
    this.mounted = false;
    this.releaseScope();
  }

  private releaseScope(): void {
    if (this.working && this.scope && this.scope.token === this.api.token) { this.onWorking(false); }
    this.scope = undefined;
    this.working = false;
    this.loading = false;
    this.failure = '';
    this.revision = -1;
    this.notes = [];
    this.sources = [];
    this.active = false;
    this.activeAction = '';
    this.stage = '';
    this.turns = 0;
    this.clearEditor();
  }

  private current(scope: StoryScope): boolean {
    return this.mounted && scope === this.scope && scope.token === this.api.token &&
      scope.baseUrl === this.api.baseUrl && scope.character === this.characterId &&
      scope.conversation === this.conversationId;
  }

  private path(scope: StoryScope, suffix: string = '', deleting: boolean = false): string {
    const query: string[] = [];
    if (deleting) { query.push('revision=' + this.revision); }
    if (scope.conversation) { query.push('conversation_id=' + encodeURIComponent(scope.conversation)); }
    return '/v1/characters/' + encodeURIComponent(scope.character) + '/story' + suffix +
      (query.length ? '?' + query.join('&') : '');
  }

  private clearEditor(): void {
    this.panel = '';
    this.editingId = '';
    this.sourceId = '';
    this.sourceLabel = '';
    this.expanded = false;
    this.draft = '';
    this.days = '';
  }

  private adopt(data: StorySnapshot): void {
    this.active = data.enabled;
    this.stage = data.stage;
    this.turns = data.turn_count;
    this.notes = data.notes;
    this.sources = data.sources.filter((item: StorySource) =>
      !data.notes.some((note: StoryNote) => note.source_message_id === item.id));
    this.revision = data.revision;
    this.failure = '';
    this.clearEditor();
  }

  private async reloadForScope(): Promise<void> {
    this.releaseScope();
    if (!this.mounted || !this.api.token || !this.characterId) { return; }
    const scope: StoryScope = { token: this.api.token, baseUrl: this.api.baseUrl,
      character: this.characterId, conversation: this.conversationId };
    this.scope = scope;
    this.loading = true;
    try {
      const data = await this.api.request<StorySnapshot>(this.path(scope));
      if (this.current(scope)) { this.adopt(data); }
    } catch (error) {
      if (!this.current(scope)) { return; }
      this.failure = error instanceof ApiError && error.statusCode === 404 ?
        '当前服务或角色暂不支持剧情管理，请检查后端版本。' : (error as Error).message;
    } finally {
      if (this.current(scope)) { this.loading = false; }
    }
  }

  private async change(method: http.RequestMethod, suffix: string, body: string, notice: string,
    confirmTitle: string = '', confirmMessage: string = '', activeAction: string = ''): Promise<void> {
    const scope = this.scope;
    if (!scope || !this.current(scope) || this.working || this.loading || this.revision < 0) { return; }
    this.working = true;
    this.onWorking(true);
    try {
      if (confirmTitle) {
        const answer = await this.getUIContext().getPromptAction().showDialog({
          title: confirmTitle, message: confirmMessage,
          buttons: [{ text: '取消', color: Colors.brand }, { text: '确认', color: Colors.danger }]
        });
        if (answer.index !== 1 || !this.current(scope)) { return; }
      }
      // Show the requested change after confirmation, keeping the last saved
      // state for permission checks and for rollback if the request fails.
      this.activeAction = activeAction;
      const data = await this.api.request<StorySnapshot>(
        this.path(scope, suffix, method === http.RequestMethod.DELETE), method, body);
      if (!this.current(scope)) { return; }
      // The write has already succeeded. Never retry a mutation to refresh the chat view.
      this.adopt(data);
      this.activeAction = '';
      this.scroller.scrollEdge(Edge.Top);
      this.onNotice(notice);
      try { await this.onChanged(); }
      catch (_) {
        if (this.current(scope)) { this.onError(new Error(notice + '，聊天记录稍后同步')); }
      }
    } catch (error) {
      if (!this.current(scope)) { return; }
      if (error instanceof ApiError && error.statusCode === 409) {
        this.failure = '剧情已变化，请刷新后核对。';
        this.onError(new Error(this.failure));
      } else { this.onError(error as Error); }
    } finally {
      if (this.current(scope)) {
        this.activeAction = '';
        this.working = false;
        this.onWorking(false);
      }
    }
  }

  private async setActive(): Promise<void> {
    if (this.failure || (this.archived && !this.active)) { return; }
    await this.change(http.RequestMethod.PATCH, '', JSON.stringify({ revision: this.revision, enabled: !this.active }),
      this.active ? '已暂停剧情延续，进度和约定仍保留' : '已开启剧情延续',
      this.active ? '暂停剧情延续？' : '',
      '暂停后不再跨会话使用约定，关系进度停止累积。此角色以往的扮演回复将退出上下文，仍可在聊天记录查看。',
      this.active ? '暂停中' : '开启中');
  }

  private async reset(all: boolean): Promise<void> {
    await this.change(http.RequestMethod.POST, '/reset',
      JSON.stringify({ revision: this.revision, target: all ? 'all' : 'relationship' }),
      all ? '已清空剧情和关系进度' : '已重置关系进度',
      all ? '清空当前角色的剧情和关系？' : '重置当前角色的关系进度？',
      all ? '将移除全部约定并重置互动次数。关联原文和此角色以往的扮演回复不再用于后续对话，聊天记录和开关设置保留。此操作无法撤销。' :
        '互动次数将归零，关系从初始阶段开始。保留剧情约定和聊天记录。');
  }

  private async removeNote(note: StoryNote): Promise<void> {
    await this.change(http.RequestMethod.DELETE, '/notes/' + encodeURIComponent(note.id), '', '已删除剧情约定',
      '删除这条剧情约定？', '关联原文和此角色以往的扮演回复不再用于后续对话，聊天记录保留。此操作无法撤销。');
  }

  private sourceText(note: StoryNote): string {
    return (note.conversation_id === this.conversationId ? '本次会话' : '其他会话') +
      ' · 消息 ' + note.source_message_id.slice(0, 8) + ' · 第 ' + note.revision + ' 版';
  }

  private expiry(note: StoryNote): string {
    if (note.expired) { return '已过期'; }
    if (!note.expires_at) { return '长期有效'; }
    const date: Date = new Date(note.expires_at * 1000);
    return date.getFullYear() + '/' + (date.getMonth() + 1) + '/' + date.getDate() + ' 到期';
  }

  private canCreate(): boolean {
    return this.active && !this.archived && this.notes.length < 30 && this.sources.length > 0;
  }

  private chooseSource(source: StorySource): void {
    if (!this.canCreate() || !this.sources.some((item: StorySource) => item.id === source.id)) { return; }
    this.clearEditor();
    this.sourceId = source.id;
    this.sourceLabel = source.content;
    // Preserve the user's qualifiers. Ask for a shorter description rather than cutting the original.
    this.draft = source.content.length <= 300 ? source.content : '';
    this.panel = 'edit';
    this.scroller.scrollEdge(Edge.Top);
  }

  private editNote(note: StoryNote): void {
    if (this.archived) { return; }
    this.clearEditor();
    this.editingId = note.id;
    this.sourceLabel = this.sourceText(note) + ' · ' + this.expiry(note);
    this.draft = note.content;
    this.panel = 'edit';
    this.scroller.scrollEdge(Edge.Top);
  }

  private async save(): Promise<void> {
    if (this.archived || this.panel !== 'edit' || this.failure) { return; }
    const text = this.draft.trim();
    if (!text || text.length > 300) { this.onError(new Error('请输入 1 到 300 字的剧情约定')); return; }
    const days = this.days.trim();
    if (days && (!/^[0-9]{1,3}$/.test(days) || Number(days) > 365)) {
      this.onError(new Error('有效期应为 0 到 365 之间的整数天数'));
      return;
    }
    if (this.editingId) {
      // An edit retires old replies from future context. Avoid doing this for a no-op save.
      const original = this.notes.find((note: StoryNote) => note.id === this.editingId);
      if (original && original.content === text &&
        (!days || (Number(days) === 0 && original.expires_at === null && !original.expired))) {
        this.onNotice('约定没有变化');
        this.back();
        return;
      }
      const body = days ? JSON.stringify({ revision: this.revision, content: text, ttl_days: Number(days) }) :
        JSON.stringify({ revision: this.revision, content: text });
      await this.change(http.RequestMethod.PATCH, '/notes/' + encodeURIComponent(this.editingId), body, '已更新剧情约定');
    } else if (this.canCreate() && this.sourceId) {
      await this.change(http.RequestMethod.POST, '/notes', JSON.stringify({ revision: this.revision,
        source_message_id: this.sourceId, content: text, ttl_days: Number(days || '0') }), '已保存剧情约定');
    }
  }

  private back(): void {
    if (this.working) { return; }
    if (!this.panel) { this.onBack(); return; }
    this.clearEditor();
    this.scroller.scrollEdge(Edge.Top);
  }

  @Builder
  private header() {
    Row({ space: 12 }) {
      IconButton({ icon: $r('app.media.ic_back'), label: '返回', action: (): void => { this.back(); } })
        .enabled(!this.working)
      Text(this.panel === 'edit' ? (this.editingId ? '编辑约定' : '新建约定') :
        this.panel === 'pick' ? '选择原文' : '剧情与关系')
        .fontSize(21).fontWeight(FontWeight.Bold).fontColor(Colors.ink).layoutWeight(1)
      if (this.working) {
        LoadingProgress().width(26).height(26).color(Colors.brand).accessibilityText('正在处理')
      } else if (!this.panel) {
        IconButton({ icon: $r('app.media.ic_refresh'), label: '刷新剧情',
          action: (): void => { this.reloadForScope(); } })
          .id('refreshStory').enabled(!this.loading && !this.working)
      }
    }.width('100%').padding({ left: 16, right: 16, top: 12, bottom: 12 })
  }

  @Builder
  private overview() {
    Column({ space: 12 }) {
      Row({ space: 12 }) {
        PersonMark({ name: this.characterName, roleplay: true })
        Column({ space: 4 }) {
          Text(this.characterName).fontSize(18).fontWeight(FontWeight.Bold).fontColor(Colors.ink)
            .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(this.stage + ' · 已完成 ' + this.turns + ' 次互动').fontSize(14).fontColor(Colors.secondary)
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Text(this.activeAction || (this.active ? '已开启' : this.revision > 0 ? '已暂停' : '未开启'))
          .fontSize(13).fontColor(this.active ? Colors.brand : Colors.secondary)
          .padding(7).borderRadius(12).backgroundColor(this.active ? Colors.mint : Colors.soft)
      }.width('100%')
      Text('开启后，成功回复会累积关系进度。此角色的扮演会话可以延续你保存的约定，与现实记忆分开。')
        .fontSize(14).lineHeight(22).fontColor(Colors.secondary)
      if (this.archived) {
        Text('角色已归档，可查看、删除约定或重置进度。').fontSize(14).lineHeight(22).fontColor(Colors.amber)
      }
      if (!this.archived || this.active) {
        Button(this.activeAction ? this.activeAction + '…' : this.active ? '暂停剧情延续' : '开启剧情延续').id('toggleStory')
          .attributeModifier(this.active ? secondaryAction : primaryAction)
          .enabled(!this.working)
          .onClick(() => { this.setActive(); })
        Text('暂停后不再跨会话使用约定，也不增加互动次数。已有约定和进度仍保留在这里。')
          .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
      }
    }.padding(16).width('100%').alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(20)

    Row() {
      SectionTitle('剧情约定')
      Blank()
      Text(this.notes.length + ' / 30').fontSize(14).fontColor(Colors.secondary)
    }.width('100%').margin({ top: 6 })
    if (this.notes.length > 0) {
      Text('改写、删除或到期后，关联原文和此角色以往的扮演回复不再用于后续对话。聊天记录仍可查看。')
        .fontSize(13).lineHeight(20).fontColor(Colors.secondary)
    }
    if (this.canCreate()) {
      Button('从本次会话中选择原文').id('newStoryNote').attributeModifier(secondaryAction)
        .onClick(() => { this.panel = 'pick'; this.scroller.scrollEdge(Edge.Top); })
    } else if (!this.archived && this.active) {
      Text(this.notes.length >= 30 ? '已满 30 条，删除旧约定后可以继续添加。' :
        '暂无可选原文。在本次对话中收到完整回复后，可以把你的消息保存为约定。')
        .fontSize(14).fontColor(Colors.secondary).lineHeight(22)
    }
    ForEach(this.notes, (note: StoryNote) => {
      Column({ space: 10 }) {
        Row({ space: 8 }) {
          Text(this.expiry(note)).fontSize(13).fontColor(note.expired ? Colors.amber : Colors.brand)
          Blank()
          if (!this.archived) {
            IconButton({ icon: $r('app.media.ic_edit'), label: '编辑约定',
              action: (): void => { this.editNote(note); } }).id('editStory-' + note.id)
          }
          IconButton({ icon: $r('app.media.ic_delete'), label: '删除约定',
            action: (): void => { this.removeNote(note); } }).id('deleteStory-' + note.id)
        }.width('100%')
        Text(note.content).fontSize(16).lineHeight(24).fontColor(Colors.ink).copyOption(CopyOptions.InApp)
        Text(this.sourceText(note)).fontSize(13).lineHeight(20).fontColor(Colors.secondary)
      }.padding(16).width('100%').alignItems(HorizontalAlign.Start).backgroundColor(Colors.surface).borderRadius(18)
    }, (note: StoryNote) => note.id + ':' + note.revision + ':' + note.expired)
    if (this.turns > 0) {
      Button('重置关系进度').id('resetStoryRelationship').attributeModifier(secondaryAction)
        .onClick(() => { this.reset(false); })
    }
    if (this.notes.length > 0) {
      Button('清空剧情和关系进度').id('clearStory').attributeModifier(dangerAction)
        .onClick(() => { this.reset(true); })
    }
  }

  @Builder
  private picker() {
    Text('可选最近 50 条已收到完整回复的用户消息，每条原文只能保存一次。')
      .fontSize(14).lineHeight(22).fontColor(Colors.secondary)
    ForEach(this.sources, (item: StorySource) => {
      Row({ space: 12 }) {
        Text(item.content).fontSize(16).lineHeight(24).fontColor(Colors.ink).layoutWeight(1)
          .maxLines(4).textOverflow({ overflow: TextOverflow.Ellipsis })
        Image($r('app.media.ic_next')).width(18).height(18).accessibilityLevel('no')
      }.padding(16).width('100%').borderRadius(18).backgroundColor(Colors.surface)
        .id('storySource-' + item.id).onClick(() => { this.chooseSource(item); })
    }, (item: StorySource) => item.id)
  }

  @Builder
  private editor() {
    FieldLabel(this.editingId ? '来源与有效期' : '本次会话原文')
    Text(this.sourceLabel).fontSize(14).lineHeight(22).fontColor(Colors.secondary)
      .width('100%').padding(12).backgroundColor(Colors.surface).borderRadius(14)
      .maxLines(this.expanded || this.sourceLabel.length <= 70 ? 8000 : 5).textOverflow({ overflow: TextOverflow.Ellipsis })
    if (!this.editingId && this.sourceLabel.length > 70) {
      Button(this.expanded ? '收起原文' : '展开原文').height(40).fontSize(14)
        .backgroundColor(Colors.soft).fontColor(Colors.brand).onClick(() => { this.expanded = !this.expanded; })
    }
    FieldLabel('剧情约定')
    TextArea({ text: this.draft, placeholder: '请用 300 字以内概括要延续的约定' })
      .id('storyDraft').attributeModifier(areaStyle).backgroundColor(Colors.surface)
      .height(135).maxLength(300).onChange((value: string) => { this.draft = value; })
    FieldLabel('有效期（天）')
    TextInput({ text: this.days, placeholder: this.editingId ? '留空保持原到期时间' : '留空表示长期有效' })
      .id('storyDays').attributeModifier(inputStyle).backgroundColor(Colors.surface)
      .type(InputType.Number).maxLength(3).onChange((value: string) => { this.days = value; })
    Text('可填 1 到 365 天，填 0 表示长期有效。到期后不再引用，仍可手动清理。')
      .fontSize(14).lineHeight(22).fontColor(Colors.secondary)
    if (this.editingId) {
      Text('更新内容或有效期后，关联原文和此角色以往的扮演回复将不再用于后续对话，聊天记录仍保留。')
        .fontSize(14).lineHeight(22).fontColor(Colors.amber)
    }
    Button('保存约定').id('saveStoryNote').attributeModifier(primaryAction)
      .enabled(!!this.draft.trim() && !this.failure).onClick(() => { this.save(); })
    Button('取消').attributeModifier(secondaryAction).onClick(() => { this.back(); })
  }

  build() {
    Column() {
      this.header()
      Scroll(this.scroller) {
        Column({ space: 12 }) {
          if (this.loading) {
            Text('正在读取剧情…').fontSize(15).fontColor(Colors.secondary)
          } else if (this.failure && !this.panel) {
            Text(this.failure).fontSize(15).fontColor(Colors.danger).lineHeight(23)
            Button('重新读取').attributeModifier(secondaryAction).onClick(() => { this.reloadForScope(); })
          } else if (this.revision >= 0) {
            if (this.panel === 'pick') {
              this.picker()
            } else if (this.panel === 'edit') {
              if (this.failure) {
                Text('剧情版本已变化。请先复制未保存的内容，再返回刷新。')
                  .fontSize(14).lineHeight(22).fontColor(Colors.danger)
              }
              this.editor()
            } else { this.overview() }
          }
        }.width('100%').padding({ left: 16, right: 16, top: 8, bottom: 24 })
          .alignItems(HorizontalAlign.Start).enabled(!this.working)
      }.width('100%').layoutWeight(1).align(Alignment.Top)
    }.width('100%').height('100%')
  }
}
