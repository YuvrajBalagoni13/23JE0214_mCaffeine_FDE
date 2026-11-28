CREATE TABLE users (
  id SERIAL PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  full_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  is_creator BOOLEAN NOT NULL DEFAULT FALSE,
  is_approver BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE purchase_orders (
  id SERIAL PRIMARY KEY,
  po_number TEXT UNIQUE NOT NULL,        -- unique in the DB itself
  po_date DATE,
  vendor_name TEXT,
  total_amount NUMERIC(14,2),            -- never float
  status TEXT NOT NULL DEFAULT 'DRAFT'
    CHECK (status IN ('DRAFT','SUBMITTED','APPROVED','REJECTED')),
  created_by INT NOT NULL REFERENCES users(id),
  rejection_reason TEXT,
  pdf_path TEXT,
  extraction_method TEXT,                -- 'text_layer' or 'manual'
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE po_line_items (
  id SERIAL PRIMARY KEY,
  po_id INT NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
  sku TEXT,
  description TEXT,
  quantity NUMERIC(12,2),
  unit_price NUMERIC(14,2),
  line_total NUMERIC(14,2)
);

CREATE TABLE po_history (
  id SERIAL PRIMARY KEY,
  po_id INT NOT NULL REFERENCES purchase_orders(id),
  actor_id INT NOT NULL REFERENCES users(id),
  action TEXT NOT NULL,                  -- SUBMIT / APPROVE / REJECT / RESUBMIT
  remark TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()  -- server time
);

-- History is append-only, enforced by the database
CREATE FUNCTION block_history_changes() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'po_history is append-only';
END; $$ LANGUAGE plpgsql;

CREATE TRIGGER po_history_no_update_delete
BEFORE UPDATE OR DELETE ON po_history
FOR EACH ROW EXECUTE FUNCTION block_history_changes();

-- Lock out Supabase's public REST API; only your backend uses these tables
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE po_line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE po_history ENABLE ROW LEVEL SECURITY;
