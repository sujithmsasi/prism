"""Sensitive-data guard (D154): what PRISM lets the AI model see of table values.

Every column has a sensitivity label. The labels and what the AI gets for each come from a scheme in config
(`sensitive_data:` in config.yaml); the default below stands in until an organisation's own scheme replaces it,
and nothing else in PRISM names a label. For each label the scheme says one of:

- `keep`: values go to the AI as they are;
- `mask`: only the shape goes: letters become x (X when capital), digits become 9, other characters stay, so
  `AB-1234` is sent as `XX-9999`. The model can still see lengths and formats, which is what drafting needs;
- `hide`: the value is replaced with `[hidden]`.

How a column gets its label, first match wins:

1. the label on the column in its spec (`columns[].classification`), set by a person or proposed at onboarding;
2. its name: a name part listed in the scheme (`email`, `iban`, `card_number` and so on) gives that label.
   Yes/no and count columns (`has_iban`, `is_email_verified`, `iban_count`) say whether a detail exists, not
   what it is, so they are not flagged;
3. its values: at least half of the filled values look like an email, a phone number, a card number (with a
   valid check digit) or an IBAN (with valid check digits);
4. otherwise the scheme's `unlabelled` label.

PRISM's own audit columns (landing, history and base audit names from config) are never flagged.

Callers build one `Guard` for one AI call and pass rows, values and text through it before they go into a
prompt. As a last line, `protect_request` runs inside the LLM module on every call: it replaces any email, card
number or IBAN left anywhere in the outgoing messages, whoever built them, and says what the guard did, so the
AI action log (D145) can record it without any value.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

ACTIONS = ("keep", "mask", "hide")
HIDDEN = "[hidden]"

# The stand-in scheme, lowest label first. An organisation's scheme replaces it in config.yaml.
DEFAULT_LABELS: dict[str, str] = {"public": "keep", "internal": "keep", "confidential": "mask", "restricted": "hide"}
DEFAULT_UNLABELLED = "internal"
DEFAULT_NAMES: dict[str, tuple[str, ...]] = {
    "confidential": ("email", "phone", "mobile", "dob", "birth", "date_of_birth", "address", "postcode",
                     "zip_code", "ip_address", "first_name", "last_name", "full_name", "surname", "given_name",
                     "customer_name", "holder_name", "cardholder", "creditor_name", "debtor_name", "shopper_name",
                     "contact_name",
                     "age", "birthday", "latitude", "longitude", "geolocation", "geo_location",
                     "gps", "credit_score", "salary", "income", "net_worth", "debt_ratio",
                     "account_balance", "acct_balance", "current_balance", "available_balance",
                     "outstanding_balance", "health_insurance", "health_plan", "policy_number",
                     "policy_no", "policy_num", "policy_nbr", "cellphone", "telephone",
                     "emergency_contact", "member_name", "insured_name", "policyholder_name",
                     "beneficiary_name", "employee_name", "driver_name", "patient_name",
                     "middle_name", "postal_code", "vin", "vehicle_identification",
                     "vehicle_serial", "license_plate", "licence_plate", "plate_number", "veteran",
                     "pnr", "loyalty_number", "frequent_flyer", "member_number",
                     "membership_number", "known_traveler", "known_traveller", "trusted_traveler",
                     "trusted_traveller"),
    "restricted": ("pan", "card_number", "iban", "bic", "account_number", "bank_account", "debtor_account",
                   "creditor_account", "sort_code", "routing_number", "ssn", "passport", "national_id", "tax_id",
                   "cvv", "cvc", "password", "secret",
                   "acct_no", "acct_num", "acct_nbr", "acct_number", "account_no", "account_num",
                   "account_nbr", "card_no", "card_num", "card_nbr", "cc_no", "cc_num",
                   "cc_number", "passphrase", "passcode", "pin", "security_code", "access_code",
                   "social_security", "social_insurance", "sin_number", "driver_license",
                   "drivers_license", "driver_licence", "drivers_licence", "driving_license",
                   "driving_licence", "dl_no", "dl_number", "state_id", "identity_card",
                   "biometric", "biometrics", "fingerprint", "voiceprint", "diagnosis", "medical",
                   "treatment_code", "treatment_plan", "prescription", "gender_identity", "dna",
                   "finger_print", "customer_signature", "member_signature", "signature_image", "tax_number", "tin",
                   "npi", "national_provider", "health_information", "health_condition", "government_id"),
}
DEFAULT_VALUES: dict[str, str] = {"email": "confidential", "phone": "confidential", "card_number": "restricted",
                                  "iban": "restricted"}
VALUE_CHECKS = ("email", "phone", "card_number", "iban")
YES_NO_OR_COUNT = re.compile(r"^(has|is|was|can)_|_(count|flag|exists|present)$")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"\+?\d[\d ().-]{7,18}\d")
_CARD = re.compile(r"(?<![\d])\d(?:[ -]?\d){12,18}(?![\d])")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
_SHAPE_ONLY = re.compile(r"^[xX9\W_]*$")


class SchemeError(ValueError):
    """The sensitive_data block of config.yaml is not valid."""


def _luhn(digits: str) -> bool:
    total, odd = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if odd:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        odd = not odd
    return total % 10 == 0


def _iban_ok(text: str) -> bool:
    s = text.replace(" ", "").upper()
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    try:
        return int("".join(str(int(ch, 36)) for ch in moved)) % 97 == 1
    except ValueError:
        return False


def is_card_number(text: str) -> bool:
    digits = re.sub(r"[ -]", "", text)
    return digits.isdigit() and 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn(digits)


def value_kind(value: Any) -> str | None:
    """Which value check a single value meets: email, phone, card_number, iban, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or _SHAPE_ONLY.match(text):
        return None
    if _EMAIL.fullmatch(text):
        return "email"
    if _CARD.fullmatch(text) and is_card_number(text):
        return "card_number"
    if _IBAN.fullmatch(text.upper()) and _iban_ok(text):
        return "iban"
    if _PHONE.fullmatch(text) and (text.startswith("+") or re.search(r"[ ().-]", text)) \
            and 8 <= len(re.sub(r"\D", "", text)) <= 15 and not re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", text):
        return "phone"
    return None


