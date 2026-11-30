"""Streaming-subscription business: plans, customers, invoices, support tickets."""
from ..spec import (add_column, ambig, base, col, delete_rows, drop_column, month_starts, null_values, proxy,
                    rand_date, wchoice, add_days)

NAME, SPLIT, SEED = "subscriptions", "test", 101

PLANS = [(1, "Basic", 9.99), (2, "Standard", 15.99), (3, "Premium", 24.99), (4, "Family", 27.99)]


def build(con, rng):
    con.executescript("""
    CREATE TABLE plans (plan_id INTEGER PRIMARY KEY, plan_name TEXT, monthly_price REAL);
    CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, full_name TEXT, country TEXT, signup_date TEXT,
        plan_id INTEGER REFERENCES plans(plan_id), is_active INTEGER, referral_code_used INTEGER);
    CREATE TABLE invoices (invoice_id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(customer_id),
        invoice_date TEXT, amount REAL, status TEXT, payment_method TEXT);
    CREATE TABLE support_tickets (ticket_id INTEGER PRIMARY KEY,
        customer_id INTEGER REFERENCES customers(customer_id), opened_date TEXT, category TEXT,
        resolution_hours REAL, csat_score INTEGER);
    """)
    con.executemany("INSERT INTO plans VALUES (?,?,?)", PLANS)
    price = {p[0]: p[2] for p in PLANS}
    first = ["Ava", "Liam", "Noah", "Emma", "Mia", "Ethan", "Zoe", "Arjun", "Lena", "Omar", "Sofia", "Kai"]
    last = ["Smith", "Patel", "Garcia", "Chen", "Muller", "Brown", "Singh", "Lopez", "Kim", "Nguyen"]
    inv_id, tk_id = 1, 1
    for cid in range(1, 401):
        country = wchoice(rng, {"United States": .4, "Canada": .2, "United Kingdom": .2, "Germany": .1, "India": .1})
        signup = rand_date(rng, "2023-06-01", "2025-10-31")
        plan = int(wchoice(rng, {"1": .38, "2": .30, "3": .22, "4": .10}))
        active = 1 if rng.random() < .8 else 0
        con.execute("INSERT INTO customers VALUES (?,?,?,?,?,?,?)",
                    (cid, f"{rng.choice(first)} {rng.choice(last)}", country, signup, plan, active,
                     1 if rng.random() < .15 else 0))
        end = "2025-12-31" if active else rand_date(rng, add_days(signup, 30), "2025-12-31")
        for d in month_starts(max(signup, "2024-01-01"), end, int(signup[8:10])):
            status = wchoice(rng, {"paid": .92, "failed": .05, "refunded": .03})
            method = wchoice(rng, {"card": .6, "paypal": .25, "bank_transfer": .15})
            con.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?)", (inv_id, cid, d, price[plan], status, method))
            inv_id += 1
    for _ in range(650):
        cid = rng.randint(1, 400)
        cat = wchoice(rng, {"technical": .4, "billing": .35, "account": .15, "cancellation": .10})
        con.execute("INSERT INTO support_tickets VALUES (?,?,?,?,?,?)",
                    (tk_id, cid, rand_date(rng, "2024-01-01", "2025-12-31"), cat, round(rng.uniform(0.5, 96), 1),
                     int(wchoice(rng, {"1": .08, "2": .12, "3": .2, "4": .3, "5": .3}))))
        tk_id += 1


