import json
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence

DEFAULT_INSTRUCTIONS = "You are a coding assistant operating through Claude Code."
SseEvent = tuple[str, dict]
SseSource = bytes | str | Iterable[bytes | str]


class TranslationError(RuntimeError):
    pass


def anthropic_to_responses(body: Mapping[str, object], default_model: str) -> dict:
    if not isinstance(body, Mapping):
        raise TranslationError("request body must be a JSON object")
    messages_value = body.get("messages")
    messages = [] if messages_value is None else messages_value
    if not isinstance(messages, list):
        raise TranslationError("messages must be an array")
    instructions = build_instructions(body.get("system"), messages)
    tools_value = body.get("tools")
    tools = convert_tools([] if tools_value is None else tools_value)
    converted = {
        "model": body.get("model") or default_model,
        "instructions": instructions,
        "input": convert_messages(messages),
        "store": False,
        "stream": True,
    }
    if tools:
        converted["tools"] = tools
        converted["tool_choice"] = convert_tool_choice(body.get("tool_choice"))
        tool_choice = body.get("tool_choice")
        disable_parallel = isinstance(tool_choice, Mapping) and bool(tool_choice.get("disable_parallel_tool_use"))
        converted["parallel_tool_calls"] = not disable_parallel
    if body.get("max_tokens") is not None:
        converted["max_output_tokens"] = body["max_tokens"]
    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            converted[key] = body[key]
    metadata = body.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise TranslationError("metadata must be an object")
        converted["metadata"] = dict(metadata)
    effort = extract_effort(body.get("output_config"))
    if effort:
        converted["reasoning"] = {"effort": effort}
    return converted


def extract_effort(output_config: object) -> str:
    if not isinstance(output_config, Mapping):
        return ""
    effort = output_config.get("effort")
    if effort == "max":
        return "xhigh"
    if effort in {"none", "low", "medium", "high", "xhigh"}:
        return str(effort)
    return ""


def build_instructions(system: object, messages: Sequence[object]) -> str:
    values = []
    top_level = convert_system(system)
    if top_level:
        values.append(top_level)
    for message in messages:
        if isinstance(message, Mapping) and message.get("role") == "system":
            value = convert_system(message.get("content"))
            if value:
                values.append(value)
    return "\n\n".join(values) if values else DEFAULT_INSTRUCTIONS


def convert_system(system: object) -> str:
    if system is None:
        return ""
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        values = []
        for block in system:
            if isinstance(block, str):
                values.append(block)
            elif isinstance(block, Mapping) and block.get("type") == "text":
                values.append(str(block.get("text", "")))
            else:
                raise TranslationError("system contains an unsupported content block")
        return "\n\n".join(value for value in values if value)
    raise TranslationError("system must be a string or an array of text blocks")


def convert_messages(messages: Sequence[object]) -> list:
    converted = []
    for message in messages:
        if not isinstance(message, Mapping):
            raise TranslationError("each message must be an object")
        role = message.get("role", "user")
        if role == "system":
            continue
        if role not in {"user", "assistant"}:
            raise TranslationError(f"unsupported message role: {role}")
        pending = []
        for block in normalize_content(message.get("content")):
            kind = block.get("type")
            if kind == "tool_use":
                flush_message(converted, str(role), pending)
                pending = []
                converted.append(
                    {
                        "type": "function_call",
                        "call_id": block.get("id") or block.get("tool_use_id") or "",
                        "name": block.get("name") or "",
                        "arguments": compact_json(block.get("input") if block.get("input") is not None else {}),
                    }
                )
            elif kind == "tool_result":
                flush_message(converted, str(role), pending)
                pending = []
                converted.append(
                    {
                        "type": "function_call_output",
                        "call_id": block.get("tool_use_id") or block.get("id") or "",
                        "output": tool_result_output(block.get("content")),
                    }
                )
            elif kind == "image":
                if role != "user":
                    raise TranslationError("image content is only supported in user messages")
                pending.append(convert_image(block))
            elif kind == "text":
                pending.append(
                    {
                        "type": "output_text" if role == "assistant" else "input_text",
                        "text": str(block.get("text", "")),
                    }
                )
            elif kind in {"thinking", "redacted_thinking"}:
                continue
            else:
                raise TranslationError(f"unsupported Anthropic content block type: {kind}")
        flush_message(converted, str(role), pending)
    return converted


