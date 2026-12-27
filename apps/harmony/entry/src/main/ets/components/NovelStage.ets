import { photoAccessHelper } from '@kit.MediaLibraryKit';
import { NovelMusic } from './NovelMusic';
import { dialogueMusicShift, dialoguePages, isDirection, replyChoices, revealEnd } from '../services/NovelDialogue';

@Component
export struct NovelStage {
  @Prop name: string = '';
  @Prop active: boolean = false;
  @Prop @Watch('readReply') text: string = '';
  @Prop @Watch('readReply') streaming: boolean = false;
  @Prop lastInput: string = '';
  @Prop privateTurn: boolean = false;
  @Prop editable: boolean = true;
  @Prop writing: boolean = false;
  @Prop canCancel: boolean = false;
  @Prop hasSources: boolean = false;
  onClose: () => void = (): void => {};
  onWrite: (draft: string) => void = (): void => {};
  onCancel: () => void = (): void => {};
  @State private pages: string[] = [];
  @State private page: number = 0;
  @State private count: number = 0;
  @State private backdrop: string = '';
  @State private portrait: string = '';
  @State private artMenu: boolean = false;
  @State private musicMenu: boolean = false;
  @State private musicCue: string = '';
  private scoredReply: boolean = false;
  @State private artError: boolean = false;
  private timer: number = 0;
  private alive: boolean = false;

  aboutToAppear(): void {
    this.alive = true;
    this.readReply();
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.stopTyping();
  }

  private stopTyping(): void {
    if (this.timer) { clearInterval(this.timer); this.timer = 0; }
  }

  private readReply(): void {
    this.stopTyping();
    this.scoredReply = false;
    this.page = 0;
    this.pages = this.streaming ? [] : dialoguePages(this.text);
    this.count = 0;
    if (!this.streaming) { this.typeLine(); }
  }

  private line(): string {
    const raw = this.pages[this.page] || '';
    return isDirection(raw) ? raw.slice(1, -1) : raw;
  }

  private typeLine(): void {
    this.stopTyping();
    const line = this.line();
    this.count = 0;
    if (!line) { return; }
    if (line.length > 160) { this.finishLine(); return; }
    this.timer = setInterval((): void => {
      this.count = revealEnd(line, this.count);
      if (this.count >= line.length) { this.finishLine(); }
    }, 32);
  }

  private finishLine(): void {
    this.stopTyping();
    this.count = this.line().length;
    if (this.streaming || this.scoredReply || this.privateTurn || this.hasSources) { return; }
    const cue = dialogueMusicShift(this.pages, this.page);
    if (cue) {
      this.scoredReply = true;
      this.musicCue = cue;
    }
  }

  private more(): boolean {
    return this.count < this.line().length || this.page + 1 < this.pages.length;
  }

  private advance(): void {
    if (this.streaming) { return; }
    if (this.count < this.line().length) {
      this.finishLine();
    } else if (this.page + 1 < this.pages.length) {
      this.page++;
      this.typeLine();
    }
  }

  private previous(): void {
    if (this.page > 0) {
      this.stopTyping();
      this.page--;
      this.count = this.line().length;
    }
  }

  private async chooseArt(person: boolean): Promise<void> {
    this.artError = false;
    try {
      const options = new photoAccessHelper.PhotoSelectOptions();
      options.MIMEType = photoAccessHelper.PhotoViewMIMETypes.IMAGE_TYPE;
      options.maxSelectNumber = 1;
      const result = await new photoAccessHelper.PhotoViewPicker().select(options);
      if (!this.alive || !result.photoUris.length) { return; }
      if (person) { this.portrait = result.photoUris[0]; }
      else { this.backdrop = result.photoUris[0]; }
      this.artMenu = false;
    } catch (_) {
      if (this.alive) { this.artError = true; }
    }
  }

  @Builder
  private chip(label: string, action: () => void) {
    Button(label).height(38).fontSize(14).fontColor('#FFFFFF').backgroundColor('#B319344B')
      .padding({ left: 10, right: 10 }).onClick(action)
  }

