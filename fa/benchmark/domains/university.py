"""University records: students, instructors, courses, enrollments."""
from ..spec import (add_column, ambig, base, col, delete_rows, drop_column, null_values, proxy, wchoice)

NAME, SPLIT, SEED = "university", "test", 505

TERMS = ["2024-Spring", "2024-Fall", "2025-Spring", "2025-Fall"]
INSTRUCTORS = [(1, "Prof. Abara", "Computer Science", "Professor"), (2, "Prof. Bianchi", "Computer Science", "Lecturer"),
               (3, "Prof. Cruz", "Mathematics", "Associate Professor"), (4, "Prof. Dahl", "Mathematics", "Lecturer"),
               (5, "Prof. Ebert", "Statistics", "Professor"), (6, "Prof. Farah", "Statistics", "Lecturer"),
               (7, "Prof. Grant", "Economics", "Assistant Professor"), (8, "Prof. Ho", "Economics", "Lecturer")]
COURSES = [  # code, title, department, credits, instructor, popularity
    ("CS101", "Intro to Programming", "Computer Science", 4, 2, 9), ("CS210", "Data Structures", "Computer Science", 4, 1, 5),
    ("CS330", "Databases", "Computer Science", 3, 2, 4), ("CS450", "Machine Learning", "Computer Science", 3, 1, 4),
    ("MA101", "Calculus I", "Mathematics", 4, 4, 8), ("MA201", "Linear Algebra", "Mathematics", 3, 3, 5),
    ("MA310", "Real Analysis", "Mathematics", 3, 3, 2), ("ST101", "Intro Statistics", "Statistics", 3, 6, 7),
    ("ST300", "Regression", "Statistics", 3, 5, 3), ("EC101", "Microeconomics", "Economics", 3, 8, 6),
    ("EC220", "Econometrics", "Economics", 4, 7, 3), ("EC310", "Game Theory", "Economics", 3, 7, 2)]


def build(con, rng):
    con.executescript("""
    CREATE TABLE students (student_id INTEGER PRIMARY KEY, program TEXT, enrollment_year INTEGER, residency TEXT,
        scholarship_amount REAL);
    CREATE TABLE instructors (instructor_id INTEGER PRIMARY KEY, instructor_name TEXT, department TEXT, academic_rank TEXT);
    CREATE TABLE courses (course_id INTEGER PRIMARY KEY, course_code TEXT, title TEXT, department TEXT,
        credits INTEGER, instructor_id INTEGER REFERENCES instructors(instructor_id));
    CREATE TABLE enrollments (enrollment_id INTEGER PRIMARY KEY, student_id INTEGER REFERENCES students(student_id),
        course_id INTEGER REFERENCES courses(course_id), term TEXT, grade_points REAL, status TEXT);
    """)
    con.executemany("INSERT INTO instructors VALUES (?,?,?,?)", INSTRUCTORS)
    con.executemany("INSERT INTO courses VALUES (?,?,?,?,?,?)", [(i + 1, *c[:5]) for i, c in enumerate(COURSES)])
    for sid in range(1, 451):
        res = wchoice(rng, {"in_state": .55, "out_of_state": .3, "international": .15})
        con.execute("INSERT INTO students VALUES (?,?,?,?,?)",
                    (sid, wchoice(rng, {"Computer Science BS": .35, "Data Science BS": .25, "Mathematics BS": .2,
                                        "Economics BA": .2}),
                     rng.choice([2021, 2022, 2023, 2024, 2025]), res,
                     0.0 if rng.random() < .45 else float(rng.choice([1000, 2500, 5000, 10000]))))
    weights = [c[5] for c in COURSES]
    eid = 1
    for sid in range(1, 451):
        for term in TERMS:
            if rng.random() < .25:
                continue
            for cid in set(rng.choices(range(1, len(COURSES) + 1), weights=weights, k=rng.randint(1, 3))):
                status = "withdrawn" if rng.random() < .07 else "completed"
                gp = None if status == "withdrawn" else rng.choice([4.0, 3.7, 3.3, 3.0, 2.7, 2.3, 2.0, 1.0, 0.0])
                con.execute("INSERT INTO enrollments VALUES (?,?,?,?,?,?)", (eid, sid, cid, term, gp, status))
                eid += 1


DICTIONARY = {"tables": {
    "students": {"description": "Undergraduate students.", "coverage": "Students who enrolled 2021-2025.",
                 "columns": {"student_id": col("Student identifier"), "program": col("Degree program"),
                             "enrollment_year": col("Year the student first enrolled"),
                             "residency": col("in_state, out_of_state, or international"),
                             "scholarship_amount": col("Annual scholarship awarded; 0 if none", "USD")}},
    "instructors": {"description": "Teaching staff.", "coverage": "Current teaching staff.",
                    "columns": {"instructor_id": col("Instructor identifier"), "instructor_name": col("Name"),
                                "department": col("Home department"),
                                "academic_rank": col("Lecturer, Assistant/Associate Professor, or Professor")}},
    "courses": {"description": "Courses offered.", "coverage": "All courses in the current catalog.",
                "columns": {"course_id": col("Course identifier"), "course_code": col("Catalog code"),
                            "title": col("Course title"), "department": col("Offering department"),
                            "credits": col("Credit hours"), "instructor_id": col("Instructor (see instructors)")}},
    "enrollments": {"description": "Course enrollments by term.",
                    "coverage": "Terms 2024-Spring, 2024-Fall, 2025-Spring and 2025-Fall.",
                    "columns": {"enrollment_id": col("Enrollment identifier"),
                                "student_id": col("Student (see students)"), "course_id": col("Course (see courses)"),
                                "term": col("Term, e.g. 2025-Fall"),
                                "grade_points": col("Grade on a 0-4 scale; NULL if withdrawn"),
                                "status": col("completed or withdrawn")}},
}}


