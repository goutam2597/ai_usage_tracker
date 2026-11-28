"""Command line entry point: python -m tracker [scan|serve|stats]."""
from __future__ import annotations

import argparse
import sys

from .core import DB_PATH, connect


def cmd_scan(args) -> int:
    from .scan import scan
    print("Scanning local AI tool stores ...\n", flush=True)
    s = scan(verbose=True)
    if s["errors"]:
        print(f"\n  {s['errors']} source(s) reported errors (see Sources tab).")
    return 0


def cmd_serve(args) -> int:
    from .server import serve
    serve(host=args.host, port=args.port, auto=not args.no_auto,
          interval=args.interval, open_browser=args.open, do_scan=not args.no_scan)
    return 0


def cmd_stats(args) -> int:
    con = connect()
    try:
        rows = con.execute("""
            SELECT tool, provider, model, COUNT(*) n,
                   SUM(input_tokens+output_tokens+reasoning_tokens
                       +cache_read_tokens+cache_write_tokens) tokens,
                   SUM(cost_usd) cost
            FROM usage_event GROUP BY tool, provider, model
            ORDER BY cost DESC, tokens DESC
        """).fetchall()
        total_cost = sum(r["cost"] for r in rows)
        total_tokens = sum(r["tokens"] for r in rows)
        print(f"\n  {sum(r['n'] for r in rows):,} requests | "
              f"{total_tokens:,} tokens | ${total_cost:,.2f}\n")
        print(f"  {'tool':<14} {'provider':<16} {'model':<34} {'req':>7} {'tokens':>13} {'cost':>10}")
        print("  " + "-" * 100)
        for r in rows[:40]:
            print(f"  {r['tool'][:14]:<14} {r['provider'][:16]:<16} "
                  f"{(r['model'] or '')[:34]:<34} {r['n']:>7,} {r['tokens']:>13,} "
                  f"{('$%.2f' % r['cost']):>10}")
    finally:
        con.close()
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="ai-usage",
        description="Local AI usage + cost tracker for this PC.")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("scan", help="read tool logs and rebuild the database")
    s.set_defaults(func=cmd_scan)

    v = sub.add_parser("serve", help="start the dashboard")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8787)
    v.add_argument("--interval", type=int, default=300,
                   help="auto-rescan seconds (0 disables)")
    v.add_argument("--no-auto", action="store_true", help="disable periodic rescans")
    v.add_argument("--no-scan", action="store_true", help="skip scan on startup")
    v.add_argument("--open", action="store_true", help="open the browser")
    v.set_defaults(func=cmd_serve)

    t = sub.add_parser("stats", help="print totals in the terminal")
    t.set_defaults(func=cmd_stats)

    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        args = p.parse_args(["serve", "--open"])
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
