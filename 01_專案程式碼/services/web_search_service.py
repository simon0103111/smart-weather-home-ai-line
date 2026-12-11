"""Lightweight zero-API-key live web search grounding for NKUST local LLM (Google News RSS + Wikipedia zh + Bing RSS)."""

from __future__ import annotations

import html as html_lib
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

import requests

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SmartWeatherHomeBot/2.0"

EXPLICIT_SEARCH_TRIGGERS = (
    "上網查",
    "網路查",
    "聯網",
    "連網",
    "幫我查",
    "幫我找",
    "查一下",
    "搜尋",
    "搜索",
    "google",
    "估狗",
)

LIVE_INFO_TRIGGERS = (
    "最新",
    "新聞",
    "頭條",
    "最近",
    "剛剛",
    "現在",
    "今天幾號",
    "今年",
    "2025",
    "2026",
    "2027",
    "匯率",
    "股價",
    "股市",
    "台股",
    "油價",
    "票價",
    "連假",
    "國定假日",
    "電影",
    "上映",
    "演唱會",
    "比分",
    "戰績",
    "排名",
    "颱風",
    "地震",
    "停班停課",
    "放假",
    "誰是",
    "是什麼",
    "哪裡有",
    "推薦",
    "高鐵",
    "台鐵",
    "捷運",
    "官網",
    "價格",
    "多少錢",
)

SELF_CHAT_EXCLUSIONS = ("自我介紹", "你是誰", "你能做什麼", "你能幫我", "你可以做什麼", "你可以幫我")


def _strip_tags(raw: str) -> str:
    txt = html_lib.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def _extract_tokens(query: str) -> list[str]:
    cleaned = re.sub(
        r"(?:請問|幫我|請幫我|上網查|網路查|查一下|搜尋|搜索|一下|看看|最近|最新|有沒有|什麼|怎麼|多少|嗎|呢|喔|啊|吧|\?|？|!|！|。|，|,)",
        " ",
        query or "",
        flags=re.IGNORECASE,
    )
    parts = [p.strip().lower() for p in re.split(r"\s+", cleaned) if len(p.strip()) >= 2]
    if not parts and cleaned.strip():
        parts = [cleaned.strip().lower()]
    return parts[:6]


def clean_search_query(text: str) -> str:
    q = (text or "").strip()
    q = re.sub(
        r"^(?:請問|幫我|請幫我|可以幫我|麻煩幫我)?(?:上網查|網路查|聯網查|連網查|查一下|搜尋|搜索|幫我查|幫我找|估狗|google)\s*(?:一下|看看)?",
        "",
        q,
        flags=re.IGNORECASE,
    )
    q = q.strip(" ：:，,。！？!?")
    return q or (text or "").strip()


def needs_web_search(text: str) -> tuple[bool, str]:
    """Decide whether a general chat prompt benefits from live internet search."""
    msg = (text or "").strip()
    if not msg or len(msg) < 2:
        return False, ""
    low = msg.lower()
    if any(k in low for k in EXPLICIT_SEARCH_TRIGGERS):
        return True, clean_search_query(msg)
    if any(k in msg for k in SELF_CHAT_EXCLUSIONS):
        return False, ""
    if any(k in low for k in LIVE_INFO_TRIGGERS):
        return True, clean_search_query(msg)
    return False, ""


class WebSearchService:
    """Zero-key web search aggregator giving the local school LLM real-time internet access."""

    def __init__(self, timeout: float = 4.5) -> None:
        self.timeout = timeout

    def _search_google_news(self, query: str, limit: int = 3) -> list[dict[str, str]]:
        url = (
            "https://news.google.com/rss/search?"
            f"q={urllib.parse.quote(query)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        )
        results: list[dict[str, str]] = []
        try:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:limit]:
                title = _strip_tags(item.findtext("title") or "")
                pub_date = _strip_tags(item.findtext("pubDate") or "")
                desc = _strip_tags(item.findtext("description") or "")
                link = (item.findtext("link") or "").strip()
                if not title:
                    continue
                snippet = desc if (desc and desc != title) else title
                if pub_date:
                    snippet = f"[{pub_date[:16]}] {snippet}"
                results.append(
                    {
                        "title": title[:110],
                        "snippet": snippet[:220],
                        "url": link,
                        "source": "Google新聞",
                    }
                )
        except Exception:
            return []
        return results

    def _search_wikipedia_zh(self, query: str, tokens: list[str], limit: int = 2) -> list[dict[str, str]]:
        url = "https://zh.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "format": "json",
            "srlimit": 4,
            "utf8": 1,
        }
        results: list[dict[str, str]] = []
        try:
            resp = requests.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                return []
            hits = resp.json().get("query", {}).get("search", [])
            for h in hits:
                title = str(h.get("title") or "").strip()
                snippet = _strip_tags(str(h.get("snippet") or ""))
                if not title:
                    continue
                haystack = f"{title} {snippet}".lower()
                if tokens and not any(tok in haystack for tok in tokens):
                    continue
                results.append(
                    {
                        "title": f"{title} - 維基百科",
                        "snippet": snippet[:220] or title,
                        "url": f"https://zh.wikipedia.org/wiki/{urllib.parse.quote(title)}",
                        "source": "維基百科",
                    }
                )
                if len(results) >= limit:
                    break
        except Exception:
            return []
        return results

    def _search_bing_rss(self, query: str, tokens: list[str], limit: int = 3) -> list[dict[str, str]]:
        url = (
            "https://www.bing.com/search?format=rss&setlang=zh-Hant&mkt=zh-TW&q="
            + urllib.parse.quote(query)
        )
        results: list[dict[str, str]] = []
        try:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:8]:
                title = _strip_tags(item.findtext("title") or "")
                desc = _strip_tags(item.findtext("description") or "")
                link = (item.findtext("link") or "").strip()
                if not title:
                    continue
                haystack = f"{title} {desc}".lower()
                # Filter out unrelated Bing RSS fallback results unless at least one query token overlaps
                if tokens and not any(tok in haystack for tok in tokens):
                    continue
                results.append(
                    {
                        "title": title[:110],
                        "snippet": (desc or title)[:220],
                        "url": link,
                        "source": "網路搜尋",
                    }
                )
                if len(results) >= limit:
                    break
        except Exception:
            return []
        return results

    def search(self, query: str, max_results: int = 4) -> list[dict[str, str]]:
        """Run lightweight multi-source web search (News + Wiki + filtered Bing RSS) with dedup."""
        q = clean_search_query(query)
        if not q:
            return []
        tokens = _extract_tokens(q)
        is_news_like = any(
            k in q for k in ("新聞", "最新", "最近", "今日", "今天", "股價", "匯率", "油價", "比分", "颱風", "地震", "停班", "上映", "演唱會")
        )

        combined: list[dict[str, str]] = []
        if is_news_like:
            combined.extend(self._search_google_news(q, limit=3))
            combined.extend(self._search_bing_rss(q, tokens, limit=2))
            if len(combined) < 2:
                combined.extend(self._search_wikipedia_zh(q, tokens, limit=2))
        else:
            combined.extend(self._search_bing_rss(q, tokens, limit=2))
            combined.extend(self._search_wikipedia_zh(q, tokens, limit=2))
            combined.extend(self._search_google_news(q, limit=2))

        deduped: list[dict[str, str]] = []
        seen_titles: set[str] = set()
        for item in combined:
            key = item["title"].strip().lower()
            if not key or key in seen_titles:
                continue
            seen_titles.add(key)
            deduped.append(item)
            if len(deduped) >= max_results:
                break
        return deduped
