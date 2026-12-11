"""Map the posted records of one month to the core ATS dataclasses.

The core owns the ATS rules (``sri_ec.ats``); this module only reads Odoo records.
Rules of what is reported, from the ficha técnica ATS and its catálogo
(see docs/research/SOURCES.md):

* Sales are aggregated per customer; credit notes subtract. An electronic document
  that the SRI has not authorized is left out and listed as a warning.
* A document voided in the SRI portal (S11b, state ``voided``) is neither a sale, a
  purchase nor an anulado: the ficha excludes the "dados de baja" from the anulados.
* Anulados are the numbered documents cancelled in Odoo that the SRI never authorized;
  the access key stands for the authorization number.
"""

import calendar
import re
from datetime import date
from decimal import Decimal

from odoo.exceptions import UserError
from sri_ec.ats import (
    Ats,
    AtsError,
    AtsIncomeWithholding,
    AtsModifiedDocument,
    AtsPurchase,
    AtsSale,
    AtsVatWithholding,
    AtsVoided,
    AtsWithholdingDocument,
    ats_identification,
)
from sri_ec.catalogs import (
    ATS_PURCHASE_DOC_TYPES,
    DEFAULT_SUPPORT_CODE,
    PAYMENT_FORMS,
    SUPPORT_CODE_DOC_TYPES,
    BuyerIdType,
    RetentionTax,
)
from sri_ec.documents import normalize_rate
from sri_ec.taxmap import IVA_BY_GROUP

from .builder import IDENTIFICATION_TYPES, dec

ZERO = Decimal("0.00")
NUMBER = re.compile(r"(\d{3})-(\d{3})-(\d{9})")
WITHHOLD_NUMBER = re.compile(r"(\d{3})-(\d{3})-(\d{9})$")
# Odoo document type code (l10n_ec) -> tipo de comprobante of ventas (ATS Tabla 4).
SALE_TYPES = {"01": "18", "02": "18", "04": "04", "05": "05"}
REIMBURSEMENT_SALE = "41"
SALE_ID_TYPES = {
    BuyerIdType.RUC: "04",
    BuyerIdType.CEDULA: "05",
    BuyerIdType.PASAPORTE: "06",
    BuyerIdType.EXTERIOR: "06",
}
PURCHASE_ID_TYPES = {
    BuyerIdType.RUC: "01",
    BuyerIdType.CEDULA: "02",
    BuyerIdType.PASAPORTE: "03",
    BuyerIdType.EXTERIOR: "03",
}
# Documents that carry reimbursed expenses on the purchase side; the module does not
# capture the reimbursed documents of a vendor bill, so they are left out and listed.
REIMBURSEMENT_PURCHASE = ("41", "47", "48")
CANCELLED_TYPES = {"01": "01", "03": "03", "04": "04", "05": "05"}
MAX_LISTED = 25


