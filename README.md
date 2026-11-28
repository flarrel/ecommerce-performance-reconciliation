# E-commerce Performance Reconciliation

Reconcile weekly order value, cash settlement, and fulfillment for an online retailer. The sample feeds are generated locally and represent fictional transactions.

## Generate the source feeds

From the repository root, run this with Python 3.10 or later:

```sh
python3 feeds.py work/initial
python3 feeds.py work/next --scenario next
```

Each snapshot contains separate order, payment event, and shipment CSV files, plus a file declaring their snapshot dates. The second snapshot extends the first by one week.
