# Investigation Report: Missing `discount_code` Column in `orders` Table

## Investigation Summary
We inspected the latest 3 commits in the GitHub repository (`SheelShende/Medicine-Recognition-System`), reviewed the code diffs, examined the production database schema, and searched the production logs.

### 1. Code Commit Analysis
- **Commit SHA:** `c2236b56a28b0810056cd3b23982c1e16eab0db2`
- **Author/Message:** `SheelShende` — `feat(checkout): add promo discount_code support to create_order`
- **File Modified:** `app/routes/checkout.py`
- **Offending Code:**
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
  The code references a column named **`discount_code`**.

---

### 2. Database Schema Verification
Inspected the `orders` table using `describe_table`:
- `order_id` (INTEGER)
- `user_id` (INTEGER)
- `product_id` (INTEGER)
- `quantity` (INTEGER)
- `total_amount` (REAL)
- `status` (TEXT)
- `order_date` (TEXT)

**Mismatch Confirmed:** The `orders` table **does not** contain the `discount_code` column.

---

### 3. Production Log Evidence
Log search for `discount_code` revealed multiple `sqlite3.OperationalError` exceptions:
```text
sqlite3.OperationalError: table orders has no column named discount_code
```

---

## Recommended Fix

To resolve this bug, either add the missing column to the database via migration or revert/update the code.

### Option A: Database Migration (Recommended if promo codes are intended)
Run the following SQL migration against the production database:
```sql
ALTER TABLE orders ADD COLUMN discount_code TEXT;
```

### Option B: Code Rollback / Adjustment
Remove references to `discount_code` from `app/routes/checkout.py` if promo code support was prematurely deployed without schema migrations.
