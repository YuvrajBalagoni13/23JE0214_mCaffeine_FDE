#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-http://127.0.0.1:8000}"
BASE_URL="${BASE_URL%/}"
PASS="Test@12345"
RUN_ID="$(date +%s)"
PO_NUM="SMOKE-${RUN_ID}"

echo "Running smoke tests against: ${BASE_URL}"

json_field() {
  python3 -c 'import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {"d": d}))' "$1"
}

assert_status() {
  local expected="$1"
  local actual="$2"
  local label="$3"
  if [[ "$actual" != "$expected" ]]; then
    echo "FAIL [$label]: expected HTTP $expected, got HTTP $actual"
    exit 1
  fi
  echo "PASS [$label]: HTTP $actual"
}

# 1. Health check
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" "${BASE_URL}/health")
assert_status "200" "$code" "GET /health"

# 2. Unauthenticated request -> 401
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" "${BASE_URL}/api/pos")
assert_status "401" "$code" "Unauthenticated GET /api/pos"

# 3. Log in all 4 test users
login_user() {
  local user="$1"
  local resp
  resp=$(curl -s -f -X POST "${BASE_URL}/api/login" \
    -H "Content-Type: application/json" \
    -d "{\"username\":\"${user}\",\"password\":\"${PASS}\"}")
  echo "$resp" | json_field "d['token']"
}

TOK_C1=$(login_user "creator1")
TOK_C2=$(login_user "creator2")
TOK_A1=$(login_user "approver1")
TOK_L1=$(login_user "lead1")
echo "PASS [Login]: authenticated creator1, creator2, approver1, lead1"

# 4. Missing po_number -> friendly 422
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST "${BASE_URL}/api/pos" \
  -H "Authorization: Bearer ${TOK_C1}" \
  -H "Content-Type: application/json" \
  -d '{"po_number":"","vendor_name":"ABC"}')
assert_status "422" "$code" "Draft without po_number returns 422"

# 5. Non-creator (approver1) cannot create PO -> 403
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST "${BASE_URL}/api/pos" \
  -H "Authorization: Bearer ${TOK_A1}" \
  -H "Content-Type: application/json" \
  -d "{\"po_number\":\"${PO_NUM}-NO\"}")
assert_status "403" "$code" "Approver cannot create PO"

# 6. creator1 creates DRAFT
resp=$(curl -s -w "\n%{http_code}" -X POST "${BASE_URL}/api/pos" \
  -H "Authorization: Bearer ${TOK_C1}" \
  -H "Content-Type: application/json" \
  -d "{
    \"po_number\":\"${PO_NUM}\",
    \"po_date\":\"2026-11-15\",
    \"vendor_name\":\"ABC Industries\",
    \"total_amount\":\"1200.00\",
    \"line_items\":[{\"sku\":\"MC-001\",\"description\":\"Body Wash\",\"quantity\":10,\"unit_price\":120,\"line_total\":1200}]
  }")
code=$(echo "$resp" | tail -n1)
body=$(echo "$resp" | sed '$d')
assert_status "201" "$code" "creator1 creates DRAFT"
PO_ID=$(echo "$body" | json_field "d['po']['id']")

# 7. Duplicate po_number -> 409
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST "${BASE_URL}/api/pos" \
  -H "Authorization: Bearer ${TOK_C2}" \
  -H "Content-Type: application/json" \
  -d "{\"po_number\":\"${PO_NUM}\"}")
assert_status "409" "$code" "Duplicate po_number returns 409"

# 8. creator2 cannot view creator1's DRAFT -> 404
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" \
  -H "Authorization: Bearer ${TOK_C2}" \
  "${BASE_URL}/api/pos/${PO_ID}")
assert_status "404" "$code" "creator2 cannot view creator1 PO"

# 9. approver1 cannot view creator1's DRAFT -> 404
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" \
  -H "Authorization: Bearer ${TOK_A1}" \
  "${BASE_URL}/api/pos/${PO_ID}")
assert_status "404" "$code" "approver1 cannot view DRAFT"

# 10. creator1 submits PO
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_C1}" \
  "${BASE_URL}/api/pos/${PO_ID}/submit")
assert_status "200" "$code" "creator1 submits PO"

# 11. creator1 cannot edit SUBMITTED PO -> 409
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X PUT \
  -H "Authorization: Bearer ${TOK_C1}" \
  -H "Content-Type: application/json" \
  -d "{\"po_number\":\"${PO_NUM}\",\"vendor_name\":\"Changed\"}" \
  "${BASE_URL}/api/pos/${PO_ID}")
assert_status "409" "$code" "creator1 cannot edit SUBMITTED PO"

# 12. creator1 cannot approve -> 403
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_C1}" \
  "${BASE_URL}/api/pos/${PO_ID}/approve")
assert_status "403" "$code" "creator1 cannot approve PO"

# 13. approver1 cannot reject with empty reason -> 422
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_A1}" \
  -H "Content-Type: application/json" \
  -d '{"reason":"   "}' \
  "${BASE_URL}/api/pos/${PO_ID}/reject")
assert_status "422" "$code" "Reject with blank reason returns 422"

# 14. approver1 rejects with reason
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_A1}" \
  -H "Content-Type: application/json" \
  -d '{"reason":"Rate too high"}' \
  "${BASE_URL}/api/pos/${PO_ID}/reject")