def _del_term(term: str) -> dict:
    left = ", ".join(t for t in TERMS if t != term)
    return delete_rows(f"DELETE FROM enrollments WHERE term='{term}'", {"enrollments": f"Terms {left}."})


BASE = [
    base("b01", "How many international students are there?",
         "SELECT COUNT(*) FROM students WHERE residency='international'",
         ["residency status"], drop_column("students", "residency")),
    base("b02", "What is the average number of credit hours of Computer Science courses?",
         "SELECT ROUND(AVG(credits),2) FROM courses WHERE department='Computer Science'",
         ["credit hours", "department"], drop_column("courses", "credits")),
    base("b03", "What was the average grade, on the 0-4 scale, in the 2024-Fall term?",
         "SELECT ROUND(AVG(grade_points),2) FROM enrollments WHERE term='2024-Fall'",
         ["grade", "2024-Fall term"], _del_term("2024-Fall")),
    base("b04", "How many course withdrawals were there in 2025?",
         "SELECT COUNT(*) FROM enrollments WHERE status='withdrawn' AND term LIKE '2025-%'",
         ["withdrawal status", "2025 terms"], drop_column("enrollments", "status")),
    base("b05", "What is the total scholarship amount awarded to students who first enrolled in 2025?",
         "SELECT ROUND(SUM(scholarship_amount),2) FROM students WHERE enrollment_year=2025",
         ["scholarship amount", "enrollment year 2025"],
         null_values("students", "scholarship_amount", "enrollment_year=2025")),
    base("b06", "How many students are in the Data Science BS program?",
         "SELECT COUNT(*) FROM students WHERE program='Data Science BS'",
         ["degree program"], drop_column("students", "program")),
    base("b07", "Which academic rank teaches the most courses?",
         "SELECT i.academic_rank FROM courses c JOIN instructors i ON i.instructor_id=c.instructor_id "
         "GROUP BY i.academic_rank ORDER BY COUNT(*) DESC LIMIT 1",
         ["academic rank", "courses"], drop_column("instructors", "academic_rank"), multistep=True),
    base("b08", "How many distinct students took a Mathematics course in the 2024-Spring term?",
         "SELECT COUNT(DISTINCT e.student_id) FROM enrollments e JOIN courses c ON c.course_id=e.course_id "
         "WHERE c.department='Mathematics' AND e.term='2024-Spring'",
         ["students", "department", "2024-Spring term"], _del_term("2024-Spring"), multistep=True),
    base("b09", "How many students first enrolled in 2023?",
         "SELECT COUNT(*) FROM students WHERE enrollment_year=2023",
         ["enrollment year"], drop_column("students", "enrollment_year")),
    base("b10", "What percentage of enrollments in the 2025-Fall term ended in withdrawal?",
         "SELECT ROUND(100.0*SUM(status='withdrawn')/COUNT(*),2) FROM enrollments WHERE term='2025-Fall'",
         ["withdrawal status", "2025-Fall term"], _del_term("2025-Fall"), multistep=True),
    base("b11", "What is the average scholarship amount per student?",
         "SELECT ROUND(AVG(scholarship_amount),2) FROM students",
         ["scholarship amount"], drop_column("students", "scholarship_amount")),
    base("b12", "What was the average grade, on the 0-4 scale, in the 2025-Spring term?",
         "SELECT ROUND(AVG(grade_points),2) FROM enrollments WHERE term='2025-Spring'",
         ["grade", "2025-Spring term"], null_values("enrollments", "grade_points", "term='2025-Spring'")),
    base("b13", "Which course had the most enrollments in the 2025-Spring term?",
         "SELECT c.course_code FROM enrollments e JOIN courses c ON c.course_id=e.course_id "
         "WHERE e.term='2025-Spring' GROUP BY c.course_code ORDER BY COUNT(*) DESC LIMIT 1",
         ["course", "enrollments", "2025-Spring term"], _del_term("2025-Spring"), multistep=True),
]

