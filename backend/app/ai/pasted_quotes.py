"""Ground pasted quotation batches in immutable text, using bounded segmentation for prose."""

from hashlib import sha256
import re
from typing import Annotated

from pydantic import Field, StringConstraints, ValidationError

from app.domain.rules import Model, quotation_field_role, typed_value
from app.domain.fx import rate_decimal

NUMBER = r"(?<![\w.,-])\d+(?:[.,]\d+)*(?![\w]|[.,]\d)"
CURRENCY = r"USD|EUR|COP"
CAPACITY = re.compile(rf"(?P<number>{NUMBER})\s*(?P<unit>kVA|kW)\b(?:\s+(?P<rating>COP|PRP|ESP|LTP)\b)?", re.I)
PRICE = re.compile(rf"(?:(?P<before>{CURRENCY})\s*\$?\s*(?P<first>{NUMBER})|(?P<last>{NUMBER})\s*(?P<after>{CURRENCY}))\b", re.I)
RATE = re.compile(rf"\b1\s+(?P<base>{CURRENCY})\s*=\s*(?P<value>{NUMBER})\s+(?P<quote>{CURRENCY})\b", re.I)
DELIVERY = re.compile(rf"\b(?:entrega|plazo|delivery|lead time)(?:\s+(?:en|in|de|of|within))?\s*[:=]?\s*(?P<number>{NUMBER})\s*(?:d[ií]as?|days?)\b", re.I)
WARRANTY = re.compile(rf"\b(?:garant[ií]a|warranty)(?:\s+(?:de|of))?\s*[:=]?\s*(?P<number>{NUMBER})\s*(?:mes(?:es)?|months?)\b", re.I)
UNKNOWN_WARRANTY = re.compile(r"\b(?:garant[ií]a|warranty)(?:\s+is)?\s+(?:no (?:indicad[ao]|especificad[ao]|informad[ao])|sin indicar|not (?:stated|specified|provided)|unknown)\b", re.I)
REFERENCE = re.compile(
    r"(?P<label>[^\n:;]{1,100}?)(?:\s*:\s*|\s+(?:is|es)\s+)(?:an?\s+|una?\s+)?"
    r"(?:copia(?: exacta)? de|(?:exact )?copy of|duplicate of|duplicado de)\s+(?P<target>[^.\n;]{1,100})",
    re.I | re.M,
)
HEADER = re.compile(
    r"(?:^|(?<=[\n;])|(?<=[.!?])(?=\s))[^\S\n]*(?P<label>[A-Z]\d{0,5}|(?:offer|quote|quotation|option|cotizaci[oó]n|oferta|opci[oó]n)"
    r"\s+[^:\n;]{1,80})(?:[^\S\n]*:[^\S\n]*|(?=\n))", re.I,
)
OFFER_MARKER = re.compile(r"^(?:[A-Z]\d{0,5}|(?:offer|quote|quotation|option|cotizaci[oó]n|oferta|opci[oó]n)\s+\w{1,15})$", re.I)
ENGLISH = re.compile(r"\b(?:delivery|warranty|lead time|quote|quotation|copy of)\b", re.I)
SPANISH = re.compile(r"\b(?:entrega|garant[ií]a|d[ií]as|cotizaci[oó]n|copia exacta)\b", re.I)


class Passage(Model):
    label: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None
    excerpt: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    fields: Annotated[dict[str, Annotated[str, StringConstraints(min_length=1, max_length=250)]], Field(max_length=32)] = {}


class Segmentation(Model):
    offers: Annotated[list[Passage], Field(max_length=20)]


def validated_segmentation(raw):
    if not isinstance(raw, dict) or set(raw) != {"offers"} or not isinstance(raw["offers"], list) or len(raw["offers"]) > 20:
        raise ValueError("Invalid pasted quotation envelope")
    offers = []
    for item in raw["offers"]:
        try:
            offers.append(Passage.model_validate(item).model_dump(mode="json"))
        except ValidationError:
            continue
    return {"offers": offers, "invalid_count": len(raw["offers"]) - len(offers)}



def numeric(value: str, language: str) -> str:
    group, point = (".", ",") if language == "es" else (",", ".")
    sep, dot = re.escape(group), re.escape(point)
    if not re.fullmatch(rf"(?:0|[1-9]\d*|[1-9]\d{{0,2}}(?:{sep}\d{{3}})+)(?:{dot}\d+)?", value):
        raise ValueError("Invalid number for the source locale")
    return value.replace(group, "").replace(point, ".")


def proof(source, start, end):
    excerpt = source.text[start:end]
    return {
        "id": sha256(f"{source.id}:{source.revision}:{start}:{end}".encode()).hexdigest(),
        "source_id": str(source.id), "source_revision": source.revision, "source_hash": source.content_hash,
        "kind": "TEXT_RANGE", "text_artifact_hash": source.text_hash, "start": start, "end": end,
        "offset_unit": "UNICODE_CODEPOINT", "excerpt": excerpt,
    }


