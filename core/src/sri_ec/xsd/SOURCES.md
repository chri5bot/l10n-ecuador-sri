# Bundled XSD schemas: origin and checksums

These are the SRI (Servicio de Rentas Internas, Ecuador) public XML schemas for
comprobantes electrónicos, bundled unmodified as package data and loaded by
`sri_ec.xsd.validate`. Do not reformat them (they are excluded from the whitespace
hooks); any change must update the checksums below.

Retrieved 2026-10-12. The SRI portal (`www.sri.gob.ec/facturacion-electronica`) was
not reachable, so the SRI files come from the copy that
[OCA/l10n-ecuador](https://github.com/OCA/l10n-ecuador) ships at
`l10n_ec_account_edi/data/xsd/` on branch `17.0`
(commit `4a297c3be8c3ef9e874d6d9575c3e27bd77a18f5`). Not done yet: diff against the files on the
SRI portal when it is reachable and record the result here.

| File | Document | Origin | SHA-256 |
|---|---|---|---|
| `factura_V1.0.0.xsd` | factura 1.0.0 | OCA 17.0 | `3c1025eeecc81e0240e69c21b10a12fd60ab12d730d344b647074163e528529a` |
| `factura_V1.1.0.xsd` | factura 1.1.0 | OCA 17.0 | `bd7d795f44cbbfecef9957444d3cc288e67cd28329454fff5540875c7d21288b` |
| `NotaCredito_V1.1.0.xsd` | nota de crédito 1.1.0 | OCA 17.0 | `cd06578781a06c53d95546c340f1c222243162d1c4833e1de68495fa133e1c0c` |
| `NotaDebito_V1.0.0.xsd` | nota de débito 1.0.0 | OCA 17.0 | `c8b7042e4d7302771f1b0e8f73611262f4856740e2e3565e33bc4f9c05a02f9a` |
| `ComprobanteRetencion_V2.0.0.xsd` | comprobante de retención 2.0.0 | OCA 17.0 | `a34b1ce4914913457e9d2ced71a6bde0c114df052d00051d5b991e26cf920445` |
| `LiquidacionCompra_V1.1.0.xsd` | liquidación de compra 1.1.0 | OCA 17.0 | `4ebf0d2a4efed3c5b64ad02c17a374f02f43b4dec31dce4bc7dc0dfb580e12a6` |
| `GuiaRemision_V1.1.0.xsd` | guía de remisión 1.1.0 | OCA 17.0 | `69f09cd42208ed6b1cdccbcd7689b3bb2b80b07e175025a9ffbc4a5562c7c3ed` |
| `ats.xsd` | Anexo Transaccional Simplificado (ATS) | SRI, <https://descargas.sri.gob.ec/download/anexos/ats/ats.xsd>, fetched 2026-10-13 | `4756fe58c139aff5073137ca3b2e66f7a6a55b096861c682b007d5f99b276a9a` |
| `rdep.xsd` | Anexo RDEP (relación de dependencia) | SRI portal file "Esquema RDEP 2023.xsd", updated 14 December 2023, fetched 2026-10-15 | `9067640f71c4c14549c5376e0f5c357d01f69189b24346ff70408adbb5c68046` |
| `xmldsig-core-schema.xsd` | XML Signature (imported by every schema above) | W3C, `https://www.w3.org/TR/xmldsig-core/xmldsig-core-schema.xsd` | `d102ad3df7664c307e0c2c776ba4a90513b1969974d8a940bae1a77f9f21e15d` |

## Notes

- None of the SRI schemas declares `ds:Signature` in the document root, although they
  import the xmldsig namespace. `validate()` therefore ignores a trailing `ds:Signature`
  child so that signed documents can be checked with the same schema.
- Schemas for other versions (factura 2.x, ND/NC 1.0.0, retención 1.0.0, ...) are
  intentionally not bundled: the design only targets the versions listed above.
