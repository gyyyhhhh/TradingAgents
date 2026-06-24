"""Prompt-level structured output emulation for compatible chat models.

Some OpenAI-compatible relays do not support native JSON schema parsing or
LangChain tool-call parsing reliably. This adapter keeps the same public
``with_structured_output`` shape by asking the model for JSON only, parsing it
locally, and validating it with the target Pydantic schema.
"""

from __future__ import annotations

import json
import os
import re
from enum import Enum
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel


def _schema_json(schema: type[BaseModel]) -> str:
    if hasattr(schema, "model_json_schema"):
        payload = schema.model_json_schema()
    else:
        payload = schema.schema()
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _metric(event: str, agent_name: str) -> None:
    try:
        from tradingagents.agents.utils.structured import record_structured_metric

        record_structured_metric(event, agent_name)
    except Exception:
        pass


def _schema_contract(schema: type[BaseModel]) -> str:
    """Return a compact output contract for prompt-emulated JSON mode.

    Full JSON Schema is useful for machines, but it costs a lot of prompt
    budget when pasted into every relay call. The local Pydantic validation
    below remains the real guardrail; this compact contract gives the model
    just the field names, allowed values, and short instructions it needs.
    Set TRADINGAGENTS_STRUCTURED_SCHEMA_MODE=full to restore the raw schema.
    """
    if os.environ.get("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE", "").lower() == "full":
        return _schema_json(schema)

    fields = getattr(schema, "model_fields", None) or getattr(schema, "__fields__", {})
    lines = [
        f"Return one JSON object for {schema.__name__}.",
        "Use exactly these keys; every listed key must be present.",
        "No markdown, comments, or extra keys.",
        "Optional means the value may be null; it does not mean the key may be omitted.",
    ]
    for name, field in fields.items():
        annotation = getattr(field, "annotation", None) or getattr(field, "outer_type_", Any)
        required = _is_required(field)
        description = _field_description(field)
        desc = _shorten(description, max_chars=260)
        requirement = "required" if required else "optional"
        lines.append(f'- "{name}" ({_type_contract(annotation)}, {requirement}): {desc}')
    return "\n".join(lines)


def _is_required(field: Any) -> bool:
    if hasattr(field, "is_required"):
        return bool(field.is_required())
    return bool(getattr(field, "required", False))


def _field_description(field: Any) -> str:
    description = getattr(field, "description", None)
    if description:
        return str(description)
    field_info = getattr(field, "field_info", None)
    description = getattr(field_info, "description", None)
    return str(description or "No additional description.")


