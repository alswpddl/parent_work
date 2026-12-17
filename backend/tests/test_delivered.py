"""주문 단계 '도착': 손님 잘 받았어요 · 관리자 · 출고 며칠 뒤 자동"""
from datetime import timedelta

import pytest

from app.core.errors import ValidationFailed
from app.core.timeutil import now
from app.schemas.settings import SettingsPatch
from app.modules.q2_web_order.extras import CancelIn
from tests.test_web_order import _body, _svc


def test_received_and_auto(full_ctx):
    s = _svc(full_ctx)
    a = s.place(_body(client_token="d1"))
    with pytest.raises(ValidationFailed, match="보낸"):
        s.received_by_customer(CancelIn(order_id=a.order_id, phone4="8888"))
    full_ctx.orders.ship(a.order_id)
    out = s.received_by_customer(CancelIn(order_id=a.order_id, phone4="8888"))
    assert out.delivered and out.status == "출고완료"
    assert full_ctx.orders.get(a.order_id).delivered_at is not None
    # 출고 되돌리면 도착도 지워짐
    full_ctx.orders.unship(a.order_id)
    assert full_ctx.orders.get(a.order_id, fresh=True).delivered_at is None

    # 자동: 출고 4일 지난 주문만
    b = s.place(_body(client_token="d2"))
    c = s.place(_body(client_token="d3"))
    full_ctx.orders.ship(b.order_id)
    full_ctx.orders.ship(c.order_id)
    full_ctx.orders_repo.update_many([((b.order_id, 1), {"shipped_at": now() - timedelta(days=4)})])
    r = full_ctx.jobs.run("auto_delivered", full_ctx)
    assert r["delivered"] == [b.order_id]
    assert full_ctx.orders.get(c.order_id, fresh=True).delivered_at is None
    # 관리자 되돌리기
    assert full_ctx.orders.mark_delivered(b.order_id, False).delivered_at is None


def test_unpaid_auto_cancel(full_ctx):
    s = _svc(full_ctx)
    old = s.place(_body(client_token="u1"))
    fresh = s.place(_body(client_token="u2"))
    paid = s.place(_body(client_token="u3"))
    full_ctx.orders.set_paid(paid.order_id, True)
    for oid in (old.order_id, paid.order_id):
        full_ctx.orders_repo.update_many([((oid, 1), {"created_at": now() - timedelta(days=4)})])
    full_ctx.settings.save(SettingsPatch(unpaid_cancel_days=0))
    assert "skipped" in full_ctx.jobs.run("unpaid_cancel", full_ctx)
    full_ctx.settings.save(SettingsPatch(unpaid_cancel_days=3))
    r = full_ctx.jobs.run("unpaid_cancel", full_ctx)
    assert r["cancelled"] == [old.order_id]
    assert full_ctx.orders.get(old.order_id, fresh=True).status == "취소"
    assert full_ctx.orders.get(fresh.order_id, fresh=True).status == "접수"
    assert full_ctx.orders.get(paid.order_id, fresh=True).status == "접수"
    assert s.info().unpaid_cancel_days == 3


def test_parcel_carrier_first(full_ctx):
    from app.modules.q3_tracking.service import carrier_list

    assert carrier_list(full_ctx.settings.load().parcel_carrier)[0] == "CJ대한통운"
    full_ctx.settings.save(SettingsPatch(parcel_carrier="경동택배"))
    out = carrier_list(full_ctx.settings.load().parcel_carrier)
    assert out[0] == "경동택배" and out.count("경동택배") == 1


def test_web_order_gets_ship_date_automatically(full_ctx):
    s = _svc(full_ctx)
    body = _body(client_token="sd1")
    body.due_date = None
    o = s.place(body)
    got = full_ctx.orders.get(o.order_id, fresh=True).due_date
    assert got == s._min_due(full_ctx.settings.load(), [full_ctx.products.map()[i.sku] for i in body.items])
