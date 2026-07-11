import json
import unittest
from pathlib import Path

from codex_to_claude_code_proxy.translator import (
    TranslationError,
    anthropic_to_responses,
    parse_sse,
    responses_sse_to_anthropic_message,
    responses_sse_to_anthropic_stream,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load_json(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def load_bytes(name):
    return (FIXTURES / name).read_bytes()


def events(*values):
    return "".join(
        f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n" for name, payload in values
    ).encode()


class RequestTranslationTests(unittest.TestCase):
    def test_text_fixture_maps_to_a_responses_request(self):
        converted = anthropic_to_responses(load_json("anthropic_text_request.json"), "gpt-5.6")

        self.assertEqual(converted["model"], "gpt-5.6")
        self.assertEqual(converted["instructions"], "Be precise.")
        self.assertEqual(converted["input"][0]["content"][0], {"type": "input_text", "text": "Return a greeting."})
        self.assertEqual(converted["tools"][0]["type"], "function")
        self.assertEqual(converted["tools"][0]["parameters"]["required"], ["cmd"])
        self.assertEqual(converted["max_output_tokens"], 1024)
        self.assertEqual(converted["metadata"], {"user_id": "redacted-user"})
        self.assertNotIn("client_metadata", converted)
        self.assertTrue(converted["stream"])
        self.assertFalse(converted["store"])

    def test_tool_turn_fixture_maps_to_responses_items(self):
        converted = anthropic_to_responses(load_json("anthropic_tool_turn.json"), "gpt-5.6")

        self.assertEqual(converted["input"][0]["type"], "function_call")
        self.assertEqual(converted["input"][0]["call_id"], "call_redacted")
        self.assertEqual(json.loads(converted["input"][0]["arguments"]), {"cmd": "pwd"})
        self.assertEqual(
            converted["input"][1],
            {
                "type": "function_call_output",
                "call_id": "call_redacted",
                "output": "/redacted/project",
            },
        )

    def test_output_effort_maps_to_openai_reasoning_effort(self):
        body = {
            "model": "gpt-5.6",
            "messages": [{"role": "user", "content": "hello"}],
            "output_config": {"effort": "max"},
        }

        converted = anthropic_to_responses(body, "gpt-5.6")

        self.assertEqual(converted["reasoning"], {"effort": "xhigh"})

    def test_base64_images_map_to_responses_image_inputs(self):
        body = {
            "model": "gpt-5.6",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": "cmVkYWN0ZWQ=",
                            },
                        }
                    ],
                }
            ],
        }

        converted = anthropic_to_responses(body, "gpt-5.6")

        self.assertEqual(
            converted["input"][0]["content"][0],
            {"type": "input_image", "image_url": "data:image/png;base64,cmVkYWN0ZWQ="},
        )

    def test_thinking_history_is_ignored_without_exposing_private_reasoning(self):
        body = {
            "model": "gpt-5.6",
            "messages": [
                {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "redacted"},
                        {"type": "text", "text": "visible"},
                    ],
                }
            ],
        }

        converted = anthropic_to_responses(body, "gpt-5.6")

        self.assertEqual(converted["input"][0]["content"], [{"type": "output_text", "text": "visible"}])

    def test_unsupported_content_blocks_fail_explicitly(self):
        body = {
            "model": "gpt-5.6",
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "document", "source": {"type": "text", "data": "redacted"}}],
                }
            ],
        }

        with self.assertRaisesRegex(TranslationError, "document"):
            anthropic_to_responses(body, "gpt-5.6")

    def test_defaults_and_optional_sampling_values_map_cleanly(self):
        converted = anthropic_to_responses(
            {
                "messages": [{"role": "user", "content": "hello"}],
                "temperature": 0.2,
                "top_p": 0.8,
            },
            "gpt-5.6",
        )

        self.assertEqual(converted["model"], "gpt-5.6")
        self.assertTrue(converted["instructions"])
        self.assertEqual(converted["temperature"], 0.2)
        self.assertEqual(converted["top_p"], 0.8)
        self.assertNotIn("tools", converted)
        self.assertNotIn("reasoning", converted)

    def test_system_role_messages_join_top_level_instructions(self):
        converted = anthropic_to_responses(
            {
                "system": "First.",
                "messages": [
                    {"role": "system", "content": [{"type": "text", "text": "Second."}]},
                    {"role": "user", "content": "hello"},
                ],
            },
            "gpt-5.6",
        )

        self.assertEqual(converted["instructions"], "First.\n\nSecond.")
        self.assertEqual(len(converted["input"]), 1)

    def test_tool_result_lists_preserve_text_and_structured_blocks(self):
        converted = anthropic_to_responses(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "call_redacted",
                                "content": ["one", {"type": "text", "text": "two"}, {"value": 3}],
                            }
                        ],
                    }
                ]
            },
            "gpt-5.6",
        )

        self.assertEqual(converted["input"][0]["output"], 'one\ntwo\n{"value":3}')

    def test_url_images_map_to_responses_image_inputs(self):
        converted = anthropic_to_responses(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {"type": "url", "url": "https://example.com/redacted.png"},
                            }
                        ],
                    }
                ]
            },
            "gpt-5.6",
        )

        self.assertEqual(
            converted["input"][0]["content"][0]["image_url"],
            "https://example.com/redacted.png",
        )

    def test_tool_choices_and_parallel_control_map_to_responses_values(self):
        tool = {"name": "noop", "input_schema": {"type": "object"}}
        cases = [
            ({"type": "none"}, "none"),
            ({"type": "any"}, "required"),
            ({"type": "auto"}, "auto"),
            ({"type": "tool", "name": "noop"}, {"type": "function", "name": "noop"}),
            ("required", "required"),
        ]
        for choice, expected in cases:
            with self.subTest(choice=choice):
                converted = anthropic_to_responses(
                    {
                        "messages": [{"role": "user", "content": "hello"}],
                        "tools": [tool],
                        "tool_choice": choice,
                    },
                    "gpt-5.6",
                )
                self.assertEqual(converted["tool_choice"], expected)
        converted = anthropic_to_responses(
            {
                "messages": [{"role": "user", "content": "hello"}],
                "tools": [tool],
                "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
            },
            "gpt-5.6",
        )
        self.assertFalse(converted["parallel_tool_calls"])

    def test_invalid_request_shapes_fail_with_specific_errors(self):
        cases = [
            ([], "JSON object"),
            ({"messages": {}}, "messages"),
            ({"messages": ["bad"]}, "each message"),
            ({"messages": [{"role": "invalid", "content": "x"}]}, "role"),
            ({"messages": [{"role": "user", "content": 3}]}, "message content"),
            ({"messages": [], "metadata": []}, "metadata"),
            ({"messages": [], "system": 3}, "system"),
            ({"messages": [], "system": [{"type": "image"}]}, "system"),
            ({"messages": [], "tools": {}}, "tools"),
            ({"messages": [], "tools": [{}]}, "name"),
            ({"messages": [], "tools": [{"name": "bad", "input_schema": []}]}, "input_schema"),
        ]
        for body, message in cases:
            with self.subTest(body=body), self.assertRaisesRegex(TranslationError, message):
                anthropic_to_responses(body, "gpt-5.6")

    def test_invalid_image_and_tool_choice_shapes_fail_explicitly(self):
        invalid_images = [
            {"role": "assistant", "content": [{"type": "image", "source": {"type": "url", "url": "x"}}]},
            {"role": "user", "content": [{"type": "image", "source": []}]},
            {"role": "user", "content": [{"type": "image", "source": {"type": "url"}}]},
        ]
        for message in invalid_images:
            with self.subTest(message=message), self.assertRaises(TranslationError):
                anthropic_to_responses({"messages": [message]}, "gpt-5.6")
        tool = {"name": "noop", "input_schema": {"type": "object"}}
        for choice in ["invalid", 3, {"type": "tool"}, {"type": "future"}]:
            with self.subTest(choice=choice), self.assertRaises(TranslationError):
                anthropic_to_responses(
                    {"messages": [], "tools": [tool], "tool_choice": choice},
                    "gpt-5.6",
                )


