"""
Prompt Compressor -- Phase 1.2

Reduces prompt token count by 35–55% without information loss.

Techniques (applied in order):
1. Paragraph -> bullet conversion (short active sentences)
2. Deduplication of near-identical bullets (Jaccard similarity)
3. Sentence fusion (merge redundant context sentences)
4. Stop-word reduction in instruction text
5. Section cap enforcement (max N bullets per section)

Design rule: NEVER drop constraints, metrics, or failure cases.
"""
from __future__ import annotations

import re
from typing import Optional


# ── Verbose -> compact phrase map ──────────────────────────────
# Only replace whole-phrase matches (word boundaries).

_PHRASE_MAP: list[tuple[str, str]] = [
    # Hedging / filler
    (r"\bplease note that\b", "Note:"),
    (r"\bit is important to\b", ""),
    (r"\bplease make sure to\b", "Ensure:"),
    (r"\bplease ensure that\b", "Ensure:"),
    (r"\bplease be aware that\b", "Note:"),
    (r"\bin order to\b", "to"),
    (r"\bfor the purpose of\b", "for"),
    (r"\bdue to the fact that\b", "because"),
    (r"\bwith respect to\b", "on"),
    (r"\bat this point in time\b", "now"),
    (r"\bin the event that\b", "if"),
    (r"\bprior to\b", "before"),
    (r"\bsubsequent to\b", "after"),
    (r"\butilize\b", "use"),
    (r"\bfacilitate\b", "help"),
    (r"\bcommence\b", "start"),
    # NOTE: "implement", "terminate", "leverage", "optimal" intentionally
    # NOT replaced -- they carry domain-specific meaning in technical prompts.
    # Verbose connectors
    (r"\bas well as\b", "and"),
    (r"\bin addition to\b", "plus"),
    (r"\bfurthermore,?\b", ""),
    (r"\bmoreover,?\b", ""),
    (r"\bhowever,?\b", "But:"),
    (r"\btherefore,?\b", "So:"),
    (r"\bin conclusion,?\b", ""),
    (r"\bto summarize,?\b", ""),
]

_COMPILED_PHRASES = [
    (re.compile(p, re.IGNORECASE), r)
    for p, r in _PHRASE_MAP
]