def flush_message(converted: list, role: str, content: list) -> None:
    if content:
        converted.append({"type": "message", "role": role, "content": list(content)})


def normalize_content(content: object) -> list:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        normalized = []
        for block in content:
            if isinstance(block, Mapping):
                normalized.append(dict(block))
            elif isinstance(block, str):
                normalized.append({"type": "text", "text": block})
            else:
                raise TranslationError("message content blocks must be objects or strings")
        return normalized
    raise TranslationError("message content must be a string or an array")


def convert_image(block: Mapping[str, object]) -> dict:
    source = block.get("source") or {}
    if not isinstance(source, Mapping):
        raise TranslationError("image source must be an object")
    if source.get("type") == "base64" and source.get("data"):
        media_type = source.get("media_type") or "application/octet-stream"
        return {"type": "input_image", "image_url": f"data:{media_type};base64,{source['data']}"}
    if source.get("type") == "url" and source.get("url"):
        return {"type": "input_image", "image_url": source["url"]}
    raise TranslationError("unsupported image source")


def tool_result_output(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, Mapping) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
            else:
                parts.append(compact_json(block))
        return "\n".join(part for part in parts if part)
    if content is None:
        return ""
    return compact_json(content)


def convert_tools(tools: object) -> list:
    if not isinstance(tools, list):
        raise TranslationError("tools must be an array")
    converted = []
    for tool in tools:
        if not isinstance(tool, Mapping):
            raise TranslationError("each tool must be an object")
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            raise TranslationError("each tool must have a non-empty name")
        schema_value = tool.get("input_schema")
        schema = {"type": "object", "properties": {}} if schema_value is None else schema_value
        if not isinstance(schema, Mapping):
            raise TranslationError(f"tool input_schema must be an object: {name}")
        converted.append(
            {
                "type": "function",
                "name": name,
                "description": str(tool.get("description") or ""),
                "parameters": dict(schema),
            }
        )
    return converted


def convert_tool_choice(tool_choice: object) -> object:
    if not tool_choice:
        return "auto"
    if isinstance(tool_choice, str):
        if tool_choice not in {"auto", "none", "required"}:
            raise TranslationError(f"unsupported tool choice: {tool_choice}")
        return tool_choice
    if not isinstance(tool_choice, Mapping):
        raise TranslationError("tool_choice must be a string or an object")
    kind = tool_choice.get("type")
    if kind == "none":
        return "none"
    if kind == "any":
        return "required"
    if kind == "auto":
        return "auto"
    if kind == "tool":
        name = tool_choice.get("name")
        if not isinstance(name, str) or not name:
            raise TranslationError("tool_choice of type tool requires a name")
        return {"type": "function", "name": name}
    raise TranslationError(f"unsupported tool choice: {kind}")


def responses_sse_to_anthropic_message(body: SseSource, model: str) -> dict:
    return aggregate_response(parse_sse(body), model)


def responses_sse_to_anthropic_stream(body: SseSource, model: str) -> bytes:
    return b"".join(iter_anthropic_stream(iter_sse(body), model))


def parse_sse(body: SseSource) -> list:
    return list(iter_sse(body))


def iter_sse(source: SseSource) -> Iterator[SseEvent]:
    if isinstance(source, bytes):
        lines: Iterable[bytes | str] = source.splitlines()
    elif isinstance(source, str):
        lines = source.splitlines()
    else:
        lines = source
    name = "message"
    data = []
    for raw in lines:
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        line = line.rstrip("\r\n")
        if line == "":
            if data:
                event = decode_sse_event(name, data)
                if event is not None:
                    yield event
            name = "message"
            data = []
        elif line.startswith("event:"):
            name = line[6:].lstrip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        event = decode_sse_event(name, data)
        if event is not None:
            yield event


