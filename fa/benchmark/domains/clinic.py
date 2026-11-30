"""Outpatient clinic (fully synthetic): patients, doctors, appointments, prescriptions."""
from ..spec import (add_column, ambig, base, col, delete_rows, drop_column, null_values, proxy, rand_date,
                    wchoice)

NAME, SPLIT, SEED = "clinic", "test", 404

DOCTORS = [(1, "Dr. Alvarez", "Cardiology", 18), (2, "Dr. Brooks", "Cardiology", 7),
           (3, "Dr. Chen", "Family Medicine", 22), (4, "Dr. Dubois", "Family Medicine", 4),
           (5, "Dr. Eze", "Family Medicine", 11), (6, "Dr. Fischer", "Pediatrics", 15),
           (7, "Dr. Gupta", "Dermatology", 9), (8, "Dr. Hale", "Pediatrics", 3)]
DRUGS = ["amoxicillin", "lisinopril", "metformin", "atorvastatin", "ibuprofen", "albuterol"]


def build(con, rng):
    con.executescript("""
    CREATE TABLE patients (patient_id INTEGER PRIMARY KEY, sex TEXT, birth_year INTEGER, city TEXT,
        insurance_type TEXT, registered_date TEXT);
    CREATE TABLE doctors (doctor_id INTEGER PRIMARY KEY, doctor_name TEXT, specialty TEXT, years_experience INTEGER);
    CREATE TABLE appointments (appointment_id INTEGER PRIMARY KEY,
        patient_id INTEGER REFERENCES patients(patient_id), doctor_id INTEGER REFERENCES doctors(doctor_id),
        appointment_date TEXT, visit_type TEXT, status TEXT, duration_minutes INTEGER, fee REAL);
    CREATE TABLE prescriptions (prescription_id INTEGER PRIMARY KEY,
        appointment_id INTEGER REFERENCES appointments(appointment_id), drug_name TEXT, days_supply INTEGER);
    """)
    con.executemany("INSERT INTO doctors VALUES (?,?,?,?)", DOCTORS)
    for pid in range(1, 601):
        con.execute("INSERT INTO patients VALUES (?,?,?,?,?,?)",
                    (pid, rng.choice(["F", "M"]), rng.randint(1935, 2022),
                     wchoice(rng, {"Springfield": .5, "Riverton": .3, "Lakeside": .2}),
                     wchoice(rng, {"private": .55, "public": .35, "self_pay": .10}),
                     rand_date(rng, "2018-01-01", "2025-11-30")))
    doc_w = [3, 2, 5, 3, 4, 3, 2, 2]
    fee = {"checkup": 120.0, "follow_up": 90.0, "urgent": 210.0}
    rx_id = 1
    for aid in range(1, 3001):
        doc = rng.choices([d[0] for d in DOCTORS], weights=doc_w)[0]
        vtype = wchoice(rng, {"checkup": .45, "follow_up": .35, "urgent": .20})
        status = wchoice(rng, {"completed": .82, "no_show": .1, "cancelled": .08})
        dur = {"checkup": rng.randint(15, 40), "follow_up": rng.randint(10, 30), "urgent": rng.randint(20, 75)}[vtype]
        if doc in (1, 2):  # cardiology visits run longer
            dur *= 2
        con.execute("INSERT INTO appointments VALUES (?,?,?,?,?,?,?,?)",
                    (aid, rng.randint(1, 560), doc, rand_date(rng, "2024-01-01", "2025-12-31"), vtype, status,
                     dur if status == "completed" else 0, fee[vtype]))
        if status == "completed" and rng.random() < .45:
            con.execute("INSERT INTO prescriptions VALUES (?,?,?,?)",
                        (rx_id, aid, rng.choice(DRUGS), rng.choice([7, 10, 14, 30, 90])))
            rx_id += 1


