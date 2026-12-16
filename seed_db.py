import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path("sample.db")

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan",
    "Diya", "Ananya", "Isha", "Kavya", "Meera", "Riya", "Saanvi", "Tanvi",
    "Rohan", "Kabir", "Neha", "Priya", "Vikram", "Sneha", "Karan", "Pooja",
]
LAST_NAMES = [
    "Sharma", "Verma", "Patel", "Deshmukh", "Kulkarni", "Joshi", "Mehta",
    "Nair", "Reddy", "Iyer", "Gupta", "Malhotra", "Singh", "Choudhary",
]
CITIES = ["Nagpur", "Pune", "Mumbai", "Bengaluru", "Hyderabad", "Delhi", "Chennai"]
PLANS = ["free", "pro", "enterprise"]

PRODUCTS = [
    ("Mechanical Keyboard", "Electronics", 89.99, 45),
    ("Wireless Mouse", "Electronics", 39.99, 120),
    ("USB-C Hub (7-in-1)", "Electronics", 49.50, 80),
    ("27-inch 4K Monitor", "Electronics", 329.00, 25),
    ("Noise-Cancelling Headphones", "Electronics", 199.00, 40),
    ("Ergonomic Laptop Stand", "Accessories", 34.99, 150),
    ("Desk Mat (XL)", "Accessories", 24.99, 200),
    ("Webcam 1080p", "Electronics", 59.99, 60),
    ("LED Desk Lamp", "Home Office", 42.00, 90),
    ("Standing Desk Converter", "Home Office", 179.00, 30),
    ("Blue Light Glasses", "Accessories", 29.00, 110),
    ("Cable Management Tray", "Home Office", 27.50, 140),
    ("Laptop Sleeve 16-inch", "Accessories", 22.00, 175),
    ("Portable SSD 1TB", "Electronics", 109.99, 55),
    ("Smart Coffee Mug", "Home Office", 64.99, 35),
]

STATUSES = ["completed", "completed", "completed", "pending", "cancelled", "refunded"]


def seed_database() -> None:
    random.seed(42)

    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            city TEXT NOT NULL,
            plan TEXT NOT NULL CHECK (plan IN ('free', 'pro', 'enterprise')),
            signup_date TEXT NOT NULL
        );

        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            price REAL NOT NULL,
            stock INTEGER NOT NULL
        );

        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            total_amount REAL NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('completed', 'pending', 'cancelled', 'refunded')),
            order_date TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(user_id),
            FOREIGN KEY (product_id) REFERENCES products(product_id)
        );
        """
    )

    now = datetime.now()

    # Seed 50 users
    users = []
    for i in range(1, 51):
        first = random.choice(FIRST_NAMES)
        last = random.choice(LAST_NAMES)
        name = f"{first} {last}"
        email = f"{first.lower()}.{last.lower()}{i}@example.com"
        city = random.choice(CITIES)
        plan = random.choices(PLANS, weights=[60, 30, 10])[0]
        signup_date = (now - timedelta(days=random.randint(1, 180))).strftime("%Y-%m-%d")
        users.append((name, email, city, plan, signup_date))

    cur.executemany(
        "INSERT INTO users (name, email, city, plan, signup_date) VALUES (?, ?, ?, ?, ?);",
        users,
    )

    # Seed 15 products
    cur.executemany(
        "INSERT INTO products (name, category, price, stock) VALUES (?, ?, ?, ?);",
        PRODUCTS,
    )

    # Fetch product prices for accurate order totals
    price_map = {
        row[0]: row[1]
        for row in cur.execute("SELECT product_id, price FROM products;").fetchall()
    }

    # Seed 200 orders across the last 90 days
    orders = []
    for _ in range(200):
        user_id = random.randint(1, 50)
        product_id = random.randint(1, len(PRODUCTS))
        quantity = random.choices([1, 2, 3, 4], weights=[60, 25, 10, 5])[0]
        total_amount = round(price_map[product_id] * quantity, 2)
        status = random.choice(STATUSES)
        order_date = (now - timedelta(days=random.randint(0, 90))).strftime("%Y-%m-%d")
        orders.append((user_id, product_id, quantity, total_amount, status, order_date))

    cur.executemany(
        """
        INSERT INTO orders (user_id, product_id, quantity, total_amount, status, order_date)
        VALUES (?, ?, ?, ?, ?, ?);
        """,
        orders,
    )

    conn.commit()
    conn.close()
    print(f"Created {DB_PATH.resolve()} with 50 users, 15 products, and 200 orders.")


if __name__ == "__main__":
    seed_database()