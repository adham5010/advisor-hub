"""python -m advisor serve | daily | check | backtest"""
import sys

cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
if cmd == "serve":
    from .server import serve
    serve()
elif cmd in ("daily", "check", "backtest"):
    from . import engine
    {"daily": engine.run_daily, "check": engine.run_check,
     "backtest": lambda: engine.run_backtest(offline="--online" not in sys.argv)}[cmd]()
else:
    print(__doc__)
    sys.exit(1)