def shape(value: Any) -> Any:
    """The value's shape only: letters to x/X, digits to 9, other characters kept. None stays None."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    elif isinstance(value, (int, float, Decimal)):
        value = str(value)
    text = str(value)
    return "".join("9" if c.isdigit() else ("X" if c.isupper() else "x") if c.isalpha() else c for c in text)


def name_parts_match(name: str, parts: Iterable[str]) -> bool:
    """Whether a column name (or a file header: spaces and dashes count as underscores) has one of the parts."""
    n = re.sub(r"[^a-z0-9]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name.strip()).lower()).strip("_")
    if YES_NO_OR_COUNT.search(n):
        return False
    return any(re.search(rf"(^|_){re.escape(p.lower())}($|_)", n) for p in parts if p)


@dataclass(frozen=True)
class Scheme:
    labels: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LABELS))  # lowest first
    unlabelled: str = DEFAULT_UNLABELLED
    names: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(DEFAULT_NAMES))
    values: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_VALUES))
    source: str = "default"  # default | config

    def rank(self, label: str | None) -> int:
        if label is None:
            return -1
        order = list(self.labels)
        # A label the scheme does not know counts as the highest, so a typo never sends more than intended.
        return order.index(label) if label in order else len(order)

    def action(self, label: str | None) -> str:
        if label in self.labels:
            return self.labels[label]
        return self.labels[list(self.labels)[-1]] if self.labels else "hide"

    def stricter(self, a: str | None, b: str | None) -> str | None:
        if a is None or b is None:
            return a or b
        return a if self.rank(a) >= self.rank(b) else b

    def label_from_name(self, name: str) -> str | None:
        found = None
        for label, parts in self.names.items():
            if name_parts_match(name, parts):
                found = self.stricter(found, label)
        return found

    def label_from_values(self, values: Iterable[Any]) -> str | None:
        filled = [v for v in values if v not in (None, "") and not (isinstance(v, str) and not v.strip())]
        if not filled:
            return None
        kinds = [value_kind(v) for v in filled]
        found = None
        for check, label in self.values.items():
            hits = sum(1 for k in kinds if k == check)
            if hits and hits * 2 >= len(filled):
                found = self.stricter(found, label)
        return found

    def public(self) -> dict[str, Any]:
        """For the Settings page and the spec editor: the labels in order and what the AI gets for each."""
        return {"source": self.source, "unlabelled": self.unlabelled,
                "labels": [{"label": k, "ai": v} for k, v in self.labels.items()],
                "names": {k: list(v) for k, v in self.names.items()},
                "values": dict(self.values)}


def parse_scheme(raw: dict[str, Any] | None) -> Scheme:
    """A scheme from the sensitive_data block of config.yaml; missing parts keep the default. Raises SchemeError."""
    raw = raw or {}
    if not isinstance(raw, dict):
        raise SchemeError("sensitive_data must be a mapping")
    labels = raw.get("labels", DEFAULT_LABELS)
    if not isinstance(labels, dict) or not labels:
        raise SchemeError("sensitive_data.labels must map each label to keep, mask or hide")
    labels = {str(k): str(v) for k, v in labels.items()}
    bad = [f"{k}: {v}" for k, v in labels.items() if v not in ACTIONS]
    if bad:
        raise SchemeError(f"sensitive_data.labels: use keep, mask or hide ({', '.join(bad)})")
    unlabelled = str(raw.get("unlabelled", DEFAULT_UNLABELLED if DEFAULT_UNLABELLED in labels else list(labels)[0]))
    if unlabelled not in labels:
        raise SchemeError(f"sensitive_data.unlabelled {unlabelled!r} is not one of the labels")
    names_raw = raw.get("names", {k: v for k, v in DEFAULT_NAMES.items() if k in labels})
    if not isinstance(names_raw, dict):
        raise SchemeError("sensitive_data.names must map a label to a list of name parts")
    names: dict[str, tuple[str, ...]] = {}
    for label, parts in names_raw.items():
        if str(label) not in labels:
            raise SchemeError(f"sensitive_data.names: {label!r} is not one of the labels")
        if isinstance(parts, str):
            parts = [p.strip() for p in parts.split(",")]
        names[str(label)] = tuple(str(p).strip().lower() for p in parts or [] if str(p).strip())
    values_raw = raw.get("values", {k: v for k, v in DEFAULT_VALUES.items() if v in labels})
    if not isinstance(values_raw, dict):
        raise SchemeError("sensitive_data.values must map a value check to a label")
    values: dict[str, str] = {}
    for check, label in values_raw.items():
        if check not in VALUE_CHECKS:
            raise SchemeError(f"sensitive_data.values: {check!r} is not a value check ({', '.join(VALUE_CHECKS)})")
        if label is None or str(label) == "none":
            continue
        if str(label) not in labels:
            raise SchemeError(f"sensitive_data.values: {label!r} is not one of the labels")
        values[str(check)] = str(label)
    return Scheme(labels=labels, unlabelled=unlabelled, names=names, values=values,
                  source="config" if raw else "default")


def load_scheme(settings: Any) -> Scheme:
    """The scheme in config.yaml, or the default when there is none. A broken block raises SchemeError, so a
    mistake in the organisation's scheme is seen at once rather than sending data under the wrong rules."""
    return parse_scheme(getattr(settings, "sensitive_data", None) or None)