def _shorten(text: str, *, max_chars: int) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    truncated = cleaned[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;.")
    return f"{truncated}."


def _type_contract(annotation: Any) -> str:
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin in (Union, UnionType):
        non_null = [arg for arg in args if arg is not type(None)]
        if len(non_null) == 1:
            return f"{_type_contract(non_null[0])} or null"
        return " or ".join(_type_contract(arg) for arg in non_null)
    if origin is Literal:
        return "one of " + ", ".join(repr(arg) for arg in args)
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        values = [member.value for member in annotation]
        return "one of " + ", ".join(repr(value) for value in values)
    if annotation in (str, int, float, bool):
        return annotation.__name__
    if origin in (list, tuple, set):
        inner = _type_contract(args[0]) if args else "any"
        return f"array of {inner}"
    return getattr(annotation, "__name__", str(annotation))


def _validate(schema: type[BaseModel], value: Any) -> BaseModel:
    _validate_exact_keys(schema, value)
    if isinstance(value, schema):
        return value
    if hasattr(schema, "model_validate"):
        return schema.model_validate(value)
    return schema.parse_obj(value)


def _validate_exact_keys(schema: type[BaseModel], value: Any) -> None:
    if os.environ.get("TRADINGAGENTS_STRUCTURED_STRICT_KEYS", "true").lower() in {"0", "false", "no", "off"}:
        return
    if not isinstance(value, dict):
        return
    fields = getattr(schema, "model_fields", None) or getattr(schema, "__fields__", {})
    expected = set(fields.keys())
    actual = set(value.keys())
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    problems = []
    if missing:
        problems.append(f"missing fields: {', '.join(missing)}")
    if extra:
        problems.append(f"extra fields: {', '.join(extra)}")
    if problems:
        raise ValueError(f"structured validation key mismatch for {schema.__name__}: {'; '.join(problems)}")


def _response_text(response: Any) -> str:
    content = response.content if hasattr(response, "content") else response
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    return str(content)


def _extract_json_payload(text: str) -> Any:
    cleaned = text.strip()
    candidates = [cleaned]

    for match in re.finditer(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE):
        candidates.append(match.group(1).strip())

    balanced = _first_balanced_json(cleaned)
    if balanced:
        candidates.append(balanced)

    last_error: Exception | None = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except Exception as exc:
            last_error = exc
    raise ValueError(f"could not parse JSON from model response: {last_error}")


def _first_balanced_json(text: str) -> str | None:
    start = -1
    opening = ""
    for i, char in enumerate(text):
        if char in "{[":
            start = i
            opening = char
            break
    if start < 0:
        return None

    closing = "}" if opening == "{" else "]"
    stack = []
    in_string = False
    escape = False
    for i, char in enumerate(text[start:], start=start):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == opening:
            stack.append(char)
        elif char == closing:
            stack.pop()
            if not stack:
                return text[start:i + 1]
    return None


class PromptStructuredOutputRunnable:
    """Runnable returned by emulated ``with_structured_output``.

    It intentionally mirrors the only LangChain surface the agents need:
    an ``invoke`` method that returns a Pydantic instance.
    """

    def __init__(self, llm: Any, schema: type[BaseModel], agent_name: str = "Structured Output"):
        self.llm = llm
        self.schema = schema
        self.agent_name = agent_name
        self.instruction = (
            "You must respond with valid JSON only. Do not include markdown, "
            "code fences, commentary, or extra keys. The JSON must validate "
            f"locally against this Pydantic schema named {schema.__name__}.\n"
            f"{_schema_contract(schema)}"
        )

    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> BaseModel:
        _metric("structured_emulation_attempts", self.agent_name)
        structured_prompt = self._with_instruction(input)
        try:
            response = self.llm.invoke(structured_prompt, config=config, **kwargs)
        except Exception:
            _metric("structured_emulation_failures", self.agent_name)
            raise
        text = _response_text(response)
        try:
            result = _validate(self.schema, _extract_json_payload(text))
            _metric("structured_emulation_successes", self.agent_name)
            return result
        except Exception as first_error:
            _metric("structured_repair_attempts", self.agent_name)
            _metric(_repair_metric_name(first_error), self.agent_name)
            repair_prompt = self._with_repair_request(structured_prompt, text, first_error)
            try:
                repaired = self.llm.invoke(repair_prompt, config=config, **kwargs)
                repaired_text = _response_text(repaired)
                result = _validate(self.schema, _extract_json_payload(repaired_text))
                _metric("structured_repair_successes", self.agent_name)
                _metric("structured_emulation_successes", self.agent_name)
                return result
            except Exception:
                _metric("structured_repair_failures", self.agent_name)
                _metric("structured_emulation_failures", self.agent_name)
                raise

    def _with_instruction(self, input: Any) -> Any:
        if isinstance(input, list):
            if input and isinstance(input[0], dict):
                return [{"role": "system", "content": self.instruction}, *input]
            return [SystemMessage(content=self.instruction), *input]
        if hasattr(input, "to_messages"):
            return [SystemMessage(content=self.instruction), *input.to_messages()]
        return [
            SystemMessage(content=self.instruction),
            HumanMessage(content=str(input)),
        ]

    def _with_repair_request(self, prompt: Any, bad_output: str, error: Exception) -> Any:
        repair = (
            "The previous answer failed local JSON validation. "
            f"Validation/parsing error: {error}. "
            "Return corrected JSON only, using the exact schema above."
        )
        if isinstance(prompt, list):
            if prompt and isinstance(prompt[0], dict):
                return [
                    *prompt,
                    {"role": "assistant", "content": bad_output},
                    {"role": "user", "content": repair},
                ]
            return [*prompt, AIMessage(content=bad_output), HumanMessage(content=repair)]
        return [
            SystemMessage(content=self.instruction),
            HumanMessage(content=str(prompt)),
            AIMessage(content=bad_output),
            HumanMessage(content=repair),
        ]


def _repair_metric_name(exc: Exception) -> str:
    text = str(exc).lower()
    if "missing fields" in text:
        return "structured_missing_field_repairs"
    if "extra fields" in text:
        return "structured_extra_field_repairs"
    if "key mismatch" in text:
        return "structured_key_mismatch_repairs"
    if "json" in text or "parse" in text:
        return "structured_json_parse_repairs"
    if "validation" in text or "pydantic" in text:
        return "structured_pydantic_repairs"
    return "structured_other_repairs"
