CREATE TABLE reporting_cutoff (as_of TEXT NOT NULL);

CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    ordered_on TEXT NOT NULL,
    channel TEXT NOT NULL,
    route TEXT NOT NULL,
    status TEXT NOT NULL,
    amount_idr INTEGER NOT NULL,
    approved_refund_idr INTEGER NOT NULL
);

CREATE TABLE payments (
    event_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    event_on TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount_idr INTEGER NOT NULL
);

CREATE TABLE shipments (
    shipment_id TEXT PRIMARY KEY,
    order_id TEXT UNIQUE NOT NULL,
    shipped_on TEXT NOT NULL,
    promised_on TEXT NOT NULL
);

CREATE VIEW order_reconciliation AS
WITH payment_totals AS (
    SELECT order_id,
           SUM(CASE WHEN kind = 'settlement' THEN amount_idr ELSE 0 END) AS settled_idr,
           SUM(CASE WHEN kind = 'refund' THEN amount_idr ELSE 0 END) AS refunded_idr,
           MAX(CASE WHEN kind = 'settlement' THEN event_on END) AS settled_on
    FROM payments
    GROUP BY order_id
),
aligned AS (
    SELECT o.*, c.as_of,
           DATE(o.ordered_on, 'weekday 0', '-6 days') AS week_start,
           CASE WHEN o.status = 'paid' THEN o.amount_idr ELSE 0 END AS expected_settlement_idr,
           COALESCE(p.settled_idr, 0) AS settled_idr,
           COALESCE(p.refunded_idr, 0) AS refunded_idr,
           p.settled_on,
           s.shipped_on,
           COALESCE(s.promised_on, DATE(o.ordered_on, '+3 days')) AS promised_on
    FROM orders AS o
    CROSS JOIN reporting_cutoff AS c
    LEFT JOIN payment_totals AS p ON p.order_id = o.order_id
    LEFT JOIN shipments AS s ON s.order_id = o.order_id
),
classified AS (
    SELECT *,
           expected_settlement_idr - approved_refund_idr AS expected_net_idr,
           settled_idr - refunded_idr AS observed_net_idr,
           CASE
               WHEN expected_settlement_idr = settled_idr AND approved_refund_idr = refunded_idr THEN 'Balanced'
               WHEN status = 'paid' AND settled_idr <= expected_settlement_idr
                    AND refunded_idr <= approved_refund_idr AND DATE(ordered_on, '+3 days') >= as_of THEN 'Pending cutoff'
               ELSE 'Unresolved'
           END AS settlement_state,
           CASE
               WHEN status = 'cancelled' AND shipped_on IS NOT NULL THEN 'Cancelled but shipped'
               WHEN status = 'cancelled' THEN 'Cancelled'
               WHEN shipped_on <= promised_on THEN 'On time'
               WHEN shipped_on > promised_on THEN 'Late'
               WHEN promised_on < as_of THEN 'Overdue'
               ELSE 'Awaiting shipment'
           END AS shipment_state,
           CASE WHEN settled_on > DATE(ordered_on, '+2 days') THEN 1 ELSE 0 END AS late_settlement
    FROM aligned
)
SELECT *, observed_net_idr - expected_net_idr AS net_variance_idr,
       ABS(settled_idr - expected_settlement_idr) + ABS(refunded_idr - approved_refund_idr) AS gross_gap_idr
FROM classified;

CREATE VIEW weekly_metrics AS
SELECT week_start, channel, route,
       COUNT(*) AS order_count,
       SUM(status = 'cancelled') AS cancellation_count,
       SUM(expected_settlement_idr) AS paid_order_idr,
       SUM(expected_net_idr) AS expected_net_idr,
       SUM(observed_net_idr) AS observed_net_idr,
       SUM(net_variance_idr) AS net_variance_idr,
       SUM(CASE WHEN settlement_state = 'Pending cutoff' THEN net_variance_idr ELSE 0 END) AS pending_variance_idr,
       SUM(CASE WHEN settlement_state = 'Unresolved' THEN net_variance_idr ELSE 0 END) AS unresolved_variance_idr,
       SUM(CASE WHEN settlement_state = 'Unresolved' THEN gross_gap_idr ELSE 0 END) AS unresolved_gross_idr,
       SUM(shipment_state IN ('On time', 'Late')) AS shipped_count,
       SUM(shipment_state = 'On time') AS on_time_count,
       SUM(shipment_state = 'Overdue') AS overdue_count,
       SUM(settlement_state = 'Unresolved') AS unresolved_count
FROM order_reconciliation
GROUP BY week_start, channel, route;
