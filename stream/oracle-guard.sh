#!/usr/bin/env bash
# Keep a Pay As You Go Oracle account on Always Free resources only.
# Run in Oracle Cloud Shell:   bash delmarva-ems-map/stream/oracle-guard.sh [alert-email]
#
# 1. Quotas (a policy named free-only) so nothing paid can be created:
#      - Arm (Ampere A1) servers: at most 4 OCPUs and 24 GB memory in total (the Always Free amount)
#      - every other server type: zero
#      - block storage (boot + data disks): at most 200 GB in total (the Always Free amount)
# 2. A $1 monthly budget for the whole account with two email alerts:
#      - as soon as any actual charge appears (1% of $1)
#      - when the month's forecast reaches $1
# Running it again updates what's there instead of making copies.
set -euo pipefail
EMAIL="${1:-ben.brunner86@gmail.com}"
T="${OCI_TENANCY:-$(oci iam compartment list --all --compartment-id-in-subtree true --query 'data[0]."compartment-id"' --raw-output)}"
echo "Tenancy: ${T:0:30}..."

STATEMENTS='["zero compute-core quotas in tenancy",
 "zero compute-memory quotas in tenancy",
 "set compute-core quota standard-a1-core-count to 4 in tenancy",
 "set compute-memory quota standard-a1-memory-count to 24 in tenancy",
 "set compute-core quota standard-a1-core-regional-count to 4 in tenancy",
 "set compute-memory quota standard-a1-memory-regional-count to 24 in tenancy",
 "set block-storage quota total-storage-gb to 200 in tenancy"]'

echo "==> Quotas"
QID=$(oci limits quota list --compartment-id "$T" --all --query "data[?name=='free-only'].id | [0]" --raw-output 2>/dev/null || true)
if [[ -n "$QID" && "$QID" != "null" ]]; then
  oci limits quota update --quota-id "$QID" --statements "$STATEMENTS" --force >/dev/null
  echo "   updated policy free-only"
else
  oci limits quota create --compartment-id "$T" --name free-only \
    --description "Always Free only: A1 up to 4 OCPU / 24 GB, no other servers, 200 GB disks" \
    --statements "$STATEMENTS" >/dev/null
  echo "   created policy free-only"
fi
oci limits quota list --compartment-id "$T" --all --query "data[?name=='free-only'].statements | [0]" --output table 2>/dev/null || true

echo "==> Budget"
BID=$(oci budgets budget budget list --compartment-id "$T" --all --query "data[?\"display-name\"=='free-guard'].id | [0]" --raw-output 2>/dev/null || true)
if [[ "$BID" != ocid1.* ]]; then
  BID=$(oci budgets budget budget create --compartment-id "$T" --amount 1 --reset-period MONTHLY \
          --target-type COMPARTMENT --targets "[\"$T\"]" --display-name free-guard \
          --description "Alert on any charge: this account should stay on Always Free" \
          --query 'data.id' --raw-output)
  echo "   created budget free-guard (\$1 a month)"
else
  echo "   budget free-guard already there"
fi

have=$(oci budgets budget alert-rule list --budget-id "$BID" --all --query 'length(data)' --raw-output 2>/dev/null || echo 0)
[[ "$have" =~ ^[0-9]+$ ]] || have=0
if [[ "$have" == "0" ]]; then
  oci budgets budget alert-rule create --budget-id "$BID" --type ACTUAL --threshold 1 --threshold-type PERCENTAGE \
    --recipients "$EMAIL" --display-name any-charge \
    --message "Oracle Cloud has started charging this account. Delmarva Incidents Now should cost \$0 - check Billing > Cost Analysis." >/dev/null
  oci budgets budget alert-rule create --budget-id "$BID" --type FORECAST --threshold 100 --threshold-type PERCENTAGE \
    --recipients "$EMAIL" --display-name forecast-1-dollar \
    --message "Oracle Cloud forecasts \$1 or more this month. Check Billing > Cost Analysis." >/dev/null
  echo "   alerts to $EMAIL: any actual charge, and a forecast of \$1"
else
  echo "   alerts already set ($have)"
fi
echo "DONE"
