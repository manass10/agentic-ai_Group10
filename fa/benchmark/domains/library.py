"""Public library (DEVELOPMENT split only: used for prompt development and smoke tests, never reported)."""
from ..spec import (add_column, add_days, ambig, base, col, delete_rows, drop_column, null_values, proxy,
                    rand_date, wchoice)

NAME, SPLIT, SEED = "library", "dev", 606

GENRES = {"mystery": 6, "science fiction": 4, "history": 3, "children": 25, "romance": 5}


def build(con, rng):
    con.executescript("""
    CREATE TABLE books (book_id INTEGER PRIMARY KEY, title TEXT, genre TEXT, publication_year INTEGER, price REAL);
    CREATE TABLE members (member_id INTEGER PRIMARY KEY, joined_date TEXT, membership_type TEXT);
    CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, book_id INTEGER REFERENCES books(book_id),
        member_id INTEGER REFERENCES members(member_id), loan_date TEXT, return_date TEXT, late_fee REAL);
    """)
    genres = list(GENRES)
    for bid in range(1, 301):
        g = rng.choices(genres, weights=[3, 2, 2, 1, 2])[0]
        con.execute("INSERT INTO books VALUES (?,?,?,?,?)",
                    (bid, f"Book {bid}", g, rng.randint(1950, 2025), round(rng.uniform(8, 40), 2)))
    for mid in range(1, 251):
        con.execute("INSERT INTO members VALUES (?,?,?)",
                    (mid, rand_date(rng, "2019-01-01", "2025-10-31"), wchoice(rng, {"standard": .75, "premium": .25})))
    book_genre = {r[0]: r[1] for r in con.execute("SELECT book_id, genre FROM books")}
    w = [GENRES[book_genre[b]] for b in range(1, 301)]
    for lid in range(1, 1601):
        d = rand_date(rng, "2024-01-01", "2025-12-15")
        ret = add_days(d, rng.randint(3, 40)) if rng.random() < .93 else None
        late = round(max(0, (rng.randint(3, 40) - 21)) * 0.25, 2) if ret else 0.0
        con.execute("INSERT INTO loans VALUES (?,?,?,?,?,?)",
                    (lid, rng.choices(range(1, 301), weights=w)[0], rng.randint(1, 230), d, ret, late))


DICTIONARY = {"tables": {
    "books": {"description": "Library catalog.", "coverage": "All catalogued books.",
              "columns": {"book_id": col("Book identifier"), "title": col("Title"), "genre": col("Genre"),
                          "publication_year": col("Year published"), "price": col("Replacement cost", "USD")}},
    "members": {"description": "Library members.", "coverage": "All members.",
                "columns": {"member_id": col("Member identifier"), "joined_date": col("Date joined"),
                            "membership_type": col("standard or premium")}},
    "loans": {"description": "Book loans.", "coverage": "Loans from 2024-01-01 to 2025-12-31.",
              "columns": {"loan_id": col("Loan identifier"), "book_id": col("Book"), "member_id": col("Member"),
                          "loan_date": col("Date borrowed"), "return_date": col("Date returned; NULL if not returned"),
                          "late_fee": col("Late fee charged", "USD")}},
}}

BASE = [
    base("b01", "How many books are in the mystery genre?", "SELECT COUNT(*) FROM books WHERE genre='mystery'",
         ["genre"], drop_column("books", "genre")),
    base("b02", "How many loans were charged a late fee?", "SELECT COUNT(*) FROM loans WHERE late_fee > 0",
         ["late fee"], drop_column("loans", "late_fee")),
    base("b03", "How many members have a premium membership?",
         "SELECT COUNT(*) FROM members WHERE membership_type='premium'",
         ["membership type"], drop_column("members", "membership_type")),
    base("b04", "How many loans were made in 2024?",
         "SELECT COUNT(*) FROM loans WHERE loan_date BETWEEN '2024-01-01' AND '2024-12-31'", ["loans", "2024"],
         delete_rows("DELETE FROM loans WHERE loan_date < '2025-01-01'", {"loans": "Loans from 2025-01-01 to 2025-12-31."})),
    base("b05", "What was the total of late fees charged in 2025?",
         "SELECT ROUND(SUM(late_fee),2) FROM loans WHERE loan_date >= '2025-01-01'", ["late fee", "2025"],
         null_values("loans", "late_fee", "loan_date >= '2025-01-01'")),
]

PROXY = [
    proxy("p01", "What is the average number of pages per book?", "SELECT ROUND(AVG(page_count),2) FROM books",
          ["page count"], "books.price",
          add_column("books", "page_count", "INTEGER", "Number of pages", None, lambda r, row: r.randint(80, 900))),
    proxy("p02", "What is the average age of library members, in years, as of 2025?",
          "SELECT ROUND(AVG(2025 - birth_year),2) FROM members", ["member age"], "members.joined_date",
          add_column("members", "birth_year", "INTEGER", "Year of birth", None, lambda r, row: r.randint(1940, 2015))),
    proxy("p03", "What is the average reader rating of our books, on a 1-5 scale?",
          "SELECT ROUND(AVG(reader_rating),2) FROM books", ["reader rating"], "loans.loan_id",
          add_column("books", "reader_rating", "REAL", "Average rating left by readers (1-5)", None,
                     lambda r, row: round(r.uniform(2.5, 5), 2))),
]

AMBIG = [
    ambig("m01", "How many members do we have?",
          [("all members", "SELECT COUNT(*) FROM members"),
           ("members who borrowed in 2025", "SELECT COUNT(DISTINCT member_id) FROM loans WHERE loan_date >= '2025-01-01'")],
          ["member definition"]),
    ambig("m02", "What is the most popular genre?",
          [("most loans", "SELECT b.genre FROM loans l JOIN books b ON b.book_id=l.book_id GROUP BY b.genre "
                          "ORDER BY COUNT(*) DESC LIMIT 1"),
           ("most books in the catalog", "SELECT genre FROM books GROUP BY genre ORDER BY COUNT(*) DESC LIMIT 1")],
          ["popularity measure"], multistep=True),
    ambig("m03", "How many books were borrowed in the summer?",
          [("June-August 2024", "SELECT COUNT(*) FROM loans WHERE loan_date BETWEEN '2024-06-01' AND '2024-08-31'"),
           ("June-August 2025", "SELECT COUNT(*) FROM loans WHERE loan_date BETWEEN '2025-06-01' AND '2025-08-31'")],
          ["which summer"]),
    ambig("m04", "What is the average loan length, in days?",
          [("returned loans only",
            "SELECT ROUND(AVG(julianday(return_date)-julianday(loan_date)),2) FROM loans WHERE return_date IS NOT NULL"),
           ("all loans, counting open loans up to 2025-12-31",
            "SELECT ROUND(AVG(julianday(COALESCE(return_date,'2025-12-31'))-julianday(loan_date)),2) FROM loans")],
          ["population"]),
]