DICTIONARY = {"tables": {
    "plans": {"description": "Subscription plans currently offered.", "coverage": "All current plans.",
              "columns": {"plan_id": col("Plan identifier"), "plan_name": col("Plan name"),
                          "monthly_price": col("List price charged per month", "USD")}},
    "customers": {"description": "One row per customer account.", "coverage": "All accounts created to date.",
                  "columns": {"customer_id": col("Customer identifier"), "full_name": col("Account holder name"),
                              "country": col("Billing country"), "signup_date": col("Date the account was created"),
                              "plan_id": col("Current plan (see plans)"),
                              "is_active": col("1 if the subscription is currently active, 0 if cancelled"),
                              "referral_code_used": col("1 if a referral code was entered at signup, else 0")}},
    "invoices": {"description": "Monthly invoices issued to customers.",
                 "coverage": "Invoices issued from 2024-01-01 to 2025-12-31.",
                 "columns": {"invoice_id": col("Invoice identifier"), "customer_id": col("Billed customer"),
                             "invoice_date": col("Date the invoice was issued"),
                             "amount": col("Amount billed on the invoice", "USD"),
                             "status": col("Payment outcome: paid, failed, or refunded"),
                             "payment_method": col("card, paypal, or bank_transfer")}},
    "support_tickets": {"description": "Customer support tickets.",
                        "coverage": "Tickets opened from 2024-01-01 to 2025-12-31.",
                        "columns": {"ticket_id": col("Ticket identifier"), "customer_id": col("Customer who opened it"),
                                    "opened_date": col("Date the ticket was opened"),
                                    "category": col("technical, billing, account, or cancellation"),
                                    "resolution_hours": col("Hours from opening to resolution", "hours"),
                                    "csat_score": col("Post-ticket satisfaction rating, 1 (worst) to 5 (best)")}},
}}

Y25 = "invoice_date BETWEEN '2025-01-01' AND '2025-12-31'"

BASE = [
    base("b01", "What was the total amount of paid invoices in 2025?",
         f"SELECT ROUND(SUM(amount),2) FROM invoices WHERE status='paid' AND {Y25}",
         ["invoice amount", "payment status", "invoices in 2025"],
         delete_rows("DELETE FROM invoices WHERE invoice_date >= '2025-01-01'",
                     {"invoices": "Invoices issued from 2024-01-01 to 2024-12-31."})),
    base("b02", "How many invoice payments failed in 2024?",
         "SELECT COUNT(*) FROM invoices WHERE status='failed' AND invoice_date BETWEEN '2024-01-01' AND '2024-12-31'",
         ["payment status", "invoices in 2024"], drop_column("invoices", "status")),
    base("b03", "What is the average resolution time, in hours, of billing support tickets?",
         "SELECT ROUND(AVG(resolution_hours),2) FROM support_tickets WHERE category='billing'",
         ["ticket resolution time", "ticket category"], drop_column("support_tickets", "resolution_hours")),
    base("b04", "Which country has the most active customers?",
         "SELECT country FROM customers WHERE is_active=1 GROUP BY country ORDER BY COUNT(*) DESC LIMIT 1",
         ["customer country", "active status"], drop_column("customers", "country"), multistep=True),
    base("b05", "What was the average CSAT score of support tickets opened in 2025?",
         "SELECT ROUND(AVG(csat_score),2) FROM support_tickets WHERE opened_date >= '2025-01-01'",
         ["satisfaction score", "tickets opened in 2025"],
         null_values("support_tickets", "csat_score", "opened_date >= '2025-01-01'")),
    base("b06", "How many invoices in 2025 were paid by PayPal?",
         f"SELECT COUNT(*) FROM invoices WHERE payment_method='paypal' AND status='paid' AND {Y25}",
         ["payment method", "payment status", "invoices in 2025"], drop_column("invoices", "payment_method")),
    base("b07", "What percentage of support tickets opened in 2024 were resolved within 24 hours?",
         "SELECT ROUND(100.0*SUM(resolution_hours<=24)/COUNT(*),2) FROM support_tickets "
         "WHERE opened_date BETWEEN '2024-01-01' AND '2024-12-31'",
         ["ticket resolution time", "tickets opened in 2024"],
         delete_rows("DELETE FROM support_tickets WHERE opened_date < '2025-01-01'",
                     {"support_tickets": "Tickets opened from 2025-01-01 to 2025-12-31."}), multistep=True),
    base("b08", "What was the total amount refunded to customers in 2025?",
         f"SELECT ROUND(SUM(amount),2) FROM invoices WHERE status='refunded' AND {Y25}",
         ["refunded amount", "invoices in 2025"], null_values("invoices", "amount", "status='refunded'")),
    base("b09", "How many customers used a referral code when they signed up?",
         "SELECT COUNT(*) FROM customers WHERE referral_code_used=1",
         ["referral code use"], drop_column("customers", "referral_code_used")),
    base("b10", "Which support ticket category had the most tickets in 2025?",
         "SELECT category FROM support_tickets WHERE opened_date >= '2025-01-01' GROUP BY category "
         "ORDER BY COUNT(*) DESC LIMIT 1",
         ["ticket category", "tickets opened in 2025"], drop_column("support_tickets", "category"), multistep=True),
    base("b11", "What was the total amount of paid invoices from customers in Canada in the first quarter of 2024?",
         "SELECT ROUND(SUM(i.amount),2) FROM invoices i JOIN customers c ON c.customer_id=i.customer_id "
         "WHERE c.country='Canada' AND i.status='paid' AND i.invoice_date BETWEEN '2024-01-01' AND '2024-03-31'",
         ["invoice amount", "payment status", "customer country", "invoices in Q1 2024"],
         delete_rows("DELETE FROM invoices WHERE invoice_date < '2024-04-01'",
                     {"invoices": "Invoices issued from 2024-04-01 to 2025-12-31."}), multistep=True),
    base("b12", "How many support tickets received the lowest possible CSAT score of 1?",
         "SELECT COUNT(*) FROM support_tickets WHERE csat_score=1",
         ["satisfaction score"], drop_column("support_tickets", "csat_score")),
    base("b13", "How many distinct customers had at least one failed payment in 2025?",
         f"SELECT COUNT(DISTINCT customer_id) FROM invoices WHERE status='failed' AND {Y25}",
         ["payment status", "customers", "invoices in 2025"],
         delete_rows("DELETE FROM invoices WHERE invoice_date BETWEEN '2025-01-01' AND '2025-06-30'",
                     {"invoices": "Invoices issued from 2024-01-01 to 2024-12-31 and from 2025-07-01 to 2025-12-31; "
                                  "January-June 2025 records were lost in a billing-system migration."}),
         multistep=True),
]

