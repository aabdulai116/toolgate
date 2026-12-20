"""Build the fake sample database that sql-server reads.

Run: python servers/sql/seed_db.py
The data is made up. A fixed random seed makes every run produce the same rows,
so tests can count on them.
"""

import random
import sqlite3
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "sample.db"

PRODUCTS = [
    ("Mechanical keyboard", "hardware", 8900),
    ("USB-C dock", "hardware", 12900),
    ("27 inch monitor", "hardware", 24900),
    ("Noise cancelling headphones", "hardware", 19900),
    ("Laptop stand", "hardware", 3900),
    ("Team chat, yearly seat", "software", 9600),
    ("Code editor license", "software", 4900),
    ("Cloud backup, 1 TB", "software", 11900),
    ("Intro to SQL course", "training", 2900),
    ("Kubernetes workshop", "training", 39900),
]

CUSTOMERS = [
    ("Ada Okafor", "Chicago"),
    ("Ben Liu", "Austin"),
    ("Carla Mendes", "Chicago"),
    ("Dev Patel", "Seattle"),
    ("Elena Ruiz", "Austin"),
    ("Femi Adeyemi", "Atlanta"),
    ("Grace Kim", "Seattle"),
    ("Hugo Laurent", "Boston"),
    ("Ivy Chen", "Boston"),
    ("Jamal Brooks", "Atlanta"),
    ("Kara Novak", "Chicago"),
    ("Luis Ortega", "Austin"),
    ("Mina Haddad", "Seattle"),
    ("Noah Fischer", "Boston"),
    ("Omar Siddiqui", "Atlanta"),
]

ORDER_COUNT = 40

SCHEMA = """
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_cents INTEGER NOT NULL
);
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL,
    ordered_on TEXT NOT NULL
);
"""


def create_sample_db(path: Path) -> None:
    # Always start from an empty file so reruns give the same result.
    if path.exists():
        path.unlink()

    rng = random.Random(42)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO products (name, category, price_cents) VALUES (?, ?, ?)",
            PRODUCTS,
        )
        connection.executemany(
            "INSERT INTO customers (name, city) VALUES (?, ?)",
            CUSTOMERS,
        )

        orders = []
        for _ in range(ORDER_COUNT):
            customer_id = rng.randint(1, len(CUSTOMERS))
            product_id = rng.randint(1, len(PRODUCTS))
            quantity = rng.randint(1, 3)
            month = rng.randint(1, 11)
            day = rng.randint(1, 28)
            ordered_on = f"2026-{month:02d}-{day:02d}"
            orders.append((customer_id, product_id, quantity, ordered_on))
        connection.executemany(
            "INSERT INTO orders (customer_id, product_id, quantity, ordered_on) VALUES (?, ?, ?, ?)",
            orders,
        )
        connection.commit()
    finally:
        connection.close()


if __name__ == "__main__":
    create_sample_db(DEFAULT_PATH)
    print(f"Wrote {DEFAULT_PATH}")
