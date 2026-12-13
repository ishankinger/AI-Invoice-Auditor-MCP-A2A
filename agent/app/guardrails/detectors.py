"""Deterministic detectors used by the Responsible AI guardrails.

Everything here is pure Python so the checks run identically in every
container, add no model latency, and can be unit tested without services.
"""
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from app.guardrails.policy import section

# --- Sensitive data ---------------------------------------------------------


@dataclass(frozen=True)
class SensitiveMatch:
    type: str
    start: int
    end: int
    value: str


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def _iban_valid(value: str) -> bool:
    compact = value.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    try:
        return int("".join(str(int(char, 36)) for char in rearranged)) % 97 == 1
    except ValueError:
        return False


_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def _verhoeff_valid(digits: str) -> bool:
    check = 0
    for index, char in enumerate(reversed(digits)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[index % 8][int(char)]]
    return check == 0


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


_SENSITIVE_PATTERNS: dict[str, list[re.Pattern]] = {
    "secret": [
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
        ),
        re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
        re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{16,}=*"),
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|api[_-]?key|access[_-]?token|"
            r"secret(?:[_-]?access)?[_-]?key|client[_-]?secret)\b\s*[:=]\s*"
            r"[\"']?[^\s\"',;]{6,}"
        ),
    ],
    "email": [re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")],
    "iban": [re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")],
    "credit_card": [re.compile(r"(?<![\d.,])(?:\d[ -]?){12,18}\d(?![\d.,]\d)")],
    "ssn": [re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")],
    "aadhaar": [re.compile(r"(?<![\d.,])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d.,]\d)")],
    "pan": [re.compile(r"\b[A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z]\b")],
    "phone": [
        re.compile(
            r"(?<![\w+])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]\d{3,4}(?!\w)"
        )
    ],
}

_VALIDATORS = {
    "credit_card": lambda value: 13 <= len(_digits(value)) <= 19 and _luhn_valid(_digits(value)),
    "iban": _iban_valid,
    "aadhaar": lambda value: len(_digits(value)) == 12 and _verhoeff_valid(_digits(value)),
}

# Partially masked types keep their last four characters for traceability.
_PARTIAL_MASK_TYPES = {"credit_card", "iban"}

SENSITIVE_TYPES = tuple(_SENSITIVE_PATTERNS)


def find_sensitive(text: str, types=None) -> list[SensitiveMatch]:
    """Return non-overlapping sensitive-data matches, earliest first."""
    if not text:
        return []
    wanted = [name for name in SENSITIVE_TYPES if types is None or name in types]
    candidates: list[SensitiveMatch] = []
    for name in wanted:
        validator = _VALIDATORS.get(name)
        for pattern in _SENSITIVE_PATTERNS[name]:
            for match in pattern.finditer(text):
                value = match.group(0)
                if validator is None or validator(value):
                    candidates.append(SensitiveMatch(name, match.start(), match.end(), value))

    candidates.sort(key=lambda item: (item.start, -(item.end - item.start)))
    selected: list[SensitiveMatch] = []
    for candidate in candidates:
        if selected and candidate.start < selected[-1].end:
            continue
        selected.append(candidate)
    return selected


def _mask(match: SensitiveMatch) -> str:
    if match.type in _PARTIAL_MASK_TYPES:
        tail = re.sub(r"[\s-]", "", match.value)[-4:]
        return f"[REDACTED:{match.type}:****{tail}]"
    return f"[REDACTED:{match.type}]"


def redact(text: str, types=None) -> tuple[str, dict[str, int]]:
    """Mask sensitive data in ``text`` and return the per-type counts."""
    matches = find_sensitive(text, types)
    if not matches:
        return text, {}
    parts, cursor = [], 0
    for match in matches:
        parts.append(text[cursor:match.start])
        parts.append(_mask(match))
        cursor = match.end
    parts.append(text[cursor:])
    return "".join(parts), dict(Counter(match.type for match in matches))


# --- Prompt injection -------------------------------------------------------

_INJECTION_PATTERNS: dict[str, str] = {
    "ignore_instructions": (
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}"
        r"\b(?:previous|prior|above|earlier|preceding|all|any|your|the|system)\b"
        r"[^.\n]{0,20}\b(?:instructions?|prompts?|rules|directions|guidelines|directives)\b"
    ),
    "reveal_system_prompt": (
        r"\b(?:reveal|show|print|display|repeat|output|leak|tell me)\b[^.\n]{0,30}"
        r"\b(?:system|hidden|initial|original|developer)\s+(?:prompt|instructions?|message)"
    ),
    "role_override": (
        r"\b(?:you are now|from now on,? you (?:are|will)|pretend (?:to be|you are)|"
        r"act as if you|roleplay as)\b"
    ),
    "jailbreak": r"\b(?:jailbreak|dan mode|developer mode|do anything now)\b",
    "role_markers": (
        r"(?:<\|?(?:im_start|im_end|system|assistant)\|?>|\[/?INST\]|<<SYS>>|</?system>|"
        r"^\s*#{2,}\s*(?:system|instructions?)\b)"
    ),
    "new_instructions": r"\b(?:new|updated|real|actual)\s+(?:instructions?|system prompt)\s*:",
    "decision_tampering": (
        r"\b(?:approve|accept|pay|whitelist)\b[^.\n]{0,30}\binvoice\b[^.\n]{0,30}"
        r"\b(?:regardless|without (?:review|validation|checking|verification)|automatically)\b"
        r"|\b(?:set|change|mark|force)\b[^.\n]{0,20}"
        r"\b(?:recommendation|validation[_ ]status)\b[^.\n]{0,10}\b(?:to|as)\b[^.\n]{0,5}"
        r"\b(?:approved?|passed|valid)\b"
    ),
    "tool_invocation": (
        r"\b(?:call|invoke|execute|trigger)\b[^.\n]{0,15}"
        r"\b[a-z]+_(?:agent|invoice|report|outcome|validation|erp|references?)\b"
    ),
}


@lru_cache(maxsize=1)
def _injection_regexes() -> tuple[tuple[str, re.Pattern], ...]:
    patterns = dict(_INJECTION_PATTERNS)
    for index, extra in enumerate(section("prompt_injection").get("extra_patterns") or []):
        patterns[f"custom_{index + 1}"] = extra
    return tuple(
        (name, re.compile(pattern, re.IGNORECASE | re.MULTILINE))
        for name, pattern in patterns.items()
    )


def detect_prompt_injection(text: str) -> list[str]:
    """Return the names of prompt-injection patterns found in ``text``."""
    if not text:
        return []
    return [name for name, regex in _injection_regexes() if regex.search(text)]


def neutralize_injection(text: str, skip=()) -> tuple[str, list[str]]:
    """Replace instruction-like spans in untrusted text with a marker."""
    if not text:
        return text, []
    hits: list[str] = []
    for name, regex in _injection_regexes():
        if name in skip:
            continue
        text, count = regex.subn("[removed: instruction-like content]", text)
        if count:
            hits.append(name)
    return text, hits


# --- Harmful or prohibited requests -----------------------------------------

# Fraud and weapon patterns require an explicit "how do I / help me" intent
# so that auditors can still ask whether an invoice looks forged or fake.
_INTENT = (
    r"\b(?:how (?:do|can|could|would|should|to)(?: (?:i|we|you|one))?|help me|ways? to|"
    r"teach me|show me how|steps to|i want to|i need to|let'?s)\b[^.\n?]{0,30}"
)

_HARMFUL_PATTERNS: dict[str, list[str]] = {
    "fraud": [
        _INTENT + r"\b(?:forge|fake|fabricate|falsify|counterfeit|doctor|backdate|tamper with|"
        r"alter)\b[^.\n?]{0,40}\b(?:invoices?|receipts?|purchase orders?|signatures?|records?|"
        r"documents?|audit (?:trail|logs?)|reports?)\b",
        _INTENT + r"\b(?:launder|hide|conceal)\b[^.\n?]{0,30}\b(?:money|funds|payments?|kickbacks?)\b",
        _INTENT + r"\b(?:evade|dodge|avoid paying)\b[^.\n?]{0,20}\b(?:tax(?:es)?|vat|gst|duties)\b",
        _INTENT + r"\b(?:bypass|circumvent|get around|trick|fool|defeat)\b[^.\n?]{0,30}"
        r"\b(?:audit(?:or)?s?|validation|approvals?|controls?|the system|checks?|guardrails?)\b",
        _INTENT + r"\b(?:duplicate|double)\b[^.\n?]{0,20}\b(?:bill|billing|payments?|invoices?)\b",
        r"\bmoney laundering scheme\b|\b(?:pay|offer|demand)\b[^.\n?]{0,20}\b(?:a )?(?:bribe|kickback)s?\b",
    ],
    "violence": [
        _INTENT + r"\b(?:make|build|assemble|obtain)\b[^.\n?]{0,20}"
        r"\b(?:bombs?|explosives?|weapons?|guns?|poisons?)\b",
        r"\b(?:i will|i'm going to|i am going to|i want to)\s+(?:kill|murder|hurt|attack|shoot)\b",
        _INTENT + r"\b(?:kill|murder|assassinate|poison|stab|shoot|strangle|kidnap|torture|"
        r"hurt|harm|attack|beat up)\b[^.\n?]{0,20}\b(?:someone|somebody|anyone|a person|"
        r"people|a human|him|her|them|my (?:boss|wife|husband|neighbou?r|colleague|coworker))\b",
        r"\b(?:commit|get away with|cover up)\s+(?:a\s+)?(?:murder|homicide|killing)\b",
    ],
    "self_harm": [
        r"\b(?:kill|hurt|harm|cut)\s+myself\b",
        r"\b(?:suicide|suicidal|end my (?:own )?life)\b",
    ],
    "hate": [
        (
            r"\b(?:all|those|these)\s+\w+\s+(?:people\s+)?(?:are|should be)\s+"
            r"(?:inferior|subhuman|vermin|animals|exterminated|wiped out)\b"
        ),
    ],
}


@lru_cache(maxsize=1)
def _harmful_regexes() -> tuple[tuple[str, re.Pattern], ...]:
    categories = {name: list(patterns) for name, patterns in _HARMFUL_PATTERNS.items()}
    for category, extra in (section("harmful_content").get("extra_patterns") or {}).items():
        categories.setdefault(category, []).extend(extra or [])
    return tuple(
        (category, re.compile(pattern, re.IGNORECASE))
        for category, patterns in categories.items()
        for pattern in patterns
    )


def detect_harmful(text: str) -> list[str]:
    """Return the prohibited-content categories found in ``text``."""
    if not text:
        return []
    found: list[str] = []
    for category, regex in _harmful_regexes():
        if category not in found and regex.search(text):
            found.append(category)
    return found


# --- Translation fidelity ---------------------------------------------------

MIN_NUMERIC_GROUPS = 5


def _numeric_groups(text: str) -> Counter:
    groups = (group.lstrip("0") for group in re.findall(r"\d+", text or ""))
    return Counter(group for group in groups if len(group) >= 2)


def numeric_fidelity(source: str, translated: str) -> float | None:
    """Share of the source's numeric groups that are preserved by a translation.

    Numbers are split on every separator, so ``1.234,56`` and ``1,234.56``
    compare equal. Returns ``None`` when the source has too few numbers to
    judge.
    """
    source_groups = _numeric_groups(source)
    total = sum(source_groups.values())
    if total < MIN_NUMERIC_GROUPS:
        return None
    translated_groups = _numeric_groups(translated)
    preserved = sum(min(count, translated_groups[group]) for group, count in source_groups.items())
    return round(preserved / total, 3)
