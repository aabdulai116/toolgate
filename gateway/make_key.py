"""Make a new agent key and print it with its hash.

Put the hash in policy.yaml and keep the key itself somewhere private, such as
a .env file. The key is shown only once; the gateway never stores it.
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
