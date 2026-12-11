import logging
from collections import namedtuple
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config
from sri_ec.access_key import is_valid_access_key
from sri_ec.received import (
    FetchStatus,
    ReceivedLine,
    ReceivedVoucherError,
    fetch_received,
    parse_received_voucher,
)

_logger = logging.getLogger(__name__)

DOC_TYPES = [("01", "Invoice"), ("04", "Credit Note"), ("05", "Debit Note")]
DOC_TYPE_XMLIDS = {"01": "ec_dt_01", "04": "ec_dt_04", "05": "ec_dt_05"}
STATES = [
    ("pending", "Pending"),
    ("imported", "Imported"),
    ("duplicate", "Duplicate"),
    ("rejected", "Rejected"),
    ("error", "Error"),
]
# Fetching runs inside the wizard up to this many SRI queries; above it a cron does it.
FETCH_LIMIT = 50
# An SRI that keeps being unavailable stops being retried after this many attempts.
MAX_ATTEMPTS = 10
TOTAL_TOLERANCE = Decimal("0.01")

Outcome = namedtuple("Outcome", "row kind label reason")


class _RecordingClient:
    """Hands every authorization answer to ``fetch_received`` and keeps its XML.

    ``FetchResult`` carries the parsed voucher only; the inbox also stores the XML
    the SRI returned, so it is captured on its way through.
    """

    def __init__(self, client):
        self._client = client
        self.voucher_xml = None

    def authorize(self, access_key):
        result = self._client.authorize(access_key)
        if result.latest is not None:
            self.voucher_xml = result.latest.voucher_xml
        return result


