"""Map Nova ask_user questions to ACP form elicitation schemas."""

from __future__ import annotations

import json
from typing import Any

from acp.schema import (
    ElicitationMultiSelectPropertySchema,
    ElicitationSchema,
    ElicitationStringPropertySchema,
    StringMultiSelectItems,
)


def supports_form_elicitation(client_capabilities: Any) -> bool:
    """Return whether the client advertised form elicitation support.

    Args:
        client_capabilities: ACP ``ClientCapabilities`` model or raw dict.

    Returns:
        True when ``elicitation.form`` is present.
    """
    if client_capabilities is None:
        return False
    elicitation = (
        client_capabilities.get("elicitation")
        if isinstance(client_capabilities, dict)
        else getattr(client_capabilities, "elicitation", None)
    )
    if elicitation is None:
        return False
    form = (
        elicitation.get("form")
        if isinstance(elicitation, dict)
        else getattr(elicitation, "form", None)
    )
    return form is not None


def questions_from_payload(payload: object) -> list[dict[str, Any]] | None:
    """Extract question dicts from a JSON string or dict payload.

    Args:
        payload: ``{"questions": [...]}`` as a dict or JSON string.

    Returns:
        Question dicts, or None when the payload is not a question batch.
    """
    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            return None
    elif isinstance(payload, dict):
        parsed = payload
    else:
        return None
    questions = parsed.get("questions") if isinstance(parsed, dict) else None
    if not isinstance(questions, list):
        return None
    cleaned = [item for item in questions if isinstance(item, dict)]
    return cleaned or None


def parse_questions(message: str) -> list[dict[str, Any]] | None:
    """Extract question dicts from a ``data-nova-input-required`` payload.

    Args:
        message: JSON string emitted by Nova for the input-required frame.

    Returns:
        Normalized-shape question dicts, or None when the payload is not a
        question batch.
    """
    return questions_from_payload(message)


def build_elicitation_schema(questions: list[dict[str, Any]]) -> ElicitationSchema:
    """Build an ACP elicitation form schema from Nova questions.

    Args:
        questions: Question dicts from Nova's ``ask_user`` tool.

    Returns:
        Form schema with one property per question id.
    """
    properties: dict[str, Any] = {}
    required: list[str] = []
    for index, question in enumerate(questions):
        qid = str(question.get("id") or f"q{index}")
        title = str(question.get("header") or qid)
        description = str(question.get("question") or "")
        default = str(question.get("default") or "")
        input_type = str(question.get("input_type") or "text").lower()
        options = _option_labels(question)
        if input_type == "select" and options:
            if question.get("multiple"):
                properties[qid] = ElicitationMultiSelectPropertySchema(
                    type="array",
                    title=title,
                    description=description,
                    items=StringMultiSelectItems(type="string", enum=options),
                    default=[default] if default in options else None,
                )
            else:
                properties[qid] = ElicitationStringPropertySchema(
                    type="string",
                    title=title,
                    description=description,
                    enum=options,
                    default=default if default in options else None,
                )
        else:
            properties[qid] = ElicitationStringPropertySchema(
                type="string",
                title=title,
                description=description,
                default=default or None,
            )
        if bool(question.get("required", True)):
            required.append(qid)
    return ElicitationSchema(
        type="object",
        title="Nova questions",
        properties=properties,
        required=required or None,
    )


def format_question_answers(
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    *,
    cancelled: bool = False,
) -> str:
    """Format elicitation answers the same way Nova Web submits ask_user replies.

    Args:
        questions: Question dicts from the input-required payload.
        answers: Elicitation response content keyed by question id.
        cancelled: Whether the user declined or cancelled the elicitation.

    Returns:
        Q/A transcript text for the follow-up Nova turn.
    """
    lines: list[str] = []
    for index, question in enumerate(questions):
        qid = str(question.get("id") or f"q{index}")
        lines.append(f"Q ({qid}): {question.get('question', '')}")
        if cancelled:
            lines.append("A: [cancelled by user]")
        else:
            lines.append(f"A: {_format_answer(answers.get(qid))}")
        lines.append("")
    return "\n".join(lines).strip()


def format_questions_prompt(questions: list[dict[str, Any]]) -> str:
    """Render questions as readable text for clients without elicitation.

    Args:
        questions: Question dicts from the input-required payload.

    Returns:
        Markdown-ish prompt listing questions and select options.
    """
    blocks: list[str] = []
    for question in questions:
        header = str(question.get("header") or question.get("id") or "Question")
        lines = [f"{header}: {question.get('question', '')}"]
        options = question.get("options")
        if isinstance(options, list):
            for option in options:
                if not isinstance(option, dict) or not option.get("label"):
                    continue
                detail = str(option.get("description") or "").strip()
                suffix = f" - {detail}" if detail else ""
                lines.append(f"- {option['label']}{suffix}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _option_labels(question: dict[str, Any]) -> list[str]:
    raw = question.get("options")
    if not isinstance(raw, list):
        return []
    return [
        str(item.get("label"))
        for item in raw
        if isinstance(item, dict) and item.get("label")
    ]


def _format_answer(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)
