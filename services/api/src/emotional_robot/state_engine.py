"""A small deterministic, expiring role-expression state; never a user diagnosis."""

import math
import re
import time


def _number(value, default=0.0):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return max(-1.0, min(1.0, float(value)))
    return default


def initial_state(now=None):
    now = time.time() if now is None else now
    return {
        "valence": 0.0,
        "arousal": 0.0,
        "warmth": 0.2,
        "updated_at": now,
        "expires_at": now + 3600,
    }


def normalize_state(values, *, now=None):
    now = time.time() if now is None else now
    values = values.get("values", values) if isinstance(values, dict) else {}
    expires = values.get("expires_at", 0)
    if not isinstance(expires, (int, float)) or not math.isfinite(expires) or expires <= now:
        return initial_state(now)
    return {
        "valence": _number(values.get("valence")),
        "arousal": _number(values.get("arousal")),
        "warmth": _number(values.get("warmth"), 0.2),
        "updated_at": values.get("updated_at", now),
        "expires_at": min(expires, now + 3600),
    }


def _affirmed(text, words):
    for word in words:
        for match in re.finditer(re.escape(word), text):
            prefix = text[max(0, match.start() - 5) : match.start()]
            if not re.search(r"(?:不|没|没有|并非|不是|不太|不怎么|谈不上)$", prefix):
                return True
    return False


def update_state(values, user_text: str, *, now=None):
    """Update only presentation intent from this turn, without persisting inferred facts."""
    now = time.time() if now is None else now
    result = normalize_state(values, now=now)
    result["valence"] *= 0.65
    result["arousal"] *= 0.65
    # Explicit interaction preferences take precedence over keyword sentiment.
    # These surface rules only select this turn's expression style; they do
    # not infer a diagnosis or write a durable fact about the user.
    if _affirmed(
        user_text,
        (
            "只想倾听",
            "只想倾诉",
            "不想听建议",
            "不需要建议",
            "不用给建议",
            "听我说就好",
            "先别给建议",
        ),
    ):
        result.update(arousal=-0.4, warmth=0.65)
    elif _affirmed(user_text, ("安静", "慢一点", "别着急", "不想建议")):
        result.update(arousal=-0.4, warmth=0.4)
    elif _affirmed(
        user_text,
        ("不开心", "不高兴", "开心不起来", "高兴不起来", "难过", "害怕", "累了", "焦虑", "烦恼"),
    ):
        result.update(valence=-0.15, arousal=-0.3, warmth=0.65)
    elif _affirmed(user_text, ("开心", "好消息", "成功了", "太好了", "谢谢")):
        result.update(valence=0.45, arousal=0.2, warmth=0.45)
    result.update(updated_at=now, expires_at=now + 3600)
    return result


def style_from_state(values, *, now=None):
    values = normalize_state(values, now=now)
    if values["warmth"] >= 0.6:
        return {"label": "倾听", "style": "语气沉稳，先倾听和回应，不催促用户作决定。"}
    if values["arousal"] < -0.2:
        return {"label": "平静", "style": "放慢表达，用简短自然的话回应，给对方留空间。"}
    if values["valence"] > 0.25:
        return {"label": "轻快", "style": "可以轻松幽默地回应，但不虚构经历或改变角色核心。"}
    return {"label": "自然", "style": "维持角色通常的表达，不额外强调情绪。"}


def state_label(values, *, now=None):
    return style_from_state(values, now=now)["label"]
