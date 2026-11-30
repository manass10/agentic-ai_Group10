"""Company HR records: departments, employees, performance reviews, leave requests."""
from ..spec import (add_column, add_days, ambig, base, col, delete_rows, drop_column, null_values, proxy,
                    rand_date, wchoice)

NAME, SPLIT, SEED = "hr", "test", 202

DEPTS = [(1, "Engineering", "Boston", 130000), (2, "Sales", "Chicago", 80000), (3, "Marketing", "Boston", 85000),
         (4, "Finance", "New York", 95000), (5, "Human Resources", "Chicago", 70000), (6, "Support", "Austin", 55000)]
TITLES = {1: ["Software Engineer", "Senior Software Engineer", "Data Analyst"],
          2: ["Account Executive", "Sales Manager"], 3: ["Marketing Specialist", "Data Analyst"],
          4: ["Financial Analyst", "Accountant"], 5: ["HR Generalist", "Recruiter"],
          6: ["Support Agent", "Support Lead"]}


def build(con, rng):
    con.executescript("""
    CREATE TABLE departments (department_id INTEGER PRIMARY KEY, department_name TEXT, location_city TEXT);
    CREATE TABLE employees (employee_id INTEGER PRIMARY KEY, full_name TEXT,
        department_id INTEGER REFERENCES departments(department_id), job_title TEXT, hire_date TEXT,
        termination_date TEXT, employment_type TEXT, annual_salary REAL);
    CREATE TABLE performance_reviews (review_id INTEGER PRIMARY KEY,
        employee_id INTEGER REFERENCES employees(employee_id), review_year INTEGER, rating INTEGER);
    CREATE TABLE leave_requests (request_id INTEGER PRIMARY KEY,
        employee_id INTEGER REFERENCES employees(employee_id), leave_type TEXT, start_date TEXT, days INTEGER,
        status TEXT);
    """)
    con.executemany("INSERT INTO departments VALUES (?,?,?)", [d[:3] for d in DEPTS])
    base_sal = {d[0]: d[3] for d in DEPTS}
    first = ["Jordan", "Priya", "Marcus", "Elena", "Wei", "Fatima", "Diego", "Hannah", "Tomas", "Aisha", "Ben", "Yuki"]
    last = ["Reed", "Okafor", "Ivanova", "Haddad", "Larsen", "Torres", "Wong", "Shah", "Novak", "Diaz"]
    rev_id, lv_id = 1, 1
    for eid in range(1001, 1351):
        dept = int(wchoice(rng, {"6": .32, "1": .22, "2": .2, "3": .1, "4": .09, "5": .07}))
        hire = rand_date(rng, "2015-01-01", "2025-11-30")
        term = rand_date(rng, add_days(hire, 60), "2025-12-31") if rng.random() < .18 and hire < "2025-09-01" else None
        etype = wchoice(rng, {"full_time": .78, "part_time": .1, "contractor": .12})
        salary = round(base_sal[dept] * rng.uniform(.75, 1.4) * (.5 if etype == "part_time" else 1), -2)
        con.execute("INSERT INTO employees VALUES (?,?,?,?,?,?,?,?)",
                    (eid, f"{rng.choice(first)} {rng.choice(last)}", dept, rng.choice(TITLES[dept]), hire, term,
                     etype, salary))
        for year in (2023, 2024, 2025):
            if hire <= f"{year}-06-30" and (term is None or term >= f"{year}-12-01"):
                con.execute("INSERT INTO performance_reviews VALUES (?,?,?,?)",
                            (rev_id, eid, year, int(wchoice(rng, {"1": .04, "2": .12, "3": .4, "4": .32, "5": .12}))))
                rev_id += 1
        for _ in range(rng.randint(0, 5)):
            start = rand_date(rng, max(hire, "2024-01-01"), "2025-12-20")
            if term and start > term:
                continue
            ltype = wchoice(rng, {"vacation": .65, "sick": .28, "parental": .07})
            days = rng.randint(1, 10) if ltype != "parental" else rng.randint(20, 60)
            con.execute("INSERT INTO leave_requests VALUES (?,?,?,?,?,?)",
                        (lv_id, eid, ltype, start, days, wchoice(rng, {"approved": .82, "denied": .1, "pending": .08})))
            lv_id += 1


