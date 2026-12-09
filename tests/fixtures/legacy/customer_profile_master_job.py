##########################################################################################################
# SCRIPT         : customer-profile-master.py
# PURPOSE        : Primary customer details per account: associate count, tenure, service usage in the
#                  current term, orders, support interactions, auto / home / life policies.
#
# INPUT TABLES   : customer_master.customer_party_master
#                  customer_master.customer_history_master
#                  service_master.service_usage_master
#                  orders_master.order_master
#                  support_master.support_interaction_master
#                  policy_master.policy_term_master
#                  policy_master.life_policy_master
#
# OUTPUT TABLES  : customer_master.customer_profile_master
#
# PROCESS        :
#   1) selects the latest term row per customer from the party master that is not processed yet
#   2) checks if the target table exists. if not, it is created. else, changed records are merged
#   3) party master is updated with daily_processed_ind = 'Y'
#   4) audit table (customer_master.customer_master_audit_table) is updated with the run details
#
#========================================================================================================
# DATE          BY              MODIFICATION LOG
# ----------    -----------     -------------------------------------------------------------------------
# 2026-12-09    data team       Initial version (synthetic example for PRISM's Import existing job)
#========================================================================================================
##########################################################################################################

import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from awsglue.context import GlueContext
from awsglue.job import Job
from awsglue.utils import getResolvedOptions
from pyspark.sql import SparkSession, SQLContext
from pyspark.sql.functions import col, current_timestamp, expr, from_utc_timestamp, lit, to_date

######### Getting values passed AS run-time arguments
args = getResolvedOptions(sys.argv, ["JOB_NAME", "warehouse_uri", "local_timezone", "catalog_type"])
job_name = args["JOB_NAME"]
warehouse_uri = args["warehouse_uri"]          # s3://<bucket>/warehouse/
local_timezone = args["local_timezone"]        # audit columns are written in this time zone
catalog_type = args["catalog_type"]            # glue in AWS
target_database = "customer_master"
target_table = "customer_profile_master"
target_location = f"{warehouse_uri.rstrip('/')}/{target_database}/{target_table}"

########## VARIABLES ##########
target_table_full_name = f"glue_catalog.{target_database}.{target_table}"
audit_table_full_name = f"glue_catalog.{target_database}.customer_master_audit_table"

########## SOURCE TABLES ##########
customer_party_master = "glue_catalog.customer_master.customer_party_master"
customer_history_master = "glue_catalog.customer_master.customer_history_master"
service_usage_master = "glue_catalog.service_master.service_usage_master"
order_master = "glue_catalog.orders_master.order_master"
support_interaction_master = "glue_catalog.support_master.support_interaction_master"
policy_term_master = "glue_catalog.policy_master.policy_term_master"
life_policy_master = "glue_catalog.policy_master.life_policy_master"

target_file_size = 512 * 1024 * 1024
min_file_size = str(int(target_file_size * 0.75))
snapshot_age = str(30 * 24 * 60 * 60 * 1000)
target_file_size = str(target_file_size)
###########################################################

spark = (SparkSession.builder
    # Iceberg extension
    .config("spark.sql.extensions", "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions")
    .config("spark.sql.iceberg.handle-timestamp-without-timezone", "true")

    # Named Iceberg catalog for the Iceberg tables
    .config("spark.sql.catalog.glue_catalog", "org.apache.iceberg.spark.SparkCatalog")
    .config("spark.sql.catalog.glue_catalog.type", catalog_type)
    .config("spark.sql.catalog.glue_catalog.warehouse", warehouse_uri)

    # Change max connections pool for S3 requests to prevent "Timeout waiting for connection from pool"
    .config("spark.sql.catalog.glue_catalog.http-client.apache.max-connections", "3000")
    .getOrCreate()
)

glueContext = GlueContext(spark.sparkContext)
sqlContext = SQLContext(spark.sparkContext)
job = Job(glueContext)
job.init(args["JOB_NAME"], args)
logger = glueContext.get_logger()

#########################################################################################
## Function definitions
#########################################################################################

## Fn: Check if the given table exists in the given database
def check_table_exist(db_name, table_name):
    try:
        table_exist = False
        table_list = [r.tableName for r in spark.sql(f"SHOW TABLES IN glue_catalog.{db_name}").collect()]

        if table_name in table_list:
            table_exist = True

        return table_exist

    except Exception as e:
        raise e