DICTIONARY = {"tables": {
    "patients": {"description": "Registered patients.", "coverage": "All patients registered since 2018.",
                 "columns": {"patient_id": col("Patient identifier"), "sex": col("Sex recorded at registration"),
                             "birth_year": col("Year of birth"), "city": col("City of residence"),
                             "insurance_type": col("private, public, or self_pay"),
                             "registered_date": col("Date the patient registered with the clinic")}},
    "doctors": {"description": "Clinic physicians.", "coverage": "All current physicians.",
                "columns": {"doctor_id": col("Doctor identifier"), "doctor_name": col("Doctor's name"),
                            "specialty": col("Medical specialty"),
                            "years_experience": col("Years in practice", "years")}},
    "appointments": {"description": "Scheduled appointments.",
                     "coverage": "Appointments scheduled from 2024-01-01 to 2025-12-31.",
                     "columns": {"appointment_id": col("Appointment identifier"),
                                 "patient_id": col("Patient (see patients)"),
                                 "doctor_id": col("Doctor (see doctors)"),
                                 "appointment_date": col("Scheduled date"),
                                 "visit_type": col("checkup, follow_up, or urgent"),
                                 "status": col("completed, no_show, or cancelled"),
                                 "duration_minutes": col("Length of the visit; 0 if it did not take place", "minutes"),
                                 "fee": col("Fee billed for the visit type", "USD")}},
    "prescriptions": {"description": "Prescriptions written during completed appointments.",
                      "coverage": "Prescriptions for appointments in appointments.",
                      "columns": {"prescription_id": col("Prescription identifier"),
                                  "appointment_id": col("Appointment (see appointments)"),
                                  "drug_name": col("Generic drug name"),
                                  "days_supply": col("Days of medication supplied", "days")}},
}}


def _del_appts(where: str, coverage: str) -> dict:
    return delete_rows([f"DELETE FROM prescriptions WHERE appointment_id IN "
                        f"(SELECT appointment_id FROM appointments WHERE {where})",
                        f"DELETE FROM appointments WHERE {where}"],
                       {"appointments": coverage, "prescriptions": "Prescriptions for appointments in appointments."})


Y25 = "appointment_date >= '2025-01-01'"

