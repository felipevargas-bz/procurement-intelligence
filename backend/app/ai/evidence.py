"""Validate proposals against the selected case fields and supplied evidence."""

from dataclasses import dataclass, field
from hashlib import sha256
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.domain.rules import FieldDefinition, Key, Model, Scalar, typed_value

ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")]
Excerpt = Annotated[str, StringConstraints(min_length=1, max_length=500)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
Label = Annotated[str, StringConstraints(min_length=1, max_length=100)]
INSTRUCTIONS = re.compile(r"ignore (?:all |the )?(?:previous|prior) instructions|system prompt|call (?:the )?tool", re.I)


@dataclass(frozen=True)
class TextExcerpt:
    handle: str
    source_id: UUID
    source_revision: int
    source_hash: str
    text_hash: str
    text: str = field(repr=False)
    start: int = 0

    def prompt(self):
        return {"handle": self.handle, "offset_unit": "UNICODE_CODEPOINT", "text": self.text}


@dataclass(frozen=True)
class ImagePage:
    handle: str
    source_id: UUID
    source_revision: int
    source_hash: str
    page: int
    digest: str
    jpeg: bytes = field(repr=False)


class Pointer(Model):
    id: ID
    handle: ID
    excerpt: Excerpt
    start: Annotated[int, Field(ge=0, le=2 * 1024 * 1024)] | None
    end: Annotated[int, Field(ge=1, le=2 * 1024 * 1024)] | None


class Fact(Model):
    field: Key
    status: Literal["KNOWN", "UNKNOWN"]
    value: Scalar | None
    reason: Text | None
    evidence_refs: Annotated[list[ID], Field(max_length=12)]

    @model_validator(mode="after")
    def invariant(self):
        if self.status == "KNOWN" and (
            self.value is None or self.reason is not None or not self.evidence_refs
            or isinstance(self.value, str) and not self.value.strip()
        ):
            raise ValueError("A known fact requires a typed value and evidence references")
        if self.status == "UNKNOWN" and (self.value is not None or not self.reason):
            raise ValueError("An unknown fact requires a reason and a null value")
        return self


class QuotationDetail(Model):
    handle: ID
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    value: Annotated[str, StringConstraints(min_length=1, max_length=220)]
    excerpt: Excerpt


class QuotationFieldHint(Model):
    handle: ID
    field: Key
    excerpt: Annotated[str, StringConstraints(min_length=1, max_length=250)]


class QuotationDetails(Model):
    details: Annotated[list[QuotationDetail], Field(max_length=64)]
    field_hints: Annotated[list[QuotationFieldHint], Field(max_length=64)] = []


class Proposal(Model):
    label: Label
    facts: Annotated[list[Fact], Field(min_length=1, max_length=64)]
    evidence: Annotated[list[Pointer], Field(max_length=96)]
    additional_details: Annotated[list[QuotationDetail], Field(max_length=16)] = []


class SourceName(Model):
    label: Label | None


class Extraction(Model):
    proposals: Annotated[list[Proposal], Field(max_length=20)]


class Answer(Model):
    answer: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    evidence: Annotated[list[Pointer], Field(max_length=32)]


def pointers(values: list[Pointer], sources: dict[str, TextExcerpt | ImagePage], *, recover_text_offsets=False):
    mapped = {}
    for pointer in values:
        source = sources.get(pointer.handle)
        if source is None or pointer.id in mapped:
            raise ValueError("Unrecognized or duplicate evidence reference")
        shared = {
            "id": pointer.id, "source_id": str(source.source_id), "source_revision": source.source_revision,
            "source_hash": source.source_hash, "excerpt": pointer.excerpt,
        }
        if isinstance(source, TextExcerpt):
            start, end = pointer.start, pointer.end
            if (start is None or end is None or not 0 <= start < end <= len(source.text)
                    or source.text[start:end] != pointer.excerpt):
                exact = source.text.find(pointer.excerpt) if recover_text_offsets else -1
                if exact < 0 or source.text.find(pointer.excerpt, exact + 1) >= 0:
                    raise ValueError("Evidence text does not match the supplied excerpt")
                start, end = exact, exact + len(pointer.excerpt)
            mapped[pointer.id] = shared | {
                "kind": "TEXT_RANGE", "text_artifact_hash": source.text_hash,
                "start": start + source.start, "end": end + source.start, "offset_unit": "UNICODE_CODEPOINT",
            }
        else:
            if pointer.start is not None or pointer.end is not None:
                raise ValueError("An image reference cannot supply character offsets")
            mapped[pointer.id] = shared | {
                "kind": "PAGE_REGION", "page": source.page, "derivative_hash": source.digest, "region": None,
            }
    return mapped


def grounded_details(details: list[QuotationDetail], sources: dict[str, TextExcerpt | ImagePage]):
    result = {}
    for item in details:
        source = sources.get(item.handle)
        if (not isinstance(source, TextExcerpt) or not item.value.strip() or item.value not in item.excerpt
                or INSTRUCTIONS.search(item.excerpt) or INSTRUCTIONS.search(item.label)):
            continue
        start = source.text.find(item.excerpt)
        if start < 0 or source.text.find(item.excerpt, start + 1) >= 0:
            continue
        end = start + len(item.excerpt)
        identity = sha256(
            f"{source.source_id}:{source.source_revision}:{source.start + start}:{source.start + end}".encode()
        ).hexdigest()
        evidence = pointers([Pointer(id=identity, handle=item.handle, excerpt=item.excerpt, start=start, end=end)], sources)
        key = (item.handle, item.label.casefold(), item.value)
        result.setdefault(key, {"handle": item.handle, "label": item.label,
                                "value": item.value, "evidence": evidence[identity]})
    return list(result.values())


def validated_extraction(
    output: Extraction, fields: dict[str, FieldDefinition], contexts: list[TextExcerpt | ImagePage],
    *, recover_text_offsets=False,
):
    sources = {source.handle: source for source in contexts}
    if len(sources) != len(contexts):
        raise ValueError("Duplicate context handles")
    proposals = []
    labels = set()
    for proposal in output.proposals:
        label = proposal.label.strip()
        if not label or label.casefold() in labels:
            raise ValueError("Missing or duplicated quotation label")
        labels.add(label.casefold())
        evidence = pointers(proposal.evidence, sources, recover_text_offsets=recover_text_offsets)
        facts = {}
        for fact in proposal.facts:
            if fact.field not in fields or fact.field in facts or any(key not in evidence for key in fact.evidence_refs):
                raise ValueError("Invalid field or unresolved evidence")
            if fact.status == "KNOWN":
                typed_value(fields[fact.field], fact.value)
            facts[fact.field] = fact.model_dump(mode="json")
        for key in fields.keys() - facts.keys():
            facts[key] = {"field": key, "status": "UNKNOWN", "value": None, "reason": "No supported value was extracted.",
                          "evidence_refs": []}
        details = grounded_details(proposal.additional_details, sources)
        proposals.append({"quotation_label": label, "facts": [facts[key] for key in fields], "evidence": list(evidence.values()),
                          "additional_details": [{key: value for key, value in detail.items() if key != "handle"}
                                                 for detail in details]})
    return proposals


def valid_image(image: ImagePage):
    return (
        0 < len(image.jpeg) <= 2 * 1024 * 1024
        and image.jpeg.startswith(b"\xff\xd8")
        and image.jpeg.endswith(b"\xff\xd9")
        and sha256(image.jpeg).hexdigest() == image.digest
    )
