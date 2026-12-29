"""Validate the fixed bilingual exam offline or evaluate a locally supplied GGUF."""

from __future__ import annotations

import argparse
import json
import re
import resource
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lynx_core.evaluation import CATEGORIES, Status, load_cases, summarize
from lynx_core.settings import LynxSettings
from lynx_core.turn_types import Mode

EXAM = Path(__file__).with_name("benchmark_cases.json")
SERVER = ROOT / "llama.cpp" / "build" / "bin" / "llama-server"


def _positive(value: str) -> int:
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer")
    return result


def _options() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    run = parser.add_mutually_exclusive_group(required=True)
    run.add_argument("--validate-only", action="store_true")
    run.add_argument("--gguf", type=Path, help="An existing local GGUF. No downloads.")
    parser.add_argument("--mode", choices=[mode.value for mode in Mode], default="auto")
    parser.add_argument("--context", type=int, choices=[4096, 8192], default=4096)
    parser.add_argument("--limit", type=_positive)
    parser.add_argument("--category", choices=list(CATEGORIES), action="append")
    parser.add_argument("--case", action="append", dest="case_ids", metavar="ID")
    parser.add_argument("--repeat", type=_positive, default=1)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--deadline", type=_positive, default=300, help="Seconds per case including setup")
    parser.add_argument("--review", action="store_true",
                        help="Show synthetic manual answers and rubrics on an interactive terminal")
    return parser


def _revision() -> str | None:
    try:
        version = subprocess.run(
            [str(SERVER), "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=5, text=True,
        ).stdout
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    commit = re.search(r"\b[0-9a-f]{7,40}\b", version, re.I)
    return commit[0] if commit else None


@contextmanager
def local_server(gguf: Path, settings: LynxSettings, seed: int) -> Iterator[None]:
    """Always use a separate owned process. Never reuse a user's running session."""
    from lynx_core.model_server import is_server_running

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        settings.port = probe.getsockname()[1]
    command = [
        str(SERVER), "-m", str(gguf), "--offline", "--host", "127.0.0.1",
        "--port", str(settings.port), "--alias", settings.model_name,
        "-c", str(settings.context_size), "-ngl", "0", "-np", "1",
        "-s", str(seed), "--no-cache-prompt",
    ]
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        until = monotonic() + settings.startup_timeout
        while monotonic() < until and process.poll() is None:
            if is_server_running(settings, timeout=1) and process.poll() is None:
                break
            sleep(0.1)
        else:
            raise RuntimeError("The managed evaluation server did not start")
        yield
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        process.wait()


def _print(record: dict) -> None:
    print(json.dumps(record, ensure_ascii=False, allow_nan=False), flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = _options()
    args = parser.parse_args(argv)
    try:
        cases = load_cases(EXAM)
    except (ValueError, OSError, RecursionError):
        print("Exam validation failed. Check schema, IDs, fixtures and scoring.", file=sys.stderr)
        return 2
    if args.validate_only:
        print(f"VALIDATED {len(cases)}")
        return 0

    from lynx_core.evaluation_runner import Observation, isolated_profile, observe, record
    from lynx_core.turn_types import FailureKind

    if args.case_ids and set(args.case_ids) - {case.id for case in cases}:
        parser.error("Unknown case ID")
    if not 0 <= args.seed < 2**31:
        parser.error("Seed must be in the range 0 to 2147483647")
    selected = [case for case in cases
                if (not args.category or case.category in args.category)
                and (not args.case_ids or case.id in args.case_ids)][:args.limit]
    if not selected:
        parser.error("The case selection is empty")
    if args.review and not sys.stderr.isatty():
        parser.error("Manual review requires an interactive terminal")
    model = args.gguf
    settings = LynxSettings(model_name="lynx-eval", reasoning_mode=args.mode,
                            context_size=args.context, gpu_layers=0)
    quant = re.search(r"\b(?:I?Q[0-9](?:_[0-9A-Z]+)*|BF16|F16|F32)\b",
                      model.stem.upper().replace(".", "-"))
    schedule = [(trial + 1, case) for trial in range(args.repeat) for case in selected]
    rows = []
    startup_error = False
    with TemporaryDirectory() as temporary, isolated_profile(Path(temporary)):
        available = model.suffix.lower() == ".gguf" and model.is_file() and SERVER.is_file()
        _print({"mode": args.mode, "model": model.name if available else None,
                "quantization": quant[0] if available and quant else None,
                "server_revision": _revision() if available else None, "context": args.context,
                "seed": args.seed, "cache_prompt": False, "repeat": args.repeat,
                "cases": len(selected), "temperature": settings.temperature})
        if available:
            try:
                with local_server(model.resolve(), settings, args.seed):
                    for trial, case in schedule:
                        try:
                            result = observe(case.scenario, settings, deadline=args.deadline)
                        except (OSError, ValueError, RuntimeError):
                            result = Observation("", frozenset(), {}, FailureKind.WORKER)
                        row = record(case, result, trial)
                        rows.append(row)
                        _print(row)
                        if args.review and row["status"] == Status.MANUAL:
                            # JSON escaping prevents terminal controls from model output.
                            print(json.dumps({"case": case.id, "answer": result.answer,
                                              "rubric": case.expected}), file=sys.stderr)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                startup_error = True
                print("Local server unavailable. Remaining cases skipped.", file=sys.stderr)
        else:
            print("Local GGUF or llama-server unavailable. Inference skipped.", file=sys.stderr)
    for trial, case in schedule[len(rows):]:
        row = record(case, None, trial)
        rows.append(row)
        _print(row)
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss if available else None
    _print({"summary": summarize(rows), "largest_exited_child_peak_kib": peak or None})
    return 1 if startup_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
