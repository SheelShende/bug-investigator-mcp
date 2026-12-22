# Post-Mortem: Checkout 500 Errors due to Missing Column in Database

## Incident Overview
- **Date/Time:** December 17, 2026 (Multiple occurrences)
- **Impact:** Users attempting checkout received HTTP 500 Internal Server Error responses.
- **Root Cause:** A newly deployed feature added code referencing a `discount_code` column in the `orders` table, but the corresponding database schema migration was never executed in the production database.

---

## Technical Details

### 1. Offending Commit & Code Change
- **Commit SHA:** `c2236b56a28b0810056cd3b23982c1e16eab0db2`
- **Author:** SheelShende
- **Commit Message:** `feat(checkout): add promo discount_code support to create_order`
- **Offending File:** `app/routes/checkout.py`
- **Offending SQL Statement:**
  ```python
  cursor.execute(
      """
      INSERT INTO orders (
          user_id, product_id, quantity, total_amount, status, order_date, discount_code
      )
      VALUES (?, ?, ?, ?, ?, ?, ?)
      """,
      (user_id, product_id, quantity, total_amount, "pending", order_date, discount_code),
  )
  ```

### 2. Log Traceback Evidence
```text
2026-12-17 18:44:11 ERROR [api.checkout] Unhandled exception on POST /api/checkout (user_id=14, status=500)
Traceback (most recent call last):
  File "/app/routes/checkout.py", line 64, in create_order
    cursor.execute(
sqlite3.OperationalError: table orders has no column named discount_code
```

### 3. Database Schema Verification
Inspecting the live SQLite database (`orders` table schema):
```sql
CREATE TABLE orders (
  order_id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL,
  quantity INTEGER NOT NULL,
  total_amount REAL NOT NULL,
  status TEXT NOT NULL,
  order_date TEXT NOT NULL
);
```
*Note: The `discount_code` column is entirely absent from the `orders` table.*

### 4. Affected Users
The following users experienced 500 errors during checkout attempts:
- **User ID 14:** Ayaan Choudhary (`ayaan.choudhary14@example.com`)
- **User ID 27:** Arjun Gupta (`arjun.gupta27@example.com`)
- **User ID 31:** Diya Singh (`diya.singh31@example.com`)

---

## Remediation & Prevention

### Immediate Fix
Execute a schema migration to add the missing column to the production database:
```sql
ALTER TABLE orders ADD COLUMN discount_code TEXT;
```
Alternatively, revert commit `c2236b56a28b0810056cd3b23982c1e16eab0db2` if discount code support is not yet ready for production.

### Preventative Measures
1. **Migration Management:** Ensure automated database migrations (e.g., Alembic / Flyway) run as part of the CI/CD deployment pipeline before application code is updated.
2. **Integration Testing:** Add integration tests that verify database schema compatibility against model/query statements.
