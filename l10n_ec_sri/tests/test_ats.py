import base64
import io
import zipfile
from datetime import date, timedelta

from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import SettlementCommon
from .test_reimbursement import AUTHORIZATION
from .test_voiding import VoidingMixin

BILL_AUTH = "0510202601176099992000110010020000000151234567819"


@tagged("post_install", "-at_install")
class TestAts(VoidingMixin, SettlementCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env["account.move"])
        cls.year = cls.today.year
        cls.month = "%02d" % cls.today.month
        cls.manager = cls.env["res.users"].create(
            {
                "name": "ATS Manager",
                "login": "ats_manager",
                "company_id": cls.company.id,
                "company_ids": [(6, 0, cls.company.ids)],
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("account.group_account_manager").id,
                            cls.env.ref("l10n_ec_sri.group_sri_manager").id,
                        ],
                    )
                ],
            }
        )
        cls.accountant = cls.sri_biller
        cls.period_file = "AT%s%s" % (cls.month, cls.year)

    # -- helpers ---------------------------------------------------------------------

    def export(self, user=None, **values):
        wizard = (
            self.env["l10n_ec.sri.ats.wizard"]
            .with_user(user or self.manager)
            .create({"year": self.year, "month": self.month, **values})
        )
        wizard.action_export()
        return wizard

    def xml(self, wizard):
        with zipfile.ZipFile(io.BytesIO(wizard.attachment_id.raw)) as archive:
            self.assertEqual(archive.namelist(), [self.period_file + ".xml"])
            return etree.fromstring(archive.read(self.period_file + ".xml"))

    def process(self, document):
        self.run_cron()
        self.assertEqual(document.state, "authorized")

    def authorized_invoice(self, **values):
        move = self.make_invoice(**values)
        self.process(move.l10n_ec_sri_document_id)
        return move

    def credit_note(self, invoice):
        return self.make_invoice(
            move_type="out_refund", reversed_entry_id=invoice.id, ref="Devolucion"
        )

    def bill(self, auth=BILL_AUTH, **values):
        bill = self.make_bill(post=False, **values)
        bill.l10n_ec_sri_bill_auth = auth
        bill.action_post()
        return bill

    def text(self, node, path):
        found = node.find(path)
        self.assertIsNotNone(found, path)
        return found.text

    # -- sales -----------------------------------------------------------------------

    def test_an_authorized_invoice_is_reported_in_ventas(self):
        invoice = self.authorized_invoice()
        root = self.xml(self.export())
        self.assertEqual(self.text(root, "IdInformante"), "1799000012001")
        self.assertEqual(self.text(root, "Anio"), str(self.year))
        self.assertEqual(self.text(root, "Mes"), self.month)
        # Electronic documents are listed but add nothing to the total (DIMM rule).
        self.assertEqual(self.text(root, "totalVentas"), "0.00")
        row = root.find("ventas/detalleVentas")
        self.assertEqual(self.text(row, "tpIdCliente"), "04")
        self.assertEqual(self.text(row, "idCliente"), "1700000019001")
        self.assertEqual(self.text(row, "tipoComprobante"), "18")
        self.assertEqual(self.text(row, "tipoEmision"), "E")
        self.assertEqual(self.text(row, "numeroComprobantes"), "1")
        self.assertEqual(self.text(row, "baseImpGrav"), "200.00")
        self.assertEqual(self.text(row, "montoIva"), "30.00")
        self.assertEqual(
            [f.text for f in row.findall("formasDePago/formaPago")],
            [invoice.l10n_ec_sri_payment_id.code],
        )
        self.assertEqual(
            [
                e.find("codEstab").text
                for e in root.findall("ventasEstablecimiento/ventaEst")
            ],
            ["001"],
        )

    def test_invoices_of_a_customer_are_aggregated_and_credit_notes_subtract(self):
        self.authorized_invoice()
        self.authorized_invoice(partner=self.person)
        second = self.authorized_invoice()
        credit = self.credit_note(second)
        self.process(credit.l10n_ec_sri_document_id)
        root = self.xml(self.export())
        rows = {
            (r.find("idCliente").text, r.find("tipoComprobante").text): r
            for r in root.findall("ventas/detalleVentas")
        }
        self.assertEqual(
            self.text(rows[("1700000019001", "18")], "numeroComprobantes"), "2"
        )
        self.assertEqual(
            self.text(rows[("1700000019001", "04")], "baseImpGrav"), "200.00"
        )
        self.assertEqual(self.text(rows[("1700000019", "18")], "tpIdCliente"), "05")
        self.assertEqual(self.text(root, "totalVentas"), "0.00")

    def test_sales_outside_the_month_are_not_reported(self):
        last_month = self.today.replace(day=1) - timedelta(days=1)
        self.authorized_invoice(invoice_date=last_month)
        root = self.xml(self.export())
        self.assertIsNone(root.find("ventas"))
        self.assertEqual(self.text(root, "totalVentas"), "0.00")

    def test_a_voided_invoice_is_not_a_sale_nor_an_annulled_document(self):
        move = self.authorized_invoice()
        self.void(move.l10n_ec_sri_document_id)
        wizard = self.export()
        root = self.xml(wizard)
        self.assertIsNone(root.find("ventas"))
        self.assertEqual(self.text(root, "totalVentas"), "0.00")
        self.assertIn("voided in the SRI portal", wizard.warnings)
        move.button_draft()
        move.button_cancel()
        root = self.xml(self.export())
        self.assertIsNone(root.find("ventas"))
        self.assertIsNone(root.find("anulados"))

    def test_an_invoice_the_sri_has_not_authorized_is_left_out_with_a_warning(self):
        move = self.make_invoice()
        wizard = self.export()
        self.assertIsNone(self.xml(wizard).find("ventas"))
        self.assertIn(move.display_name, wizard.warnings)
        self.assertIn("not authorized", wizard.warnings)

    def test_a_cancelled_document_the_sri_never_authorized_is_an_annulled_one(self):
        move = self.make_invoice()
        document = move.l10n_ec_sri_document_id
        document.state = "rejected"
        move.button_draft()
        move.button_cancel()
        root = self.xml(self.export())
        row = root.find("anulados/detalleAnulados")
        self.assertEqual(self.text(row, "tipoComprobante"), "01")
        self.assertEqual(self.text(row, "establecimiento"), "001")
        self.assertEqual(self.text(row, "autorizacion"), document.access_key)
        self.assertEqual(
            self.text(row, "secuencialInicio"), self.text(row, "secuencialFin")
        )

    def test_a_reimbursement_invoice_is_reported_as_type_41(self):
        invoice = self.make_invoice(
            l10n_ec_reimbursement_ids=[
                (
                    0,
                    0,
                    {
                        "supplier_id_type": "04",
                        "supplier_identification": "1760999920001",
                        "supplier_type": "02",
                        "country_code": "593",
                        "document_type": "01",
                        "establishment": "001",
                        "emission_point": "501",
                        "sequential": "000000008",
                        "issue_date": self.today,
                        "authorization_number": AUTHORIZATION,
                        "tax_ids": [
                            (0, 0, {"tax_id": self.tax_buy_iva15.id, "base": 100.0})
                        ],
                    },
                )
            ]
        )
        self.process(invoice.l10n_ec_sri_document_id)
        root = self.xml(self.export())
        self.assertEqual(self.text(root, "ventas/detalleVentas/tipoComprobante"), "41")

    def test_consumer_final_passport_and_debit_notes_are_reported_by_their_codes(self):
        final = self.env["res.partner"].create(
            {
                "name": "CONSUMIDOR FINAL",
                "vat": "9999999999999",
                "l10n_latam_identification_type_id": self.env.ref("l10n_ec.ec_ruc").id,
                "country_id": self.env.ref("base.ec").id,
            }
        )
        foreigner = self.env["res.partner"].create(
            {
                "name": "John Smith",
                "vat": "PA-12 345",
                "l10n_latam_identification_type_id": self.env.ref(
                    "l10n_latam_base.it_pass"
                ).id,
                "country_id": self.env.ref("base.us").id,
            }
        )
        small = [(10.0, 1.0, self.tax_iva15, 0.0)]
        self.process(
            self.make_invoice(lines=small, partner=final).l10n_ec_sri_document_id
        )
        self.process(
            self.make_invoice(lines=small, partner=foreigner).l10n_ec_sri_document_id
        )
        invoice = self.authorized_invoice()
        debit = self.make_invoice(
            [(30.0, 1.0, self.tax_iva15, 0.0)], debit_origin_id=invoice.id
        )
        self.process(debit.l10n_ec_sri_document_id)
        root = self.xml(self.export())
        rows = {
            r.find("tpIdCliente").text: r for r in root.findall("ventas/detalleVentas")
        }
        self.assertIsNone(rows["07"].find("parteRelVtas"))
        self.assertEqual(self.text(rows["06"], "idCliente"), "PA12345")
        self.assertEqual(self.text(rows["06"], "denoCli"), "John Smith")
        types = {
            r.find("tipoComprobante").text for r in root.findall("ventas/detalleVentas")
        }
        self.assertIn("05", types)

    def test_every_document_that_cannot_be_mapped_is_listed_by_name(self):
        invoice = self.authorized_invoice()
        self.buyer.vat = False  # the customer loses its identification afterwards
        bill = self.bill()
        bill.l10n_ec_sri_bill_auth = False
        with self.assertRaises(UserError) as caught:
            self.export()
        message = str(caught.exception)
        self.assertIn(invoice.display_name, message)
        self.assertIn(bill.display_name, message)
        self.assertIn("no identification", message)

    # -- purchases -------------------------------------------------------------------

    def test_a_vendor_bill_is_reported_in_compras(self):
        bill = self.bill()
        root = self.xml(self.export())
        row = root.find("compras/detalleCompras")
        self.assertEqual(self.text(row, "codSustento"), "01")
        self.assertEqual(self.text(row, "tpIdProv"), "01")
        self.assertEqual(self.text(row, "idProv"), "1760999920001")
        self.assertEqual(self.text(row, "tipoComprobante"), "01")
        self.assertEqual(
            self.text(row, "fechaRegistro"), self.today.strftime("%d/%m/%Y")
        )
        self.assertEqual(self.text(row, "establecimiento"), "002")
        self.assertEqual(self.text(row, "puntoEmision"), "001")
        self.assertEqual(
            self.text(row, "secuencial"), str(int(bill.l10n_latam_document_number[-9:]))
        )
        self.assertEqual(self.text(row, "autorizacion"), BILL_AUTH)
        self.assertEqual(self.text(row, "baseImpGrav"), "200.00")
        self.assertEqual(self.text(row, "montoIva"), "30.00")
        self.assertIsNone(row.find("air"))
        self.assertIsNone(row.find("estabRetencion1"))

    def test_a_withheld_bill_reports_its_comprobante_de_retencion(self):
        bill = self.bill()
        self.withhold(bill, income=self.wh_income, vat=self.wh_vat30)
        withhold = bill.l10n_ec_withhold_ids
        self.process(withhold.l10n_ec_sri_document_id)
        root = self.xml(self.export())
        row = root.find("compras/detalleCompras")
        air = row.find("air/detalleAir")
        self.assertEqual(self.text(air, "codRetAir"), "303")
        self.assertEqual(self.text(air, "baseImpAir"), "200.00")
        self.assertEqual(self.text(air, "porcentajeAir"), "10.00")
        self.assertEqual(self.text(air, "valRetAir"), "20.00")
        self.assertEqual(self.text(row, "valorRetBienes"), "9.00")
        self.assertEqual(self.text(row, "estabRetencion1"), "001")
        self.assertEqual(self.text(row, "ptoEmiRetencion1"), "003")
        self.assertEqual(
            self.text(row, "autRetencion1"),
            withhold.l10n_ec_sri_document_id.authorization_number,
        )

    def test_a_withholding_the_sri_has_not_authorized_is_not_reported(self):
        bill = self.bill()
        self.withhold(bill, income=self.wh_income)
        wizard = self.export()
        row = self.xml(wizard).find("compras/detalleCompras")
        self.assertIsNone(row.find("air"))
        self.assertIn("withholding not authorized", wizard.warnings)

    def test_the_tax_support_of_the_bill_is_reported(self):
        self.bill().l10n_ec_sri_support_code = "02"
        root = self.xml(self.export())
        self.assertEqual(self.text(root, "compras/detalleCompras/codSustento"), "02")

    def test_our_own_settlement_is_a_purchase_with_its_authorization(self):
        settlement = self.make_settlement(invoice_date=self.today)
        self.process(settlement.l10n_ec_sri_document_id)
        root = self.xml(self.export())
        row = root.find("compras/detalleCompras")
        self.assertEqual(self.text(row, "tipoComprobante"), "03")
        self.assertEqual(self.text(row, "tpIdProv"), "02")
        self.assertEqual(
            self.text(row, "autorizacion"),
            settlement.l10n_ec_sri_document_id.authorization_number,
        )

    def test_a_supplier_credit_note_names_the_bill_it_modifies(self):
        bill = self.bill()
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=bill.ids)
            .create({"reason": "Devolucion", "journal_id": bill.journal_id.id})
        )
        credit = self.env["account.move"].browse(wizard.reverse_moves()["res_id"])
        credit.write(
            {
                "l10n_latam_document_type_id": self.env.ref("l10n_ec.ec_dt_04").id,
                "l10n_latam_document_number": "002-001-000000900",
                "l10n_ec_sri_bill_auth": BILL_AUTH[:-1] + "9",
                "invoice_date": self.today,
            }
        )
        credit.action_post()
        root = self.xml(self.export())
        rows = {
            r.find("tipoComprobante").text: r
            for r in root.findall("compras/detalleCompras")
        }
        note = rows["04"]
        self.assertEqual(self.text(note, "docModificado"), "01")
        self.assertEqual(self.text(note, "autModificado"), BILL_AUTH)

    def test_a_support_type_the_document_type_does_not_allow_stops_the_export(self):
        # Tabla 5: support 10 (dividends) is only valid for type 19, not an invoice.
        self.bill().l10n_ec_sri_support_code = "10"
        with self.assertRaisesRegex(UserError, "not allowed for document type"):
            self.export()

    def test_a_bill_without_a_supplier_authorization_stops_the_export(self):
        self.bill(auth=False)
        with self.assertRaisesRegex(UserError, "supplier authorization number"):
            self.export()

    def test_the_supplier_authorization_must_have_a_valid_length(self):
        bill = self.bill()
        for bad in ("123", "1" * 11, "12345abcde"):
            with self.assertRaises(ValidationError):
                bill.l10n_ec_sri_bill_auth = bad
        bill.l10n_ec_sri_bill_auth = "1" * 37
        self.assertEqual(bill.l10n_ec_sri_bill_auth, "1" * 37)

    def test_the_withholding_wizard_proposes_the_bill_authorization_and_support(self):
        bill = self.bill()
        bill.l10n_ec_sri_support_code = "07"
        wizard = self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})
        self.assertEqual(wizard.support_auth, BILL_AUTH)
        self.assertEqual(wizard.support_code, "07")

    def test_reimbursement_purchases_are_left_out_with_a_warning(self):
        bill = self.bill(
            l10n_latam_document_type_id=self.env.ref("l10n_ec.ec_dt_41").id
        )
        wizard = self.export()
        self.assertIsNone(self.xml(wizard).find("compras"))
        self.assertIn(bill.display_name, wizard.warnings)

    # -- access, company, file -------------------------------------------------------

    def test_only_accounting_managers_can_export(self):
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.ats.wizard"].with_user(self.accountant).create(
                {"year": self.year, "month": self.month}
            )
        wizard = self.env["l10n_ec.sri.ats.wizard"].create(
            {"year": self.year, "month": self.month}
        )
        user = self.env["res.users"].create(
            {
                "name": "Plain",
                "login": "plain_ats",
                "company_id": self.company.id,
                "company_ids": [(6, 0, self.company.ids)],
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        with self.assertRaises(AccessError):
            wizard.with_user(user).action_export()

    def test_the_company_must_be_one_the_user_is_working_in(self):
        other = self.env["res.company"].create(
            {"name": "Other EC", "country_id": self.env.ref("base.ec").id}
        )
        wizard = (
            self.env["l10n_ec.sri.ats.wizard"]
            .with_user(self.manager)
            .create({"year": self.year, "month": self.month, "company_id": other.id})
        )
        with self.assertRaises(AccessError):
            wizard.action_export()

    def test_an_invalid_company_ruc_is_explained(self):
        # Odoo's own RUC check refuses the value through the ORM.
        self.env.cr.execute(
            "UPDATE res_partner SET vat = '1799000012' WHERE id = %s",
            [self.company.partner_id.id],
        )
        self.company.partner_id.invalidate_recordset(["vat"])
        self.company.invalidate_recordset(["vat"])
        with self.assertRaisesRegex(UserError, "13 digits"):
            self.export()

    def test_the_file_is_a_zip_named_for_the_period_and_downloads(self):
        self.authorized_invoice()
        wizard = self.export()
        self.assertEqual(wizard.file_name, self.period_file + ".zip")
        self.assertEqual(wizard.state, "done")
        action = wizard.with_user(self.manager).action_download()
        self.assertEqual(
            action["url"], "/web/content/%s?download=true" % wizard.attachment_id.id
        )
        self.assertTrue(base64.b64decode(wizard.attachment_id.datas).startswith(b"PK"))

    def test_the_default_period_is_the_previous_month(self):
        year, month = self.env["l10n_ec.sri.ats.wizard"]._default_period()
        today = date.today()
        expected = (
            (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        )
        self.assertEqual((year, int(month)), expected)

    def test_download_needs_a_generated_file(self):
        wizard = (
            self.env["l10n_ec.sri.ats.wizard"]
            .with_user(self.manager)
            .create({"year": self.year, "month": self.month})
        )
        with self.assertRaisesRegex(UserError, "Generate the ATS first"):
            wizard.action_download()
