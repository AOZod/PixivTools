"""名称搜索：原名、全拼、首字母与模糊子序列匹配。"""

from __future__ import annotations

import re
from functools import lru_cache

from pypinyin import Style, lazy_pinyin

_SEPARATORS = re.compile(r"[\s_\-·・/\\|]+")
_CJK = re.compile(r"[\u3400-\u9fff]")


def normalize(text: str) -> str:
    return _SEPARATORS.sub("", text or "").casefold()


@lru_cache(maxsize=50000)
def search_keys(text: str) -> tuple[str, str, str]:
    direct = normalize(text)
    if _CJK.search(text or ""):
        full = normalize("".join(lazy_pinyin(text)))
        initials = normalize("".join(lazy_pinyin(text, style=Style.FIRST_LETTER)))
    else:
        full = direct
        initials = direct
    return direct, full, initials


def _subsequence(needle: str, haystack: str) -> bool:
    iterator = iter(haystack)
    return all(char in iterator for char in needle)


def matches(text: str, query: str) -> bool:
    query = normalize(query)
    if not query:
        return True
    direct, full, initials = search_keys(text)
    if query in direct or query in full or query in initials:
        return True
    return _subsequence(query, full) or _subsequence(query, initials)
