import base64
import logging
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from sri_ec import secrets

_logger = logging.getLogger(__name__)

MANAGER = "l10n_ec_sri.group_sri_manager"
ALERT_THRESHOLDS = (60, 30, 7)  # days before expiry
EXPIRING_DAYS = max(ALERT_THRESHOLDS)


def _load_identity(data, password):
    """Open a .p12 with the core; never lets the password reach an error message."""
    from sri_ec.signing import CertificateError, InvalidP12Error, load_p12

    try:
        return load_p12(data, password)
    except InvalidP12Error:
        # Fixed text on purpose: the core message is English and could echo input.
        raise ValidationError(
            _(
                "The certificate could not be opened. Check the password and that "
                "the file is a valid .p12 (PKCS#12) certificate."
            )
        ) from None
    except CertificateError as exc:
        raise ValidationError(
            _("The certificate cannot be used: %s", str(exc))
        ) from None


class SriCertificate(models.Model):
    _name = "l10n_ec.sri.certificate"
    _description = "SRI Signing Certificate"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "active desc, valid_to desc, id desc"

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    active = fields.Boolean(default=True)
    p12_file = fields.Binary(
        string="Certificate (.p12)",
        compute="_compute_p12_file",
        inverse="_inverse_p12_file",
        groups=MANAGER,
        copy=False,
        help="Write-only. The file is encrypted with a key kept outside the database.",
    )
    p12_filename = fields.Char(string="File name")
    password = fields.Char(
        compute="_compute_password",
        inverse="_inverse_password",
        groups=MANAGER,
        copy=False,
        help="Write-only. It is encrypted with a key kept outside the database.",
    )
    p12_encrypted = fields.Text(
        string="Encrypted Certificate",
        copy=False,
        readonly=True,
        groups="base.group_system",
        prefetch=False,
    )
    password_encrypted = fields.Char(
        copy=False, readonly=True, groups="base.group_system", prefetch=False
    )
    key_version = fields.Char(
        string="Master key version",
        copy=False,
        readonly=True,
        help="Master key version of the stored secrets; 'mixed' while the password "
        "and the file are still under different versions (run the rotation).",
    )
    subject = fields.Char(readonly=True, copy=False)
    issuer = fields.Char(readonly=True, copy=False)
    serial_number = fields.Char(readonly=True, copy=False)
    ruc = fields.Char(string="RUC in certificate", readonly=True, copy=False)
    valid_from = fields.Datetime(readonly=True, copy=False)
    valid_to = fields.Datetime(readonly=True, copy=False)
    state = fields.Selection(
        [("valid", "Valid"), ("expiring", "Expiring soon"), ("expired", "Expired")],
        string="Validity",
        compute="_compute_state",
    )
    days_left = fields.Integer(compute="_compute_state")
    last_alert_days = fields.Integer(
        copy=False,
        help="Smallest alert threshold (days) already notified: 0 = none yet, "
        "-1 = the expiry itself.",
    )

    # --- computed -------------------------------------------------------------

    def _compute_password(self):
        for cert in self:
            cert.password = False  # write-only: never leaves the server

    def _compute_p12_file(self):
        for cert in self:
            cert.p12_file = False  # write-only: never leaves the server

    @api.depends("valid_to")
    def _compute_state(self):
        now = fields.Datetime.now()
        for cert in self:
            if not cert.valid_to:
                # Nothing is known yet (a new record): do not claim it is expired.
                cert.state = False
                cert.days_left = 0
                continue
            delta = cert.valid_to - now
            cert.days_left = delta.days
            if delta.total_seconds() <= 0:
                cert.state = "expired"
            elif delta.days < EXPIRING_DAYS:
                cert.state = "expiring"
            else:
                cert.state = "valid"

    # --- secrets --------------------------------------------------------------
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
                cert.with_context(mail_notrack=True).write({"key_version": label})

    def _inverse_password(self):
        for cert in self:
            if cert.password:
                token = cert._seal("password", cert.password)
                cert.sudo().with_context(mail_notrack=True).write(
                    {"password_encrypted": token}
                )
                cert._sync_key_version()
        self.invalidate_recordset(["password"])  # never keep the clear value

    def _inverse_p12_file(self):
        for cert in self:
            if cert.p12_file:
                token = cert._seal("p12", base64.b64decode(cert.p12_file))
                cert.sudo().with_context(mail_notrack=True).write(
                    {"p12_encrypted": token}
                )
                cert._sync_key_version()
        self.invalidate_recordset(["p12_file"])

    def _unseal(self, field, kind):
        self.ensure_one()
        token = self.sudo()[field]
        if not token:
            return None
        try:
            return secrets.decrypt_bytes(token, self._secret_context(kind))
        except secrets.SecretsError as exc:
            raise UserError(str(exc)) from None

    def _get_password(self):
        """Plaintext password, for in-memory use by the signer only."""
        data = self._unseal("password_encrypted", "password")
        return data.decode("utf-8") if data is not None else None

    def _get_p12_bytes(self):
        return self._unseal("p12_encrypted", "p12") or b""

    def _get_identity(self):
        """The core ``SigningIdentity`` of this certificate."""
        self.ensure_one()
        return _load_identity(self._get_p12_bytes(), self._get_password() or "")

    def action_rotate_encryption(self):
        """Re-encrypt the stored secrets with the current master key version."""
        if not (
            self.env.su or self.env.user.has_group("l10n_ec_sri.group_sri_manager")
        ):
            raise AccessError(_("Only SRI managers can rotate the encryption."))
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
                cert.with_context(mail_notrack=True).write(vals)
                cert.message_post(
                    body=_(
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
                "title": _("Encryption rotation"),
                "message": _("%s certificate(s) re-encrypted.", rotated),
                "type": "success",
                "sticky": False,
            },
        }

    # --- ORM ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("active", True):
                company_id = vals.get("company_id") or self.env.company.id
                self._deactivate_active_of(company_id)
        records = super(
            SriCertificate, self.with_context(mail_create_nolog=True)
        ).create(vals_list)
        for record in records:
            record._refresh_from_p12()
        return records

    def write(self, vals):
        if vals.get("active"):
            for cert in self:
                self._deactivate_active_of(cert.company_id.id, keep=cert.id)
        result = super().write(vals)
        if "p12_file" in vals or "password" in vals:
            for cert in self:
                cert._refresh_from_p12()
        return result

    def _refresh_from_p12(self):
        """Validate the file with its password and cache the certificate metadata."""
        self.ensure_one()
        if not self.sudo().p12_encrypted:
            raise ValidationError(_("Upload the certificate file (.p12)."))
        if not self.sudo().password_encrypted:
            raise ValidationError(_("Enter the password of the certificate."))
        identity = self._get_identity()
        cert = identity.certificate
        self.with_context(mail_notrack=True).sudo().write(
            {
                "subject": identity.subject,
                "issuer": identity.issuer,
                "serial_number": str(identity.serial_number),
                "ruc": identity.ruc,
                "valid_from": cert.not_valid_before_utc.replace(tzinfo=None),
                "valid_to": cert.not_valid_after_utc.replace(tzinfo=None),
                "last_alert_days": 0,
            }
        )
        # ``write`` above carries neither p12_file nor password, so there is no recursion.

    def _deactivate_active_of(self, company_id, keep=None):
        """Archive the other active certificates of the company (one active only)."""
        domain = [("company_id", "=", company_id), ("active", "=", True)]
        if keep:
            domain.append(("id", "!=", keep))
        self.sudo().search(domain).write({"active": False})

    @api.constrains("active", "company_id")
    def _check_one_active_per_company(self):
        for cert in self.filtered("active"):
            count = self.sudo().search_count(
                [("company_id", "=", cert.company_id.id), ("active", "=", True)]
            )
            if count > 1:
                raise ValidationError(
                    _("A company can only have one active SRI certificate.")
                )

    # --- expiry alerts --------------------------------------------------------

    @api.model
    def _alert_level(self, days_left, expired):
        """Smallest threshold crossed: 60, 30, 7, -1 once expired, None if none."""
        if expired:
            return -1
        crossed = [t for t in ALERT_THRESHOLDS if days_left <= t]
        return min(crossed) if crossed else None

    @api.model
    def _cron_check_expiry(self):
        """Daily: notify the SRI managers at 60, 30 and 7 days and on expiry."""
        now = fields.Datetime.now()
        active = self.sudo().search([("active", "=", True), ("valid_to", "!=", False)])
        for cert in active:
            days = (cert.valid_to - now).days
            level = self._alert_level(days, cert.valid_to <= now)
            if level is None:
                continue
            if cert.last_alert_days and level >= cert.last_alert_days:
                continue  # this threshold (or a closer one) was already notified
            cert._notify_expiry(level, days)
            cert.last_alert_days = level

    def _notify_expiry(self, level, days):
        self.ensure_one()
        managers = (
            self.env.ref(MANAGER)
            .sudo()
            .users.filtered(lambda u: self.company_id in u.company_ids)
        )
        if level == -1:
            body = _("The SRI signing certificate has expired. Upload a new one now.")
            summary = _("SRI certificate expired")
        else:
            body = _("The SRI signing certificate expires in %s days.", max(days, 0))
            summary = _("SRI certificate expires in %s days", max(days, 0))
        self.message_post(
            body=body,
            subject=summary,
            partner_ids=managers.partner_id.ids,
            subtype_xmlid="mail.mt_note",
            message_type="notification",
        )
        for user in managers:
            self.activity_schedule(
                "mail.mail_activity_data_todo",
                date_deadline=fields.Date.today(),
                summary=summary,
                user_id=user.id,
            )