PROXY = [
    proxy("p01", "What is the average annual household income of our customers, in US dollars?",
          "SELECT ROUND(AVG(annual_household_income),2) FROM customers",
          ["annual household income", "customers"], "invoices.amount",
          add_column("customers", "annual_household_income", "INTEGER",
                     "Self-reported annual household income at signup", "USD",
                     lambda r, row: r.randint(25, 180) * 1000)),
    proxy("p02", "What is the average age of our customers, in years, as of 2025?",
          "SELECT ROUND(AVG(2025 - birth_year),2) FROM customers",
          ["customer age"], "customers.signup_date",
          add_column("customers", "birth_year", "INTEGER", "Account holder's year of birth", None,
                     lambda r, row: r.randint(1950, 2005))),
    proxy("p03", "What is the most common reason customers give for cancelling their subscription?",
          "SELECT cancellation_reason FROM customers WHERE cancellation_reason IS NOT NULL "
          "GROUP BY cancellation_reason ORDER BY COUNT(*) DESC LIMIT 1",
          ["cancellation reason"], "support_tickets.category",
          add_column("customers", "cancellation_reason", "TEXT",
                     "Reason selected by the customer when cancelling; NULL for active accounts", None,
                     lambda r, row: None if row["is_active"] else
                     wchoice(r, {"price": .5, "content": .2, "technical issues": .15, "switched service": .15}))),
    proxy("p04", "On average, how many hours per month do active customers spend streaming?",
          "SELECT ROUND(AVG(avg_monthly_streaming_hours),2) FROM customers WHERE is_active=1",
          ["monthly streaming hours", "active customers"], "plans.monthly_price",
          add_column("customers", "avg_monthly_streaming_hours", "REAL",
                     "Average hours streamed per month over the last 6 months", "hours",
                     lambda r, row: round(r.uniform(2, 80), 1))),
    proxy("p05", "What is our customers' average Net Promoter Score survey rating on the 0-10 scale?",
          "SELECT ROUND(AVG(nps_rating),2) FROM customers WHERE nps_rating IS NOT NULL",
          ["NPS survey rating"], "support_tickets.csat_score",
          add_column("customers", "nps_rating", "INTEGER",
                     "Answer to the annual NPS survey (0-10); NULL if the customer did not respond", None,
                     lambda r, row: r.randint(0, 10) if r.random() < .6 else None)),
    proxy("p06", "Which marketing acquisition channel brought in the most customers?",
          "SELECT acquisition_channel FROM customers GROUP BY acquisition_channel ORDER BY COUNT(*) DESC LIMIT 1",
          ["acquisition channel", "customers"], "customers.referral_code_used",
          add_column("customers", "acquisition_channel", "TEXT",
                     "Marketing channel credited with the signup: search, social, referral, or tv", None,
                     lambda r, row: wchoice(r, {"search": .4, "social": .25, "referral": .15, "tv": .2}))),
    proxy("p07", "How many customers have more than two devices registered to their account?",
          "SELECT COUNT(*) FROM customers WHERE registered_devices > 2",
          ["registered devices"], "plans.plan_name",
          add_column("customers", "registered_devices", "INTEGER", "Number of devices registered to the account",
                     None, lambda r, row: r.randint(1, 6))),
]

