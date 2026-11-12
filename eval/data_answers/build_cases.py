"""Writes eval/data_answers/cases.jsonl: the ground truth for signature challenge B (verified data answers).

Each case is a plain-English question about one sample database, the SQL a person wrote to answer it
(SQLite, run directly on the read-only sandbox copy, not through the sandbox's own translator), and the
result that SQL returns, stored with the case when it is frozen. Written by hand on 12 November 2026.
Two questions ask for data the databases do not hold; the right answer says so.

These are development cases: the tuner may read them. Held-out cases (Phase 5) must be written by
someone else.

Fields:
  expect         the gold result: columns and rows (at most 50 rows stored; row_count is the full count)
  ordered        the question asks for an order (top N, by year): rows are compared in order
  answer_values  what the answer text must state (numbers or names), checked after normalising numbers
  unanswerable   true when the right answer is that the data is not there
"""

import hashlib
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).with_name("cases.jsonl")
DBS = {"wideworldimporters": ROOT / "data/sandbox/wideworldimporters.db", "petclinic": ROOT / "data/sandbox/petclinic.db"}
Y2015 = "i.InvoiceDate >= '2015-01-01' AND i.InvoiceDate < '2016-01-01'"

CASES = [
    {"id": "B01", "system": "wideworldimporters", "question": "How many customers does Wide World Importers have?",
     "sql": "SELECT COUNT(*) AS customers FROM Customers", "answer_from": [(0, 0)]},
    {"id": "B02", "system": "wideworldimporters", "question": "How many orders were placed in 2015?",
     "sql": "SELECT COUNT(*) AS orders FROM Orders WHERE OrderDate >= '2015-01-01' AND OrderDate < '2016-01-01'",
     "answer_from": [(0, 0)]},
    {"id": "B03", "system": "wideworldimporters",
     "question": "Which five customers had the highest invoiced sales in 2015 (the sum of invoice line extended price), and how much was each?",
     "sql": "SELECT c.CustomerName, ROUND(SUM(il.ExtendedPrice), 2) AS sales FROM Invoices i "
            "JOIN InvoiceLines il ON il.InvoiceID = i.InvoiceID JOIN Customers c ON c.CustomerID = i.CustomerID "
            f"WHERE {Y2015} GROUP BY c.CustomerID, c.CustomerName ORDER BY sales DESC LIMIT 5",
     "ordered": True, "answer_from": [(0, 0), (0, 1), (4, 0)]},
    {"id": "B04", "system": "wideworldimporters", "question": "What was the total line profit on invoices in each calendar year?",
     "sql": "SELECT CAST(strftime('%Y', i.InvoiceDate) AS INTEGER) AS year, ROUND(SUM(il.LineProfit), 2) AS profit "
            "FROM Invoices i JOIN InvoiceLines il ON il.InvoiceID = i.InvoiceID GROUP BY year ORDER BY year",
     "ordered": True, "answer_from": [(0, 1), (2, 1)]},
    {"id": "B05", "system": "wideworldimporters", "question": "How many orders were placed in each month of 2016?",
     "sql": "SELECT strftime('%Y-%m', OrderDate) AS month, COUNT(*) AS orders FROM Orders "
            "WHERE OrderDate >= '2016-01-01' AND OrderDate < '2017-01-01' GROUP BY month ORDER BY month",
     "ordered": True, "answer_from": [(0, 1), (4, 1)]},
    {"id": "B06", "system": "wideworldimporters",
     "question": "Which stock item sold the most units on invoices in 2015, and how many units was that?",
     "sql": "SELECT si.StockItemName, SUM(il.Quantity) AS units FROM Invoices i JOIN InvoiceLines il ON il.InvoiceID = i.InvoiceID "
            f"JOIN StockItems si ON si.StockItemID = il.StockItemID WHERE {Y2015} "
            "GROUP BY si.StockItemID, si.StockItemName ORDER BY units DESC LIMIT 1",
     "ordered": True, "answer_from": [(0, 0), (0, 1)]},
    {"id": "B07", "system": "wideworldimporters",
     "question": "On average, how many days after the order date is delivery expected?",
     "sql": "SELECT ROUND(AVG(julianday(ExpectedDeliveryDate) - julianday(OrderDate)), 2) AS avg_days FROM Orders",
     "answer_from": [(0, 0)]},
    {"id": "B08", "system": "wideworldimporters",
     "question": "How many customers are in each buying group? Count customers without a buying group separately.",
     "sql": "SELECT COALESCE(bg.BuyingGroupName, '(none)') AS buying_group, COUNT(*) AS customers FROM Customers c "
            "LEFT JOIN BuyingGroups bg ON bg.BuyingGroupID = c.BuyingGroupID GROUP BY buying_group ORDER BY customers DESC",
     "answer_from": [(0, 1), (1, 1), (2, 1)]},
    {"id": "B09", "system": "wideworldimporters", "question": "Which supplier supplies the most stock items, and how many?",
     "sql": "SELECT s.SupplierName, COUNT(*) AS stock_items FROM StockItems si JOIN Suppliers s ON s.SupplierID = si.SupplierID "
            "GROUP BY s.SupplierID, s.SupplierName ORDER BY stock_items DESC LIMIT 1",
     "ordered": True, "answer_from": [(0, 0), (0, 1)]},
    {"id": "B10", "system": "wideworldimporters",
     "question": "What is the total outstanding balance of customer transactions that are not yet finalized?",
     "sql": "SELECT ROUND(SUM(OutstandingBalance), 2) AS outstanding FROM CustomerTransactions WHERE IsFinalized = 0",
     "answer_from": [(0, 0)]},
    {"id": "B11", "system": "wideworldimporters",
     "question": "What were invoiced sales (sum of extended price) by customer category in 2016?",
     "sql": "SELECT cc.CustomerCategoryName, ROUND(SUM(il.ExtendedPrice), 2) AS sales FROM Invoices i "
            "JOIN InvoiceLines il ON il.InvoiceID = i.InvoiceID JOIN Customers c ON c.CustomerID = i.CustomerID "
            "JOIN CustomerCategories cc ON cc.CustomerCategoryID = c.CustomerCategoryID "
            "WHERE i.InvoiceDate >= '2016-01-01' AND i.InvoiceDate < '2017-01-01' "
            "GROUP BY cc.CustomerCategoryID, cc.CustomerCategoryName ORDER BY sales DESC",
     "answer_from": [(0, 0), (0, 1)]},
    {"id": "B12", "system": "wideworldimporters",
     "question": "In how many different states or provinces are customers' delivery cities?",
     "sql": "SELECT COUNT(DISTINCT sp.StateProvinceID) AS states FROM Customers c JOIN Cities ci ON ci.CityID = c.DeliveryCityID "
            "JOIN StateProvinces sp ON sp.StateProvinceID = ci.StateProvinceID",
     "answer_from": [(0, 0)]},
    {"id": "B13", "system": "wideworldimporters",
     "question": "Which salesperson took the most orders in 2015, and how many?",
     "sql": "SELECT p.FullName, COUNT(*) AS orders FROM Orders o JOIN People p ON p.PersonID = o.SalespersonPersonID "
            "WHERE o.OrderDate >= '2015-01-01' AND o.OrderDate < '2016-01-01' GROUP BY p.PersonID, p.FullName "
            "ORDER BY orders DESC LIMIT 1",
     "ordered": True, "answer_from": [(0, 0), (0, 1)]},
    {"id": "B14", "system": "petclinic", "question": "How many pets does each owner who lives in Madison have?",
     "sql": "SELECT o.first_name || ' ' || o.last_name AS owner, COUNT(p.id) AS pets FROM owners o "
            "LEFT JOIN pets p ON p.owner_id = o.id WHERE o.city = 'Madison' GROUP BY o.id ORDER BY owner",
     "answer_from": [(0, 0), (0, 1)]},
    {"id": "B15", "system": "petclinic", "question": "Which vets have more than one specialty?",
     "sql": "SELECT v.first_name || ' ' || v.last_name AS vet, COUNT(*) AS specialties FROM vets v "
            "JOIN vet_specialties vs ON vs.vet_id = v.id GROUP BY v.id HAVING COUNT(*) > 1 ORDER BY vet",
     "answer_from": [(0, 0)]},
    {"id": "B16", "system": "petclinic", "question": "Which pet types have had visits, and how many visits each?",
     "sql": "SELECT t.name AS pet_type, COUNT(*) AS visits FROM visits v JOIN pets p ON p.id = v.pet_id "
            "JOIN types t ON t.id = p.type_id GROUP BY t.id, t.name ORDER BY pet_type",
     "answer_from": [(0, 0), (0, 1)]},
    {"id": "B17", "system": "wideworldimporters", "question": "What is the average customer satisfaction score in each city?",
     "unanswerable": True, "why": "No table or column records customer satisfaction."},
    {"id": "B18", "system": "petclinic", "question": "How much did each visit cost?",
     "unanswerable": True, "why": "The visits table has a date and a description, no price."},
]


def run(system: str, sql: str) -> dict:
    conn = sqlite3.connect(f"file:{DBS[system].as_posix()}?mode=ro", uri=True)
    try:
        cur = conn.execute(sql)
        rows = [list(r) for r in cur.fetchall()]
        return {"columns": [d[0] for d in cur.description], "rows": rows[:50], "row_count": len(rows)}
    finally:
        conn.close()


def digest(system: str) -> str:
    return hashlib.sha256(DBS[system].read_bytes()).hexdigest()[:16]


if __name__ == "__main__":
    out = []
    hashes = {s: digest(s) for s in DBS}
    for c in CASES:
        c = dict(c)
        if not c.get("unanswerable"):
            c["expect"] = run(c["system"], c["sql"])
            rows = c["expect"]["rows"]
            c["answer_values"] = [rows[r][k] for r, k in c.pop("answer_from") if r < len(rows)]
        c["sandbox_sha256"] = hashes[c["system"]]
        out.append(c)
    OUT.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in out), encoding="utf-8", newline="\n")
    for c in out:
        e = c.get("expect")
        print(c["id"], "unanswerable" if c.get("unanswerable") else f"{e['row_count']} rows {e['rows'][:3]}", c.get("answer_values"))