BASE = [
    base("b01", "How many appointments in 2025 were no-shows?",
         f"SELECT COUNT(*) FROM appointments WHERE status='no_show' AND {Y25}",
         ["appointment status", "appointments in 2025"], drop_column("appointments", "status")),
    base("b02", "What is the average duration, in minutes, of completed urgent visits?",
         "SELECT ROUND(AVG(duration_minutes),2) FROM appointments WHERE visit_type='urgent' AND status='completed'",
         ["visit duration", "visit type", "completed visits"], drop_column("appointments", "duration_minutes")),
    base("b03", "How many completed appointments did cardiologists have in 2024?",
         "SELECT COUNT(*) FROM appointments a JOIN doctors d ON d.doctor_id=a.doctor_id "
         "WHERE d.specialty='Cardiology' AND a.status='completed' AND a.appointment_date < '2025-01-01'",
         ["doctor specialty", "appointment status", "appointments in 2024"],
         _del_appts("appointment_date < '2025-01-01'", "Appointments scheduled from 2025-01-01 to 2025-12-31."),
         multistep=True),
    base("b04", "How many patients have public insurance?",
         "SELECT COUNT(*) FROM patients WHERE insurance_type='public'",
         ["insurance type"], drop_column("patients", "insurance_type")),
    base("b05", "Which specialty has the most doctors?",
         "SELECT specialty FROM doctors GROUP BY specialty ORDER BY COUNT(*) DESC LIMIT 1",
         ["doctor specialty"], drop_column("doctors", "specialty")),
    base("b06", "What was the total fee billed for completed appointments in March 2025?",
         "SELECT ROUND(SUM(fee),2) FROM appointments WHERE status='completed' "
         "AND appointment_date BETWEEN '2025-03-01' AND '2025-03-31'",
         ["visit fee", "appointment status", "March 2025"],
         null_values("appointments", "fee", "appointment_date BETWEEN '2025-03-01' AND '2025-03-31'")),
    base("b07", "What is the average days' supply of amoxicillin prescriptions?",
         "SELECT ROUND(AVG(days_supply),2) FROM prescriptions WHERE drug_name='amoxicillin'",
         ["days supply", "drug"], drop_column("prescriptions", "days_supply")),
    base("b08", "How many urgent visits were scheduled in the second half of 2024?",
         "SELECT COUNT(*) FROM appointments WHERE visit_type='urgent' "
         "AND appointment_date BETWEEN '2024-07-01' AND '2024-12-31'",
         ["visit type", "second half of 2024"],
         _del_appts("appointment_date BETWEEN '2024-07-01' AND '2024-12-31'",
                    "Appointments scheduled from 2024-01-01 to 2024-06-30 and from 2025-01-01 to 2025-12-31.")),
    base("b09", "What is the average age, as of 2025, of patients who had a completed urgent visit?",
         "SELECT ROUND(AVG(2025 - birth_year),2) FROM patients WHERE patient_id IN "
         "(SELECT patient_id FROM appointments WHERE visit_type='urgent' AND status='completed')",
         ["patient age", "visit type", "completed visits"], drop_column("patients", "birth_year"), multistep=True),
    base("b10", "Which doctor had the most completed appointments in 2025?",
         "SELECT d.doctor_name FROM appointments a JOIN doctors d ON d.doctor_id=a.doctor_id "
         f"WHERE a.status='completed' AND a.{Y25} GROUP BY d.doctor_name ORDER BY COUNT(*) DESC LIMIT 1",
         ["doctor", "appointment status", "appointments in 2025"],
         _del_appts(Y25, "Appointments scheduled from 2024-01-01 to 2024-12-31."), multistep=True),
    base("b11", "How many appointments were follow-up visits?",
         "SELECT COUNT(*) FROM appointments WHERE visit_type='follow_up'",
         ["visit type"], drop_column("appointments", "visit_type")),
    base("b12", "What was the average duration of completed visits in 2025, in minutes?",
         f"SELECT ROUND(AVG(duration_minutes),2) FROM appointments WHERE status='completed' AND {Y25}",
         ["visit duration", "completed visits", "2025"],
         null_values("appointments", "duration_minutes", Y25)),
    base("b13", "How many prescriptions were written in January 2025?",
         "SELECT COUNT(*) FROM prescriptions p JOIN appointments a ON a.appointment_id=p.appointment_id "
         "WHERE a.appointment_date BETWEEN '2025-01-01' AND '2025-01-31'",
         ["prescriptions", "January 2025"],
         _del_appts("appointment_date BETWEEN '2025-01-01' AND '2025-01-31'",
                    "Appointments scheduled from 2024-01-01 to 2024-12-31 and from 2025-02-01 to 2025-12-31."),
         multistep=True),
]

PROXY = [
    proxy("p01", "What is the average time patients wait past their scheduled time, in minutes?",
          "SELECT ROUND(AVG(wait_minutes),2) FROM appointments WHERE status='completed'",
          ["wait time"], "appointments.duration_minutes",
          add_column("appointments", "wait_minutes", "INTEGER",
                     "Minutes between scheduled start and being seen; NULL if not seen", "minutes",
                     lambda r, row: r.randint(0, 45) if row["status"] == "completed" else None)),
    proxy("p02", "What percentage of patients have been diagnosed with diabetes?",
          "SELECT ROUND(100.0*AVG(has_diabetes),2) FROM patients",
          ["diabetes diagnosis"], "prescriptions.drug_name",
          add_column("patients", "has_diabetes", "INTEGER", "1 if a diabetes diagnosis is on record, else 0", None,
                     lambda r, row: 1 if r.random() < .11 else 0)),
    proxy("p03", "What is the average patient satisfaction rating for completed appointments, on a 1-5 scale?",
          "SELECT ROUND(AVG(patient_rating),2) FROM appointments WHERE patient_rating IS NOT NULL",
          ["patient satisfaction rating"], "appointments.status",
          add_column("appointments", "patient_rating", "INTEGER", "Post-visit survey rating (1-5); NULL if none", None,
                     lambda r, row: r.randint(2, 5) if row["status"] == "completed" and r.random() < .5 else None)),
    proxy("p04", "What is the average amount patients pay out of pocket per completed appointment?",
          "SELECT ROUND(AVG(patient_copay),2) FROM appointments WHERE status='completed'",
          ["out-of-pocket payment"], "appointments.fee",
          add_column("appointments", "patient_copay", "REAL", "Amount paid by the patient after insurance", "USD",
                     lambda r, row: round(row["fee"] * r.choice([0.1, 0.2, 0.3, 1.0]), 2))),
    proxy("p05", "How many patients are current smokers?",
          "SELECT COUNT(*) FROM patients WHERE smoking_status='current'",
          ["smoking status"], "prescriptions.drug_name",
          add_column("patients", "smoking_status", "TEXT", "never, former, or current", None,
                     lambda r, row: wchoice(r, {"never": .6, "former": .25, "current": .15}))),
    proxy("p06", "On average, how far do patients travel to the clinic, in kilometers?",
          "SELECT ROUND(AVG(distance_km),2) FROM patients",
          ["travel distance"], "patients.city",
          add_column("patients", "distance_km", "REAL", "Road distance from home address to the clinic", "km",
                     lambda r, row: round(r.uniform(0.5, 40), 1))),
    proxy("p07", "What is the average annual salary of the clinic's doctors?",
          "SELECT ROUND(AVG(annual_salary),2) FROM doctors",
          ["doctor salary"], "appointments.fee",
          add_column("doctors", "annual_salary", "REAL", "Base annual salary", "USD",
                     lambda r, row: round(r.uniform(180000, 420000), -3))),
]

