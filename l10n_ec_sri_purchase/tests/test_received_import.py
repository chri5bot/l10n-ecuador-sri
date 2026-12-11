"""S7 and S9: the import wizard, the SRI check and the rejections."""

import base64
import io
import zipfile
from unittest.mock import patch

from odoo.addons.l10n_ec_sri_purchase.models import sri_received_document as inbox
from odoo.exceptions import UserError
from odoo.tests import tagged
from sri_ec.access_key import is_valid_access_key, mod11_check_digit
from sri_ec.received import FetchResult, FetchStatus

from .common import (
    ReceivedCommon,
    credit_note_xml,
    debit_note_xml,
    invoice_xml,
    make_key,
)

MODEL = "odoo.addons.l10n_ec_sri_purchase.models.sri_received_document"
WIZARD = "odoo.addons.l10n_ec_sri_purchase.wizard.sri_received_import_wizard"


def key_with_digit(key, index, digit):
    """``key`` with one digit changed and the check digit recomputed (still mod-11 valid)."""
    body = key[:index] + digit + key[index + 1 : 48]
    return body + mod11_check_digit(body)


@tagged("post_install", "-at_install")
class TestImportWizard(ReceivedCommon):
    def wizard(self, files=(), report=None, keys=None):
        attachments = [(0, 0, {"name": name, "raw": data}) for name, data in files]
        values = {"xml_file_ids": attachments, "access_keys": keys}
        if report is not None:
            values.update(
                report_file=base64.b64encode(report.encode()), report_filename="rec.txt"
            )
        return self.env["l10n_ec.sri.received.import.wizard"].create(values)

    def run_wizard(self, **kwargs):
        wizard = self.wizard(**kwargs)
        wizard.action_import()
        return wizard

    def zip_of(self, *xmls):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for index, xml in enumerate(xmls):
                archive.writestr("voucher-%s.xml" % index, xml)
        return buffer.getvalue()

    # -- the three inputs -------------------------------------------------------------

    def test_xml_files_are_parsed_and_checked_at_the_sri(self):
        key, xml = invoice_xml()
        self.register(key, xml)
        wizard = self.run_wizard(files=[("factura.xml", xml.encode())])
        self.assertEqual(wizard.state, "done")
        self.assertEqual(wizard.result_ids.state, "imported")
        self.assertIn("Imported: 1", wizard.summary)
        self.assertEqual(wizard.result_ids.move_id.state, "draft")

    def test_a_voucher_the_sri_does_not_know_is_rejected(self):
        __, xml = invoice_xml()  # never registered in the fake SRI
        wizard = self.run_wizard(files=[("factura.xml", xml.encode())])
        self.assertEqual(wizard.result_ids.state, "rejected")
        self.assertFalse(wizard.result_ids.move_id)
        self.assertIn("Rejected: 1", wizard.summary)
        self.assertIn("no authorization", wizard.summary)

    def test_a_zip_of_xml_files_is_unpacked(self):
        entries = []
        for sequential in (31, 32):
            key, xml = invoice_xml(sequential=sequential)
            self.register(key, xml)
            entries.append(xml)
        wizard = self.run_wizard(files=[("recibidos.zip", self.zip_of(*entries))])
        self.assertEqual(len(wizard.result_ids), 2)
        self.assertEqual(set(wizard.result_ids.mapped("state")), {"imported"})
        self.assertIn("Imported: 2", wizard.summary)

    def test_the_report_text_lists_the_keys_to_fetch(self):
        keys = []
        for sequential in (41, 42):
            key, xml = invoice_xml(sequential=sequential)
            self.register(key, xml)
            keys.append(key)
        report = "RUC;RAZON;CLAVE\n1760999920001;Proveedor;%s\n;;%s\n" % tuple(keys)
        wizard = self.run_wizard(report=report)
        self.assertEqual(wizard.result_ids.mapped("access_key"), keys)
        self.assertEqual(set(wizard.result_ids.mapped("state")), {"imported"})

    def test_a_latin_1_report_is_read_too(self):
        key, xml = invoice_xml(sequential=43)
        self.register(key, xml)
        wizard = self.wizard()
        wizard.report_file = base64.b64encode(("Razón;%s\n" % key).encode("latin-1"))
        wizard.action_import()
        self.assertEqual(wizard.result_ids.state, "imported")

    def test_pasted_keys_are_fetched_and_the_xml_is_stored(self):
        key, xml = invoice_xml(sequential=44)
        self.register(key, xml)
        wizard = self.run_wizard(keys="  %s\nnot a key 123 " % key)
        row = wizard.result_ids
        self.assertEqual(row.state, "imported")
        self.assertEqual(row.xml_attachment_id.raw.decode().strip(), xml.strip())

    def test_the_three_inputs_combine_without_repeating_a_key(self):
        key1, xml1 = invoice_xml(sequential=51)
        key2, xml2 = invoice_xml(sequential=52)
        key3, xml3 = invoice_xml(sequential=53)
        for key, xml in ((key1, xml1), (key2, xml2), (key3, xml3)):
            self.register(key, xml)
        wizard = self.run_wizard(
            files=[("one.xml", xml1.encode())],
            report="x %s %s" % (key1, key2),
            keys=key3,
        )
        self.assertEqual(
            sorted(wizard.result_ids.mapped("access_key")), sorted([key1, key2, key3])
        )
        self.assertEqual(
            self.Received.search_count([("access_key", "in", [key1, key2, key3])]), 3
        )

    def test_nothing_to_import_is_an_error(self):
        with self.assertRaises(UserError):
            self.wizard().action_import()

    def test_files_that_are_not_xml_are_reported(self):
        wizard = self.run_wizard(files=[("notes.pdf", b"%PDF-1.4 binary")])
        self.assertFalse(wizard.result_ids)
        self.assertIn("notes.pdf", wizard.summary)
        self.assertIn("Rejected: 1", wizard.summary)

    def test_an_unreadable_xml_is_reported_without_stopping_the_others(self):
        key, xml = invoice_xml(sequential=54)
        self.register(key, xml)
        wizard = self.run_wizard(
            files=[("broken.xml", b"<factura><oops"), ("ok.xml", xml.encode())]
        )
        self.assertEqual(wizard.result_ids.state, "imported")
        self.assertIn("broken.xml", wizard.summary)

    def test_an_oversized_zip_is_refused(self):
        __, xml = invoice_xml()
        with patch(WIZARD + ".MAX_ZIP_ENTRIES", 1), self.assertRaises(UserError):
            self.run_wizard(files=[("big.zip", self.zip_of(xml, xml))])

    def test_the_uploaded_attachments_do_not_pile_up(self):
        key, xml = invoice_xml(sequential=55)
        self.register(key, xml)
        wizard = self.wizard(files=[("f.xml", xml.encode())])
        uploaded = wizard.xml_file_ids
        wizard.action_import()
        self.assertFalse(uploaded.exists())

    def test_invoicing_users_can_run_the_wizard(self):
        key, xml = invoice_xml(sequential=56)
        self.register(key, xml)
        wizard = (
            self.env["l10n_ec.sri.received.import.wizard"]
            .with_user(self.accountant)
            .create({"access_keys": key})
        )
        wizard.action_import()
        self.assertEqual(wizard.result_ids.state, "imported")

    # -- S9: rejections ---------------------------------------------------------------

    def test_a_voucher_for_another_buyer_is_rejected(self):
        key, xml = invoice_xml(sequential=61, buyer="1700000019001")
        self.register(key, xml)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "rejected")
        self.assertEqual(
            outcome.row.messages,
            "This voucher was not issued to %s." % self.company.display_name,
        )
        self.assertFalse(outcome.row.move_id)

    def test_the_buyer_may_be_the_cedula_of_the_company_ruc(self):
        key, xml = invoice_xml(sequential=62, buyer=self.company.vat[:10])
        self.register(key, xml)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "imported")

    def test_a_company_without_ruc_cannot_import(self):
        key, xml = invoice_xml(sequential=63)
        self.register(key, xml)
        self.company.vat = False
        self.company.partner_id.vat = False
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "error")
        self.assertIn("RUC", outcome.row.messages)

    def test_the_same_xml_twice_is_a_duplicate(self):
        key, xml = invoice_xml(sequential=64)
        self.register(key, xml)
        (first,) = self.receive([("f.xml", xml.encode())])
        (second,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual((first.kind, second.kind), ("imported", "duplicate"))
        self.assertEqual(second.row, first.row)
        self.assertEqual(self.Received.search_count([("access_key", "=", key)]), 1)
        self.assertEqual(
            self.env["account.move"].search_count(
                [("l10n_ec_sri_bill_auth", "=", key)]
            ),
            1,
        )

    def test_the_wizard_summary_counts_duplicates(self):
        key, xml = invoice_xml(sequential=65)
        self.register(key, xml)
        self.run_wizard(files=[("f.xml", xml.encode())])
        wizard = self.run_wizard(files=[("f.xml", xml.encode())])
        self.assertIn("Duplicates: 1", wizard.summary)
        self.assertNotIn("Imported", wizard.summary)

    def test_a_key_already_on_a_vendor_bill_is_a_duplicate_linking_it(self):
        key, xml = invoice_xml(sequential=66)
        self.register(key, xml)
        manual = self.make_bill(post=False)
        manual.l10n_ec_sri_bill_auth = key
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "duplicate")
        self.assertEqual(outcome.row.move_id, manual)
        self.assertEqual(outcome.kind, "duplicate")

    def test_a_voucher_not_authorized_at_the_sri_is_rejected_with_its_messages(self):
        key, xml = invoice_xml(sequential=67)
        self.register(key, xml, authorized=False)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "rejected")
        self.assertTrue(outcome.row.messages)
        self.assertFalse(outcome.row.move_id)

    def test_a_rejected_voucher_can_be_retried(self):
        key, xml = invoice_xml(sequential=68)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "rejected")
        self.register(key, xml)
        outcome.row.action_retry()
        self.assertEqual(outcome.row.state, "imported")
        outcome.row.action_retry()  # imported rows are left alone
        self.assertEqual(outcome.row.state, "imported")

    # -- the online check -------------------------------------------------------------

    def test_without_the_online_check_the_xml_is_trusted(self):
        self.company.l10n_ec_sri_purchase_online_check = False
        __, xml = invoice_xml(sequential=71)  # not served by the fake SRI
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "imported")
        self.assertIn("Not checked", outcome.row.messages or "")

    def test_without_the_online_check_a_wrong_buyer_is_still_rejected(self):
        self.company.l10n_ec_sri_purchase_online_check = False
        __, xml = invoice_xml(sequential=72, buyer="1700000019001")
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.state, "rejected")

    def test_with_the_online_check_the_inbox_keeps_the_sri_xml_not_the_upload(self):
        key, xml = invoice_xml(sequential=74)
        self.register(key, xml)
        forged = xml.replace("Proveedora de Pruebas S.A.", "FORJADO S.A.")
        self.assertNotEqual(forged, xml)
        (outcome,) = self.receive([("f.xml", forged.encode())])
        row = outcome.row
        self.assertEqual(row.state, "imported")
        self.assertNotIn(b"FORJADO", row.xml_attachment_id.raw)
        self.assertEqual(row.issuer_name, "Proveedora de Pruebas S.A.")
        self.assertEqual(self.Received.search_count([("access_key", "=", key)]), 1)
        self.assertEqual(
            self.env["ir.attachment"].search_count(
                [("res_model", "=", row._name), ("res_id", "=", row.id)]
            ),
            1,
        )

    def test_without_the_online_check_the_uploaded_xml_is_kept(self):
        self.company.l10n_ec_sri_purchase_online_check = False
        __, xml = invoice_xml(sequential=75)
        (outcome,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(outcome.row.xml_attachment_id.raw, xml.encode())

    def test_keys_are_fetched_even_when_the_check_is_off(self):
        self.company.l10n_ec_sri_purchase_online_check = False
        key, xml = invoice_xml(sequential=73)
        self.register(key, xml)
        (outcome,) = self.receive(keys=[key])
        self.assertEqual(outcome.row.state, "imported")

    # -- SRI unavailable, queue and cron ----------------------------------------------

    def unavailable(self, key):
        return FetchResult(FetchStatus.UNAVAILABLE, key, error="timeout")

    def test_an_unavailable_sri_leaves_the_row_pending(self):
        key, __ = invoice_xml(sequential=81)
        with patch(MODEL + ".fetch_received", return_value=self.unavailable(key)):
            (outcome,) = self.receive(keys=[key])
        self.assertEqual(outcome.row.state, "pending")
        self.assertEqual(outcome.row.attempts, 1)
        self.assertEqual(outcome.row.messages, "timeout")

    def test_an_sri_that_never_answers_ends_in_error(self):
        key, __ = invoice_xml(sequential=82)
        with patch(MODEL + ".fetch_received", return_value=self.unavailable(key)):
            (outcome,) = self.receive(keys=[key])
            for __ in range(inbox.MAX_ATTEMPTS):
                outcome.row._process()
        self.assertEqual(outcome.row.state, "error")
        self.assertIn("did not answer", outcome.row.messages)

    def test_more_than_the_limit_is_queued_for_the_cron(self):
        keys = []
        for sequential in (91, 92, 93):
            key, xml = invoice_xml(sequential=sequential)
            self.register(key, xml)
            keys.append(key)
        with patch.object(inbox, "FETCH_LIMIT", 2):
            wizard = self.run_wizard(keys=" ".join(keys))
        self.assertEqual(set(wizard.result_ids.mapped("state")), {"pending"})
        self.assertIn("Queued: 3", wizard.summary)
        cron = self.env.ref("l10n_ec_sri_purchase.ir_cron_fetch_received")
        self.assertTrue(self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)]))
        self.Received._cron_fetch_pending()
        self.assertEqual(set(wizard.result_ids.mapped("state")), {"imported"})

    def test_the_cron_goes_on_after_a_failing_row(self):
        good, xml = invoice_xml(sequential=94)
        self.register(good, xml)
        bad = make_key(95)
        rows = self.Received.create(
            [
                {"access_key": bad, "company_id": self.company.id},
                {"access_key": good, "company_id": self.company.id},
            ]
        )
        original = type(rows)._process

        def flaky(row, client=None):
            if row.access_key == bad:
                raise RuntimeError("boom")
            return original(row, client)

        with patch.object(type(rows), "_process", flaky):
            self.Received._cron_fetch_pending()
        self.assertEqual(rows.mapped("state"), ["pending", "imported"])

    def test_the_cron_retriggers_itself_while_rows_wait(self):
        key, __ = invoice_xml(sequential=96)
        self.Received.create({"access_key": key, "company_id": self.company.id})
        with (
            patch(MODEL + ".fetch_received", return_value=self.unavailable(key)),
            patch.object(type(self.Received), "_trigger_cron") as trigger,
        ):
            self.Received._cron_fetch_pending()
        trigger.assert_called_once()

    # -- invalid access keys and the cron (A1) ----------------------------------------

    def bad_environment_key(self, sequential):
        key = key_with_digit(make_key(sequential), 23, "3")
        self.assertFalse(is_valid_access_key(key))
        return key

    def test_a_key_with_a_valid_check_digit_but_a_bad_field_is_rejected(self):
        bad = self.bad_environment_key(97)
        good, xml = invoice_xml(sequential=98)
        self.register(good, xml)
        wizard = self.run_wizard(keys="%s %s" % (bad, good))
        self.assertEqual(wizard.result_ids.mapped("access_key"), [good])
        self.assertEqual(wizard.result_ids.state, "imported")
        self.assertIn("Rejected: 1", wizard.summary)
        self.assertIn(bad, wizard.summary)
        self.assertIn("Invalid access key", wizard.summary)
        self.assertFalse(self.Received.search([("access_key", "=", bad)]))

    def test_the_cron_counts_an_unexpected_failure_and_ends_in_error(self):
        bad = self.bad_environment_key(99)
        row = self.Received.create({"access_key": bad, "company_id": self.company.id})
        self.Received._cron_fetch_pending()
        self.assertEqual((row.state, row.attempts), ("pending", 1))
        for __ in range(inbox.MAX_ATTEMPTS):
            self.Received._cron_fetch_pending()
        self.assertEqual(row.state, "error")
        self.assertEqual(row.attempts, inbox.MAX_ATTEMPTS)
        self.assertIn("not a valid access key", row.messages)
        with patch.object(type(self.Received), "_trigger_cron") as trigger:
            self.Received._cron_fetch_pending()
        trigger.assert_not_called()

    # -- unreadable zips and skipped members (A4) -------------------------------------

    def stored_zip(self, members):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
            for name, data in members:
                archive.writestr(name, data)
        return buffer.getvalue()

    def good_voucher(self, sequential):
        key, xml = invoice_xml(sequential=sequential)
        self.register(key, xml)
        return key, xml

    def test_a_corrupt_zip_member_is_rejected_and_the_rest_imported(self):
        key, xml = self.good_voucher(101)
        marker = b"CORRUPT-ME"
        data = self.stored_zip(
            [("bad.xml", "<a>%s</a>" % marker.decode()), ("ok.xml", xml)]
        )
        data = data.replace(marker, b"CORRUPT-XX")  # the stored CRC no longer matches
        wizard = self.run_wizard(files=[("batch.zip", data)])
        self.assertEqual(wizard.result_ids.mapped("access_key"), [key])
        self.assertIn("Imported: 1", wizard.summary)
        self.assertIn("Rejected: 1", wizard.summary)
        self.assertIn("batch.zip/bad.xml", wizard.summary)
        self.assertIn("corrupt", wizard.summary)

    def test_a_truncated_zip_is_one_rejected_item_and_the_batch_goes_on(self):
        key, xml = self.good_voucher(102)
        zipped = self.zip_of(xml, xml)
        wizard = self.run_wizard(
            files=[("cut.zip", zipped[: len(zipped) // 2]), ("ok.xml", xml.encode())]
        )
        self.assertEqual(wizard.result_ids.mapped("access_key"), [key])
        self.assertIn("Rejected: 1", wizard.summary)
        self.assertIn("cut.zip", wizard.summary)
        self.assertIn("corrupt", wizard.summary)

    def test_an_unsupported_compression_is_rejected_per_member(self):
        key, xml = self.good_voucher(103)
        original = zipfile.ZipFile.read

        def read(archive, name, *args, **kwargs):
            if getattr(name, "filename", name) == "voucher-0.xml":
                raise NotImplementedError("compression type 99 (unknown)")
            return original(archive, name, *args, **kwargs)

        zipped = self.zip_of(xml, xml.replace("<ambiente>1", "<ambiente>1 "))
        with patch.object(zipfile.ZipFile, "read", read):
            wizard = self.run_wizard(files=[("batch.zip", zipped)])
        self.assertIn("Rejected: 1", wizard.summary)
        self.assertIn("batch.zip/voucher-0.xml", wizard.summary)
        self.assertIn("unsupported", wizard.summary)

    def test_non_xml_members_are_listed_as_skipped(self):
        key, xml = self.good_voucher(104)
        data = self.stored_zip(
            [("ok.xml", xml), ("notes.txt", "hi"), ("__MACOSX/._ok.xml", "x")]
        )
        wizard = self.run_wizard(files=[("batch.zip", data)])
        self.assertEqual(wizard.result_ids.mapped("access_key"), [key])
        self.assertIn("Skipped: 1", wizard.summary)
        self.assertIn("batch.zip/notes.txt", wizard.summary)
        self.assertNotIn("__MACOSX", wizard.summary)

    # -- a credit note arrives by key -------------------------------------------------

    def test_a_credit_note_is_fetched_by_key(self):
        key, xml = credit_note_xml(sequential=7)
        self.register(key, xml)
        (outcome,) = self.receive(keys=[key])
        self.assertEqual(outcome.row.move_id.move_type, "in_refund")

    def test_a_voucher_stored_under_another_key_is_an_error(self):
        key, xml = invoice_xml(sequential=97)
        other_key, __ = invoice_xml(sequential=98)
        self.register(other_key, xml)  # the SRI answers with the wrong voucher
        (outcome,) = self.receive(keys=[other_key])
        self.assertEqual(outcome.row.state, "error")
        self.assertIn(key, outcome.row.messages)

    def test_open_bill_action(self):
        row = self.import_invoice(sequential=99).row
        action = row.action_open_bill()
        self.assertEqual(
            (action["res_model"], action["res_id"]), ("account.move", row.move_id.id)
        )

    # -- review fixes ----------------------------------------------------------------

    def test_a_debit_note_is_imported_with_its_voucher_level_tax(self):
        key, xml = debit_note_xml(sequential=5)
        self.register(key, xml)
        (outcome,) = self.receive(keys=[key])
        bill = outcome.row.move_id
        self.assertEqual(outcome.row.state, "imported")
        self.assertEqual(len(bill.invoice_line_ids), 2)
        self.assertEqual(bill.amount_untaxed, 15.0)
        self.assertEqual(bill.amount_tax, 2.25)
        self.assertEqual(bill.amount_total, 17.25)
        self.assertFalse(bill.l10n_ec_sri_received_mismatch)
        self.assertFalse(outcome.row.totals_mismatch)

    def test_a_debit_note_with_two_tax_groups_splits_them_over_its_reasons(self):
        key, xml = debit_note_xml(sequential=6)
        xml = (
            xml.replace(
                "<baseImponible>15.00</baseImponible><valor>2.25</valor>",
                "<baseImponible>10.00</baseImponible><valor>1.50</valor>",
            )
            .replace(
                "</impuesto>\n    </impuestos>",
                "</impuesto>\n      <impuesto>\n        <codigo>2</codigo>"
                "<codigoPorcentaje>0</codigoPorcentaje><tarifa>0.00</tarifa>\n"
                "        <baseImponible>5.00</baseImponible><valor>0.00</valor>\n"
                "      </impuesto>\n    </impuestos>",
            )
            .replace("<valorTotal>17.25", "<valorTotal>16.50")
        )
        self.register(key, xml)
        (outcome,) = self.receive(keys=[key])
        first, second = outcome.row.move_id.invoice_line_ids
        self.assertEqual(first.tax_ids.mapped("amount"), [15.0])
        self.assertEqual(second.tax_ids.mapped("amount"), [0.0])
        self.assertEqual(outcome.row.move_id.amount_total, 16.5)

    def test_debit_note_taxes_follow_the_declared_bases_not_the_reason_order(self):
        # Reasons 5.00 and 10.00 against a 10.00 base at 15% and a
        # 5.00 base at 0% must give 16.50, not 17.25.
        key, xml = debit_note_xml(sequential=7)
        xml = (
            xml.replace(
                "<baseImponible>15.00</baseImponible><valor>2.25</valor>",
                "<baseImponible>10.00</baseImponible><valor>1.50</valor>",
            )
            .replace(
                "</impuesto>\n    </impuestos>",
                "</impuesto>\n      <impuesto>\n        <codigo>2</codigo>"
                "<codigoPorcentaje>0</codigoPorcentaje><tarifa>0.00</tarifa>\n"
                "        <baseImponible>5.00</baseImponible><valor>0.00</valor>\n"
                "      </impuesto>\n    </impuestos>",
            )
            .replace("<valorTotal>17.25", "<valorTotal>16.50")
            .replace(
                "<motivo><razon>Interes por mora</razon><valor>10.00</valor></motivo>\n"
                "    <motivo><razon>Gastos de cobranza</razon><valor>5.00</valor></motivo>",
                "<motivo><razon>Gastos de cobranza</razon><valor>5.00</valor></motivo>\n"
                "    <motivo><razon>Interes por mora</razon><valor>10.00</valor></motivo>",
            )
        )
        self.register(key, xml)
        (outcome,) = self.receive(keys=[key])
        bill = outcome.row.move_id
        self.assertEqual(outcome.row.state, "imported")
        self.assertEqual(bill.amount_untaxed, 15.0)
        self.assertEqual(bill.amount_tax, 1.5)
        self.assertEqual(bill.amount_total, 16.5)
        self.assertFalse(outcome.row.totals_mismatch)

    def test_a_rejected_row_resubmitted_in_a_queued_batch_is_pending_again(self):
        keys = []
        for sequential in (101, 102, 103):
            key, xml = invoice_xml(sequential=sequential)
            self.register(key, xml, authorized=sequential != 101)
            keys.append(key)
        (rejected,) = self.receive(keys=keys[:1])
        self.assertEqual(rejected.row.state, "rejected")
        rejected.row.attempts = 2
        self.register(keys[0], invoice_xml(sequential=101)[1])
        with patch.object(inbox, "FETCH_LIMIT", 2):
            outcomes = self.receive(keys=keys)
        row = rejected.row
        self.assertEqual(outcomes[0].kind, "queued")
        self.assertEqual((row.state, row.attempts), ("pending", 0))
        self.Received._cron_fetch_pending()
        self.assertEqual(row.state, "imported")

    def test_an_errored_row_resubmitted_in_a_queued_batch_is_pending_again(self):
        keys = []
        for sequential in (104, 105, 106):
            key, xml = invoice_xml(sequential=sequential)
            self.register(key, xml)
            keys.append(key)
        row = self.Received.create(
            {
                "access_key": keys[0],
                "company_id": self.company.id,
                "state": "error",
                "attempts": inbox.MAX_ATTEMPTS,
            }
        )
        with patch.object(inbox, "FETCH_LIMIT", 2):
            self.receive(keys=keys)
        self.assertEqual((row.state, row.attempts), ("pending", 0))

    def test_deleting_the_imported_draft_bill_lets_the_voucher_import_again(self):
        key, xml = invoice_xml(sequential=107)
        self.register(key, xml)
        (first,) = self.receive([("f.xml", xml.encode())])
        first.row.move_id.unlink()
        self.assertFalse(first.row.move_id)
        self.assertEqual(first.row.state, "imported")
        (second,) = self.receive([("f.xml", xml.encode())])
        self.assertEqual(second.kind, "imported")
        self.assertEqual(second.row, first.row)
        self.assertTrue(second.row.move_id)

    def test_retry_imports_a_row_whose_draft_bill_was_deleted(self):
        row = self.import_invoice(sequential=108).row
        row.move_id.unlink()
        row.action_retry()
        self.assertEqual(row.state, "imported")
        self.assertTrue(row.move_id)
