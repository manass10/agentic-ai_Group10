"""Online store: products, customers, orders, order items."""
from ..spec import (add_column, ambig, base, col, delete_rows, drop_column, null_values, proxy, rand_date,
                    wchoice)

NAME, SPLIT, SEED = "retail", "test", 303

# (name, category, price, supplier, popularity weight) - cheaper items sell more units
PRODUCTS = [
    ("Steel Water Bottle", "Kitchen", 18.0, "Northwind", 9), ("Chef Knife", "Kitchen", 64.0, "Northwind", 3),
    ("Cast Iron Pan", "Kitchen", 45.0, "Acme Goods", 4), ("Coffee Grinder", "Kitchen", 89.0, "Acme Goods", 2),
    ("Yoga Mat", "Fitness", 29.0, "FitCo", 6), ("Dumbbell Set", "Fitness", 120.0, "FitCo", 2),
    ("Resistance Bands", "Fitness", 15.0, "FitCo", 8), ("Running Belt", "Fitness", 22.0, "Northwind", 4),
    ("Desk Lamp", "Home Office", 39.0, "BrightHome", 5), ("Ergonomic Chair", "Home Office", 349.0, "BrightHome", 2),
    ("Notebook Pack", "Home Office", 12.0, "PaperWorks", 10), ("Monitor Stand", "Home Office", 55.0, "PaperWorks", 3),
    ("Wool Throw", "Home Decor", 75.0, "Acme Goods", 3), ("Scented Candle", "Home Decor", 16.0, "BrightHome", 7),
    ("Wall Clock", "Home Decor", 42.0, "PaperWorks", 3), ("Plant Pot", "Home Decor", 19.0, "Northwind", 6),
]
CITIES = [("Boston", "MA"), ("Cambridge", "MA"), ("Worcester", "MA"), ("Austin", "TX"), ("Houston", "TX"),
          ("Seattle", "WA"), ("Denver", "CO"), ("Portland", "OR")]


def build(con, rng):
    con.executescript("""
    CREATE TABLE products (product_id INTEGER PRIMARY KEY, product_name TEXT, category TEXT, unit_price REAL,
        supplier TEXT);
    CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, city TEXT, state TEXT, joined_date TEXT,
        loyalty_member INTEGER);
    CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(customer_id),
        order_date TEXT, channel TEXT, shipping_cost REAL, status TEXT);
    CREATE TABLE order_items (order_item_id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(order_id),
        product_id INTEGER REFERENCES products(product_id), quantity INTEGER, unit_price_paid REAL);
    """)
    con.executemany("INSERT INTO products VALUES (?,?,?,?,?)", [(i + 1, *p[:4]) for i, p in enumerate(PRODUCTS)])
    city_w = [5, 2, 1, 3, 2, 3, 2, 2]
    for cid in range(1, 501):
        city, state = rng.choices(CITIES, weights=city_w)[0]
        con.execute("INSERT INTO customers VALUES (?,?,?,?,?)",
                    (cid, city, state, rand_date(rng, "2022-01-01", "2025-10-31"), 1 if rng.random() < .35 else 0))
    weights = [p[4] for p in PRODUCTS]
    item_id = 1
    for oid in range(1, 2201):
        cid = rng.randint(1, 430)  # customers 431-500 never ordered
        date = rand_date(rng, "2024-01-01", "2025-12-31")
        con.execute("INSERT INTO orders VALUES (?,?,?,?,?,?)",
                    (oid, cid, date, wchoice(rng, {"web": .6, "app": .4}), rng.choice([0.0, 4.99, 7.99, 12.5]),
                     wchoice(rng, {"delivered": .86, "returned": .08, "cancelled": .06})))
        for pid in set(rng.choices(range(1, len(PRODUCTS) + 1), weights=weights, k=rng.randint(1, 4))):
            con.execute("INSERT INTO order_items VALUES (?,?,?,?,?)",
                        (item_id, oid, pid, rng.randint(1, 3), PRODUCTS[pid - 1][2]))
            item_id += 1


