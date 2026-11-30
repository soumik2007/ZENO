from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import httpx
from rapidfuzz import fuzz

logger = logging.getLogger("voice_pipeline")

import config
from config import DEFAULT_LOCALE, Settings
from schemas import InstalledApp, UiNode

_HIGH_STAKES_PARTS: list[str] = []
for _kw in config.HIGH_STAKES_KEYWORDS:
    if " " in _kw:
        _HIGH_STAKES_PARTS.append(r"\s+".join(re.escape(part) for part in _kw.split()))
    else:
        _HIGH_STAKES_PARTS.append(re.escape(_kw))

_HIGH_STAKES_REGEX = re.compile(r"\b(?:" + "|".join(_HIGH_STAKES_PARTS) + r")\b", re.IGNORECASE)

_COMMON_STOPWORDS = frozenset(
    {
        "the",
        "this",
        "that",
        "photo",
        "picture",
        "image",
        "message",
        "send",
        "open",
        "turn",
        "off",
        "on",
        "and",
        "then",
        "to",
        "in",
        "for",
        "please",
        "call",
        "dial",
        "pay",
        "delete",
        "remove",
        "buy",
        "order",
        "transfer",
        "uninstall",
        "scroll",
        "down",
        "up",
        "back",
        "tap",
        "click",
        "type",
        "pe",
        "par",
        "ko",
        "se",
        "ka",
        "ki",
        "ke",
        "aur",
        "phir",
        "wala",
        "wali",
        "bhej",
        "do",
        "kholo",
        "band",
        "chalu",
        "karo",
        "ei",
        "ta",
        "pathiye",
        "dao",
        "khulo",
    }
)

