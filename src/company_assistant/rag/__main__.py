"""Command line for the semantic index.

    uv run python -m company_assistant.rag sync      # incremental update
    uv run python -m company_assistant.rag rebuild   # full local rebuild
    uv run python -m company_assistant.rag status    # show last-indexed status
"""

import argparse

from company_assistant.connectors import load_all_documents
from company_assistant.rag.index import SemanticIndex


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the semantic index.")
    parser.add_argument("command", choices=["sync", "rebuild", "status"])
    parser.add_argument("--strategy", choices=["record", "paragraph"], default="paragraph")
    args = parser.parse_args()

    index = SemanticIndex(strategy=args.strategy)
    if args.command == "status":
        status = index.status()
        print(status.model_dump_json(indent=2) if status else "Index has not been built.")
        return
    documents = load_all_documents()
    status = index.sync(documents) if args.command == "sync" else index.rebuild(documents)
    print(status.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