class SriReceivedDocument(models.Model):
    _name = "l10n_ec.sri.received.document"
    _description = "Received SRI Voucher"
    _order = "issue_date desc, id desc"
    _rec_name = "access_key"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    access_key = fields.Char(required=True, size=49, copy=False, index=True)
    doc_type = fields.Selection(DOC_TYPES, string="Type", readonly=True)
    issuer_ruc = fields.Char(string="Issuer RUC", readonly=True)
    issuer_name = fields.Char(string="Issuer", readonly=True)
    number = fields.Char(readonly=True)
    issue_date = fields.Date(string="Date", readonly=True)
    total = fields.Monetary(readonly=True)
    state = fields.Selection(
        STATES, required=True, default="pending", index=True, copy=False
    )
    attempts = fields.Integer(readonly=True, copy=False)
    xml_attachment_id = fields.Many2one(
        "ir.attachment", string="XML", readonly=True, copy=False, ondelete="set null"
    )
    messages = fields.Text(
        string="SRI Messages",
        readonly=True,
        copy=False,
        help="What the SRI answered, or why the voucher was not imported.",
    )
    move_id = fields.Many2one(
        "account.move",
        string="Vendor Bill",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
    )
    totals_mismatch = fields.Boolean(
        string="Differs from the Bill", readonly=True, copy=False
    )

    _access_key_company_unique = models.Constraint(
        "UNIQUE(access_key, company_id)",
        "This access key was already received by the company.",
    )

    # --- batch entry point ---------------------------------------------------------

    @api.model
    def _receive(self, company, xml_items=(), keys=()):
        """Create (or reuse) one row per access key and process them.

        ``xml_items`` are ``(filename, bytes)`` of voucher XML files; ``keys`` are
        access keys to fetch from the SRI. A key given with its XML uses the XML.
        Returns a list of :class:`Outcome`: a row per key, plus one without row for
        every unreadable file. More than :data:`FETCH_LIMIT` SRI queries are left
        ``pending`` for the cron job.
        """
        outcomes = []
        wanted = {}  # access key -> (filename, xml bytes or None)
        for filename, data in xml_items:
            try:
                voucher = parse_received_voucher(data)
            except ReceivedVoucherError as exc:
                outcomes.append(Outcome(None, "rejected", filename, str(exc)))
                continue
            wanted.setdefault(voucher.access_key, (filename, data))
        for key in keys:
            if is_valid_access_key(key):
                wanted.setdefault(key, (key, None))
            else:
                outcomes.append(
                    Outcome(None, "rejected", key, self.env._("Invalid access key."))
                )

        rows = {
            row.access_key: row
            for row in self.search(
                [
                    ("company_id", "=", company.id),
                    ("access_key", "in", list(wanted)),
                ]
            )
        }
        online = company.l10n_ec_sri_purchase_online_check
        todo = []
        for key, (label, data) in wanted.items():
            row = rows.get(key)
            if row and row.state in ("imported", "duplicate") and row.move_id:
                outcomes.append(Outcome(row, "duplicate", label, row.messages))
                continue
            if row:
                # A new import starts clean: the cron only picks up pending rows, and
                # an imported row whose draft bill was deleted imports again.
                row.write({"state": "pending", "attempts": 0})
            else:
                row = self.create({"access_key": key, "company_id": company.id})
            if data and not row.xml_attachment_id:
                row._store_xml(data)
            todo.append((row, label, data is None or online))
        queries = sum(1 for __, __, needs_sri in todo if needs_sri)
        queue = queries > FETCH_LIMIT
        client = company._l10n_ec_sri_client() if queries and not queue else None
        for row, label, needs_sri in todo:
            if queue and needs_sri:
                outcomes.append(Outcome(row, "queued", label, False))
                continue
            row._process(client)
            kind = "duplicate" if row.state == "duplicate" else row.state
            outcomes.append(Outcome(row, kind, label, row.messages))
        if queue:
            self._trigger_cron()
        return outcomes

    @api.model
    def _trigger_cron(self):
        cron = self.env.ref(
            "l10n_ec_sri_purchase.ir_cron_fetch_received", raise_if_not_found=False
        )
        if cron:
            cron.sudo()._trigger()

    @api.model
    def _cron_fetch_pending(self, limit=FETCH_LIMIT):
        rows = self.search([("state", "=", "pending")], order="id", limit=limit)
        for row in rows:
            try:
                with self.env.cr.savepoint():
                    row._process()
            except Exception as exc:
                _logger.exception("Processing received voucher %s failed", row.id)
                row._count_failure(exc)
            if not config["test_enable"]:
                self.env.cr.commit()  # pylint: disable=invalid-commit
        if self.search_count([("state", "=", "pending")]):
            self._trigger_cron()

    def _count_failure(self, exc):
        """Count an unexpected failure so a row the cron cannot process ends in error."""
        attempts = self.attempts + 1
        values = {"attempts": attempts, "messages": str(exc)}
        if attempts >= MAX_ATTEMPTS:
            values["state"] = "error"
        self.write(values)

    # --- processing one row --------------------------------------------------------

    def _process(self, client=None):
        """Fetch, check and import this row; the outcome is its ``state``."""
        self.ensure_one()
        company = self.company_id
        self.messages = False
        if self._flag_existing_bill():
            return
        try:
            voucher = self._read_voucher(company, client)
            if voucher is None:
                return
            if not self._addressed_to(voucher, company):
                return self._reject(
                    self.env._(
                        "This voucher was not issued to %s.", company.display_name
                    )
                )
            with self.env.cr.savepoint():
                bill = self._create_bill(voucher)
        except (ReceivedVoucherError, UserError) as exc:
            return self.write({"state": "error", "messages": str(exc)})
        self.write(
            {
                "state": "imported",
                "move_id": bill.id,
                "totals_mismatch": bill.l10n_ec_sri_received_mismatch,
                "messages": "\n".join(
                    filter(None, [self.messages, self._mismatch_note(bill, voucher)])
                )
                or False,
            }
        )

    def _flag_existing_bill(self):
        """Mark the row duplicate when a bill of the company already has this key."""
        bill = self.env["account.move"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("move_type", "in", ("in_invoice", "in_refund")),
                ("l10n_ec_sri_bill_auth", "=", self.access_key),
            ],
            limit=1,
        )
        if not bill or bill == self.move_id and self.state == "imported":
            return False
        self.write(
            {
                "state": "duplicate",
                "move_id": bill.id,
                "messages": self.env._(
                    "A vendor bill with this access key already exists: %s.",
                    bill.display_name,
                ),
            }
        )
        return True

    def _read_voucher(self, company, client):
        """The voucher to import, or None when the row was settled instead.

        An uploaded XML is parsed here and, unless the company turned the check off,
        confirmed with the SRI, whose XML then replaces the upload; a bare access key
        is always fetched.
        """
        xml = self.xml_attachment_id.raw
        voucher = parse_received_voucher(xml) if xml else None
        if voucher:
            self._fill(voucher)
            if not self._addressed_to(voucher, company):
                return voucher  # rejected by the caller, no need to ask the SRI
            if not company.l10n_ec_sri_purchase_online_check:
                self.messages = self.env._("Not checked at the SRI.")
                return voucher
        recorder = _RecordingClient(client or company._l10n_ec_sri_client())
        result = fetch_received(recorder, self.access_key)
        if result.status is FetchStatus.AUTHORIZED:
            # The SRI's copy replaces an uploaded one: the inbox never keeps a file
            # that differs from the voucher the bill is built from.
            self._store_xml(recorder.voucher_xml)
            self._fill(result.voucher)
            return result.voucher
        if result.status is FetchStatus.UNAVAILABLE:
            self._unavailable(result)
        elif result.status is FetchStatus.NOT_FOUND:
            self._reject(
                self.env._("The SRI has no authorization for this access key.")
            )
        else:
            self._reject(self._sri_messages(result.messages))
        return None

    def _unavailable(self, result):
        attempts = self.attempts + 1
        reason = result.error or self._sri_messages(result.messages)
        if attempts >= MAX_ATTEMPTS:
            self.write(
                {
                    "state": "error",
                    "attempts": attempts,
                    "messages": self.env._(
                        "The SRI did not answer after %(count)s attempts: %(reason)s",
                        count=attempts,
                        reason=reason,
                    ),
                }
            )
        else:
            self.write({"attempts": attempts, "messages": reason})

    @api.model
    def _sri_messages(self, messages):
        return "\n".join(
            " ".join(
                part for part in (m.identifier, m.message, m.additional_info) if part
            )
            for m in messages
        )

    def _reject(self, reason):
        self.write({"state": "rejected", "messages": reason})

    def _fill(self, voucher):
        self.write(
            {
                "doc_type": voucher.doc_type.value,
                "issuer_ruc": voucher.issuer_ruc,
                "issuer_name": voucher.issuer_name,
                "number": voucher.number,
                "issue_date": voucher.issue_date,
                "total": float(voucher.total),
            }
        )

    def _store_xml(self, xml):
        data = xml.encode("utf-8") if isinstance(xml, str) else xml
        if self.xml_attachment_id:
            self.xml_attachment_id.raw = data
            return
        self.xml_attachment_id = self.env["ir.attachment"].create(
            {
                "name": "%s.xml" % self.access_key,
                "raw": data,
                "mimetype": "application/xml",
                "res_model": self._name,
                "res_id": self.id,
            }
        )

    @api.model
    def _addressed_to(self, voucher, company):
        """Whether the buyer of the voucher is the company (RUC, or its cédula)."""
        vat = (company.vat or company.partner_id.vat or "").strip()
        if not vat:
            raise UserError(
                self.env._("Set the RUC of %s before importing vouchers.", company.name)
            )
        return voucher.buyer_identification in {vat, vat[:10]}

    @api.model
    def _mismatch_note(self, bill, voucher):
        if not bill.l10n_ec_sri_received_mismatch:
            return False
        return self.env._(
            "The bill total %(bill)s differs from the voucher total %(voucher)s.",
            bill=bill.amount_total,
            voucher=voucher.total,
        )

    # --- the draft bill ------------------------------------------------------------

    def _create_bill(self, voucher):
        self.ensure_one()
        company = self.company_id
        env = self.env(context=dict(self.env.context, allowed_company_ids=company.ids))
        Move = env["account.move"].with_company(company)
        partner = self._find_or_create_partner(voucher, env)
        lines = self._bill_lines(voucher, partner, env)
        code = voucher.doc_type.value
        values = {
            "move_type": "in_refund" if code == "04" else "in_invoice",
            "company_id": company.id,
            "journal_id": self._purchase_journal(env).id,
            "partner_id": partner.id,
            "invoice_date": voucher.issue_date,
            "l10n_latam_document_type_id": env.ref(
                "l10n_ec.%s" % DOC_TYPE_XMLIDS[code]
            ).id,
            "l10n_latam_document_number": voucher.number,
            "l10n_ec_sri_bill_auth": voucher.authorization_number or voucher.access_key,
            "l10n_ec_sri_support_code": company.l10n_ec_sri_purchase_support_code,
            "l10n_ec_sri_received_id": self.id,
            "invoice_line_ids": lines,
        }
        origin = self._modified_bill(voucher, partner, env)
        if origin and code == "04":
            values["reversed_entry_id"] = origin.id
        elif origin:
            values["debit_origin_id"] = origin.id
        bill = Move.create(values)
        if self._differs(bill, voucher):
            bill.l10n_ec_sri_received_mismatch = True
            bill.message_post(
                body=env._(
                    "Imported from voucher %(key)s. The bill total %(bill)s differs "
                    "from the voucher total %(voucher)s: check the lines.",
                    key=self.access_key,
                    bill=bill.amount_total,
                    voucher=voucher.total,
                )
            )
        return bill

    @api.model
    def _differs(self, bill, voucher):
        total = Decimal(str(round(bill.amount_total, 2)))
        return abs(total - voucher.total) > TOTAL_TOLERANCE or not voucher.is_consistent

    @api.model
    def _purchase_journal(self, env):
        journal = env["account.journal"].search(
            [("type", "=", "purchase"), ("company_id", "=", env.company.id)], limit=1
        )
        if not journal:
            raise UserError(
                env._("%s has no purchase journal.", env.company.display_name)
            )
        return journal

    @api.model
    def _find_or_create_partner(self, voucher, env):
        Partner = env["res.partner"]
        partner = Partner.search(
            [
                ("vat", "=", voucher.issuer_ruc),
                ("company_id", "in", (False, env.company.id)),
            ],
            limit=1,
        )
        if partner:
            return partner
        return Partner.create(
            {
                "name": voucher.issuer_name,
                "vat": voucher.issuer_ruc,
                "l10n_latam_identification_type_id": env.ref("l10n_ec.ec_ruc").id,
                "street": voucher.establishment_address or voucher.issuer_address,
                "country_id": env.ref("base.ec").id,
                "supplier_rank": 1,
            }
        )

    @api.model
    def _modified_bill(self, voucher, partner, env):
        """The bill a credit or debit note modifies, when it was already imported."""
        modified = voucher.modified_document
        if not modified:
            return env["account.move"]
        return env["account.move"].search(
            [
                ("move_type", "=", "in_invoice"),
                ("partner_id", "=", partner.id),
                ("company_id", "=", env.company.id),
                ("name", "like", modified.number),
            ],
            limit=1,
        )

    @api.model
    def _bill_lines(self, voucher, partner, env):
        """The bill's line commands.

        A debit note carries its taxes on the voucher, not on its reasons. With one tax
        total every reason takes it; with several, the reasons cannot be matched to the
        bases, so the bill gets one line per declared base (its reasons as the label),
        which keeps each base at its own tax whatever order the reasons come in.
        """
        if voucher.doc_type.value == "05" and len(voucher.tax_totals) > 1:
            label = "; ".join(line.description for line in voucher.lines)
            return [
                (
                    0,
                    0,
                    self._bill_line(
                        self._base_line(label, total.base),
                        partner,
                        env,
                        [(total.code, total.percentage_code)],
                    ),
                )
                for total in voucher.tax_totals
            ]
        return [
            (0, 0, self._bill_line(line, partner, env, taxes))
            for line, taxes in zip(voucher.lines, self._line_taxes(voucher))
        ]

    @api.model
    def _base_line(self, label, base):
        return ReceivedLine(
            main_code=None,
            auxiliary_code=None,
            description=label,
            quantity=Decimal(1),
            unit_price=base,
            discount=Decimal(0),
            subtotal=base,
        )

    @api.model
    def _line_taxes(self, voucher):
        """The ``(code, percentage_code)`` pairs of each line of the voucher.

        A debit note with a single tax total gives it to every reason.
        """
        if voucher.doc_type.value != "05":
            return [
                [(t.code, t.percentage_code) for t in line.taxes]
                for line in voucher.lines
            ]
        pairs = [(t.code, t.percentage_code) for t in voucher.tax_totals]
        return [list(pairs) for __ in voucher.lines]

    @api.model
    def _bill_line(self, line, partner, env, tax_pairs=()):
        company = env.company
        product = self._supplier_product(partner, line.main_code, company, env)
        taxes = env["account.tax"]
        for code, percentage_code in tax_pairs:
            found = taxes._l10n_ec_sri_find_tax(
                company, "purchase", code, percentage_code
            )
            if not found:
                raise UserError(
                    env._(
                        "%(company)s has no purchase tax for the SRI tax %(code)s, "
                        "percentage code %(percentage)s. Create it (or set its SRI "
                        "percentage code) and import the voucher again.",
                        company=company.display_name,
                        code=code,
                        percentage=percentage_code,
                    )
                )
            taxes |= found
        gross = line.quantity * line.unit_price
        discount = 0.0
        price_unit = line.unit_price
        if line.discount and gross:
            percent = (line.discount / gross * 100).quantize(Decimal("0.01"))
            if abs(gross * (1 - percent / 100) - line.subtotal) <= Decimal("0.005"):
                discount = float(percent)
            elif line.quantity:
                price_unit = line.subtotal / line.quantity  # exact, no discount
        values = {
            "name": line.description,
            "quantity": float(line.quantity),
            "price_unit": float(price_unit),
            "discount": discount,
            "tax_ids": [(6, 0, taxes.ids)],
        }
        if product:
            values["product_id"] = product.id
        elif company.l10n_ec_sri_purchase_expense_account_id:
            values["account_id"] = company.l10n_ec_sri_purchase_expense_account_id.id
        return values

    @api.model
    def _supplier_product(self, partner, code, company, env):
        if not code:
            return env["product.product"]
        info = env["product.supplierinfo"].search(
            [
                ("partner_id", "=", partner.id),
                ("product_code", "=", code),
                ("company_id", "in", (False, company.id)),
            ],
            limit=1,
        )
        return info.product_id or info.product_tmpl_id.product_variant_id

    # --- user actions --------------------------------------------------------------

    def action_retry(self):
        for row in self.filtered(
            lambda r: (
                r.state in ("pending", "rejected", "error")
                or r.state == "imported"
                and not r.move_id
            )
        ):
            row.write({"state": "pending", "attempts": 0})
            row._process()
        return True

    def action_open_bill(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "res_id": self.move_id.id,
            "view_mode": "form",
        }
