"""Server-side decision engine. The agent's decision is advisory; this one is authoritative.

Precedence (first match wins):
1. listing expired                                   -> archived
2. any eligibility gate failed                       -> rejected
3. score missing or <= threshold (strict)            -> rejected
4. pay confirmed below target, no flexibility         -> rejected
5. gate unknown / availability unknown / pay unclear -> review
6. otherwise                                         -> qualified
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from . import compensation as comp
from .config import Config
from .scoring import ScoreResult, compute_score, format_score, num_text, passes_threshold

GATES = ("geography", "language", "authorization", "attendance", "mandatory_qualifications")

LANGUAGE_NAMES = {
    "english": "en", "inglês": "en", "ingles": "en",
    "portuguese": "pt", "português": "pt", "portugues": "pt",
    "spanish": "es", "español": "es", "espanol": "es", "espanhol": "es", "castellano": "es",
    "french": "fr", "german": "de", "deutsch": "de", "italian": "it", "dutch": "nl",
    "japanese": "ja", "chinese": "zh", "mandarin": "zh", "cantonese": "zh", "korean": "ko",
    "russian": "ru", "polish": "pl", "turkish": "tr", "arabic": "ar", "hindi": "hi",
    "indonesian": "id", "swedish": "sv", "danish": "da", "norwegian": "no", "finnish": "fi",
    "hebrew": "he", "greek": "el", "czech": "cs", "romanian": "ro", "hungarian": "hu",
    "ukrainian": "uk", "vietnamese": "vi", "thai": "th", "malay": "ms", "tagalog": "tl",
}
LANGUAGE_CODES = set(LANGUAGE_NAMES.values())


@dataclass
class Evaluation:
    decision: str
    score: ScoreResult
    pay: comp.PayAssessment
    gates: dict[str, str]
    reasons: list[str] = field(default_factory=list)
    server_overrides: list[str] = field(default_factory=list)

    @property
    def total(self) -> Decimal | None:
        return self.score.total


# Separators between several languages in one label: , ; / & + | and the words
# and / or (English), e / ou (Portuguese), y / o (Spanish).
_LANGUAGE_SPLIT = re.compile(r"[,;/&+|]|\s(?:and|or|e|ou|y|o)\s")
_LANGUAGE_TAG = re.compile(r"[a-z]{2}(?:[-_][a-z0-9]{1,8})*")


def language_codes(label: str) -> set[str]:
    """Map "English (C1)", "Fluent Spanish", "pt-BR", "English and German" to ISO 639-1 codes.

    A label naming several languages is split, and EVERY part must be recognised: an empty
    set means the label (or one of its parts) was not recognised, so the gate cannot pass on
    it. This way "en-US, German" or "English and Catalan" can never count as English only.
    """
    codes: set[str] = set()
    for part in _LANGUAGE_SPLIT.split(label.strip().lower()):
        part = part.strip()
        if not part:
            continue
        found = _part_codes(part)
        if not found:
            return set()
        codes |= found
    return codes


def _part_codes(part: str) -> set[str]:
    if _LANGUAGE_TAG.fullmatch(part) and re.split(r"[-_]", part)[0] in LANGUAGE_CODES:
        return {re.split(r"[-_]", part)[0]}
    return {LANGUAGE_NAMES[w] for w in re.findall(r"[^\W\d_]+", part) if w in LANGUAGE_NAMES}


def server_gate_checks(job: dict, config: Config) -> tuple[dict[str, str], list[str]]:
    """Take agent gate statuses, then tighten them with deterministic server checks.

    Server checks can only make a gate stricter (pass -> unknown/fail), never looser.
    """
    statuses = {g: job["gates"][g]["status"] for g in GATES}
    overrides: list[str] = []

    def tighten(gate: str, status: str, why: str) -> None:
        order = {"pass": 0, "unknown": 1, "fail": 2}
        if order[status] > order[statuses[gate]]:
            statuses[gate] = status
            overrides.append(f"{gate} gate set to {status}: {why}")

    labels = job.get("required_languages", [])
    codes = {label: language_codes(label) for label in labels}
    found = set().union(*codes.values()) if codes else set()
    disallowed = sorted(found - config.allowed_languages)
    unclear = sorted(label for label, c in codes.items() if not c)
    if disallowed and config.allowed_languages:
        tighten("language", "fail", f"requires {', '.join(disallowed)}")
    elif unclear:
        tighten("language", "unknown", f"unrecognised language label(s): {', '.join(unclear)}")

    scope = job.get("remote_scope")
    hq = (job.get("employer_hq_country") or "").upper()
    listed = scope.get("countries", []) if isinstance(scope, dict) else []
    if isinstance(scope, dict) and scope.get("type") == "countries" and "BR" not in listed:
        tighten("geography", "fail", "Brazil not in listed countries")
    elif job.get("domestic_only") is True and hq and hq != "BR":
        tighten("geography", "fail", f"employer hires only domestically in {hq}")
    elif not isinstance(scope, dict) or scope.get("type") == "unknown":
        tighten("geography", "unknown", "remote scope not stated in structured form")
    return statuses, overrides


def evaluate(job: dict, config: Config) -> Evaluation:
    score = compute_score(job["scores"], config)
    pay = comp.assess_pay(job["salary"], config)
    gates, overrides = server_gate_checks(job, config)
    reasons: list[str] = list(overrides)

    def done(decision: str) -> Evaluation:
        return Evaluation(decision, score, pay, gates, reasons, overrides)

    if job.get("availability") == "expired":
        reasons.append("Listing expired")
        return done("archived")

    failed = [g for g, s in gates.items() if s == "fail"]
    if failed:
        reasons.append(f"Failed gate(s): {', '.join(failed)}")
        return done("rejected")

    if not passes_threshold(score.total, config):
        reasons.append(
            f"Score {format_score(score.total)} is not strictly above {num_text(config.threshold)}"
        )
        return done("rejected")

    if pay.status == comp.BELOW:
        reasons.append(pay.reason)
        return done("rejected")

    review: list[str] = []
    unknown = [g for g, s in gates.items() if s == "unknown"]
    if unknown:
        review.append(f"Unresolved gate(s): {', '.join(unknown)}")
    if job.get("availability") != "active":
        review.append("Listing availability not confirmed active")
    if pay.status in comp.PAY_REVIEW:
        review.append(pay.reason)
    if score.unknown:
        review.append(f"Missing evidence scored as 0: {', '.join(score.unknown)}")
    if score.unsupported:
        review.append(f"Score without evidence reference: {', '.join(score.unsupported)}")
    if review:
        reasons.extend(review)
        return done("review")

    reasons.append(
        f"All gates pass, score {format_score(score.total)} > {num_text(config.threshold)}, "
        f"{pay.reason.lower()}"
    )
    return done("qualified")
