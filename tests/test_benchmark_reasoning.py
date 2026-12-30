from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from lynx_core.evaluation import (
    Case, Scenario, Status, fixture_name, load_cases, parse_case, score_case, summarize, validate_cases,
)
from lynx_core.evaluation_runner import Observation, observe, record
from lynx_core.model_http import CHAT_ROUTE
from lynx_core.settings import LynxSettings
from lynx_core.turn import TurnServices
from lynx_core.turn_types import FailureKind, Tool
from tools import benchmark_reasoning as cli


class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads(cli.EXAM.read_text(encoding="utf-8"))

    def test_offline_validation_is_exact_and_never_starts_inference(self) -> None:
        out = StringIO()
        with (redirect_stdout(out), patch("socket.socket") as socket,
              patch("subprocess.Popen") as start, patch("lynx_core.evaluation_runner.observe") as run):
            self.assertEqual(cli.main(["--validate-only"]), 0)
        self.assertEqual(out.getvalue(), "VALIDATED 100\n")
        socket.assert_not_called()
        start.assert_not_called()
        run.assert_not_called()

    def test_invalid_inputs_never_print_the_success_line(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad"
            path.write_text('[{"id":"other","id":"other"}]')
            out = StringIO()
            with redirect_stdout(out), redirect_stderr(StringIO()), patch.object(cli, "EXAM", path):
                self.assertNotEqual(cli.main(["--validate-only"]), 0)
            self.assertNotIn("VALIDATED", out.getvalue())
        with self.assertRaises(ValueError):
            validate_cases(self.data[1:])
        copy_of_data = copy.deepcopy(self.data)
        copy_of_data[0]["id"] = copy_of_data[1]["id"]
        with self.assertRaises(ValueError):
            validate_cases(copy_of_data)
        copy_of_data = copy.deepcopy(self.data)
        copy_of_data[0]["lang"] = "tr" if self.data[0]["lang"] == "en" else "en"
        with self.assertRaises(ValueError):
            validate_cases(copy_of_data)

    def test_fields_fixture_schema_and_semantics(self) -> None:
        valid = {item["id"]: item for item in self.data}
        for key, update in (
            ("logic-01", {"lang": "de"}), ("logic-01", {"other": True}),
            ("logic-01", {"id": "logic-00"}), ("logic-01", {"id": "logic-21"}),
            ("logic-03", {"tolerance": -1}), ("logic-03", {"expected": False}),
            ("logic-03", {"expected": float("nan")}), ("logic-03", {"tolerance": float("inf")}),
            ("memory-01", {"history": "not a list"}), ("memory-01", {"history": [""]}),
            ("tools-01", {"requires": ["shell"]}), ("tools-01", {"requires": ["search"]}),
            ("tools-01", {"requires": ["calculator", "calculator"]}),
            ("tools-06", {"requires": ["calculator"]}), ("tools-06", {"documents": {}}),
            ("tools-06", {"documents": {"../bad.txt": "data"}}),
            ("tools-06", {"documents": {"a.txt": "one", "A.txt": "two"}}),
            ("tools-06", {"documents": {"a.md": 45}}),
            ("uncertainty-01", {"expected": ""}), ("uncertainty-01", {"check": "exact"}),
        ):
            with self.subTest(key=key, update=update), self.assertRaises(ValueError):
                parse_case({**valid[key], **update})

    def test_fixture_names_are_basename_only(self) -> None:
        for name in ("/tmp/x.txt", "..", "-q.txt", "x\ny.md", ".hidden.md", r"..\x.txt",
                     "folder/x.txt", "code.py", "file.exe", "fake.md\x00", "C:\\file.txt"):
            with self.assertRaises(ValueError):
                fixture_name(name)
        self.assertEqual(fixture_name("Küçük deney.md"), "Küçük deney.md")

    def test_selection_repeat_and_skipped_model(self) -> None:
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()), patch("socket.socket") as socket:
            code = cli.main(["--gguf", "unavailable.gguf", "--category", "tools",
                             "--case", "tools-10", "--repeat", "2", "--seed", "50", "--mode", "deep"])
        self.assertEqual(code, 0)
        socket.assert_not_called()
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(rows[0]["seed"], 50)
        self.assertEqual(rows[0]["mode"], "deep")
        self.assertEqual([row["trial"] for row in rows[1:-1]], [1, 2])
        self.assertEqual(rows[-1]["summary"]["total"]["skipped"], 2)
        self.assertIsNone(rows[-1]["summary"]["total"]["accuracy"])
        self.assertIsNone(rows[-1]["largest_exited_child_peak_kib"])


class ScoringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.case = Case("logic-01", "logic", "tr", Scenario("Hi"), "exact", "İzmir")

    def test_nfc_case_sensitive_exact_only(self) -> None:
        self.assertEqual(score_case(self.case, " I\u0307zmir\n"), Status.CORRECT)
        for other in ("izmir", "Izmir", "İzmir.", "İzmir is the answer", "İz mir"):
            self.assertEqual(score_case(self.case, other), Status.INCORRECT)

    def test_single_number_with_absolute_tolerance(self) -> None:
        case = replace(self.case, check="number", expected=-0.4, tolerance=0.01)
        for text in ("-0.4", "-0,4000", " -4e-1 ", "-.41", "-0.39", "-0,41"):
            self.assertEqual(score_case(case, text), Status.CORRECT, text)
        for text in ("-0.41001", "0.4", "NaN", "Infinity", "-inf", "-4e10000", "-0.4 m",
                     "1/2", "-0,4 and -0.4", "=-0.4", "The answer is -0,4", "-0.40.0"):
            self.assertEqual(score_case(case, text), Status.INCORRECT, text)

    def test_tools_require_success_and_manual_does_not_affect_denominator(self) -> None:
        needs = replace(self.case, requires=frozenset({Tool.SEARCH, Tool.CALCULATOR}))
        empty = Observation("İzmir", frozenset(), {})
        rows = [
            record(self.case, empty), record(self.case, replace(empty, answer="wrong")),
            record(needs, empty), record(replace(self.case, check="manual"), empty),
            record(self.case, None), record(self.case, replace(empty, failure=FailureKind.WORKER)),
            record(self.case, replace(empty, failure=FailureKind.TIMEOUT)),
        ]
        totals = summarize(rows)
        self.assertEqual(totals["total"]["automatic_scored"], 3)
        self.assertEqual(totals["total"]["automatic_scheduled"], 6)
        self.assertEqual(totals["lang"]["tr"]["accuracy"], 1/3)
        self.assertEqual(totals["category"]["logic"]["manual"], 1)
        self.assertEqual(totals["total"]["timeout"], 1)
        self.assertEqual(totals["total"]["missing_tool"], 1)
        self.assertEqual(totals["total"]["skipped"], 1)
        self.assertEqual(totals["total"]["failed"], 1)
        self.assertEqual(score_case(needs, "İzmir", needs.requires), Status.CORRECT)


class FakeEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sent = []
        self.homes = []
        self.settings = LynxSettings()
        self.enterContext(patch("socket.socket", side_effect=AssertionError("Unexpected socket")))
        self.enterContext(patch("http.client.HTTPConnection", side_effect=self.connection))

    def connection(self, host, port, timeout):
        """Replace just the transport, exercising the real request and usage counters."""
        connection = Mock()

        def request(method, route, body, headers):
            response = BytesIO(self.chat(json.loads(body)) if route == CHAT_ROUTE else b"{}")
            response.status = 200 if route == CHAT_ROUTE else 404
            connection.getresponse.return_value = response

        connection.request.side_effect = request
        return connection

    def chat(self, payload: dict) -> bytes:
        self.sent.append(payload)
        self.homes.append(os.environ["LYNX_DATA_DIR"])
        if payload.get("stream"):
            events = [
                {"choices": [{"delta": {"reasoning_content": "private"}}]},
                {"choices": [{"delta": {"content": "İzmir"}}]},
                {"choices": [], "timings": {"predicted_per_second": 7.5},
                 "usage": {"prompt_tokens": 104, "completion_tokens": 4}},
            ]
            data = "".join("data: " + json.dumps(event) + "\n\n" for event in events)
            return (data + "data: [DONE]\n\n").encode()
        claim = ("My cat is named Rain." if "Rain" in payload["messages"][-1]["content"]
                 else "My cat is named Cloud.")
        body = {"choices": [{"message": {"content": "FACT|family|" + claim}}]}
        return json.dumps(body).encode()

    def test_ordered_correction_replay_no_hints_and_no_profile_reuse(self) -> None:
        case = Case("memory-01", "memory", "en",
                    Scenario("What is my cat's name?", ("My cat is named Cloud.",
                                                       "Correction, my cat is named Rain.")),
                    "exact", "answer-key-must-not-enter-request")
        original_profile = os.environ.get("LYNX_DATA_DIR")
        result = observe(case.scenario, self.settings)
        self.assertIsNone(result.failure)
        self.assertEqual(result.answer, "İzmir")
        self.assertEqual(len(self.sent), 3)
        self.assertIn("Cloud", self.sent[0]["messages"][-1]["content"])
        self.assertIn("Rain", self.sent[1]["messages"][-1]["content"])
        final = self.sent[2]["messages"]
        self.assertEqual(final[-1]["content"], case.scenario.prompt)
        self.assertIn("Rain", str(final))
        self.assertNotIn("Cloud", str(final))
        self.assertNotIn(case.expected, str(self.sent))
        self.assertNotIn("private", str(record(case, result)))
        self.assertNotIn("İzmir", str(record(case, result)))
        self.assertEqual(result.measurements["completion_tokens"], 4)
        self.assertEqual(result.measurements["calls"], 1)
        self.assertEqual(result.measurements["history_calls"], 2)
        self.assertEqual(result.measurements["tokens_per_second"], 7.5)
        self.assertGreaterEqual(result.measurements["elapsed_s"], result.measurements["first_visible_s"])
        observe(Scenario("What is my cat's name?"), self.settings)
        self.assertNotIn("Rain", str(self.sent[-1]))
        self.assertNotEqual(self.homes[0], self.homes[-1])
        self.assertTrue(all(not Path(path).exists() for path in self.homes))
        self.assertEqual(os.environ.get("LYNX_DATA_DIR"), original_profile)

    def test_tool_exam_runs_required_operations_and_direct_math_without_inference(self) -> None:
        cases = [case for case in load_cases(cli.EXAM) if case.category == "tools"]
        self.assertEqual(len(cases), 15)
        for case in cases:
            with self.subTest(case=case.id):
                before = len(self.sent)
                observation = observe(case.scenario, self.settings)
                self.assertIsNone(observation.failure)
                self.assertTrue(case.requires.issubset(observation.successful))
                if {Tool.CALCULATOR, Tool.SYMBOLIC} & case.requires:
                    self.assertEqual(len(self.sent), before)
                    self.assertEqual(record(case, observation)["status"], Status.CORRECT.value)

    def test_scored_source_turn_and_unsupported_model_tool_claim(self) -> None:
        scenario = Scenario("Search the selected project for the demo city.",
                            documents=(("places.txt", "Demo city İzmir."),))
        case = Case("tools-01", "tools", "en", scenario, "exact", "İzmir",
                    requires=frozenset({Tool.SEARCH}))
        result = observe(scenario, self.settings)
        self.assertEqual(record(case, result)["status"], "correct")
        self.assertIn("Demo city", str(self.sent[0]))
        self.assertEqual(self.sent[0]["messages"][-1]["content"], scenario.prompt)
        other = replace(case, requires=frozenset({Tool.CALCULATOR}))
        self.assertEqual(record(other, result)["status"], "missing_tool")

    def test_cli_fake_model_end_to_end_uses_real_tool_and_reports_counts(self) -> None:
        out = StringIO()
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(out):
            model = Path(folder) / "Demo-Q4_K_M.gguf"
            model.touch()
            with (patch.object(cli, "SERVER", model), patch.object(cli, "local_server"),
                  patch.object(cli, "_revision", return_value="00000000")):
                code = cli.main(["--gguf", str(model), "--case", "tools-01", "--case", "logic-01",
                                 "--seed", "30", "--context", "8192", "--repeat", "2"])
        self.assertEqual(code, 0)
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(rows[0]["quantization"], "Q4_K_M")
        self.assertNotIn(str(folder), out.getvalue())
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(rows[-1]["summary"]["total"]["correct"], 2)
        self.assertEqual(rows[-1]["summary"]["total"]["incorrect"], 2)
        self.assertEqual([r["calls"] for r in rows[1:-1]], [1, 0, 1, 0])
        self.assertIn("calculator", rows[2]["tools"])

    def test_timeout_reports_no_completed_answer(self) -> None:
        result = observe(Scenario("Hello"), self.settings,
                         services=TurnServices(generate=Mock(side_effect=TimeoutError)))
        self.assertEqual(result.failure, FailureKind.TIMEOUT)
        self.assertEqual(result.answer, "")
