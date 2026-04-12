from __future__ import annotations

import random
import re
import unicodedata
from pathlib import Path
from typing import Iterable, List

DEFAULT_WEBSITES = [
    "https://u.today/",
    "https://blockchainreporter.net/",
    "https://coindesk.com/",
    "https://cointelegraph.com/",
    "https://decrypt.co/",
]

DEFAULT_SEARCH_TERMS = [
    "latest crypto news",
    "bitcoin price today",
    "ethereum updates",
    "crypto market trends",
    "blockchain technology explained",
]


def _load_lines_from_file(path: Path, defaults: Iterable[str], logger=None) -> List[str]:
    """
    Load non-empty, non-comment lines from a file.
    - If missing or empty, write defaults and return them.
    - Never raises; always returns a list (possibly defaults).
    """
    defaults_list = list(defaults)
    try:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_format_lines(defaults_list), encoding="utf-8")
            msg = f"Created {path.name} with {len(defaults_list)} default entries"
            print(msg)
            if logger:
                logger.info(msg)
        content = path.read_text(encoding="utf-8")
    except Exception as exc:
        msg = f"Failed reading {path} ({exc}); using defaults"
        print(msg)
        if logger:
            logger.warning(msg)
        return list(defaults)

    lines = _filter_lines(content.splitlines())
    if not lines:
        try:
            path.write_text(_format_lines(defaults_list), encoding="utf-8")
        except Exception:
            pass
        lines = defaults_list
    msg = f"Loaded {len(lines)} entries from {path.name}"
    print(msg)
    if logger:
        logger.info(msg)
    return lines


def _get_random_website(logger=None) -> str:
    base = Path(__file__).resolve().parent
    websites_path = base / "websites.txt"
    websites = _load_lines_from_file(websites_path, DEFAULT_WEBSITES, logger)
    choice = random.choice(websites) if websites else random.choice(DEFAULT_WEBSITES)
    msg = f"Using random website: {choice}"
    print(msg)
    if logger:
        logger.info(msg)
    return choice


def _get_random_search_term(logger=None) -> str:
    base = Path(__file__).resolve().parent
    terms_path = base / "search-terms.txt"
    terms = _load_lines_from_file(terms_path, DEFAULT_SEARCH_TERMS, logger)
    normalized_terms = [_normalize_search_text(t) for t in terms]
    normalized_terms = [t for t in normalized_terms if t]
    if not normalized_terms:
        normalized_terms = [_normalize_search_text(t) for t in DEFAULT_SEARCH_TERMS]
        normalized_terms = [t for t in normalized_terms if t]
    choice = random.choice(normalized_terms) if normalized_terms else "latest crypto news"
    msg = f"Using random search: {choice}"
    print(msg)
    if logger:
        logger.info(msg)
    return choice


def _filter_lines(lines: Iterable[str]) -> List[str]:
    cleaned = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cleaned.append(stripped)
    return cleaned


def _format_lines(lines: Iterable[str]) -> str:
    return "\n".join(lines) + "\n"


def _normalize_search_text(text: str) -> str:
    if text is None:
        return ""

    text = text.replace("\ufeff", " ")
    cleaned = []
    for ch in text:
        category = unicodedata.category(ch)
        if category in {"Cf", "Cc"}:
            continue
        cleaned.append(ch)

    normalized = "".join(cleaned).replace("\u00a0", " ")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized
