No file from this module has been accepted by the Supercias portal.

These ERI totals use a formula taken from the labels and the order of the plan. No Supercias document states the formula: `402`, `600`, `602`, `604`, `607`, `702`, `704`, `706`, `707`, and `801`. The other rows are the sum of their children.

The split between `30601` / `30602` and `30701` / `30702` can be wrong. The allocation entries do not say which year they belong to, so earlier years are settled first. A manual entry that undoes an allocation, and that is not an Odoo reversal, is not paired with the entry it undoes. Moving an amount between those rows does not change total equity.

Only journal items of the statement company are read, not items of its branches. Balances are the company-currency balance, rounded to cents.

An entry that books accounts other than income, expense, and those result rows stays in the ERI. It is warned when a result-row line has the opposite sign of the income and expense net of that entry. An entry that parks the result on an interim income or expense account, and that does not touch `30701`, `30702`, `30601`, or `30602`, stays in the ERI and is not marked as a closing entry.

The module does not produce a cash-flow statement, a statement of changes in equity, or a consolidated statement.
