-- Made by servers/sql/seed_db.py. Do not edit by hand.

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

INSERT INTO products VALUES (1, 'Mechanical keyboard', 'hardware', 8900);
INSERT INTO products VALUES (2, 'USB-C dock', 'hardware', 12900);
INSERT INTO products VALUES (3, '27 inch monitor', 'hardware', 24900);
INSERT INTO products VALUES (4, 'Noise cancelling headphones', 'hardware', 19900);
INSERT INTO products VALUES (5, 'Laptop stand', 'hardware', 3900);
INSERT INTO products VALUES (6, 'Team chat, yearly seat', 'software', 9600);
INSERT INTO products VALUES (7, 'Code editor license', 'software', 4900);
INSERT INTO products VALUES (8, 'Cloud backup, 1 TB', 'software', 11900);
INSERT INTO products VALUES (9, 'Intro to SQL course', 'training', 2900);
INSERT INTO products VALUES (10, 'Kubernetes workshop', 'training', 39900);
INSERT INTO customers VALUES (1, 'Ada Okafor', 'Chicago');
INSERT INTO customers VALUES (2, 'Ben Liu', 'Austin');
INSERT INTO customers VALUES (3, 'Carla Mendes', 'Chicago');
INSERT INTO customers VALUES (4, 'Dev Patel', 'Seattle');
INSERT INTO customers VALUES (5, 'Elena Ruiz', 'Austin');
INSERT INTO customers VALUES (6, 'Femi Adeyemi', 'Atlanta');
INSERT INTO customers VALUES (7, 'Grace Kim', 'Seattle');
INSERT INTO customers VALUES (8, 'Hugo Laurent', 'Boston');
INSERT INTO customers VALUES (9, 'Ivy Chen', 'Boston');
INSERT INTO customers VALUES (10, 'Jamal Brooks', 'Atlanta');
INSERT INTO customers VALUES (11, 'Kara Novak', 'Chicago');
INSERT INTO customers VALUES (12, 'Luis Ortega', 'Austin');
INSERT INTO customers VALUES (13, 'Mina Haddad', 'Seattle');
INSERT INTO customers VALUES (14, 'Noah Fischer', 'Boston');
INSERT INTO customers VALUES (15, 'Omar Siddiqui', 'Atlanta');
INSERT INTO orders VALUES (1, 11, 2, 1, '2026-05-08');
INSERT INTO orders VALUES (2, 4, 3, 3, '2026-02-22');
INSERT INTO orders VALUES (3, 12, 9, 1, '2026-10-14');
INSERT INTO orders VALUES (4, 1, 1, 1, '2026-04-08');
INSERT INTO orders VALUES (5, 9, 10, 1, '2026-09-07');
INSERT INTO orders VALUES (6, 12, 9, 2, '2026-04-15');
INSERT INTO orders VALUES (7, 10, 5, 1, '2026-03-23');
INSERT INTO orders VALUES (8, 7, 6, 2, '2026-03-07');
INSERT INTO orders VALUES (9, 13, 6, 1, '2026-02-13');
INSERT INTO orders VALUES (10, 2, 6, 2, '2026-10-09');
INSERT INTO orders VALUES (11, 13, 1, 3, '2026-08-18');
INSERT INTO orders VALUES (12, 2, 7, 1, '2026-09-10');
INSERT INTO orders VALUES (13, 14, 10, 2, '2026-10-07');
INSERT INTO orders VALUES (14, 12, 2, 1, '2026-11-08');
INSERT INTO orders VALUES (15, 13, 5, 1, '2026-04-28');
INSERT INTO orders VALUES (16, 2, 7, 2, '2026-08-21');
INSERT INTO orders VALUES (17, 14, 6, 1, '2026-06-12');
INSERT INTO orders VALUES (18, 4, 5, 3, '2026-11-21');
INSERT INTO orders VALUES (19, 2, 10, 3, '2026-03-18');
INSERT INTO orders VALUES (20, 12, 4, 1, '2026-08-13');
INSERT INTO orders VALUES (21, 5, 9, 1, '2026-11-11');
INSERT INTO orders VALUES (22, 14, 1, 1, '2026-01-26');
INSERT INTO orders VALUES (23, 6, 7, 2, '2026-02-07');
INSERT INTO orders VALUES (24, 15, 10, 3, '2026-06-07');
INSERT INTO orders VALUES (25, 11, 8, 2, '2026-11-15');
INSERT INTO orders VALUES (26, 3, 5, 1, '2026-04-24');
INSERT INTO orders VALUES (27, 9, 9, 2, '2026-10-14');
INSERT INTO orders VALUES (28, 15, 10, 2, '2026-06-08');
INSERT INTO orders VALUES (29, 3, 9, 2, '2026-02-25');
INSERT INTO orders VALUES (30, 1, 2, 1, '2026-11-06');
INSERT INTO orders VALUES (31, 13, 7, 3, '2026-02-13');
INSERT INTO orders VALUES (32, 7, 10, 2, '2026-09-09');
INSERT INTO orders VALUES (33, 9, 1, 3, '2026-02-22');
INSERT INTO orders VALUES (34, 15, 9, 2, '2026-11-11');
INSERT INTO orders VALUES (35, 2, 5, 2, '2026-03-15');
INSERT INTO orders VALUES (36, 1, 5, 3, '2026-03-17');
INSERT INTO orders VALUES (37, 15, 2, 3, '2026-05-27');
INSERT INTO orders VALUES (38, 11, 9, 3, '2026-04-05');
INSERT INTO orders VALUES (39, 6, 3, 3, '2026-09-01');
INSERT INTO orders VALUES (40, 10, 6, 2, '2026-01-04');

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