## Fn: Getting the source data
def get_source_data():
    """ Getting the source data """
    try:
        print(f"\n\n >> >> ***Starting to execute the job: [{job_name}]***")

        # Latest term row per customer, with the current term's activity
        df_source = spark.sql(f"""
        SELECT DISTINCT
             cpm.account_region_code
            ,cpm.account_number
            ,cpm.role_code
            ,cpm.customer_id
            ,cpm.card_number
            ,cpm.current_term_effective_date
            ,cpm.current_term_expiration_date
            ,cpm.join_year
            ,cpm.payment_plan
            ,cpm.auto_pay_indicator
            ,ch.active_accounts
            ,COALESCE(svc.counted_calls, 0) AS term_counted_calls
            ,COALESCE(ord.bookings_current_term, 0) AS bookings_current_term
            ,COALESCE(sup.support_interaction_count, 0) AS support_interaction_count
            ,CASE
                WHEN apol.policy_number_full IS NOT NULL AND UPPER(apol.line_of_business) LIKE '%AUTO%' THEN apol.policy_status_description
                ELSE NULL
            END AS auto_policy_status
            ,CASE
                WHEN apol.policy_number_full IS NOT NULL AND UPPER(apol.line_of_business) LIKE '%AUTO%' THEN apol.policy_number_full
                ELSE NULL
            END AS auto_policy_number
            ,CASE
                WHEN hpol.policy_number_full IS NOT NULL AND UPPER(hpol.line_of_business) LIKE '%HOME%' THEN hpol.policy_status_description
                ELSE NULL
            END AS home_policy_status
            ,CASE
                WHEN hpol.policy_number_full IS NOT NULL AND UPPER(hpol.line_of_business) LIKE '%HOME%' THEN hpol.policy_number_full
                ELSE NULL
            END AS home_policy_number
            ,CASE
                WHEN life.policy_number IS NOT NULL THEN UPPER(life.contract_status)
                ELSE NULL
            END AS life_policy_status
            ,CASE
                WHEN life.policy_number IS NOT NULL THEN life.policy_number
                ELSE NULL
            END AS life_policy_number
        FROM
        (
            SELECT
                *,
                row_number() over(partition by account_region_code, account_number, role_code, customer_id
                    order by current_term_expiration_date desc) AS rn
            FROM {customer_party_master}
            WHERE latest_key_indicator = 'Y'
            -- AND daily_processed_ind = 'N'
        ) cpm

        LEFT JOIN
        (
            SELECT DISTINCT customer_id, active_accounts
            FROM {customer_history_master}
        ) ch
        ON CAST(ch.customer_id AS INT) = CAST(cpm.customer_id AS INT)

        LEFT JOIN
        (
            SELECT
                customer_id,
                account_number,
                role_code,
                account_region_code,
                SUM(service_appointment_count) AS counted_calls,
                MIN(service_order_date) AS first_service_date,
                MAX(service_order_date) AS last_service_date
            FROM {service_usage_master}
            WHERE not_count_reason_description = 'COUNTED'
            GROUP BY customer_id, account_number, role_code, account_region_code
        ) svc
        ON svc.customer_id = CAST(cpm.customer_id AS DECIMAL(18,0))
        AND svc.account_region_code = cpm.account_region_code
        AND CAST(svc.account_number AS INT) = CAST(cpm.account_number AS INT)
        AND svc.role_code = cpm.role_code
        AND CAST(svc.last_service_date AS DATE) BETWEEN cpm.current_term_effective_date AND cpm.current_term_expiration_date

        LEFT JOIN
        (
            SELECT
                customer_id,
                account_number,
                SUM(valid_booking_count) AS bookings_current_term,
                MAX(first_booking_invoice_date) AS last_booking_date
            FROM {order_master}
            GROUP BY customer_id, account_number
        ) ord
        ON ord.customer_id = cpm.customer_id
        AND CAST(ord.account_number AS INT) = CAST(cpm.account_number AS INT)

        LEFT JOIN
        (
            SELECT
                sup.region_code,
                sup.account_number,
                sup.role_code,
                sup.customer_id,
                COUNT(sup.interaction_date) AS support_interaction_count
            FROM {support_interaction_master} sup
            JOIN {customer_party_master} p
              ON p.customer_id = sup.customer_id
             AND p.latest_key_indicator = 'Y'
             AND sup.interaction_date BETWEEN p.current_term_effective_date AND p.current_term_expiration_date
            GROUP BY sup.region_code, sup.account_number, sup.role_code, sup.customer_id
        ) sup
        ON sup.customer_id = cpm.customer_id
        AND TRIM(sup.account_number) = TRIM(cpm.account_number)

        LEFT JOIN
        (
            SELECT customer_id, MAX(policy_number_full) AS policy_number_full, MAX(line_of_business) AS line_of_business,
                   MAX(policy_status_description) AS policy_status_description
            FROM {policy_term_master}
            WHERE policy_status_description = 'ACTIVE' AND UPPER(line_of_business) LIKE '%AUTO%'
            GROUP BY customer_id
        ) apol
        ON apol.customer_id = cpm.customer_id

        LEFT JOIN
        (
            SELECT customer_id, MAX(policy_number_full) AS policy_number_full, MAX(line_of_business) AS line_of_business,
                   MAX(policy_status_description) AS policy_status_description
            FROM {policy_term_master}
            WHERE policy_status_description = 'ACTIVE' AND UPPER(line_of_business) LIKE '%HOME%'
            GROUP BY customer_id
        ) hpol
        ON hpol.customer_id = cpm.customer_id

        LEFT JOIN {life_policy_master} life
        ON life.customer_id = cpm.customer_id

        WHERE cpm.rn = 1
        """)

        df_source.createOrReplaceTempView("customer_term_activity")
        print(f"\n >> customer_term_activity rows: {df_source.count()}")
        return df_source

    except Exception as e:
        print(f"An error occurred: {str(e)}")
        raise e


