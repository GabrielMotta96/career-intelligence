"""Create a bearer token for the Cowork connector (run it yourself, at deployment or rotation).

Prints the token ONCE (paste it into the connector's "API key / bearer token" field in Claude)
and its SHA-256 (store it with `supabase secrets set CONNECTOR_TOKEN_SHA256=<hash>`, or
CONNECTOR_TOKEN_SHA256_NEXT while rotating). The token itself is stored nowhere by this script:
the server keeps only the hash. Never commit, log or share the token.
"""

import argparse
import hashlib
import secrets


def main() -> None:
    # A real parser so that --help (or a typo) never prints a token by accident.
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    token = secrets.token_urlsafe(32)  # 256 bits, 43 characters [A-Za-z0-9_-]
    print("Token (copy into Claude now; it is not saved anywhere):")
    print(token)
    print("\nSHA-256 for the Supabase secret:")
    print(hashlib.sha256(token.encode("ascii")).hexdigest())


if __name__ == "__main__":
    main()