# Deterministic phrase/code-switch normalization rules preserving proper nouns and app names.
_PHRASE_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bengali photo send phrases
    (re.compile(r"\bei\s+photo\s+ta\s+pathiye\s+dao\b", re.IGNORECASE), "Send this photo"),
    (re.compile(r"\bphoto\s+ta\s+pathiye\s+dao\b", re.IGNORECASE), "Send this photo"),
    (re.compile(r"\bpathiye\s+dao\b", re.IGNORECASE), "send"),
    (re.compile(r"এই\s*ছবিটা\s*পাঠিয়ে\s*দাও"), "Send this photo"),
    (re.compile(r"ছবি\s*পাঠাও|ছবি\s*পাঠিয়ে\s*দাও", re.IGNORECASE), "Send photo"),
    (re.compile(r"यह\s*फोटो\s*भेज\s*दो"), "Send this photo"),
    (re.compile(r"फोटो\s*भेज\s*दो"), "Send this photo"),

    # Indic Script App Names
    (re.compile(r"হোয়াটসঅ্যাপ|হোয়াটসঅ্যাপ|व्हाट्सएप|व्हाट्सऐप|वाट्सएप|व्हॉट्सॲप|વોટ્સએપ|வாட்ஸ்அப்|వాట్సాప్|ವಾಟ್ಸಾಪ್|വാട്ട്സ്ആപ്പ്|വാട്സാപ്പ്|ਵਟਸਐਪ|ହ୍ୱାଟ୍ସଆପ୍|ହ୍ଵାଟ୍ସଆପ୍", re.IGNORECASE), "WhatsApp"),
    (re.compile(r"ইউটিউব|यूट्यूब|યુટ્યુબ|யூடியூப்|యూట్యూబ్|ಯೂಟ್ಯೂಬ್|യൂട്യൂബ്|ਯੂਟਿਊਬ|ୟୁଟ୍ୟୁବ୍", re.IGNORECASE), "YouTube"),
    (re.compile(r"গুগল\s*ফটোস?|গুগল\s*ছবি|गूगल\s*फ़ोटो|गूगल\s*फोटो", re.IGNORECASE), "Photos"),
    (re.compile(r"গুগল|गूगल|ગૂગલ|கூகிள்|గూగుల్|ಗೂಗಲ್|ഗൂഗിൾ|ਗੂਗਲ", re.IGNORECASE), "Google"),
    (re.compile(r"ক্যামেরা|कैमरा|કૅમેરા|கேமரா|కెమెరా|ಕ್ಯಾಮೆರಾ|ക്യാമറ|ਕੈਮਰਾ", re.IGNORECASE), "Camera"),
    (re.compile(r"সেটিংস|सेटिंग्स|સેટિંગ્સ|செட்டிங்ஸ்|సెట్టింగ్‌లు|ಸೆಟ್ಟಿಂಗ್‌ಗಳು|ക്രമീകരണങ്ങൾ|ਸੈਟਿੰਗਾਂ|ସେଟିଙ୍ଗ୍", re.IGNORECASE), "Settings"),
    (re.compile(r"ওয়াইফাই|ওয়াইফাই|वाईफ़ाई|वाईफाई|વાઇફાઇ|வைஃபை|వైఫై|ವೈಫೈ|വൈഫൈ|ਵਾਈ-ਫਾਈ", re.IGNORECASE), "Wi-Fi"),
    (re.compile(r"ইনস্টাগ্রাম|इंस्टाग्राम|இன்ஸ்டாகிராம்|ఇన్‌స్టాగ్రామ్", re.IGNORECASE), "Instagram"),

    # Indic Verbs -> English Standard Commands
    (re.compile(r"ওপেন\s*কর(?:ো|ুন)?|খোল(?:ো|ুন)?|চালু\s*কর(?:ো|ুন)?|খোলো|খুলুন|খোল|खोल(?:ो|िए|na)?|खोल\s*दो|ओपन\s*कर(?:ो| दो|िए)?|खोलो|खोलिए|उघडा|सुरू\s*करा|ખોલો|ચાલુ\s*કરો|திற(?:க்க)?|ஓபன்\s*பண்ணு|తెరువు|తెరవండి|ఓపెన్\s*చేయి|ತೆರೆಯಿರಿ|ಓಪನ್\s*ಮಾಡಿ|തുറക്കുക|ഓപ്പൺ\s*ചെയ്യുക|ਖੋਲ੍ਹੋ|ਓਪਨ\s*ਕਰੋ|ଖୋଲ", re.IGNORECASE), "open"),
    (re.compile(r"বন্ধ\s*কর(?:ো|ুন)?|অফ\s*কর(?:ো|ুন)?|बंद\s*कर(?:ो| दो|िए)?|ऑफ\s*कर(?:ो| दो|िए)?|बंद\s*करा|બંધ\s*કરો|மூடு|మూసివేయి|ಮುಚ್ಚಿ|അടയ്ക്കുക|ਬੰਦ\s*ਕਰੋ|ଅଫ\s*କର", re.IGNORECASE), "turn off"),
    (re.compile(r"অন\s*কর(?:ো|ুন)?|चालू\s*कर(?:ो| दो|िए)?|ऑन\s*कर(?:ो| दो|िए)?|सुरू\s*करा|இயக்கு|ప్రారంభించు|ಆನ್\s*ಮಾಡಿ|ഓൺ\s*ചെയ്യുക|ਚਾਲੂ\s*ਕਰੋ|ଅନ\s*କର", re.IGNORECASE), "turn on"),
    (re.compile(r"কল\s*কর(?:ো|ুন)?|ফোন\s*কর(?:ো|ুন)?|कॉल\s*कर(?:ो| दो|िए)?|फोन\s*कर(?:ो| दो|िए)?|कॉल\s*करा|કૉલ\s*કરો|அழை|కాల్\s*చేయి|ಕರೆ\s*ಮಾಡಿ|വിളിക്കുക|ਕਾਲ\s*ਕਰੋ", re.IGNORECASE), "call"),
    (re.compile(r"পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও|भेजो|भेज\s*दो|पाठवा|મોકલો|அனுப்பு(?:ங்கள்)?|పంపు|పంపండి|ಕಳುಹಿಸಿ|അയക്കുക|ਭੇਜੋ|ପଠାଅ", re.IGNORECASE), "send"),
    (re.compile(r"এবং|আর|তারপর|और|फिर|उसके\s*बाद", re.IGNORECASE), "and then"),

    # Hindi/Hinglish verbs & postpositions
    (re.compile(r"\bke\s+baad\b", re.IGNORECASE), "and then"),
    (re.compile(r"\buske\s+baad\b", re.IGNORECASE), "and then"),
    (re.compile(r"\bphir\b", re.IGNORECASE), "then"),
    (re.compile(r"\baur\b", re.IGNORECASE), "and"),
    (re.compile(r"\bband\s+karo\b", re.IGNORECASE), "turn off"),
    (re.compile(r"\bband\s+kar\s+do\b", re.IGNORECASE), "turn off"),
    (re.compile(r"\bbondho\s+koro\b", re.IGNORECASE), "turn off"),
    (re.compile(r"\bbondho\s+kor\b", re.IGNORECASE), "turn off"),
    (re.compile(r"\bchalu\s+karo\b", re.IGNORECASE), "turn on"),
    (re.compile(r"\bchalu\s+kor(?:o)?\b", re.IGNORECASE), "turn on"),
    (re.compile(r"\bon\s+karo\b", re.IGNORECASE), "turn on"),
    (re.compile(r"\boff\s+karo\b", re.IGNORECASE), "turn off"),
    (re.compile(r"\bkholo\b", re.IGNORECASE), "open"),
    (re.compile(r"\bkhol\s+do\b", re.IGNORECASE), "open"),
    (re.compile(r"\bopen\s+karo\b", re.IGNORECASE), "open"),
    (re.compile(r"\bopen\s+kor(?:o)?\b", re.IGNORECASE), "open"),
    (re.compile(r"\bupendra\b", re.IGNORECASE), "open"),
    (re.compile(r"\bopen\s+the\b", re.IGNORECASE), "open"),
    (re.compile(r"\bbhej\s+do\b", re.IGNORECASE), "send"),
    (re.compile(r"\bbhejo\b", re.IGNORECASE), "send"),
    (re.compile(r"\bpathao\b", re.IGNORECASE), "send"),
    (re.compile(r"\bpe\b", re.IGNORECASE), "on"),
    (re.compile(r"\bpar\b", re.IGNORECASE), "on"),
    (re.compile(r"\bko\b", re.IGNORECASE), "to"),
    (re.compile(r"\bwala\b", re.IGNORECASE), ""),
    (re.compile(r"\bwali\b", re.IGNORECASE), ""),
    (re.compile(r"\bwale\b", re.IGNORECASE), ""),
)