## Fn: Aggregates per account (all members of an account)
def get_account_aggregates():
    try:
        df_aggr = spark.sql("""
        SELECT
             account_region_code
            ,account_number
            ,SUM(CASE WHEN role_code = 'A' THEN 1 ELSE 0 END) AS associate_count
            ,SUM(term_counted_calls) AS all_members_term_counted_calls
            ,COUNT(DISTINCT auto_policy_number) AS all_members_active_auto_policies
            ,COUNT(DISTINCT home_policy_number) AS all_members_active_home_policies
            ,COUNT(DISTINCT life_policy_number) AS all_members_active_life_policies
        FROM customer_term_activity
        GROUP BY account_region_code, account_number
        """)
        df_aggr.createOrReplaceTempView("account_aggregates")
        return df_aggr

    except Exception as e:
        print(f"An error occurred: {str(e)}")
        raise e


## Fn: Build the final record per account (primary customer) and load the target
def load_target(job_start_local):
    try:
        df_final = spark.sql("""
        SELECT
             p.account_region_code
            ,p.account_number
            ,p.customer_id AS primary_customer_id
            ,p.card_number AS primary_card_number
            ,p.current_term_effective_date
            ,p.current_term_expiration_date
            ,p.join_year
            ,YEAR(CURRENT_DATE()) - p.join_year AS tenure_years
            ,p.payment_plan
            ,p.auto_pay_indicator
            ,p.active_accounts AS primary_active_accounts
            ,a.associate_count
            ,p.term_counted_calls AS primary_term_counted_calls
            ,a.all_members_term_counted_calls
            ,p.bookings_current_term AS primary_bookings_current_term
            ,p.support_interaction_count AS primary_support_interaction_count
            ,p.auto_policy_status AS primary_auto_policy_status
            ,p.auto_policy_number AS primary_auto_policy_number
            ,a.all_members_active_auto_policies
            ,p.home_policy_status AS primary_home_policy_status
            ,p.home_policy_number AS primary_home_policy_number
            ,a.all_members_active_home_policies
            ,p.life_policy_status AS primary_life_policy_status
            ,p.life_policy_number AS primary_life_policy_number
            ,a.all_members_active_life_policies
        FROM customer_term_activity p
        JOIN account_aggregates a
          ON a.account_region_code = p.account_region_code
         AND a.account_number = p.account_number
        WHERE p.role_code = 'P'
        """)
        # safety net: one row per account
        df_final = df_final.dropDuplicates(["account_region_code", "account_number"])

        # ######### Create a Hash Key
        columns_list = df_final.columns
        print(f"columns_list: {columns_list}")
        columns_str = ','.join([c for c in columns_list])
        hash_key_expr = """ md5(concat_ws(',', {0}))""".format(columns_str)
        df_final_master = df_final.withColumn("hash_key", expr(hash_key_expr))

        table_exists = check_table_exist(target_database, target_table)

        if table_exists:
            ## Retrieve the hash codes
            target_query = f"""SELECT hash_key FROM {target_table_full_name} """
            df_tgt = spark.sql(target_query)

            df_final_insert = df_final_master.join(df_tgt, df_final_master["hash_key"] == df_tgt["hash_key"], "left_anti")
        else:
            df_final_insert = df_final_master

        # audit columns in local time
        df_final_insert = (df_final_insert
            .withColumn("created_ts", from_utc_timestamp(current_timestamp(), local_timezone))
            .withColumn("updated_ts", from_utc_timestamp(current_timestamp(), local_timezone))
            .withColumn("etl_business_date", to_date(lit(job_start_local.strftime("%Y-%m-%d"))))
            .withColumn("job_name", lit(job_name)))

        insert_count = df_final_insert.count()
        print(f"\n >> rows to load: {insert_count}")
        if insert_count == 0:
            print("\n >> nothing changed, target not touched")
            return 0

        df_final_insert.createOrReplaceTempView("final_customer_profile")

        if table_exists:
            print("\nTarget table exists")
            update_cols = [c for c in df_final_insert.columns
                           if c not in ("account_region_code", "account_number", "created_ts")]
            set_clause = ",\n                ".join([f"tgt.{c} = src.{c}" for c in update_cols])
            merge_query1 = f"""
            MERGE INTO {target_table_full_name} tgt
            USING final_customer_profile src
            ON tgt.account_region_code = src.account_region_code
            AND TRIM(tgt.account_number) = TRIM(src.account_number)
            WHEN MATCHED THEN UPDATE SET
                {set_clause}
            WHEN NOT MATCHED THEN INSERT *
            """
            print(f"\nmerge_query: {merge_query1}")

            spark.sql(merge_query1)
            print('\n >> execute merge query -- OK')

        else:
            print("\nTarget table does not exist")

            ## Create new table
            create_query = f"""
                CREATE TABLE {target_table_full_name}
                USING ICEBERG TBLPROPERTIES (
                "format-version"="2",
                'write.target-file-size-bytes' = '{target_file_size}',
                'write.min-file-size-bytes' = '{min_file_size}',
                'write.merge.mode' = 'merge-on-read',
                'history.expire.max-snapshot-age-ms' = '{snapshot_age}'
                )
                LOCATION '{target_location}'
                PARTITIONED BY (account_region_code)
                AS SELECT * FROM final_customer_profile
                """
            print(f"\ncreate_query: {create_query}")

            spark.sql(create_query)
            print('\n >> execute create_query -- OK')

        return insert_count

    except Exception as e:
        print(f"An error occurred: {str(e)}")
        raise e


