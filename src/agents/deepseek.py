"""DeepSeek extraction client (OpenAI-compatible ChatOpenAI).

The client is intentionally limited to extraction/summarization. It never
calculates prices, margins or totals.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.config import Settings
from src.models.email_quotes import ExtractedSupplierQuote

__all__ = [
    "DeepSeekClient",
    "DeepSeekUnavailable",
    "ExtractedSupplierQuote",
    "QualificationAssessment",
    "QualificationFinding",
    "RawItemSpecs",
    "TenderTriage",
]


class DeepSeekUnavailable(RuntimeError):
    """Raised when no API key or LangChain OpenAI client is available."""


class QualificationFinding(BaseModel):
    """One evidence-backed qualification finding."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=200)
    detail: str = Field(min_length=1, max_length=1000)
    evidence: str | None = Field(default=None, max_length=1000)


class QualificationAssessment(BaseModel):
    """Structured LLM bid/no-bid assessment.

    The service still applies deterministic guardrails: a hard blocker always
    caps the score and forces ``SKIP``, regardless of the model's suggestion.
    """

    model_config = ConfigDict(extra="forbid")

    fit_score: int = Field(ge=1, le=10)
    verdict: Literal["RECOMMENDED", "CONSIDER", "SKIP", "NEEDS_DOCUMENTS"]
    summary: str = Field(min_length=1, max_length=2000)
    hard_blockers: list[QualificationFinding] = Field(default_factory=list, max_length=25)
    soft_risks: list[QualificationFinding] = Field(default_factory=list, max_length=25)
    strengths: list[QualificationFinding] = Field(default_factory=list, max_length=25)


class RawItemSpecs(BaseModel):
    """Raw strings returned by the LLM; normalizers convert them afterwards."""

    model_config = ConfigDict(extra="forbid")

    material: str | None = Field(default=None, description="Material, e.g. Nitril or Latex")
    color: str | None = Field(default=None, description="Colour, e.g. blau or transparent")
    glove_size: str | None = Field(default=None, description="EN 420 size, e.g. M or 8")
    thickness: str | None = Field(
        default=None, description="Thickness in mm or µm if stated; normalized to mm"
    )
    pack_size: str | None = Field(default=None, description="Units per pack/carton if stated")


class TenderTriage(BaseModel):
    """LLM relevance classification for a cleaning/hygiene tender."""

    model_config = ConfigDict(extra="forbid")

    is_relevant: bool = Field(description="True only for cleaning/hygiene procurement")
    confidence: float = Field(ge=0.0, le=1.0, description="Classifier confidence")
    reason: str = Field(min_length=1, max_length=1000)
    matched_cpv_codes: list[str] = Field(
        default_factory=list,
        description="CPV codes explicitly present in the text, not inferred",
    )


_TRIAGE_PROMPT = """You triage German public procurement notices for a B2B supplier
of cleaning and hygiene products (paper towels, gloves, waste bags, cleaning
chemicals). Mark is_relevant=true only when the notice's subject is one of those
product families. Base the decision only on the supplied text and CPV codes.
Do not infer prices, quantities, eligibility or missing CPV codes. Return a short
factual reason and only CPV codes explicitly present in the text."""

_ITEM_PROMPT = """You extract product specifications from German tender/LV text.
Return only what the text supports. Do not invent values, prices, quantities or
totals. Leave a field null when it is not stated. Do not perform arithmetic."""

_QUALIFICATION_PROMPT = """You are a bid/no-bid analyst for a German B2B hygiene
paper trading company. Assess the tender strictly against the supplied company
capability profile and the supplied tender evidence.

Rules:
- Hard blockers are mandatory eligibility conditions the company demonstrably
  cannot meet (Ausschlusskriterien, mandatory references, turnover, years in
  business, mandatory certifications, contract-size caps, forbidden
  subcontracting, required registered seat). Cite the exact German sentence.
- Soft risks are uncertainties or disadvantages that do not automatically
  exclude the bid (tight deadline, missing attachment, unclear volume,
  unfamiliar region, weak category fit).
- Strengths must be supported by the profile or the evidence.
- Never invent references, certifications, turnover, prices or quantities.
- If documents are gated and no eligibility text is available, use
  verdict=NEEDS_DOCUMENTS.
- Score 1-10: 1-2 unusable, 3-4 hard-blocked or very weak, 5-6 consider,
  7-8 good fit, 9-10 excellent fit.
- A hard blocker must also be reflected as verdict=SKIP and fit_score <= 4."""

