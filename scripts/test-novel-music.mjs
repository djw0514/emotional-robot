import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const component = readFileSync(new URL('../apps/harmony/entry/src/main/ets/components/NovelMusic.ets', import.meta.url), 'utf8');
const methods = component.slice(0, component.indexOf('  @Builder'))
  .replace(/import[\s\S]*?from '[^']+';/g, '')
  .replace(/@Component|@State\s*|@Prop\s*|@Watch\('[^']+'\)\s*/g, '')
  .replace('export struct NovelMusic', 'class NovelMusic');
const compiled = ts.transpileModule(methods + '\n}\nexport { NovelMusic, LONELINESS, WITH_YOU };', {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ES2020 },
});
const mock = `
const canIUse = () => true;
export const media = { StateChangeReason: { BACKGROUND: 2 } };
export const fileIo = { OpenMode: { READ_ONLY: 0 } };
`;
const { NovelMusic, LONELINESS, WITH_YOU, media, fileIo } =
  await import('data:text/javascript;base64,' + Buffer.from(mock + compiled.outputText).toString('base64'));

function mount(personal = true) {
  const view = new NovelMusic();
  const events = [];
  const players = [];
  const manager = {
    getRawFileListSync() {
      if (!personal) throw new Error('no bundled music');
      return ['bgm02.ogg', 'bgm03.ogg'];
    },
    getRawFdSync(path) {
      events.push('open ' + path);
      return { fd: 5, offset: 500, length: 1100 };
    },
    closeRawFdSync(path) { events.push('close ' + path); },
  };
  fileIo.open = async () => ({ fd: 9 });
  fileIo.close = async f => events.push('close ' + f.fd);
  media.createAVPlayer = async () => {
    const p = {
      state: 'idle',
      on(name, callback) { this[name] = callback; },
      set fdSrc(desc) { this.fd = desc; this.state = 'initialized'; this.stateChange(this.state, 1); },
      async prepare() { this.state = 'prepared'; },
      async play() { this.state = 'playing'; this.stateChange(this.state, 1); },
      async pause() { this.state = 'paused'; this.stateChange(this.state, 1); },
      async release() { this.state = 'released'; events.push('release'); },
      setVolume(x) { this.gain = x; },
    };
    players.push(p);
    return p;
  };
  view.getUIContext = () => ({ getHostContext: () => ({ resourceManager: manager }) });
  view.white = true;
  view.active = true;
  view.aboutToAppear();
  return { view, players, events };
}

async function settle(view) {
  for (let i = 0; i < 12; i++) {
    const before = view.jobs;
    await before;
    if (before === view.jobs) return;
  }
  assert.fail('player jobs did not settle');
}

test('personal novel plays on entry, observes mute, visibility and deliberate pause', async () => {
  const { view, players, events } = mount();
  await settle(view);
  const [player] = players;
  assert.equal(player.state, 'playing');
  assert.equal(player.loop, true);
  assert.equal(player.fd.offset, 500);
  assert.equal(player.gain, 0.25);
  view.muted = true;
  view.updateVolume();
  assert.equal(player.gain, 0);
  view.active = false;
  view.syncPlayback();
  await settle(view);
  assert.equal(player.state, 'paused');
  view.active = true;
  view.syncPlayback();
  await settle(view);
  assert.equal(player.state, 'playing');
  view.wanted = false;
  view.syncPlayback();
  await settle(view);
  assert.equal(player.state, 'paused');
  view.aboutToDisappear();
  await settle(view);
  assert.deepEqual(events, ['open ' + LONELINESS, 'release', 'close ' + LONELINESS]);
});

test('following switches once per change and manual selections, including the current track, take priority', async () => {
  const { view, players } = mount();
  await settle(view);
  assert.equal(view.following, true);
  view.cue = 'relief';
  view.syncPlayback();
  await settle(view);
  assert.equal(view.track, WITH_YOU);
  view.syncPlayback();
  await settle(view);
  assert.equal(players.length, 2);
  view.choose(WITH_YOU);
  assert.equal(view.following, false);
  view.cue = 'loss';
  view.syncPlayback();
  await settle(view);
  assert.equal(view.track, WITH_YOU);
  view.following = true;
  view.syncPlayback();
  await settle(view);
  assert.equal(view.track, LONELINESS);
  view.choose('file://media/song.ogg');
  view.cue = 'relief';
  view.syncPlayback();
  await settle(view);
  assert.equal(view.track, 'file://media/song.ogg');
  view.aboutToDisappear();
  await settle(view);
});

test('a cue cannot start playback while the app is hidden or deliberately paused', async () => {
  const { view, players } = mount();
  await settle(view);
  view.active = false;
  view.cue = 'relief';
  view.syncPlayback();
  await settle(view);
  assert.equal(players[0].state, 'paused');
  view.active = true;
  view.wanted = false;
  view.syncPlayback();
  await settle(view);
  assert.equal(players.length, 1);
  view.wanted = true;
  view.syncPlayback();
  await settle(view);
  assert.equal(view.track, WITH_YOU);
  assert.equal(players[1].state, 'playing');
  view.aboutToDisappear();
  await settle(view);
});

test('track changes discard obsolete callbacks, release on failure and permit a new selection', async () => {
  const { view, players, events } = mount();
  await settle(view);
  view.choose(WITH_YOU);
  view.choose(LONELINESS);
  view.choose(WITH_YOU);
  await settle(view);
  assert.equal(players.length, 2);
  players[0].error();
  assert.equal(players[1].state, 'playing');
  assert.equal(view.track, WITH_YOU);
  assert.deepEqual(events, ['open ' + LONELINESS, 'release', 'close ' + LONELINESS, 'open ' + WITH_YOU]);
  players[1].error();
  await settle(view);
  assert.equal(players[1].state, 'released');
  assert.equal(view.track, '');
  view.choose(LONELINESS);
  await settle(view);
  assert.equal(players[2].state, 'playing');
  view.aboutToDisappear();
  await settle(view);
});

test('standard build stays silent without a selection and closes user-selected files', async () => {
  const { view, players, events } = mount(false);
  await settle(view);
  assert.equal(view.packaged, false);
  assert.equal(players.length, 0);
  view.choose('file://media/local-song.ogg');
  await settle(view);
  assert.equal(players[0].fd.fd, 9);
  assert.equal(players[0].state, 'playing');
  view.aboutToDisappear();
  await settle(view);
  assert.deepEqual(events, ['release', 'close 9']);
});

test('leaving the scene during creation cannot start late playback', async () => {
  const { view, players, events } = mount();
  const make = media.createAVPlayer;
  let unblock;
  const gate = new Promise(resolve => { unblock = resolve; });
  media.createAVPlayer = async () => { await gate; return make(); };
  await new Promise(resolve => setImmediate(resolve));
  view.aboutToDisappear();
  unblock();
  await settle(view);
  assert.equal(players[0].state, 'released');
  assert.deepEqual(events, ['release']);
});
