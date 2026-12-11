"""ADR-062: the console's buyer-price calculator (``buyerPriceFit`` in ``packages/shared``) proposes
a list price from the same vectors this test checks against the server's own fee maths, so the
total the console promises is the total ``split_amount`` charges."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.modules.payments.channels import split_amount

VECTORS = (
    Path(__file__).resolve().parents[2] / "frontend/packages/shared/test/fixtures/buyer-price.json"
)
CASES = json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("c", CASES, ids=lambda c: f"{c['target']}-{c['permille']}-{c['whole']}")
def test_the_proposed_list_price_costs_the_buyer_what_the_console_says(c):
    pm, whole, target = c["permille"], c["whole"], c["target"]
    if c["subtotal"] is None:
        # even the smallest list price costs more than the target
        assert split_amount(1, pm, 0, whole)[1] > target
        return
    fee, total = split_amount(c["subtotal"], pm, 0, whole)
    assert (fee, total) == (c["fee"], c["total"])
    assert total <= target and c["exact"] == (total == target)
    # the largest such price: one fen more already costs more than the target
    assert split_amount(c["above_subtotal"], pm, 0, whole)[1] == c["above_total"] > target
