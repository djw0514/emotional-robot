// Only trusted local lines can populate a choice. Never forward commands,
// hyperlinks or search requests extracted from a model response.
export function replyChoices(text: string, last: string = ''): string[] {
  let lines: string[] = [];
  const cue = text.trim().slice(-280);
  if (!cue) {
    lines = ['今天有空吗？', '想听听你今天遇到的事。', '走吧，去外面转一转。'];
  } else if (/不想说|不想聊|别问|想静静|一个人待|别过来/.test(cue)) {
    lines = ['好，我不问了。', '我先走开一会儿。', '需要我的时候，叫我一声就好。'];
  } else if (/挡着风|树荫|坐这|坐在这里/.test(cue)) {
    lines = ['那我就坐这儿。风还吹得到吗？', '你刚才一直在看什么？', '*在旁边坐下，安静地听了一会儿风声。*'];
  } else if (/纸袋|零花钱|五百日元|零钱/.test(cue)) {
    lines = ['先猜猜我买了什么。', '要不要挑一样跟我交换？', '下次你来选，我跟着你买。'];
  } else if (/泳池|泳镜|池底|学游泳/.test(cue)) {
    lines = ['这次由你喊开始。', '新泳镜还会压得疼吗？', '歇会儿吧，我陪你坐坐。'];
  } else if (/海萤|海螢|小时候看见|发光的海/.test(cue)) {
    lines = ['能讲讲第一次看见它的事吗？', '*蹲下来，等下一点光亮起来。*', '谢谢你愿意带我来这里。'];
  } else if (/纸船|折纸|画本/.test(cue)) {
    lines = ['我来挡着。好了叫我。', '也教教我吧。', '我闭上眼睛，保证不偷看。'];
  } else if (/菜谱|这个字怎么念|适量/.test(cue)) {
    lines = ['咱们先翻到有图的那页。', '你来念前面，我念后面。', '哪一道是你最想学的？'];
  } else if (/午睡|梦里|睡醒/.test(cue)) {
    lines = ['还想再睡五分钟。', '牵着手走吧。', '回去的路上慢慢讲给你听。'];
  } else if (/冰棒|雪糕|西瓜|冰柜|粗点心/.test(cue)) {
    lines = ['要是只剩一根，我们怎么分？', '我猜，你要西瓜味。', '走吧，去店里碰碰运气。'];
  } else if (/道歉|对不起|抱歉|说错了/.test(cue)) {
    lines = ['嗯，我听到了。', '我也想把刚才的事说清楚。', '给我一点时间，好吗？'];
  } else if (/害怕|不安|难过|寂寞|担心|哭了|孤单/.test(cue)) {
    lines = ['我在。想说多少都可以。', '要我陪你待一会儿吗？', '现在最让你担心的是什么？'];
  } else if (/明天|下次|约好|几点|一起去/.test(cue)) {
    lines = ['好。你想在哪里碰面？', '你先说说你的打算。', '我还不能确定，晚点再答复你。'];
  } else if (/海边|海风|码头|渡轮|海面|夕阳/.test(cue)) {
    lines = ['陪我沿着岸边走走吧。', '你常来这里吗？', '*朝远处望去，等对方说下去。*'];
  } else if (/[？?][」”’…\s]*$/.test(cue)) {
    lines = ['让我想一想。', '你为什么会突然问起这个？', '我也好奇，你会怎么回答？'];
  } else {
    lines = ['我想听你接着说。', '那时候，你心里在想什么？', '*没有打断，等了一会儿。*'];
  }
  return lines.filter((line: string) => line !== last);
}

// Dialogue and stage directions can share a line. Leave unpaired Markdown intact.
export function dialoguePages(text: string): string[] {
  const parts = text.replace(/\r\n?/g, '\n').replace(/(^|[^*])(\*[^*\n]+\*)(?!\*)/g, '$1\n$2\n').split('\n');
  const pages: string[] = [];
  for (let i = 0; i < parts.length; i++) {
    const line = parts[i].trim();
    if (line) { pages.push(line); }
  }
  return pages;
}

export function isDirection(text: string): boolean {
  return /^\*[^*]+\*$/.test(text);
}

// A cue needs both sides of a change in the character's own spoken lines.
// The player's text, time, location and relationship stage are never inputs.
export function dialogueMusicShift(pages: string[], at: number): string {
  if (at < 0 || at >= pages.length || isDirection(pages[at])) { return ''; }
  const spoken = pages.slice(Math.max(0, at - 3), at + 1)
    .filter((line: string) => !isDirection(line));
  const now = pages[at].trim();
  const text = spoken.join('。').slice(-210);
  if (now.length > 160 || /[？?「」“”『』]|如果|要是|假如|或许|可能|开玩笑|说过|没说|并不|并没有|不是真的/.test(text)) {
    return '';
  }
  const worry = /我(?:一直|刚才|原来|之前|本来|还|其实|真的|有点|好|很){0,3}(?:担心|紧张|害怕|怕你|怕再|怕会)|我还?以为.{0,18}(?:不来|不会|再也|离开|见不到|走了|来不了)|我一直在想.{0,14}还来不来/;
  const relief = /(?:这下|现在|终于|总算|我就|我才|我也|我真的)(?:能|可以|真的|彻底)?(?:放心了|安心了|松了口气|松了一口气|不怕了|不害怕了)|还能见到你[，。… ]*真好|幸好你(?:还在|来了|回来了)/;
  const hope = /我(?:一直|刚才|原来|之前|本来|还|真的|很){0,3}(?:以为.{0,18}(?:会来|会回来|能再见|没事了|能一起|不会走)|期待|盼着|很高兴|好开心|松了口气|放心了)/;
  const hurt = /(?:可我|可是|但我|但是|现在|原来|我还是|我其实|我真的).{0,10}(?:好难过|很难过|好寂寞|很寂寞|好想哭|忍不住想哭|再也见不到你了|只剩我一个人了)/;
  const lift = now.search(relief);
  const drop = now.search(hurt);
  if ((lift >= 0) === (drop >= 0)) { return ''; }
  const before = text.slice(0, text.length - now.length + Math.max(lift, drop));
  if (lift >= 0 && worry.test(before)) { return 'relief'; }
  if (drop >= 0 && hope.test(before)) { return 'loss'; }
  return '';
}

// Keep surrogate pairs together when revealing characters.
export function revealEnd(text: string, start: number): number {
  const next = text.charCodeAt(start);
  return Math.min(text.length, start + (next >= 0xD800 && next <= 0xDBFF ? 2 : 1));
}
