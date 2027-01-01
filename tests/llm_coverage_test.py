import contextlib
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pandas as pd

import pm4py
from examples.llm import openai_stt_tss
from pm4py import llm
from pm4py.algo.querying.llm.connectors import anthropic, google, openai


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class LlmCoverageTest(unittest.TestCase):
    @staticmethod
    @contextlib.contextmanager
    def _mock_requests_post(return_value):
        """Provide the lazily imported requests module without requiring it."""
        requests_module = types.ModuleType("requests")
        requests_module.post = mock.Mock(return_value=return_value)
        with mock.patch.dict(sys.modules, {"requests": requests_module}):
            yield requests_module.post

    @staticmethod
    def _input_path(*parts):
        return os.path.join(os.path.dirname(__file__), "input_data", *parts)

    @staticmethod
    def _dataframe():
        base = datetime(2024, 1, 1, tzinfo=timezone.utc)
        return pd.DataFrame(
            [
                {"case:concept:name": "1", "concept:name": "A", "time:timestamp": base, "resource": "r1", "cost": 1.0},
                {"case:concept:name": "1", "concept:name": "B", "time:timestamp": base + timedelta(minutes=2), "resource": "r2", "cost": 2.0},
                {"case:concept:name": "2", "concept:name": "A", "time:timestamp": base + timedelta(hours=1), "resource": "r1", "cost": 3.0},
                {"case:concept:name": "2", "concept:name": "C", "time:timestamp": base + timedelta(hours=1, minutes=4), "resource": "r3", "cost": 4.0},
            ]
        )

    def test_speech_example_transcribes_files_and_recordings(self):
        client = mock.Mock()
        transcribe = client.audio.transcriptions.create
        transcribe.return_value.text = "transcribed"
        sdk = types.SimpleNamespace(
            OpenAI=mock.Mock(return_value=contextlib.nullcontext(client))
        )
        with (
            mock.patch.dict(sys.modules, {"openai": sdk}),
            mock.patch.object(
                openai_stt_tss, "_record_mp3", return_value=b"recording"
            ) as record,
            tempfile.TemporaryDirectory() as directory,
        ):
            path = Path(directory) / "input.wav"
            path.write_bytes(b"audio")
            self.assertEqual("transcribed", openai_stt_tss.speech_to_text(str(path)))
            transcribe.assert_called_once_with(
                model=openai_stt_tss.constants.OPENAI_DEFAULT_STT_MODEL, file=path
            )
            record.assert_not_called()

            transcribe.reset_mock()
            self.assertEqual(
                "transcribed",
                openai_stt_tss.speech_to_text(
                    parameters={
                        "openai_model": "transcription-override",
                        "recording_duration": 3,
                    }
                ),
            )
            record.assert_called_once_with(3)
            transcribe.assert_called_once_with(
                model="transcription-override",
                file=("recording.mp3", b"recording", "audio/mpeg"),
            )

    def test_speech_example_uses_realtime_for_synthesis(self):
        client = mock.Mock()
        connection = mock.Mock()
        client.realtime.connect.return_value = contextlib.nullcontext(connection)
        sdk = types.SimpleNamespace(
            OpenAI=mock.Mock(return_value=contextlib.nullcontext(client))
        )
        audio_events = [
            types.SimpleNamespace(type="response.output_audio.delta", delta="AQI="),
            types.SimpleNamespace(type="response.output_audio.delta", delta="AwQ="),
        ]
        completed = types.SimpleNamespace(
            type="response.done", response=types.SimpleNamespace(status="completed")
        )
        with (
            mock.patch.dict(sys.modules, {"openai": sdk}),
            mock.patch.object(
                openai_stt_tss.constants,
                "OPENAI_DEFAULT_TTS_MODEL",
                "gpt-realtime-2.1-mini",
            ),
            mock.patch.object(
                openai_stt_tss, "_pcm_to_mp3", return_value=b"mp3"
            ) as encode,
        ):
            connection.recv.side_effect = [*audio_events, completed]
            output = Path(
                openai_stt_tss.text_to_speech(
                    "Read this aloud.",
                    {"play_sound": False, "voice": "marin", "max_len": 9},
                )
            )
            self.addCleanup(output.unlink)
            self.assertEqual(".mp3", output.suffix)
            self.assertEqual(b"mp3", output.read_bytes())
            client.realtime.connect.assert_called_once_with(
                model="gpt-realtime-2.1-mini"
            )
            client.audio.speech.create.assert_not_called()
            response = connection.response.create.call_args.kwargs["response"]
            self.assertEqual("marin", response["audio"]["output"]["voice"])
            self.assertEqual("Read this", response["input"][0]["content"][0]["text"])
            encode.assert_called_once_with(b"\x01\x02\x03\x04", 24000)

            encode.reset_mock()
            connection.recv.side_effect = [
                audio_events[0],
                types.SimpleNamespace(
                    type="response.done",
                    response=types.SimpleNamespace(status="incomplete"),
                ),
            ]
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                openai_stt_tss.text_to_speech("Read this aloud.", {"play_sound": False})
            encode.assert_not_called()

            client.audio.speech.create.return_value.content = b"legacy mp3"
            output = Path(
                openai_stt_tss.text_to_speech(
                    "Read this aloud.",
                    {"play_sound": False, "openai_model": "tts-1", "voice": "alloy"},
                )
            )
            self.addCleanup(output.unlink)
            self.assertEqual(b"legacy mp3", output.read_bytes())
            client.audio.speech.create.assert_called_once_with(
                model="tts-1", voice="alloy", input="Read this aloud.", response_format="mp3"
            )

    def test_openai_connector_chat_responses_images_and_errors(self):
        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            image.write(b"image-bytes")
            image.flush()
            self.assertTrue(openai.encode_image(image.name))

            chat = _Response({"choices": [{"message": {"content": "chat answer"}}]})
            with self._mock_requests_post(chat) as request:
                answer = openai.apply(
                    "prompt",
                    parameters={
                        "api_url": "https://proxy.example/v1",
                        "api_key": "key",
                        "openai_model": "model",
                        "image_path": image.name,
                        "max_tokens": 10,
                        "extra_payload": {"temperature": 0},
                        "use_responses_api": False,
                    },
                )
            self.assertEqual("chat answer", answer)
            self.assertTrue(request.call_args.args[0].endswith("/chat/completions"))
            self.assertEqual(0, request.call_args.kwargs["json"]["temperature"])
            self.assertEqual(10, request.call_args.kwargs["json"]["max_tokens"])

            responses = _Response({"output": [{"content": [{"text": "response answer"}]}]})
            with self._mock_requests_post(responses) as request:
                answer = openai.apply(
                    "prompt",
                    parameters={"api_url": "https://api.openai.com/v1/", "use_responses_api": True},
                )
            self.assertEqual("response answer", answer)
            self.assertTrue(request.call_args.args[0].endswith("responses"))
            self.assertNotIn("max_output_tokens", request.call_args.kwargs["json"])

            with self._mock_requests_post(_Response({"error": {"message": "bad"}})):
                with self.assertRaisesRegex(Exception, "bad"):
                    openai.apply("prompt", parameters={"use_responses_api": True})

    def test_openai_responses_token_limit_and_text_blocks(self):
        response = _Response(
            {"output": [
                {"type": "reasoning", "summary": []},
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "First. "},
                        {"type": "output_text", "text": "Second."},
                    ],
                },
                {"type": "function_call", "name": "lookup"},
            ]}
        )
        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            image.write(b"image-bytes")
            image.flush()
            with self._mock_requests_post(response) as request:
                answer = llm.openai_query(
                    "prompt",
                    api_url="https://api.openai.com/v1/",
                    openai_model="gpt-6.2-sol",
                    image_path=image.name,
                    max_tokens=32768,
                )
        self.assertEqual("First. Second.", answer)
        payload = request.call_args.kwargs["json"]
        self.assertEqual(32768, payload["max_output_tokens"])
        self.assertNotIn("max_tokens", payload)
        self.assertEqual("input_image", payload["input"][0]["content"][1]["type"])

    def test_openai_sol_chat_completion_token_limit(self):
        response = _Response({"choices": [{"message": {"content": "chat answer"}}]})
        with self._mock_requests_post(response) as request:
            answer = llm.openai_query(
                "prompt",
                api_url="https://api.openai.com/v1/",
                openai_model="gpt-6.2-sol",
                use_responses_api=False,
                max_tokens=32768,
            )
        self.assertEqual("chat answer", answer)
        payload = request.call_args.kwargs["json"]
        self.assertEqual(32768, payload["max_completion_tokens"])
        self.assertNotIn("max_tokens", payload)

    def test_openai_reports_token_limit_without_text(self):
        response = _Response(
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [{"type": "reasoning", "summary": []}],
            }
        )
        with self._mock_requests_post(response):
            with self.assertRaisesRegex(ValueError, "max_output_tokens"):
                llm.openai_query("prompt", use_responses_api=True)

        response = _Response(
            {"choices": [{"finish_reason": "length", "message": {"content": None}}]}
        )
        with self._mock_requests_post(response):
            with self.assertRaisesRegex(ValueError, "length"):
                llm.openai_query("prompt", use_responses_api=False)

    def test_google_and_anthropic_connectors_with_images_and_errors(self):
        with tempfile.NamedTemporaryFile(suffix=".jpeg") as image:
            image.write(b"image-bytes")
            image.flush()
            self.assertTrue(google.encode_image(image.name))
            self.assertTrue(anthropic.encode_image(image.name))

            with self._mock_requests_post(
                _Response(
                    {"candidates": [{"content": {"parts": [{"text": "google answer"}]}}]}
                ),
            ) as request:
                answer = google.apply(
                    "prompt",
                    parameters={
                        "api_key": "key",
                        "google_model": "model",
                        "image_path": image.name,
                        "extra_payload": {"generationConfig": {}},
                    },
                )
            self.assertEqual("google answer", answer)
            self.assertEqual(
                "https://generativelanguage.googleapis.com/v1beta/models/model:generateContent",
                request.call_args.args[0],
            )
            request_arguments = request.call_args.kwargs
            self.assertEqual("key", request_arguments["headers"]["x-goog-api-key"])
            self.assertEqual(
                {
                    "inlineData": {
                        "mimeType": "image/jpeg",
                        "data": google.encode_image(image.name),
                    }
                },
                request_arguments["json"]["contents"][0]["parts"][1],
            )

            with self._mock_requests_post(
                _Response({"error": {"message": "google bad"}})
            ):
                with self.assertRaisesRegex(Exception, "google bad"):
                    google.apply("prompt", parameters={"api_key": "key"})

            with self._mock_requests_post(
                _Response({"content": [{"text": "anthropic answer"}]}),
            ) as request:
                answer = anthropic.apply(
                    "prompt",
                    parameters={
                        "api_url": "https://proxy.example/v1",
                        "api_key": "key",
                        "anthropic_model": "model",
                        "image_path": image.name,
                        "thinking_tokens": 70000,
                        "max_tokens": 70000,
                        "extra_payload": {"temperature": 0},
                    },
                )
            self.assertEqual("anthropic answer", answer)
            self.assertEqual(128000, request.call_args.kwargs["json"]["max_tokens"])
            self.assertEqual(
                {"type": "enabled", "budget_tokens": 65536},
                request.call_args.kwargs["json"]["thinking"],
            )
            self.assertIn("anthropic-beta", request.call_args.kwargs["headers"])

            with self._mock_requests_post(
                _Response({"error": {"message": "anthropic bad"}})
            ):
                with self.assertRaisesRegex(Exception, "anthropic bad"):
                    anthropic.apply("prompt")

    def test_google_query_uses_default_model_and_reads_answer_text(self):
        response = _Response(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Thought summary", "thought": True},
                                {"text": "First. "},
                                {"text": "Second.", "thoughtSignature": "signature"},
                            ]
                        }
                    },
                    {"content": {"parts": [{"text": "Alternative answer"}]}},
                ]
            }
        )
        generation_config = {
            "maxOutputTokens": 4096,
            "thinkingConfig": {"thinkingLevel": "LOW", "includeThoughts": True},
        }
        with (
            mock.patch.object(google.constants, "GOOGLE_API_KEY", "configured-key"),
            self._mock_requests_post(response) as request,
        ):
            answer = llm.google_query(
                "prompt", extra_payload={"generationConfig": generation_config}
            )
        self.assertEqual("First. Second.", answer)
        self.assertEqual(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{google.constants.GOOGLE_DEFAULT_MODEL}:generateContent",
            request.call_args.args[0],
        )
        request_arguments = request.call_args.kwargs
        self.assertEqual(
            "configured-key", request_arguments["headers"]["x-goog-api-key"]
        )
        self.assertEqual(
            {
                "contents": [{"parts": [{"text": "prompt"}]}],
                "generationConfig": generation_config,
            },
            request_arguments["json"],
        )

    def test_google_reports_missing_answer_with_api_reason(self):
        cases = (
            ({"promptFeedback": {"blockReason": "SAFETY"}}, "SAFETY"),
            ({"candidates": [{"finishReason": "MAX_TOKENS"}]}, "MAX_TOKENS"),
        )
        for payload, reason in cases:
            with self.subTest(reason=reason), self._mock_requests_post(_Response(payload)):
                with self.assertRaisesRegex(ValueError, reason):
                    llm.google_query("prompt", api_key="key")

    def test_google_requires_an_api_key_before_request(self):
        with (
            mock.patch.object(google.constants, "GOOGLE_API_KEY", None),
            self._mock_requests_post(_Response({})) as request,
        ):
            with self.assertRaisesRegex(ValueError, "PM4PY_GOOGLE_API_KEY"):
                llm.google_query("prompt")
        request.assert_not_called()

    def test_anthropic_sonnet_adaptive_thinking_and_text_blocks(self):
        response = _Response(
            {"content": [
                {"type": "thinking", "thinking": ""},
                {"type": "text", "text": "First. "},
                {"type": "text", "text": "Second."},
                {"type": "tool_use", "name": "lookup"},
            ]}
        )
        with self._mock_requests_post(response) as request:
            answer = llm.anthropic_query(
                "prompt",
                max_tokens=8192,
                thinking_tokens=4096,
                extra_payload={
                    "model": "claude-sonnet-5-5",
                    "output_config": {"effort": "low"},
                },
            )
        self.assertEqual("First. Second.", answer)
        request_arguments = request.call_args.kwargs
        self.assertNotIn("anthropic-beta", request_arguments["headers"])
        payload = request_arguments["json"]
        self.assertEqual(12288, payload["max_tokens"])
        self.assertEqual({"type": "adaptive"}, payload["thinking"])
        self.assertEqual({"effort": "low"}, payload["output_config"])

    def test_anthropic_reports_token_limit_without_text(self):
        response = _Response(
            {
                "stop_reason": "max_tokens",
                "content": [{"type": "thinking", "thinking": ""}],
            }
        )
        with self._mock_requests_post(response):
            with self.assertRaisesRegex(ValueError, "max_tokens"):
                llm.anthropic_query("prompt", model="claude-sonnet-5-5")

    def test_public_query_wrappers_forward_parameters(self):
        with mock.patch.object(openai, "apply", return_value="openai") as call:
            self.assertEqual(
                "openai",
                llm.openai_query(
                    "p",
                    api_key="key",
                    openai_model="model",
                    api_url="https://example",
                    extra_payload={"x": 1},
                    max_tokens=5,
                ),
            )
            self.assertEqual("key", call.call_args.kwargs["parameters"]["api_key"])
        with mock.patch.object(google, "apply", return_value="google"):
            self.assertEqual("google", llm.google_query("p", api_key="key", model="model", extra_payload={"x": 1}))
        with mock.patch.object(anthropic, "apply", return_value="anthropic"):
            self.assertEqual("anthropic", llm.anthropic_query("p", api_key="key", model="model", extra_payload={"x": 1}))

    def test_textual_abstraction_public_api(self):
        dataframe = self._dataframe()
        abstractions = [
            llm.abstract_dfg(dataframe, max_len=4000),
            llm.abstract_variants(dataframe, max_len=4000),
            llm.abstract_event_stream(dataframe, max_len=4000),
            llm.abstract_log_attributes(dataframe, max_len=4000),
            llm.abstract_log_features(dataframe, max_len=4000),
        ]
        self.assertTrue(all(isinstance(value, str) and value for value in abstractions))

        legacy_log = pm4py.convert_to_event_log(dataframe)
        self.assertIn("A", llm.abstract_case(legacy_log[0]))
        net, initial_marking, final_marking = pm4py.read_pnml(
            self._input_path("running-example.pnml")
        )
        self.assertIn("Petri", llm.abstract_petri_net(net, initial_marking, final_marking))
        self.assertTrue(llm.abstract_temporal_profile({("A", "B"): (2.0, 0.5)}))

        declare_model = pm4py.discover_declare(legacy_log)
        skeleton = pm4py.discover_log_skeleton(legacy_log)
        self.assertTrue(llm.abstract_declare(declare_model))
        self.assertTrue(llm.abstract_log_skeleton(skeleton))

        ocel = pm4py.read_ocel(self._input_path("ocel", "example_log.jsonocel"))
        self.assertTrue(llm.abstract_ocel(ocel))
        self.assertTrue(llm.abstract_ocel_ocdfg(ocel, max_len=4000))
        self.assertTrue(llm.abstract_ocel_features(ocel, "element", max_len=4000))

    def test_clustering_safe_sql_prompts_hypotheses_and_visual_explanation(self):
        dataframe = self._dataframe()
        executor = mock.Mock(
            return_value='```json[{"name": "starts A", "regex": "^A"}]```'
        )
        clusters = llm.clustering(dataframe, executor=executor)
        self.assertEqual(1, len(clusters))
        self.assertEqual("starts A", clusters[0][0])
        self.assertEqual(4, len(clusters[0][1]))

        validate = llm.__dict__["__validate_safe_select_query"]
        self.assertEqual("SELECT * FROM dataframe", validate("SELECT * FROM dataframe;"))
        self.assertEqual("WITH x AS (SELECT 1) SELECT * FROM x", validate("WITH x AS (SELECT 1) SELECT * FROM x"))
        for unsafe in ("", "SELECT 1; DROP TABLE x", "SELECT 1 -- comment", "DELETE FROM x", "SELECT * FROM read_csv('x')"):
            with self.assertRaises(ValueError):
                validate(unsafe)

        sql_executor = mock.Mock(return_value="```sql\nSELECT * FROM dataframe\n```")
        self.assertEqual(
            "SELECT * FROM dataframe",
            llm.nlp_to_log_query(dataframe, "all rows", executor=sql_executor, execute_query=False),
        )
        self.assertEqual(
            "SELECT * FROM dataframe",
            llm.nlp_to_log_filter(dataframe, "activity A", executor=sql_executor, execute_query=False),
        )
        self.assertIn("database query", llm.nlp_to_log_query(dataframe, "all rows", obtain_query=False))
        self.assertIn("filter all the events", llm.nlp_to_log_filter(dataframe, "activity A", obtain_query=False))

        duckdb_module = types.ModuleType("duckdb")
        with mock.patch.dict(sys.modules, {"duckdb": duckdb_module}):
            hypothesis_prompt = llm.automated_hypotheses_formulation(
                dataframe, obtain_query=False, max_len=3000
            )
        self.assertIn("hypotheses", hypothesis_prompt)

        def saver(value, path, **kwargs):
            with open(path, "wb") as file:
                file.write(b"png")
            return f"visualization of {value}"

        visual_connector = mock.Mock(return_value="explanation")
        self.assertEqual(
            "explanation",
            llm.explain_visualization(
                saver, "model", connector=visual_connector, custom="value"
            ),
        )
        self.assertIn("visualization of model", visual_connector.call_args.args[0])
        self.assertIn("image_path", visual_connector.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
