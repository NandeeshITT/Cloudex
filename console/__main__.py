"""Start the console: python -m console"""

import os

from console.api import ApiClient
from console.shell import CloudexShell


def main() -> None:
    base_url = os.environ.get("CLOUDEX_API_URL", "http://127.0.0.1:8000")
    try:
        CloudexShell(ApiClient(base_url)).cmdloop()
    except KeyboardInterrupt:
        print("\nBye.")


if __name__ == "__main__":
    main()
