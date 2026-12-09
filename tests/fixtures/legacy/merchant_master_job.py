# A made-up legacy master job, in the shape of a long hand-written Glue script (synthetic, for tests).
import sys
from datetime import datetime

from awsglue.context import GlueContext
from pyspark.context import SparkContext
from pyspark.sql import SparkSession

ACCOUNT_ID = "000000000000"
WAREHOUSE = "s3://example-warehouse/iceberg/"
REGION = "us-east-1"

spark = SparkSession.builder.appName("merchant_master").getOrCreate()
spark.conf.set("spark.sql.catalog.glue_catalog.warehouse", WAREHOUSE)
glue = GlueContext(SparkContext.getOrCreate())

# Latest version of every transaction
latest = spark.sql("""
    SELECT * FROM (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY transaction_id ORDER BY updated_at DESC) AS rn
        FROM prod_db.onetimetransaction
        WHERE status <> 'void'
    ) WHERE rn = 1
""")
latest.createOrReplaceTempView("latest_txn")

cards_sql = """
    SELECT t.merchant_account, t.transaction_id, t.amount, t.status, p.card_scheme
    FROM latest_txn t
    LEFT JOIN prod_db.paninfo p ON CAST(t.pan_id AS INT) = CAST(p.pan_id AS INT)
    -- AND p.is_active = true
"""
spark.sql(cards_sql).dropDuplicates().createOrReplaceTempView("txn_card")

spark.sql("""
    SELECT merchant_account, COUNT(*) AS transactions, SUM(amount) AS total_amount,
           CONCAT_WS(',', COLLECT_SET(card_scheme)) AS card_schemes
    FROM txn_card
    GROUP BY merchant_account
""").createOrReplaceTempView("merchant_totals")

final = spark.sql("""
    SELECT m.*, md5(concat_ws('|', m.merchant_account, m.transactions, m.total_amount)) AS row_hash,
           from_utc_timestamp(current_timestamp(), 'Europe/London') AS insert_ts, 'N' AS processed_flag
    FROM merchant_totals m
    LEFT ANTI JOIN prod_db.merchant_master x ON x.row_hash = md5(concat_ws('|', m.merchant_account, m.transactions, m.total_amount))
""")
final.createOrReplaceTempView("new_rows")

if final.count() > 0:
    if spark.catalog.tableExists("prod_db.merchant_master"):
        spark.sql("""
            MERGE INTO prod_db.merchant_master t USING new_rows s
            ON TRIM(t.merchant_account) = TRIM(s.merchant_account)
            WHEN MATCHED THEN UPDATE SET *
            WHEN NOT MATCHED THEN INSERT *
        """)
    else:
        spark.sql("CREATE TABLE prod_db.merchant_master USING iceberg AS SELECT * FROM new_rows")

spark.sql("UPDATE prod_db.onetimetransaction SET processed_flag = 'Y' WHERE processed_flag = 'N'")
spark.sql(f"INSERT INTO prod_db.job_audit_log VALUES ('merchant_master', '{datetime.utcnow()}', 'SUCCESS')")