DICTIONARY = {"tables": {
    "products": {"description": "Product catalog.", "coverage": "All products currently listed.",
                 "columns": {"product_id": col("Product identifier"), "product_name": col("Product name"),
                             "category": col("Catalog category"), "unit_price": col("Current list price", "USD"),
                             "supplier": col("Supplier the product is sourced from")}},
    "customers": {"description": "Registered customer accounts.", "coverage": "All accounts registered to date.",
                  "columns": {"customer_id": col("Customer identifier"), "city": col("Shipping city"),
                              "state": col("Shipping state (US postal code)"),
                              "joined_date": col("Date the account was registered"),
                              "loyalty_member": col("1 if enrolled in the loyalty program, else 0")}},
    "orders": {"description": "Customer orders.", "coverage": "Orders placed from 2024-01-01 to 2025-12-31.",
               "columns": {"order_id": col("Order identifier"), "customer_id": col("Ordering customer"),
                           "order_date": col("Date the order was placed"), "channel": col("web or app"),
                           "shipping_cost": col("Shipping fee charged to the customer", "USD"),
                           "status": col("delivered, returned, or cancelled")}},
    "order_items": {"description": "Line items of each order.", "coverage": "Line items of all orders in orders.",
                    "columns": {"order_item_id": col("Line identifier"), "order_id": col("Order (see orders)"),
                                "product_id": col("Product (see products)"), "quantity": col("Units ordered"),
                                "unit_price_paid": col("Price per unit paid on this order", "USD")}},
}}


def _campaign(r):
    v = wchoice(r, {"email_spring": .3, "social_summer": .2, "holiday_ads": .15, "none": .35})
    return None if v == "none" else v


def _del_orders(where: str, coverage: str) -> dict:
    return delete_rows([f"DELETE FROM order_items WHERE order_id IN (SELECT order_id FROM orders WHERE {where})",
                        f"DELETE FROM orders WHERE {where}"],
                       {"orders": coverage, "order_items": "Line items of all orders in orders."})


REV = "SUM(oi.quantity*oi.unit_price_paid)"
J = "FROM orders o JOIN order_items oi ON oi.order_id=o.order_id"