class ResponseTranslationTests(unittest.TestCase):
    def test_text_stream_fixture_aggregates_to_an_anthropic_message(self):
        message = responses_sse_to_anthropic_message(load_bytes("responses_text_stream.sse"), "gpt-5.6")

        self.assertEqual(message["id"], "resp_redacted")
        self.assertEqual(message["type"], "message")
        self.assertEqual(message["role"], "assistant")
        self.assertEqual(message["content"], [{"type": "text", "text": "hello"}])
        self.assertEqual(message["stop_reason"], "end_turn")
        self.assertEqual(message["usage"], {"input_tokens": 4, "output_tokens": 2})

    def test_tool_stream_fixture_aggregates_to_an_anthropic_tool_use(self):
        message = responses_sse_to_anthropic_message(load_bytes("responses_tool_stream.sse"), "gpt-5.6")

        self.assertEqual(
            message["content"],
            [
                {
                    "type": "tool_use",
                    "id": "call_redacted",
                    "name": "run_shell",
                    "input": {"cmd": "pwd"},
                }
            ],
        )
        self.assertEqual(message["stop_reason"], "tool_use")

    def test_text_stream_fixture_maps_to_ordered_anthropic_events(self):
        stream = responses_sse_to_anthropic_stream(load_bytes("responses_text_stream.sse"), "gpt-5.6")

        self.assertLess(stream.index(b"event: message_start"), stream.index(b"event: content_block_start"))
        self.assertIn(b'"text":"hel"', stream)
        self.assertIn(b'"text":"lo"', stream)
        self.assertLess(stream.index(b"event: message_delta"), stream.index(b"event: message_stop"))

    def test_tool_stream_fixture_preserves_incremental_json_deltas(self):
        stream = responses_sse_to_anthropic_stream(load_bytes("responses_tool_stream.sse"), "gpt-5.6")

        self.assertIn(b'"type":"tool_use"', stream)
        self.assertIn(b'"partial_json":"{\\"cmd\\":"', stream)
        self.assertIn(b'"partial_json":"\\"pwd\\"}"', stream)

    def test_parser_ignores_done_sentinels_and_unknown_events(self):
        body = b'event: future.event\ndata: {"value":1}\n\ndata: [DONE]\n\n'

        events = parse_sse(body)

        self.assertEqual(events, [("future.event", {"value": 1})])

    def test_parser_reports_invalid_event_json(self):
        with self.assertRaisesRegex(TranslationError, "event JSON"):
            parse_sse(b"event: response.created\ndata: not-json\n\n")

    def test_done_message_content_is_used_when_no_text_deltas_exist(self):
        body = events(
            (
                "response.output_item.done",
                {
                    "output_index": 0,
                    "item": {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "fallback"}],
                    },
                },
            ),
            (
                "response.completed",
                {"response": {"id": "resp_fallback", "usage": {"input_tokens": 2, "output_tokens": 1}}},
            ),
        )

        message = responses_sse_to_anthropic_message(body, "gpt-5.6")
        stream = responses_sse_to_anthropic_stream(body, "gpt-5.6")

        self.assertEqual(message["content"], [{"type": "text", "text": "fallback"}])
        self.assertIn(b'"text":"fallback"', stream)

    def test_incomplete_responses_map_max_output_tokens_to_max_tokens(self):
        body = events(
            (
                "response.incomplete",
                {
                    "response": {
                        "id": "resp_incomplete",
                        "usage": {"input_tokens": 2, "output_tokens": 4},
                        "incomplete_details": {"reason": "max_output_tokens"},
                    }
                },
            )
        )

        message = responses_sse_to_anthropic_message(body, "gpt-5.6")
        stream = responses_sse_to_anthropic_stream(body, "gpt-5.6")

        self.assertEqual(message["stop_reason"], "max_tokens")
        self.assertIn(b'"stop_reason":"max_tokens"', stream)

    def test_custom_tool_calls_and_non_object_arguments_are_preserved(self):
        body = events(
            (
                "response.output_item.done",
                {
                    "item": {
                        "type": "custom_tool_call",
                        "id": "custom_redacted",
                        "name": "custom",
                        "input": "not-json",
                    }
                },
            ),
            ("response.completed", {"response": {"usage": {}}}),
        )

        message = responses_sse_to_anthropic_message(body, "gpt-5.6")

        self.assertEqual(message["content"][0]["input"], {"value": "not-json"})

    def test_tool_done_event_can_open_emit_and_close_a_block_by_itself(self):
        body = events(
            (
                "response.output_item.done",
                {
                    "output_index": 0,
                    "item": {
                        "id": "fc_redacted",
                        "type": "function_call",
                        "call_id": "call_redacted",
                        "name": "run_shell",
                        "arguments": {"cmd": "pwd"},
                    },
                },
            ),
            ("response.completed", {"response": {"usage": {"output_tokens": "3"}}}),
        )

        stream = responses_sse_to_anthropic_stream(body, "gpt-5.6")

        self.assertIn(b'"name":"run_shell"', stream)
        self.assertIn(b'"partial_json":"{\\"cmd\\":\\"pwd\\"}"', stream)
        self.assertIn(b"event: content_block_stop", stream)

    def test_failed_and_truncated_upstream_streams_return_safe_errors(self):
        failed = events(
            (
                "response.failed",
                {"response": {"error": {"type": "server_error", "message": "safe failure"}}},
            )
        )

        with self.assertRaisesRegex(TranslationError, "safe failure"):
            responses_sse_to_anthropic_message(failed, "gpt-5.6")
        failed_stream = responses_sse_to_anthropic_stream(failed, "gpt-5.6")
        truncated_stream = responses_sse_to_anthropic_stream(
            events(("response.output_text.delta", {"delta": "partial"})),
            "gpt-5.6",
        )
        self.assertIn(b"event: error", failed_stream)
        self.assertIn(b"safe failure", failed_stream)
        self.assertIn(b"ended before completion", truncated_stream)

    def test_parser_accepts_implicit_event_names_and_rejects_non_objects(self):
        implicit = b'data: {"type":"future.event","value":1}\n\n'

        self.assertEqual(parse_sse(implicit), [("message", {"type": "future.event", "value": 1})])
        with self.assertRaisesRegex(TranslationError, "must be an object"):
            parse_sse(b"data: []\n\n")


if __name__ == "__main__":
    unittest.main()