@dataclass(frozen=True)
class NormalizedTranscript:
    raw_text: str
    english_text: str
    locale: str
    translation_bypassed: bool
    preserved_proper_nouns: list[str]


@dataclass(frozen=True)
class NodeMatch:
    node: UiNode
    score: float


@dataclass(frozen=True)
class DisambiguationResult:
    options: list[str]
    prompt: str
    candidates: list[NodeMatch]


def _extract_app_labels(
    installed_apps: Sequence[InstalledApp | dict[str, Any] | str] | None,
) -> list[str]:
    labels: list[str] = []
    for item in installed_apps or []:
        if isinstance(item, InstalledApp):
            label = item.label.strip()
        elif isinstance(item, dict):
            label = str(item.get("label") or item.get("package") or "").strip()
        else:
            label = str(item).strip()
        if label:
            labels.append(label)
    return labels


def _extract_proper_nouns(raw_text: str, app_labels: Sequence[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    app_lower = {a.lower(): a for a in app_labels}
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-']*", raw_text)
    for idx, tok in enumerate(tokens):
        low = tok.lower()
        if low in app_lower:
            val = app_lower[low]
            if val.lower() not in seen:
                seen.add(val.lower())
                found.append(val)
            continue
        if low in _COMMON_STOPWORDS:
            continue
        if tok[0].isupper() and (idx > 0 or len(tok) > 1):
            if low not in seen:
                seen.add(low)
                found.append(tok)

    # Also capture descriptors right before "wala/wali" (e.g. "mandir wala photo")
    for m in re.finditer(r"\b([A-Za-z][A-Za-z0-9\-']*)\s+(?:wala|wali|wale)\b", raw_text, re.IGNORECASE):
        desc = m.group(1)
        if desc.lower() not in _COMMON_STOPWORDS and desc.lower() not in seen:
            seen.add(desc.lower())
            found.append(desc)

    return found


class VoicePipeline:
    """Speech gating, 23-locale lookups, normalization, rapidfuzz UI matching, and safety checks."""

    def __init__(
        self,
        settings: Settings | None = None,
        locales_path: Path | str | None = None,
    ) -> None:
        self.settings = settings or config.settings
        resolved_locales_path = Path(locales_path) if locales_path is not None else self.settings.locales_path
        payload = json.loads(resolved_locales_path.read_text(encoding="utf-8"))
        self._default_locale: str = str(payload.get("default_locale", DEFAULT_LOCALE))
        self._locales: dict[str, dict[str, Any]] = dict(payload.get("locales", {}))

    @property
    def default_locale(self) -> str:
        return self._default_locale

    @property
    def locales_payload(self) -> dict[str, Any]:
        return {"default_locale": self._default_locale, "locales": self._locales}

    def is_valid_locale(self, locale: str) -> bool:
        return locale in self._locales

    def get_locale_data(self, locale: str | None) -> dict[str, Any]:
        if locale and locale in self._locales:
            return self._locales[locale]
        return self._locales.get(self._default_locale, next(iter(self._locales.values()), {}))

    def get_string(self, locale: str | None, key: str, **kwargs: Any) -> str:
        loc_data = self.get_locale_data(locale)
        fallback_data = self._locales.get(self._default_locale, {})
        strings = loc_data.get("strings", {})
        fallback_strings = fallback_data.get("strings", {})
        template = str(strings.get(key) or fallback_strings.get(key) or key)
        if kwargs:
            try:
                return template.format(**kwargs)
            except (KeyError, ValueError, IndexError):
                return template
        return template

    def get_yes_no_words(self, locale: str | None) -> tuple[list[str], list[str]]:
        loc_data = self.get_locale_data(locale)
        yes_words = [str(w).strip() for w in loc_data.get("yes_words", []) if str(w).strip()]
        no_words = [str(w).strip() for w in loc_data.get("no_words", []) if str(w).strip()]
        if not yes_words:
            yes_words = list(self.get_locale_data(self._default_locale).get("yes_words", ["yes"]))
        if not no_words:
            no_words = list(self.get_locale_data(self._default_locale).get("no_words", ["no"]))
        return yes_words, no_words

    def parse_yes_no(self, text: str, locale: str | None = None) -> bool | None:
        cleaned = re.sub(r"[?!.,।]+", " ", text.strip().lower())
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return None

        # Imperative commands are action intents, not yes/no answers
        if re.match(r"^(?:tap|click|press|select|open|launch|start|type|enter|turn|switch|swipe|scroll)\b", cleaned):
            return None

        yes_words, no_words = self.get_yes_no_words(locale)
        en_yes, en_no = self.get_yes_no_words(self._default_locale)
        all_yes = {w.lower() for w in [*yes_words, *en_yes]}
        all_no = {w.lower() for w in [*no_words, *en_no]}

        tokens = cleaned.split()
        has_yes = cleaned in all_yes or any(tok in all_yes for tok in tokens)
        has_no = cleaned in all_no or any(tok in all_no for tok in tokens)

        if has_yes and not has_no:
            return True
        if has_no and not has_yes:
            return False
        return None

    def check_noise(
        self,
        duration_ms: int,
        confidence: float,
        locale: str = DEFAULT_LOCALE,
        text: str | None = None,
    ) -> tuple[bool, str | None]:
        if duration_ms < config.MIN_DURATION_MS or confidence < config.MIN_CONFIDENCE:
            return False, self.get_string(locale, "noise_rejected")
        if text is not None and not text.strip():
            return False, self.get_string(locale, "noise_rejected")
        return True, None

    def translate_to_english(self, text: str, source_locale: str) -> str:
        """Translates user speech from the selected source locale to English."""
        if not text.strip():
            return text
        src_lang = source_locale.split("-")[0].lower() if source_locale else "auto"
        if src_lang in ("en", ""):
            return text

        api_key = getattr(self.settings, "google_translate_api_key", "").strip()
        timeout = getattr(self.settings, "translation_timeout_seconds", 3.0)

        # 1. Official Google Cloud Translation API (v2) if API key is configured
        if api_key:
            try:
                url = "https://translation.googleapis.com/language/translate/v2"
                payload = {
                    "q": text,
                    "source": src_lang,
                    "target": "en",
                    "format": "text",
                }
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(url, json=payload, headers={"X-goog-api-key": api_key})
                    if resp.status_code == 200:
                        translations = resp.json().get("data", {}).get("translations", [])
                        if translations:
                            translated = translations[0].get("translatedText", "").strip()
                            if translated:
                                logger.info("[Google Translate API] '%s' (%s) -> '%s'", text, src_lang, translated)
                                return translated
            except Exception as exc:
                logger.warning("Google Cloud Translation API error: %s", exc)

        # 2. Public high-accuracy translation endpoint for all 22 Indian languages
        try:
            url = "https://api.mymemory.translated.net/get"
            params = {"q": text, "langpair": f"{src_lang}|en"}
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    res = data.get("responseData", {}).get("translatedText", "")
                    if res and not res.startswith("MYMEMORY WARNING"):
                        cleaned = res.strip()
                        logger.info("[Translation API] '%s' (%s) -> '%s'", text, src_lang, cleaned)
                        return cleaned
        except Exception as exc:
            logger.warning("Translation endpoint error: %s", exc)

        return text

    def normalize_transcript(
        self,
        raw_text: str,
        locale: str = DEFAULT_LOCALE,
        installed_apps: Sequence[InstalledApp | dict[str, Any] | str] | None = None,
    ) -> NormalizedTranscript:
        raw_clean = raw_text.strip()
        app_labels = _extract_app_labels(installed_apps)
        proper_nouns = _extract_proper_nouns(raw_clean, app_labels)

        # Never auto-detect; explicitly bypass translation for en-IN (default locale).
        if locale == DEFAULT_LOCALE or locale.lower() == "en-in":
            return NormalizedTranscript(
                raw_text=raw_clean,
                english_text=raw_clean,
                locale=locale,
                translation_bypassed=True,
                preserved_proper_nouns=proper_nouns,
            )

        # 1. Deterministic phrase & proper noun normalization
        normalized = raw_clean
        for pattern, replacement in _PHRASE_REPLACEMENTS:
            normalized = pattern.sub(replacement, normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()

        # 2. If native non-ASCII characters remain, translate from selected locale to English
        if re.search(r"[\u0600-\u06FF\u0900-\u0DFF]", normalized):
            translated = self.translate_to_english(raw_clean, locale)
            if translated and translated.strip() != raw_clean:
                normalized = translated.strip().rstrip(".?!")
                for pattern, replacement in _PHRASE_REPLACEMENTS:
                    normalized = pattern.sub(replacement, normalized)
                normalized = re.sub(r"\s+", " ", normalized).strip()

        # Reorder simple Hinglish patterns like "WhatsApp on Rahul to mandir photo send"
        # into cleaner English while preserving proper nouns verbatim.
        hinglish_send = re.match(
            r"^(?P<app>[A-Za-z0-9_.\-]+)\s+on\s+(?P<person>[A-Za-z][A-Za-z0-9'\- ]*?)\s+to\s+(?P<payload>.+?)\s+send$",
            normalized,
            re.IGNORECASE,
        )
        if hinglish_send:
            app = hinglish_send.group("app").strip()
            person = hinglish_send.group("person").strip()
            payload = hinglish_send.group("payload").strip()
            normalized = f"Send {payload} to {person} on {app}"
        else:
            # Handle "<Target> open" -> "open <Target>" and "<Setting> turn off" -> "turn off <Setting>"
            trailing_open = re.match(r"^(?P<target>.+?)\s+open$", normalized, re.IGNORECASE)
            if trailing_open and not normalized.lower().startswith("open "):
                normalized = f"open {trailing_open.group('target').strip()}"

            trailing_toggle = re.match(
                r"^(?P<target>.+?)\s+(?P<verb>turn\s+off|turn\s+on)$",
                normalized,
                re.IGNORECASE,
            )
            if trailing_toggle:
                normalized = f"{trailing_toggle.group('verb').lower()} {trailing_toggle.group('target').strip()}"

        return NormalizedTranscript(
            raw_text=raw_clean,
            english_text=normalized,
            locale=locale,
            translation_bypassed=False,
            preserved_proper_nouns=proper_nouns,
        )

    @staticmethod
    def _score_text(query: str, candidate: str) -> float:
        q = query.strip().lower()
        c = candidate.strip().lower()
        if not q or not c:
            return 0.0
        if q == c:
            return 100.0
        return float(fuzz.WRatio(q, c))

    def match_installed_app(
        self,
        query: str,
        installed_apps: Sequence[InstalledApp | dict[str, Any] | str],
        threshold: int = config.FUZZY_MATCH_THRESHOLD,
    ) -> tuple[str, str, float] | None:
        best: tuple[str, str, float] | None = None
        for item in installed_apps:
            if isinstance(item, InstalledApp):
                pkg, label = item.package.strip(), item.label.strip()
            elif isinstance(item, dict):
                pkg = str(item.get("package", "")).strip()
                label = str(item.get("label") or pkg).strip()
            else:
                pkg, label = "", str(item).strip()
            if not label:
                continue
            score = self._score_text(query, label)
            if score >= threshold and (best is None or score > best[2]):
                best = (pkg, label, score)
        return best

    def match_ui_nodes(
        self,
        query: str,
        ui_nodes: Sequence[UiNode | dict[str, Any]],
        threshold: int = config.FUZZY_MATCH_THRESHOLD,
        *,
        clickable_only: bool = False,
    ) -> list[NodeMatch]:
        matches: list[NodeMatch] = []
        for raw_node in ui_nodes:
            node = raw_node if isinstance(raw_node, UiNode) else UiNode.model_validate(raw_node)
            if clickable_only and not node.clickable:
                continue
            score = self._score_text(query, node.label)
            if score >= threshold:
                matches.append(NodeMatch(node=node, score=score))
        matches.sort(key=lambda m: (-m.score, m.node.id))
        return matches

    def detect_contact_disambiguation(
        self,
        target: str,
        ui_nodes: Sequence[UiNode | dict[str, Any]],
        locale: str = DEFAULT_LOCALE,
    ) -> DisambiguationResult | None:
        matches = self.match_ui_nodes(
            target,
            ui_nodes,
            threshold=config.FUZZY_MATCH_THRESHOLD,
            clickable_only=True,
        )
        if len(matches) < 2:
            return None

        target_lower = target.strip().lower()
        exact = [m for m in matches if m.node.label.strip().lower() == target_lower]
        if len(exact) == 1:
            return None

        top_score = matches[0].score
        tied = [m for m in matches if (top_score - m.score) <= config.CONTACT_TIE_DELTA]
        if len(tied) < 2:
            return None

        def _clean_name(lbl: str) -> str:
            first = lbl.split("·")[0].split("-")[0].split("\n")[0].strip()
            return re.sub(r"[\W_]+", " ", first).strip().lower()

        distinct_names: dict[str, NodeMatch] = {}
        for m in tied:
            cn = _clean_name(m.node.label)
            if cn and cn not in distinct_names:
                distinct_names[cn] = m

        if len(distinct_names) < 2:
            return None

        options = [m.node.label.split("·")[0].strip() for m in distinct_names.values()]
        prompt = self.get_string(locale, "disambiguate_template", options=" or ".join(options))
        return DisambiguationResult(options=options, prompt=prompt, candidates=list(distinct_names.values()))

    def is_high_stakes(self, label: str, action: str = "tap") -> bool:
        if action != "tap" or not label:
            return False
        return _HIGH_STAKES_REGEX.search(label) is not None