def decode_sse_event(name: str, data: Sequence[str]) -> SseEvent | None:
    payload = "\n".join(data)
    if payload == "[DONE]":
        return None
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as error:
        raise TranslationError("upstream event JSON is invalid") from error
    if not isinstance(parsed, dict):
        raise TranslationError("upstream event JSON must be an object")
    return name, parsed


def aggregate_response(events: Iterable[SseEvent], model: str) -> dict:
    response_id = f"msg_{int(time.time() * 1000)}"
    delta_text = []
    done_text = []
    tool_uses = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    incomplete_reason = ""
    for raw_name, data in events:
        name = event_name(raw_name, data)
        if name == "response.created":
            response = data.get("response") or {}
            if isinstance(response, Mapping):
                response_id = str(response.get("id") or response_id)
        elif name == "response.output_text.delta":
            delta_text.append(str(data.get("delta", "")))
        elif name == "response.output_item.done":
            item = data.get("item") or data.get("output_item") or {}
            if isinstance(item, Mapping):
                collect_output_item(item, done_text, tool_uses)
        elif name in {"response.completed", "response.incomplete"}:
            response = data.get("response") or data
            if isinstance(response, Mapping):
                response_id = str(response.get("id") or response_id)
                usage_value = response.get("usage") or usage
                if isinstance(usage_value, Mapping):
                    usage = convert_usage(usage_value)
                details = response.get("incomplete_details") or {}
                if isinstance(details, Mapping):
                    incomplete_reason = str(details.get("reason") or "")
        elif name in {"response.failed", "error"}:
            raise TranslationError(extract_upstream_error(data))
    text = "".join(delta_text) if delta_text else "".join(done_text)
    content = []
    if text:
        content.append({"type": "text", "text": text})
    content.extend(tool_uses)
    if not content:
        content.append({"type": "text", "text": ""})
    return {
        "id": response_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason(bool(tool_uses), incomplete_reason),
        "stop_sequence": None,
        "usage": usage,
    }


def collect_output_item(item: Mapping[str, object], done_text: list, tool_uses: list) -> None:
    kind = item.get("type")
    if kind == "message":
        content = item.get("content") or []
        if isinstance(content, list):
            for block in content:
                if isinstance(block, Mapping) and block.get("type") == "output_text":
                    done_text.append(str(block.get("text", "")))
    elif kind in {"function_call", "custom_tool_call"}:
        arguments = item.get("arguments") if kind == "function_call" else item.get("input")
        tool_uses.append(
            {
                "type": "tool_use",
                "id": item.get("call_id") or item.get("id") or "",
                "name": item.get("name") or "",
                "input": parse_arguments(arguments),
            }
        )


def iter_anthropic_stream(events: Iterable[SseEvent], model: str) -> Iterator[bytes]:
    state = StreamState(model)
    for raw_name, data in events:
        name = event_name(raw_name, data)
        for output in state.consume(name, data):
            yield output
    for output in state.finish():
        yield output