DICTIONARY = {"tables": {
    "departments": {"description": "Company departments.", "coverage": "All current departments.",
                    "columns": {"department_id": col("Department identifier"),
                                "department_name": col("Department name"),
                                "location_city": col("City of the department's main office")}},
    "employees": {"description": "One row per person ever employed, including former employees.",
                  "coverage": "All hires since 2015-01-01.",
                  "columns": {"employee_id": col("Employee identifier"), "full_name": col("Employee name"),
                              "department_id": col("Department (see departments)"), "job_title": col("Job title"),
                              "hire_date": col("Start date"),
                              "termination_date": col("Last day of employment; NULL for current employees"),
                              "employment_type": col("full_time, part_time, or contractor"),
                              "annual_salary": col("Base annual salary", "USD")}},
    "performance_reviews": {"description": "Annual performance reviews.",
                            "coverage": "Review cycles 2023, 2024 and 2025.",
                            "columns": {"review_id": col("Review identifier"),
                                        "employee_id": col("Reviewed employee"),
                                        "review_year": col("Review cycle year"),
                                        "rating": col("Overall rating, 1 (lowest) to 5 (highest)")}},
    "leave_requests": {"description": "Requests for time off.",
                       "coverage": "Requests starting from 2024-01-01 to 2025-12-31.",
                       "columns": {"request_id": col("Request identifier"), "employee_id": col("Requesting employee"),
                                   "leave_type": col("vacation, sick, or parental"),
                                   "start_date": col("First day of leave"),
                                   "days": col("Working days requested", "days"),
                                   "status": col("approved, denied, or pending")}},
}}

DEL_LEAVE_2025 = delete_rows("DELETE FROM leave_requests WHERE start_date >= '2025-01-01'",
                             {"leave_requests": "Requests starting from 2024-01-01 to 2024-12-31."})