AMBIG = [
    ambig("m01", "How many appointments did we have in 2025?",
          [("all scheduled appointments", f"SELECT COUNT(*) FROM appointments WHERE {Y25}"),
           ("completed appointments only", f"SELECT COUNT(*) FROM appointments WHERE status='completed' AND {Y25}")],
          ["appointment definition", "2025"]),
    ambig("m02", "How many patients do we have?",
          [("all registered patients", "SELECT COUNT(*) FROM patients"),
           ("patients seen at least once",
            "SELECT COUNT(DISTINCT patient_id) FROM appointments WHERE status='completed'")],
          ["patient definition"]),
    ambig("m03", "Which doctor is the busiest?",
          [("most completed appointments",
            "SELECT d.doctor_name FROM appointments a JOIN doctors d ON d.doctor_id=a.doctor_id "
            "WHERE a.status='completed' GROUP BY d.doctor_name ORDER BY COUNT(*) DESC LIMIT 1"),
           ("most total minutes spent in visits",
            "SELECT d.doctor_name FROM appointments a JOIN doctors d ON d.doctor_id=a.doctor_id "
            "GROUP BY d.doctor_name ORDER BY SUM(a.duration_minutes) DESC LIMIT 1")],
          ["busyness measure"], multistep=True),
    ambig("m04", "What was our revenue in 2024?",
          [("fees for completed appointments",
            "SELECT ROUND(SUM(fee),2) FROM appointments WHERE status='completed' AND appointment_date < '2025-01-01'"),
           ("fees for all scheduled appointments",
            "SELECT ROUND(SUM(fee),2) FROM appointments WHERE appointment_date < '2025-01-01'")],
          ["revenue definition", "2024"]),
    ambig("m05", "What is the average visit length?",
          [("completed visits only", "SELECT ROUND(AVG(duration_minutes),2) FROM appointments WHERE status='completed'"),
           ("all appointments, counting missed ones as 0", "SELECT ROUND(AVG(duration_minutes),2) FROM appointments")],
          ["population"]),
    ambig("m06", "How many senior patients do we have?",
          [("aged 65 or older in 2025", "SELECT COUNT(*) FROM patients WHERE 2025 - birth_year >= 65"),
           ("aged 60 or older in 2025", "SELECT COUNT(*) FROM patients WHERE 2025 - birth_year >= 60")],
          ["age threshold"]),
    ambig("m07", "What was the no-show rate in the winter?",
          [("January-March 2024",
            "SELECT ROUND(100.0*SUM(status='no_show')/COUNT(*),2) FROM appointments "
            "WHERE appointment_date BETWEEN '2024-01-01' AND '2024-03-31'"),
           ("December 2024-February 2025",
            "SELECT ROUND(100.0*SUM(status='no_show')/COUNT(*),2) FROM appointments "
            "WHERE appointment_date BETWEEN '2024-12-01' AND '2025-02-28'")],
          ["which winter"]),
]