class AtsCollector:
    """Reads one month of one company and returns ``(Ats, warnings)``."""

    def __init__(self, company, year, month, default_payment_form="20"):
        self.company = company
        self.env = company.env
        self.year = year
        self.month = month
        self.default_payment_form = default_payment_form
        self.first = date(year, month, 1)
        self.last = date(year, month, calendar.monthrange(year, month)[1])
        self.problems = []
        self.warnings = []

    # --- entry point -----------------------------------------------------------------

    def collect(self):
        ruc = (self.company.vat or "").strip()
        if not re.fullmatch(r"\d{10}001", ruc):
            raise UserError(
                self.env._(
                    "The RUC of %(company)s must have 13 digits and end in 001 "
                    "(it is %(ruc)s).",
                    company=self.company.name,
                    ruc=ruc or self.env._("empty"),
                )
            )
        sales = self._sales()
        purchases = self._purchases()
        voided = self._voided()
        if self.problems:
            raise UserError(self._problem_text())
        try:
            data = Ats(
                ruc=ruc,
                legal_name=self.company.partner_id.name,
                year=self.year,
                month=self.month,
                establishments=self._establishments(sales),
                sales=tuple(sales),
                purchases=tuple(purchases),
                voided=tuple(voided),
            )
        except AtsError as exc:
            raise UserError(str(exc)) from None
        return data, self.warnings

    def _problem_text(self):
        shown = self.problems[:MAX_LISTED]
        text = (
            self.env._("The ATS cannot be generated until these documents are fixed:")
            + "\n- "
            + "\n- ".join(shown)
        )
        if len(self.problems) > MAX_LISTED:
            text += "\n" + self.env._(
                "... and %s more.", len(self.problems) - MAX_LISTED
            )
        return text

    def _problem(self, record, message):
        self.problems.append("%s: %s" % (record.display_name, message))

    def _warn(self, record, message):
        self.warnings.append("%s: %s" % (record.display_name, message))

    # --- queries ---------------------------------------------------------------------

    def _moves(self, move_types, state="posted"):
        return self.env["account.move"].search(
            [
                ("company_id", "=", self.company.id),
                ("date", ">=", self.first),
                ("date", "<=", self.last),
                ("state", "=", state),
                ("move_type", "in", move_types),
            ],
            order="date, id",
        )

    def _establishments(self, sales):
        journals = self.env["account.journal"].search(
            [
                ("company_id", "=", self.company.id),
                ("l10n_ec_entity", "!=", False),
                "|",
                ("type", "=", "sale"),
                ("l10n_ec_sri_enabled", "=", True),
            ]
        )
        codes = {
            (entity or "").strip().zfill(3)
            for entity in journals.mapped("l10n_ec_entity")
        }
        codes |= {item.establishment for item in sales}
        codes = {c for c in codes if re.fullmatch(r"\d{3}", c)}
        return tuple(sorted(codes or {"001"}))

    # --- amounts ---------------------------------------------------------------------

    def _buckets(self, move):
        """Bases by IVA class plus IVA and ICE amounts, from the product lines."""
        out = {
            "taxed": ZERO,
            "zero": ZERO,
            "not_subject": ZERO,
            "exempt": ZERO,
            "iva": ZERO,
            "ice": ZERO,
        }
        lines = move.invoice_line_ids.filtered(
            lambda line: line.display_type == "product"
        )
        for line in lines:
            price = line.price_unit * (1 - (line.discount or 0.0) / 100.0)
            result = line.tax_ids.compute_all(
                price,
                currency=line.currency_id,
                quantity=line.quantity,
                product=line.product_id,
                partner=line.partner_id,
            )
            bucket = "not_subject"
            for item in result["taxes"]:
                tax = line.tax_ids.browse(item["id"])
                group = tax.tax_group_id.l10n_ec_type
                if group == "ice":
                    out["ice"] += dec(item["amount"])
                elif group in IVA_BY_GROUP:
                    code = tax.l10n_ec_sri_percentage_code or IVA_BY_GROUP[group]
                    out["iva"] += dec(item["amount"])
                    bucket = {"0": "zero", "6": "not_subject", "7": "exempt"}.get(
                        code, "taxed"
                    )
            out[bucket] += dec(result["total_excluded"])
        return out

    def _payment_forms(self, move, ats_type):
        if ats_type == "04":
            return ()
        code = move.l10n_ec_sri_payment_id.code
        return ((code if code in PAYMENT_FORMS else self.default_payment_form),)

    # --- parties ---------------------------------------------------------------------

    def _party(self, move, id_types):
        """``(ATS id type, identification, name)`` of the move's partner."""
        partner = move.partner_id.commercial_partner_id
        vat = (partner.vat or "").strip()
        if not vat:
            raise AtsError(
                self.env._("%s has no identification.", partner.display_name)
            )
        if vat == "9" * 13:
            return "07", vat, None
        kind = IDENTIFICATION_TYPES.get(partner._l10n_ec_get_identification_type())
        code = id_types.get(kind)
        if code is None:
            raise AtsError(
                self.env._(
                    "The identification type of %s is not valid for the ATS.",
                    partner.display_name,
                )
            )
        if kind in (BuyerIdType.PASAPORTE, BuyerIdType.EXTERIOR):
            vat = ats_identification(vat)
        return code, vat, partner.name

    @staticmethod
    def _series(number):
        match = NUMBER.fullmatch(number or "")
        if not match:
            raise AtsError("the document number %r is not 001-001-000000001" % number)
        return match.groups()

    # --- ventas ----------------------------------------------------------------------

    def _sales(self):
        result = []
        for move in self._moves(["out_invoice", "out_refund"]):
            code = move.l10n_latam_document_type_id.code
            ats_type = SALE_TYPES.get(code)
            if ats_type is None:
                continue
            document = move.l10n_ec_sri_document_id
            if document and document.state == "voided":
                self._warn(move, self.env._("voided in the SRI portal: not reported."))
                continue
            if document and document.state != "authorized":
                self._warn(
                    move,
                    self.env._("not authorized by the SRI yet: left out of the ATS."),
                )
                continue
            if ats_type == "18" and move.l10n_ec_reimbursement_ids:
                ats_type = REIMBURSEMENT_SALE
            try:
                result.append(self._sale(move, ats_type, bool(document)))
            except AtsError as exc:
                self._problem(move, str(exc))
        return result

    def _sale(self, move, ats_type, electronic):
        establishment, __, __ = self._series(move.l10n_latam_document_number)
        id_type, identification, name = self._party(move, SALE_ID_TYPES)
        amounts = self._buckets(move)
        return AtsSale(
            customer_id_type=id_type,
            customer_id=identification,
            customer_name=name,
            doc_type=ats_type,
            emission="E" if electronic else "F",
            establishment=establishment,
            base_taxed=amounts["taxed"],
            base_zero=amounts["zero"] + amounts["exempt"],
            base_not_subject=amounts["not_subject"],
            iva=amounts["iva"],
            ice=amounts["ice"],
            payment_forms=self._payment_forms(move, ats_type),
        )

    # --- compras ---------------------------------------------------------------------

    def _purchases(self):
        result = []
        for move in self._moves(["in_invoice", "in_refund"]):
            code = move.l10n_latam_document_type_id.code
            document = move.l10n_ec_sri_document_id
            if document and document.state == "voided":
                self._warn(move, self.env._("voided in the SRI portal: not reported."))
                continue
            if document and document.state != "authorized":
                self._warn(
                    move,
                    self.env._("not authorized by the SRI yet: left out of the ATS."),
                )
                continue
            if code in REIMBURSEMENT_PURCHASE:
                self._warn(
                    move,
                    self.env._(
                        "reimbursement documents of a purchase are not exported: "
                        "register it in the DIMM."
                    ),
                )
                continue
            if code not in ATS_PURCHASE_DOC_TYPES:
                self._problem(
                    move,
                    self.env._("its document type %r is not an ATS purchase.", code),
                )
                continue
            try:
                result.append(self._purchase(move, code, document))
            except AtsError as exc:
                self._problem(move, str(exc))
        return result

    def _authorization(self, move, document, withhold):
        if document:
            return document.authorization_number
        auth = move.l10n_ec_sri_bill_auth or (
            withhold.l10n_ec_sri_support_auth if withhold else False
        )
        if not auth:
            raise AtsError(
                self.env._("it has no supplier authorization number (ATS tab).")
            )
        return auth

    def _purchase(self, move, code, document):
        establishment, point, sequential = self._series(move.l10n_latam_document_number)
        id_type, identification, name = self._party(move, PURCHASE_ID_TYPES)
        withhold = self._active_withholding(move)
        amounts = self._buckets(move)
        income, vat, withholding_doc = self._withholding(withhold)
        support_code = (
            withhold.l10n_ec_sri_support_code
            if withhold
            else move.l10n_ec_sri_support_code
        ) or DEFAULT_SUPPORT_CODE
        if code not in SUPPORT_CODE_DOC_TYPES[support_code]:
            raise AtsError(
                self.env._(
                    "its Support Type %(support)s is not allowed for document type %(doc_type)s (ATS table 5): change it in the ATS tab.",
                    support=support_code,
                    doc_type=code,
                )
            )
        return AtsPurchase(
            support_code=support_code,
            supplier_id_type=id_type,
            supplier_id=identification,
            supplier_name=name,
            doc_type=code,
            accounting_date=move.date,
            establishment=establishment,
            emission_point=point,
            sequential=sequential,
            issue_date=move.invoice_date or move.date,
            authorization=self._authorization(move, document, withhold),
            base_taxed=amounts["taxed"],
            base_zero=amounts["zero"],
            base_not_subject=amounts["not_subject"],
            base_exempt=amounts["exempt"],
            iva=amounts["iva"],
            ice=amounts["ice"],
            vat_withheld=vat,
            income_withheld=income,
            withholding=withholding_doc,
            payment_forms=self._payment_forms(move, code),
            modified=self._modified(move, code),
        )

    def _modified(self, move, code):
        if code not in ("04", "05"):
            return None
        origin = move.reversed_entry_id or move.debit_origin_id
        if not origin:
            raise AtsError(
                self.env._("it does not reference the document it modifies.")
            )
        establishment, point, sequential = self._series(
            origin.l10n_latam_document_number
        )
        document = origin.l10n_ec_sri_document_id
        return AtsModifiedDocument(
            doc_type=origin.l10n_latam_document_type_id.code,
            establishment=establishment,
            emission_point=point,
            sequential=sequential,
            authorization=self._authorization(origin, document, None),
        )

    def _active_withholding(self, move):
        """The authorized comprobante de retención of a bill, if any."""
        for entry in move.l10n_ec_withhold_ids.filtered(lambda e: e.state == "posted"):
            document = entry.l10n_ec_sri_document_id
            if document.state == "authorized":
                return entry
            self._warn(
                entry,
                self.env._(
                    "withholding not authorized by the SRI (or voided): not reported."
                ),
            )
        return None

    def _withholding(self, entry):
        if not entry:
            return (), (), None
        income, vat = [], {}
        for line in entry.l10n_ec_withhold_line_ids:
            rate = normalize_rate(line.rate)
            if line.kind == RetentionTax.RENTA.value:
                income.append(
                    AtsIncomeWithholding(
                        line.code, dec(line.base), rate, dec(line.amount)
                    )
                )
            elif line.kind == RetentionTax.IVA.value:
                vat[rate] = vat.get(rate, ZERO) + dec(line.amount)
        match = WITHHOLD_NUMBER.search(entry.name or "")
        if not match:
            raise AtsError(
                self.env._(
                    "the withholding %s has no 001-001-000000001 number.", entry.name
                )
            )
        document = AtsWithholdingDocument(
            establishment=match.group(1),
            emission_point=match.group(2),
            sequential=match.group(3),
            authorization=entry.l10n_ec_sri_document_id.authorization_number or "",
            issue_date=entry.date,
        )
        return (
            tuple(income),
            tuple(AtsVatWithholding(rate, amount) for rate, amount in vat.items()),
            document,
        )

    # --- anulados --------------------------------------------------------------------

    def _voided(self):
        result = []
        cancelled = self._moves(
            ["out_invoice", "out_refund", "in_invoice", "entry"], state="cancel"
        )
        for move in cancelled:
            document = move.l10n_ec_sri_document_id
            if not document or document.state in ("authorized", "voided"):
                continue
            number = move.l10n_latam_document_number or ""
            doc_type = CANCELLED_TYPES.get(move.l10n_latam_document_type_id.code)
            match = NUMBER.fullmatch(number)
            if move.move_type == "entry":
                match = WITHHOLD_NUMBER.search(move.name or "")
                doc_type = "07"
            if not (doc_type and match):
                continue
            try:
                result.append(
                    AtsVoided(
                        doc_type=doc_type,
                        establishment=match.group(1),
                        emission_point=match.group(2),
                        sequential=match.group(3),
                        authorization=document.access_key or "",
                    )
                )
            except AtsError as exc:
                self._problem(move, str(exc))
        return result