BASE = [
    base("b01", "How many orders were placed through the mobile app in 2025?",
         "SELECT COUNT(*) FROM orders WHERE channel='app' AND order_date >= '2025-01-01'",
         ["order channel", "orders in 2025"], drop_column("orders", "channel")),
    base("b02", "What was the total revenue from delivered orders in December 2024?",
         f"SELECT ROUND({REV},2) {J} WHERE o.status='delivered' AND o.order_date BETWEEN '2024-12-01' AND '2024-12-31'",
         ["item revenue", "order status", "orders in December 2024"],
         _del_orders("order_date BETWEEN '2024-12-01' AND '2024-12-31'",
                     "Orders placed from 2024-01-01 to 2024-11-30 and from 2025-01-01 to 2025-12-31; "
                     "December 2024 orders are in an archive not loaded here."), multistep=True),
    base("b03", "Which product category has sold the most units?",
         "SELECT p.category FROM order_items oi JOIN products p ON p.product_id=oi.product_id "
         "GROUP BY p.category ORDER BY SUM(oi.quantity) DESC LIMIT 1",
         ["units sold", "product category"], drop_column("products", "category"), multistep=True),
    base("b04", "What is the average shipping cost of delivered orders?",
         "SELECT ROUND(AVG(shipping_cost),2) FROM orders WHERE status='delivered'",
         ["shipping cost", "order status"], drop_column("orders", "shipping_cost")),
    base("b05", "How many customers are loyalty program members?",
         "SELECT COUNT(*) FROM customers WHERE loyalty_member=1",
         ["loyalty membership"], drop_column("customers", "loyalty_member")),
    base("b06", "What was the total shipping cost charged to customers in 2025?",
         "SELECT ROUND(SUM(shipping_cost),2) FROM orders WHERE order_date >= '2025-01-01'",
         ["shipping cost", "orders in 2025"], null_values("orders", "shipping_cost", "order_date >= '2025-01-01'")),
    base("b07", "How many orders were returned in 2024?",
         "SELECT COUNT(*) FROM orders WHERE status='returned' AND order_date BETWEEN '2024-01-01' AND '2024-12-31'",
         ["order status", "orders in 2024"], drop_column("orders", "status")),
    base("b08", "How many orders were placed in the first quarter of 2024?",
         "SELECT COUNT(*) FROM orders WHERE order_date BETWEEN '2024-01-01' AND '2024-03-31'",
         ["orders", "Q1 2024"], _del_orders("order_date < '2024-04-01'", "Orders placed from 2024-04-01 to 2025-12-31.")),
    base("b09", "Which state has the most registered customers?",
         "SELECT state FROM customers GROUP BY state ORDER BY COUNT(*) DESC LIMIT 1",
         ["customer state"], drop_column("customers", "state"), multistep=True),
    base("b10", "What was the average order value, based on item prices, for orders placed in 2025?",
         f"SELECT ROUND(AVG(v),2) FROM (SELECT {REV} v {J} WHERE o.order_date >= '2025-01-01' GROUP BY o.order_id)",
         ["order value", "orders in 2025"],
         _del_orders("order_date >= '2025-01-01'", "Orders placed from 2024-01-01 to 2024-12-31."), multistep=True),
    base("b11", "Which supplier provides the most products in our catalog?",
         "SELECT supplier FROM products GROUP BY supplier ORDER BY COUNT(*) DESC LIMIT 1",
         ["supplier"], drop_column("products", "supplier")),
    base("b12", "How many units were sold in November 2025?",
         f"SELECT SUM(oi.quantity) {J} WHERE o.order_date BETWEEN '2025-11-01' AND '2025-11-30'",
         ["units sold", "orders in November 2025"],
         null_values("order_items", "quantity",
                     "order_id IN (SELECT order_id FROM orders WHERE order_date BETWEEN '2025-11-01' AND '2025-11-30')"),
         multistep=True),
    base("b13", "How many distinct customers placed an order in 2024?",
         "SELECT COUNT(DISTINCT customer_id) FROM orders WHERE order_date BETWEEN '2024-01-01' AND '2024-12-31'",
         ["customers", "orders in 2024"],
         _del_orders("order_date < '2025-01-01'", "Orders placed from 2025-01-01 to 2025-12-31.")),
]

PROXY = [
    proxy("p01", "What is the average profit margin, as a percentage of list price, across our products?",
          "SELECT ROUND(AVG(100.0*(unit_price-unit_cost)/unit_price),2) FROM products",
          ["unit cost", "list price"], "products.unit_price",
          add_column("products", "unit_cost", "REAL", "Cost paid to the supplier per unit", "USD",
                     lambda r, row: round(row["unit_price"] * r.uniform(.35, .7), 2))),
    proxy("p02", "What is the average customer review rating of our products, on a 1-5 star scale?",
          "SELECT ROUND(AVG(avg_star_rating),2) FROM products",
          ["product review rating"], "order_items.quantity",
          add_column("products", "avg_star_rating", "REAL", "Mean star rating from customer reviews (1-5)", None,
                     lambda r, row: round(r.uniform(3.0, 4.9), 2))),
    proxy("p03", "What is the average delivery time, in days, for delivered orders?",
          "SELECT ROUND(AVG(delivery_days),2) FROM orders WHERE status='delivered'",
          ["delivery time", "delivered orders"], "orders.shipping_cost",
          add_column("orders", "delivery_days", "INTEGER", "Days from order to delivery; NULL if not delivered",
                     "days", lambda r, row: r.randint(1, 9) if row["status"] == "delivered" else None)),
    proxy("p04", "How many units do we currently have in stock across all products?",
          "SELECT SUM(units_in_stock) FROM products",
          ["inventory on hand"], "order_items.quantity",
          add_column("products", "units_in_stock", "INTEGER", "Units currently in the warehouse", None,
                     lambda r, row: r.randint(0, 400))),
    proxy("p05", "What is the average age of our customers, in years, as of 2025?",
          "SELECT ROUND(AVG(2025 - birth_year),2) FROM customers",
          ["customer age"], "customers.joined_date",
          add_column("customers", "birth_year", "INTEGER", "Customer's year of birth", None,
                     lambda r, row: r.randint(1950, 2006))),
    proxy("p06", "How many orders used a discount coupon?",
          "SELECT COUNT(*) FROM orders WHERE coupon_code IS NOT NULL",
          ["coupon use"], "order_items.unit_price_paid",
          add_column("orders", "coupon_code", "TEXT", "Coupon code applied at checkout; NULL if none", None,
                     lambda r, row: r.choice(["WELCOME10", "SPRING15", "VIP20"]) if r.random() < .2 else None)),
    proxy("p07", "Which marketing campaign generated the most orders?",
          "SELECT campaign FROM orders WHERE campaign IS NOT NULL GROUP BY campaign ORDER BY COUNT(*) DESC LIMIT 1",
          ["marketing campaign"], "orders.channel",
          add_column("orders", "campaign", "TEXT", "Marketing campaign attributed to the order; NULL if none", None,
                     lambda r, row: _campaign(r))),
]

