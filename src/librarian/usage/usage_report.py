"""Show both spending guards without making API calls."""

import argparse

from src.librarian.usage import embedding_usage, subq_usage


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--voyage-total", type=int, help="Dashboard tokens for the same project and period"
    )
    args = parser.parse_args()
    if args.voyage_total is not None and args.voyage_total < 0:
        parser.error("Expected a non-negative total")
    for path in (embedding_usage.LEDGER, subq_usage.LEDGER):
        if not path.is_file() or not path.stat().st_size:
            parser.error(f"Missing counter: {path.name}")
    embedding_usage.report(args.voyage_total)
    subq_usage.report()


if __name__ == "__main__":
    main()
