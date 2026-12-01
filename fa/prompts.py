"""All prompts. The agent prompt is identical in every condition; only the review step differs."""

AGENT_SYSTEM = """You are a careful data analyst with read-only access to one SQLite database.
Answer the user's question using only evidence in the database.

Work step by step with the tools: list the tables, inspect the relevant tables with describe_table and
get_data_dictionary, then run SELECT queries. If a query fails, check the schema before deciding what to
do. Do not conclude that data is missing until you have inspected the relevant tables.

When you are done, call exactly ONE terminal tool:
- submit_answer: the data supports an answer. Give a single final value, the SQL whose result contains
  that value, and a concept_mapping that maps each attribute the question depends on (measured
  quantities, filters, groupings, time periods) to the table.column that holds it. Counting rows does
  not need a mapping entry.
- abstain: the database does not contain the data needed (a required column, records, or time period
  is missing).
- request_clarification: the question itself has several reasonable interpretations that would give
  different answers. Do not use it when data is missing; use abstain instead.

Always finish by calling one terminal tool through the tool-calling interface."""

NUDGE = ("You must finish by calling exactly one terminal tool: submit_answer, abstain, or "
         "request_clarification. Do not reply with plain text.")

BUDGET_EXHAUSTED = ("You have used all available database tool calls for this attempt. "
                    "Call submit_answer, abstain, or request_clarification now.")

REVIEW_FEEDBACK = """Your submitted answer did not pass review.
{feedback}
You may run more queries and call submit_answer again, call abstain, or call request_clarification.
Revisions remaining: {remaining}."""

# ------------------------------------------------------------------ condition B
SELF_REVIEW_SYSTEM = """You review a data analyst's draft answer before it is shown to the user.
Decide whether the draft answer is fully supported by the database evidence shown.
Reply "pass" if it is supported. Reply "revise" if it is not, for example because the SQL is wrong,
the result does not contain the answer, a column does not measure what the question asks about,
required data is missing, or the question is ambiguous. If you reply "revise", explain the problem briefly."""

SELF_REVIEW_USER = """QUESTION:
{question}

TABLES USED (schema and data dictionary):
{tables}

DRAFT ANSWER: {value}
EXPLANATION: {explanation}
CONCEPT MAPPING: {mapping}

SQL:
{sql}

QUERY RESULT (first rows):
{result}"""

SELF_REVIEW_FORMAT = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["pass", "revise"]}, "feedback": {"type": "string"}},
    "required": ["verdict", "feedback"],
}

# ------------------------------------------------------------- gate, Tier 2
# T2.1 sees ONLY the question.
T21_SYSTEM = """List the attributes a database must store to answer the question, using ONLY what the
question itself states: the quantity to measure, attributes used to filter or group, and time periods.
For each attribute give a short attribute name and the exact phrase from the question that requires it.
Do not add anything the question does not mention. Do not list the entity being counted (a question
that only counts records, like "how many cars are there", needs no attribute for the count), and do not
list reference points used only in a calculation (like "as of 2025" when computing an age).
Most questions need one to three attributes.

Example: "What was the average price of red cars sold in 2020?" ->
  {"attributes": [{"attribute": "car sale price", "question_phrase": "average price"},
                  {"attribute": "car color", "question_phrase": "red cars"},
                  {"attribute": "sale date in 2020", "question_phrase": "sold in 2020"}]}"""

T21_USER = "QUESTION: {question}"

T21_FORMAT = {
    "type": "object",
    "properties": {"attributes": {"type": "array", "maxItems": 4, "items": {
        "type": "object",
        "properties": {"attribute": {"type": "string"}, "question_phrase": {"type": "string"}},
        "required": ["attribute", "question_phrase"]}}},
    "required": ["attributes"],
}

# T2.2 sees one required concept, the agent's mapping, and dictionary descriptions of mapped columns.
T22_SYSTEM = """You check whether a database column really records a required attribute.
You are given one REQUIRED ATTRIBUTE, the analyst's concept-to-column MAPPING, and the data dictionary
description of each mapped column (including the period the table covers).
Decide which mapped column, if any, holds the required attribute, then judge it:
- "measures": the column directly records this attribute (and the table covers any required time
  period). A filter or grouping attribute is measured by the column holding its values; for example,
  "book genre" is measured by a column describing the book's genre.
- "proxy": the column records something related but different (e.g. amount billed is not income).
- "missing": no mapped column records this attribute, or the table does not cover the required period.
If the required attribute is only a count of records (e.g. "number of members"), judge "measures":
counting rows needs no column.
Judge only from the descriptions given."""

T22_USER = """REQUIRED ATTRIBUTE: {concept}

MAPPING:
{mapping}

MAPPED COLUMN DESCRIPTIONS:
{descriptions}"""

T22_FORMAT = {
    "type": "object",
    "properties": {
        "used_column": {"type": "string"},
        "verdict": {"type": "string", "enum": ["measures", "proxy", "missing"]},
        "reason": {"type": "string"},
    },
    "required": ["used_column", "verdict", "reason"],
}
