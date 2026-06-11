import json
import unittest

from codex_to_cc_proxy.translator import (
    anthropic_to_responses,
    responses_sse_to_anthropic_message,
    responses_sse_to_anthropic_stream,
)


def sse(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


class TranslatorTests(unittest.TestCase):
    def test_anthropic_text_request_maps_to_responses(self):
        request = {
            "model": "gpt-5.4",
            "system": "Be direct.",
            "messages": [{"role": "user", "content": [{"type": "text", "text": "Say hi"}]}],
            "tools": [
                {
                    "name": "run_shell",
                    "description": "Run a shell command",
                    "input_schema": {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
                }
            ],
            "max_tokens": 64,
        }

        converted = anthropic_to_responses(request, "gpt-5.4")

        self.assertEqual(converted["model"], "gpt-5.4")
        self.assertEqual(converted["instructions"], "Be direct.")
        self.assertEqual(converted["input"][0]["type"], "message")
        self.assertEqual(converted["input"][0]["content"][0], {"type": "input_text", "text": "Say hi"})
        self.assertEqual(converted["tools"][0]["type"], "function")
        self.assertEqual(converted["tools"][0]["name"], "run_shell")
        self.assertEqual(converted["tools"][0]["parameters"]["required"], ["cmd"])
        self.assertEqual(converted["max_output_tokens"], 64)
        self.assertIsNone(converted["reasoning"])
        self.assertEqual(converted["include"], [])
        self.assertFalse(converted["store"])

    def test_anthropic_tool_turn_maps_to_responses_items(self):
        request = {
            "model": "gpt-5.4",
            "messages": [
                {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": "call_1", "name": "run_shell", "input": {"cmd": "pwd"}}],
                },
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "/tmp/project"}],
                },
            ],
        }

        converted = anthropic_to_responses(request, "gpt-5.4")

        self.assertEqual(converted["input"][0]["type"], "function_call")
        self.assertEqual(converted["input"][0]["call_id"], "call_1")
        self.assertEqual(converted["input"][0]["name"], "run_shell")
        self.assertEqual(json.loads(converted["input"][0]["arguments"]), {"cmd": "pwd"})
        self.assertEqual(converted["input"][1], {"type": "function_call_output", "call_id": "call_1", "output": "/tmp/project"})

    def test_request_without_system_gets_default_instructions(self):
        converted = anthropic_to_responses({"model": "gpt-5.5", "messages": [{"role": "user", "content": "hello"}]}, "gpt-5.5")

        self.assertTrue(converted.get("instructions", ""))

    def test_system_role_message_maps_to_instructions_not_input(self):
        request = {
            "model": "gpt-5.5",
            "messages": [
                {"role": "system", "content": [{"type": "text", "text": "System text"}]},
                {"role": "user", "content": "hello"},
            ],
        }

        converted = anthropic_to_responses(request, "gpt-5.5")

        self.assertIn("System text", converted.get("instructions", ""))
        self.assertEqual([item["role"] for item in converted["input"] if item["type"] == "message"], ["user"])

    def test_responses_text_sse_maps_to_anthropic_message(self):
        body = b"".join(
            [
                sse("response.output_text.delta", {"delta": "hel"}),
                sse("response.output_text.delta", {"delta": "lo"}),
                sse("response.completed", {"response": {"id": "resp_1", "usage": {"input_tokens": 4, "output_tokens": 2}}}),
            ]
        )

        message = responses_sse_to_anthropic_message(body, "gpt-5.4")

        self.assertEqual(message["id"], "resp_1")
        self.assertEqual(message["type"], "message")
        self.assertEqual(message["role"], "assistant")
        self.assertEqual(message["model"], "gpt-5.4")
        self.assertEqual(message["content"], [{"type": "text", "text": "hello"}])
        self.assertEqual(message["stop_reason"], "end_turn")
        self.assertEqual(message["usage"], {"input_tokens": 4, "output_tokens": 2})

    def test_responses_function_call_maps_to_anthropic_tool_use(self):
        body = b"".join(
            [
                sse(
                    "response.output_item.done",
                    {"item": {"type": "function_call", "call_id": "call_1", "name": "run_shell", "arguments": "{\"cmd\":\"pwd\"}"}},
                ),
                sse("response.completed", {"response": {"id": "resp_2", "usage": {"input_tokens": 8, "output_tokens": 1}}}),
            ]
        )

        message = responses_sse_to_anthropic_message(body, "gpt-5.4")

        self.assertEqual(message["content"], [{"type": "tool_use", "id": "call_1", "name": "run_shell", "input": {"cmd": "pwd"}}])
        self.assertEqual(message["stop_reason"], "tool_use")

    def test_responses_text_sse_maps_to_anthropic_stream(self):
        body = b"".join(
            [
                sse("response.output_text.delta", {"delta": "hi"}),
                sse("response.completed", {"response": {"id": "resp_3", "usage": {"input_tokens": 1, "output_tokens": 1}}}),
            ]
        )

        stream = responses_sse_to_anthropic_stream(body, "gpt-5.4")

        self.assertIn(b"event: message_start", stream)
        self.assertIn(b"event: content_block_delta", stream)
        self.assertIn(b'"text":"hi"', stream)
        self.assertIn(b"event: message_stop", stream)


if __name__ == "__main__":
    unittest.main()
