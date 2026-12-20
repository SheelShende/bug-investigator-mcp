# Post-Mortem: Checkout 500 Errors

## Incident Overview
- **Incident Summary:** Users attempting to check out experienced `500 Internal Server Error` responses on `POST /api/checkout`.
- **First Error Logged:** `2026-12-17 18:44:11`
- **Root Cause:** A code update introduced an `INSERT` statement referencing a `discount_code` column on the `orders` table, but the underlying database schema (`orders` table) has no such column.

---

## 1. Error Logs & Traceback
The production logs show repeated `sqlite3.OperationalError` exceptions:

```text
2026-12-17 18:44:11 ERROR [api.checkout] Unhandled exception on POST /api/checkout (user_id=14, status=500)
Traceback (most recent call last):
  File "/app/routes/checkout.py", line 64, in create_order
    cursor.execute(
sqlite3.OperationalError: table orders has no column named discount_code
```

---

## 2. Offending GitHub Commit
- **Commit SHA:** `c2236b56a28b0810056cd3b23982c1e16eab0db2` (`c2236b5`)
- **Commit Message:** `feat(checkout): add promo discount_code support to create_order`
- **File Modified:** `app/routes/checkout.py`
- **Offending Code Change:**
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

---

## 3. Database Schema Verification
Inspecting the `orders` table schema via SQLite metadata confirms the absence of the `discount_code` column:

```sql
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
)
```

---

## 4. Affected Users Verification
Querying the `users` table for the user IDs extracted from the error logs (`user_id` 14, 27, and 31) confirmed all users exist in the database:

| user_id | name | email | city | plan | signup_date |
|---|---|---|---|---|---|
| **14** | Ayaan Choudhary | ayaan.choudhary14@example.com | Nagpur | free | 2026-08-21 |
| **27** | Arjun Gupta | arjun.gupta27@example.com | Pune | pro | 2026-08-29 |
| **31** | Diya Singh | diya.singh31@example.com | Delhi | free | 2026-10-01 |

---

## 5. Corrective Actions & Recommendations
1. **Immediate Fix (Option A - Rollback/Revert):** Revert commit `c2236b5` until database migrations are established.
2. **Database Migration (Option B - Schema Update):** Add the missing `discount_code` column to the `orders` table via migration:
   ```sql
   ALTER TABLE orders ADD COLUMN discount_code TEXT;
   ```
3. **Deployment Safety:** Ensure future feature additions that modify database queries are accompanied by corresponding database migration scripts and tested against staging environments.
