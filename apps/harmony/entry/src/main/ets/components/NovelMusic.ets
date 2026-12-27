import { media } from '@kit.MediaKit';
import { resourceManager } from '@kit.LocalizationKit';
import { fileIo, picker } from '@kit.CoreFileKit';
import { common } from '@kit.AbilityKit';

const LONELINESS = 'novel/bgm02.ogg';
const WITH_YOU = 'novel/bgm03.ogg';

// Only personal builds supply the optional recordings. Never resolve a song
// from a chat message, remote URL, or a character card.
@Component
export struct NovelMusic {
  @Prop @Watch('syncPlayback') active: boolean = false;
  @Prop @Watch('syncPlayback') cue: string = '';
  @Prop white: boolean = false;
  @State private following: boolean = false;
  @State private packaged: boolean = false;
  @State private track: string = '';
  @State private wanted: boolean = false;
  @State private muted: boolean = false;
  @State private volume: number = 25;
  @State private status: string = '';
  private alive: boolean = false;
  private manager: resourceManager.ResourceManager | undefined = undefined;
  private player: media.AVPlayer | undefined = undefined;
  private localFile: fileIo.File | undefined = undefined;
  private rawPath: string = '';
  private revision: number = 0;
  private jobs: Promise<void> = Promise.resolve();

  aboutToAppear(): void {
    this.alive = true;
    this.manager = this.getUIContext().getHostContext()?.resourceManager;
    try {
      const files = this.manager?.getRawFileListSync('novel') || [];
      this.packaged = files.includes('bgm02.ogg') && files.includes('bgm03.ogg');
    } catch (_) {
      this.packaged = false;
    }
    if (this.packaged && this.white) { this.choose(this.score(), true); }
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.revision++;
    this.jobs = this.jobs.then((): Promise<void> => this.dispose());
  }

  // Release the player before closing its descriptor. A new selection waits
  // for this, including when the user rapidly returns to the first track.
  private async dispose(): Promise<void> {
    const player = this.player;
    this.player = undefined;
    if (player) {
      try { await player.release(); } catch (_) {}
    }
    const file = this.localFile;
    this.localFile = undefined;
    if (file) {
      try { await fileIo.close(file); } catch (_) {}
    }
    if (this.rawPath && this.manager) {
      try { this.manager.closeRawFdSync(this.rawPath); } catch (_) {}
      this.rawPath = '';
    }
  }

  private failed(id: number): void {
    if (id !== this.revision || !this.alive) { return; }
    this.revision++;
    this.wanted = false;
    this.status = '无法播放，请重新选择音乐';
    this.track = '';
    this.jobs = this.jobs.then((): Promise<void> => this.dispose());
  }

  private enqueue(task: () => Promise<void>): void {
    const id = this.revision;
    this.jobs = this.jobs.then(async (): Promise<void> => {
      if (this.alive && id === this.revision) { await task(); }
    }).catch((): void => { this.failed(id); });
  }

  private updateVolume(): void {
    const player = this.player;
    if (!player || !['prepared', 'playing', 'paused'].includes(player.state)) { return; }
    try { player.setVolume(this.muted ? 0 : this.volume / 100); }
    catch (_) { this.failed(this.revision); }
  }

  private score(): string {
    return this.cue === 'relief' ? WITH_YOU : LONELINESS;
  }

  private syncPlayback(): void {
    if (this.active && this.wanted && this.following && this.packaged && this.track !== this.score()) {
      this.choose(this.score(), true);
      return;
    }
    this.enqueue(async (): Promise<void> => {
      const player = this.player;
      if (!player) { return; }
      if (!this.active || !this.wanted) {
        if (player.state === 'playing') { await player.pause(); }
      } else if (player.state === 'prepared' || player.state === 'paused') {
        await player.play();
      }
    });
  }