def view(settings: Any) -> dict[str, Any]:
    """The scheme in use for the Settings page and the spec editor, with the problem when config is broken."""
    try:
        return {**load_scheme(settings).public(), "problem": None}
    except SchemeError as exc:
        return {**Scheme().public(), "source": "default", "problem": str(exc)}


def label_problem(scheme: Scheme, label: str | None) -> str | None:
    if label is None or label in scheme.labels:
        return None
    return f"{label!r} is not a sensitivity label here; use one of {', '.join(scheme.labels)}"


# Labels already on specs ------------------------------------------------------------------------------------

def spec_labels(specs: Iterable[Any]) -> dict[str, str]:
    """Column name -> label from object specs. The same name with two labels keeps the stricter one only if
    a scheme is given later; here the first label seen wins and `Guard` raises it when detection finds more."""
    out: dict[str, str] = {}
    for spec in specs:
        columns = list(getattr(spec, "columns", []) or [])
        for child in getattr(spec, "child_tables", []) or []:  # lists of a JSON record (D178)
            columns += child.columns
        for col in columns:
            label = getattr(col, "classification", None)
            if label:
                out.setdefault(col.name.lower(), label)
    return out


def domain_labels(settings: Any, domain: str) -> dict[str, str]:
    """Labels set on the live object specs of a domain, by column name (models carry their inputs' names)."""
    from prism.core import catalog

    try:
        return spec_labels(catalog.live_specs(settings, domain))
    except Exception:  # noqa: BLE001 - no labels known means detection alone decides
        return {}


