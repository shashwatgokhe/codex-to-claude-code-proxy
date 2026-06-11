import json
import time


DEFAULT_INSTRUCTIONS = "You are a helpful coding assistant."


def anthropic_to_responses(body, default_model):
    messages = body.get("messages") or []
    instructions = build_instructions(body.get("system"), messages)
    converted = {
        "model": body.get("model") or default_model,
        "instructions": instructions,
        "input": convert_messages(messages),
        "tools": convert_tools(body.get("tools") or []),
        "tool_choice": convert_tool_choice(body.get("tool_choice")),
        "parallel_tool_calls": True,
        "reasoning": None,
        "store": False,
        "stream": True,
        "include": [],
    }
    if body.get("max_tokens") is not None:
        converted["max_output_tokens"] = body["max_tokens"]
    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            converted[key] = body[key]
    if body.get("metadata") is not None:
        converted["client_metadata"] = body["metadata"]
    return converted


def build_instructions(system, messages):
    values = []
    top_level = convert_system(system)
    if top_level:
        values.append(top_level)
    for message in messages:
        if message.get("role") == "system":
            value = convert_system(message.get("content"))
            if value:
                values.append(value)
    return "\n\n".join(values) if values else DEFAULT_INSTRUCTIONS


def convert_system(system):
    if system is None:
        return ""
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        values = []
        for block in system:
            if isinstance(block, str):
                values.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                values.append(str(block.get("text", "")))
        return "\n\n".join(value for value in values if value)
    return str(system)


def convert_messages(messages):
    converted = []
    for message in messages:
        role = message.get("role", "user")
        if role == "system":
            continue
        pending = []
        for block in normalize_content(message.get("content")):
            kind = block.get("type")
            if kind == "tool_use":
                flush_message(converted, role, pending)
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
                flush_message(converted, role, pending)
                pending = []
                converted.append(
                    {
                        "type": "function_call_output",
                        "call_id": block.get("tool_use_id") or block.get("id") or "",
                        "output": tool_result_output(block.get("content")),
                    }
                )
            elif kind == "image":
                image = convert_image(block)
                if image:
                    pending.append(image)
            elif kind == "text":
                pending.append({"type": "output_text" if role == "assistant" else "input_text", "text": str(block.get("text", ""))})
            elif kind in ("thinking", "redacted_thinking"):
                continue
            else:
                pending.append({"type": "output_text" if role == "assistant" else "input_text", "text": compact_json(block)})
        flush_message(converted, role, pending)
    return converted


def flush_message(converted, role, content):
    if not content:
        return
    converted.append({"type": "message", "role": role, "content": list(content)})


def normalize_content(content):
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [block if isinstance(block, dict) else {"type": "text", "text": str(block)} for block in content]
    return [{"type": "text", "text": str(content)}]


def convert_image(block):
    source = block.get("source") or {}
    if source.get("type") == "base64" and source.get("data"):
        media_type = source.get("media_type") or "application/octet-stream"
        return {"type": "input_image", "image_url": f"data:{media_type};base64,{source['data']}"}
    if source.get("type") == "url" and source.get("url"):
        return {"type": "input_image", "image_url": source["url"]}
    return None


def tool_result_output(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
            else:
                parts.append(compact_json(block))
        return "\n".join(part for part in parts if part)
    if content is None:
        return ""
    return compact_json(content)


def convert_tools(tools):
    converted = []
    for tool in tools:
        converted.append(
            {
                "type": "function",
                "name": tool.get("name") or "",
                "description": tool.get("description") or "",
                "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
            }
        )
    return converted


def convert_tool_choice(tool_choice):
    if not tool_choice:
        return "auto"
    if isinstance(tool_choice, str):
        return tool_choice
    kind = tool_choice.get("type")
    if kind == "none":
        return "none"
    if kind == "any":
        return "required"
    if kind == "tool":
        return {"type": "function", "name": tool_choice.get("name") or ""}
    return "auto"


def responses_sse_to_anthropic_message(body, model):
    return aggregate_response(parse_sse(body), model)


def responses_sse_to_anthropic_stream(body, model):
    message = responses_sse_to_anthropic_message(body, model)
    output = []
    start = {
        "type": "message_start",
        "message": {
            "id": message["id"],
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": message["usage"].get("input_tokens", 0), "output_tokens": 0},
        },
    }
    output.append(format_sse("message_start", start))
    for index, block in enumerate(message["content"]):
        if block["type"] == "text":
            output.append(format_sse("content_block_start", {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}}))
            if block["text"]:
                output.append(format_sse("content_block_delta", {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": block["text"]}}))
            output.append(format_sse("content_block_stop", {"type": "content_block_stop", "index": index}))
        elif block["type"] == "tool_use":
            output.append(
                format_sse(
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": index,
                        "content_block": {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}},
                    },
                )
            )
            output.append(
                format_sse(
                    "content_block_delta",
                    {"type": "content_block_delta", "index": index, "delta": {"type": "input_json_delta", "partial_json": compact_json(block.get("input") or {})}},
                )
            )
            output.append(format_sse("content_block_stop", {"type": "content_block_stop", "index": index}))
    output.append(
        format_sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": message["usage"].get("output_tokens", 0)},
            },
        )
    )
    output.append(format_sse("message_stop", {"type": "message_stop"}))
    return b"".join(output)


def parse_sse(body):
    text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)
    events = []
    name = "message"
    data = []
    for raw in text.splitlines():
        line = raw.strip("\r")
        if line == "":
            if data:
                payload = "\n".join(data)
                if payload != "[DONE]":
                    events.append((name, json.loads(payload)))
            name = "message"
            data = []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
    if data:
        payload = "\n".join(data)
        if payload != "[DONE]":
            events.append((name, json.loads(payload)))
    return events


def aggregate_response(events, model):
    response_id = f"msg_{int(time.time() * 1000)}"
    delta_text = []
    done_text = []
    tool_uses = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    for name, data in events:
        if name == "response.output_text.delta":
            delta_text.append(str(data.get("delta", "")))
        elif name == "response.output_item.done":
            item = data.get("item") or data.get("output_item") or {}
            collect_output_item(item, done_text, tool_uses)
        elif name == "response.completed":
            response = data.get("response") or data
            response_id = response.get("id") or response_id
            usage = convert_usage(response.get("usage") or usage)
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
        "stop_reason": "tool_use" if tool_uses else "end_turn",
        "stop_sequence": None,
        "usage": usage,
    }


def collect_output_item(item, done_text, tool_uses):
    kind = item.get("type")
    if kind == "message":
        for block in item.get("content") or []:
            if block.get("type") == "output_text":
                done_text.append(str(block.get("text", "")))
    elif kind == "function_call":
        tool_uses.append({"type": "tool_use", "id": item.get("call_id") or item.get("id") or "", "name": item.get("name") or "", "input": parse_arguments(item.get("arguments"))})
    elif kind == "custom_tool_call":
        tool_uses.append({"type": "tool_use", "id": item.get("call_id") or item.get("id") or "", "name": item.get("name") or "", "input": parse_arguments(item.get("input"))})


def parse_arguments(value):
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {"value": str(value)}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def convert_usage(value):
    return {"input_tokens": int(value.get("input_tokens") or 0), "output_tokens": int(value.get("output_tokens") or 0)}


def format_sse(name, data):
    return f"event: {name}\ndata: {compact_json(data)}\n\n".encode()


def compact_json(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
