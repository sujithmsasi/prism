"""The skills of the modelling agent: what each file must say, the order of the list, and SQL written the way each
new skill tells the model to write it (D52, D221)."""

import shutil

import duckdb
import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import llm, model_agent, modelling, request_agent
from prism.core.plain_language import check_text

D = "finance_accounting"

BASE = ["conform_and_join", "latest_record", "reconcile", "clean_one_source", "header_with_lines", "stack_sources",
        "find_problem_rows"]
MASTER = ["master_golden_record", "reconcile", "transaction_master", "find_duplicates", "stack_sources",
          "find_problem_rows"]
MART = ["star_schema", "period_summary", "period_compare", "running_total", "top_in_group", "report_table"]


def names(layer):
    return [s["name"] for s in model_agent.list_skills() if layer in s["layers"]]


# The list (A1, A6) -------------------------------------------------------------------------------

def test_each_layer_lists_its_skills_in_the_order_of_the_page():
    assert names("base") == BASE
    assert names("master") == MASTER
    assert names("mart") == MART
    assert len(model_agent.list_skills()) == 16


def test_the_first_skill_of_a_layer_is_the_one_a_request_builds_with():
    for layer, skill in request_agent.LAYER_SKILL.items():
        assert names(layer)[0] == skill


def test_the_api_gives_what_the_page_shows(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    skills = {s["name"]: s for s in client.get("/api/model-skills").json()}
    stack = skills["stack_sources"]
    assert stack["title"] == "Stack similar sources" and stack["layers"] == ["base", "master"]
    assert stack["min_inputs"] == 2 and len(stack["gives"]) == 3
    assert stack["use_when"].startswith("Several systems") and stack["needs"].startswith("Two or more tables")
    assert "UNION ALL" in stack["instructions"] and stack["example"]


# What each file must say (A7, A11) ---------------------------------------------------------------

@pytest.mark.parametrize("skill", model_agent.list_skills(), ids=lambda s: s["name"])
def test_every_skill_says_when_to_use_it_and_what_it_gives(skill):
    assert set(skill["layers"]) <= set(model_agent.LAYERS)
    assert 2 <= len(skill["gives"]) <= 4
    assert skill["min_inputs"] in (1, 2)
    assert len(skill["instructions"]) > 300  # real instructions for the model, not one line
    assert len(skill["title"]) <= 45 and len(skill["description"]) <= 120  # both fit one line of the list


@pytest.mark.parametrize("skill", model_agent.list_skills(), ids=lambda s: s["name"])
def test_what_a_person_reads_about_a_skill_is_plain(skill):
    """The page shows these fields before the agent runs, so they follow the plain-language standard (D142)."""
    for field in ("title", "description", "use_when", "needs", "example"):
        assert [str(p) for p in check_text(skill[field])] == [], field
    for line in skill["gives"]:
        assert [str(p) for p in check_text(line)] == [], line
        assert line.endswith(".")
    for field in ("description", "use_when", "needs", "example"):
        assert skill[field].endswith("."), field


def test_titles_and_examples_are_not_used_twice():
    skills = model_agent.list_skills()
    for field in ("name", "title", "description", "example"):
        values = [s[field] for s in skills]
        assert len(set(values)) == len(values), field


def test_the_five_first_skills_still_tell_the_model_the_same():
    """Their answers were tested with a real AI model (D166). The new fields are for the page only."""
    told = {s["name"]: s["instructions"] for s in model_agent.list_skills()}
    assert told["conform_and_join"].startswith("Build one base table from the inputs. Pick the input that defines")
    assert told["conform_and_join"].endswith("(for example that a looked-up name is not null).")
    assert told["latest_record"].endswith("Add a rule that the change timestamp is not null.")
    assert told["reconcile"].endswith("matched rows.")
    assert told["master_golden_record"].endswith("the name is filled.")
    assert told["star_schema"].endswith("Add rules that the grain is unique and that measures are not null.")
    for body in told.values():
        assert "use_when" not in body and "min_inputs" not in body


@pytest.mark.parametrize("change, message", [
    (lambda t: t.replace("use_when:", "when:"), "Skill file reconcile.md: `use_when` is missing."),
    (lambda t: t.replace("layers: [base, master]", "layers: [gold]"), "`layers` must list one or more of base, master, mart"),
    (lambda t: t.replace("min_inputs: 2", "min_inputs: two"), "`min_inputs` must be a whole number, 1 or more"),
    (lambda t: t.replace("name: reconcile", "name: other"), "`name` must be the name of the file"),
    (lambda t: t.split("---", 2)[0] + "---" + t.split("---", 2)[1] + "---\n", "`body` is empty"),
    (lambda t: t.replace("gives:", "gives: none\nwas:"), "`gives` must be a list of sentences"),
    (lambda t: t.replace("title: Reconcile two sources", "title: [Reconcile"), "cannot be read"),
])
def test_a_skill_file_with_a_wrong_field_is_named(tmp_path, monkeypatch, change, message):
    shutil.copy(model_agent.SKILLS_DIR / "reconcile.md", tmp_path / "reconcile.md")
    path = tmp_path / "reconcile.md"
    path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")
    monkeypatch.setattr(model_agent, "SKILLS_DIR", tmp_path)
    with pytest.raises(model_agent.SkillFileError, match=message):
        model_agent.list_skills()


def test_the_api_names_a_skill_file_with_a_wrong_field(settings, tmp_path, monkeypatch):
    skills = tmp_path / "skills"
    skills.mkdir()
    text = (model_agent.SKILLS_DIR / "reconcile.md").read_text(encoding="utf-8")
    (skills / "reconcile.md").write_text(text.replace("needs:", "need:"), encoding="utf-8")
    monkeypatch.setattr(model_agent, "SKILLS_DIR", skills)
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    reply = client.get("/api/model-skills")
    assert reply.status_code == 422
    assert reply.json()["detail"] == "Skill file reconcile.md: `needs` is missing."


def test_the_prompt_fingerprint_follows_what_the_model_is_told_only(tmp_path, monkeypatch):
    from prism.core import evals

    before = evals.prompt_fingerprints()["model_build"]
    skills = tmp_path / "skills"
    shutil.copytree(model_agent.SKILLS_DIR, skills)
    monkeypatch.setattr(model_agent, "SKILLS_DIR", skills)
    path = skills / "reconcile.md"
    path.write_text(path.read_text(encoding="utf-8").replace("example: Compare", "example: Please compare"), encoding="utf-8")
    assert evals.prompt_fingerprints()["model_build"] == before  # a word on the page
    path.write_text(path.read_text(encoding="utf-8").replace("FULL OUTER JOIN", "LEFT JOIN"), encoding="utf-8")
    assert evals.prompt_fingerprints()["model_build"] != before  # a word for the model


# The agent and requests (A9, A10) ----------------------------------------------------------------

def test_the_model_is_told_the_instructions_of_the_chosen_skill(settings, monkeypatch):
    seen = {}

    def complete(_llm, system, messages, max_tokens=0):
        seen["system"] = system
        return ('{"requirements": ["One row per rejection or return."], "key": ["source_system", "row_key"], '
                '"sql": "SELECT \'rej\' AS source_system, rej.instruction_id AS row_key FROM rej UNION ALL '
                'SELECT \'ret\' AS source_system, ret.return_id AS row_key FROM ret"}')

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    out = model_agent.draft_model(settings, llm.LLMSettings(), D, "failed_payment", "base",
                                  [{"ref": "eft_rejection", "alias": "rej"}, {"ref": "eft_return", "alias": "ret"}],
                                  "stack_sources", "Put rejections and returns in one table.")
    system = seen["system"] if isinstance(seen["system"], str) else str(seen["system"])
    assert "Skill: Stack similar sources" in system and "never plain UNION" in system
    assert "use_when" not in system and "Several systems send" not in system  # the page's text is not sent
    assert out["drafter"] == "ai" and out["preview"]["ok"]
    assert out["spec"]["agent"]["skill"] == "stack_sources"


def test_a_request_spec_names_the_same_five_skills_as_before(settings, monkeypatch):
    seen = {}

    def complete(_llm, system, messages, max_tokens=0):
        seen["system"] = system if isinstance(system, str) else str(system)
        return '{"spec_markdown": "# Spec: x\\n", "concerns": []}'

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    req = {"id": "REQ-1", "domain": D, "layer": "base", "inputs": ["onetimetransaction"], "current": {"intent": "# Intent: x"},
           "messages": [], "title": "x"}
    try:
        request_agent.draft_spec(settings, llm.LLMSettings(), req)
    except Exception:  # the reply above is not a full spec; only the prompt matters here
        pass
    listed = [line.split(":")[0][2:] for line in seen["system"].split("Standards (skills):")[1].split("Catalog of")[0]
              .strip().splitlines()]
    assert listed == ["conform_and_join", "latest_record", "master_golden_record", "reconcile", "star_schema",
                      "data-standards"]


# SQL written the way each new skill says (A8) ----------------------------------------------------

TXN = {"ref": "onetimetransaction", "alias": "txn"}
PAN = {"ref": "paninfo", "alias": "pan"}
INS = {"ref": "eft_payment_instruction", "alias": "ins"}
RMT = {"ref": "eft_remittance", "alias": "rmt"}
REJ = {"ref": "eft_rejection", "alias": "rej"}
RET = {"ref": "eft_return", "alias": "ret"}
STA = {"ref": "eft_payment_status", "alias": "sta"}
BEN = {"ref": "eft_beneficiary", "alias": "ben"}

MONTHLY = """WITH monthly AS (
  SELECT CAST(DATE_TRUNC('month', txn.transaction_ts) AS DATE) AS period_start, txn.currency_code,
         SUM(txn.amount) AS total_amount, COUNT(*) AS transaction_count,
         CAST(SUM(txn.amount) / COUNT(*) AS DECIMAL(18, 2)) AS average_amount
  FROM txn GROUP BY 1, 2)"""

SKILL_SQL = {
    "clean_one_source": ("base", [TXN], ["transaction_id"], """
        SELECT txn.transaction_id, NULLIF(TRIM(txn.merchant_account), '') AS merchant_account,
               NULLIF(TRIM(txn.status), '') AS transaction_status, TRY_CAST(txn.amount AS DECIMAL(18, 2)) AS amount,
               txn.transaction_ts AS transaction_ts
        FROM txn"""),
    "header_with_lines": ("base", [RMT, INS], ["instruction_id", "line_number"], """
        SELECT rmt.instruction_id, rmt.line_number, rmt.document_ref, rmt.amount AS line_amount,
               ins.creditor_name AS instruction_creditor_name, ins.currency AS instruction_currency,
               ins.amount AS instruction_amount,
               SUM(rmt.amount) OVER (PARTITION BY rmt.instruction_id) AS lines_amount
        FROM rmt LEFT JOIN ins ON ins.instruction_id = rmt.instruction_id"""),
    "stack_sources": ("base", [REJ, RET], ["source_system", "row_key"], """
        SELECT 'eft_rejection' AS source_system, CAST(rej.instruction_id AS VARCHAR) AS row_key, rej.instruction_id,
               rej.reject_text AS reason, CAST(NULL AS DECIMAL(18, 2)) AS amount,
               CAST(rej.rejected_ts AS DATE) AS event_date
        FROM rej
        UNION ALL
        SELECT 'eft_return' AS source_system, CAST(ret.return_id AS VARCHAR) AS row_key, ret.instruction_id,
               ret.return_reason AS reason, CAST(ret.amount AS DECIMAL(18, 2)) AS amount, ret.return_date AS event_date
        FROM ret"""),
    "find_problem_rows": ("base", [TXN, PAN], ["transaction_id", "problem"], """
        SELECT txn.transaction_id, 'blank_merchant' AS problem, CAST(txn.merchant_account AS VARCHAR) AS problem_detail,
               txn.amount
        FROM txn WHERE NULLIF(TRIM(txn.merchant_account), '') IS NULL
        UNION ALL
        SELECT txn.transaction_id, 'amount_above_limit' AS problem, CAST(txn.amount AS VARCHAR) AS problem_detail,
               txn.amount
        FROM txn WHERE txn.amount > 4000
        UNION ALL
        SELECT txn.transaction_id, 'card_not_found' AS problem, CAST(txn.pan_id AS VARCHAR) AS problem_detail, txn.amount
        FROM txn LEFT JOIN pan ON pan.pan_id = txn.pan_id WHERE pan.pan_id IS NULL
        UNION ALL
        SELECT MIN(txn.transaction_id) AS transaction_id, 'currency_used_more_than_once' AS problem,
               txn.currency_code || ' in ' || CAST(COUNT(*) AS VARCHAR) || ' rows' AS problem_detail,
               SUM(txn.amount) AS amount
        FROM txn GROUP BY txn.currency_code HAVING COUNT(*) > 1"""),
    "transaction_master": ("master", [INS, STA, REJ, RET], ["instruction_id"], """
        WITH ids AS (
          SELECT ins.instruction_id FROM ins WHERE ins.instruction_id IS NOT NULL
          UNION SELECT sta.instruction_id FROM sta WHERE sta.instruction_id IS NOT NULL
          UNION SELECT rej.instruction_id FROM rej WHERE rej.instruction_id IS NOT NULL
          UNION SELECT ret.instruction_id FROM ret WHERE ret.instruction_id IS NOT NULL),
        instructed AS (SELECT ins.instruction_id, SUM(ins.amount) AS instructed_amount, COUNT(*) AS instructed_count
                       FROM ins GROUP BY 1),
        status AS (SELECT sta.instruction_id, MAX(sta.status_ts) AS status_ts FROM sta GROUP BY 1),
        rejected AS (SELECT rej.instruction_id, MAX(rej.rejected_ts) AS rejected_ts, COUNT(*) AS rejected_count
                     FROM rej GROUP BY 1),
        returned AS (SELECT ret.instruction_id, SUM(ret.amount) AS returned_amount, MAX(ret.return_date) AS returned_date
                     FROM ret GROUP BY 1)
        SELECT ids.instruction_id, instructed.instructed_amount, status.status_ts, rejected.rejected_ts,
               returned.returned_amount, returned.returned_date,
               CASE WHEN returned.instruction_id IS NOT NULL THEN 'returned'
                    WHEN rejected.instruction_id IS NOT NULL THEN 'rejected'
                    WHEN status.instruction_id IS NOT NULL THEN 'in_progress'
                    ELSE 'instructed' END AS current_status
        FROM ids
        LEFT JOIN instructed ON instructed.instruction_id = ids.instruction_id
        LEFT JOIN status ON status.instruction_id = ids.instruction_id
        LEFT JOIN rejected ON rejected.instruction_id = ids.instruction_id
        LEFT JOIN returned ON returned.instruction_id = ids.instruction_id"""),
    "find_duplicates": ("master", [BEN], ["beneficiary_id"], """
        WITH keyed AS (
          SELECT ben.beneficiary_id, ben.name, ben.iban,
                 UPPER(TRIM(ben.name)) || '|' || REPLACE(UPPER(TRIM(ben.iban)), ' ', '') AS match_key
          FROM ben),
        grouped AS (
          SELECT keyed.*, COALESCE(NULLIF(match_key, ''), '#' || CAST(beneficiary_id AS VARCHAR)) AS group_key
          FROM keyed)
        SELECT beneficiary_id, name, iban,
               FIRST_VALUE(beneficiary_id) OVER (PARTITION BY group_key ORDER BY beneficiary_id) AS group_id,
               CASE WHEN ROW_NUMBER() OVER (PARTITION BY group_key ORDER BY beneficiary_id) = 1 THEN 'Y' ELSE 'N' END
                 AS is_kept,
               COUNT(*) OVER (PARTITION BY group_key) AS group_size
        FROM grouped"""),
    "period_summary": ("mart", [TXN], ["period_start", "currency_code"], MONTHLY + """
        SELECT period_start, currency_code, total_amount, transaction_count, average_amount FROM monthly"""),
    "period_compare": ("mart", [TXN], ["period_start", "currency_code"], MONTHLY + """,
        compared AS (
          SELECT monthly.*, LAG(total_amount) OVER (PARTITION BY currency_code ORDER BY period_start) AS previous_total
          FROM monthly)
        SELECT period_start, currency_code, total_amount, previous_total,
               total_amount - previous_total AS change_amount,
               CASE WHEN previous_total IS NULL OR previous_total = 0 THEN NULL
                    ELSE CAST(ROUND((total_amount - previous_total) * 100 / previous_total, 2) AS DECIMAL(18, 2))
               END AS change_pct
        FROM compared"""),
    "running_total": ("mart", [TXN], ["period_start", "currency_code"], """
        WITH daily AS (
          SELECT CAST(DATE_TRUNC('day', txn.transaction_ts) AS DATE) AS period_start, txn.currency_code,
                 SUM(txn.amount) AS amount
          FROM txn GROUP BY 1, 2)
        SELECT period_start, currency_code, amount,
               SUM(amount) OVER (PARTITION BY currency_code, CAST(DATE_TRUNC('month', period_start) AS DATE)
                                 ORDER BY period_start ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total
        FROM daily"""),
    "top_in_group": ("mart", [TXN], ["currency_code", "rank_in_group"], """
        WITH totals AS (
          SELECT txn.currency_code, txn.merchant_account, SUM(txn.amount) AS total_amount FROM txn GROUP BY 1, 2),
        ranked AS (
          SELECT totals.*, ROW_NUMBER() OVER (PARTITION BY currency_code ORDER BY total_amount DESC, merchant_account)
                 AS rank_in_group
          FROM totals)
        SELECT currency_code, rank_in_group, merchant_account, total_amount FROM ranked WHERE rank_in_group <= 3"""),
    "report_table": ("mart", [TXN, PAN], ["transaction_id"], """
        SELECT txn.transaction_id, txn.merchant_account, txn.pan_id, pan.card_scheme, pan.issuer_country, txn.amount,
               CAST(DATE_TRUNC('month', txn.transaction_ts) AS DATE) AS transaction_month
        FROM txn LEFT JOIN pan ON pan.pan_id = txn.pan_id"""),
}


def test_every_new_skill_has_sql_that_is_tried():
    old = {"conform_and_join", "latest_record", "reconcile", "master_golden_record", "star_schema"}
    assert set(SKILL_SQL) == {s["name"] for s in model_agent.list_skills()} - old


@pytest.mark.parametrize("name", sorted(SKILL_SQL))
def test_the_sql_of_each_skill_runs(settings, name):
    """One query for each new skill, written as the skill tells the model to write it, on the seeded sample rows.
    It must run on DuckDB, give rows with a key that has no blank and no repeat, and turn into Spark SQL text.
    Nothing here runs on Spark."""
    layer, inputs, key, sql = SKILL_SQL[name]
    skill = model_agent.get_skill(name)
    assert layer in skill["layers"] and len(inputs) >= skill["min_inputs"]
    spec = {"domain": D, "model": f"try_{name}", "layer": layer, "inputs": inputs, "key": key,
            "build": {"mode": "sql", "sql": sql}, "agent": {"skill": name}}
    out = modelling.preview(settings, D, spec)
    assert out["ok"], out.get("error")
    assert out["row_count"] > 0
    status = {t["name"]: t["status"] for t in out["tests"]}
    assert (status["key_unique"], status["key_not_null"]) == ("passed", "passed")
    types = {c["name"]: c["type"] for c in out["columns"]}
    for column in ("average_amount", "change_pct", "total_amount", "running_total", "amount", "line_amount"):
        assert "double" not in types.get(column, "").lower() and "float" not in types.get(column, "").lower(), column
    assert modelling.spark_sql(sql).strip().upper().startswith(("SELECT", "WITH"))


# Rows that the seeded sample does not have: blanks and repeats -----------------------------------

def told(name):
    return " ".join(model_agent.get_skill(name)["instructions"].split())


def test_rows_with_a_blank_match_key_are_not_one_group():
    """A window puts all blank keys in one partition. The skill names the way around it, and this is that way."""
    assert "group_key = COALESCE(NULLIF(match_key, ''), '#' || CAST(<id> AS VARCHAR))" in told("find_duplicates")
    assert "never partition by match_key alone" in told("find_duplicates")
    rows = duckdb.sql("""
        WITH ben(id, match_key) AS (VALUES (1, 'ACME|X1'), (2, 'ACME|X1'), (3, NULL), (4, NULL), (5, ''), (6, '')),
        grouped AS (SELECT *, COALESCE(NULLIF(match_key, ''), '#' || CAST(id AS VARCHAR)) AS group_key FROM ben)
        SELECT id, FIRST_VALUE(id) OVER (PARTITION BY group_key ORDER BY id) AS group_id,
               CASE WHEN ROW_NUMBER() OVER (PARTITION BY group_key ORDER BY id) = 1 THEN 'Y' ELSE 'N' END AS is_kept,
               COUNT(*) OVER (PARTITION BY group_key) AS group_size
        FROM grouped ORDER BY id""").fetchall()
    assert rows == [(1, 1, "Y", 2), (2, 1, "N", 2), (3, 3, "Y", 1), (4, 4, "Y", 1), (5, 5, "Y", 1), (6, 6, "Y", 1)]


def test_a_value_that_comes_twice_is_one_problem_row():
    """One row per row would repeat the key of the problem table."""
    assert "GROUP BY the value HAVING COUNT(*) > 1" in told("find_problem_rows")
    rows = duckdb.sql("""
        WITH txn(id, ref) AS (VALUES (1, 'A'), (2, 'A'), (3, 'B'), (4, 'A'))
        SELECT MIN(id) AS id, 'reference_used_more_than_once' AS problem,
               ref || ' in ' || CAST(COUNT(*) AS VARCHAR) || ' rows' AS problem_detail
        FROM txn GROUP BY ref HAVING COUNT(*) > 1""").fetchall()
    assert rows == [(1, "reference_used_more_than_once", "A in 3 rows")]


def test_a_share_or_an_average_is_cast_to_a_decimal():
    """DuckDB gives a double for a division of decimals and Spark a decimal, so the skills ask for the CAST."""
    assert "AS DECIMAL(18, 2)) END" in told("period_compare") and "Always write that CAST" in told("period_compare")
    assert "CAST the result to the DECIMAL type of the amount" in told("period_summary")
    plain, cast = duckdb.sql("""
        SELECT typeof(SUM(a) / COUNT(*)), typeof(CAST(ROUND((SUM(a) - 1) * 100 / SUM(a), 2) AS DECIMAL(18, 2)))
        FROM (VALUES (CAST(10.50 AS DECIMAL(18, 2)))) t(a)""").fetchall()[0]
    assert plain == "DOUBLE" and cast == "DECIMAL(18,2)"


def test_a_blank_id_gives_no_transaction_row():
    assert "WHERE <id> IS NOT NULL" in told("transaction_master")
    assert "Take every key column from the lines input" in told("header_with_lines")


def test_new_skills_leave_codes_and_keys_to_the_settings_of_the_model():
    """A code list compares codes as the source sends them (D218), and a link works a key out again (D216)."""
    assert "Keep codes in the case the source sends them" in told("clean_one_source")
    assert "Leave the key columns exactly as they are" in told("clean_one_source")
    assert "never from a CASE that lists the codes" in told("report_table")
    assert "an alias is not a system name" in told("stack_sources")