# The guard --------------------------------------------------------------------------------------------------

_noted: ContextVar[frozenset[tuple[str, str]]] = ContextVar("prism_sensitive_noted", default=frozenset())


class Guard:
    """Masks values for one AI call. `known` holds labels already decided (column name -> label);
    `skip` holds column names never flagged (PRISM's own audit columns)."""

    def __init__(self, scheme: Scheme | None = None, known: dict[str, str] | None = None,
                 skip: Iterable[str] = ()):
        self.scheme = scheme or Scheme()
        self.known = {k.lower(): v for k, v in (known or {}).items()}
        self.skip = {s.lower() for s in skip}
        self.labels: dict[str, str] = {}  # column -> label decided by this guard
        self.found_by: dict[str, str] = {}  # column -> spec | name | values | default
        self._raw: dict[str, Any] = {}  # raw text -> masked text, for scrubbing messages that quote a value

    @classmethod
    def for_settings(cls, settings: Any, known: dict[str, str] | None = None) -> Guard:
        from prism.core.context_budget import audit_columns

        return cls(load_scheme(settings), known, skip=audit_columns(settings))

    # deciding labels
    def classify(self, columns: Iterable[str], rows: list[dict[str, Any]] | None = None) -> dict[str, str]:
        rows = rows or []
        for col in columns:
            if col in self.labels:
                continue
            key = col.lower()
            if key in self.skip:
                label, how = self.scheme.unlabelled, "default"
            elif key in self.known:
                label, how = self.known[key], "spec"
            else:
                label, how = self.scheme.label_from_name(col), "name"
                by_values = self.scheme.label_from_values(r.get(col) for r in rows) if rows else None
                if by_values and self.scheme.rank(by_values) > self.scheme.rank(label):
                    label, how = by_values, "values"
                if label is None:
                    label, how = self.scheme.unlabelled, "default"
            self.labels[col] = label
            self.found_by[col] = how
        return {c: self.labels[c] for c in columns}

    def action(self, col: str) -> str:
        if col not in self.labels:
            self.classify([col])
        return self.scheme.action(self.labels[col])

    # masking
    def value(self, col: str, value: Any) -> Any:
        act = self.action(col)
        if act == "keep" or value is None or value == "":
            return value
        out = HIDDEN if act == "hide" else shape(value)
        self._note(col, act)
        raw = value.isoformat() if isinstance(value, (datetime, date)) else str(value)
        if len(raw) >= 3:
            self._raw[raw] = out
        return out

    def rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return rows
        cols = list(dict.fromkeys(k for r in rows for k in r))
        self.classify(cols, rows)
        return [{k: self.value(k, v) for k, v in r.items()} for r in rows]

    def rows_by_input(self, rows_by_input: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
        return {alias: self.rows(rows) for alias, rows in rows_by_input.items()}

    def text(self, text: str) -> str:
        """Text that may quote a value (a check message, an error): known raw values and `col=value` pairs of
        masked columns are replaced, then any email, card number or IBAN left."""
        if not text:
            return text
        for raw in sorted(self._raw, key=len, reverse=True):
            text = text.replace(raw, str(self._raw[raw]))
        masked_cols = [c for c in self.labels if self.scheme.action(self.labels[c]) != "keep"]
        for col in sorted(masked_cols, key=len, reverse=True):
            pat = re.compile(rf"\b({re.escape(col)})=('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|[^,;\s)]+)")
            text = pat.sub(lambda m: f"{m.group(1)}={self._quoted(m.group(1), m.group(2))}", text)
        return redact_text(text)[0]

    def _quoted(self, col: str, token: str) -> str:
        if token[:1] in "'\"" and token[-1:] == token[:1]:
            inner = token[1:-1]
            return f"{token[0]}{self.value(col, inner)}{token[0]}"
        return str(self.value(col, token))

    def any(self, value: Any, col: str | None = None) -> Any:
        """Rows, lists, dicts and text of any shape (tool results): dict keys are column names."""
        if isinstance(value, list) and value and all(isinstance(r, dict) for r in value):
            return self.rows(value)
        if isinstance(value, dict):
            return {k: self.any(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.any(v, col) for v in value]
        if col is not None and not isinstance(value, (dict, list)):
            if col not in self.labels:
                self.classify([col], [{col: value}])
            if self.action(col) != "keep":
                return self.value(col, value)
        if isinstance(value, str):
            return self.text(value)
        return value

    def _note(self, col: str, act: str) -> None:
        cur = _noted.get()
        if (col, act) not in cur:
            _noted.set(cur | {(col, act)})

    def report(self) -> dict[str, Any]:
        """What this guard masked, by column name only (never a value)."""
        masked = sorted(c for c, lab in self.labels.items() if self.scheme.action(lab) == "mask")
        hidden = sorted(c for c, lab in self.labels.items() if self.scheme.action(lab) == "hide")
        return {"masked": masked, "hidden": hidden,
                "labels": {c: self.labels[c] for c in masked + hidden},
                "found_by": {c: self.found_by.get(c) for c in masked + hidden}}

    def proposed_labels(self) -> dict[str, str]:
        """Labels worth writing on a new spec: every column the guard flagged (not the unlabelled default)."""
        return {c: lab for c, lab in self.labels.items() if self.found_by.get(c) in ("name", "values", "spec")}


# The last line, inside the LLM module -----------------------------------------------------------------------

def redact_text(text: str) -> tuple[str, int]:
    """Any email, card number (valid check digit) or IBAN (valid check digits) in free text, replaced with
    [hidden]. Shapes made by `shape` (only x, X and 9) are left alone. Returns the text and how many it replaced."""
    if not text or not isinstance(text, str):
        return text, 0
    count = 0

    def sub_email(m: re.Match[str]) -> str:
        nonlocal count
        if _SHAPE_ONLY.match(m.group(0)):
            return m.group(0)
        count += 1
        return HIDDEN

    def sub_card(m: re.Match[str]) -> str:
        nonlocal count
        if not is_card_number(m.group(0)):
            return m.group(0)
        count += 1
        return HIDDEN

    def sub_iban(m: re.Match[str]) -> str:
        nonlocal count
        if not _iban_ok(m.group(0)):
            return m.group(0)
        count += 1
        return HIDDEN

    text = _EMAIL.sub(sub_email, text)
    text = _CARD.sub(sub_card, text)
    text = _IBAN.sub(sub_iban, text)
    return text, count


def _redact_content(content: Any) -> tuple[Any, int]:
    if isinstance(content, str):
        return redact_text(content)
    if not isinstance(content, list):
        return content, 0
    total, out = 0, []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            text, n = redact_text(block["text"])
            block = {**block, "text": text} if n else block
            total += n
        elif isinstance(block, dict) and block.get("type") == "tool_result":
            inner, n = _redact_content(block.get("content"))
            block = {**block, "content": inner} if n else block
            total += n
        out.append(block)
    return out, total


def protect_request(params: dict[str, Any]) -> dict[str, Any]:
    """Run on every AI call (llm._create). Replaces emails, card numbers and IBANs left in the outgoing messages
    and returns what the guard did for the AI action log: columns masked or hidden by callers in this context
    that appear in the messages, and how many values the last line replaced. Never returns a value."""
    total = 0
    messages = params.get("messages")
    if isinstance(messages, list):
        new = []
        for m in messages:
            if isinstance(m, dict) and m.get("role") == "user":
                content, n = _redact_content(m.get("content"))
                if n:
                    m = {**m, "content": content}
                total += n
            new.append(m)
        params["messages"] = new
    text = _all_text(params.get("messages"))
    noted = _noted.get()
    masked = sorted({c for c, a in noted if a == "mask" and c in text})
    hidden = sorted({c for c, a in noted if a == "hide" and c in text})
    return {"masked_columns": masked, "hidden_columns": hidden, "replaced_values": total}


def _all_text(messages: Any) -> str:
    parts: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, str):
            parts.append(x)
        elif isinstance(x, dict):
            for k in ("content", "text"):
                if k in x:
                    walk(x[k])
        elif isinstance(x, list):
            for y in x:
                walk(y)

    walk(messages)
    return "\n".join(parts)


def forget_notes() -> None:
    """Tests only: start the context with nothing masked."""
    _noted.set(frozenset())