assert_status "200" "$code" "approver1 rejects PO"

# 15. creator1 edits and resubmits (rejection_reason cleared)
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X PUT \
  -H "Authorization: Bearer ${TOK_C1}" \
  -H "Content-Type: application/json" \
  -d "{
    \"po_number\":\"${PO_NUM}\",
    \"po_date\":\"2026-11-15\",
    \"vendor_name\":\"ABC Industries\",
    \"total_amount\":\"1000.00\",
    \"line_items\":[{\"sku\":\"MC-001\",\"description\":\"Body Wash\",\"quantity\":10,\"unit_price\":100,\"line_total\":1000}]
  }" \
  "${BASE_URL}/api/pos/${PO_ID}")
assert_status "200" "$code" "creator1 edits REJECTED PO"

resp=$(curl -s -w "\n%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_C1}" \
  "${BASE_URL}/api/pos/${PO_ID}/submit")
code=$(echo "$resp" | tail -n1)
body=$(echo "$resp" | sed '$d')
assert_status "200" "$code" "creator1 resubmits PO"
rej_reason=$(echo "$body" | json_field "d['po']['rejection_reason']")
if [[ "$rej_reason" != "None" ]]; then
  echo "FAIL [Resubmit]: expected rejection_reason=None, got $rej_reason"
  exit 1
fi
echo "PASS [Resubmit]: rejection_reason cleared on resubmit"

# 16. approver1 approves, second approve -> 409
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_A1}" \
  -H "Content-Type: application/json" \
  -d '{"remark":"Looks good"}' \
  "${BASE_URL}/api/pos/${PO_ID}/approve")
assert_status "200" "$code" "approver1 approves PO"

code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_A1}" \
  "${BASE_URL}/api/pos/${PO_ID}/approve")
assert_status "409" "$code" "Second approve returns 409"

# 17. History contains SUBMIT, REJECT, RESUBMIT, APPROVE
hist=$(curl -s -f -H "Authorization: Bearer ${TOK_C1}" "${BASE_URL}/api/pos/${PO_ID}/history")
actions=$(echo "$hist" | json_field "[h['action'] for h in d['history']]")
if [[ "$actions" != "['SUBMIT', 'REJECT', 'RESUBMIT', 'APPROVE']" ]]; then
  echo "FAIL [History]: expected ['SUBMIT', 'REJECT', 'RESUBMIT', 'APPROVE'], got $actions"
  exit 1
fi
echo "PASS [History]: $actions"

# 18. lead1 cannot approve their own PO -> 403
resp=$(curl -s -w "\n%{http_code}" -X POST "${BASE_URL}/api/pos" \
  -H "Authorization: Bearer ${TOK_L1}" \
  -H "Content-Type: application/json" \
  -d "{\"po_number\":\"${PO_NUM}-L1\",\"po_date\":\"2026-11-15\",\"vendor_name\":\"XYZ\",\"total_amount\":\"100.00\",\"line_items\":[{\"sku\":\"S1\",\"description\":\"Test\",\"quantity\":1,\"unit_price\":100,\"line_total\":100}]}")
code=$(echo "$resp" | tail -n1)
body=$(echo "$resp" | sed '$d')
assert_status "201" "$code" "lead1 creates own PO"
L1_PO_ID=$(echo "$body" | json_field "d['po']['id']")

code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_L1}" \
  "${BASE_URL}/api/pos/${L1_PO_ID}/submit")
assert_status "200" "$code" "lead1 submits own PO"

code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_L1}" \
  "${BASE_URL}/api/pos/${L1_PO_ID}/approve")
assert_status "403" "$code" "lead1 cannot approve own PO"

# 19. PDF extract validation: reject non-PDF (422) and garbled sample_4 -> readable=false
echo "not a pdf" > /tmp/not_a_pdf.txt
code=$(curl -s -o /tmp/smoke_body.json -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${TOK_C1}" \
  -F "file=@/tmp/not_a_pdf.txt;type=text/plain" \
  "${BASE_URL}/api/pos/extract")
assert_status "422" "$code" "Non-PDF rejected with 422"

if [[ -f "samples/sample_4_garbled.pdf" ]]; then
  resp=$(curl -s -w "\n%{http_code}" -X POST \
    -H "Authorization: Bearer ${TOK_C1}" \
    -F "file=@samples/sample_4_garbled.pdf;type=application/pdf" \
    "${BASE_URL}/api/pos/extract")
  code=$(echo "$resp" | tail -n1)
  body=$(echo "$resp" | sed '$d')
  if [[ "$code" == "409" ]]; then
    echo "PASS [Extract sample_4]: returned 409 (PO-2026-005 already exists in DB)"
  else
    assert_status "200" "$code" "Extract sample_4 returns 200"
    method=$(echo "$body" | json_field "d['extraction_method']")
    readable=$(echo "$body" | json_field "d['readable']")
    if [[ "$method" == "ocr" && "$readable" == "True" ]]; then
      echo "PASS [Extract sample_4]: OCR fallback extracted PO via method=ocr"
    elif [[ "$method" == "manual" && "$readable" == "False" ]]; then
      echo "PASS [Extract sample_4]: garbled text fell back to manual"
    else
      echo "FAIL [Extract sample_4]: unexpected method=$method readable=$readable"
      exit 1
    fi
  fi
fi

echo "ALL SMOKE TESTS PASSED"