  @Builder
  private dialogue() {
    Column({ space: 9 }) {
      Row({ space: 8 }) {
        Text(this.streaming ? this.name : isDirection(this.pages[this.page] || '') ? '旁白' : this.name)
          .fontWeight(FontWeight.Bold).fontSize(17).fontColor('#FFDDAC').layoutWeight(1)
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        if (this.privateTurn) {
          Text('本次无痕').fontSize(12).fontColor(Color.White)
        }
        if (this.page > 0) {
          Button('上一句').fontSize(13).height(34).fontColor(Color.White).backgroundColor('#33558DB0')
            .onClick(() => { this.previous(); })
        }
        if (this.pages.length > 1) {
          Text((this.page + 1) + ' / ' + this.pages.length).fontSize(13).fontColor('#B5D9EA')
        }
      }.width('100%')
      Column({ space: 8 }) {
        Text(this.streaming ? (this.text || '正在回复…') :
          this.pages.length ? this.line().slice(0, this.count) : '故事从你的一句话开始。')
          .fontSize(18).lineHeight(29).fontColor('#FFFFFF').width('100%')
        if (!this.streaming && this.more()) {
          Text(this.count < this.line().length ? '轻触显示整句  ◇' : '下一句  ▸')
            .width('100%').textAlign(TextAlign.End).fontSize(13).fontColor('#B5D9EA')
        }
      }.width('100%').id('novelDialogue').onClick(() => { this.advance(); })
      if (this.hasSources) {
        Text('返回聊天可查看本轮来源').fontSize(13).fontColor('#C8E9F5')
      }
    }.padding(17).width('100%').borderRadius(18).backgroundColor('#E511293E')
      .border({ width: 1, color: '#70E4F5FF' }).alignItems(HorizontalAlign.Start)
  }

  @Builder
  private answers() {
    if (!this.streaming && this.editable && !this.writing && !this.more()) {
      ForEach(replyChoices(this.text, this.lastInput), (choice: string) => {
        Button({ type: ButtonType.Normal }) {
          Row({ space: 10 }) {
            Text('◇').fontSize(16).fontColor('#276E78')
            Text(choice).fontSize(16).lineHeight(23).fontColor('#173D50').layoutWeight(1)
          }.width('100%')
        }.padding({ left: 16, right: 16, top: 11, bottom: 11 })
          .width('100%').borderRadius(14).backgroundColor('#F5F5FBFE')
          .onClick(() => { this.onWrite(choice); })
      }, (choice: string) => choice)
      Button('自己回答').id('novelWrite').fontSize(16).height(46).width('100%')
        .backgroundColor('#156472').fontColor(Color.White).onClick(() => { this.onWrite(''); })
    }
  }

  build() {
    Stack({ alignContent: Alignment.Top }) {
      Image(this.backdrop || $r('app.media.novel_shore')).width('100%').height('100%')
        .objectFit(ImageFit.Cover).accessibilityLevel('no')
        .onError(() => { this.backdrop = ''; this.artError = true; })
      if (this.portrait) {
        Image(this.portrait).width('100%').height('88%').objectFit(ImageFit.Contain).margin({ top: 36 })
          .accessibilityLevel('no').onError(() => { this.portrait = ''; this.artError = true; })
      }
      Column({ space: 8 }) {
        Row({ space: 6 }) {
          this.chip('‹ 聊天', (): void => { this.onClose(); })
          Blank()
          if (this.writing && this.canCancel && this.editable && !this.streaming) {
            this.chip('看选项', (): void => { this.onCancel(); })
          }
          this.chip(this.musicMenu ? '收起' : '音乐', (): void => {
            this.artMenu = false;
            this.musicMenu = !this.musicMenu;
          })
          this.chip(this.artMenu ? '收起' : '画面', (): void => {
            this.musicMenu = false;
            this.artMenu = !this.artMenu;
          })
        }.width('100%')
        NovelMusic({ active: this.active, white: /白羽|しろは|shiroha/i.test(this.name), cue: this.musicCue })
          .visibility(this.musicMenu ? Visibility.Visible : Visibility.None)
        if (this.artMenu) {
          Row({ space: 8 }) {
            this.chip('选背景', (): void => { this.chooseArt(false); })
            this.chip('选立绘', (): void => { this.chooseArt(true); })
            this.chip('还原', (): void => {
              this.portrait = '';
              this.backdrop = '';
              this.artMenu = false;
              this.artError = false;
            })
          }
        }
        if (this.artError) {
          Text('无法显示图片，请重新选择').fontColor(Color.White).backgroundColor('#B319344B').padding(6)
        }
        Scroll() {
          Column({ space: 8 }) {
            this.dialogue()
            this.answers()
          }.width('100%').constraintSize({ maxWidth: 680 })
        }.align(Alignment.Bottom).layoutWeight(1).width('100%')
      }.width('100%').height('100%').padding(12)
    }.width('100%').height('100%').backgroundColor('#184761').clip(true)
  }
}
