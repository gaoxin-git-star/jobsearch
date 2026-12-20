"""Run the full roster or a selected subset, writing database and history together."""

import sys
import json
from directory import verify
from main import init_db


def main():
    init_db()
    log = verify(sys.argv[1:] or None)
    print(
        json.dumps(
            {k: v for k, v in log.items() if k not in ("items", "legacy_hidden")}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    main()
