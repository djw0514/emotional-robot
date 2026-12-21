"""Conservative Chinese request recognition. Never send a draft to classify it."""

import re
from dataclasses import dataclass

_MENTION = re.compile(r"搜|查一下|查一查|查查|查下|查询|联网|上网|网上查|网查|百度一下|查资料|查找")
_NO_BROWSE = re.compile(r"不要|不用|别|不必|无需|请勿|禁止|不许|不想|拒绝|不需要")
_LINK = re.compile(r"链接|网页|网址|浏览器|https?://", re.I)
_DENY = re.compile(
    r"请勿|不要|不用|别搜|别查|别去|别帮|别再|别上网|别联网|不必|无需|不想|不需要|禁止|不许|拒绝|取消|关闭|不联网|不搜索|不查|不搜|别在网上|先别|千万别|别用"
)
_META = re.compile(
    r"搜索(功能|能力|引擎|框|按钮|模式|工具|记录|历史|的时候|时(?!刻)|失败|是|怎么(?:用|开启|关闭|设置|收费|操作|使用|了|回事|[？?]|$)|有什么|不到|不了|过)|"
    r"搜(索)?(结果|到了?|了|过|不到|不出|不了|起来|完|得|过了)|搜(狗|集|救|寻|刮)|(?:说|写道|问)[，,：:]\s*|[“「『][^”」』]*搜|"
    r"联网(功能|能力|模式|开关|工具|的时候|时|失败|是|怎么|了吗)|"
    r"怎么(才能|才可以|可以|用|开启)?(联网|搜索|上网)|如何(使用|开启)?(联网|搜索|上网)|"
    r"能否做到|提到(联网|搜索)|如果|假如|我(刚才|之前|昨天|已经|自己|刚)(在网上|上网|联网)?(查|搜)"
)
_POLITE = (
    r"(?:(?:鸣濑白羽|白羽|艾拉|灵幻新隆|灵幻|师匠|心伴)\s*)?"
    r"(?:你\s*)?(?:(?:能不能|能否|可不可以|可以|能|请你|请|麻烦你|麻烦|帮忙|我?想请你|我?想让你|我想)\s*)?"
    r"(?:(?:帮我|给我|替我|帮忙)\s*)?(?:去\s*)?"
)
_ACTION = (
    r"(?:(?:(?:在网上|上网|联网|网上|全网)(?:帮我)?)\s*)?"
    r"(?:搜索一下|搜索下|搜一下|搜一搜|搜搜|搜下|搜索|查一下|查一查|查查|查询一下|查询|查下|查找|百度一下|网上查|联网查|上网查|搜)"
)
_REQUEST = re.compile(r"(?:^|[，,。！!；;：:]\s*)" + _POLITE + _ACTION + r"[\s:：，,]*(.*)$")
_TAIL = re.compile(
    r"^([^，,。！？!?；;]{2,80})[，,]\s*"
    + _POLITE
    + _ACTION
    + r"(?:吗|吧|呢|好吗|可以吗)?[？?。！!]*$"
)
_FILLER = re.compile(
    r"(?:[，,]?\s*(?:谢谢你|谢谢|可以吗|好吗|好不好|行吗|一下吧|吗|嘛|吧|呢))?[？?。！!，,\s]*$"
)
_EMPTY = re.compile(
    r"^(?:一下|下|吗|么|啊|什么|东西|这个|那个|刚才的|上面的|一下吗|资料|可以吗|吗可以|网页|信息|看看|嘛|呀)?$"
)
_NOT_TOPIC = re.compile(
    r"^(?:鸣濑白羽|白羽|艾拉|灵幻新隆|灵幻|师匠|心伴|你好|您好|嗨|在吗|麻烦你|谢谢)$|"
    r"^(?:我|你|他|她|咱|请|麻烦|能否|能不能|可以|帮忙)|[：:，,]"
)


@dataclass(frozen=True)
class Intent:
    query: str | None = None
    block_auto: bool = False


def detect(text: str) -> Intent:
    text = text.strip()
    if _NO_BROWSE.search(text) and _LINK.search(text):
        return Intent(block_auto=True)
    if not _MENTION.search(text):
        return Intent()
    if len(text) > 768 or re.search(r"[\r\n]", text) or _DENY.search(text) or _META.search(text):
        return Intent(block_auto=True)
    tail = _TAIL.fullmatch(text)
    match = tail or _REQUEST.search(text)
    if not match:
        return Intent(block_auto=True)
    query = match[1].strip()
    if tail:
        query = re.sub(r"^我想知道\s*", "", query)
        if _NOT_TOPIC.search(query):
            return Intent(block_auto=True)
    else:
        query = _FILLER.sub("", query, count=1).strip()
    if _EMPTY.fullmatch(query) or re.search(r"[/／]无痕|[，,。！？!?；;]\s*\S", query):
        return Intent(block_auto=True)
    return Intent(query)
