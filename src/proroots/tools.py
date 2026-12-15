"""Zero-boilerplate tool decorators and JSON Schema inference for Proroots."""

from __future__ import annotations

import dataclasses
import inspect
import json
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

from .types import ClientToolDef


@dataclass(slots=True)
class BoundTool:
    """Pairs a schema-inferred :class:`ClientToolDef` with a callable handler."""

    definition: ClientToolDef
    handler: Callable[[dict[str, Any]], Any]


def _type_to_schema(annotation: Any) -> dict[str, Any]:
    if annotation is inspect.Parameter.empty or annotation is Any:
        return {}
    if annotation is str:
        return {"type": "string"}
    if annotation is bool:
        return {"type": "boolean"}
    if annotation is int:
        return {"type": "integer"}
    if annotation is float:
        return {"type": "number"}
    if annotation is type(None):
        return {"type": "null"}

    # Pydantic v2 BaseModel (duck-typed so pydantic stays an optional dependency).
    model_json_schema = getattr(annotation, "model_json_schema", None)
    if callable(model_json_schema):
        return dict(model_json_schema())

    # Dataclass type.
    if dataclasses.is_dataclass(annotation) and isinstance(annotation, type):
        return _dataclass_to_schema(annotation)

    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin is Literal:
        vals = list(args)
        schema: dict[str, Any] = {"enum": vals}
        if vals and all(isinstance(v, str) for v in vals):
            schema["type"] = "string"
        elif vals and all(isinstance(v, bool) for v in vals):
            schema["type"] = "boolean"
        elif vals and all(isinstance(v, int) for v in vals):
            schema["type"] = "integer"
        return schema

    if origin in (Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1:
            return _type_to_schema(non_none[0])
        return {"anyOf": [_type_to_schema(a) for a in non_none]}

    if origin in (list, set, tuple):
        item_schema = _type_to_schema(args[0]) if args else {}
        return {"type": "array", "items": item_schema}

    if origin is dict:
        val_schema = _type_to_schema(args[1]) if len(args) >= 2 else {}
        out: dict[str, Any] = {"type": "object"}
        if val_schema:
            out["additionalProperties"] = val_schema
        return out

    return {"type": "object"}


def _dataclass_to_schema(cls: type[Any]) -> dict[str, Any]:
    hints = get_type_hints(cls)
    props: dict[str, Any] = {}
    required: list[str] = []
    for f in dataclasses.fields(cls):
        ann = hints.get(f.name, f.type)
        props[f.name] = _type_to_schema(ann)
        has_default = (
            f.default is not dataclasses.MISSING
            or f.default_factory is not dataclasses.MISSING
        )
        if not has_default and not _is_optional(ann):
            required.append(f.name)
    out: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


def _is_optional(annotation: Any) -> bool:
    origin = get_origin(annotation)
    return origin in (Union, types.UnionType) and type(None) in get_args(annotation)


def schema_for(target: dict[str, Any] | type[Any]) -> dict[str, Any]:
    """Convert a JSON Schema dict, Pydantic ``BaseModel``, or ``dataclass`` to JSON Schema."""
    if isinstance(target, dict):
        return target
    return _type_to_schema(target)


def validate_structured(value: Any, target: dict[str, Any] | type[Any] | None) -> Any:
    """Validate/parse structured JSON output into a Pydantic model or dataclass when provided."""
    if value is None or target is None or isinstance(target, dict):
        return value
    model_validate = getattr(target, "model_validate", None)
    if callable(model_validate):
        return model_validate(value)
    if dataclasses.is_dataclass(target) and isinstance(target, type) and isinstance(value, dict):
        field_names = {f.name for f in dataclasses.fields(target)}
        return target(**{k: v for k, v in value.items() if k in field_names})
    return value


def tool_from_callable(
    fn: Callable[..., Any],
    *,
    name: str | None = None,
    description: str | None = None,
) -> BoundTool:
    """Build a :class:`BoundTool` from any typed sync or async Python function."""
    if isinstance(fn, BoundTool):
        return fn
    existing = getattr(fn, "__proroots_tool__", None)
    if isinstance(existing, BoundTool):
        return existing

    tool_name = name or getattr(fn, "__name__", "tool")
    doc = inspect.getdoc(fn) or ""
    tool_desc = description if description is not None else (doc.splitlines()[0].strip() if doc else tool_name)

    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}

    props: dict[str, Any] = {}
    required: list[str] = []
    param_names: list[str] = []
    accepts_kwargs = False

    for pname, param in sig.parameters.items():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            accepts_kwargs = True
            continue
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            continue
        param_names.append(pname)
        ann = hints.get(pname, param.annotation)
        props[pname] = _type_to_schema(ann)
        if param.default is inspect.Parameter.empty and not _is_optional(ann):
            required.append(pname)

    schema: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required

    async def _wrapped(args: dict[str, Any]) -> str:
        call_kwargs = dict(args) if accepts_kwargs else {k: args[k] for k in param_names if k in args}
        res = fn(**call_kwargs)
        if inspect.isawaitable(res):
            res = await res
        if isinstance(res, str):
            return res
        if dataclasses.is_dataclass(res) and not isinstance(res, type):
            return json.dumps(dataclasses.asdict(res))
        model_dump = getattr(res, "model_dump", None)
        if callable(model_dump):
            return json.dumps(model_dump())
        return json.dumps(res)

    return BoundTool(
        definition=ClientToolDef(name=tool_name, description=tool_desc, schema=schema),
        handler=_wrapped,
    )


def tool(
    fn: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
) -> Any:
    """Decorator marking a sync or async Python function as a Proroots client tool.

    Infers JSON Schema directly from Python type annotations and docstring::

        @tool
        def lookup_ticket(ticket_id: str, include_logs: bool = False) -> str:
            \"\"\"Fetch ticket details by ID.\"\"\"
            ...
    """

    def _decorate(func: Callable[..., Any]) -> Callable[..., Any]:
        bound = tool_from_callable(func, name=name, description=description)
        setattr(func, "__proroots_tool__", bound)
        return func

    if fn is not None:
        return _decorate(fn)
    return _decorate
