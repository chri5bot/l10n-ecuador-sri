"""Realistic SRI documents shared by the XML, XSD and signing tests."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

from sri_ec.catalogs import (
    BuyerIdType,
    DocumentType,
    Environment,
    RimpeLegend,
    SupplierType,
)
from sri_ec.documents import (
    AdditionalField,
    Buyer,
    Carrier,
    CreditNote,
    DebitMotive,
    DebitNote,
    DispatchGuide,
    DispatchItem,
    Invoice,
    InvoiceLine,
    Issuer,
    Payment,
    PurchaseSettlement,
    Recipient,
    Reimbursement,
    SupportingDocument,
    TaxDetail,
    WithheldTax,
    Withholding,
)

ENVIRONMENT = Environment.PRUEBAS
NUMERIC_CODE = "12345678"
PROVIDER_RUC = "1790012345001"


def issuer(**kw) -> Issuer:
    base = {
        "ruc": "1799000012001",
        "legal_name": "Empresa de Pruebas S.A.",
        "trade_name": "Empresa Pruebas",
        "main_address": "Calle Falsa 123 y Av. Perú, Quito",
        "establishment_address": "Calle Inventada S/N y Calle Falsa",
        "obligado_contabilidad": True,
        "contribuyente_especial": "5368",
        "agente_retencion": "1",
        "rimpe": RimpeLegend.EMPRENDEDOR,
        "provider_ruc": PROVIDER_RUC,
    }
    base.update(kw)
    return Issuer(**base)


def buyer(**kw) -> Buyer:
    base = {
        "id_type": BuyerIdType.RUC,
        "identification": "1700000019001",
        "name": "PRUEBAS SERVICIO DE RENTAS INTERNAS",
        "address": "Calle Falsa y Calle Inventada",
        "email": "compras@example.com",
    }
    base.update(kw)
    return Buyer(**base)


def iva(percentage_code: str, rate: str, base: str, amount: str) -> TaxDetail:
    return TaxDetail(
        code="2",
        percentage_code=percentage_code,
        rate=D(rate),
        taxable_base=D(base),
        amount=D(amount),
    )


def invoice(**kw) -> Invoice:
    """Two lines (15% and 0% IVA), a discount, two payments, additional fields."""
    base = {
        "issuer": issuer(),
        "buyer": buyer(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 15,
        "lines": (
            InvoiceLine(
                main_code="LAP-14",
                aux_code="7861234567890",
                description='Laptop 14" Pro & accesorios <promoción>',
                quantity=D("2"),
                unit_price=D("450.00"),
                discount=D("50.00"),
                taxes=(iva("4", "15", "850.00", "127.50"),),
            ),
            InvoiceLine(
                main_code="SRV-200",
                description="Servicio de instalación y soporte",
                quantity=D("3.5"),
                unit_price=D("12.345678"),
                taxes=(iva("0", "0", "43.21", "0.00"),),
            ),
        ),
        "payments": (
            Payment(method="01", total=D("500.00")),
            Payment(method="20", total=D("520.71"), term=30, time_unit="dias"),
        ),
        "additional": (
            AdditionalField("Email", "compras@example.com"),
            AdditionalField("Dirección", "Calle Falsa 1-47 y Calle Inventada"),
        ),
    }
    base.update(kw)
    return Invoice(**base)


def invoice_simple(**kw) -> Invoice:
    """Consumidor final, one line, no legends, no provider RUC."""
    base = {
        "issuer": issuer(
            trade_name=None,
            establishment_address=None,
            obligado_contabilidad=False,
            contribuyente_especial=None,
            agente_retencion=None,
            rimpe=None,
            provider_ruc=None,
        ),
        "buyer": Buyer(
            id_type=BuyerIdType.CONSUMIDOR_FINAL,
            identification="9999999999999",
            name="CONSUMIDOR FINAL",
        ),
        "lines": (
            InvoiceLine(
                main_code="CAF-01",
                description="Café americano",
                quantity=D("3"),
                unit_price=D("2.50"),
                taxes=(iva("4", "15", "7.50", "1.13"),),
            ),
        ),
        "payments": (Payment(method="01", total=D("8.63")),),
        "additional": (),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 3,
    }
    base.update(kw)
    return Invoice(**base)


def credit_note(**kw) -> CreditNote:
    base = {
        "issuer": issuer(),
        "buyer": buyer(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 4,
        "modified_doc_type": DocumentType.FACTURA,
        "modified_doc_number": "001-002-000000015",
        "modified_doc_date": date(2026, 10, 10),
        "reason": "Devolución de mercadería",
        "lines": (
            InvoiceLine(
                main_code="LAP-14",
                aux_code="7861234567890",
                description='Laptop 14" Pro',
                quantity=D("1"),
                unit_price=D("450.00"),
                taxes=(iva("4", "15", "450.00", "67.50"),),
            ),
        ),
        "additional": (AdditionalField("Email", "compras@example.com"),),
    }
    base.update(kw)
    return CreditNote(**base)


def debit_note(**kw) -> DebitNote:
    base = {
        "issuer": issuer(),
        "buyer": buyer(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 2,
        "modified_doc_type": DocumentType.FACTURA,
        "modified_doc_number": "001-002-000000015",
        "modified_doc_date": date(2026, 10, 10),
        "motives": (
            DebitMotive("Interés por mora", D("10.00")),
            DebitMotive("Gastos de cobranza", D("5.00")),
        ),
        "taxes": (iva("4", "15", "15.00", "2.25"),),
        "payments": (Payment(method="20", total=D("17.25")),),
        "additional": (AdditionalField("Email", "compras@example.com"),),
    }
    base.update(kw)
    return DebitNote(**base)


def supporting_document(**kw) -> SupportingDocument:
    """A purchase invoice: 15% IVA, renta 1.75% (code 312) and IVA 30% (code 1)."""
    base = {
        "support_code": "01",
        "doc_code": "01",
        "number": "002-001-000000015",
        "issue_date": date(2026, 10, 5),
        "accounting_date": date(2026, 10, 6),
        "authorization_number": "0510202601179900001200110020010000000151234567818",
        "total_without_taxes": D("125.90"),
        "total": D("144.79"),
        "taxes": (iva("4", "15", "125.90", "18.89"),),
        "withholdings": (
            WithheldTax("1", "346", D("125.90"), D("1.75"), D("2.20")),
            WithheldTax("2", "1", D("18.89"), D("30"), D("5.67")),
        ),
        "payments": (Payment(method="20", total=D("144.79")),),
    }
    base.update(kw)
    return SupportingDocument(**base)


def withholding(**kw) -> Withholding:
    """Ficha Annex 10 style comprobante de retención 2.0.0."""
    base = {
        "issuer": issuer(),
        "subject": buyer(name="Prueba Núñez Cinco"),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 7,
        "related_party": False,
        "documents": (supporting_document(),),
        "additional": (AdditionalField("Email", "compras@example.com"),),
    }
    base.update(kw)
    return Withholding(**base)


def supplier(**kw) -> Buyer:
    """The natural person the purchase is settled with (cédula, no invoice)."""
    base = {
        "id_type": BuyerIdType.CEDULA,
        "identification": "1700000092",
        "name": "Prueba Muñoz Uno",
        "address": "Ciudad Ficticia, barrio Central",
    }
    base.update(kw)
    return Buyer(**base)


def purchase_settlement(**kw) -> PurchaseSettlement:
    """Two lines (15% and 0% IVA), a discount, one payment, additional fields."""
    base = {
        "issuer": issuer(),
        "supplier": supplier(),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 9,
        "lines": (
            InvoiceLine(
                main_code="MAIZ-QQ",
                description="Maíz duro seco, quintales",
                quantity=D("20"),
                unit_price=D("12.50"),
                discount=D("50.00"),
                taxes=(iva("0", "0", "200.00", "0.00"),),
            ),
            InvoiceLine(
                main_code="SRV-FLETE",
                aux_code="FL-01",
                description="Servicio de flete",
                quantity=D("3.5"),
                unit_price=D("12.345678"),
                taxes=(iva("4", "15", "43.21", "6.48"),),
            ),
        ),
        "payments": (Payment(method="01", total=D("249.69")),),
        "additional": (AdditionalField("Email", "compras@example.com"),),
    }
    base.update(kw)
    return PurchaseSettlement(**base)


def carrier(**kw) -> Carrier:
    base = {
        "id_type": BuyerIdType.RUC,
        "identification": "1799003003001",
        "name": "Transportes S.A.",
    }
    base.update(kw)
    return Carrier(**base)


def dispatch_item(**kw) -> DispatchItem:
    base = {
        "description": "Diésel premium",
        "quantity": D("10.254632"),
        "internal_code": "125BJC-01",
        "additional_code": "1234D56789-A",
        "details": (AdditionalField("Lote", "L-2026-10"),),
    }
    base.update(kw)
    return DispatchItem(**base)


def recipient(**kw) -> Recipient:
    """A recipient backed by a factura (support document, route, customs)."""
    base = {
        "identification": "1700000100001",
        "name": "Prueba Apellido Nombre Dos",
        "address": "Calle Falsa S/N Redondel",
        "transfer_reason": "Venta de maquinaria de impresión",
        "items": (
            dispatch_item(),
            dispatch_item(description="Gasolina extra", details=()),
        ),
        "customs_document": "0010000000001",
        "destination_establishment": "002",
        "route": "Quito - Cayambe - Otavalo",
        "support_doc_code": "01",
        "support_doc_number": "001-002-000000015",
        "support_doc_date": date(2026, 10, 10),
        "support_authorization": "1010202601179900001200110020010000000151234567819",
    }
    base.update(kw)
    return Recipient(**base)


def dispatch_guide(**kw) -> DispatchGuide:
    base = {
        "issuer": issuer(),
        "carrier": carrier(),
        "departure_address": "Calle Inventada 34 y Calle Falsa Esq.",
        "plate": "ABC1234",
        "transport_start": date(2026, 10, 12),
        "transport_end": date(2026, 10, 13),
        "recipients": (
            recipient(),
            recipient(
                identification="1700000092",
                name="Persona Prueba Uno",
                address="Ciudad Ficticia, barrio Central",
                transfer_reason="Traslado entre bodegas",
                items=(
                    dispatch_item(
                        internal_code=None,
                        additional_code=None,
                        details=(),
                        quantity=D("3"),
                    ),
                ),
                customs_document=None,
                destination_establishment=None,
                route=None,
                support_doc_code=None,
                support_doc_number=None,
                support_doc_date=None,
                support_authorization=None,
            ),
        ),
        "issue_date": date(2026, 10, 12),
        "establishment": "001",
        "emission_point": "002",
        "sequential": 5,
        "additional": (AdditionalField("Email", "despacho@example.com"),),
    }
    base.update(kw)
    return DispatchGuide(**base)


def reimbursement(**kw) -> Reimbursement:
    """A 15% IVA purchase invoice from a sociedad that the issuer paid on behalf."""
    base = {
        "supplier_id_type": BuyerIdType.RUC,
        "supplier_identification": "1760999920001",
        "supplier_type": SupplierType.SOCIEDAD,
        "document_type": "01",
        "establishment": "001",
        "emission_point": "501",
        "sequential": "000000008",
        "issue_date": date(2026, 10, 5),
        "authorization_number": "0510202601176099992000110015010000000081234567814",
        "country_code": "593",
        "taxes": (iva("4", "15", "133.93", "20.09"),),
    }
    base.update(kw)
    return Reimbursement(**base)
