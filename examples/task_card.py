"""Print a verified guide section. No inference, shell commands or project access."""
import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CODES = ("TEXT", "IMPORT", "VOICE", "IMAGE", "PORT", "PACK")


def select(reply):
    # Some local servers emit an empty reasoning envelope in the final text.
    code = re.sub(r"^<think>\s*</think>\s*", "", reply.strip(), count=1)
    if code not in CODES:
        raise ValueError("No unique task. Choose a card manually.")
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    overview = text.partition("## Assistant task cards\n")[2].partition("## Choose the right file")[0]
    sections = re.split(r"(?m)^### (?=[1-6][.] )", overview)[1:]
    if len(sections) != len(CODES) or any(
        not card.startswith(f"{i}. ") or f"<!-- task {key} -->" not in card
        for i, (key, card) in enumerate(zip(CODES, sections), 1)
    ):
        raise ValueError("Guide mismatch. Use the README from this release.")
    return sections[CODES.index(code)].strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--menu", choices=["de"])
    args = parser.parse_args()
    if args.menu:
        menu = ROOT / "examples" / "locales" / "de" / "tasks.txt"
        print(menu.read_text(encoding="utf-8").strip())
        return 0
    try:
        reply = sys.stdin.read(257)
        if len(reply) > 256:
            raise ValueError("Reply too long. Choose a card manually.")
        print(select(reply))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