  private choose(path: string, follow: boolean = false): void {
    if (!this.alive || !this.manager) { return; }
    this.following = follow;
    if (this.track === path) {
      this.wanted = true;
      this.syncPlayback();
      return;
    }
    const id = ++this.revision;
    this.track = path;
    this.status = '正在加载';
    this.wanted = true;
    this.enqueue(async (): Promise<void> => {
      await this.dispose();
      if (id !== this.revision || !this.manager) { return; }
      if (!canIUse('SystemCapability.Multimedia.Media.Core') ||
        !canIUse('SystemCapability.Multimedia.Media.AVPlayer')) {
        this.track = '';
        this.wanted = false;
        this.status = '当前设备不支持音乐播放';
        return;
      }
      const player = await media.createAVPlayer();
      this.player = player;
      if (id !== this.revision) { return; }
      player.on('error', (): void => { this.failed(id); });
      player.on('stateChange', (state: media.AVPlayerState, reason: media.StateChangeReason): void => {
        if (id !== this.revision || !this.alive) { return; }
        if (state === 'initialized') {
          this.enqueue(async (): Promise<void> => {
            await player.prepare();
            if (id !== this.revision) { return; }
            player.loop = true;
            this.updateVolume();
            this.syncPlayback();
          });
        } else if (state === 'playing') {
          this.status = '播放中';
          if (!this.active || !this.wanted) { this.syncPlayback(); }
        } else if (state === 'paused') {
          this.status = '已暂停';
          if (canIUse('SystemCapability.Multimedia.Media.Core') &&
            reason === media.StateChangeReason.BACKGROUND && this.active) { this.wanted = false; }
        } else if (state === 'error' || state === 'stopped') {
          this.failed(id);
        }
      });
      if (path === LONELINESS || path === WITH_YOU) {
        const source = this.manager.getRawFdSync(path);
        this.rawPath = path;
        player.fdSrc = source;
      } else {
        const file = await fileIo.open(path, fileIo.OpenMode.READ_ONLY);
        this.localFile = file;
        if (id === this.revision) { player.fdSrc = { fd: file.fd }; }
      }
    });
  }

  private async chooseLocal(): Promise<void> {
    const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
    try {
      const options = new picker.AudioSelectOptions();
      options.maxSelectNumber = 1;
      const files = await new picker.AudioViewPicker(context).select(options);
      if (this.alive && files.length) { this.choose(files[0]); }
    } catch (_) {
      if (this.alive) { this.status = '未能选择音乐'; }
    }
  }

  @Builder
  private song(title: string, path: string) {
    Button(title).fontSize(14).height(38).layoutWeight(1).padding({ left: 5, right: 5 })
      .fontColor(this.track === path ? '#183D50' : '#FFFFFF')
      .backgroundColor(this.track === path ? '#94ECDF' : '#304F65')
      .onClick(() => { this.choose(path); })
  }

  build() {
    Column({ space: 8 }) {
      if (this.packaged) {
        Button(this.following ? '✓ 随对白变化' : '随对白变化').height(36).fontSize(14).width('100%')
          .fontColor(this.following ? '#183D50' : '#FFFFFF')
          .backgroundColor(this.following ? '#94ECDF' : '#304F65')
          .onClick(() => {
            this.following = true;
            if (this.track) { this.syncPlayback(); }
            else { this.choose(this.score(), true); }
          })
        Row({ space: 6 }) {
          this.song('White Loneliness', LONELINESS)
          this.song('White with You', WITH_YOU)
        }.width('100%')
      }
      Row({ space: 6 }) {
        Button('本地音乐').fontSize(14).height(38).backgroundColor('#304F65')
          .onClick(() => { this.chooseLocal(); })
        Text(this.status || '选择一首循环播放').fontSize(13).fontColor('#D6EDF2').layoutWeight(1)
        if (this.track) {
          Button(this.wanted ? '暂停' : '播放').fontSize(14).height(38).backgroundColor('#156472')
            .onClick(() => { this.wanted = !this.wanted; this.syncPlayback(); })
        }
      }.width('100%')
      if (this.track) {
        Row({ space: 6 }) {
          Button(this.muted ? '取消静音' : '静音').fontSize(14).height(38).backgroundColor('#304F65')
            .onClick(() => { this.muted = !this.muted; this.updateVolume(); })
          Slider({ value: this.volume, min: 0, max: 100, step: 1 }).layoutWeight(1).selectedColor('#94ECDF')
            .accessibilityText('背景音乐音量').onChange((value: number) => {
              this.volume = value;
              this.muted = false;
              this.updateVolume();
            })
          Text(this.volume + '%').fontSize(13).fontColor('#FFFFFF')
        }.width('100%')
      }
    }.width('100%').padding(10).borderRadius(16).backgroundColor('#EE11293E')
  }
}