class StreamState:
    def __init__(self, model: str):
        self.model = model
        self.response_id = f"msg_{int(time.time() * 1000)}"
        self.started = False
        self.finished = False
        self.next_index = 0
        self.text_blocks = {}
        self.tool_blocks = {}
        self.open_indexes = set()
        self.text_delta_keys = set()
        self.tool_delta_keys = set()
        self.used_tool = False
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self.incomplete_reason = ""

    def consume(self, name: str, data: Mapping[str, object]) -> list:
        output = []
        if self.finished:
            return output
        if name == "response.created":
            response = data.get("response") or {}
            if isinstance(response, Mapping):
                self.response_id = str(response.get("id") or self.response_id)
            output.extend(self.ensure_started())
        elif name == "response.output_text.delta":
            output.extend(self.ensure_started())
            key = self.text_key(data)
            index, created = self.ensure_text_block(key)
            if created:
                output.append(
                    format_sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": index,
                            "content_block": {"type": "text", "text": ""},
                        },
                    )
                )
            delta = str(data.get("delta", ""))
            if delta:
                self.text_delta_keys.add(key)
                output.append(
                    format_sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {"type": "text_delta", "text": delta},
                        },
                    )
                )
        elif name == "response.output_text.done":
            output.extend(self.ensure_started())
            key = self.text_key(data)
            if key not in self.text_delta_keys:
                index, created = self.ensure_text_block(key)
                if created:
                    output.append(
                        format_sse(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": index,
                                "content_block": {"type": "text", "text": ""},
                            },
                        )
                    )
                text = str(data.get("text", ""))
                if text:
                    output.append(
                        format_sse(
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": index,
                                "delta": {"type": "text_delta", "text": text},
                            },
                        )
                    )
        elif name == "response.output_item.added":
            item = data.get("item") or {}
            if isinstance(item, Mapping) and item.get("type") in {"function_call", "custom_tool_call"}:
                output.extend(self.ensure_started())
                output.extend(self.open_tool_block(data, item))
        elif name in {"response.function_call_arguments.delta", "response.custom_tool_call_input.delta"}:
            output.extend(self.ensure_started())
            key = self.tool_key(data)
            if key not in self.tool_blocks:
                return output
            index = self.tool_blocks[key]
            delta = str(data.get("delta", ""))
            if delta:
                self.tool_delta_keys.add(key)
                output.append(
                    format_sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {"type": "input_json_delta", "partial_json": delta},
                        },
                    )
                )
        elif name == "response.output_item.done":
            item = data.get("item") or {}
            if isinstance(item, Mapping):
                output.extend(self.ensure_started())
                if item.get("type") == "message":
                    output.extend(self.emit_done_message(data, item))
                elif item.get("type") in {"function_call", "custom_tool_call"}:
                    key = self.tool_key(data, item)
                    if key not in self.tool_blocks:
                        output.extend(self.open_tool_block(data, item))
                    index = self.tool_blocks[key]
                    if key not in self.tool_delta_keys:
                        arguments = item.get("arguments") or item.get("input") or "{}"
                        output.append(
                            format_sse(
                                "content_block_delta",
                                {
                                    "type": "content_block_delta",
                                    "index": index,
                                    "delta": {
                                        "type": "input_json_delta",
                                        "partial_json": arguments
                                        if isinstance(arguments, str)
                                        else compact_json(arguments),
                                    },
                                },
                            )
                        )
                    output.extend(self.close_index(index))
        elif name in {"response.completed", "response.incomplete"}:
            response = data.get("response") or data
            if isinstance(response, Mapping):
                self.response_id = str(response.get("id") or self.response_id)
                usage = response.get("usage") or {}
                if isinstance(usage, Mapping):
                    self.usage = convert_usage(usage)
                details = response.get("incomplete_details") or {}
                if isinstance(details, Mapping):
                    self.incomplete_reason = str(details.get("reason") or "")
            output.extend(self.complete())
        elif name in {"response.failed", "error"}:
            output.extend(self.ensure_started())
            output.append(
                format_sse(
                    "error",
                    {
                        "type": "error",
                        "error": {"type": "api_error", "message": extract_upstream_error(data)},
                    },
                )
            )
            self.finished = True
        return output

    def ensure_started(self) -> list:
        if self.started:
            return []
        self.started = True
        return [
            format_sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": self.response_id,
                        "type": "message",
                        "role": "assistant",
                        "model": self.model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": 0, "output_tokens": 0},
                    },
                },
            )
        ]

    def ensure_text_block(self, key: object) -> tuple[int, bool]:
        if key in self.text_blocks:
            return self.text_blocks[key], False
        index = self.allocate_index()
        self.text_blocks[key] = index
        self.open_indexes.add(index)
        return index, True

    def open_tool_block(self, data: Mapping[str, object], item: Mapping[str, object]) -> list:
        key = self.tool_key(data, item)
        if key in self.tool_blocks:
            return []
        index = self.allocate_index()
        self.tool_blocks[key] = index
        self.open_indexes.add(index)
        self.used_tool = True
        return [
            format_sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {
                        "type": "tool_use",
                        "id": item.get("call_id") or item.get("id") or "",
                        "name": item.get("name") or "",
                        "input": {},
                    },
                },
            )
        ]

    def emit_done_message(self, data: Mapping[str, object], item: Mapping[str, object]) -> list:
        output = []
        content = item.get("content") or []
        if not isinstance(content, list):
            return output
        for content_index, block in enumerate(content):
            if not isinstance(block, Mapping) or block.get("type") != "output_text":
                continue
            key = (data.get("output_index", 0), content_index)
            if key in self.text_delta_keys:
                continue
            index, created = self.ensure_text_block(key)
            if created:
                output.append(
                    format_sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": index,
                            "content_block": {"type": "text", "text": ""},
                        },
                    )
                )
            text = str(block.get("text", ""))
            if text:
                output.append(
                    format_sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": index,
                            "delta": {"type": "text_delta", "text": text},
                        },
                    )
                )
        return output

    def close_index(self, index: int) -> list:
        if index not in self.open_indexes:
            return []
        self.open_indexes.remove(index)
        return [format_sse("content_block_stop", {"type": "content_block_stop", "index": index})]

    def complete(self) -> list:
        if self.finished:
            return []
        output = self.ensure_started()
        for index in sorted(self.open_indexes):
            output.extend(self.close_index(index))
        output.append(
            format_sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {
                        "stop_reason": stop_reason(self.used_tool, self.incomplete_reason),
                        "stop_sequence": None,
                    },
                    "usage": {"output_tokens": self.usage["output_tokens"]},
                },
            )
        )
        output.append(format_sse("message_stop", {"type": "message_stop"}))
        self.finished = True
        return output

    def finish(self) -> list:
        if self.finished:
            return []
        output = self.ensure_started()
        output.append(
            format_sse(
                "error",
                {
                    "type": "error",
                    "error": {"type": "api_error", "message": "upstream stream ended before completion"},
                },
            )
        )
        self.finished = True
        return output

    def allocate_index(self) -> int:
        index = self.next_index
        self.next_index += 1
        return index

    def text_key(self, data: Mapping[str, object]) -> tuple:
        return data.get("output_index", 0), data.get("content_index", 0)

    def tool_key(self, data: Mapping[str, object], item: Mapping[str, object] | None = None) -> object:
        candidate = data.get("item_id")
        if candidate:
            return candidate
        if item:
            candidate = item.get("id") or item.get("call_id")
            if candidate:
                return candidate
        return data.get("output_index", 0)


def event_name(raw_name: str, data: Mapping[str, object]) -> str:
    if raw_name != "message":
        return raw_name
    value = data.get("type")
    return str(value) if value else raw_name


def parse_arguments(value: object) -> dict:
    if value is None or value == "":
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return {"value": str(value)}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def convert_usage(value: Mapping[str, object]) -> dict:
    return {
        "input_tokens": safe_int(value.get("input_tokens")),
        "output_tokens": safe_int(value.get("output_tokens")),
    }


def safe_int(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def stop_reason(used_tool: bool, incomplete_reason: str) -> str:
    if used_tool:
        return "tool_use"
    if incomplete_reason in {"max_output_tokens", "max_tokens"}:
        return "max_tokens"
    return "end_turn"


def extract_upstream_error(data: Mapping[str, object]) -> str:
    error = data.get("error") or data.get("response") or {}
    if isinstance(error, Mapping):
        nested = error.get("error")
        if isinstance(nested, Mapping):
            error = nested
        message = error.get("message")
        if message:
            return str(message)
    return "upstream response failed"


def format_sse(name: str, data: Mapping[str, object]) -> bytes:
    return f"event: {name}\ndata: {compact_json(data)}\n\n".encode()


def compact_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