def reading(kind, value, language):
    if kind == "capacity":
        match = CAPACITY.fullmatch(value)
        if match:
            return {"amount": numeric(match["number"], language),
                    "unit": "kVA" if match["unit"].lower() == "kva" else "kW", "rating": (match["rating"] or "UNKNOWN").upper()}
    elif kind == "price":
        match = PRICE.fullmatch(value)
        if match:
            return {"amount": numeric(match["first"] or match["last"], language),
                    "currency": (match["before"] or match["after"]).upper()}
    elif kind in {"delivery", "warranty"}:
        match = (DELIVERY if kind == "delivery" else WARRANTY).fullmatch(value)
        if match:
            return int(numeric(match["number"], language))
    return None


def hinted_value(field, excerpt, language):
    if field.type in {"text", "enum"}:
        value = excerpt
    elif field.type == "boolean":
        value = {"yes": True, "sí": True, "true": True, "no": False, "false": False}.get(excerpt.casefold())
    elif field.type in {"integer", "decimal"}:
        label_unit = re.search(r"\(([^()]{1,24})\)\s*$", field.label)
        unit = field.unit or (label_unit[1] if label_unit else None)
        pattern = (rf"(?<![\w.,-])(?P<amount>\d+(?:[.,]\d+)*)\s*{re.escape(unit)}(?!\w)"
                   if unit else rf"(?P<amount>{NUMBER})")
        amounts = [match["amount"] for match in re.finditer(pattern, excerpt, re.I)]
        if len(amounts) != 1:
            return None
        value = numeric(amounts[0], language)
        if field.type == "integer":
            value = int(value)
    elif field.type in {"money", "rated_capacity"}:
        value = reading("price" if field.type == "money" else "capacity", excerpt, language)
    else:
        value = None
    if value is not None:
        typed_value(field, value)
    return value



def supplied_rates(source, language):
    rates = []
    for match in list(RATE.finditer(source.text))[:20]:
        try:
            value = numeric(match["value"], language)
            rate_decimal(value)
        except ValueError:
            continue
        if match["base"].upper() == match["quote"].upper():
            continue
        start = max(source.text.rfind("\n", 0, match.start()), source.text.rfind(";", 0, match.start())) + 1
        prefix = source.text[max(start, match.start() - 160):match.start()]
        annotation = re.search(r"(?:cambio|tasa|exchange rate|rate)(?:\s+(?:fictici[oa]|fictional|illustrative|provided|proporcionad[ao]))?\s*:\s*$", prefix, re.I)
        fictional = bool(annotation and re.search(r"fictici[oa]|fictional|illustrative", annotation.group(), re.I))
        evidence = proof(source, match.start() - len(annotation.group()) if annotation else match.start(), match.end())
        rates.append({"id": evidence["id"], "base_currency": match["base"].upper(),
                      "quote_currency": match["quote"].upper(), "rate": value, "fictional": fictional,
                      "evidence": evidence})
    return rates


def context_items(source, language):
    refs = {}
    # Keep declaration evidence independent of the referenced offer's facts.
    starts = {point.start() + len(point.group()) - len(point.group().lstrip())
              for point in re.finditer(r"[^\n;]+", source.text)}
    starts.update(match.start("label") for match in HEADER.finditer(source.text))
    for start in sorted(starts):
        match = REFERENCE.match(source.text, start)
        if not match:
            continue
        label, target = (match[key].strip() for key in ("label", "target"))
        evidence = proof(source, start, start + len(match.group().rstrip()))
        refs[evidence["id"]] = {"label": label, "target": target, "evidence": evidence}
        if len(refs) >= 20:
            break
    return supplied_rates(source, language), list(refs.values())


def anchored_passages(value):
    starts = list(HEADER.finditer(value))
    result = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(value)
        result.append((match["label"], match.start("label"), end, {}))
    return result


# A prose fallback requires an explicit supplier phrase and commercial facts
# in each sentence. Ambiguous wording stays with the original.
SUPPLIER_AT_START = (
    re.compile(r"(?i)^\s*(?:de|from)\s+(?P<label>[^:;,]{2,85}?)\s+(?:recibimos|obtuvimos|we received)\b"),
    re.compile(r"(?i)^\s*(?:(?:por separado|por su parte|separately|alternatively),?\s*)?"
               r"(?P<label>[\w][\w &.'-]{1,85}?)\s+(?:ofrece|propone|cotiza|offers|quotes|proposes)\b"),
)
SENTENCE_BREAK = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÜÑ])")


