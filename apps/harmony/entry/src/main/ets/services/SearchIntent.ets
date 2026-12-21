// Keep this local preview in sync with search_intent.py and the shared contract
// cases. No text is sent to the server until the user presses Send.
export interface SearchIntent {
  query: string;
  blockAuto: boolean;
  needsQuery?: boolean;
}

const mention = /搜|查一下|查一查|查查|查下|查询|联网|上网|网上查|网查|百度一下|查资料|查找/;
const noBrowse = /不要|不用|别|不必|无需|请勿|禁止|不许|不想|拒绝|不需要/;
const link = /链接|网页|网址|浏览器|https?:\/\//i;
const deny = /请勿|不要|不用|别搜|别查|别去|别帮|别再|别上网|别联网|不必|无需|不想|不需要|禁止|不许|拒绝|取消|关闭|不联网|不搜索|不查|不搜|别在网上|先别|千万别|别用/;
const meta = new RegExp(
  '搜索(功能|能力|引擎|框|按钮|模式|工具|记录|历史|的时候|时(?!刻)|失败|是|怎么(?:用|开启|关闭|设置|收费|操作|使用|了|回事|[？?]|$)|有什么|不到|不了|过)|' +
  '搜(索)?(结果|到了?|了|过|不到|不出|不了|起来|完|得|过了)|搜(狗|集|救|寻|刮)|(?:说|写道|问)[，,：:]\\s*|[“「『][^”」』]*搜|' +
  '联网(功能|能力|模式|开关|工具|的时候|时|失败|是|怎么|了吗)|' +
  '怎么(才能|才可以|可以|用|开启)?(联网|搜索|上网)|如何(使用|开启)?(联网|搜索|上网)|' +
  '能否做到|提到(联网|搜索)|如果|假如|我(刚才|之前|昨天|已经|自己|刚)(在网上|上网|联网)?(查|搜)');
const polite = '(?:(?:鸣濑白羽|白羽|艾拉|灵幻新隆|灵幻|师匠|心伴)\\s*)?' +
  '(?:你\\s*)?(?:(?:能不能|能否|可不可以|可以|能|请你|请|麻烦你|麻烦|帮忙|我?想请你|我?想让你|我想)\\s*)?' +
  '(?:(?:帮我|给我|替我|帮忙)\\s*)?(?:去\\s*)?';
const action = '(?:(?:(?:在网上|上网|联网|网上|全网)(?:帮我)?)\\s*)?' +
  '(?:搜索一下|搜索下|搜一下|搜一搜|搜搜|搜下|搜索|查一下|查一查|查查|查询一下|查询|查下|查找|百度一下|网上查|联网查|上网查|搜)';
const request = new RegExp('(?:^|[，,。！!；;：:]\\s*)' + polite + action + '[\\s:：，,]*(.*)$');
const tail = new RegExp('^([^，,。！？!?；;]{2,80})[，,]\\s*' + polite + action + '(?:吗|吧|呢|好吗|可以吗)?[？?。！!]*$', 'u');
const filler = /(?:[，,]?\s*(?:谢谢你|谢谢|可以吗|好吗|好不好|行吗|一下吧|吗|嘛|吧|呢))?[？?。！!，,\s]*$/;
const empty = /^(?:一下|下|吗|么|啊|什么|东西|这个|那个|刚才的|上面的|一下吗|资料|可以吗|吗可以|网页|信息|看看|嘛|呀)?$/;
const notTopic = /^(?:鸣濑白羽|白羽|艾拉|灵幻新隆|灵幻|师匠|心伴|你好|您好|嗨|在吗|麻烦你|谢谢)$|^(?:我|你|他|她|咱|请|麻烦|能否|能不能|可以|帮忙)|[：:，,]/;

export function detectSearch(text: string): SearchIntent {
  const input = text.trim();
  const blocked: SearchIntent = { query: '', blockAuto: true };
  if (noBrowse.test(input) && link.test(input)) { return blocked; }
  if (!mention.test(input)) { return { query: '', blockAuto: false }; }
  if (Array.from(input).length > 768 || /[\r\n]/.test(input) || deny.test(input) || meta.test(input)) {
    return blocked;
  }
  const topic = input.match(tail);
  const match = topic || input.match(request);
  if (!match) { return blocked; }
  if (!match[1].trim()) { return { query: '', blockAuto: true, needsQuery: true }; }
  const raw = match[1].trim();
  const query = topic ? raw.replace(/^我想知道\s*/, '') : raw.replace(filler, '').trim();
  if (topic && notTopic.test(query)) { return { query: '', blockAuto: true, needsQuery: true }; }
  if (empty.test(query) || /[\/／]无痕|[，,。！？!?；;]\s*\S/.test(query)) { return blocked; }
  return { query: query, blockAuto: false };
}