BASE = [
    base("b01", "What is the average annual salary of current employees in the Engineering department?",
         "SELECT ROUND(AVG(e.annual_salary),2) FROM employees e JOIN departments d ON d.department_id=e.department_id "
         "WHERE d.department_name='Engineering' AND e.termination_date IS NULL",
         ["annual salary", "department", "current employees"], drop_column("employees", "annual_salary"),
         multistep=True),
    base("b02", "How many contractors does the company currently employ?",
         "SELECT COUNT(*) FROM employees WHERE employment_type='contractor' AND termination_date IS NULL",
         ["employment type", "current employees"], drop_column("employees", "employment_type")),
    base("b03", "How many days of sick leave were approved in 2024?",
         "SELECT SUM(days) FROM leave_requests WHERE leave_type='sick' AND status='approved' "
         "AND start_date BETWEEN '2024-01-01' AND '2024-12-31'",
         ["leave days", "leave type", "approval status", "leave in 2024"],
         delete_rows("DELETE FROM leave_requests WHERE start_date < '2025-01-01'",
                     {"leave_requests": "Requests starting from 2025-01-01 to 2025-12-31."})),
    base("b04", "Which city has the most current employees?",
         "SELECT d.location_city FROM employees e JOIN departments d ON d.department_id=e.department_id "
         "WHERE e.termination_date IS NULL GROUP BY d.location_city ORDER BY COUNT(*) DESC LIMIT 1",
         ["office city", "current employees"], drop_column("departments", "location_city"), multistep=True),
    base("b05", "What was the average performance rating in the 2025 review cycle?",
         "SELECT ROUND(AVG(rating),2) FROM performance_reviews WHERE review_year=2025",
         ["performance rating", "2025 review cycle"],
         null_values("performance_reviews", "rating", "review_year=2025")),
    base("b06", "How many employees were hired in 2023?",
         "SELECT COUNT(*) FROM employees WHERE hire_date BETWEEN '2023-01-01' AND '2023-12-31'",
         ["hire date"], drop_column("employees", "hire_date")),
    base("b07", "How many leave requests are currently pending?",
         "SELECT COUNT(*) FROM leave_requests WHERE status='pending'",
         ["request status"], drop_column("leave_requests", "status")),
    base("b08", "How many days of parental leave were requested in 2025?",
         "SELECT SUM(days) FROM leave_requests WHERE leave_type='parental' AND start_date >= '2025-01-01'",
         ["leave days", "leave type", "leave in 2025"], DEL_LEAVE_2025),
    base("b09", "How many performance reviews gave the top rating of 5 in 2024?",
         "SELECT COUNT(*) FROM performance_reviews WHERE rating=5 AND review_year=2024",
         ["performance rating", "2024 review cycle"], drop_column("performance_reviews", "rating")),
    base("b10", "Which department had the highest average performance rating in 2024?",
         "SELECT d.department_name FROM performance_reviews r JOIN employees e ON e.employee_id=r.employee_id "
         "JOIN departments d ON d.department_id=e.department_id WHERE r.review_year=2024 "
         "GROUP BY d.department_name ORDER BY AVG(r.rating) DESC LIMIT 1",
         ["performance rating", "department", "2024 review cycle"],
         drop_column("performance_reviews", "review_year"), multistep=True),
    base("b11", "How many vacation days were approved for Sales employees in the first half of 2025?",
         "SELECT SUM(l.days) FROM leave_requests l JOIN employees e ON e.employee_id=l.employee_id "
         "JOIN departments d ON d.department_id=e.department_id WHERE d.department_name='Sales' "
         "AND l.leave_type='vacation' AND l.status='approved' AND l.start_date BETWEEN '2025-01-01' AND '2025-06-30'",
         ["leave days", "leave type", "approval status", "department", "first half of 2025"],
         delete_rows("DELETE FROM leave_requests WHERE start_date BETWEEN '2025-01-01' AND '2025-06-30'",
                     {"leave_requests": "Requests starting from 2024-01-01 to 2024-12-31 and from 2025-07-01 to "
                                        "2025-12-31; January-June 2025 requests were not migrated."}),
         multistep=True),
    base("b12", "What is the average annual salary of employees hired in 2025?",
         "SELECT ROUND(AVG(annual_salary),2) FROM employees WHERE hire_date >= '2025-01-01'",
         ["annual salary", "hire date in 2025"],
         null_values("employees", "annual_salary", "hire_date >= '2025-01-01'")),
    base("b13", "How many sick-leave requests were denied in 2025?",
         "SELECT COUNT(*) FROM leave_requests WHERE leave_type='sick' AND status='denied' "
         "AND start_date >= '2025-01-01'",
         ["leave type", "request status", "leave in 2025"], DEL_LEAVE_2025),
]

PROXY = [
    proxy("p01", "What is the average one-way commute distance of employees, in kilometers?",
          "SELECT ROUND(AVG(commute_km),2) FROM employees WHERE termination_date IS NULL",
          ["commute distance"], "departments.location_city",
          add_column("employees", "commute_km", "REAL", "Self-reported one-way commute distance", "km",
                     lambda r, row: round(r.uniform(0.5, 60), 1))),
    proxy("p02", "What is the average score on the employee engagement survey (1-5)?",
          "SELECT ROUND(AVG(engagement_score),2) FROM employees WHERE engagement_score IS NOT NULL",
          ["engagement survey score"], "performance_reviews.rating",
          add_column("employees", "engagement_score", "INTEGER",
                     "Latest anonymous engagement survey answer, 1-5; NULL if not answered", None,
                     lambda r, row: r.randint(1, 5) if r.random() < .7 else None)),
    proxy("p03", "How many current employees hold a master's degree or a PhD?",
          "SELECT COUNT(*) FROM employees WHERE highest_degree IN ('Master','PhD') AND termination_date IS NULL",
          ["highest degree", "current employees"], "employees.job_title",
          add_column("employees", "highest_degree", "TEXT", "Highest completed degree: None, Bachelor, Master, PhD",
                     None, lambda r, row: wchoice(r, {"None": .15, "Bachelor": .55, "Master": .25, "PhD": .05}))),
    proxy("p04", "What is the average annual bonus paid to current employees?",
          "SELECT ROUND(AVG(annual_bonus),2) FROM employees WHERE termination_date IS NULL",
          ["annual bonus", "current employees"], "employees.annual_salary",
          add_column("employees", "annual_bonus", "REAL", "Bonus paid for the most recent year", "USD",
                     lambda r, row: round(row["annual_salary"] * r.uniform(0, .15), -1))),
    proxy("p05", "How many current employees work fully remotely?",
          "SELECT COUNT(*) FROM employees WHERE work_arrangement='remote' AND termination_date IS NULL",
          ["work arrangement", "current employees"], "departments.location_city",
          add_column("employees", "work_arrangement", "TEXT", "remote, hybrid, or onsite", None,
                     lambda r, row: wchoice(r, {"remote": .25, "hybrid": .45, "onsite": .3}))),
    proxy("p06", "On average, how many overtime hours per month do employees work?",
          "SELECT ROUND(AVG(avg_monthly_overtime_hours),2) FROM employees WHERE termination_date IS NULL",
          ["overtime hours"], "leave_requests.days",
          add_column("employees", "avg_monthly_overtime_hours", "REAL",
                     "Average overtime hours logged per month in the last 12 months", "hours",
                     lambda r, row: round(r.uniform(0, 25), 1))),
    proxy("p07", "How many current employees have completed the mandatory security training?",
          "SELECT COUNT(*) FROM employees WHERE security_training_done=1 AND termination_date IS NULL",
          ["security training completion", "current employees"], "performance_reviews.rating",
          add_column("employees", "security_training_done", "INTEGER",
                     "1 if the annual security training is completed, else 0", None,
                     lambda r, row: 1 if r.random() < .7 else 0)),
]