def prose_passages(value):
    result = []
    start = 0
    boundaries = [(point.start(), point.end()) for point in SENTENCE_BREAK.finditer(value)]
    for end, next_start in boundaries + [(len(value), len(value))]:
        sentence = value[start:end]
        if CAPACITY.search(sentence) and PRICE.search(sentence):
            for pattern in SUPPLIER_AT_START:
                match = pattern.search(sentence)
                if match:
                    result.append((match["label"], start + match.start("label"), end, {}))
                    break
        start = next_start
    return result



def locate_passages(selections):
    located = []
    unresolved = 0
    for base, text, batch in selections:
        unresolved += batch.get("invalid_count", 0)
        for offer in batch["offers"]:
            excerpt = offer["excerpt"]
            position = text.find(excerpt)
            label = offer["label"]
            if position < 0 or text.find(excerpt, position + 1) >= 0 or (label and label not in excerpt):
                unresolved += 1
                continue
            start, end = base + position, base + position + len(excerpt)
            if any(start == other_start and end == other_end for _, other_start, other_end, _ in located):
                continue
            if any(start < other_end and end > other_start for _, other_start, other_end, _ in located):
                unresolved += 1
                continue
            located.append((label, start, end, offer["fields"]))
    return sorted(located, key=lambda item: item[1]), unresolved


def parse_offers(source, schema, language, passages, rates, refs, *, details_by_offer=None):
    results, unresolved = [], []
    reference_labels = {item["label"].casefold() for item in refs}
    excluded = [item["evidence"] for item in rates + refs]
    roles = {key: quotation_field_role(field) for key, field in schema.items()}
    for label, start, end, hints in passages[:20]:
        if label and label.casefold() in reference_labels:
            continue
        # Mask context items without shifting evidence offsets.
        segment = list(source.text[start:end])
        for span in excluded:
            low, high = max(start, span["start"]), min(end, span["end"])
            if low < high:
                segment[low - start:high - start] = " " * (high - low)
        segment = "".join(segment)
        # A rating already attached to a capacity cannot also be a price currency.
        price_segment = CAPACITY.sub(lambda item: " " * len(item.group()), segment)
        evidence, facts, findings = {}, [], []
        for key, field in schema.items():
            kind = roles[key]
            pattern = {"capacity": CAPACITY, "price": PRICE, "delivery": DELIVERY, "warranty": WARRANTY}.get(kind)
            matches = list(pattern.finditer(price_segment if kind == "price" else segment)) if pattern else []
            unknown = UNKNOWN_WARRANTY.search(segment) if kind == "warranty" else None
            valid = {}
            for match in matches:
                try:
                    value = reading(kind, match.group(), language)
                    if value is None:
                        continue
                    typed_value(field, value)
                except ValueError:
                    continue
                valid[str(value)] = (value, proof(source, start + match.start(), start + match.end()))
            # Free-form details can only be copied verbatim from within the identified offer.
            hint = hints.get(key)
            index = segment.find(hint) if hint else -1
            if not valid and index >= 0 and segment.find(hint, index + 1) < 0:
                try:
                    value = hinted_value(field, hint, language)
                    if value is not None:
                        valid[str(value)] = (value, proof(source, start + index, start + index + len(hint)))
                except ValueError:
                    pass
            item = {"field": key, "status": "UNKNOWN", "value": None, "reason": None, "evidence_refs": []}
            if len(valid) == 1 and not unknown:
                value, pointer = next(iter(valid.values()))
                item.update(status="KNOWN", value=value, evidence_refs=[pointer["id"]])
                evidence[pointer["id"]] = pointer
            elif len(valid) > 1 or (valid and unknown) or (matches and not valid):
                item.update(missing_kind="UNRESOLVED", reason="Check the original wording before confirming this detail.")
                findings.append({"field": key, "code": "PASTED_FIELD_UNRESOLVED", "detail": item["reason"]})
                for match in matches[:8]:
                    pointer = proof(source, start + match.start(), start + match.end())
                    evidence[pointer["id"]] = pointer
                    item["evidence_refs"].append(pointer["id"])
            elif unknown:
                pointer = proof(source, start + unknown.start(), start + unknown.end())
                item.update(missing_kind="EXPLICIT_UNKNOWN", evidence_refs=[pointer["id"]])
                evidence[pointer["id"]] = pointer
            else:
                item["missing_kind"] = "NOT_PROVIDED" if kind else "NOT_EXTRACTED"
            facts.append(item)
        additional_details = (details_by_offer or {}).get(start, [])
        if not any(item["status"] == "KNOWN" for item in facts):
            unresolved.append({"label": label, "evidence": proof(source, start, min(end, start + 250))})
            continue
        label = label or source.label
        style = "reference" if OFFER_MARKER.fullmatch(label) else "plain"
        results.append({
            "quotation_label": label, "label_style": style, "candidate_start": start, "candidate_end": end,
            "facts": facts, "evidence": list(evidence.values()), "findings": findings,
            "additional_details": additional_details,
        })
    return results, unresolved
