"""Controlled vocabulary for ``Episode.situation_class``."""
from __future__ import annotations

CANONICAL_SITUATIONS: tuple[str, ...] = (
    "對話",
    "收線",
    "求救",
    "抱怨",
    "炫耀",
    "身份",
    "語氣",
    "偏好",
    "邊界",
    "事實",
    "工作",
    "測試",
    "提問",
)

_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("求救", ("求救", "求助", "救命", "幫忙", "緊急")),
    ("抱怨", ("抱怨", "宣洩", "情緒", "煩惱", "唔開心", "崩潰")),
    ("炫耀", ("炫耀", "成就", "成果", "戰績", "show off")),
    ("收線", ("收線", "告別", "道別", "結束", "bye")),
    ("身份", ("身份", "自我", "人格", "價值", "定位", "名字", "identity")),
    ("語氣", ("語氣", "聲線", "說話方式", "tone", "voice")),
    ("偏好", ("偏好", "喜好", "口味", "習慣", "鍾意", "preference")),
    ("邊界", ("邊界", "關係", "私隱", "信任", "底線", "權限", "boundary", "privacy", "relationship")),
    ("事實", ("事實", "查證", "確認", "資料", "記錄", "資訊", "fact", "查核")),
    ("測試", ("測試", "test", "驗證", "debug", "除錯")),
    ("提問", ("提問", "問題", "詢問", "問答", "發問", "question")),
    ("工作", (
        "工作", "技術", "工程", "開發", "部署", "維護", "系統", "專案",
        "任務", "指令", "工具", "程式", "代碼", "上線", "返工", "研究",
        "學習", "整理", "財務", "政策", "judgment", "work", "maintenance",
        "project", "deploy",
    )),
    ("對話", (
        "對話", "閒聊", "聊天", "傾偈", "日常", "寒暄", "問候", "社交",
        "約飯", "分享", "生活", "旅途", "旅行", "聚會", "conversation",
        "chat", "dm_conversation", "group_conversation",
    )),
)

_FLAT_ALIASES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        ((alias, name) for name, aliases in _ALIASES for alias in aliases),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
)

_NAMES = frozenset(CANONICAL_SITUATIONS)


def is_canonical(value: str) -> bool:
    return str(value or "").strip() in _NAMES


def normalise_situation_class(value: str) -> str:
    """Return the canonical name for ``value``, or ``""`` when unmappable."""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if text in _NAMES:
        return text
    for alias, name in _FLAT_ALIASES:
        if alias in text:
            return name
    return ""


def coerce_situation_class(value: str, default: str = "對話") -> str:
    """Canonicalise a situation class for the write path, falling back to ``default``."""
    if default not in _NAMES:
        raise ValueError(f"default must be one of {CANONICAL_SITUATIONS}: {default!r}")
    return normalise_situation_class(value) or default
