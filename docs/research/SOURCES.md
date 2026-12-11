# Official texts for the table checks (not shipped)

Eight tests compare shipped tables with official SRI and Supercias texts. The texts are
not in this repository: when a file is missing its tests are reported as **skipped**,
never as passed. To run them, download each document yourself and save its plain-text
extraction at the exact path below (`pdftotext -layout file.pdf file.txt` for PDFs).

| Expected path                                           | Document                                                                             | Where to get it                                                                                               | Tests                                      |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------- | ------------------------------------------ |
| `docs/research/ats/catalogo.txt`                        | SRI, Catálogo ATS (workbook `Catalogo_ATS.xls`, updated 06/08/2026)                  | SRI portal, Anexo Transaccional Simplificado downloads (<https://www.sri.gob.ec/formularios-e-instructivos1>) | `core/tests/test_catalogs.py` (3)          |
| `docs/research/forms/Guia_XML_JSON_IVA_104.txt`         | SRI, Guía para el llenado del XML y JSON del formulario IVA (2026)                   | SRI portal, formularios e instructivos                                                                        | `core/tests/test_tax_forms_catalog.py` (2) |
| `docs/research/forms/Guia_XML_JSON_Retenciones_103.txt` | SRI, Guía del contribuyente: llenado del XML y JSON, retenciones en la fuente (2026) | SRI portal, formularios e instructivos                                                                        | `core/tests/test_tax_forms_103.py` (1)     |
| `docs/research/forms/Guia_formulario_103.txt`           | SRI, Guía del contribuyente formulario 103 (Resolución NAC-DGERCGC26-00000009)       | SRI portal, formularios e instructivos                                                                        | `core/tests/test_tax_forms_103.py` (1)     |
| `docs/research/supercias/PLAN_CUENTAS_balances.txt`     | Supercias, Plan de Cuentas (PDF dated 2023-01-20)                                    | <https://appscvsmovil.supercias.gob.ec/balances/PLAN_CUENTAS.pdf>                                             | `core/tests/test_supercias_plan.py` (1)    |

`catalogo.txt` is a text dump of every sheet of the workbook, one row per line with
cells separated by `|`, preceded by a `SHEET <name>` line; the tests look for the
markers `Tabla 4:`, `Tabla 5:`, `Tabla 6:`, `SHEET REEMBOLSO DE GASTOS` and
`SHEET CLAVE PRIMARIA`.
