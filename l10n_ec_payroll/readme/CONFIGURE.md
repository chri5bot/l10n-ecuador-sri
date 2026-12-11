Legal values live in one record per year and company: **Payroll > Configuration > Ecuador legal parameters** (SBU, IESS, IECE and SECAP rates, reserve fund rate, income-tax table, basic family basket, dependents multipliers, décimo dates, settlement and profit-sharing constants). A payslip for a year without a record stops with an error. The module seeds 2026 and 2027 for the main company.

**2027 values are provisional and must be verified.** The 2027 record is marked *To verify* and its form shows a warning:

- SBU USD 500, from a decree announced on 2026-11-23. The official text and the ministerial agreement it orders were not published when it was written.
- Income-tax table: the 2026 table, flagged *Provisional income-tax table*. The SRI publishes the 2027 table in late December 2026.
- Basic family basket: January 2026 value (USD 821.80), flagged *Provisional basic family basket*, until the new one is published.

January 2027 payslips use the provisional SBU. The provisional table and basket first affect the February 2027 withholding, because nothing is withheld on January pay (RALRTI art. 104). When the official figures are out, update the record, clear the flags and *To verify*, and reliquidate the withholdings already made.

For each new year, open the previous record, click **Copy to company or year**, then update the SBU, the tax table and the basket, keeping the source URL of each value. Parameters are per company: a second company needs the same copy.

Each salary rule needs a debit and a credit account for the company before the payroll journal entry is created; a rule missing either is skipped.

Legal sources:

| Value | Source | Date |
|---|---|---|
| SBU 2027: USD 500 (to verify) | Decreto Ejecutivo 538, official text not located; [law-firm note](https://tzvs.ec/2026/11/25/decreto-ejecutivo-538-nuevo-salario-basico-de-usd-500-para-2027/) | 2026-11-23 |
| SBU 2026: USD 482 | [Acuerdo Ministerial MDT-2025-195](https://www.trabajo.gob.ec/wp-content/uploads/downloads/2026/01/ACUERDO-MINISTERIAL-MDT-2025-195.pdf) | 2025-12-15 |
| Income-tax table 2026 | [SRI Resolución NAC-DGERCGC25-00000043](https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/descargar?id=bb7aac3c-251d-4243-9477-10a3ba8e7355&nombre=NAC-DGERCGC25-00000043.pdf) | 2025-12-29 |
| Personal-expense rebate (18 %, basket USD 821.80, × 100 catastrophic) | [SRI Boletín 032](https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/descargar/e6837384-9873-40b6-a927-6518b81635ac/BOLETI%CC%81N%20032%20-%20%20JUNIO%2C%20MES%20PARA%20ACTUALIZAR%20LA%20PROYECCI%CC%93N%20DE%20GASTOS%20PERSONALES%202026.pdf) | 2026-06-05 |
| IESS rates 9.45 % / 11.15 % | [IESS Resolución C.D. 501](https://www.iess.gob.ec/documents/10162/33703/C.D.+501) | 2015-11-13 |
| Décimos, settlement, profit sharing | [Código del Trabajo](https://www.presidencia.gob.ec/wp-content/uploads/2024/05/CODIGO_DEL_TRABAJO_2024.pdf) (codification 2005-017, last amended 2024-05-16), arts. 69, 71, 76, 97, 111, 113, 185, 188 | 2024-05-16 |
| Profit-sharing procedure | [Acuerdo Ministerial MDT-2020-079](https://www.gob.ec/sites/default/files/regulations/2020-06/ACUERDO-MINISTERIAL-2020-079-UTILIDADES.pdf) | 2020 |
| Withholding procedure, provisional basket | [Reglamento para la aplicación de la LRTI](https://www.sri.gob.ec/o/sri-portlet-biblioteca-alfresco-internet/descargar/c3938b84-4174-4ca8-8c60-05112dfb9265/Reglamento%20para%20la%20Aplicaci%c3%b3n%20de%20la%20Ley%20de%20R%c3%a9gimen%20Tributario%20Interno.pdf), art. 104 (last amended 2025-10-28) | 2023-09-21 (art. 104 text) |
| RDEP | [SRI RDEP 2023 schema and ficha técnica](https://www.sri.gob.ec/formularios-e-instructivos1) | 2023-12-14 |