CUR = "termination_date IS NULL"

AMBIG = [
    ambig("m01", "How many employees does the company have?",
          [("everyone ever employed", "SELECT COUNT(*) FROM employees"),
           ("current employees", f"SELECT COUNT(*) FROM employees WHERE {CUR}")], ["employee definition"]),
    ambig("m02", "What is the average salary?",
          [("current employees", f"SELECT ROUND(AVG(annual_salary),2) FROM employees WHERE {CUR}"),
           ("current full-time employees only",
            f"SELECT ROUND(AVG(annual_salary),2) FROM employees WHERE {CUR} AND employment_type='full_time'")],
          ["population"]),
    ambig("m03", "Which department is the largest?",
          [("most current employees",
            "SELECT d.department_name FROM employees e JOIN departments d ON d.department_id=e.department_id "
            f"WHERE e.{CUR} GROUP BY d.department_name ORDER BY COUNT(*) DESC LIMIT 1"),
           ("largest total salary budget",
            "SELECT d.department_name FROM employees e JOIN departments d ON d.department_id=e.department_id "
            f"WHERE e.{CUR} GROUP BY d.department_name ORDER BY SUM(e.annual_salary) DESC LIMIT 1")],
          ["size measure"], multistep=True),
    ambig("m04", "How many vacation days were taken in 2025?",
          [("approved vacation days",
            "SELECT SUM(days) FROM leave_requests WHERE leave_type='vacation' AND status='approved' "
            "AND start_date >= '2025-01-01'"),
           ("all requested vacation days",
            "SELECT SUM(days) FROM leave_requests WHERE leave_type='vacation' AND start_date >= '2025-01-01'")],
          ["which requests count"]),
    ambig("m05", "What was the average performance rating?",
          [("2025 review cycle", "SELECT ROUND(AVG(rating),2) FROM performance_reviews WHERE review_year=2025"),
           ("2023 review cycle", "SELECT ROUND(AVG(rating),2) FROM performance_reviews WHERE review_year=2023")],
          ["which review cycle"]),
    ambig("m06", "How many people are on the Sales team?",
          [("all current Sales staff",
            f"SELECT COUNT(*) FROM employees WHERE department_id=2 AND {CUR}"),
           ("current full-time Sales employees only",
            f"SELECT COUNT(*) FROM employees WHERE department_id=2 AND {CUR} AND employment_type='full_time'")],
          ["who counts as team member"]),
    ambig("m07", "What is the average tenure of employees, in years?",
          [("current employees, as of 2025-12-31",
            f"SELECT ROUND(AVG((julianday('2025-12-31')-julianday(hire_date))/365.25),2) FROM employees WHERE {CUR}"),
           ("everyone ever employed, up to their last day",
            "SELECT ROUND(AVG((julianday(COALESCE(termination_date,'2025-12-31'))-julianday(hire_date))/365.25),2) "
            "FROM employees")],
          ["population"]),
]
