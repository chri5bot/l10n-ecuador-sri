import base64
import io
import zipfile
import zlib

from odoo import fields, models
from odoo.exceptions import UserError
from sri_ec.received import access_keys_from_text

MAX_ZIP_ENTRIES = 500
MAX_XML_BYTES = 5 * 1024 * 1024
MAX_ZIP_BYTES = 50 * 1024 * 1024


class SriReceivedImportWizard(models.TransientModel):
    _name = "l10n_ec.sri.received.import.wizard"
    _description = "Import Supplier Vouchers"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company,
    )
    state = fields.Selection(
        [("draft", "Draft"), ("done", "Done")], default="draft", required=True
    )
    xml_file_ids = fields.Many2many(
        "ir.attachment",
        "l10n_ec_sri_received_wizard_xml_rel",
        "wizard_id",
        "attachment_id",
        string="XML or ZIP Files",
    )
    report_file = fields.Binary(string="SRI Report (.txt)", attachment=False)
    report_filename = fields.Char()
    access_keys = fields.Text(
        help="Paste access keys, one per line or separated by spaces.",
    )
    result_ids = fields.Many2many(
        "l10n_ec.sri.received.document",
        "l10n_ec_sri_received_wizard_result_rel",
        "wizard_id",
        "document_id",
        string="Vouchers",
        readonly=True,
    )
    summary = fields.Text(readonly=True)

    # --- inputs --------------------------------------------------------------------

    def _xml_items(self):
        """``(items, unreadable, skipped)`` of the uploads, unpacking the ZIP files.

        ``items`` are ``(filename, bytes)`` of every XML; ``unreadable`` and
        ``skipped`` are ``(filename, reason)`` of the files (or ZIP members) that
        could not be read and of the ZIP members that are not XML.
        """
        items, unreadable, skipped = [], [], []
        for attachment in self.xml_file_ids:
            name, data = attachment.name or "", attachment.raw or b""
            if zipfile.is_zipfile(io.BytesIO(data)):
                self._unzip(name, data, items, unreadable, skipped)
            elif data[:2] == b"PK" or name.lower().endswith(".zip"):
                unreadable.append(
                    (name, self.env._("The ZIP file is corrupt or truncated."))
                )
            elif name.lower().endswith(".xml") or data.lstrip()[:1] == b"<":
                items.append((name, data))
            else:
                unreadable.append((name, self.env._("It is not an XML or ZIP file.")))
        return items, unreadable, skipped

    def _unzip(self, name, data, items, unreadable, skipped):
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
            infos = [
                info
                for info in archive.infolist()
                if not info.is_dir() and "__MACOSX" not in info.filename
            ]
        except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error):
            unreadable.append(
                (name, self.env._("The ZIP file is corrupt or truncated."))
            )
            return
        xmls = [info for info in infos if info.filename.lower().endswith(".xml")]
        if (
            len(xmls) > MAX_ZIP_ENTRIES
            or sum(info.file_size for info in xmls) > MAX_ZIP_BYTES
            or any(info.file_size > MAX_XML_BYTES for info in xmls)
        ):
            raise UserError(
                self.env._(
                    "%(name)s is too large: at most %(count)s XML files of 5 MB are accepted.",
                    name=name,
                    count=MAX_ZIP_ENTRIES,
                )
            )
        for info in infos:
            label = "%s/%s" % (name, info.filename)
            if info not in xmls:
                skipped.append((label, self.env._("It is not an XML file.")))
                continue
            try:
                items.append((label, archive.read(info)))
            except (NotImplementedError, RuntimeError):  # method 99, encrypted
                unreadable.append(
                    (
                        label,
                        self.env._(
                            "The ZIP entry uses an unsupported compression or is encrypted."
                        ),
                    )
                )
            except (zipfile.BadZipFile, EOFError, zlib.error):
                unreadable.append((label, self.env._("The ZIP entry is corrupt.")))

    def _keys(self):
        keys = []
        for text in (self._report_text(), self.access_keys or ""):
            keys.extend(key for key in access_keys_from_text(text) if key not in keys)
        return keys

    def _report_text(self):
        if not self.report_file:
            return ""
        data = base64.b64decode(self.report_file)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("latin-1")

    # --- action --------------------------------------------------------------------

    def action_import(self):
        self.ensure_one()
        items, unreadable, skipped = self._xml_items()
        keys = self._keys()
        if not (items or keys or unreadable or skipped):
            raise UserError(
                self.env._(
                    "Upload XML files or the SRI report, or paste access keys: "
                    "nothing to import."
                )
            )
        outcomes = self.env["l10n_ec.sri.received.document"]._receive(
            self.company_id, items, keys
        )
        outcomes += [(None, "rejected", name, reason) for name, reason in unreadable]
        outcomes += [(None, "skipped", name, reason) for name, reason in skipped]
        self.xml_file_ids.unlink()
        self.write(
            {
                "state": "done",
                "result_ids": [(6, 0, [o[0].id for o in outcomes if o[0]])],
                "summary": self._summary(outcomes),
            }
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def _summary(self, outcomes):
        env = self.env
        titles = {
            "imported": env._("Imported"),
            "duplicate": env._("Duplicates"),
            "rejected": env._("Rejected"),
            "skipped": env._("Skipped"),
            "error": env._("Errors"),
            "pending": env._("Waiting for the SRI"),
            "queued": env._("Queued"),
        }
        lines = []
        for kind, title in titles.items():
            group = [o for o in outcomes if o[1] == kind]
            if not group:
                continue
            lines.append("%s: %s" % (title, len(group)))
            if kind in ("rejected", "skipped", "error", "pending"):
                lines.extend("  %s: %s" % (o[2], o[3] or "") for o in group)
        if any(o[1] == "queued" for o in outcomes):
            lines.append(
                env._(
                    "The queued vouchers are fetched in the background in a few minutes."
                )
            )
        return "\n".join(lines)