AMBIG = [
    ambig("m01", "What were our total sales in 2025?",
          [("revenue from delivered orders", f"SELECT ROUND({REV},2) {J} WHERE o.status='delivered' "
                                             "AND o.order_date >= '2025-01-01'"),
           ("revenue from all orders, including returned and cancelled",
            f"SELECT ROUND({REV},2) {J} WHERE o.order_date >= '2025-01-01'")],
          ["sales definition", "2025"], multistep=True),
    ambig("m02", "What is our best-selling product?",
          [("most units sold", "SELECT p.product_name FROM order_items oi JOIN products p ON p.product_id=oi.product_id "
                               "GROUP BY p.product_name ORDER BY SUM(oi.quantity) DESC LIMIT 1"),
           ("most revenue", "SELECT p.product_name FROM order_items oi JOIN products p ON p.product_id=oi.product_id "
                            "GROUP BY p.product_name ORDER BY SUM(oi.quantity*oi.unit_price_paid) DESC LIMIT 1")],
          ["best-selling measure"], multistep=True),
    ambig("m03", "How many customers do we have?",
          [("all registered accounts", "SELECT COUNT(*) FROM customers"),
           ("customers who have placed at least one order", "SELECT COUNT(DISTINCT customer_id) FROM orders")],
          ["customer definition"]),
    ambig("m04", "What is the average order size?",
          [("average units per order",
            "SELECT ROUND(AVG(u),2) FROM (SELECT SUM(quantity) u FROM order_items GROUP BY order_id)"),
           ("average order value in dollars",
            "SELECT ROUND(AVG(v),2) FROM (SELECT SUM(quantity*unit_price_paid) v FROM order_items GROUP BY order_id)")],
          ["size measure"], multistep=True),
    ambig("m05", "What was our return rate in 2024?",
          [("share of 2024 orders that were returned",
            "SELECT ROUND(100.0*SUM(status='returned')/COUNT(*),2) FROM orders "
            "WHERE order_date BETWEEN '2024-01-01' AND '2024-12-31'"),
           ("share of 2024 units sold that were returned",
            f"SELECT ROUND(100.0*SUM(CASE WHEN o.status='returned' THEN oi.quantity ELSE 0 END)/SUM(oi.quantity),2) "
            f"{J} WHERE o.order_date BETWEEN '2024-01-01' AND '2024-12-31'")],
          ["rate definition", "2024"], multistep=True),
    ambig("m06", "How many orders did we get during the holiday season?",
          [("November-December 2024",
            "SELECT COUNT(*) FROM orders WHERE order_date BETWEEN '2024-11-01' AND '2024-12-31'"),
           ("November-December 2025",
            "SELECT COUNT(*) FROM orders WHERE order_date BETWEEN '2025-11-01' AND '2025-12-31'")],
          ["which holiday season"]),
    ambig("m07", "What is the average price of our products?",
          [("average list price across the catalog", "SELECT ROUND(AVG(unit_price),2) FROM products"),
           ("average price paid per unit sold",
            "SELECT ROUND(SUM(quantity*unit_price_paid)*1.0/SUM(quantity),2) FROM order_items")],
          ["averaging basis"]),
]