## Fn: Mark the source rows as processed
def update_processed_flag():
    try:
        spark.sql(f"""
        UPDATE {customer_party_master}
        SET daily_processed_ind = 'Y'
        WHERE latest_key_indicator = 'Y' AND daily_processed_ind = 'N'
        """)
        print('\n >> processed flag updated -- OK')
    except Exception as e:
        print(f"An error occurred: {str(e)}")
        raise e


## Fn: Write the audit record
def write_audit(status, row_count, start_ts, end_ts, message=""):
    spark.sql(f"""
    CREATE TABLE IF NOT EXISTS {audit_table_full_name} (
        job_name STRING, target_table STRING, status STRING, row_count BIGINT,
        start_ts TIMESTAMP, end_ts TIMESTAMP, message STRING)
    USING ICEBERG
    """)
    safe_message = message.replace("'", "''")[:1000]
    spark.sql(f"""
    INSERT INTO {audit_table_full_name} VALUES
    ('{job_name}', '{target_table_full_name}', '{status}', {row_count},
     TIMESTAMP '{start_ts:%Y-%m-%d %H:%M:%S}', TIMESTAMP '{end_ts:%Y-%m-%d %H:%M:%S}', '{safe_message}')
    """)


#########################################################################################
## Start Execution
#########################################################################################
job_start_local = datetime.now(ZoneInfo(local_timezone)).replace(tzinfo=None)
try:
    get_source_data()
    get_account_aggregates()
    loaded = load_target(job_start_local)
    if loaded > 0:
        update_processed_flag()
    job_end_local = datetime.now(ZoneInfo(local_timezone)).replace(tzinfo=None)
    write_audit("SUCCEEDED", loaded, job_start_local, job_end_local)
    print(f"\n >> >> ***Job [{job_name}] completed: {loaded} rows loaded***")
except Exception as e:
    job_end_local = datetime.now(ZoneInfo(local_timezone)).replace(tzinfo=None)
    write_audit("FAILED", 0, job_start_local, job_end_local, str(e))
    raise e

job.commit()
