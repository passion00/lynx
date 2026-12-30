"""Disposable Linux child. Only application code chooses the operation."""

import json
import resource
import sys
from pathlib import Path


def limit(kind: int, value: int) -> None:
    _, hard = resource.getrlimit(kind)
    actual = value if hard == resource.RLIM_INFINITY else min(hard, value)
    resource.setrlimit(kind, (actual, actual))


def main(task: str) -> None:
    limit(resource.RLIMIT_CORE, 0)
    limit(resource.RLIMIT_CPU, 5)
    limit(resource.RLIMIT_AS, 512 * 1024 * 1024)
    limit(resource.RLIMIT_FSIZE, 0)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from lynx_core.isolated import DOCUMENT_TYPES, MAX_BYTES, MAX_MATH_BYTES
    from lynx_core.profile_storage import protect_process
    from lynx_core.turn_types import FailureKind, TurnFailure

    protect_process()
    math = task == "math"
    bound = MAX_MATH_BYTES if math else MAX_BYTES
    try:
        raw = sys.stdin.buffer.read(bound + 1)
        if len(raw) > bound:
            raise TurnFailure(FailureKind.LIMIT, "Input size limit exceeded.")
        if math:
            from lynx_core.arithmetic import basic

            payload = json.loads(raw)
            result = basic(payload)
            if result is None:
                from lynx_core.algebra import evaluate

                result = evaluate(payload)
        elif task in DOCUMENT_TYPES:
            from lynx_core.document_parser import extract

            result = extract(task, raw)
        else:
            raise ValueError
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > bound:
            raise TurnFailure(FailureKind.LIMIT, "Result exceeds the output limit.")
    except TurnFailure as error:
        encoded = json.dumps({"failure": error.kind, "message": str(error)}).encode()
    except (MemoryError, RecursionError):
        encoded = b'{"failure":"limit","message":"Worker resource limit reached."}'
    except Exception:
        # Third-party parsers may include document contents in errors.
        message = "Unsupported calculation." if math else "Malformed or unsupported document."
        encoded = json.dumps({"failure": "invalid", "message": message}).encode()
    sys.stdout.buffer.write(encoded)


if __name__ == "__main__":
    main(sys.argv[1])