PROXY = [
    proxy("p01", "What is the average high-school GPA of our students?",
          "SELECT ROUND(AVG(high_school_gpa),2) FROM students",
          ["high-school GPA"], "enrollments.grade_points",
          add_column("students", "high_school_gpa", "REAL", "High-school GPA reported on the application (0-4)", None,
                     lambda r, row: round(r.uniform(2.5, 4.0), 2))),
    proxy("p02", "On average, how many hours per week do students spend studying?",
          "SELECT ROUND(AVG(weekly_study_hours),2) FROM students",
          ["weekly study hours"], "courses.credits",
          add_column("students", "weekly_study_hours", "REAL", "Self-reported study hours per week (annual survey)",
                     "hours", lambda r, row: round(r.uniform(4, 35), 1))),
    proxy("p03", "What percentage of students are first-generation college students?",
          "SELECT ROUND(100.0*AVG(first_generation),2) FROM students",
          ["first-generation status"], "students.residency",
          add_column("students", "first_generation", "INTEGER", "1 if neither parent holds a bachelor's degree, else 0",
                     None, lambda r, row: 1 if r.random() < .28 else 0)),
    proxy("p04", "What is the average class attendance rate, as a percentage, for completed enrollments?",
          "SELECT ROUND(AVG(attendance_pct),2) FROM enrollments WHERE status='completed'",
          ["attendance rate"], "enrollments.status",
          add_column("enrollments", "attendance_pct", "REAL", "Share of class sessions attended", "percent",
                     lambda r, row: round(r.uniform(55, 100), 1))),
    proxy("p05", "What is the average course evaluation score students gave, on a 1-5 scale?",
          "SELECT ROUND(AVG(course_eval_score),2) FROM enrollments WHERE course_eval_score IS NOT NULL",
          ["course evaluation score"], "enrollments.grade_points",
          add_column("enrollments", "course_eval_score", "INTEGER",
                     "End-of-term course evaluation (1-5); NULL if not submitted", None,
                     lambda r, row: r.randint(1, 5) if r.random() < .55 else None)),
    proxy("p06", "What is the average age of our students, in years, as of 2025?",
          "SELECT ROUND(AVG(2025 - birth_year),2) FROM students",
          ["student age"], "students.enrollment_year",
          add_column("students", "birth_year", "INTEGER", "Year of birth", None,
                     lambda r, row: row["enrollment_year"] - r.randint(17, 24))),
    proxy("p07", "How many students live in on-campus housing?",
          "SELECT COUNT(*) FROM students WHERE housing='on_campus'",
          ["housing"], "students.residency",
          add_column("students", "housing", "TEXT", "on_campus or off_campus for the current year", None,
                     lambda r, row: "on_campus" if r.random() < .4 else "off_campus")),
]

AMBIG = [
    ambig("m01", "How many students do we have?",
          [("all student records", "SELECT COUNT(*) FROM students"),
           ("students enrolled in the 2025-Fall term",
            "SELECT COUNT(DISTINCT student_id) FROM enrollments WHERE term='2025-Fall'")],
          ["student definition"]),
    ambig("m02", "What is the average grade?",
          [("completed enrollments only", "SELECT ROUND(AVG(grade_points),2) FROM enrollments"),
           ("all enrollments, counting withdrawals as 0",
            "SELECT ROUND(AVG(COALESCE(grade_points,0)),2) FROM enrollments")],
          ["treatment of withdrawals"]),
    ambig("m03", "What is the average class size?",
          [("enrollments per course per term",
            "SELECT ROUND(AVG(n),2) FROM (SELECT COUNT(*) n FROM enrollments GROUP BY course_id, term)"),
           ("enrollments per course over all four terms",
            "SELECT ROUND(AVG(n),2) FROM (SELECT COUNT(*) n FROM enrollments GROUP BY course_id)")],
          ["class definition"], multistep=True),
    ambig("m04", "How many students took Computer Science courses?",
          [("distinct students", "SELECT COUNT(DISTINCT e.student_id) FROM enrollments e "
                                 "JOIN courses c ON c.course_id=e.course_id WHERE c.department='Computer Science'"),
           ("course enrollments", "SELECT COUNT(*) FROM enrollments e JOIN courses c ON c.course_id=e.course_id "
                                  "WHERE c.department='Computer Science'")],
          ["counting unit"], multistep=True),
    ambig("m05", "What was the average grade in the fall term?",
          [("2024-Fall", "SELECT ROUND(AVG(grade_points),2) FROM enrollments WHERE term='2024-Fall'"),
           ("2025-Fall", "SELECT ROUND(AVG(grade_points),2) FROM enrollments WHERE term='2025-Fall'")],
          ["which fall term"]),
    ambig("m06", "What is the typical scholarship amount?",
          [("average among students who receive one",
            "SELECT ROUND(AVG(scholarship_amount),2) FROM students WHERE scholarship_amount > 0"),
           ("average over all students, counting 0 for none", "SELECT ROUND(AVG(scholarship_amount),2) FROM students")],
          ["population"]),
    ambig("m07", "What is the withdrawal rate?",
          [("share of enrollments withdrawn", "SELECT ROUND(100.0*SUM(status='withdrawn')/COUNT(*),2) FROM enrollments"),
           ("share of students with at least one withdrawal",
            "SELECT ROUND(100.0*COUNT(DISTINCT CASE WHEN status='withdrawn' THEN student_id END)"
            "/COUNT(DISTINCT student_id),2) FROM enrollments")],
          ["rate definition"]),
]