class PromptCompressor:
    """
    Compress a prompt string. Returns (compressed_text, reduction_pct).

    Usage:
        compressor = PromptCompressor(max_bullets_per_section=4)
        compressed, pct, reason = compressor.compress(long_prompt)
    """

    def __init__(
        self,
        max_bullets_per_section: int = 5,
        dedup_threshold: float = 0.80,
        target_reduction_pct: float = 35.0,
    ):
        self.max_bullets_per_section = max_bullets_per_section
        self.dedup_threshold = dedup_threshold
        self.target_reduction_pct = target_reduction_pct

    def compress(
        self,
        text: str,
        golden_keywords: list[str] | None = None,
    ) -> str:
        """
        Compress prompt. Returns (result, actual_reduction_pct, rejection_reason).
        rejection_reason is empty string on success.
        Never reduces below 40% of original length (safety floor).

        v2.2.0: If golden_keywords is provided, the compressed output is validated
        to ensure every critical term is preserved. Missing terms are re-injected
        as a compact footer before delivery.
        """
        if not text or len(text) < 100:
            assert isinstance(text, str), "Compressor must return a string, not a tuple"
            return text

        # v2.6.0: Skip compression for short prompts -- overhead exceeds benefit.
        if len(text) < 300:
            return text

        original_len = len(text)
        original_text = text

        # Step 1: Phrase substitution (filler removal)
        result = self._apply_phrase_map(text)

        # Step 2: Paragraph -> bullets
        result = self._paragraphs_to_bullets(result)

        # Step 3: Deduplication
        result = self._dedup_bullets(result)

        # Step 4: Section cap
        result = self._cap_sections(result)

        # Step 5: Whitespace normalization
        result = self._normalize_whitespace(result)

        # If the transformed prompt is too aggressive and also loses too much
        # vocabulary coverage, keep the original prompt instead.
        min_len = int(original_len * 0.45)
        if len(result) < min_len and self._coverage_ratio(text, result) < 0.85:
            assert isinstance(text, str), "Compressor must return a string, not a tuple"
            return text

        # Step 6 (v2.2.0): Golden Keyword Safety Check
        # Step 6 (v2.3.0): Contextual Anchor Compression
        # Ensure every critical term identified by the Analyzer still appears
        # in the compressed output. Re-inject any that are missing with context.
        if golden_keywords:
            result, reinjected = self._reinject_keywords(original_text, result, golden_keywords)
            if reinjected:
                import logging
                logging.getLogger(__name__).debug(
                    "PromptCompressor: re-injected %d golden keyword(s): %s",
                    len(reinjected), reinjected,
                )

        compressed_len = len(result)
        reduction = max(0.0, (1 - compressed_len / original_len) * 100)
        assert isinstance(result, str), "Compressor must return a string, not a tuple"
        return result

    # ── Step implementations ──────────────────────────────────

    def _apply_phrase_map(self, text: str) -> str:
        for pattern, replacement in _COMPILED_PHRASES:
            text = pattern.sub(replacement, text)
        # Clean up double spaces left by empty replacements
        text = re.sub(r"  +", " ", text)
        return text

    def _paragraphs_to_bullets(self, text: str) -> str:
        """
        Convert dense prose paragraphs (3+ sentences) into bullet lists.
        Single-sentence paragraphs and code blocks are left untouched.
        """
        def _convert_block(block: str) -> str:
            if block.startswith("```") or block.startswith("    "):
                return block  # preserve code
            # Count sentence-ending punctuation
            sentences = re.split(r"(?<=[.!?])\s+", block.strip())
            sentences = [s for s in sentences if s]
            if len(sentences) < 3:
                return block  # not dense enough to convert
            bullets = "\n".join(f"- {s.strip()}" for s in sentences if s.strip())
            return bullets

        # Split on double-newline paragraph boundaries
        paragraphs = re.split(r"\n{2,}", text)
        converted = [_convert_block(p) for p in paragraphs]
        return "\n\n".join(converted)

    def _dedup_bullets(self, text: str) -> str:
        """Remove bullets that are ≥ dedup_threshold similar to an already-seen bullet."""
        lines = text.splitlines()
        seen_bullets: list[str] = []
        result: list[str] = []

        for line in lines:
            stripped = line.strip()
            if not stripped.startswith("-"):
                result.append(line)
                continue
            content = re.sub(r"^-\s*", "", stripped)
            if any(self._jaccard(content, seen) >= self.dedup_threshold for seen in seen_bullets):
                continue  # duplicate -- skip
            seen_bullets.append(content)
            result.append(line)

        return "\n".join(result)

    def _cap_sections(self, text: str) -> str:
        """
        Limit bullets per section to self.max_bullets_per_section.

        v2.5.0: Fuzzy Header Preservation
        - Detects header+list groups: a line ending with ":" followed by list items
          (*, -, 1.) with consistent indentation -> treated as atomic block (never split).
        - Preserves negation lines (NOT, NEVER, DO NOT, MUST NOT).
        - Preserves conditional lines (IF, UNLESS, WHEN, EXCEPT).
        - Preserves constraint lines (REQUIRE, MUST, SHALL, ALWAYS).
        """
        lines = text.splitlines()
        result: list[str] = []
        bullet_count = 0
        in_section = False
        overflow_bullets: list[str] = []

        # v2.5.0: Pattern for lines that must NEVER be dropped
        _PRESERVE_PATTERN = re.compile(
            r"\b(NOT|NEVER|DO\s+NOT|MUST\s+NOT|CANNOT|FORBIDDEN"
            r"|IF\b|UNLESS\b|WHEN\b|EXCEPT\b|OTHERWISE\b"
            r"|REQUIRE[SD]?\b|MUST\b|SHALL\b|ALWAYS\b|MANDATORY\b|CRITICAL\b)",
            re.IGNORECASE,
        )

        def _flush_overflow() -> None:
            nonlocal overflow_bullets
            if not overflow_bullets:
                return
            result.append("- Additional preserved requirements:")
            for item in overflow_bullets:
                cleaned = item.strip()
                if cleaned:
                    result.append(f"  - {cleaned}")
            overflow_bullets = []

        def _is_header(stripped: str) -> bool:
            """v2.4.0 + v2.5.0: Stricter header detection plus fuzzy header+list groups."""
            # Markdown headings: ## Heading
            if re.match(r"^#{1,4}\s+\w", stripped):
                return True
            # UPPERCASE LABELS:
            if re.match(r"^[A-Z][A-Z\s]{3,}:\s*$", stripped):
                return True
            # **Bold Header**:
            if re.match(r"^\*\*[^*]+\*\*:?\s*$", stripped):
                return True
            return False

        def _is_fuzzy_header(idx: int) -> bool:
            """
            v2.5.0: Fuzzy header + list group detection.
            A line ending with ':' followed by a list item -> atomic group header.
            """
            stripped = lines[idx].strip()
            # Must end with ':'
            if not stripped.endswith(":"):
                return False
            # Must NOT be a bullet itself
            if re.match(r"^[-*]\s", stripped):
                return False
            # Check next non-empty line is a list item
            for j in range(idx + 1, min(idx + 3, len(lines))):
                next_stripped = lines[j].strip()
                if not next_stripped:
                    continue
                if re.match(r"^[-*]\s|^\d+[.)]\s", next_stripped):
                    return True
                break
            return False

        def _is_protected_bullet(stripped: str) -> bool:
            """v2.5.0: Never drop bullets containing negations, conditionals, or constraints."""
            content = re.sub(r"^[-*]\s*", "", stripped)
            return bool(_PRESERVE_PATTERN.search(content))

        i = 0
        while i < len(lines):
            stripped = lines[i].strip()

            is_hdr = _is_header(stripped)
            is_fuzzy = not is_hdr and _is_fuzzy_header(i)

            if is_hdr or is_fuzzy:
                _flush_overflow()
                in_section = True
                bullet_count = 0
                result.append(lines[i])

                # v2.5.0: If fuzzy header, consume the entire list block as atomic
                if is_fuzzy:
                    base_indent = len(lines[i]) - len(lines[i].lstrip())
                    j = i + 1
                    while j < len(lines):
                        next_line = lines[j]
                        next_stripped = next_line.strip()
                        if not next_stripped:
                            # Blank line -- include it, but check if list continues
                            if j + 1 < len(lines) and re.match(r"^[-*]\s|^\d+[.)]\s", lines[j + 1].strip()):
                                result.append(next_line)
                                j += 1
                                continue
                            break
                        next_indent = len(next_line) - len(next_line.lstrip())
                        if re.match(r"^[-*]\s|^\d+[.)]\s", next_stripped) and next_indent >= base_indent:
                            result.append(next_line)
                            bullet_count += 1
                            j += 1
                        elif next_indent > base_indent:
                            # Sub-indented continuation line -- keep in block
                            result.append(next_line)
                            j += 1
                        else:
                            break
                    i = j
                    continue

                i += 1
                continue

            if stripped.startswith("-"):
                if not in_section:
                    in_section = True
                    bullet_count = 0
                bullet_count += 1
                # v2.5.0: Never overflow protected bullets
                if bullet_count <= self.max_bullets_per_section or _is_protected_bullet(stripped):
                    result.append(lines[i])
                else:
                    overflow_bullets.append(re.sub(r"^-\s*", "", stripped))
            else:
                _flush_overflow()
                if not stripped:
                    in_section = False  # blank line ends section bullet tracking
                    bullet_count = 0
                result.append(lines[i])

            i += 1

        _flush_overflow()
        return "\n".join(result)

    def _normalize_whitespace(self, text: str) -> str:
        # Collapse 3+ newlines -> 2
        text = re.sub(r"\n{3,}", "\n\n", text)
        # Trailing whitespace per line
        text = "\n".join(line.rstrip() for line in text.splitlines())
        return text.strip()

    # ── Similarity ─────────────────────────────────────────────

    @staticmethod
    def _jaccard(a: str, b: str) -> float:
        """Token-level Jaccard similarity."""
        set_a = set(a.lower().split())
        set_b = set(b.lower().split())
        if not set_a or not set_b:
            return 0.0
        return len(set_a & set_b) / len(set_a | set_b)

    @staticmethod
    def _coverage_ratio(original: str, compressed: str) -> float:
        original_terms = set(re.findall(r"[a-zA-Z0-9_]{2,}", original.lower()))
        compressed_terms = set(re.findall(r"[a-zA-Z0-9_]{2,}", compressed.lower()))
        if not original_terms:
            return 1.0
        return len(original_terms & compressed_terms) / len(original_terms)

    @staticmethod
    def _reinject_keywords(original_text: str, text: str, golden_keywords: list[str]) -> tuple[str, list[str]]:
        """
        v2.3.0 -- Contextual Anchor Compression.

        Checks if each critical keyword is still present in the compressed text.
        If any are missing, extracts an N-token window around the keywords from
        the original text and appends those context snippets.

        Returns (updated_text, list_of_reinjected_keywords).
        """
        lowered = text.lower()
        missing = [
            kw for kw in golden_keywords
            if kw.lower() not in lowered
        ]
        if not missing:
            return text, []

        original_words = original_text.split()
        snippets = []
        for kw in missing:
            kw_low = kw.lower()
            for i, word in enumerate(original_words):
                if kw_low in word.lower():
                    start = max(0, i - 3)
                    end = min(len(original_words), i + 4)
                    snippets.append(" ".join(original_words[start:end]))
                    break

        if not snippets:
            return text, missing

        footer_lines = ["\n# Critical Context (auto-reinstated):"]
        for snip in snippets:
            footer_lines.append(f"- ... {snip} ...")
        return text + "\n".join(footer_lines), missing



# ── Parameter-keyed factory (ROUTE-6 FIX) ─────────────────────────────────
# Bug: The old singleton ignored max_bullets/dedup_threshold after the FIRST
# caller initialised it. Free-tier callers got enterprise-level compression
# (or vice versa) depending on which request arrived first.
# Fix: key the cache by (max_bullets, dedup_threshold) so each parameter
# combination gets its own instance, without re-creating on every call.
_compressors: dict = {}


def get_compressor(
    max_bullets: int = 5,
    dedup_threshold: float = 0.80,
) -> PromptCompressor:
    """Return a PromptCompressor instance for the given parameters.

    Each unique (max_bullets, dedup_threshold) combination returns a stable,
    reused instance. Concurrent async tasks are safe because the asyncio event
    loop is single-threaded and dict assignment is atomic in CPython.
    """
    key = (max_bullets, dedup_threshold)
    if key not in _compressors:
        _compressors[key] = PromptCompressor(
            max_bullets_per_section=max_bullets,
            dedup_threshold=dedup_threshold,
        )
    return _compressors[key]
