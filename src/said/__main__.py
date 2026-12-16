from said.cli import main

if __name__ == '__main__':
    from said.ui.lifecycle import supervise
    result = supervise()
    raise SystemExit(main() if result is None else result)
