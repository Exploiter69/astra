"""CLI boundary. The legacy implementation is isolated in core.legacy."""
import sys
from .core.legacy import main as legacy_main

def main(argv=None):
    if argv is None:
        # `inspect` is safe/read-only. When stdin is piped, make it consume
        # that stream automatically instead of unexpectedly reading the
        # clipboard. Explicit `inspect -` remains supported by legacy_main.
        if len(sys.argv) >= 2 and sys.argv[1] == "inspect" and not sys.stdin.isatty() and len(sys.argv) == 2:
            sys.argv.append("-")
            try:
                return legacy_main()
            finally:
                sys.argv.pop()
        return legacy_main()
    old = sys.argv
    try:
        sys.argv = [old[0], *argv]
        return legacy_main()
    finally:
        sys.argv = old