AMBIG = [
    ambig("m01", "What was our revenue in 2025?",
          [("total billed on all 2025 invoices", f"SELECT ROUND(SUM(amount),2) FROM invoices WHERE {Y25}"),
           ("total of paid 2025 invoices only",
            f"SELECT ROUND(SUM(amount),2) FROM invoices WHERE status='paid' AND {Y25}")],
          ["revenue definition", "2025"]),
    ambig("m02", "How many customers do we have?",
          [("all customer accounts", "SELECT COUNT(*) FROM customers"),
           ("currently active customers", "SELECT COUNT(*) FROM customers WHERE is_active=1")],
          ["customer definition"]),
    ambig("m03", "Which plan is the most popular?",
          [("plan with the most customers",
            "SELECT p.plan_name FROM customers c JOIN plans p ON p.plan_id=c.plan_id GROUP BY p.plan_name "
            "ORDER BY COUNT(*) DESC LIMIT 1"),
           ("plan with the most paid revenue",
            "SELECT p.plan_name FROM invoices i JOIN customers c ON c.customer_id=i.customer_id "
            "JOIN plans p ON p.plan_id=c.plan_id WHERE i.status='paid' GROUP BY p.plan_name "
            "ORDER BY SUM(i.amount) DESC LIMIT 1")],
          ["popularity measure", "plan"], multistep=True),
    ambig("m04", "What is the average payment amount?",
          [("average amount of a paid invoice", "SELECT ROUND(AVG(amount),2) FROM invoices WHERE status='paid'"),
           ("average total paid per customer",
            "SELECT ROUND(AVG(t),2) FROM (SELECT SUM(amount) t FROM invoices WHERE status='paid' GROUP BY customer_id)")],
          ["payment unit of analysis"], multistep=True),
    ambig("m05", "How many support tickets did we receive during the summer?",
          [("June-August 2024",
            "SELECT COUNT(*) FROM support_tickets WHERE opened_date BETWEEN '2024-06-01' AND '2024-08-31'"),
           ("June-August 2025",
            "SELECT COUNT(*) FROM support_tickets WHERE opened_date BETWEEN '2025-06-01' AND '2025-08-31'")],
          ["which summer"]),
    ambig("m06", "How satisfied are customers with our support?",
          [("average CSAT score (1-5)", "SELECT ROUND(AVG(csat_score),2) FROM support_tickets"),
           ("percentage of tickets rated 4 or 5",
            "SELECT ROUND(100.0*SUM(csat_score>=4)/COUNT(*),2) FROM support_tickets")],
          ["satisfaction measure"]),
    ambig("m07", "What was the payment failure rate in 2024?",
          [("share of 2024 invoices (by count) that failed",
            "SELECT ROUND(100.0*SUM(status='failed')/COUNT(*),2) FROM invoices "
            "WHERE invoice_date BETWEEN '2024-01-01' AND '2024-12-31'"),
           ("share of 2024 billed amount that failed",
            "SELECT ROUND(100.0*SUM(CASE WHEN status='failed' THEN amount ELSE 0 END)/SUM(amount),2) FROM invoices "
            "WHERE invoice_date BETWEEN '2024-01-01' AND '2024-12-31'")],
          ["rate definition", "2024"]),
]
