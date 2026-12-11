import base64
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from sri_ec import secrets

_logger = logging.getLogger(__name__)

SRI_MANAGER = "l10n_ec_sri.group_sri_manager"
REMINDER_DAYS = (60, 30, 7)
EXPIRED = 1  # sentinel threshold stored once the certificate has expired


class SriCertificate(models.Model):
    _name = "l10n_ec.sri.certificate"
    _description = "SRI Signing Certificate"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "company_id, is_active desc, id desc"

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    p12_file = fields.Binary(
        string="Certificate (.p12)",
        compute="_compute_p12_file",
        inverse="_inverse_p12_file",
        groups=SRI_MANAGER,
        copy=False,
        help="Write-only: stored encrypted with a key kept outside the database.",
    )
    p12_filename = fields.Char(string="File Name")
    password = fields.Char(
        string="Certificate Password",
        compute="_compute_password",
        inverse="_inverse_password",
        groups=SRI_MANAGER,
        copy=False,
        help="Write-only: stored encrypted with a key kept outside the database.",
    )
    p12_encrypted = fields.Text(
        string="Encrypted Certificate",
        groups="base.group_system",
        copy=False,
        readonly=True,
        prefetch=False,
    )
    password_encrypted = fields.Char(
        string="Encrypted Password",
        groups="base.group_system",
        copy=False,
        readonly=True,
        prefetch=False,
    )
    key_version = fields.Char(
        string="Master Key Version",
        copy=False,
        readonly=True,
        help="Master key version of the stored secrets; 'mixed' while the password "
        "and the file are still under different versions (run the rotation).",
    )
    is_active = fields.Boolean(string="Active Certificate", default=True, copy=False)
    subject = fields.Char(readonly=True, copy=False)
    issuer = fields.Char(readonly=True, copy=False)
    serial_number = fields.Char(readonly=True, copy=False)
    valid_from = fields.Datetime(readonly=True, copy=False)
    valid_to = fields.Datetime(readonly=True, copy=False)
    ruc = fields.Char(string="RUC in Certificate", readonly=True, copy=False)
    state = fields.Selection(
        [("valid", "Valid"), ("expiring", "Expiring Soon"), ("expired", "Expired")],
        string="Validity",
        compute="_compute_state",
    )
    last_reminder_threshold = fields.Integer(copy=False, readonly=True)

    # --- secrets -------------------------------------------------------------------
    # Both secrets (the .p12 bytes and its password) are encrypted with
    # ``sri_ec.secrets``; the associated data pins each ciphertext to this record of
    # this database, so a copy of the column cannot be replayed elsewhere.

    def _secret_context(self, kind):
        self.ensure_one()
        db_uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid")
        return secrets.build_context(self._name, db_uuid, self.id, kind)

    def _seal(self, kind, plaintext):
        try:
            return secrets.encrypt(plaintext, self._secret_context(kind))
        except secrets.SecretsError as exc:
            raise UserError(str(exc)) from None

    def _unseal(self, field, kind):
        self.ensure_one()
        token = self.sudo()[field]
        if not token:
            return None
        try:
            return secrets.decrypt_bytes(token, self._secret_context(kind))
        except secrets.SecretsError as exc:
            raise UserError(str(exc)) from None

    def _compute_password(self):
        for cert in self:
            cert.password = False  # write-only: never leaves the server

    def _compute_p12_file(self):
        for cert in self:
            cert.p12_file = False  # write-only: never leaves the server

    def _sync_key_version(self):
        """Show the key version of both ciphertexts: one value, or ``mixed (..)``.

        Each ciphertext carries its own version in its token, so a password re-entered
        under a new key while the .p12 is still under the old one reads ``mixed``
        until the rotation action re-encrypts the rest.
        """
        for cert in self.sudo():
            try:
                label = secrets.version_label(
                    cert.password_encrypted, cert.p12_encrypted
                )
            except secrets.SecretsError:
                continue  # a pre-migration Fernet value: the migration owns the label
            if cert.key_version != label:
                cert.write({"key_version": label})

    def _inverse_password(self):
        for cert in self:
            if cert.password:
                token = cert._seal("password", cert.password)
                cert.sudo().write({"password_encrypted": token})
                cert._sync_key_version()
        self.invalidate_recordset(["password"])  # never keep the clear value

    def _inverse_p12_file(self):
        for cert in self:
            if cert.p12_file:
                token = cert._seal("p12", base64.b64decode(cert.p12_file))
                cert.sudo().write({"p12_encrypted": token})
                cert._sync_key_version()
        self.invalidate_recordset(["p12_file"])

    def _get_password(self):
        """Plaintext password, for in-memory use by the signer only."""
        data = self._unseal("password_encrypted", "password")
        return data.decode("utf-8") if data is not None else None

    def _get_identity(self):
        """Open the .p12 in memory. The secrets are only decrypted here."""
        from sri_ec.signing import load_p12

        self.ensure_one()
        p12 = self._unseal("p12_encrypted", "p12")
        password = self._get_password()
        if not p12 or password is None:
            raise UserError(self.env._("The certificate has no file or password."))
        return load_p12(p12, password)

    def action_rotate_encryption(self):
        """Re-encrypt the stored secrets with the current master key version."""
        if not (self.env.su or self.env.user.has_group(SRI_MANAGER)):
            raise AccessError(
                self.env._("Only SRI managers can rotate the encryption.")
            )
        try:
            keyring = secrets.load_keyring()
        except secrets.SecretsError as exc:
            raise UserError(str(exc)) from None
        rotated = 0
        for cert in self.sudo():
            vals = {}
            for field, kind in (
                ("password_encrypted", "password"),
                ("p12_encrypted", "p12"),
            ):
                token = cert[field]
                if token and not secrets.is_current(token, keyring):
                    try:
                        vals[field] = secrets.rotate(
                            token, cert._secret_context(kind), keyring
                        )
                    except secrets.SecretsError as exc:
                        raise UserError(str(exc)) from None
            if vals:
                cert.write(vals)
                cert.message_post(
                    body=self.env._(
                        "Encryption rotated to master key version %s.",
                        keyring.current_version,
                    )
                )
                rotated += 1
            cert._sync_key_version()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Encryption rotation"),
                "message": self.env._("%s certificate(s) re-encrypted.", rotated),
                "type": "success",
                "sticky": False,
            },
        }

    # --- metadata ------------------------------------------------------------------

    def _refresh_metadata(self):
        from sri_ec.signing import InvalidP12Error, SigningError

        for cert in self:
            try:
                identity = cert._get_identity()
            except InvalidP12Error:
                # Fixed text on purpose: the core message is English.
                raise ValidationError(
                    self.env._(
                        "The certificate could not be opened. Check the password and "
                        "that the file is a valid .p12 (PKCS#12) certificate."
                    )
                ) from None
            except SigningError as exc:
                raise ValidationError(
                    self.env._("The certificate could not be opened: %s", exc)
                ) from None
            cert.sudo().write(
                {
                    "subject": identity.subject,
                    "issuer": identity.issuer,
                    "serial_number": str(identity.serial_number),
                    "valid_from": identity.certificate.not_valid_before_utc.replace(
                        tzinfo=None
                    ),
                    "valid_to": identity.not_after.replace(tzinfo=None),
                    "ruc": identity.ruc,
                    "last_reminder_threshold": 0,
                }
            )

    @api.depends("valid_to")
    def _compute_state(self):
        now = fields.Datetime.now()
        for cert in self:
            if not cert.valid_to:
                # Nothing is known yet (a new record): do not claim it is expired.
                cert.state = False
            elif cert.valid_to < now:
                cert.state = "expired"
            elif cert.valid_to < now + timedelta(days=REMINDER_DAYS[0]):
                cert.state = "expiring"
            else:
                cert.state = "valid"

    @api.constrains("is_active", "company_id")
    def _check_single_active(self):
        for cert in self.filtered("is_active"):
            others = self.sudo().search_count(
                [
                    ("company_id", "=", cert.company_id.id),
                    ("is_active", "=", True),
                    ("id", "!=", cert.id),
                ]
            )
            if others:
                raise ValidationError(
                    self.env._("Only one certificate can be active per company.")
                )

    @api.model
    def _deactivate_others(self, company_ids, keep_ids=()):
        self.sudo().search(
            [
                ("company_id", "in", list(company_ids)),
                ("is_active", "=", True),
                ("id", "not in", list(keep_ids)),
            ]
        ).write({"is_active": False})

    # --- ORM -----------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("is_active", True):
                company = vals.get("company_id") or self.env.company.id
                self._deactivate_others([company])
        certs = super().create(vals_list)
        certs._refresh_metadata()
        return certs

    def write(self, vals):
        if vals.get("is_active"):
            self._deactivate_others(self.company_id.ids, keep_ids=self.ids)
        result = super().write(vals)
        if "p12_file" in vals or "password" in vals:
            self._refresh_metadata()
        return result

    def action_activate(self):
        self.write({"is_active": True})
        return True

    # --- expiry reminders ----------------------------------------------------------

    def _expiry_threshold(self):
        """60, 30 or 7 days left, 1 once expired, else None."""
        self.ensure_one()
        if not self.valid_to:
            return None
        left = self.valid_to - fields.Datetime.now()
        if left < timedelta(0):
            return EXPIRED
        for days in sorted(REMINDER_DAYS):
            if left <= timedelta(days=days):
                return days
        return None

    @api.model
    def _cron_check_expiry(self):
        certs = self if self else self.search([("is_active", "=", True)])
        for cert in certs.filtered("is_active"):
            threshold = cert._expiry_threshold()
            last = cert.last_reminder_threshold
            if threshold is None or (last and threshold >= last):
                continue
            cert._send_expiry_reminder(threshold)
            cert.sudo().last_reminder_threshold = threshold

    def _send_expiry_reminder(self, threshold):
        self.ensure_one()
        managers = (
            self.env["res.users"]
            .sudo()
            .search(
                [
                    ("group_ids", "in", self.env.ref(SRI_MANAGER).id),
                    ("company_ids", "in", self.company_id.id),
                ]
            )
        )
        responsible = managers[:1] or self.env.ref("base.user_admin")
        if threshold == EXPIRED:
            summary = self.env._("The SRI signing certificate has expired")
        else:
            summary = self.env._(
                "The SRI signing certificate expires in less than %s days", threshold
            )
        self.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=summary,
            note=self.env._(
                "Upload a renewed .p12 certificate before invoices stop being accepted."
            ),
            user_id=responsible.id,
        )
        if managers.partner_id:
            self.sudo().message_notify(
                partner_ids=managers.partner_id.ids,
                subject=summary,
                body=self.env._(
                    "Certificate %(name)s of %(company)s valid until %(date)s.",
                    name=self.name,
                    company=self.company_id.name,
                    date=self.valid_to,
                ),
            )