_QUOTE_PROMPT = """You extract supplier quotations from German or English
supplier e-mails and attachments for a B2B trading company.

Rules:
- Return only values explicitly present in the supplied text/tables.
- Unit prices and totals are net EUR unless the source explicitly says otherwise.
- Keep quantities and prices as decimal strings with a dot decimal separator.
- Capture each table/position row as a line item. Preserve the source position
  number when present.
- Extract MOQ, lead time, payment terms, quotation validity, incoterms, pack size
  and volume price tiers (minimum quantity + unit price) when stated.
- Set confidence between 0 and 1 based on how completely the quote was parsed.
- Add short verbatim source evidence snippets. Never invent values or arithmetic."""


class DeepSeekClient:
    """Thin structured-output wrapper around DeepSeek-Chat."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        temperature: float | None = None,
        chat: Any | None = None,
    ) -> None:
        if chat is None:
            api_key = (
                settings.deepseek_api_key.get_secret_value().strip()
                if settings.deepseek_api_key is not None
                else ""
            )
            if not api_key:
                raise DeepSeekUnavailable("DEEPSEEK_API_KEY is not configured")
            try:
                from langchain_openai import ChatOpenAI
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise DeepSeekUnavailable("langchain-openai is not installed") from exc

            chat = ChatOpenAI(
                model=model or settings.deepseek_chat_model,
                api_key=api_key,
                base_url=settings.deepseek_base_url,
                temperature=settings.deepseek_temperature if temperature is None else temperature,
                max_retries=2,
            )
        self._chat = chat
        self._structured = chat.with_structured_output(RawItemSpecs)
        self._triage_structured = chat.with_structured_output(TenderTriage)
        self._qualification_structured = chat.with_structured_output(QualificationAssessment)
        self._quote_structured = chat.with_structured_output(ExtractedSupplierQuote)

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        model: str | None = None,
    ) -> DeepSeekClient:
        return cls(settings, model=model)

    def extract_item_specs(self, text: str) -> RawItemSpecs:
        """Extract material/colour/size/thickness/pack hints from item text."""

        messages: list[Any] = [
            ("system", _ITEM_PROMPT),
            ("human", text),
        ]
        result = self._structured.invoke(messages)
        if isinstance(result, RawItemSpecs):
            return result
        if isinstance(result, dict):
            return RawItemSpecs.model_validate(result)
        return RawItemSpecs.model_validate(result.model_dump())

    def triage_tender(
        self,
        text: str,
        *,
        cpv_codes: list[str] | None = None,
    ) -> TenderTriage:
        """Classify whether a tender belongs to the hygiene/cleaning portfolio."""

        cpv_line = ", ".join(cpv_codes or []) or "none supplied"
        result = self._triage_structured.invoke(
            [
                ("system", _TRIAGE_PROMPT),
                ("human", f"CPV codes: {cpv_line}\n\nTender text:\n{text}"),
            ]
        )
        if isinstance(result, TenderTriage):
            return result
        if isinstance(result, dict):
            return TenderTriage.model_validate(result)
        return TenderTriage.model_validate(result.model_dump())

    def assess_tender_qualification(
        self,
        *,
        tender_context: str,
        profile_json: str,
        extracted_requirements_json: str,
    ) -> QualificationAssessment:
        """Return a structured bid/no-bid assessment for one tender."""

        result = self._qualification_structured.invoke(
            [
                ("system", _QUALIFICATION_PROMPT),
                (
                    "human",
                    "COMPANY CAPABILITY PROFILE:\n"
                    f"{profile_json}\n\n"
                    "DETERMINISTIC REQUIREMENT EXTRACTION:\n"
                    f"{extracted_requirements_json}\n\n"
                    "TENDER EVIDENCE (German source text):\n"
                    f"{tender_context}",
                ),
            ]
        )
        if isinstance(result, QualificationAssessment):
            return result
        if isinstance(result, dict):
            return QualificationAssessment.model_validate(result)
        return QualificationAssessment.model_validate(result.model_dump())

    def extract_supplier_quote(
        self,
        *,
        content: str,
        context: str,
    ) -> ExtractedSupplierQuote:
        """Extract a structured supplier quotation without inventing values."""

        result = self._quote_structured.invoke(
            [
                ("system", _QUOTE_PROMPT),
                ("human", f"CONTEXT:\n{context}\n\nSUPPLIER QUOTE CONTENT:\n{content}"),
            ]
        )
        if isinstance(result, ExtractedSupplierQuote):
            return result
        if isinstance(result, dict):
            return ExtractedSupplierQuote.model_validate(result)
        return ExtractedSupplierQuote.model_validate(result.model_dump())

    def summarize(self, text: str, *, max_words: int = 120) -> str:
        """Summarize tender text without changing any business data."""

        response = self._chat.invoke(
            [
                (
                    "system",
                    "Summarize German tender text factually. Do not calculate or infer "
                    f"prices. Keep it under {max_words} words.",
                ),
                ("human", text),
            ]
        )
        content = response.content
        if isinstance(content, list):  # multi-part content
            return " ".join(str(part) for part in content)
        return str(content)
