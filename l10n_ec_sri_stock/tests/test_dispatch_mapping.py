from decimal import Decimal

from lxml import etree
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from sri_ec.access_key import parse_access_key

from .common import DispatchCommon

SUPPORT_QUERY_BUDGET = 3  # one search for the whole batch, not one per delivery


@tagged("post_install", "-at_install")
class TestDispatchMapping(DispatchCommon):
    def _xml(self, picking):
        return etree.fromstring(picking.l10n_ec_sri_document_id._get_signed_xml())

    # -- issuing ---------------------------------------------------------------------

    def test_issue_signs_a_guia_numbered_by_the_picking_type_series(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.state, "signed")
        self.assertEqual(doc.doc_type, "06")
        self.assertEqual(doc.picking_id, picking)
        self.assertFalse(doc.move_id)
        self.assertEqual(doc.company_id, self.company)
        self.assertEqual(picking.l10n_ec_sri_dispatch_number, "001-005-000000001")
        self.assertEqual(picking.l10n_ec_sri_dispatch_date, self.today)
        parsed = parse_access_key(doc.access_key)
        self.assertEqual(parsed.doc_type.value, "06")
        self.assertEqual(doc.access_key[24:30], "001005")
        self.assertEqual(doc.access_key[30:39], "000000001")
        root = self._xml(picking)
        self.assertEqual(etree.QName(root).localname, "guiaRemision")
        self.assertEqual(root.findtext(".//infoTributaria/codDoc"), "06")
        self.assertIn(b"<ds:Signature", doc.signed_attachment_id.raw)
        self.assertEqual(self.fake.received, {}, "nothing is sent inside the click")

    def test_the_core_guide_carries_carrier_transport_and_recipient(self):
        picking = self.make_guide()
        root = self._xml(picking)
        self.assertEqual(root.findtext(".//rucTransportista"), "1700000019")
        self.assertEqual(root.findtext(".//tipoIdentificacionTransportista"), "05")
        self.assertEqual(root.findtext(".//razonSocialTransportista"), "Juan Perez")
        self.assertEqual(root.findtext(".//placa"), "PBA-1234")
        self.assertEqual(
            root.findtext(".//fechaIniTransporte"), self.today.strftime("%d/%m/%Y")
        )
        self.assertIn("Calle Falsa S12-34", root.findtext(".//dirPartida"))
        self.assertEqual(
            root.findtext(".//identificacionDestinatario"), "1700000019001"
        )
        self.assertEqual(
            root.findtext(".//razonSocialDestinatario"), "Cliente Pruebas S.A."
        )
        self.assertIn(
            "Calle Falsa y Calle Inventada", root.findtext(".//dirDestinatario")
        )
        self.assertEqual(root.findtext(".//motivoTraslado"), "Venta")
        self.assertEqual(
            root.findtext(".//destinatario/detalles/detalle/codigoInterno"), "LAP-14"
        )
        self.assertEqual(
            root.findtext(".//destinatario/detalles/detalle/descripcion"), "Laptop 14"
        )
        self.assertEqual(
            root.findtext(".//destinatario/detalles/detalle/cantidad"), "2.00"
        )
        self.assertIsNone(root.find(".//codDocSustento"))

    def test_the_core_document_has_the_issuer_and_the_series(self):
        picking = self.make_guide()
        core = picking._l10n_ec_sri_core_document()
        self.assertEqual(core.doc_type.value, "06")
        self.assertEqual(core.establishment, "001")
        self.assertEqual(core.emission_point, "005")
        self.assertEqual(int(core.sequential), 1)
        self.assertEqual(core.issue_date, self.today)
        self.assertEqual(core.issuer.ruc, "1799000012001")
        self.assertIn("Calle Falsa", core.issuer.establishment_address)
        recipient = core.recipients[0]
        self.assertEqual(recipient.items[0].quantity, Decimal("2"))

    def test_quantities_of_the_same_product_are_added_up_and_zero_lines_skipped(self):
        mouse = self.env["product.product"].create(
            {"name": "Mouse", "default_code": "MOU-1", "type": "consu"}
        )
        picking = self.make_delivery(validate=False, **self.transport())
        first = picking.move_ids
        first.copy({"picking_id": picking.id, "product_uom_qty": 1.5})
        first.copy({"picking_id": picking.id, "product_id": mouse.id})
        self.validate(picking)
        picking.move_ids.filtered(lambda m: m.product_id == mouse).quantity = 0.0
        picking.l10n_ec_sri_dispatch_number = "001-005-000000001"
        picking.l10n_ec_sri_dispatch_date = self.today
        items = picking._l10n_ec_sri_core_document().recipients[0].items
        self.assertEqual(
            [(i.internal_code, i.quantity) for i in items],
            [("LAP-14", Decimal("3.5"))],
        )

    def test_quantities_are_added_in_the_product_unit_never_across_uoms(self):
        dozen = self.env.ref("uom.product_uom_dozen")
        picking = self.make_delivery(validate=False, quantity=1.0, **self.transport())
        picking.move_ids.copy(
            {"picking_id": picking.id, "product_uom": dozen.id, "product_uom_qty": 2}
        )
        self.validate(picking)
        picking.l10n_ec_sri_dispatch_number = "001-005-000000001"
        picking.l10n_ec_sri_dispatch_date = self.today
        items = picking._l10n_ec_sri_core_document().recipients[0].items
        self.assertEqual(
            [(i.internal_code, i.quantity) for i in items],
            [("LAP-14", Decimal("25"))],
            "1 unit + 2 dozen = 25 units, not 3",
        )

    # -- numbering -------------------------------------------------------------------

    def test_numbers_are_consecutive_per_picking_type_and_never_skip(self):
        first = self.make_guide()
        second = self.make_guide()
        self.assertEqual(second.l10n_ec_sri_dispatch_number, "001-005-000000002")
        broken = self.make_delivery(**self.transport(l10n_ec_sri_plate=False))
        with self.assertRaises(UserError):
            broken.action_l10n_ec_sri_issue_dispatch()
        self.assertEqual(self.out_type.l10n_ec_sri_last_sequential, 2)
        third = self.make_guide()
        self.assertEqual(third.l10n_ec_sri_dispatch_number, "001-005-000000003")
        self.assertEqual(first.l10n_ec_sri_dispatch_number, "001-005-000000001")

    def test_the_series_starts_after_the_last_number_the_company_already_used(self):
        self.out_type.l10n_ec_sri_last_sequential = 120
        picking = self.make_guide()
        self.assertEqual(picking.l10n_ec_sri_dispatch_number, "001-005-000000121")

    def test_a_guia_and_an_invoice_do_not_share_a_sequence(self):
        invoice = self.make_invoice()
        picking = self.make_guide()
        self.assertEqual(invoice.l10n_latam_document_number[-9:], "000000001")
        self.assertEqual(picking.l10n_ec_sri_dispatch_number[-9:], "000000001")

    # -- validation -------------------------------------------------------------------

    def _refused(self, picking, pattern):
        with self.assertRaisesRegex(UserError, pattern):
            picking.action_l10n_ec_sri_issue_dispatch()
        self.assertFalse(picking.l10n_ec_sri_document_id)
        self.assertFalse(picking.l10n_ec_sri_dispatch_number)

    def test_the_carrier_is_required(self):
        self._refused(
            self.make_delivery(**self.transport(l10n_ec_sri_carrier_id=False)),
            "carrier",
        )

    def test_the_carrier_needs_an_identification(self):
        nameless = self.env["res.partner"].create({"name": "Transportista sin RUC"})
        self._refused(
            self.make_delivery(**self.transport(l10n_ec_sri_carrier_id=nameless.id)),
            "Transportista sin RUC",
        )

    def test_the_plate_is_required(self):
        self._refused(
            self.make_delivery(**self.transport(l10n_ec_sri_plate=False)), "plate"
        )

    def test_both_transport_dates_are_required(self):
        self._refused(
            self.make_delivery(**self.transport(l10n_ec_sri_transport_start=False)),
            "start date",
        )
        self._refused(
            self.make_delivery(**self.transport(l10n_ec_sri_transport_end=False)),
            "end date",
        )

    def test_the_transport_cannot_start_before_the_issue_date(self):
        yesterday = fields.Date.subtract(self.today, days=1)
        self._refused(
            self.make_delivery(
                **self.transport(
                    l10n_ec_sri_transport_start=yesterday,
                    l10n_ec_sri_transport_end=self.today,
                )
            ),
            "transport_start cannot be before the issue_date",
        )

    def test_the_transport_cannot_end_before_it_starts(self):
        self._refused(
            self.make_delivery(
                **self.transport(
                    l10n_ec_sri_transport_end=fields.Date.subtract(self.today, days=1)
                )
            ),
            "transport_end cannot be before transport_start",
        )

    def test_the_picking_must_be_done(self):
        picking = self.make_delivery(validate=False, **self.transport())
        with self.assertRaisesRegex(UserError, "validated"):
            picking.action_l10n_ec_sri_issue_dispatch()

    def test_only_enabled_outgoing_types_issue(self):
        self.out_type.l10n_ec_sri_dispatch_enabled = False
        picking = self.make_delivery(**self.transport())
        with self.assertRaisesRegex(UserError, "not enabled"):
            picking.action_l10n_ec_sri_issue_dispatch()
        self.assertFalse(picking.l10n_ec_sri_dispatch_enabled)

    def test_the_recipient_needs_an_identification(self):
        nameless = self.env["res.partner"].create(
            {"name": "Cliente sin RUC", "street": "Calle 1", "city": "Quito"}
        )
        self._refused(
            self.make_delivery(partner=nameless, **self.transport()), "Cliente sin RUC"
        )

    def test_the_recipient_is_required(self):
        picking = self.make_delivery(**self.transport())
        picking.partner_id = False
        self._refused(picking, "recipient")

    def test_a_delivery_without_delivered_quantities_is_refused(self):
        picking = self.make_delivery(**self.transport())
        picking.move_ids.quantity = 0.0
        self._refused(picking, "delivered")

    def test_a_guia_is_issued_once(self):
        picking = self.make_guide()
        with self.assertRaisesRegex(UserError, "already"):
            picking.action_l10n_ec_sri_issue_dispatch()

    def test_issuing_needs_an_active_certificate(self):
        self.certificate.is_active = False
        self.addCleanup(self.certificate.write, {"is_active": True})
        picking = self.make_delivery(**self.transport())
        self._refused(picking, "certificate")

    def test_the_company_needs_an_address_for_the_departure(self):
        self.warehouse.partner_id.write({"street": False, "city": False})
        self.company.partner_id.write({"street": False})
        self.addCleanup(self.company.partner_id.write, {"street": "Calle Falsa 123"})
        picking = self.make_delivery(**self.transport())
        self._refused(picking, "address")

    # -- the supporting invoice -----------------------------------------------------------

    def test_the_support_document_is_the_invoice_of_the_same_origin(self):
        invoice = self.make_invoice(invoice_origin="S00042")
        doc = self.process(invoice.l10n_ec_sri_document_id)
        picking = self.make_delivery(origin="S00042", **self.transport())
        self.assertEqual(picking.l10n_ec_sri_support_move_id, invoice)
        picking.action_l10n_ec_sri_issue_dispatch()
        root = self._xml(picking)
        self.assertEqual(root.findtext(".//codDocSustento"), "01")
        self.assertEqual(
            root.findtext(".//numDocSustento"), invoice.l10n_latam_document_number
        )
        self.assertEqual(
            root.findtext(".//numAutDocSustento"), doc.authorization_number
        )
        self.assertEqual(
            root.findtext(".//fechaEmisionDocSustento"),
            invoice.invoice_date.strftime("%d/%m/%Y"),
        )

    def test_an_unauthorized_invoice_is_supported_without_authorization_number(self):
        invoice = self.make_invoice()
        picking = self.make_delivery(
            l10n_ec_sri_support_move_id=invoice.id, **self.transport()
        )
        picking.action_l10n_ec_sri_issue_dispatch()
        root = self._xml(picking)
        self.assertEqual(root.findtext(".//codDocSustento"), "01")
        self.assertIsNone(root.find(".//numAutDocSustento"))

    def test_no_support_document_when_the_origin_matches_nothing_or_many(self):
        self.make_invoice(invoice_origin="S00050")
        self.make_invoice(invoice_origin="S00050")
        self.assertFalse(
            self.make_delivery(
                origin="S00050", **self.transport()
            ).l10n_ec_sri_support_move_id
        )
        self.assertFalse(
            self.make_delivery(
                origin="S99999", **self.transport()
            ).l10n_ec_sri_support_move_id
        )
        self.assertFalse(
            self.make_delivery(**self.transport()).l10n_ec_sri_support_move_id
        )

    def test_a_draft_invoice_cannot_support_the_guia(self):
        draft = self.make_invoice(post=False)
        picking = self.make_delivery(
            l10n_ec_sri_support_move_id=draft.id, **self.transport()
        )
        self._refused(picking, "number")

    def test_a_support_invoice_dated_after_the_guia_is_refused(self):
        later = self.make_invoice(invoice_date=fields.Date.add(self.today, days=3))
        picking = self.make_delivery(
            l10n_ec_sri_support_move_id=later.id, **self.transport()
        )
        self._refused(picking, "support_doc_date")

    def test_a_type_without_dispatch_guides_never_looks_for_an_invoice(self):
        self.make_invoice(invoice_origin="S00060")
        self.out_type.l10n_ec_sri_dispatch_enabled = False
        picking = self.make_delivery(origin="S00060", **self.transport())
        self.assertFalse(picking.l10n_ec_sri_support_move_id)
        self.out_type.l10n_ec_sri_dispatch_enabled = True
        self.assertTrue(picking.l10n_ec_sri_support_move_id)

    def test_the_support_lookup_never_crosses_customers(self):
        other = self.buyer.copy({"name": "Otro Cliente S.A.", "vat": "1790012345001"})
        mine = self.make_invoice(invoice_origin="S00100")
        theirs = self.make_invoice(invoice_origin="S00100", partner=other)
        picking = self.make_delivery(origin="S00100", **self.transport())
        self.assertEqual(picking.l10n_ec_sri_support_move_id, mine)
        picking = self.make_delivery(partner=other, origin="S00100", **self.transport())
        self.assertEqual(picking.l10n_ec_sri_support_move_id, theirs)
        third = self.buyer.copy({"name": "Tercero S.A.", "vat": "1799000101001"})
        picking = self.make_delivery(partner=third, origin="S00100", **self.transport())
        self.assertFalse(picking.l10n_ec_sri_support_move_id)

    def test_the_support_lookup_never_crosses_companies(self):
        self.make_invoice(invoice_origin="S00101")
        company2 = self.env["res.company"].create({"name": "Otra Empresa S.A."})
        other_type = (
            self.env["stock.warehouse"]
            .search([("company_id", "=", company2.id)], limit=1)
            .out_type_id
        )
        other_type.write(
            {
                "l10n_ec_sri_dispatch_enabled": True,
                "l10n_ec_sri_entity": "001",
                "l10n_ec_sri_emission": "005",
            }
        )
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": other_type.id,
                "partner_id": self.buyer.id,
                "origin": "S00101",
                "location_id": other_type.default_location_src_id.id,
                "location_dest_id": self.customer_location.id,
            }
        )
        self.assertEqual(picking.company_id, company2)
        self.assertTrue(picking.l10n_ec_sri_dispatch_enabled)
        self.assertFalse(picking.l10n_ec_sri_support_move_id)

    def test_only_posted_invoices_are_proposed(self):
        self.make_invoice(invoice_origin="S00102", post=False)
        picking = self.make_delivery(origin="S00102", **self.transport())
        self.assertFalse(picking.l10n_ec_sri_support_move_id, "draft invoice")
        invoice = self.make_invoice(invoice_origin="S00102")
        picking = self.make_delivery(origin="S00102", **self.transport())
        self.assertEqual(picking.l10n_ec_sri_support_move_id, invoice)

    def test_toggling_the_dispatch_flag_keeps_a_manual_support_document(self):
        invoice = self.make_invoice()
        picking = self.make_delivery(
            l10n_ec_sri_support_move_id=invoice.id, **self.transport()
        )
        for flag in (False, True):
            self.out_type.l10n_ec_sri_dispatch_enabled = flag
            self.assertEqual(picking.l10n_ec_sri_support_move_id, invoice, flag)

    def test_the_support_proposal_is_computed_in_a_batch(self):
        for number in range(3):
            self.make_invoice(invoice_origin="S02%03d" % number)
        pickings = self.env["stock.picking"]
        for number in range(12):
            pickings |= self.make_delivery(
                validate=False, origin="S02%03d" % (number % 6), **self.transport()
            )
        pickings.invalidate_recordset()
        with self.assertQueryCount(SUPPORT_QUERY_BUDGET):
            pickings._compute_l10n_ec_sri_support_move_id()
        self.assertEqual(
            len(pickings.filtered("l10n_ec_sri_support_move_id")), 6, "S02000-S02002"
        )

    def test_a_delivery_from_a_confirmed_sale_order_proposes_its_invoice(self):
        if "sale.order" not in self.env:
            self.skipTest("sale_stock is not installed in this test database")
        # The test user is an accountant: the sale side runs as the salesperson would.
        order = (
            self.env["sale.order"]
            .sudo()
            .create(
                {
                    "partner_id": self.buyer.id,
                    "warehouse_id": self.warehouse.id,
                    "order_line": [
                        (0, 0, {"product_id": self.product.id, "product_uom_qty": 2})
                    ],
                }
            )
        )
        order.action_confirm()
        picking = self.env["stock.picking"].browse(order.picking_ids.ids)
        self.assertEqual(picking.picking_type_id, self.out_type)
        self.assertFalse(picking.l10n_ec_sri_support_move_id, "no invoice yet")
        invoice = order._create_invoices()
        invoice.action_post()
        self.assertEqual(invoice.invoice_origin, order.name)
        self.assertEqual(picking.origin, order.name)
        self.validate(picking)
        self.assertEqual(picking.l10n_ec_sri_support_move_id, invoice)
