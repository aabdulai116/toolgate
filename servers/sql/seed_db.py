"""Write db/shop.sql, the fake sample data that sql-server reads.

Run: python servers/sql/seed_db.py
The data is made up. A fixed random seed makes every run produce the same rows,
so tests can count on them. The file is committed; Postgres loads it the first
time it starts (see db/init.sh). A test checks that it is up to date.
"""

import random
from pathlib import Path

OUTPUT_PATH = Path(__file__).resolve().parents[2] / "db" / "shop.sql"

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
    id integer PRIMARY KEY,
    name text NOT NULL,
    category text NOT NULL,
    price_cents integer NOT NULL
);
CREATE TABLE customers (
    id integer PRIMARY KEY,
    name text NOT NULL,
    city text NOT NULL
);
CREATE TABLE orders (
    id integer PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers(id),
    product_id integer NOT NULL REFERENCES products(id),
    quantity integer NOT NULL,
    ordered_on date NOT NULL
);
"""

ACCESS = """
-- sql_reader may read these tables and nothing else. It may not make
-- temporary tables either, which every role may do by default.
GRANT SELECT ON ALL TABLES IN SCHEMA public TO sql_reader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO sql_reader', current_database());
END
$$;
"""


def sql_text(value: str) -> str:
    # Doubling single quotes is how SQL writes a quote inside a string.
    escaped = value.replace("'", "''")
    return "'" + escaped + "'"


def build_shop_sql() -> str:
    rng = random.Random(42)
    lines = ["-- Made by servers/sql/seed_db.py. Do not edit by hand.", SCHEMA]

    product_id = 0
    for name, category, price_cents in PRODUCTS:
        product_id += 1
        lines.append(
            f"INSERT INTO products VALUES ({product_id}, {sql_text(name)}, {sql_text(category)}, {price_cents});"
        )

    customer_id = 0
    for name, city in CUSTOMERS:
        customer_id += 1
        lines.append(f"INSERT INTO customers VALUES ({customer_id}, {sql_text(name)}, {sql_text(city)});")

    for order_id in range(1, ORDER_COUNT + 1):
        customer = rng.randint(1, len(CUSTOMERS))
        product = rng.randint(1, len(PRODUCTS))
        quantity = rng.randint(1, 3)
        month = rng.randint(1, 11)
        day = rng.randint(1, 28)
        ordered_on = f"2026-{month:02d}-{day:02d}"
        lines.append(f"INSERT INTO orders VALUES ({order_id}, {customer}, {product}, {quantity}, '{ordered_on}');")

    lines.append(ACCESS)
    return "\n".join(lines)


if __name__ == "__main__":
    OUTPUT_PATH.write_text(build_shop_sql())
    print(f"Wrote {OUTPUT_PATH}")
