"""Entry point: python -m phd_search <setup|serve>."""

import argparse
import sys


def _cmd_setup(_args: argparse.Namespace) -> None:
    from phd_search import db, embeddings

    print("Initialising database...")
    db.init_db()
    db.migrate_db()
    print("Downloading embedding model (~65 MB, cached in ~/.cache/phd-search)...")
    embeddings.embed_one("warmup")
    print("Done. Run 'phd-search serve' (or 'python -m phd_search serve') to start.")


def _cmd_serve(args: argparse.Namespace) -> None:
    from phd_search.serve import run

    run(port=args.port)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="phd-search",
        description="PhD advisor search tool.",
    )
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.required = True

    sub.add_parser("setup", help="Initialise database and download embedding model")

    serve_p = sub.add_parser("serve", help="Start the web server")
    serve_p.add_argument("--port", type=int, default=8080, help="Port to listen on")

    args = parser.parse_args()
    if args.command == "setup":
        _cmd_setup(args)
    else:
        _cmd_serve(args)


if __name__ == "__main__":
    main()
