"""Make a new agent key and print it with its hash.

Since Step 6, admin-api makes the keys and stores their hashes. This script is
left for making a key by hand, for example in a test. Keep any key private,
for example in .env; the gateway never stores the key itself.
"""

import secrets

from policy import hash_key


def make_key() -> str:
    # 32 random bytes is 256 bits, far too many to guess.
    return "tg_" + secrets.token_urlsafe(32)


def main() -> None:
    key = make_key()
    print(f"key:        {key}")
    print(f"key_sha256: {hash_key(key)}")


if __name__ == "__main__":
    main()
