"""Resolve commands and explicit search requests locally, without a classifier API."""

from dataclasses import dataclass

from fastapi import HTTPException

from .deepseek_web import validate_query, validate_web_input
from .schemas import MessageInput
from .search_intent import detect


@dataclass(frozen=True)
class TurnOptions:
    mode: str
    question: str
    inline_sources: bool = False

    @property
    def web(self):
        return self.mode in {"auto", "search"}

    @property
    def private(self):
        return self.mode == "private"


def read_options(body: MessageInput) -> TurnOptions:
    mode = body.web_mode
    text = body.content.strip()
    parts = text.split(maxsplit=1)
    command = parts[0].replace("／", "/", 1) if parts else ""
    if command.startswith(("/无痕", "/搜")) and command not in {"/搜", "/无痕"}:
        raise HTTPException(422, "请在 /无痕 或 /搜 后加空格再输入问题")
    if command in {"/搜", "/无痕"}:
        if len(parts) != 2:
            raise HTTPException(422, "请在指令后输入问题")
        text = parts[1]
        if text.startswith(("/无痕", "/搜", "／无痕", "／搜")):
            raise HTTPException(422, "一次只能使用一种发送指令")
    if body.private_turn or command == "/无痕":
        if mode != "off" or command == "/搜":
            raise HTTPException(422, "无痕消息不能同时联网")
        return TurnOptions("private", text)
    # Older phones omit web_mode and have no source cards. A newer client
    # can explicitly override a recognized request with "only chat".
    legacy = "web_mode" not in body.model_fields_set
    if not legacy and mode == "off":
        return TurnOptions("off", body.content)
    if command == "/搜":
        mode = "search"
    else:
        intent = detect(text)
        if intent.query:
            mode, text = "search", intent.query
        elif intent.block_auto and mode == "auto":
            mode = "off"
    try:
        if mode == "search":
            text = validate_query(text)
        elif mode == "auto":
            validate_web_input(text)
    except ValueError:
        raise HTTPException(
            422, "请检查搜索内容，移除密钥、私有链接等敏感信息，单次搜索限 512 字"
        ) from None
    return TurnOptions(mode, text, legacy and mode == "search")
