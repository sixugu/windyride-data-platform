"""
WindyRide - Assignment 3, Part 2b: run sql/04_optimization.sql on RDS and save every
EXPLAIN ANALYZE plan to explain/<n>.txt so the exact numbers can be quoted in the report.

    export WR_HOST=<your-rds-endpoint>
    python run_explain.py            # asks for the password
"""
import os
import re
from getpass import getpass
from pathlib import Path

import pymysql

sql = re.sub(r"--[^\n]*", "", Path("sql/04_optimization.sql").read_text())
stmts = [s.strip() for s in sql.split(";") if s.strip()]
out = Path("explain")
out.mkdir(exist_ok=True)

con = pymysql.connect(host=os.environ["WR_HOST"], user=os.environ.get("WR_USER", "admin"),
                      password=os.environ.get("WR_PASS") or getpass("RDS master password: "),
                      database="windyride_dw")
n = 0
with con.cursor() as cur:
    for s in stmts:
        cur.execute(s)
        if s.upper().startswith("EXPLAIN"):
            n += 1
            plan = "\n".join(r[0] for r in cur.fetchall())
            (out / f"explain_{n}.txt").write_text(s + "\n\n" + plan + "\n")
            first = plan.splitlines()[0]
            print(f"explain_{n}.txt  {first[:110]}")
        else:
            cur.fetchall()
con.commit()
print("saved", n, "plans to explain/")
