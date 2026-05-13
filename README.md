<div align="center">

# 🗄️ DE Scripts — AutoCopy

**Automated Redshift DDL Extraction & GitHub Sync**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)
[![Amazon Redshift](https://img.shields.io/badge/Amazon%20Redshift-8C4FFF?logo=amazonredshift&logoColor=white)](https://aws.amazon.com/redshift/)
[![License: Internal](https://img.shields.io/badge/license-internal-lightgrey)]()

*Extract tables, views, functions & stored procedures from Redshift — in parallel — and optionally push to GitHub.*

---

</div>

## ✨ Features

| | Feature | Details |
|---|---|---|
| ⚡ | **Parallel extraction** | 4 concurrent workers by default — configurable via `--workers` |
| 🏗️ | **All DDL types** | Tables, Views, Functions, Stored Procedures |
| 🌍 | **Multi-environment** | DEV / PREPROD / PROD with `.env` credentials |
| 📂 | **Organized output** | Mirrors Redshift's schema hierarchy on disk |
| 🔀 | **GitHub push** | Auto-commit & push extracted scripts |
| 🛡️ | **Resilient** | Autocommit mode, graceful fallbacks for older Redshift versions |
| 🚀 | **DDL Execution** | Run DDL from inline SQL, files, or folders on any instance |
| 🔄 | **Cross-Instance Deploy** | Export from one env and deploy to another (PROD → PREPROD, etc.) |
| 🧪 | **Dry-Run Mode** | Preview what would be deployed without executing |

---

## 🚀 Quick Start (Setup + Run)

### 1) Create environment and install dependencies

#### macOS

```bash
cd 1-DE_Scripts-AutoCopy
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

#### Windows

```cmd
cd 1-DE_Scripts-AutoCopy
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

### 2) Add credentials

```bash
cp .env.example .env
```

Update `.env` with your user/password for each environment you need.

```dotenv
# Development
DEV_JDBC_URL=jdbc:redshift://localhost:54391/ib-dl-it
DEV_USER=<your-dev-user>
DEV_PASSWORD=<your-dev-password>
DEV_SCHEMA=public
DEV_DATABASES=AUTO

# Pre-Production
PREPROD_JDBC_URL=jdbc:redshift://localhost:54392/ib-dl-it
PREPROD_USER=<your-preprod-user>
PREPROD_PASSWORD=<your-preprod-password>
PREPROD_SCHEMA=public
PREPROD_DATABASES=AUTO

# Production
PROD_JDBC_URL=jdbc:redshift://localhost:54393/ib-dl-it
PROD_USER=<your-prod-user>
PROD_PASSWORD=<your-prod-password>
PROD_SCHEMA=public
PROD_DATABASES=AUTO
```

Required keys for each environment:
- `{ENV}_JDBC_URL`
- `{ENV}_USER`
- `{ENV}_PASSWORD`

### 3) Start SSM tunnel (example for DEV)

```bash
aws sso login --sso-session infoblox
aws ssm --profile data-analyst-dev --region us-east-1 start-session \
  --target <instance-id> \
  --document-name AWS-StartPortForwardingSession \
  --parameters portNumber=54391,localPortNumber=54391
```

### 4) Verify connection (run this first)

```bash
python3 check_connection.py DEV
```

### 5) Run extraction

```bash
# Run against DEV
python3 main.py --env DEV extract

# Optional: sequential mode for easier debugging
python3 main.py --env DEV extract --workers 1
```

## ⚙️ Configuration

Edit `config.yaml`:

```yaml
environments:
  DEV:
    connection_name: ib-dl-salesforce-dev
  PREPROD:
    connection_name: ib-dl-it-preprod
  PROD:
    connection_name: ib-dl-salesforce-prod

default_env: PREPROD

output:
  root_dir: "preprod_output"

extraction:
  max_workers: 4

execution:
  # statements:
  #   - "CREATE SCHEMA IF NOT EXISTS staging;"
  # files:
  #   - "ddl_scripts/001_create_tables.sql"
  # folders:
  #   - "ddl_scripts/migrations/"

deploy:
  default_source: PROD
  default_target: PREPROD
  save_extracted: true
  output_dir: "deploy_output"
  # dry_run: true

git:
  enabled: false

filters:
  include_schemas: []
  exclude_schemas:
    - pg_internal
  include_object_types:
    - tables
    - views
    - functions
    - procedures
```

### Database Discovery

Set `{ENV}_DATABASES` in `.env` to control which databases are extracted:

| `.env` setting | Behavior |
|---|---|
| `PREPROD_DATABASES=AUTO` | Auto-discover all databases (native + external) from the instance |
| `PREPROD_DATABASES=ib-dl-it,dev,revops` | Extract only the listed databases |
| *(omit the variable)* | Use only the database from `PREPROD_JDBC_URL` |

Example:

```bash
PREPROD_JDBC_URL=jdbc:redshift://localhost:54392/ib-dl-it
PREPROD_USER=<user>
PREPROD_PASSWORD=<password>
PREPROD_DATABASES=AUTO
```

## 📋 Commands

### Extract DDL

```bash
# Extract DDL from default environment (PREPROD)
python main.py extract

# Extract from a specific environment
python main.py --env DEV extract
python main.py --env PROD extract

# Extract a specific database
python main.py extract --database ib-dl-it

# Extract a specific schema
python main.py extract --schema edw_star

# Control parallelism (default: 4 workers)
python main.py extract --workers 8        # faster with more connections
python main.py extract --workers 1        # sequential mode
```

### Execute DDL

```bash
# Execute inline SQL on the configured instance
python main.py execute --sql "CREATE SCHEMA IF NOT EXISTS staging;"

# Execute multiple inline statements
python main.py execute --sql "CREATE TABLE staging.users (id INT, name VARCHAR(100));" \
                       --sql "CREATE TABLE staging.orders (id INT, user_id INT);"

# Execute a .sql file
python main.py execute --file ddl_scripts/create_tables.sql

# Execute all .sql files in a folder (recursive)
python main.py execute --folder ./migrations/

# Combine: inline + file + folder
python main.py execute --sql "CREATE SCHEMA IF NOT EXISTS staging;" \
                       --file ddl_scripts/tables.sql \
                       --folder ddl_scripts/views/

# Execute on a specific environment
python main.py --env PROD execute --file production_hotfix.sql
```

### Deploy (Cross-Instance)

```bash
# Deploy from PROD to PREPROD (export DDL from PROD, execute on PREPROD)
python main.py deploy --source PROD --target PREPROD

# Deploy a specific schema only
python main.py deploy --source PROD --target PREPROD --schema edw_star

# Deploy a specific database
python main.py deploy --source PROD --target DEV --database ib-dl-it

# Dry-run: extract from source but do NOT execute on target
python main.py deploy --source PROD --target PREPROD --dry-run

# Save extracted DDLs to a folder (useful for review before deploy)
python main.py deploy --source PROD --target PREPROD --output-dir ./deploy_review/

# Full example: PROD → DEV, specific schema, with local backup
python main.py deploy --source PROD --target DEV --schema edw_asis \
                      --output-dir ./deploy_backup/ --dry-run
```

### Push to GitHub

```bash
# Push generated files to GitHub
python main.py push

# Extract then push in one step
python main.py extract-and-push
```

### General Options

```bash
# Custom config file
python main.py --config my_config.yaml extract

# Debug logging
python main.py --debug extract
```

## 🔍 Verify Connection

```bash
python check_connection.py PREPROD
python check_connection.py DEV
```

## 📁 Output Hierarchy

```
preprod_output/
  <connection_name>/
    native_databases/
      <database>/
        <schema>/
          Tables/
            <table_name>.sql
          Views/
            <view_name>.sql
          Functions/
            <function_name>.sql
          Stored procedures/
            <procedure_name>.sql
    external_databases/
      <database>/
        <schema>/
          Tables/
            <table_name>.sql
```

Example (with auto-discovery on `ib-dl-it-preprod`):

```
preprod_output/ib-dl-it-preprod/
  native_databases/
    dev/
    ib-dl-it/
      admin/
      bronze_fusion_otbi/
      bronze_salesforce/
      edw_arch/
      edw_asis/
      edw_audit/
      edw_intg/
      edw_norm/
      edw_recon/
      edw_revops/
      edw_stage/
      edw_star/
        Tables/
          dim_account.sql
        Views/
          rpt_churn_historical_bookings.sql
        Stored procedures/
          sp_account_load_param.sql
      int_enggfr/
      ods_sfdc/
      public_trash/
      renewals_lab/
    revops/
    sample_data_dev/
  external_databases/
    it_prod/
      edw_asis/
        Tables/
    poseidon_prod/
    revops_preprod_bk/
```

Each `.sql` file includes a header:

```sql
-- Auto-generated by 1-DE_Scripts-AutoCopy
-- Object Type: Table
-- Database: ib-dl-it
-- Schema: edw_asis
-- Object: customer
-- Generated At: 2026-04-28 12:00:00 UTC

CREATE TABLE "edw_asis"."customer" (
    ...
);
```

## 🔀 GitHub Push

When `git.enabled: true`:

1. Initializes a git repo if needed.
2. Adds the `origin` remote if missing.
3. Checks out (or creates) the configured branch.
4. Stages generated files.
5. Commits with: `Auto-copy Redshift DDL scripts - <timestamp>`.
6. Pushes (no force-push).
7. Skips if nothing changed.

## 📝 Logs

- Console output via Rich.
- File log: `logs/autocopy.log`
- Errors: `logs/error_report_<timestamp>.txt`

## 🛠️ Troubleshooting

| Problem | Fix |
|---|---|
| `Missing environment variables for 'DEV'` | Fill in `DEV_JDBC_URL`, `DEV_USER`, `DEV_PASSWORD` in `.env` |
| `Connection refused` | Start the SSM tunnel for the target environment |
| `password authentication failed` | Wrong password in `.env` — update it |
| `Configuration file not found` | Pass `--config path/to/config.yaml` |
| `git push failed` | Check repo URL and push access |
| `SHOW TABLE failed, using fallback` | Normal — falls back to catalog-based DDL |
| `column p.prokind does not exist` | Already handled — auto-detects older Redshift versions |
| `At least one of --sql, --file, or --folder is required` | Pass DDL input to `execute` command |
| `Deploy FAILED` statements | Check target schema permissions; run with `--dry-run` first |
| `File not found: ...` | Verify path in `--file` or `--folder` argument |

## 🏗️ Project Structure

```
main.py                CLI entry point
config.yaml            Environment and extraction settings
.env                   Credentials (not committed)
.env.example           Template for .env
check_connection.py    Quick connection verification
requirements.txt       Python dependencies
src/
  config_loader.py     YAML + .env loading, JDBC URL parsing
  redshift_client.py   Redshift connection wrapper
  ddl_extractor.py     DDL extraction with parallel workers
  ddl_executor.py      DDL execution (inline, files, folders)
  ddl_deployer.py      Cross-instance export & deploy
  file_writer.py       Write .sql files to output hierarchy
  git_manager.py       Git init / add / commit / push
  logger.py            Rich + file logging setup
  utils.py             Shared helpers
```

## ⚡ Performance

| Schema | Objects | Workers | Time |
|---|---|---|---|
| `edw_star` | 66 | 1 (sequential) | ~29s |
| `edw_star` | 66 | 4 | ~17s |
| `edw_asis` | 988 | 4 | ~2m 16s |

> Parallelism shines on large schemas. Each worker uses its own dedicated Redshift connection via the SSM tunnel.

---

<div align="center">

**Made by Krishna** · ✉️ [kkrishna@infoblox.com](mailto:kkrishna@infoblox.com)

<sub>Built with ❤️ by the Data Engineering team @ Infoblox</sub>
</div>
