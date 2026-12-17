#!/usr/bin/env bash
# Install the two open-source database MCP servers used for comparison, and give each
# a read-only copy of the same data in a format it can open. Everything goes in competitors/.
# Needs Node.js 22.5+ (for DBHub) and uv.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p competitors/dbhub
(cd competitors/dbhub && npm init -y >/dev/null && npm install @bytebase/dbhub@2.2.0)
uv venv -q --python 3.12 competitors/mduck-venv
uv pip install -q --python competitors/mduck-venv/bin/python mcp-server-motherduck==1.1.1
.venv/bin/python -m eval.make_competitor_data
competitors/mduck-venv/bin/python -c "
import duckdb; c = duckdb.connect('competitors/erpilot-v15.duckdb')
c.execute(\"IMPORT DATABASE 'competitors/export'\"); c.close()"
chmod 444 competitors/erpilot.sqlite competitors/erpilot-v15.duckdb
cat > competitors/dbhub.toml <<TOML
[[sources]]
id = "erp"
dsn = "sqlite://$PWD/competitors/erpilot.sqlite"

[[tools]]
name = "execute_sql"
source = "erp"
readonly = true

[[tools]]
name = "search_objects"
source = "erp"
TOML
echo "done: python -m eval.run_agent --tools dbhub | motherduck"
