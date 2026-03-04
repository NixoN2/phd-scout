"""Entry point: python -m phd_scout <setup|serve>."""

import argparse
import sys


def _cmd_setup(_args: argparse.Namespace) -> None:
    from phd_scout import db, embeddings

    print("Initialising database...")
    db.init_db()
    db.migrate_db()
    print("Downloading embedding model (~65 MB, cached in ~/.cache/phd-scout)...")
    embeddings.embed_one("warmup")
    print("Done. Run 'phd-scout serve' to start.")


def _cmd_serve(args: argparse.Namespace) -> None:
    from phd_scout.serve import run

    run(port=args.port)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="phd-scout",
        description="PhD Scout — find and track PhD advisor candidates.",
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
