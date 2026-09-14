"""Code-switching intelligence: modeling the natural bilingual mixture of
Kiswahili, English, and Sheng.

Calculates:
  P(English | contact, context)
  P(Kiswahili | contact, context)
  P(Sheng | contact, context)
  P(code-switch | contact, context)

Ensures ARIA generates natively code-switched text rather than translating
after the fact, preserving authentic Swahili contractions and colloquial rhythm.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)

# Common Kiswahili lexical anchors
_SWAHILI_VOCAB = frozenset({
    "habari", "asante", "sawa", "karibu", "pole", "ndiyo", "hapana", "tafadhali",
    "rafiki", "mambo", "poa", "nzuri", "bwana", "dada", "kaka", "leo", "kesho",
    "sasa", "naomba", "nini", "wapi", "vipi", "shida", "haraka", "tutaonana",
    "mwaya", "mwayaa", "mwayaaa", "shikamoo", "mungu", "mwema", "ubarikiwe",
    "kwakweli", "kabsa", "kbsa", "tyu", "ngj", "chuo", "ofcn", "nyumbn",
    "chakula", "kula", "kuku", "samaki", "parachichi", "wanga", "chai", "maji",
    "salama", "umeamka", "umeshafika", "hapo", "huku", "yangu", "yako", "wangu",
    "mzima", "jioni", "asubuhi", "mchana", "usiku", "muda", "mda", "bado",
    "ndio", "ivo", "kwenye", "hapa", "pale", "kwanza", "kwnz", "hata", "htaa",
    "binafsi", "maisha", "kazini", "ofisini", "shule", "mtihani", "mitihani",
    "maombi", "kufunga", "kusali", "sadaka", "zaka", "kanisani", "baba", "mama",
    "dogo", "lastborn", "firstborn", "kijana", "mtoto", "toto", "niko", "nipo", "tuko",
})

# Colloquial Sheng & Tanzanian street slang
_SHENG_VOCAB = frozenset({
    "buda", "jau", "michuzi", "mwangu", "kunitibafy", "jishaue", "mbuyu", "kibonge",
    "wanadata", "kudeka", "asali", "kupambana", "kuship", "kupiga", "stori",
    "kuwaka", "anazingua", "wanizingua", "kasheshe", "au", "sio", "au_sio",
    "kibishi", "ngombe", "doli", "viporo", "noma", "nomani", "kivule", "mzigo",
    "fiti", "fresh",
})

# Common English anchors
_ENGLISH_VOCAB = frozenset({
    "the", "and", "is", "in", "to", "for", "with", "that", "this", "you", "your",
    "are", "from", "have", "not", "but", "all", "what", "can", "will", "good",
    "morning", "evening", "night", "thanks", "thank", "please", "yes", "no",
    "check", "test", "office", "code", "work", "meeting", "system", "job",
    "startup", "application", "results", "exam", "course", "finance", "project",
    "brother", "sister", "friend", "best", "happy", "love", "fine", "ready",
})


@dataclass(frozen=True)
class CodeSwitchProfile:
    """Statistical language breakdown for a contact or context."""

    sample_size: int
    p_english: float
    p_swahili: float
    p_sheng: float
    p_code_switch: float  # fraction of messages containing both Swahili and English
    top_swahili_terms: list[tuple[str, int]] = field(default_factory=list)
    top_english_terms: list[tuple[str, int]] = field(default_factory=list)
    top_sheng_terms: list[tuple[str, int]] = field(default_factory=list)

    def prompt_guidance(self) -> str:
        """Produce actionable prompt instructions for language generation."""
        if self.sample_size < 5:
            return "Language: Natural Tanzanian Swahili/English conversational mix."

        lines = []
        if self.p_code_switch >= 0.25:
            lines.append(
                f"CODE-SWITCHING REQUIREMENT ({round(self.p_code_switch * 100)}% observed rate): "
                "Blend Tanzanian Swahili with English naturally in the same sentence or message. "
                "Do NOT write in stiff monolingual translation."
            )
        elif self.p_swahili >= 0.70:
            lines.append(
                f"PRIMARY LANGUAGE: Kiswahili ({round(self.p_swahili * 100)}% rate). "
                "Use occasional English loanwords where natural for tech, office, or academic terms."
            )
        elif self.p_english >= 0.70:
            lines.append(
                f"PRIMARY LANGUAGE: English ({round(self.p_english * 100)}% rate). "
                "Keep the tone clean and direct."
            )
        else:
            lines.append("LANGUAGE: Natural bilingual conversational tone.")

        if self.p_sheng >= 0.10:
            lines.append("SLANG: Friendly peer sheng/slang is permitted (e.g. 'buda', 'kaka', 'michuzi', 'jau').")

        return "\n".join(lines)


def analyze_code_switch(messages: list[str]) -> CodeSwitchProfile:
    """Analyze a collection of messages and derive exact language probabilities."""
    texts = [m.strip() for m in messages if m and m.strip()]
    if not texts:
        return CodeSwitchProfile(
            sample_size=0,
            p_english=0.5,
            p_swahili=0.5,
            p_sheng=0.0,
            p_code_switch=0.3,
        )

    swahili_count = 0
    english_count = 0
    sheng_count = 0
    mixed_count = 0

    swahili_terms: dict[str, int] = {}
    english_terms: dict[str, int] = {}
    sheng_terms: dict[str, int] = {}

    for text in texts:
        tokens = [w.lower() for w in _WORD.findall(text)]
        if not tokens:
            continue

        has_swahili = False
        has_english = False
        has_sheng = False

        for t in tokens:
            if t in _SHENG_VOCAB:
                has_sheng = True
                sheng_terms[t] = sheng_terms.get(t, 0) + 1
            if t in _SWAHILI_VOCAB:
                has_swahili = True
                swahili_terms[t] = swahili_terms.get(t, 0) + 1
            if t in _ENGLISH_VOCAB:
                has_english = True
                english_terms[t] = english_terms.get(t, 0) + 1

        if has_swahili:
            swahili_count += 1
        if has_english:
            english_count += 1
        if has_sheng:
            sheng_count += 1
        if has_swahili and has_english:
            mixed_count += 1

    n = len(texts)
    return CodeSwitchProfile(
        sample_size=n,
        p_english=round(english_count / n, 3),
        p_swahili=round(swahili_count / n, 3),
        p_sheng=round(sheng_count / n, 3),
        p_code_switch=round(mixed_count / n, 3),
        top_swahili_terms=sorted(swahili_terms.items(), key=lambda kv: -kv[1])[:8],
        top_english_terms=sorted(english_terms.items(), key=lambda kv: -kv[1])[:8],
        top_sheng_terms=sorted(sheng_terms.items(), key=lambda kv: -kv[1])[:5],
    )
