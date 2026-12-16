"""Project source operations for the single SAID command line."""
from pathlib import Path


def register(commands, operation):
    child = operation(commands, "sources", "List the audio and video files a workstation project file references; read-only")
    child.add_argument("file", type=Path)
    child.add_argument("--summary", action="store_true", help="Print counts and one row per referenced file")
    child.add_argument("--reader", help="Reader ID to use when the file name does not tell the format")


def run(args):
    from said.project import sources

    result = sources.inventory(args.file, reader=args.reader)
    return sources.summary(result) if args.summary else result
