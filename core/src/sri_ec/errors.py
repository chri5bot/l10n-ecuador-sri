"""Catalog of SRI message identifiers and how to react to each one.

Source: "Ficha técnica de comprobantes electrónicos esquema offline" v2.34
(27/07/2026), section 11 "Códigos de errores y advertencias de validación".
``sri_text`` is the SRI description (Spanish); ``summary`` is an English gloss.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Action(str, Enum):
    """What the integration should do when the SRI reports a message."""

    FIX_DOCUMENT = "fix_document"  # correct the data, resend with the same key
    STOP = "stop"  # taxpayer / configuration problem: human action required
    RETRY_LATER = "retry_later"  # transient SRI problem
    QUERY_AUTHORIZATION = "query_authorization"  # already at the SRI: ask, don't resend
    WARNING = "warning"  # informational, does not change the flow


@dataclass(frozen=True)
class SriMessageInfo:
    code: int | None  # None for identifiers missing from the ficha
    sri_text: str
    summary: str
    action: Action
    stage: str = ""  # RECEPCION / AUTORIZACION / EMISOR as in the ficha


def _e(code, sri_text, summary, action, stage):
    return code, SriMessageInfo(code, sri_text, summary, action, stage)


_FIX = Action.FIX_DOCUMENT
_STOP = Action.STOP

CATALOG: dict[int, SriMessageInfo] = dict(
    [
        _e(
            2,
            "RUC del emisor se encuentra NO ACTIVO.",
            "Issuer RUC is not active.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            10,
            "Establecimiento del emisor se encuentra Clausurado.",
            "Issuer establishment is closed down (clausurado).",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            26,
            "Tamaño máximo superado.",
            "Document exceeds the maximum size (320 KB).",
            _FIX,
            "RECEPCION",
        ),
        _e(
            27,
            "Clase no permitido.",
            "The taxpayer class cannot issue electronic vouchers.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            28,
            "Acuerdo de medios electrónicos no aceptado.",
            "Electronic-media agreement not accepted by the taxpayer.",
            _STOP,
            "RECEPCION",
        ),
        _e(
            35,
            "Documento inválido.",
            "XML does not pass schema validation.",
            _FIX,
            "RECEPCION",
        ),
        _e(
            36,
            "Versión esquema descontinuada.",
            "Schema version is wrong or discontinued.",
            _FIX,
            "RECEPCION",
        ),
        _e(
            37,
            "RUC sin autorización de emisión.",
            "Issuer RUC has no authorization to issue electronic vouchers.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            39,
            "Firma inválida.",
            "Issuer electronic signature is not valid.",
            _FIX,
            "AUTORIZACION",
        ),
        _e(
            40,
            "Error en el certificado.",
            "Certificate not found or cannot be converted to X509.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            43,
            "Clave acceso registrada.",
            "Access key already registered: query the authorization, do not resend.",
            Action.QUERY_AUTHORIZATION,
            "RECEPCION",
        ),
        _e(
            45,
            "Secuencial registrado.",
            "Sequential already registered under another access key.",
            _STOP,
            "RECEPCION",
        ),
        _e(
            46,
            "RUC no existe.",
            "Issuer RUC does not exist in the RUC registry.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            47,
            "Tipo de comprobante no existe.",
            "Voucher type not in the SRI catalog.",
            _FIX,
            "RECEPCION",
        ),
        _e(
            48,
            "Esquema XSD no existe.",
            "No XSD schema exists for the voucher type sent.",
            _FIX,
            "RECEPCION",
        ),
        _e(
            49,
            "Argumentos que envían al WS nulos.",
            "Web service called with null arguments.",
            _FIX,
            "RECEPCION",
        ),
        _e(
            50,
            "Error interno general.",
            "Unexpected SRI server error.",
            Action.RETRY_LATER,
            "RECEPCION",
        ),
        _e(
            52,
            "Error en diferencias.",
            "Voucher calculations do not add up.",
            _FIX,
            "AUTORIZACION",
        ),
        _e(
            56,
            "Establecimiento cerrado.",
            "Issuing establishment is closed.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            57,
            "Autorización suspendida.",
            "Authorization to issue electronic vouchers is suspended or was not active "
            "at the issue date.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            58,
            "Error en la estructura de clave acceso.",
            "Access key components differ from the voucher data.",
            _FIX,
            "AUTORIZACION",
        ),
        _e(
            63,
            "RUC clausurado.",
            "Issuer RUC is closed down by tax control.",
            _STOP,
            "AUTORIZACION",
        ),
        _e(
            65,
            "Fecha de emisión extemporánea.",
            "Voucher sent outside the allowed time for its emission type.",
            _STOP,
            "EMISOR/RECEPCION",
        ),
        _e(67, "Fecha inválida.", "Date format error.", _FIX, "RECEPCION"),
        _e(
            70,
            "Clave de acceso en procesamiento.",
            "Access key still being processed: wait (up to 24 h) and query; do not "
            "resend or renumber.",
            Action.QUERY_AUTHORIZATION,
            "RECEPCION",
        ),
        _e(
            80,
            "Error en la estructura de clave acceso.",
            "Access key query is malformed (over 49 digits, non-numeric or empty).",
            _FIX,
            "AUTORIZACION",
        ),
        _e(
            82,
            "Error en la fecha de inicio de transporte.",
            "Transport start date is earlier than the delivery guide issue date.",
            _FIX,
            "RECEPCION",
        ),
        _e(
            92,
            "Error al validar monto de devolución del IVA.",
            "VAT refund amount differs from the one authorized by the DIG service.",
            _FIX,
            "RECEPCION",
        ),
        # Advertencias (section 11, second table)
        _e(
            59,
            "Identificación no existe.",
            "Buyer identification does not exist.",
            Action.WARNING,
            "ADVERTENCIA",
        ),
        _e(
            60,
            "Ambiente ejecución.",
            "Processed in the test (pruebas) environment.",
            Action.WARNING,
            "ADVERTENCIA",
        ),
        _e(
            62,
            "Identificación incorrecta.",
            "Buyer identification is incorrect (e.g. bad check digit).",
            Action.WARNING,
            "ADVERTENCIA",
        ),
        _e(
            68,
            "Documento sustento.",
            "Supporting document does not exist as an electronic voucher.",
            Action.WARNING,
            "ADVERTENCIA",
        ),
    ]
)

_UNKNOWN = SriMessageInfo(
    None,
    "Código no catalogado.",
    "Identifier not in the ficha: treated as a stop, a human must review it.",
    Action.STOP,
)


def classify(identifier: str | int | None) -> SriMessageInfo:
    """Return the catalog entry for an SRI message identifier.

    Unknown or malformed identifiers are a safe ``STOP``: never guess a reaction.
    """
    try:
        code = int(str(identifier).strip())
    except (TypeError, ValueError):
        return _UNKNOWN
    return CATALOG.get(code, _UNKNOWN)
